"""The page that clears: what `clean.py` may remove, branches, stashes and worktrees, the ticks, the question before it
and what came of it.

`Page` is what is on it, `App` runs the threads. A line is an item for `clean.remove` or an entry of `clean.trash` with
what is drawn beside it. Its key names the repo, the kind, the name and the commit, never a place: a tick belongs to that,
and that is what `clean.remove` gets. A line of a worktree also has a command in its footer, to remove it by hand.
Nothing here writes, but `work`, which runs after a yes, or for `u`, which only adds.
"""
import itertools
import os
import shlex
import threading
import time

from . import clean, config, deck, popup, repos
from .canvas import Canvas
from .glyphs import cells, cut
from .glyphs import clean as plain
from .views import KINDS, STILL, about, ago, exit_button, follow, footer, many, pack, proving, scrollbar, since, tell

NAMES = 8  # as many dropped files as a question lists by name
# as many ignored files and folders as a question lists of one worktree, and in windows that are too low for that
NAMED = (12, 6), (6, 3), (3, 2), (1, 1)
MOST = 6  # as many names on the list of `clean_ignored` as it lists of all of them
MUTE = "swd does not answer: an agent may be at work in it"
LOOK_S, REST_S = 10, 2  # how long a question, for all its worktrees, and a footer look for sizes and repos
MAIN = "it is the main checkout: switch it to another branch"
UNTOLD = "whether it can go cannot be told"
GONE = "Ignored files do not come back."
WEAKER = "weaker proof: file by file, not as one change"
HINTS = "esc stops after this one", "stopping after this one"


# read off the drawing thread --------------------------------------------
def _key(item):
  """A stash has another number after a drop, and is known by its commit."""
  return item["repo"], item["kind"], "" if item["kind"] == "stash" else item["name"], item["oid"]


def look(r):
  """What the page shows of one repo, from a copy of its dict. Runs git."""
  path, out = r["path"], {"items": {}, "trees": {}, "barred": "", "trash": [], "errors": [], "others": 0}
  try:
    for item in clean.candidates([r]):
      b = next(b for b in r["branches"] + r["stashes"] if (b["kind"], b["name"], b["oid"]) == (item["kind"], item["name"], item["oid"]))
      # a commit that is in the list of stashes twice is one line: the first, whose number goes along
      out["items"].setdefault(_key(item), {"item": item, "key": _key(item), "ts": b["ts"], "letter": b["letter"], "at": r["name"],
                                           "name": b["subject"] if b["kind"] == "stash" else b["name"]})
    offered = {k[2] for k in out["items"] if k[1] == "branch"}
    out["trees"] = _trees(r, offered)
    listed = offered | {line["branch"] for line in out["trees"].values()}
    out["others"] = sum(b["clear"] and b["name"] not in listed for b in r["branches"])
    if out["items"] or out["trees"]:
      out["barred"] = clean.barred(path, time.time())
  except Exception as e:
    out["items"], out["trees"], out["errors"] = {}, {}, ["%s: what may go cannot be told: %s" % (r["name"], e)]
  try:
    out["trash"] = removed(path, r["name"])
  except Exception as e:
    if not r["error"]:  # else the wall says so
      out["errors"].append("%s: what was removed cannot be read: %s" % (r["name"], e))
  return out


def _trees(r, offered):
  """{key: line} of the worktrees that can go: a detached one that is clear, and one with a clear branch."""
  if r["error"]:
    return {}
  held = {t["branch"] for t in r["trees"] if t["path"]}
  on = [dict(b, tree="") for b in r["branches"] if b["clear"] and b["name"] in held and b["name"] not in offered]
  words = {i["name"]: (i["why"], i["exact"]) for i in clean.candidates([dict(r, branches=on, trees=[], stashes=[])])}
  main, out = next((t["path"] for t in r["trees"] if t["main"] and t["path"]), ""), {}
  for t in r["trees"]:
    proof = words.get(t["branch"]) if t["branch"] else clean.why_gone(r, t) if t["clear"] else None
    if t["path"] and proof:
      ts = next((b["ts"] for b in r["branches"] if b["name"] == t["branch"]), t["ts"])
      key = r["path"], "tree", t["path"], t["oid"]
      item = {"repo": r["path"], "kind": "tree", "name": t["path"], "oid": t["oid"], "branch": t["branch"], "main": main,
              "why": proof[0], "exact": proof[1]}
      out[key] = {"tree": t, "item": item, "key": key, "ts": ts, "name": os.path.basename(t["path"]), "at": r["name"],
                  "why": proof[0], "exact": proof[1], "branch": t["branch"], "main": main}
  return out


def removed(path, name):
  """The lines of what lies in the trash of a repo."""
  return [{"entry": e, "key": (path, "trash", e["folder"], e["kind"], e["name"]), "ts": e["at"], "at": name,
           "name": _called(e)} for e in clean.trash(path)]


def _called(e):
  if e["kind"] == "stash":
    return e["message"] or "stash " + e["oid"][:7]
  return e["kind"] == "tree" and os.path.basename(e["path"]) or e["name"]


def in_use(folder, agents):
  """Why a worktree is not to be removed for who is in its folder, or "". agents: as `deck.parse` gives them."""
  try:
    here = [os.getcwd()]
  except OSError:
    here = []
  if deck.inside(folder, here):
    return "lidless runs in it"
  return "an agent is at work in it" if deck.inside(folder, [d for d, _ in agents]) else ""


def judge(line, files=None, near=(), used=None, until=None):
  """(why an item would stay or "", what goes with it, is its proof exact). Runs git. What goes is of a branch the files it
  dropped, None when that cannot be told, of a worktree what `dropped` gives, read anew. near, used (gives why a folder
  is in use) and until (the clock by which its sizes are to be read) are for a worktree."""
  item = line["item"]
  if item["kind"] == "tree":
    why, exact = used(item["name"]) if used else "", item["exact"]
    if not why:
      why, exact = clean.check(item["repo"], item, time.time(), near)
    got = None if why else dropped(line, near, until)
    return why or (UNTOLD if got is None else got["why"]), got, exact
  why, exact = clean.check(item["repo"], item, time.time())
  if not why and files is None:
    files = dropped(line)
  return why, files, exact


