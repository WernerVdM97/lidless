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

from . import act, deck, github, glyphs, landed, palette, popup, remotes, report, repos, sweep, term, views
from .glyphs import spinner
from .views import LOOKING, checkout

KEYS = "ABCDEFGHIJKLMNOPRSTUVWXYZ"  # without Q, which quits
# seconds in which a Tab after a click is the other half of a double tap, as a phone sends it, and a click after one that
# changed the view the other half of a double click
TWICE = .4
HELD = 1  # a y this soon after one that answered nothing is the same key still held down, and a click no more than a double one
AT_ONCE = .3  # seconds that quitting may wait for an item without a word
# seconds in which results that have just come up close on nothing, and a question has no yes: the key was meant for what
# was there before
UNREAD = .5
REST = .15  # seconds a selection has to hold still before git is asked about it


def lazygit_command():
  return os.environ.get("LIDLESS_LAZYGIT") or shutil.which("lazygit")


def web_page(r, b):
  """The web page of an item itself, "" without one."""
  pull = b.get("pr") or b.get("merged")
  return pull["url"] if pull else views.branch_url(r, b) if b.get("up") and r["web"] else ""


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


def say(text):
  """A line on the normal screen, which may be gone."""
  try:
    print("lidless: " + glyphs.clean(text.replace("\n", " ")), file=sys.stderr, flush=True)
  except (OSError, ValueError):
    pass


def wait_out(worker, words, tier):
  """Say what is waited for, behind a sign, until the worker is done. It turns on a terminal that has the line on one row:
  a longer one cannot be written over."""
  sign = lambda: glyphs.spinner(time.time(), tier)
  line = "%s %s" % (sign(), words)
  try:
    turns = tier == "nerd" and sys.stderr.isatty() and len("lidless: ") + glyphs.cells(line) < shutil.get_terminal_size().columns
  except (OSError, ValueError):
    turns = False
  if not turns:
    say(line)
    return worker.join()
  try:
    sys.stderr.write("lidless: " + glyphs.clean(line))
    try:
      while worker.is_alive():
        sys.stderr.write("\r\033[%dC%s" % (len("lidless: "), sign()))  # over the sign alone
        sys.stderr.flush()
        worker.join(popup.FRAME_S)
    finally:  # also on a ctrl-c, which ends the wait
      sys.stderr.write("\n")
      sys.stderr.flush()
  except (OSError, ValueError):  # the screen is gone, the work goes on
    worker.join()


