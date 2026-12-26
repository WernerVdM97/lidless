"""The dashboard: what is open and selected (State), the threads that fill it (App), and the loop.

Threads only read git, GitHub and swarmdeck and post messages. `pump` applies them on the thread that
draws, so the dicts of repos.py are never changed under a frame. The threads that ask after the
first frame have copies of their own, see `Answers`.
"""
import base64
import errno
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time

from . import deck, github, glyphs, landed, palette, repos, term, views

KEYS = "ABCDEFGHIJKLMNOPRSTUVWXYZ"  # without Q, which quits
REST = .15  # seconds a selection has to hold still before git is asked about it


def lazygit_command():
  return os.environ.get("LIDLESS_LAZYGIT") or shutil.which("lazygit")


def checkout(r, b):
  """The folder lazygit opens in: the item's own checkout, else the main one, "" without any."""
  trees = [t["path"] for t in r["trees"] if t["path"]]
  own = b and (b.get("tree") or b.get("path"))
  if own in trees:
    return own
  # a repo that could not be read may list none, and is the one most worth a look
  if r["path"] in trees or not trees and r["error"] and os.path.exists(os.path.join(r["path"], ".git")):
    return r["path"]
  return next((p for p in trees if os.path.basename(p) == "base"), trees[0] if trees else "")


def run_lazygit(command, folder):
  """On this terminal, until it ends. Gives what went wrong, or ""."""
  env = {k: v for k, v in os.environ.items() if k not in repos._LOCAL}
  ended, child = [], None

  def end(signum, frame):
    ended.append(signum)
    if child:
      child.terminate()

  # ctrl-c reaches both of us and is lazygit's to answer. A handler, unlike SIG_IGN, is not inherited.
  old = {sig: signal.signal(sig, lambda *_: None) for sig in (signal.SIGINT, signal.SIGQUIT)}
  old.update({sig: signal.signal(sig, end) for sig in (signal.SIGTERM, signal.SIGHUP)})
  try:
    child = subprocess.Popen([command], cwd=folder, env=env)
    if ended:
      child.terminate()
    code = child.wait()
  except OSError as e:
    return "lazygit did not start: %s" % (e.strerror or e)
  finally:
    for sig, was in old.items():
      signal.signal(sig, was)
  if ended:
    raise SystemExit(128 + ended[0])
  return "lazygit exited with status %d" % code if code else ""


class State:
  def __init__(self, conf, tier="auto"):
    self.conf, self.tier, self.g = conf, tier, glyphs.Glyphs("nerd")
    self.stale = conf.number("stale_days", 1)
    self.repos, self.view, self.under = [], "scan", "wall"
    self.hot, self.open, self.shown = None, "", []
    self.pointed = None  # what lies under the pointer
    self.seat = 0  # the columns kept before every name of the wall for the face of an agent
    self.lazygit = None  # the command, where there is one
    self.rows, self.row, self.top, self.height = [], 0, 0, 10
    self.help_top, self.help_max, self.help_page = 0, 0, 1  # the last two are of the frame drawn
    self.busy, self.found, self.partial, self.total, self.scanned = False, [], {}, 0, 0
    self.now = self.seen = time.time()
    self.message = ""
    # want: what the footer drawn needs, (key, ts, bases) of `repos.fork`. bases: {key: its answer}, of this scan
    self.want, self.bases = None, {}

  def repo_at(self, path):
    return next((r for r in self.repos if r["path"] == path), None)

  def current(self):
    b = self.rows[self.row] if self.row < len(self.rows) else None
    return b if isinstance(b, dict) else None

  def zoom(self, path, kind="", name=""):
    r = self.repo_at(path)
    if r:
      self.view, self.open, self.top = "tree", path, 0
      self.hot = ("repo", path)
      self.list(kind, name)

  def list(self, kind="", name=""):
    """Rebuild the tree's lines and stand on the named one, else on the first."""
    self.rows = views.rows(self.repo_at(self.open))
    items = [i for i, b in enumerate(self.rows) if isinstance(b, dict)]
    self.row = next((i for i in items if self.rows[i]["kind"] == kind and name in ("", views.ident(self.rows[i])[1])), items[0] if items else 0)

  def move(self, by):
    items = [i for i, b in enumerate(self.rows) if isinstance(b, dict)]
    if items:
      at = items.index(self.row) if self.row in items else 0
      self.row = items[min(max(at + by, 0), len(items) - 1)]

  def keep_in_view(self):
    first = next((i for i, b in enumerate(self.rows) if isinstance(b, dict)), 0)
    self.top = max(self.top, self.row - self.height + 1)
    self.top = min(self.top, 0 if self.row == first else self.row, max(0, len(self.rows) - self.height))

  def scroll_help(self, by):
    self.help_top = min(max(self.help_top + by, 0), self.help_max)

  def step(self, by):
    """Next or previous repo on the wall."""
    if self.shown:
      at = self.shown.index(self.hot[1]) if self.hot and self.hot[1] in self.shown else -1 if by > 0 else 0
      self.hot = ("repo", self.shown[(at + by) % len(self.shown)])