def near(rs):
  """The folders of all repos and worktrees of a scan, which a worktree may have below it."""
  return [p for r in rs for p in [r["path"]] + [t["path"] for t in r["trees"]] if p]


def dropped(line, around=(), until=None):
  """What the footer of a line waits for: of a branch the files it dropped, of a worktree what `clean.worktree` says, and
  where something ignored goes with it "sizes" and "repos" of `clean.look`, and those names as "listed" in `clean_ignored`
  and the "rest". One of the repos that no yes lets go is its "why".
  around: what `near` gave, for a worktree. until: the clock at which the sizes are cut off."""
  try:
    if "tree" not in line:
      return clean.dropped(line["item"]["repo"], line["item"])
    got = clean.worktree(line["tree"], line["main"], around)
    if got["goes"]:
      listed, rest = clean.expected(got["goes"], config.load().items("clean_ignored"))
      seconds = REST_S if until is None else max(0, until - time.monotonic())
      sizes, found = clean.look(line["tree"]["path"], rest + listed, seconds)  # the rest first, should the time run out
      got.update(listed=listed, rest=rest, sizes=sizes, repos=found)
      got["why"] = next((p["keeps"] for p in found if "keeps" in p), got["why"])
    return got
  except Exception:  # said as such, and never taken for none
    return None