class State:
  def __init__(self, conf, tier="auto"):
    self.conf, self.tier, self.g = conf, tier, glyphs.Glyphs("nerd")
    self.stale = conf.number("stale_days", 1)
    self.repos, self.view, self.under = [], "scan", "wall"
    self.hot, self.open, self.shown = None, "", []
    # what lies under the pointer; the item it was on last; the clicked item, which is the selected one then. Items
    # are the actions of a frame, which name them: their places change when an answer comes
    self.pointed = self.hover = self.pin = None
    self.seat = 0  # the columns kept before every name of the wall for the repo's face
    self.lazygit = None  # the command, where there is one
    self.rows, self.row, self.top, self.height = [], 0, 0, 10
    self.help_top, self.help_max, self.help_page = 0, 0, 1  # the last two are of the frame drawn
    self.busy, self.found, self.partial, self.total, self.scanned = False, [], {}, 0, 0
    self.asking = False  # GitHub, from the start of a scan until its last answer is in
    self.now = self.seen = time.time()
    self.message = ""
    # the message of a look that runs, which gets a spinner; whether the frame has one, and so has to turn
    self.reading, self.spin = "", False
    self.sizing = set()  # the repos of this scan whose ignored files are still being weighed
    # does swarmdeck still owe its first answer; has the footer waited long enough for a sign where a value will stand
    self.deck, self.late = lambda: False, lambda key: True
    # want: what the footer drawn needs, (key, ts, bases) of `repos.fork`. bases: {key: its answer}, of this scan
    self.want, self.bases = None, {}
    self.box = None  # over the view: a popup.Ask, Busy or Done, which gets every key and click
    self.page = None  # the sweep.Page of the view "clean", also while the help lies over it

  def sign(self, words=""):
    """The spinner before what is waited for, and the short frames it turns in: never one without the other."""
    self.spin = True
    return (spinner(self.now, self.g.tier) + " " + words).rstrip()

  def repo_at(self, path):
    return next((r for r in self.repos if r["path"] == path), None)

  def current(self):
    b = self.rows[self.row] if self.row < len(self.rows) else None
    return b if isinstance(b, dict) else None

  def zoom(self, path, kind="", name=""):
    r = self.repo_at(path)
    if r:
      self.view, self.open, self.top = "tree", path, 0
      self.pin = self.hover = None
      self.hot = ("repo", path)
      self.list(kind, name)

  def find(self, act):
    """(repo, item) of an action that names one, or None when it is gone. The item is None for a repo and for the brick
    of its stashes."""
    r = self.repo_at(act[1])
    if not r or act[0] == "repo":
      return r and (r, None)
    if act[0] == "item":  # of the page that clears: by its commit, and what is in the trash is none of the scan
      if act[2] == "trash":
        return (r, None) if self.page and act[1:] in self.page.lines else None
      if act[2] == "tree":
        return next(((r, t) for t in r["trees"] if (t["path"], t["oid"]) == act[3:]), None)
      return next(((r, b) for b in r["stashes"] if b["oid"] == act[4]) if act[2] == "stash" else
                  ((r, b) for b in r["branches"] if (b["name"], b["oid"]) == act[3:]), None)
    if act[0] == "brick" and act[2] == "stash":
      return (r, None) if r["stashes"] else None
    items = r["bricks"] if act[0] == "brick" else [b for b in views.rows(r) if isinstance(b, dict)]
    return next(((r, b) for b in items if views.ident(b) == act[2:]), None)

  def chosen(self):
    """The selected item. None without any repo."""
    if self.view == "tree":
      b = self.current()
      return ("row", self.open) + views.ident(b) if b else ("repo", self.open)
    if self.view == "clean":
      at = self.page.at and ("item",) + self.page.at
      return at if at and self.find(at) else ("repo", at[1] if at else self.page.only or self.repos[0]["path"])
    hot = self.hot if self.hot and self.repo_at(self.hot[1]) else self.shown and ("repo", self.shown[0])
    return hot and (hot if self.find(hot) else ("repo", hot[1])) or None

  def shows(self):
    """The item in the footer, which keys and buttons act on: the selected one, or while nothing is pinned the one
    hovered over since the last key."""
    return self.hover if self.hover and not self.pin and self.find(self.hover) else self.chosen()

  def select(self, act, pin=False):
    if act[0] == "row":
      self.row = next((i for i, b in enumerate(self.rows) if isinstance(b, dict) and views.ident(b) == act[2:]), self.row)
    else:
      self.hot = act
    self.pin, self.hover = act if pin else None, None

  def settle(self):
    """Let go of what is gone."""
    self.pin, self.hover = (act if act and self.find(act) else None for act in (self.pin, self.hover))
    if self.hot and self.repo_at(self.hot[1]) and not self.find(self.hot):
      self.hot = ("repo", self.hot[1])

  def list(self, kind="", name=""):
    """Rebuild the tree's lines and stand on the named one, else on the first."""
    self.rows = views.rows(self.repo_at(self.open))
    items = [i for i, b in enumerate(self.rows) if isinstance(b, dict)]
    self.row = next((i for i in items if self.rows[i]["kind"] == kind and name in ("", views.ident(self.rows[i])[1])), items[0] if items else 0)

  def move(self, by):
    self.pin = self.hover = None
    items = [i for i, b in enumerate(self.rows) if isinstance(b, dict)]
    if items:
      at = items.index(self.row) if self.row in items else 0
      self.row = items[min(max(at + by, 0), len(items) - 1)]

  def keep_in_view(self):
    # the first item brings its heading along, but not while pinned: a click must not move what it hit
    first = None if self.pin else next((i for i, b in enumerate(self.rows) if isinstance(b, dict)), 0)
    self.top = max(self.top, self.row - self.height + 1)
    self.top = min(self.top, 0 if self.row == first else self.row, max(0, len(self.rows) - self.height))

  def scroll_help(self, by):
    self.help_top = min(max(self.help_top + by, 0), self.help_max)

  def step(self, by):
    """Next or previous repo on the wall."""
    self.pin = self.hover = None
    if self.shown:
      at = self.shown.index(self.hot[1]) if self.hot and self.hot[1] in self.shown else -1 if by > 0 else 0
      self.hot = ("repo", self.shown[(at + by) % len(self.shown)])