class Answers:
  """What GitHub and the proofs say about the repos of one run, whichever comes first. Every count is made here with
  both, so the last message about a repo holds both. rs: copies, which only the threads read."""

  def __init__(self, rs, said, proofs=()):
    self.rs, self.said, self.proofs = {r["path"]: r for r in rs}, dict(said), dict(proofs)
    self.locks = {path: threading.Lock() for path in self.rs}  # one each, so that a slow repo holds up no other

  def count(self, path):
    """What `github.apply` takes for a repo. Proofs are None until they are in."""
    r, data, proofs = self.rs[path], self.said.get(path), self.proofs.get(path)
    try:
      return data, github.recount(r, data, proofs), proofs
    except Exception:  # what cannot be counted is as the scan found it
      return None, r["scanned"], None if proofs is None else {}

  def first(self):
    """{path: counted} of what was known before anybody was asked."""
    return dict(repos.each(self.count, [p for p in self.rs if p in self.said or p in self.proofs]))

  def take(self, post, kind, path, got):
    with self.locks[path]:  # over the message too, or an older count could be the last
      kind[path] = got
      post("answer", path, *self.count(path))


class App:
  def __init__(self, roots, conf, tier="auto", use_github=True):
    self.s = State(conf, tier)
    self.roots, self.conf, self.use_github = roots, conf, use_github and conf.flag("github")
    self.inbox, self.run_id, self.raw = queue.Queue(), 0, []
    self.wake = lambda: None
    self.aside = lambda run: run()  # the loop gives up the terminal around it
    self.s.lazygit = lazygit_command()
    self.agents = []  # as swarmdeck last told
    self.deck = deck.Deck(lambda got: self._post(None, "agents", got))  # of no run: a rescan keeps it
    # the look the bases belong to, whether git is being asked, and since when what has been wanted
    self.looks, self.asking, self.resting = 0, False, (None, 0)

  # threads
  def start(self, fresh=False):
    s = self.s
    self.run_id += 1
    s.busy, s.found, s.partial, s.total, s.scanned = True, [], {}, 0, 0
    threading.Thread(target=self._work, args=(self.run_id, fresh), daemon=True).start()

  def _post(self, run_id, *message):
    self.inbox.put((run_id,) + message)
    self.wake()

  def _work(self, run_id, fresh):
    post = lambda *m: self._post(run_id, *m)
    try:
      found = repos.discover(self.roots, self.conf.number("depth"), self.conf.items("skip"))
      post("found", [(f.path, f.name) for f in found])
      emails, rs = self.conf.items("emails"), []
      for _, r in repos.each(lambda f: repos.scan(f, emails), found):
        rs.append(repos.snapshot(r))
        post("scanned", r)
      both = Answers(rs, self._known(rs) if self.use_github else {}, landed.known(rs))
      asked = [r for r in rs if repos.asked(r)]
      post("done", both.first(), [r["path"] for r in asked if r["path"] not in both.proofs])
      threading.Thread(target=self._prove, args=(run_id, post, both, asked), daemon=True).start()
      if self.use_github:
        threading.Thread(target=self._ask_github, args=(post, both, fresh), daemon=True).start()
      for r, got in repos.each(repos.sizes, rs, 4):
        post("sized", r["path"], got)
    except Exception as e:  # a bug here must not look like a clean machine
      post("failed", "%s: %s" % (type(e).__name__, e))

  def _wonder(self):
    """Ask where the selected branch forked, once the selection rests, and never two at a time."""
    want = self.s.want
    key = want and want[0]
    if key != self.resting[0]:
      self.resting = key, time.monotonic()
    if key and not self.asking and key not in self.s.bases and time.monotonic() - self.resting[1] >= REST:
      self.asking = True
      threading.Thread(target=self._ask_base, args=(self.looks,) + want, daemon=True).start()

  def _ask_base(self, looks, key, ts, bases):
    found = None
    try:
      found = repos.fork(key[0], key[1], ts, bases)
    finally:  # also then, or nothing would be asked again
      self._post(None, "base", looks, key, found)

  @staticmethod
  def _known(rs):
    """{path: data} of what GitHub said before, so that the first frame has it."""
    try:
      return github.known(rs)
    except Exception:  # an odd cache must not stop the wall
      return {}

  @staticmethod
  def _ask_github(post, both, fresh):
    try:
      for path, data in github.fetch(list(both.rs.values()), fresh).items():
        both.take(post, both.said, path, data)
    except Exception:
      post("note", "GitHub did not answer")

  def _prove(self, run_id, post, both, rs):
    """Look for what has landed, also where the kept answers told: no git has checked those. Every repo gets an
    answer, or it would be shown as being checked for good."""
    done = set()

    def prove(r):
      try:
        got = landed.look(r) if run_id == self.run_id else {}  # nobody waits for an earlier run
      except Exception:  # nothing is proven then
        got = {}
      both.take(post, both.proofs, r["path"], got)
      done.add(r["path"])

    try:
      for _ in repos.each(prove, rs, 4):
        pass
      landed.save()
    except Exception:  # no thread to be had
      for r in rs:
        if r["path"] not in done:
          both.take(post, both.proofs, r["path"], {})

  def pump(self):
    while True:
      try:
        run_id, kind, *rest = self.inbox.get_nowait()
      except queue.Empty:
        return
      if run_id in (None, self.run_id):  # None: whoever asked sorts it out
        getattr(self, "_" + kind)(*rest)

  # messages
  def _found(self, found):
    self.s.found, self.s.total = found, len(found)

  def _scanned(self, r):
    self.s.partial[r["path"]] = r
    self.s.scanned += 1

  def _done(self, known=None, asked=()):
    """known: what `Answers.count` gave. asked: the repos whose proofs are being worked out."""
    s = self.s
    old = {r["path"]: r for r in s.repos}
    for path, r in s.partial.items():
      was = old.get(path)
      if was:  # what GitHub said stands until it speaks again
        for k in ("ci", "prs", "mine", "fail"):
          r[k] = was[k]
      if known and path in known:
        github.apply(r, *known[path])  # before the order, which follows the counts
      for i in repos.asked(r) if path in asked else ():
        i["proving"] = True
      # what the answers change is laid out anew only after the next look
      r["wall"] = None
      r["wall"] = views.on_wall(r) and views.weight(r)
    s.repos = repos.order(s.partial.values())
    taken = {old[r["path"]]["key"] for r in s.repos if r["path"] in old}
    free = [k for k in KEYS if k not in taken]
    for r in s.repos:
      was = old.get(r["path"])
      if was:  # a repo keeps its letter, and shows the old sizes until the new ones are in
        r["key"], r["ignored"] = was["key"], was["ignored"]
      if not r["key"] and free:
        r["key"] = free.pop(0)
    s.busy, s.seen, s.partial = False, s.now, {}
    s.seat = 2 if shutil.which(deck.command() or "") else 0  # only here, or names would move as agents come and go
    deck.assign(s.repos, self.agents)
    s.bases, self.looks = {}, self.looks + 1
    if s.view == "scan":
      s.view = "wall"
    if s.hot and not s.repo_at(s.hot[1]):
      s.hot = None
    if s.open and not s.repo_at(s.open):
      s.open, s.under = "", "wall"
      s.view = "wall" if s.view == "tree" else s.view
    self._relist()
    if s.repos and not s.hot:
      s.hot = ("repo", next((r["path"] for r in s.repos if views.on_wall(r)), s.repos[0]["path"]))

  def _relist(self):
    s = self.s
    if s.open:
      b = s.current()
      s.list(*(views.ident(b) if b else ()))

  def _sized(self, path, got):
    r = self.s.repo_at(path)
    if r:
      r["ignored"] = got
      self._relist()

  def _answer(self, path, data, counts, proofs):
    r = self.s.repo_at(path)
    if r:
      github.apply(r, data, counts, proofs)
      self._relist()

  def _agents(self, agents):
    self.agents = agents
    deck.assign(self.s.repos, agents)

  def _base(self, looks, key, found):
    self.asking = False
    if looks == self.looks:
      self.s.bases[key] = found

  def _note(self, text):
    self.s.message = text

  def _failed(self, text):
    raise RuntimeError(text)

  # input
  def handle(self, ev):
    """False when it is time to quit."""
    s = self.s
    if ev[0] in ("click", "hover"):
      act = self.frame.at(ev[2], ev[1])
      if ev[0] == "hover":
        self.s.pointed = act
        if act and act[0] in ("repo", "brick") and s.view == "wall":
          s.hot = act
        elif act and act[0] == "row":
          s.row = act[1]
      elif act == ("quit",):
        return False
      elif act:
        s.message = ""
        self._click(act)
    elif ev[0] == "wheel" and s.view == "tree":
      s.move(3 * ev[1])
    elif ev[0] == "wheel" and s.view == "wall":
      s.step(ev[1])
    elif ev[0] == "wheel" and s.view == "help":
      s.scroll_help(3 * ev[1])
    elif ev[0] == "key":
      s.message = ""
      return self._key(ev[1])
    return ev[0] != "eof"

  def _click(self, act):
    s = self.s
    if act[0] == "url":
      self.browse(act[1])
    elif act[0] == "repo":
      s.zoom(act[1])
    elif act[0] == "brick":
      s.zoom(act[1], act[2], act[3])
    elif act[0] == "row":
      s.row = act[1]
    elif act[0] == "lazygit":
      self.open_lazygit()
    elif act[0] == "help":
      s.view, s.under, s.help_top = "help", s.view, 0
    elif act[0] == "back":
      s.view = s.under if s.view == "help" else "wall"

  def _key(self, k):
    s = self.s
    if k in ("q", "ctrl-c"):
      return False
    if s.view == "scan":
      return k != "esc"
    scrolls = {"up": -1, "k": -1, "down": 1, "j": 1, "pgup": -s.help_page, "pgdn": s.help_page,
               "home": -10 ** 6, "g": -10 ** 6, "end": 10 ** 6, "G": 10 ** 6}
    if s.view == "help" and k in scrolls:
      s.scroll_help(scrolls[k])
    elif k == "?" or s.view == "help":
      self._click(("back",) if s.view == "help" else ("help",))
    elif k == "ctrl-r":
      self.deck.ask()
      if not s.busy:
        self.start(fresh=True)
    elif k == "ctrl-g":
      self.open_lazygit()
    elif s.view == "tree":
      self._tree_key(k)
    elif k == "esc":
      return False
    elif k in ("down", "right", "tab"):
      s.step(1)
    elif k in ("up", "left", "btab"):
      s.step(-1)
    elif k == "enter" and s.hot:
      self._click(s.hot)
    elif len(k) == 1 and k.isalpha():
      r = next((r for r in s.repos if r["key"] == k.upper()), None)
      if r:
        s.zoom(r["path"])
    return True

  def _tree_key(self, k):
    s = self.s
    page = max(1, s.height - 1)
    moves = {"up": -1, "k": -1, "down": 1, "j": 1, "pgup": -page, "pgdn": page, "home": -10 ** 6, "g": -10 ** 6, "end": 10 ** 6, "G": 10 ** 6}
    if k in moves:
      s.move(moves[k])
    elif k in ("esc", "left", "h", "backspace"):
      s.view = "wall"
    elif k in ("tab", "btab"):
      work = [r["path"] for r in s.repos if views.on_wall(r)]
      if work:
        at = work.index(s.open) if s.open in work else -1
        s.zoom(work[(at + (1 if k == "tab" else -1)) % len(work)])
    elif k in ("enter", "o"):
      r, b = s.repo_at(s.open), s.current() or {}
      pr = b.get("pr") or b.get("merged")
      url = pr["url"] if pr else views.branch_url(r, b) if b.get("up") and r["web"] else r["web"]
      if url:
        self.browse(url)
      else:
        s.message = "no web page"
    elif k == "y":
      r, b = s.repo_at(s.open), s.current() or {}
      where = b.get("tree") or b.get("path") or (os.path.join(os.path.dirname(r["path"]), b["name"]) if b.get("kind") == "ignored" else r["path"])
      self.copy(where, "copied %s" % views.home(where))

  def _selected(self):
    """(repo, item or None) that a key acts on."""
    s = self.s
    if s.view == "tree":
      return s.repo_at(s.open), s.current()
    hot = s.hot or (s.shown and ("repo", s.shown[0]))
    r = s.repo_at(hot[1]) if hot else None
    b = next((b for b in r["bricks"] if views.ident(b) == hot[2:]), None) if r and hot[0] == "brick" else None
    return r, b

  def open_lazygit(self):
    s = self.s
    command = s.lazygit = lazygit_command()
    r, b = self._selected()
    folder = checkout(r, b) if r else ""
    if not command:
      s.message = "lazygit is not installed"
    elif not folder:
      s.message = "no checkout to open lazygit in"
    else:
      s.message = self.aside(lambda: run_lazygit(command, folder))
      self.pump()  # what arrived meanwhile
      self.start()  # it may have changed anything

  def browse(self, url):
    if not url.startswith("https://"):
      return
    if os.environ.get("SSH_CONNECTION"):  # a browser here would open on the wrong machine
      return self.copy(url, "link copied")
    try:
      subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", url], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
      self.copy(url, "link copied")

  def copy(self, text, message):
    self.raw.append("\033]52;c;%s\a" % base64.b64encode(os.fsencode(text)).decode())
    self.s.message = message

  # frames
  def draw(self, w, h):
    self.s.now = time.time()
    self.s.g = glyphs.Glyphs(glyphs.tier(self.s.tier, w))
    self.frame = views.draw(self.s, w, h)
    self._wonder()
    return self.frame

  def patience(self):
    """Seconds until the screen has to change by itself, or swarmdeck is to be asked again."""
    s, again = self.s, self.deck.poll()
    if s.view == "scan":
      return .1 if s.g.tier == "nerd" else 1
    every = self.conf.number("refresh")
    if every and not s.busy:
      if time.time() - s.seen >= every:
        self.start()
      again = min(again, every)
    key, since = self.resting
    if key and not self.asking and key not in s.bases:
      again = min(again, max(.01, since + REST - time.monotonic()))
    # the loading sign turns on the wall as often as the scan view's eye, and only while it has something to say
    return .1 if s.view == "wall" and s.g.tier == "nerd" and views.proving(s.repos) else again