# the page ---------------------------------------------------------------
class Page:
  def __init__(self, only, under, in_use=lambda folder: ""):
    self.only, self.under = only, under  # the path of the one repo it is about, or ""; the view it was opened from
    # of worktrees: why its folder is in use, and why it is, as of the last `lay`; why the last read said no; those that
    # stayed after a yes, whose next question takes its time
    self.in_use, self.used, self.refused, self.again = in_use, {}, {}, set()
    self.found = {}  # {path: what `look` gave}
    self.due, self.reading, self.turn = set(), False, 0  # paths to look at; is that going on; a removal makes an earlier look worthless
    self.over = False  # something went, and the repos have not been scanned since
    self.rows, self.keys, self.lines = [], [], {}  # (what, key or None, what is drawn); {key: line}
    self.ticks = {}  # {key: the line as it was ticked}
    self.stays, self.later = {}, {}  # {key: why}: until the next scan, and for after it
    self.files, self.want = {}, None  # {key: `dropped`}; the key the footer waits for
    self.at, self.still, self.top, self.height = None, False, 0, 10  # the key under the cursor, was it clicked

  def scope(self, rs):
    return [r for r in rs if self.only in ("", r["path"])]

  def scanned(self, rs):
    """New repos: all of it is to be looked at again."""
    paths = {r["path"] for r in self.scope(rs)}
    self.found = {p: f for p, f in self.found.items() if p in paths}
    self.due, self.over, self.files, self.refused = paths, False, {}, {}
    self.stays, self.later = self.later, {}
    self.lay(rs)

  def take(self, got, turn, rs):
    if turn == self.turn:
      self.found.update({p: f for p, f in got.items() if p in {r["path"] for r in self.scope(rs)} - self.due})  # else it is looked at again
      self.lay(rs)

  def went(self, told, trash, rs):
    """After the work. told: [(what, line, result)], trash: {path: its lines now}."""
    self.turn, self.over = self.turn + 1, True
    for what, line, result in told:
      if what == "remove":
        if result["done"]:
          for kind in ("items", "trees"):
            self.found.get(line["key"][0], {}).get(kind, {}).pop(line["key"], None)
        else:
          self.stays[line["key"]] = result["why"]
          if line["key"][1] == "tree":
            self.again.add(line["key"])
      self.ticks.pop(line["key"], None)
    self.later = dict(self.stays)  # the scan that comes next is of our own doing, so what was said still holds
    for path, lines in trash.items():
      if path in self.found:
        self.found[path]["trash"] = lines
    self.lay(rs)

  def lay(self, rs):
    """The lines anew. A tick stays with its item, unless that is gone, has moved, may not go or has only a weaker proof now."""
    was = self.keys.index(self.at) if self.at in self.keys else 0
    self.rows, trash, errors = [], [], []
    for r in self.scope(rs):
      found = self.found.get(r["path"])
      if found:
        lines = list(found["items"].items()) + list(found["trees"].items())
        if lines:
          self.rows += [("gap", None, "")] * bool(self.rows) + [("repo", None, (r["name"], found["barred"]))]
          self.rows += [("item", k, line) for k, line in lines]
        trash += found["trash"]
        errors += found["errors"]
    trash.sort(key=lambda line: -(line["ts"] or 0))
    for title, words, lines in (("REMOVED", "", [t for t in trash if not old(t)]),
                                ("REMOVED MORE THAN 30 DAYS AGO", "tick to remove for good", [t for t in trash if old(t)])):
      if lines:
        self.rows += [("gap", None, "")] * bool(self.rows) + [("heading", None, (title, words))] + [("trash", t["key"], t) for t in lines]
    self.rows += [("gap", None, "")] * bool(self.rows and errors) + [("error", None, e) for e in errors]
    self.lines = {k: line for _, k, line in self.rows if k}
    self.keys = list(self.lines)
    self.used = {k: self.in_use(line["tree"]["path"]) for k, line in self.lines.items() if "tree" in line}
    if self.at not in self.lines:
      self.at = self.keys[min(was, len(self.keys) - 1)] if self.keys else None
    # one commit may be stashed under two messages
    self.ticks = {k: self.lines[k] for k, line in self.ticks.items() if self.may(k) and self.lines[k]["name"] == line["name"] and (
      "entry" in line or self.lines[k]["item"]["exact"] or not line["item"]["exact"])}

  def unfetched(self, rs):
    """Is a repo of the page barred for want of a fetch?"""
    return any(clean.FETCH_FIRST in self.found.get(r["path"], {}).get("barred", "") for r in self.scope(rs))

  # ticks
  def why_not(self, key):
    """Why an item stays, as far as is known, or ""."""
    if key[1] == "trash":
      return ""
    line = self.lines.get(key)
    main = MAIN if line and "tree" in line and line["tree"]["main"] else ""
    return self.stays.get(key) or self.found.get(key[0], {}).get("barred", "") or main or self.used.get(key) or self.refused.get(key, "")

  def may(self, key):
    """Can it be ticked?"""
    if key not in self.lines:
      return False
    return old(self.lines[key]) if key[1] == "trash" else not self.why_not(key)

  def tick(self, key):
    """Tick one or take it back. Gives what is to be said."""
    if key in self.ticks:
      del self.ticks[key]
    elif self.may(key):
      self.ticks[key] = self.lines[key]
    elif key in self.lines:
      return self.why_not(key) or "u puts it back"
    return ""

  def read(self, key, got, rs):
    """What the footer of a line waited for is in. What the disk refuses of a worktree takes its box and its tick."""
    self.files[key] = got
    if key in self.lines and "tree" in self.lines[key]:
      why = UNTOLD if got is None else got["why"]
      if why:
        self.refused[key] = why
      else:
        self.refused.pop(key, None)
      self.lay(rs)

  def no_command(self, key):
    """Why the footer of a worktree has none."""
    got = self.files.get(key, {})
    return "no command: " + (UNTOLD if got is None else got.get("why") or self.why_not(key))

  def sure(self):
    """What `tick_all` ticks."""
    return {k: line for k, line in self.lines.items() if "item" in line and line["item"]["exact"] and self.may(k)}

  def tick_all(self):
    """Those with an exact proof, or with all of these ticked none at all."""
    sure = self.sure()
    self.ticks = {} if set(sure) <= set(self.ticks) else {**sure, **self.ticks}

  def chosen(self):
    """The ticked lines, as they stand on the page."""
    return [self.ticks[k] for k in self.keys if k in self.ticks]

  def judged(self, got, rs):
    for line, (why, files, _) in got:
      if why:
        self.stays[line["key"]] = why
      else:
        self.files[line["key"]] = files
        self.refused.pop(line["key"], None)
    self.lay(rs)

  # moving
  def move(self, by):
    self.still = False
    if self.keys:
      self.at = self.keys[min(max(self.keys.index(self.at) + by, 0), len(self.keys) - 1)]

  def _in_view(self):
    row = next((i for i, (_, k, _) in enumerate(self.rows) if k and k == self.at), 0)
    first = not self.still and self.keys[:1] == [self.at]  # brings its heading along, but a click moves nothing
    self.top = min(max(self.top, row - self.height + 1), 0 if first else row, max(0, len(self.rows) - self.height))

  # worktrees
  def command(self, key):
    """What removes the worktree of a line, or "" when there is none or it is not known yet."""
    got = self.files.get(key)
    if not got or got["why"] or key not in self.lines or self.why_not(key):
      return ""
    quiet = ("-c", "status.showUntrackedFiles=normal") if got["quiet"] else ()
    return clean._shell(("-C", key[0]) + quiet + ("worktree", "remove", self.lines[key]["tree"]["path"]))

  def coming(self, key):
    """Is a worktree's folder still being read, so that there may be a command for it?"""
    return key in self.lines and key not in self.files and not self.why_not(key)

  # drawing
  def is_back(self, s, key):
    """Is there nothing for `u` to put back?"""
    return key in self.lines and back(s, self.lines[key])

  def buttons(self, key):
    """[(name, words)] of the footer for what is the line's own action, name None for a place that is only kept."""
    if key[1] == "tree":
      command = self.command(key)
      tick = [("tick", "untick" if key in self.ticks else "tick")] * self.may(key)  # first: the other one may go
      return tick + [("copy-command" if command else None, "copy command")] * bool(command or self.coming(key))
    if key[1] == "trash":
      return [("put-back", "put back")] + [("tick", "untick" if key in self.ticks else "tick")] * self.may(key)
    return [("tick", "untick" if key in self.ticks else "tick")] * self.may(key)

  def draw(self, s, w, h):
    c, g = Canvas(w, h), s.g
    c.fill(0, 0, w, "surface_1")
    n, x = len(self.ticks), w - 3
    for words, act in ((" remove%s " % (" %d" % n if n else ""), ("ask-clean",)), (" all ", ("tick-all",))):
      c.right(0, x, words, fg="fg" if n or act != ("ask-clean",) else "fg_mute", bg="surface_3" if s.pointed == act else "surface_2", act=act)
      x -= len(words) + 1
    at = c.put(0, 1, g["back"] + " ", "fg_mute", act=("back",))
    r = s.repo_at(self.only)
    c.put(0, at, cut("to clear" + (" in " + r["name"] if r else ""), x - at), bold=True, act=("back",))
    exit_button(s, c)
    c.put(1, 1, cut(self.notes(s), w - 2), "fg_mute")
    fh = 9 if h >= 24 else 6
    self.height = vh = h - 2 - fh
    self._in_view()
    # the names take what they need, and leave the proofs at least half
    wide = max([cells(plain(line["name"])) for line in self.lines.values()] + [0])
    split = min(7 + wide, 7 + (w - 14) // 2) + 2
    for y, (what, key, line) in enumerate(self.rows[self.top:self.top + vh], 2):
      if key:
        self._line(s, c, y, key, line, split)
      elif what == "repo":
        name, barred = line
        e = c.put(y, 1, cut(name, w // 2), bold=True) + 2
        if clean.FETCH_FIRST in barred:
          words = next(x for x in ("no fresh fetch, so nothing can go: fetch first, ctrl-f", "fetch first, ctrl-f", "") if e + len(x) < w)
          c.put(y, e, words, "orange", act=("fetch-all",))
        else:
          c.put(y, e, cut(barred, w - 1 - e), "orange")
      elif what == "heading":
        c.put(y, c.put(y, 1, cut(line[0], w - 2), "fg_mute", bold=True) + 2, line[1] if len(line[0]) + len(line[1]) + 4 < w else "", "fg_mute", italic=True)
      elif what == "error":
        c.put(y, 1, cut(line, w - 2), "red")
    if not self.rows:
      c.put(3, 1, s.sign("looking at what can go") if self.searching(s) else "nothing here can go", "fg_mute", italic=True)
    scrollbar(c, vh, self.top, len(self.rows))
    self._footer(s, c, fh)
    return c

  def _tree(self, s, line, room, n=9):
    """The footer of a worktree in at most n lines: why it can go, the command or why there is none, and what goes with it."""
    key, t = line["key"], line["tree"]
    fold = lambda text, n, **style: [[(x, style)] for x in _short(text, room, n)]
    # [(rank, of what is lost, lines)] as they are shown: the higher the rank, the sooner a low footer does without
    first, *more = _proof(line["why"], line["exact"], room)
    why = [(6, False, [first])] + [(5, False, more)] * bool(more)
    if key not in self.files:
      return _fit(why + [(0, False, [[(s.sign("looking at what is in the folder"), {"fg": "fg_mute", "apart": True})]])], n)
    got = self.files[key]
    if got is None:
      return _fit(why + [(0, False, [[("no command: whether it can go cannot be told", {"fg": "orange", "apart": True})]])], n)
    command = self.command(key)
    if not command:
      return _fit(why + [(0, False, fold("no command: " + x, 3, fg="orange", bold=True))
                         for x in dict.fromkeys((got["why"], self.why_not(key))) if x], n)
    shown = command if cells(command) <= room else "too long to show here, y copies it"
    parts = why + [(1, False, [[(shown, {"bold": True, "apart": True})]])]
    inner = room - LABEL
    sizes, rest = got.get("sizes", {}), []
    off = [words for words, _, _ in _sized(got.get("rest", []), sizes)]
    lost = [_named(off, inner, ("ignored name",))] * bool(off) + [_inner(p) for p in got.get("repos", [])]
    if got["reflog"]:
      lost.append("%s only in its reflog" % many(got["reflog"], "commit"))
    elif got["reflog"] is None:
      lost.append("cannot tell what its reflog holds")
    dropped = "cannot be told" if got["dropped"] is None else _named(got["dropped"], inner, ("file",)) if got["dropped"] else ""
    on = got.get("listed", [])
    if on:
      size = "  " + _size(*_total(on, sizes))
      names = _named([words for words, _ in _plain_names(on, sizes)], inner - cells(size), ("name on the list", "names on the list"))
      rest.append((4, False, _labelled("also" if lost or dropped else "loses", [names + size], "fg_mute")))
    alone = got["alone"] or not (t["upon"] or t["local"] or t["tag"] or t["landed"] and t["landed"]["kind"] == "ancestor")
    if line["branch"]:
      rest.append((4, False, _labelled("keeps", _short("the branch " + line["branch"], inner, 1), "fg_mute")))
    elif alone:
      rest.append((3, True, _labelled("leaves", _short("commit %s on no branch" % t["oid"][:10], inner, 1))))
    if len(parts) + len(lost) + bool(dropped) + len(rest) > n:
      lost = _beside(lost, inner)
    for i, x in enumerate(lost):  # a low footer has a line for each, cut
      parts.append((2, True, _labelled("" if i else "loses", _short(x, inner, 2) if n > 3 else [x])))
    if dropped:
      parts.append((2, True, _labelled("dropped", [dropped])))
    if not (lost or dropped or on):
      parts.append((2, False, _labelled("loses", ["nothing"], "fg_mute")))
    return _fit(parts + rest, n)

  def _heard(self, s):
    """The answer a y was told to wait for is in once the footer waits for none."""
    if s.message == STILL and not self.want:
      s.message = ""

  def searching(self, s):
    """May a line still come, so that it is too soon to say that nothing can go?"""
    return bool(self.due or self.reading or s.busy or s.asking or proving(self.scope(s.repos)))

  def notes(self, s):
    """What else is to be cleared, which this page does not name, and whether more may come."""
    others = sum(f["others"] for f in self.found.values())
    out = [many(others, "branch", "branches") + " to clear not offered, look at the repo"] * bool(others)
    left = proving(self.scope(s.repos))
    # first, so that a narrow screen keeps the sign
    more = ["looking at what can go"] * bool(self.rows and (self.due or self.reading)) + ["still checking %s" % many(left, "brick")] * bool(left)
    return "; ".join(([s.sign("; ".join(more))] if more else []) + out)

  def _line(self, s, c, y, key, line, split):
    g, w, act, on, why = s.g, c.w, ("item",) + key, key == self.at, self.why_not(key)
    if on or act == s.hover:
      c.fill(y, 0, w - 1, "surface_2" if on else "surface_1")
    c.area(y, 0, 1, w - 1, act)
    if self.may(key):
      ticked = key in self.ticks
      c.put(y, 1, "[%s]" % (g["ok"] if ticked else " "), "orange" if ticked else "fg", bold=ticked)
    trash = "entry" in line
    kind = line["entry"]["kind"] if trash else line["item"]["kind"]
    mark = g[{"stash": "stash", "tree": "worktree"}[kind]] if kind in ("stash", "tree") else g[KINDS[repos.letter(line["name"]) if trash else line["letter"]]]
    c.put(y, 5, mark, "fg_mute")
    c.put(y, 7, cut(line["name"], split - 9), "fg_mute" if why or trash else "fg", bold=on)
    c.right(y, w - 2, ago(line["ts"], s.now) if line["ts"] else "", fg="fg_mute")
    if trash:
      e = line["entry"]
      how = (", on " + e["branch"] if e["branch"] else ", detached") if kind == "tree" else ""
      words, colour = "of %s%s%s" % (line["at"], how, ", is back" if back(s, line) else ""), "fg_mute"
    elif why and (key in self.stays or why != self.found.get(key[0], {}).get("barred")):
      words, colour = "stays: " + why, "orange"
    else:
      exact = line["item"]["exact"]  # the title of the repo says why, when none in it may go
      words, colour = ("" if exact else "weaker: ") + line["item"]["why"], "fg_mute" if why else "green" if exact else "yellow"
      if kind == "tree" and line["item"]["branch"]:
        words += ", on " + line["item"]["branch"]
    c.put(y, split, cut(words, w - 7 - split), colour)

  def _footer(self, s, c, fh):
    act = s.shows()
    r, b = s.find(act)
    key, self.want, room = act[1:], None, c.w - 4
    line = self.lines.get(key) if act[0] == "item" else None
    if not line:
      self._heard(s)
      return tell(s, c, fh, act, r, b)
    fold = lambda text, n, **style: [[(t, style)] for t in _short(text, room, n)]
    if "tree" in line:
      self.want = None if key in self.files else key
      self._heard(s)
      return footer(s, c, fh, act, line["name"], self._tree(s, line, room, fh - 3))
    if "entry" in line:
      e, mute = line["entry"], {"fg": "fg_mute"}
      left = {"branch": "by hand its settings do not come back", "tree": GONE.lower().rstrip(".")}.get(e["kind"], "")
      lines = [[("removed %s from %s" % (since(line["ts"], s.now) if line["ts"] else "at a time not known", line["at"]), {}), ("it is back" if back(s, line) else "", {"fg": "green"})],
               [("tick it to remove it for good", mute)] if old(line) else None,
               [(by_hand(e, room), mute)], [(left, mute)],
               [("the backup is " + e["refs"][0][0], mute)], [(loose(line).lstrip(",; "), mute)]]
      self._heard(s)
      return footer(s, c, fh, act, line["name"], pack(lines, fh - 3, c.w))
    title, rest = about(s, r, b, c.w)
    item, why, lines = line["item"], self.why_not(key), []
    if why:
      lines += fold("stays: " + why, 3, fg="orange", bold=True)
    else:
      link = {"link": b["merged"]["url"]} if item["why"].startswith("merged in #") and b["merged"] else {}
      lines += _proof(item["why"], item["exact"], room, **link)
      if item["kind"] == "branch":
        files, known = self.files.get(key, ()), key in self.files
        if files or files is None:
          lines += _labelled("dropped", _short(", ".join(files), room - LABEL, 3) if files else ["cannot be told"], "yellow")
        elif known:
          lines += _labelled("dropped", ["nothing"], "fg_mute")
        else:
          lines.append([(s.sign("looking for files it dropped on the way"), {"fg": "fg_mute", "apart": True, "wait": True})])
        self.want = None if known else key
    # the first line of a branch and the last of a stash say what the proof does
    lines += rest[1:] if item["kind"] == "branch" else rest[:-1]
    if b["astray"] and rest[0] and b["astray"] in [text for text, _ in rest[0]]:
      follow(lines, (b["astray"], {"fg": "fg_mute"}), c.w)
    self._heard(s)
    footer(s, c, fh, act, title if item["kind"] == "branch" else line["name"], pack(lines, fh - 3, c.w))


LABEL = 9  # the cells of the left column of a footer, the space behind it included


def _labelled(label, texts, hue="orange"):
  """The lines of a footer that say one thing, with a quiet word on the left for what it is."""
  return [[(("" if i else label).ljust(LABEL - 2), {"fg": "fg_mute", "apart": True}), (text, {"fg": hue, "sizes": True})] for i, text in enumerate(texts)]


def _proof(why, exact, room, **link):
  """The lines that say why it can go, and how good a reason that is."""
  lines = [[(why, dict(link, fg="green" if exact else "yellow", bold=True))]]
  if not exact:
    follow(lines, (WEAKER, {"fg": "fg_mute"}), room + 4)
  return lines


def _named(names, room, what):
  """As many of the names as fit, else their number. Built forwards, as there may be thousands."""
  best, said = "", ""
  for n, name in enumerate(names[:room]):
    said += (", " if n else "") + plain(name)
    if cells(said) > room:
      break
    full = said + (" and %d more" % (len(names) - n - 1) if n < len(names) - 1 else "")
    if cells(full) <= room:
      best = full
  return best or many(len(names), *what)


def _size(n, whole):
  return clean.say_size(n, whole) if n or whole else "not counted"  # "over 0 B" would be made up


def _total(names, sizes):
  each = [sizes.get(n, (0, False)) for n in names]
  return sum(n for n, _ in each), all(whole for _, whole in each)


def _in_order(names, sizes):
  """Files first, by depth and name: a `.env` is small, and nothing makes it again. Then the folders, those that were not
  counted at all before the largest."""
  def rank(n):
    size = sizes.get(n, (0, False))
    return (1, size != (0, False), -size[0], n) if n.endswith("/") else (0, n.count("/"), 0, n)
  return sorted(names, key=rank)


def _seen(name):
  """An ignored name as it can be shown: one that is blank, or has something in it that a screen does not show, in quotes."""
  name = name.rstrip("/")
  return name if plain(name) == name and name.strip() else ascii(name)


def _sized(names, sizes):
  """[(a name with its size, the name as git has it, bytes)]"""
  return [("%s %s" % (_seen(n), _size(*sizes.get(n, (0, False)))), n, sizes.get(n, (0, False))[0]) for n in _in_order(names, sizes)]


def _plain_names(names, sizes):
  """[(a name, the name as git has it)], in the same order."""
  return [(_seen(n), n) for n in _in_order(names, sizes)]


def _beside(texts, room):
  """The texts, those that fit on one line joined."""
  out = []
  for text in texts:
    if out and cells(out[-1] + "; " + text) <= room:
      out[-1] += "; " + text
    else:
      out.append(text)
  return out


def _fit(parts, n):
  """The lines of [(rank, of what is lost, lines)] that n rows hold, the lowest ranks first, in the order given. Where
  something that is lost is left out, the last line says that there is more."""
  def pick(n):
    taken = set()
    for i in sorted(range(len(parts)), key=lambda i: parts[i][0]):
      if len(parts[i][2]) <= n:
        taken.add(i)
        n -= len(parts[i][2])
    return taken
  taken, more = pick(n), []
  if any(lost and i not in taken for i, (_, lost, _) in enumerate(parts)):
    taken, more = pick(n - 1), [[("and more: open a larger window", {"fg": "orange", "bold": True})]]
  return [line for i, part in enumerate(parts) if i in taken for line in part[2]] + more


def _short(text, room, n):
  """In at most n lines, the last with an ellipsis when that is not enough."""
  lines = popup._wrap(text, room)
  return lines if len(lines) <= n else lines[:n - 1] + [cut(" ".join(lines[n - 1:]), room)]


def old(line):
  """Is it something removed that may go for good?"""
  return "entry" in line and line["entry"]["age"] is not None and line["entry"]["age"] > clean.KEEP_S


def back(s, line):
  """Is what was removed there again?"""
  e, r = line["entry"], s.repo_at(line["key"][0])
  if s.page and s.page.over:  # the repos are from before the work
    return False
  if e["kind"] == "stash":
    return bool(r) and any(b["oid"] == e["oid"] and e["message"] in ("", b["subject"]) for b in r["stashes"])
  if e["kind"] == "tree":
    return bool(r) and any((t["path"], t["oid"]) == (e["path"], e["oid"]) for t in r["trees"])
  return bool(r) and any((b["name"], b["oid"]) == (e["name"], e["oid"]) for b in r["branches"])


def _by_hand_tree(e, room):
  """That of clean.py: on its branch where that still fits, else the part of it that leaves it detached."""
  d, branch = e["path"], e["branch"]
  if not d:
    return "by hand: git worktree add --detach <folder> %s" % e["oid"][:10]
  if plain(d + branch) != d + branch:
    return "by hand: its folder or branch cannot be shown here"
  said = ["by hand: " + clean._undo_tree(e["repo"], d, branch, e["oid"])]
  said += ["by hand, detached: " + clean._undo_tree(e["repo"], d, "", e["oid"])] if branch else []
  return next((t for t in said if cells(t) <= room), "by hand: the command is too long here")


def by_hand(e, room):
  """The git command that puts it back, whole or not at all. The name of a branch may be left to fill in."""
  if e["kind"] == "tree":
    return _by_hand_tree(e, room)
  if e["kind"] == "stash":
    said = "by hand: git stash store %s%s" % ("-m %s " % clean.quoted(e["message"]) if e["message"] else "", e["oid"][:10])
    if plain(e["message"]) != e["message"]:
      return "by hand: its message cannot be shown here"
    return said if cells(said) <= room else "by hand: the command is too long here"
  names = [clean.quoted(e["name"])] if e["kind"] == "branch" and plain(e["name"]) == e["name"] else []
  said = ["by hand: git branch %s %s" % (name, e["oid"][:10]) for name in names + ["<name>"]]
  return next((t for t in said if cells(t) <= room), said[-1])


# asking -----------------------------------------------------------------
def _count(lines):
  kinds = [line["item"]["kind"] for line in lines]
  words = ("branch", ("branch", "branches")), ("tree", ("worktree", "worktrees")), ("stash", ("stash", "stashes"))
  return " and ".join(many(kinds.count(k), *each) for k, each in words if k in kinds)


def ask(lines):
  """The question alone."""
  items, olds = [line for line in lines if "item" in line], [line for line in lines if "entry" in line]
  words = "Remove " + _count(items) if items else ""
  if olds:
    words += (", and " if items else "Remove ") + many(len(olds), "old backup") + " for good"
  repos_ = {line["key"][0]: line["at"] for line in lines}
  return words + " in %s?" % (cut(*repos_.values(), 40) if len(repos_) == 1 else many(len(repos_), "repo"))


def _bare(line, n=60):
  """A line's kind, where it is no branch, and at most n cells of its name."""
  kind = line["entry"]["kind"] if "entry" in line else line["key"][1]
  return {"stash": "stash ", "tree": "worktree "}.get(kind, "") + cut(line["name"], n)


def named(line):
  return "%s: %s" % (line["at"], _bare(line))


def _namer(lines):
  """What to call each line in the question about these: with its repo and kind only where they are not all the same."""
  kind = lambda line: line["entry"]["kind"] if "entry" in line else line["key"][1]
  repos_, kinds = len({line["key"][0] for line in lines}) > 1, len({kind(line) for line in lines}) > 1
  said = {"stash": "stash ", "tree": "worktree "}
  return lambda line, repo=True: ("%s: " % line["at"] if repo and repos_ else "") + (said.get(kind(line), "") if kinds else "") + (
    plain(line["name"]) if plain(line["name"]).strip() else ascii(line["name"]))


def _names(items, name, room, several=True):
  """What goes, as many as fit in two lines of a question, and how many more. several: is the question about more than one
  repo, so that these are said."""
  def said(k, n):
    repos_ = [list(lines) for _, lines in itertools.groupby(items[:k], key=lambda line: line["key"][0])]
    more = " and %d more" % (len(items) - k) if k < len(items) else ""
    return "; ".join(("%s: " % cut(lines[0]["at"], n) if several else "") + ", ".join(cut(name(line, False), n) for line in lines) for lines in repos_) + more
  tries = (said(k, n) for n in (60, room // 2, room // 4) for k in range(min(len(items), room), 0, -1))  # cut where not even one fits
  return next((text for text in tries if len(popup._wrap(text, room)) <= 2), many(len(items), "item"))


def loose(line):
  """What goes with an old backup and was on no branch, to follow its name."""
  n = line["entry"]["loose"]
  if n is None:
    return "; whether commits go along that only its reflog held cannot be told"
  return ", with %s that only its reflog held" % many(n, "commit") if n else ""


def again(olds):
  """The old backups as they are now: what else holds their commits may have changed. Runs git."""
  now = {line["key"]: line for path, at in {(line["key"][0], line["at"]) for line in olds} for line in removed(path, at)}
  return [now.get(line["key"], line) for line in olds]


# (the heading of a group of rows, what it says of all of them, its colour)
_GOOD = "LOSES", "in no backup", "orange"
_OLD = "NO WAY BACK", "old backups", "orange"
_DROPPED = "DROPPED", "never in a trunk", "yellow"
_STAYS = "STAYS", "", "fg_dim"


def _off(names, sizes, most, times=None):
  """What is not on the list, the files first, "" for nothing. most: how many files and folders by name, the rest is
  counted. times: {name: how many worktrees have it}, what most have comes first then."""
  often = lambda n: times[n] if times else 1
  said = [((("%d x " % often(n)) if often(n) > 1 else "") + words, n) for words, n, _ in sorted(_sized(names, sizes), key=lambda one: -often(one[1]))]
  files, folders = ([one for one in said if one[1].endswith("/") == is_folder] for is_folder in (False, True))
  left = [[n for _, n in some] for some in (files[most[0]:], folders[most[1]:])]
  kinds = [many(sum(map(often, some)), kind) for some, kind in zip(left, ("more file", "more folder")) if some]
  tail = " and %s, %s" % (" and ".join(kinds), _size(*_total(sum(left, []), sizes))) if kinds else ""
  return ", ".join(words for words, _ in files[:most[0]] + folders[:most[1]]) + tail


def _together(trees, most):
  """What several worktrees take along that is not on the list, each name once."""
  trees = [got for _, got in trees if got.get("rest")]
  times, sizes = {}, {}
  for got in trees:
    for name in got["rest"]:
      (n, whole), (had, all_) = got["sizes"].get(name, (0, False)), sizes.get(name, (0, True))
      times[name], sizes[name] = times.get(name, 0) + 1, (had + n, all_ and whole)
  return [popup.Row(_GOOD[0], "%s: %s" % (many(len(trees), "worktree"), _off(times, sizes, most, times)), "orange", tint="orange")] if trees else []


def _inner(p):
  """A repo in the folder of a worktree, on the list or not. What was not read is never "no repo"."""
  return ("a git repo in %s: %s" if p["read"] else "whether a git repo goes is not known: %s, %s") % (p["path"], p["what"])


def _listed(gots):
  """All that is on the list, "" for nothing."""
  names, total, whole = {}, 0, True
  for got in gots:
    on, sizes = got.get("listed", []), got.get("sizes", {})
    for name, _ in _plain_names(on, sizes):
      names[name] = None
    n, all_ = _total(on, sizes)
    total, whole = total + n, whole and all_
  if not names:
    return ""
  more = " and %d more" % (len(names) - MOST) if len(names) > MOST else ""
  return "%s%s, %s" % (", ".join(list(names)[:MOST]), more, _size(total, whole))


def _lost(files, most):
  """The files an item dropped, "" for none. most: how many by name."""
  if files is None:
    return "cannot be told"
  return ", ".join(files[:most]) + (" and %d more" % (len(files) - most) if len(files) > most else "")


def _notes(items, olds, files, room, stay=(), most=NAMED[0], together=False, mute=False):
  """(the notes of a question, how many of the first have to be read, how many name a loss, how many name what goes). files: {key: what goes
  with a branch or a worktree}, without the key of a worktree that is not read. room: the cells of a line. stay: [(line, why)].
  most: as of `_off`. together: one row for all worktrees on what they take along. mute: does swarmdeck not answer."""
  every = items + olds + [line for line, _ in stay]
  Row, name = popup.Row, _namer(every)
  trees = [(line, files[line["key"]]) for line in items if line["item"]["kind"] == "tree" and files.get(line["key"])]
  must = [Row("NOT KNOWN", "whether an agent is at work in %s: swd does not answer" % (
    plain(trees[0][0]["name"]) if len(trees) == 1 else "one of these %d worktrees" % len(trees)), "orange", tint="orange")] if mute and trees else []
  together = together and any(got.get("rest") for _, got in trees)
  must += _together(trees, most) if together else []
  for line, got in trees:
    off = "" if together else _off(got.get("rest", []), got.get("sizes", {}), most)
    texts = [off] * bool(off) + [_inner(p) for p in got.get("repos", [])]
    must += [Row(name(line), text, "orange", None if together else _GOOD, "orange", again=i > 0) for i, text in enumerate(texts)]
  must += [Row(name(line), loose(line).lstrip(",; "), "orange", _OLD) for line in olds]
  told = {line["key"] for line, got in trees if got.get("rest") or got.get("repos")}
  weak = [line for line in items if not line["item"]["exact"]]
  told.update(line["key"] for line in weak)
  said = must + [Row("WEAKER PROOF", ", ".join(map(name, weak)), tint="yellow")] * bool(weak)
  for line in items:
    kind, known = line["item"]["kind"], files.get(line["key"])
    words = _lost(known if kind == "branch" else known["dropped"], min(NAMES, most[0])) if kind == "branch" or kind == "tree" and known else ""
    if words:
      said.append(Row(name(line), words, head=_DROPPED))
      told.add(line["key"])
  listed = _listed(got for _, got in trees)
  said += [Row("ALSO" if any(got.get("rest") or got.get("repos") for _, got in trees) else "LOSES", listed)] * bool(listed)
  lost = len(said)
  rest = items if together else [line for line in items if line["key"] not in told]  # named nowhere above
  said += [Row("REMOVES" if len(rest) == len(items) else "THE REST", _names(rest, name, room * 3 // 4, len({line["key"][0] for line in every}) > 1))] * bool(rest)
  grow = len(said)
  said += [Row(name(line), why, head=_STAYS) for line, why in stay]
  return said, len(must), lost, grow


def _known(files):
  return {k: v for k, v in files.items() if k[1] != "tree" or v and not v["why"]}


def unread(lines, files):
  """How many of the ticked worktrees nobody has read yet, so that what they take along is not known."""
  known = _known(files)
  return sum(line["key"][1] == "tree" and line["key"] not in known for line in lines)


def rows(lines, files, room):
  """The lines of notes `question` may need for these ticked ones, before the look. Of a branch whose files are not known
  yet, room is kept to say that they cannot be told, of a worktree that is not read, to say what it takes along; that an
  item stays only the look can say."""
  items, olds = [line for line in lines if "item" in line], [line for line in lines if "entry" in line]
  usual = dict.fromkeys((line["key"] for line in items if line["key"][1] == "tree"), {"rest": ["a-usual-name", "b-usual-name"], "listed": ["log/"], "dropped": []})
  return popup.high(_notes(items, olds, {**usual, **_known(files)}, room)[0], room) + 2 * (unread(lines, files) > 0)


def question(got, olds, action, room=popup.room(80), mute=False):
  """The box for what `judge` gave, [(line, (why, what goes, exact))], and the old backups. action: what a yes calls, with
  [("remove" or "empty", line)], each with the proof that is named here, and of a worktree the names and repos. room: the
  cells of a line in it. mute: does swarmdeck not answer."""
  go, files = [], {}
  for line, (why, gone, exact) in got:
    if why:
      continue
    item = dict(line["item"], exact=exact)
    if item["kind"] == "tree":  # what was named is what may go
      item.update(goes=gone["goes"], repos={p["path"]: p["mark"] for p in gone.get("repos", [])})
    go.append(dict(line, item=item))
    files[line["key"]] = gone
  stay = [(line, why) for line, (why, *_) in got if why]
  if not go + olds:
    return popup.Done("nothing can go", ["%s stays: %s" % (named(line), why) for line, why in stay], bad=False)
  (notes, must, lost, grow), *shorter = (_notes(go, olds, files, room, stay, most, together, mute) for together in (False, True) for most in NAMED)
  todo = [("remove", line) for line in go] + [("empty", line) for line in olds]
  return popup.Ask("clear", ask(go + olds), notes, lambda: action(todo), must=must, lost=lost, grow=grow, shorter=shorter)


# working ----------------------------------------------------------------
class Job:
  """As that of `act.py`. What has begun is never cut short, so there is nothing to end. locks: of the worktree that is being
  removed, () for anything else. ended: has all of it come to its end."""
  def __init__(self):
    self.stop, self.now, self.folder, self.locks, self.ended = threading.Event(), [], "", (), False

  end = None

  def running(self):
    return self.now


def _locks(folder):
  """The files that hold a worktree while it is removed. Asked before that, as its git dir is told by a file in there."""
  try:
    gitdir = repos._gitdir(folder)
  except repos.GitError:
    gitdir = folder
  return () if gitdir == folder else tuple(os.path.join(os.path.realpath(gitdir), name) for name in ("index.lock", "HEAD.lock"))


def left_alone(job):
  """What to say when nobody waits for the end of what runs."""
  now = ", ".join(job.now) or "it"
  if not job.locks:
    return ["git may not be done with %s: start lidless again to see" % now]
  if not any(os.path.lexists(path) for path in job.locks):  # not begun, or just gone
    return ["whether %s goes is not known: start lidless again to see" % now]
  return ["git may still be removing %s; its backup is in the trash (ctrl-x)" % clean.quoted(job.folder),
          "if git stops before it is done and the folder is still there, delete these two, or no git can work in it: %s" % " and ".join(map(clean.quoted, job.locks))]


def work(todo, job, tell, near=(), used=None):
  """Do [("remove", "restore" or "empty", line)] one by one, until all is done or the job stops. tell gets each with its
  result. The one place that writes, by `clean.py`. near and used: as of `judge`, for a worktree, whose folder is asked
  about once more right before."""
  halted = {}
  for what, line in todo:
    if job.stop.is_set():
      return
    path, job.now, job.locks = line["key"][0], [named(line)], ()
    try:
      if what == "restore":
        got = clean.restore(path, line["entry"])
      elif what == "empty":
        got, = clean.empty(path, [line["entry"]], time.time())
      elif line["item"]["kind"] == "tree":
        job.folder = line["item"]["name"]
        why, job.locks = used(job.folder) if used else "", _locks(job.folder)
        got = clean._result(line["item"], why) if why else clean.remove(path, [line["item"]], time.time(), near)[0]
      elif line["item"]["kind"] == "stash" and path in halted:
        got = clean._result(line["item"], halted[path])
      else:
        got, = clean.remove(path, [line["item"]], time.time())
        if clean.halts(got):
          halted[path] = "it was not begun, as another session is at work in the stashes"
    except Exception as e:
      got = clean._result(line.get("item") or line["entry"], "%s: %s" % (type(e).__name__, e))
    tell(what, line, got)


def _calm(what, line, result):
  """Is what is said beside it no news? A worktree that is made again says on what it is, which is news only where that is
  not the branch it was on."""
  return not result["why"] or what == "restore" and _is_tree(line) and not any(words in result["why"] for words in ("git said", ", not on "))


def _is_tree(line):
  return "entry" in line and line["entry"]["kind"] == "tree"


def undoing(told, trash):
  """The backups of all that was just removed, [] when one is not found. The last one comes first, so that stashes are in
  their order again. told: [(what, line, result)], trash: {path: its lines now}, the newest first."""
  out = []
  for what, line, result in reversed(told):
    if what == "remove" and result["done"]:
      item = line["item"]
      name = {"branch": "name", "tree": "path"}.get(item["kind"])  # of a stash only the commit stays the same
      same = lambda e: e["kind"] == item["kind"] and e["oid"] == item["oid"] and (not name or e[name] == item["name"])
      found = next((at for at in trash.get(line["key"][0], ()) if same(at["entry"]) and at not in out), None)
      if not found:
        return []
      out.append(found)
  return out


VERB = {"remove": ("stays", "is removed"), "empty": ("stays in the trash", "is gone for good"), "restore": ("is not put back", "is back")}


def open_ends(told, total, error="", undo=False):
  """What stayed and why, what is left to know, with the way back when asked, and how many were not begun."""
  stay = ["%s %s: %s" % (named(line), VERB[what][0], result["why"]) for what, line, result in told if not result["done"]]
  know = ["%s %s, but %s%s" % (named(line), VERB[what][1], result["why"], ". To put it back: " + result["undo"] if undo and result["undo"] else "")
          for what, line, result in told if result["done"] and not _calm(what, line, result)]
  left = total - len(told)
  return [error] * bool(error) + stay + know + ["%s not begun" % many(left, "other was", "others were")] * bool(left)


def results(told, total, error="", undo=None):
  """The box after it: how many, and only what the question did not say already, what stayed and why and what is left to
  know. told: [(what, line, result)]. undo: puts back what was removed."""
  done = lambda *whats: sum(result["done"] for what, _, result in told if what in whats)
  stay, left = sum(not result["done"] for *_, result in told), total - len(told)
  counts = [(done("remove"), "removed"), (done("empty"), "gone for good"), (done("restore"), "put back"), (stay, "not"), (left, "not begun")]
  hint, gone = "", GONE.lower().rstrip(".")
  if undo:  # nothing undoes what is gone for good
    hint = "puts back the %d removed" % done("remove") if done("empty") else "to undo"
  elif any(what == "restore" and result["done"] and _is_tree(line) for what, line, result in told):
    hint = gone
  lines = [line.replace("; " + gone, "") if hint == gone else line for line in open_ends(told, len(told), error)]
  return popup.Done(", ".join("%d %s" % c for c in counts if c[0]) or "nothing was done", lines, "on the page behind this", hint=hint, undo=undo)