class Rest:
  """When to ask git about what the footer shows: once it has rested on it, and never two at a time."""
  def __init__(self):
    self.key, self.since, self.busy = None, 0, False

  def due(self, key, known):
    if key != self.key:
      self.key, self.since = key, time.monotonic()
    return bool(key) and not self.busy and key not in known and time.monotonic() - self.since >= REST

  def late(self, key):
    """What comes within a rest after it was asked for gets no sign, which would only flicker."""
    return key == self.key and time.monotonic() - self.since >= 2 * REST

  def wait(self, known):
    """Seconds until then, when there is something to ask, or a sign that the answer is still out."""
    if not self.key or self.key in known:
      return 1e9
    waited = time.monotonic() - self.since
    if not self.busy:
      return max(.01, REST - waited)
    return max(.01, 2 * REST - waited) if waited < 2 * REST else 1e9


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
    self.agents, self.faces = [], {}  # as swarmdeck last told
    # of no run: a rescan keeps them
    self.deck = deck.Deck(lambda got: self._post(None, "agents", got), drawn=lambda got: self._post(None, "faces", got),
                          answered=lambda: self.wake())
    self.frame, self.drawn = None, None  # the last one, and its (view, repo)
    self._tap = None  # the last click: (what it pinned or None, when), until a key follows
    self._turned = None  # the last click that changed the view or a box: (where, when), until a key follows
    self.size, self.unwritten = None, False  # of the window whose question can be read, and is a box not on the terminal yet
    self._early = self._hasty = float("-inf")  # when a y last answered nothing, and when a click on the yes did
    self.askers, self.over = set(), False  # what waits for an answer of swarmdeck beside `deck`; has lidless ended
    # the look the bases belong to, and the questions about the item in the footer: its base, the files it dropped
    self.looks, self.fork, self.files = 0, Rest(), Rest()
    self.s.deck, self.s.late = self.deck.waiting, self.fork.late
    # the worktree under the cursor of the page that clears, and the read `y` waits for: [its line, is it still wanted]
    self.on, self.copying = None, None
    # the work after a yes: its job, its thread, what came of each, the words for what runs, and since when the box is there
    self.job, self.worker, self.told, self.running, self.boxed = None, None, [], None, None
    self.stopped = float("-inf")  # when the hint was tapped; the clock may start at 0 with the process

  # threads
  def start(self, fresh=False):
    s = self.s
    self.run_id += 1
    s.busy, s.found, s.partial, s.scanned = True, [], {}, 0  # the total stays until there is a new one
    s.sizing = set()
    s.asking = self.use_github
    threading.Thread(target=self._work, args=(self.run_id, fresh), daemon=True).start()

  def _post(self, run_id, *message):
    self.inbox.put((run_id,) + message)
    self.wake()

  def _work(self, run_id, fresh):
    post = lambda *m: self._post(run_id, *m)
    try:
      found = repos.discover(self.roots, self.conf.number("depth"), self.conf.items("skip"))
      post("found", [(f.path, f.name) for f in found])
      emails, rs, said = self.conf.items("emails"), [], remotes.known(self.s.stale)
      for _, r in repos.each(lambda f: repos.scan(f, emails, said.get(f.path)), found):
        rs.append(repos.snapshot(r))
        post("scanned", r)
      both = Answers(rs, self._known(rs) if self.use_github else {}, landed.known(rs))
      asked = [r for r in rs if repos.asked(r)]
      post("sizing", [r["path"] for r in rs])
      post("done", both.first(), [r["path"] for r in asked if r["path"] not in both.proofs])
      threading.Thread(target=self._prove, args=(run_id, post, both, asked), daemon=True).start()
      if self.use_github:
        threading.Thread(target=self._ask_github, args=(post, both, fresh), daemon=True).start()
      for r, got in repos.each(repos.sizes, rs, 4):
        post("sized", r["path"], got)
    except Exception as e:  # a bug here must not look like a clean machine
      post("failed", "%s: %s" % (type(e).__name__, e))

  def _wonder(self):
    """Ask where the branch in the footer forked, once the footer rests on it, and never two at a time."""
    want, page = self.s.want, self.s.page
    if self.fork.due(want and want[0], self.s.bases):
      self.fork.busy = True
      threading.Thread(target=self._ask_base, args=(self.looks,) + want, daemon=True).start()
    key = page.want if page and self.s.view == "clean" else None
    if self.files.due(key, page.files if page else ()):
      self.files.busy = True
      threading.Thread(target=self._ask_files, args=(self.looks, page.lines[key], sweep.near(self.s.repos)), daemon=True).start()

  def _ask_base(self, looks, key, ts, bases):
    found = None
    try:
      found = repos.fork(key[0], key[1], ts, bases)
    finally:  # also then, or nothing would be asked again
      self._post(None, "base", looks, key, found)

  def _ask_files(self, looks, line, near):
    self._post(None, "dropped", looks, line["key"], sweep.dropped(line, near))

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
    finally:
      post("asked")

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

  # fetching
  def ask_fetch(self):
    """Open the question. What there is to ask is read off the drawing thread, until then there is no yes to it."""
    s = self.s
    box = popup.Ask("fetch all", "Fetch all repos?", ["looking at what to ask"], None, ready=False, rows=report.rows(self._room()))
    self._show(box)
    threading.Thread(target=self._plan, args=(box, [repos.snapshot(r) for r in s.repos]), daemon=True).start()

  def _begin(self, job, running, box, work, *args):
    """Work after a yes, under a box that says how far it is. running: gives the words for what runs."""
    self.job, self.running, self.told = job, running, []
    self._show(box)
    self.worker = threading.Thread(target=work, args=(job,) + args, daemon=True)
    self.worker.start()

  def _show(self, box):
    self.s.box, self.s.pointed, self.boxed = box, None, None  # when it was drawn first

  def _room(self):
    """The cells of a line in a question, on the screen as it was last drawn."""
    return popup.room(self.frame.w if self.frame else popup.MAX_W + 2)

  def _plan(self, box, rs):
    try:
      plans = act.plans(rs)
      self._post(None, "planned", box, report.question(plans, lambda: self._fetch([r for r, what in plans if not what["left_out"]])))
    except Exception as e:
      self._post(None, "planned", box, popup.Done("nothing was fetched", ["%s: %s" % (type(e).__name__, e)]))

  def _planned(self, box, question):
    if self.s.box is box:  # else it was answered with a no
      pointed, question.after = self.s.pointed, box
      self._show(question)
      self.s.pointed = pointed  # the no under the pointer has not moved

  def _fetch(self, rs):
    """After a yes, and only then."""
    job, names = act.job(), {r["path"]: r["name"] for r in rs}
    self._begin(job, lambda: [names[p] for p in job.running()], popup.Busy("fetching", len(rs)), self._fetching, rs)

  def _fetching(self, job, rs):
    by, error = {r["path"]: r for r in rs}, ""

    def tell(answer):
      remotes.keep(answer)
      self._post(None, "told", report.Told(by[answer["path"]], answer))

    try:
      act.fetch_all(rs, tell, job)
    except Exception as e:
      error = "%s: %s" % (type(e).__name__, e)
    finally:
      self._post(None, "fetched", error)

  def _told(self, told, failed=None):
    self.told.append(told)
    self.s.box.done += 1
    self.s.box.failed += bool(told.failed or told.left_out) if failed is None else failed

  def _fetched(self, error):
    self._show(report.results(self.told, error))
    self.job = None
    self.start(fresh=True)

  def _stop(self):
    """The first time what waits is dropped, the second time what runs is ended too, if the job can."""
    if not self.s.box.stopping:
      self.s.box.stopping = True
      self.job.stop.set()
    elif self.job.end:  # it waits for git to go
      threading.Thread(target=self.job.end, daemon=True).start()

  def end(self):
    """For every way out: takes git with it, and gives the log a moment to say what was cut short."""
    if self.job and not isinstance(self.job, sweep.Job) and self.job.running():  # git takes a moment to go
      say("%s stopping what runs" % glyphs.spinner(0, "plain"))
    act.end()
    if isinstance(self.job, sweep.Job):
      self.job.stop.set()
    if self.worker:
      self.worker.join(1)

  def finish(self):
    """After the user has quit: the item that is being removed comes to its end first, and no other begins. What nobody can
    read on the page any more goes to the normal screen."""
    if not isinstance(self.job, sweep.Job):
      return
    self.job.stop.set()
    try:
      self.worker.join(AT_ONCE)
      if self.worker.is_alive():
        wait_out(self.worker, "waiting until %s is done, ctrl-c ends the wait" % (", ".join(self.job.now) or "it"), self.s.g.tier)
    except KeyboardInterrupt:
      if not self.job.ended:  # Python up to 3.12 may say that a thread is done once its join was interrupted
        for line in sweep.left_alone(self.job):
          say(line)
      raise
    error = ""
    while not self.inbox.empty():
      _, kind, *rest = self.inbox.get()
      if kind == "told":
        self.told.append(rest[0])
      elif kind == "cleaned":
        error = rest[2]
    for line in sweep.open_ends(self.told, self.s.box.total, error, undo=True):
      say(line)

  # clearing
  def open_page(self):
    """The page that clears: for the open repo, or for all of the wall."""
    s = self.s
    s.page = sweep.Page(s.open if s.view == "tree" else "", s.view, lambda d: sweep.in_use(d, self.agents))
    s.page.due = {r["path"] for r in s.page.scope(s.repos)}
    s.view, s.pin, s.hover = "clean", None, None

  def _look(self):
    """Read what the page shows where that has changed, one look at a time."""
    page = self.s.page
    if page and page.due and not page.reading and not page.over:
      rs = [repos.snapshot(r) for r in page.scope(self.s.repos) if r["path"] in page.due]
      page.reading, page.due = True, set()
      threading.Thread(target=self._looking, args=(page, page.turn, rs), daemon=True).start()

  def _looking(self, page, turn, rs):
    got = {}
    try:
      got.update((r["path"], found) for r, found in repos.each(sweep.look, rs, 4))
    finally:
      self._post(None, "looked", page, turn, got)

  def _looked(self, page, turn, got):
    page.reading = False
    page.take(got, turn, self.s.repos)

  def _dropped(self, looks, key, files):
    self.files.busy = False
    if looks == self.looks and self.s.page:
      self.s.page.read(key, files, self.s.repos)

  def _who(self):
    """The agents swarmdeck names by now, None when it is there but does not answer. Never on the drawing thread."""
    asker = deck.Deck(None)
    self.askers.add(asker)  # before the look at `over`, so that `hush` or this one stops it
    if self.over:
      asker.stop()
    try:
      return asker.who()
    finally:
      self.askers.discard(asker)

  def hush(self):
    """lidless ends, and every swd that it has asked with it."""
    self.over = True
    for asker in [self.deck] + list(self.askers):
      asker.stop()

  def _used(self, folder, agents, said=False):
    """Why a folder is in use. agents: what `_who` gave. said: does the question say that swarmdeck gave no answer."""
    return sweep.in_use(folder, self.agents + (agents or [])) or (sweep.MUTE if agents is None and not said else "")

  def ask_clean(self):
    """The question about what is ticked. Each is looked at once more before it is named, and until then there is no yes."""
    s, page = self.s, self.s.page
    lines = page.chosen()
    if not lines:
      s.message = "nothing is ticked"
      return
    room = self._room()
    box = popup.Ask("clear", sweep.ask(lines), ["looking once more whether it may go"], None, ready=False,
                    rows=sweep.rows(lines, page.files, room), vague=sweep.unread(lines, page.files) > 0)
    self._show(box)
    args = box, page, lines, dict(page.files), room, sweep.near(s.repos), set(page.again)
    threading.Thread(target=self._judge, args=args, daemon=True).start()

  def _judge(self, box, page, lines, files, room, near=(), again=()):
    off = lambda: self.s.box is not box  # a no: what is not begun yet nobody waits for
    try:
      if off():
        return
      olds = sweep.again([line for line in lines if "entry" in line])
      items = [line for line in lines if "item" in line]
      agents = self._who() if any(line["item"]["kind"] == "tree" for line in items) else []  # one answer for all of them
      used = lambda folder: self._used(folder, agents, True)
      until = time.monotonic() + sweep.LOOK_S  # one that stayed gets its time, or the same repo is missed again
      judge = lambda line: off() or sweep.judge(line, files.get(line["key"]), near, used, float("inf") if line["key"] in again else until)
      done = dict(repos.each(lambda i: judge(items[i]), range(len(items)), 4))
      if off():
        return
      got = [(line, done[i]) for i, line in enumerate(items)]
      self._post(None, "judged", box, page, got, sweep.question(got, olds, lambda todo: self._clean(todo, mute=agents is None), room, agents is None))
    except Exception as e:
      self._post(None, "judged", box, page, [], popup.Done("nothing was removed", ["%s: %s" % (type(e).__name__, e)]))

  def _judged(self, box, page, got, question):
    page.judged(got, self.s.repos)
    self._planned(box, question)

  def _clean(self, todo, title="removing", mute=False):
    """After a yes, and only then, but for what is put back. todo: see `sweep.work`. mute: did the question say that
    swarmdeck does not answer."""
    job = sweep.Job()
    self._begin(job, job.running, popup.Busy(title, len(todo), bad="not", hints=sweep.HINTS), self._cleaning, todo, sweep.near(self.s.repos), mute)

  def _cleaning(self, job, todo, near=(), mute=False):
    error, trash = "", {}
    try:
      sweep.work(todo, job, lambda *one: self._post(None, "told", one, not one[2]["done"]), near, lambda folder: self._used(folder, self._who(), mute))
      for path, name in {line["key"][0]: line["at"] for _, line in todo}.items():
        try:
          trash[path] = sweep.removed(path, name)
        except Exception:
          pass  # the look after the scan says what is wrong
    except Exception as e:
      error = "%s: %s" % (type(e).__name__, e)
    finally:
      job.ended = True
      self._post(None, "cleaned", len(todo), trash, error)

  def _cleaned(self, total, trash, error):
    if self.s.page:
      self.s.page.went(self.told, trash, self.s.repos)
    gone = sweep.undoing(self.told, trash)
    self._show(sweep.results(self.told, total, error, (lambda: self._put_back(gone)) if gone else None))
    self.job = None
    self.start()

  def put_back(self, key):
    """What was removed, back again. It only adds, so there is no question."""
    line = self.s.page.lines.get(key)
    if line and "entry" in line:
      self._put_back([line])
    else:
      self.s.message = "select one below REMOVED first"

  def _put_back(self, lines):
    self._clean([("restore", line) for line in lines], "putting back")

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
        for k in ("ci", "ci_on", "prs", "mine", "fail"):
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
    deck.assign(s.repos, self.agents, self.faces)
    self.deck.know([r["path"] for r in s.repos])
    s.bases, self.looks, self.fork.key = {}, self.looks + 1, None
    if s.view == "scan":
      s.view = "wall"
    if s.hot and not s.repo_at(s.hot[1]):
      s.hot = None
    if s.open and not s.repo_at(s.open):
      s.open, s.under = "", "wall"
      s.view = "wall" if s.view == "tree" else s.view
    if s.page:
      if not s.repos or s.page.only and not s.repo_at(s.page.only):
        s.view, s.under, s.page, s.reading = "wall" if s.view == "clean" else s.view, "wall", None, ""
      else:
        s.page.scanned(s.repos)
    self._relist()
    if s.repos and not s.hot:
      s.hot = ("repo", next((r["path"] for r in s.repos if views.on_wall(r)), s.repos[0]["path"]))

  def _relist(self):
    s = self.s
    if s.open:
      b = s.current()
      s.list(*(views.ident(b) if b else ()))
    s.settle()

  def _sizing(self, paths):
    self.s.sizing = set(paths)

  def _sized(self, path, got):
    self.s.sizing.discard(path)
    r = self.s.repo_at(path)
    if r:
      r["ignored"] = got
      self._relist()

  def _answer(self, path, data, counts, proofs):
    r = self.s.repo_at(path)
    if r:
      github.apply(r, data, counts, proofs)
      self._relist()
      if self.s.page and self.s.page.scope([r]):
        self.s.page.due.add(path)

  def _agents(self, agents):
    self.agents = agents
    deck.assign(self.s.repos, agents, self.faces)
    if self.s.page:
      self.s.page.lay(self.s.repos)

  def _faces(self, faces):
    self.faces = faces
    deck.assign(self.s.repos, self.agents, faces)

  def _base(self, looks, key, found):
    self.fork.busy = False
    if looks == self.looks:
      self.s.bases[key] = found

  def _asked(self):
    self.s.asking = False

  def _note(self, text):
    self.s.message = text

  def _failed(self, text):
    raise RuntimeError(text)

  # input
  def handle(self, ev):
    """False when it is time to quit."""
    s = self.s
    if s.box:
      return self._answer_box(ev)
    if ev[0] in ("click", "hover"):
      # an earlier event may have opened another view, whose places nobody has seen yet
      act = self.frame.at(ev[2], ev[1]) if self.drawn == self._here() else None
      if ev[0] == "hover":
        s.pointed = act
        if act and act[0] in ("repo", "brick", "row", "item"):
          s.hover = act
        elif s.pin:
          s.hover = None  # without a pin the footer keeps it, so that its buttons can be reached
        return True
      now = time.monotonic()
      self._tap = None, now
      if self._again(ev, now):
        return True
      if act == ("quit",):
        return False
      elif act:
        s.message, was = "", (self._here(), s.box)
        self._click(act)
        self._turned = (ev[1:], now) if (self._here(), s.box) != was else None
    elif ev[0] == "wheel" and s.view == "tree":
      s.move(3 * ev[1])
    elif ev[0] == "wheel" and s.view == "clean":
      s.hover = None
      s.page.move(3 * ev[1])
    elif ev[0] == "wheel" and s.view == "wall":
      s.step(ev[1])
    elif ev[0] == "wheel" and s.view == "help":
      s.scroll_help(3 * ev[1])
    elif ev[0] == "key":
      tap, self._tap = self._tap, None
      if ev[1] == "tab" and tap and time.monotonic() - tap[1] < TWICE:
        if tap[0] and tap[0] == s.pin:
          self._open(tap[0])
        return True  # whatever else was tapped twice has had its click
      s.message, self._turned = "", None
      return self._key(ev[1])
    return ev[0] != "eof"

  def _again(self, ev, now):
    """Is this the second half of a double click, whose first half did it all?"""
    return bool(self._turned) and self._turned[0] == ev[1:] and now - self._turned[1] < TWICE

  def _here(self):
    """What a click is meant for."""
    return self.s.view, self.s.open, self.s.page and self.s.page.only

  def _answer_box(self, ev):
    """What is under a box gets nothing of this. False when it is time to quit."""
    s, box, now = self.s, self.s.box, time.monotonic()
    if ev in (("key", "ctrl-c"), ("eof",)):
      return False
    if ev[0] == "hover":
      s.pointed = self.frame.at(ev[2], ev[1]) if self.boxed else None
    if ev[0] == "click":
      self._tap = None, now
      if self._again(ev, now):
        return True
    elif ev[0] == "key":
      tap, self._tap = self._tap, None
      if ev[1] == "tab" and tap and now - tap[1] < TWICE:
        return True  # the other half of a double tap
      self._turned = None
    if isinstance(box, popup.Ask):
      said, means = popup.answer(box, ev), popup.means_yes(box, ev)
      early = means and (not said or not self.boxed or now - self.boxed < UNREAD)  # nobody can have read the question
      if means == "y" and (early or now - self._early < HELD):
        self._early, said = now, None  # held down since before there was a question
      elif means == "click" and (early or now - self._hasty < HELD):
        self._hasty, said = now, None
      if said:
        box.action()
      elif said is False:
        self._show(None)
    elif isinstance(box, popup.Busy):
      if ev in (("key", "esc"), ("key", "q")):
        self._stop()
      elif ev[0] == "click" and self.frame.at(ev[2], ev[1]) == ("stop",) and now - self.stopped > TWICE:
        self.stopped = now
        self._stop()
    elif popup.closes(ev) and self.boxed and now - self.boxed > UNREAD:
      undo = box.undo and popup.undoes(ev, self.frame.at(ev[2], ev[1]) if ev[0] == "click" else None)
      self._show(None)
      if undo:
        box.undo()
      elif ev == ("key", "ctrl-f"):
        self.ask_fetch()
    if ev[0] == "click":
      self._turned = (ev[1:], now) if s.box is not box else None
    return True

  def _click(self, act):
    s = self.s
    if act[0] == "url":
      self.browse(act[1])
    elif act[0] in ("repo", "brick", "row"):
      if act == s.pin:
        self._open(act)
      elif s.find(act):
        s.select(act, True)
        self._tap = act, time.monotonic()
    elif act[0] == "open":
      self._open(act[1])
    elif act[0] == "copy":
      self._copy_path(act[1])
    elif act[0] == "lazygit":
      self.open_lazygit(act[1] if len(act) > 1 else None)  # the one at the top of a page names none
    elif act[0] == "fetch-all":
      self.ask_fetch()
    elif act[0] == "clear":
      self.open_page()
    elif act[0] == "item":
      if act[1:] in s.page.lines:
        s.page.at, s.page.still, s.hover = act[1:], True, None
        if act[2] != "trash" or s.page.may(act[1:]):
          s.message = s.page.tick(act[1:])
    elif act[0] == "tick":
      s.message = s.page.tick(act[1][1:])
    elif act[0] == "copy-command":
      self._copy_command(act[1])
    elif act[0] == "tick-all":
      s.page.tick_all()
    elif act[0] == "ask-clean":
      self.ask_clean()
    elif act[0] == "put-back":
      self.put_back(act[1][1:])
    elif act[0] == "key":  # a hint in the footer
      self._key(act[1])
    elif act[0] == "help":
      s.view, s.under, s.help_top = "help", s.view, 0
    elif act[0] == "back":
      if s.view == "help":
        s.view = s.under
      else:
        self._leave()

  def _leave(self):
    """From a repo's page to the wall, and from the one that clears to where it was opened."""
    s = self.s
    s.view, s.page = s.page.under if s.view == "clean" and (s.page.under != "tree" or s.open) else "wall", None
    s.pin = s.hover = None
    s.reading = ""  # what that look finds is of no use any more

  def _open(self, act):
    """What a second click does: from the wall the repo's page, there the web page of that very line."""
    s, found = self.s, self.s.find(act)
    if not found:
      return
    if s.view == "wall":
      return s.zoom(*act[1:])
    r, b = found
    url = web_page(r, b) if b else r["web"]
    if url:
      self.browse(url)
    else:
      s.message = "no web page"

  def _copy_path(self, act):
    found = self.s.find(act)
    if found:
      where = views.place(*found)
      room = self.frame.w - 6 - len("copied ")  # what views.footer has for a message
      self.copy(where, "copied %s" % views.tail(views.home(where), room))

  def _copy_command(self, act):
    """Of a worktree on the page that clears, or why there is none."""
    s = self.s
    if act[0] != "item" or act[2] != "tree":
      return
    key = act[1:]
    if self.copying:
      s.message = LOOKING
    elif key not in s.page.files:
      s.message = views.STILL
    elif not s.page.command(key):
      s.message = s.page.no_command(key)
    else:  # what is there may be hours old: only what a new read allows is copied
      self.copying, s.message, s.reading = [act, True], LOOKING, LOOKING
      threading.Thread(target=self._ask_copy, args=(self.looks, s.page, s.page.lines[key], sweep.near(s.repos)), daemon=True).start()

  def _ask_copy(self, looks, page, line, near):
    got = None
    try:
      got = sweep.dropped(line, near)
    finally:  # also then, or y would be dead from here on
      self._post(None, "copying", looks, page, line["key"], got)

  def _copying(self, looks, page, key, got):
    (act, wanted), self.copying = self.copying, None
    s = self.s
    s.reading = ""
    here = page is s.page and looks == self.looks
    was = here and page.files.get(key)
    if here:
      page.read(key, got, s.repos)
    if not (wanted and here) or s.box or s.view != "clean" or s.shows() != act:
      s.message = "nothing was copied: press y on its line again"
      return
    command = page.command(key)
    if not command:
      s.message = page.no_command(key)
    else:  # the sizes change by themselves
      same = lambda got: got and dict(got, sizes=None, repos=[p["path"] for p in got.get("repos", [])])
      self.copy(command, "copied the command" if same(got) == same(was) else "copied, but what goes along has changed")

  def _arrived(self):
    """A worktree that the cursor comes to rest on is read anew, or its footer would grow old on an open page."""
    s = self.s
    on = s.shows() if s.view == "clean" else None
    if self.copying and on != self.copying[0]:
      self.copying[1] = False
    if on != self.on:
      self.on = on
      if on and on[0] == "item" and on[2] == "tree":
        s.page.files.pop(on[1:], None)

  def _key(self, k):
    s = self.s
    if k in ("q", "ctrl-c"):
      return False
    if s.view == "scan":
      return k != "esc"
    scrolls = {"up": -1, "k": -1, "down": 1, "j": 1, "pgup": -s.help_page, "pgdn": s.help_page,
               "home": -10 ** 6, "g": -10 ** 6, "end": 10 ** 6, "G": 10 ** 6}
    if k == "ctrl-f":
      self.ask_fetch()
    elif s.view == "help" and k in scrolls:
      s.scroll_help(scrolls[k])
    elif k == "?" or s.view == "help":
      self._click(("back",) if s.view == "help" else ("help",))
    elif k == "ctrl-r":
      self.deck.ask()
      if not s.busy:
        self.start(fresh=True)
    elif k == "ctrl-g":
      self.open_lazygit()
    elif s.view == "clean":
      self._clean_key(k)
    elif k == "ctrl-x":
      self.open_page()
    elif k == "esc" and s.pin:
      s.pin = None
    elif s.view == "tree":
      self._tree_key(k)
    elif k == "esc":
      return False
    elif k in ("down", "right", "tab"):
      s.step(1)
    elif k in ("up", "left", "btab"):
      s.step(-1)
    elif k == "enter" and s.shows():
      self._open(s.shows())
    elif len(k) == 1 and k.isalpha():
      r = next((r for r in s.repos if r["key"] == k.upper()), None)
      if r:
        s.zoom(r["path"])
    return True

  def _clean_key(self, k):
    s, moves = self.s, self._moves(self.s.page.height)
    act = s.shows()
    if k in moves:
      s.hover = None
      s.page.move(moves[k])
    elif k in ("esc", "left", "h", "backspace"):
      self._leave()
    elif k == "space" and act[0] == "item":
      s.message = s.page.tick(act[1:])
    elif k == "a":
      s.page.tick_all()
    elif k == "enter":
      self.ask_clean()
    elif k == "u":
      self.put_back(act[1:])
    elif k == "y":
      self._copy_command(act)

  @staticmethod
  def _moves(height):
    page = max(1, height - 1)
    return {"up": -1, "k": -1, "down": 1, "j": 1, "pgup": -page, "pgdn": page, "home": -10 ** 6, "g": -10 ** 6, "end": 10 ** 6, "G": 10 ** 6}

  def _tree_key(self, k):
    s, moves = self.s, self._moves(self.s.height)
    if k in moves:
      s.move(moves[k])
    elif k in ("esc", "left", "h", "backspace"):
      self._leave()
    elif k in ("tab", "btab"):
      work = [r["path"] for r in s.repos if views.on_wall(r)]
      if work:
        at = work.index(s.open) if s.open in work else -1
        s.zoom(work[(at + (1 if k == "tab" else -1)) % len(work)])
    elif k in ("enter", "o"):
      r, b = s.find(s.shows())
      url = web_page(r, b or {}) or r["web"]
      if url:
        self.browse(url)
      else:
        s.message = "no web page"
    elif k == "y":
      self._copy_path(s.shows())

  def open_lazygit(self, act=None):
    """For the item a button names, else the one in the footer."""
    s = self.s
    act = act or s.shows()
    command = s.lazygit = lazygit_command()
    r, b = act and s.find(act) or (None, None)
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
    self._arrived()
    self.frame, self.drawn = views.draw(self.s, w, h), self._here()
    if self.s.box:
      self._draw_box(self.s.box)
    self._wonder()
    self._look()
    return self.frame

  def written(self):
    """The terminal has the frame, which may take it a while: only from here on can a box be read."""
    if self.unwritten and self.boxed:
      self.boxed = time.monotonic()
    self.unwritten = False

  def _draw_box(self, box):
    s = self.s
    if not self.boxed:
      self.boxed, self.unwritten = time.monotonic(), True
    if isinstance(box, popup.Ask):
      hot = time.monotonic() - max(self._early, self._hasty) < HELD
      box.held, box.hasty = hot and self._early >= self._hasty, hot and self._hasty > self._early
      popup.draw_ask(self.frame, box, s.pointed, s.now, s.g.tier, s.sign)
      size = (self.frame.w, self.frame.h) if "yes" in box.tiles else None
      if size != self.size:  # there is a yes now, or it has other words above it
        self.size, self.boxed, self.unwritten = size, time.monotonic(), True
    elif isinstance(box, popup.Busy):
      box.running = self.running()
      popup.draw_busy(self.frame, box, s.now, s.g.tier, s.sign)
    else:
      popup.draw_done(self.frame, box.title, box.lines, s.pointed, box.more, box.bad, box.after, box.hint, bool(box.undo))

  def patience(self):
    """Seconds until the screen has to change by itself, or swarmdeck is to be asked again."""
    s, again = self.s, self.deck.poll()
    if s.view == "scan":
      return .1 if s.g.tier == "nerd" else 1
    every = self.conf.number("refresh")
    if every and not (s.busy or s.asking):
      if time.time() - s.seen >= every:
        self.start()
      again = min(again, every)
    if isinstance(s.box, popup.Busy):
      return popup.FRAME_S if s.g.tier == "nerd" else 1  # the ring, or which repos it is at
    if isinstance(s.box, popup.Ask):
      again = min([again] + [max(.01, at + HELD - time.monotonic()) for at, on in ((self._early, s.box.held), (self._hasty, s.box.hasty)) if on])
    again = min(again, self.fork.wait(s.bases), self.files.wait(s.page.files if s.page else ()))
    return min(again, popup.FRAME_S) if s.spin and s.g.tier == "nerd" else again



def run(app):
  """Until the user quits. Gives the exit status, or None when there was nothing to show."""
  try:
    code = _loop(app)
    app.finish()
    return code
  except OSError as e:
    if e.errno in (errno.EIO, errno.EPIPE, errno.ENXIO, errno.EBADF):
      return 129  # the terminal is gone
    raise
  finally:
    try:
      app.end()
    finally:
      app.hush()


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
      app.written()
      for ev in t.wait(app.patience()):
        if not app.handle(ev):
          return 0
        if size is None:
          break  # the rest was meant for a screen that is gone