def run(app):
  """Until the user quits. Gives the exit status, or None when there was nothing to show."""
  try:
    return _loop(app)
  except OSError as e:
    if e.errno in (errno.EIO, errno.EPIPE, errno.ENXIO, errno.EBADF):
      return 129  # the terminal is gone
    raise
  finally:
    app.deck.stop()


def _loop(app):
  with term.Terminal() as t:
    app.wake = t.wake
    app.start()
    size, last = None, []

    def aside(run):
      nonlocal size
      size = None  # everything has to be drawn again
      return t.aside(run)
    app.aside = aside
    while True:
      app.pump()
      if not app.s.repos and app.s.view == "wall":
        return None  # nothing found, the caller says so
      w, h = t.size()
      colours = palette.load(app.conf)
      lines = app.draw(w, h).lines(colours)
      if (w, h) != size:
        size, last = (w, h), []
        t.write("\033[0m\033[2J")
      # only what changed, or a moving mouse floods a slow line
      out = "".join("\033[%d;1H%s" % (i + 1, line) for i, line in enumerate(lines) if i >= len(last) or line != last[i])
      last = lines
      out = "".join(app.raw) + ("\033[?2026h%s\033[?2026l" % out if out else "")
      app.raw = []
      if out:
        t.write(out)
      for ev in t.wait(app.patience()):
        if not app.handle(ev):
          return 0
        if size is None:
          break  # the rest was meant for a screen that is gone
