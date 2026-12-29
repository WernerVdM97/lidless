"""The page that clears: what `clean.py` may remove, the worktrees that can go by hand, the ticks, the question before it
and what came of it.

`Page` is what is on it, `App` runs the threads. A line is an item of `clean.candidates` or an entry of `clean.trash` with
what is drawn beside it. Its key names the repo, the kind, the name and the commit, never a place: a tick belongs to that,
and that is what `clean.remove` gets. A line of a worktree has a command in its footer instead, and is never ticked.
Nothing here writes, but `work`, which runs after a yes, or for `u`, which only adds.
"""
import os
import shlex
import threading
import time

from . import clean, popup, repos
from .canvas import Canvas
from .glyphs import cells, cut
from .glyphs import clean as plain
from .views import KINDS, STILL, about, ago, exit_button, footer, many, pack, proving, scrollbar, since, tell

NAMES = 8  # as many dropped files as a question lists by name
NO_REMOVE = "lidless removes no worktree: y copies the command"
WEAKER = "weaker proof: every version of its files was there, not the change as one"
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
      out[key] = {"tree": t, "key": key, "ts": ts, "name": os.path.basename(t["path"]), "why": proof[0], "exact": proof[1],
                  "branch": t["branch"], "main": main}
  return out


def removed(path, name):
  """The lines of what lies in the trash of a repo."""
  return [{"entry": e, "key": (path, "trash", e["folder"], e["kind"], e["name"]), "ts": e["at"], "at": name,
           "name": e["message"] or "stash " + e["oid"][:7] if e["kind"] == "stash" else e["name"]} for e in clean.trash(path)]


def judge(line, files=None):
  """(why an item would stay or "", the files it dropped, None when that cannot be told, is its proof exact). Runs git."""
  why, exact = clean.check(line["item"]["repo"], line["item"], time.time())
  if not why and files is None:
    files = dropped(line)
  return why, files, exact


def near(rs):
  """The folders of all repos and worktrees of a scan, which a worktree may have below it."""
  return [p for r in rs for p in [r["path"]] + [t["path"] for t in r["trees"]] if p]


def dropped(line, around=()):
  """What the footer of a line waits for: of a branch the files it dropped, of a worktree what `clean.worktree` says.
  around: what `near` gave, for a worktree."""
  try:
    if "tree" in line:
      return clean.worktree(line["tree"], line["main"], around)
    return clean.dropped(line["item"]["repo"], line["item"])
  except Exception:  # said as such, and never taken for none
    return None


# the page ---------------------------------------------------------------
class Page:
  def __init__(self, only, under):
    self.only, self.under = only, under  # the path of the one repo it is about, or ""; the view it was opened from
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
    self.due, self.over, self.files = paths, False, {}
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
          self.found.get(line["key"][0], {"items": {}})["items"].pop(line["key"], None)
        else:
          self.stays[line["key"]] = result["why"]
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
    for title, words, lines in (("REMOVED", "u puts one back", [t for t in trash if not old(t)]),
                                ("REMOVED MORE THAN 30 DAYS AGO", "tick to remove for good", [t for t in trash if old(t)])):
      if lines:
        self.rows += [("gap", None, "")] * bool(self.rows) + [("heading", None, (title, words))] + [("trash", t["key"], t) for t in lines]
    self.rows += [("gap", None, "")] * bool(self.rows and errors) + [("error", None, e) for e in errors]
    self.lines = {k: line for _, k, line in self.rows if k}
    self.keys = list(self.lines)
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
    return "" if key[1] == "trash" else self.stays.get(key) or self.found.get(key[0], {}).get("barred", "")

  def may(self, key):
    """Can it be ticked?"""
    if key not in self.lines or key[1] == "tree":
      return False
    return old(self.lines[key]) if key[1] == "trash" else not self.why_not(key)

  def tick(self, key):
    """Tick one or take it back. Gives what is to be said."""
    if key in self.ticks:
      del self.ticks[key]
    elif self.may(key):
      self.ticks[key] = self.lines[key]
    elif key in self.lines and key[1] == "tree":
      got = self.files.get(key, {})
      why = "whether it can go cannot be told" if got is None else got.get("why") or self.why_not(key)
      return "no command: " + why if why else NO_REMOVE
    elif key in self.lines:
      return self.why_not(key) or "u puts it back"
    return ""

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
  def buttons(self, key):
    """[(name, words)] of the footer for what is the line's own action, name None for a place that is only kept."""
    if key[1] == "tree":
      command = self.command(key)
      return [("copy-command" if command else None, "copy command")] * bool(command or self.coming(key))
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
    why = [(6, False, [[(line["why"], {"fg": "green" if line["exact"] else "yellow", "bold": True})]])]
    if key not in self.files:
      return _fit(why + [(0, False, [[(s.sign("looking at what is in the folder"), {"fg": "fg_mute", "apart": True})]])], n)
    got = self.files[key]
    if got is None:
      return _fit(why + [(0, False, [[("no command: whether it can go cannot be told", {"fg": "orange", "apart": True})]])], n)
    command = self.command(key)
    if not command:
      return _fit(why + [(0, False, fold("no command: " + x, 3, fg="orange", bold=True))
                         for x in filter(None, (got["why"], self.why_not(key)))], n)
    shown = command if cells(command) <= room else "too long to show here, y copies it"
    parts = why + [(1, False, [[(shown, {"bold": True, "apart": True})]])]
    lost = []
    if got["dropped"]:
      lost.append(_named("goes for good, dropped on the way: ", got["dropped"], room, ("file",)))
    elif got["dropped"] is None:
      lost.append("cannot tell what files it dropped")
    if got["reflog"]:
      lost.append("%s that only its reflog holds %s too" % (many(got["reflog"], "commit"), "goes" if got["reflog"] == 1 else "go"))
    elif got["reflog"] is None:
      lost.append("cannot tell what its reflog holds")
    goes, rest = _goes(got["goes"], room), []
    alone = got["alone"] or not (t["upon"] or t["local"] or t["tag"] or t["landed"] and t["landed"]["kind"] == "ancestor")
    if line["branch"]:
      end = " stays: ctrl-r, then tick it here"
      said = "the branch " + line["branch"] + end
      rest.append((4, False, [[(said if cells(said) <= room else "the branch" + end, {"fg": "fg_mute"})]]))
    elif alone:
      rest.append((3, True, fold("its commit %s is then on no branch" % t["oid"][:10], 1, fg="orange")))
    if not line["exact"]:
      rest.append((5, False, fold(WEAKER, 2, fg="yellow")))
    said = [goes] + lost
    if len(parts) + len(said) + len(rest) > n:  # beside each other where they fit, and what is not lost needs no words
      said = _beside(said[1:] if got["goes"] == [] and lost else said, room)
    parts += [(2, x != "nothing ignored goes along", [[(x, {"fg": "fg_mute" if x == "nothing ignored goes along" else "orange"})]]) for x in said]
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
    if "tree" in line:  # no box: it cannot be ticked
      c.put(y, 5, g["worktree"], "fg_mute")
      c.put(y, 7, cut(line["name"], split - 9), "fg_mute", bold=on, italic=True)
      c.right(y, w - 2, ago(line["ts"], s.now) if line["ts"] else "", fg="fg_mute")
      words = ("" if line["exact"] else "weaker: ") + line["why"] + (", on " + line["branch"] if line["branch"] else "")
      c.put(y, split, cut(words, w - 7 - split), "green" if line["exact"] else "yellow", italic=True)
      return
    trash = "entry" in line
    kind = line["entry"]["kind"] if trash else line["item"]["kind"]
    c.put(y, 5, g["stash"] if kind == "stash" else g[KINDS[repos.letter(line["name"]) if trash else line["letter"]]], "fg_mute")
    c.put(y, 7, cut(line["name"], split - 9), "fg_mute" if why or trash else "fg", bold=on)
    c.right(y, w - 2, ago(line["ts"], s.now) if line["ts"] else "", fg="fg_mute")
    if trash:
      words, colour = "of %s%s" % (line["at"], ", is back" if back(s, line) else ""), "fg_mute"
    elif key in self.stays:
      words, colour = "stays: " + why, "orange"
    else:
      exact = line["item"]["exact"]  # the title of the repo says why, when none in it may go
      words, colour = ("" if exact else "weaker: ") + line["item"]["why"], "fg_mute" if why else "green" if exact else "yellow"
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
      return footer(s, c, fh, act, line["name"], "green" if line["exact"] else "yellow", self._tree(s, line, room, fh - 3))
    if "entry" in line:
      e, mute = line["entry"], {"fg": "fg_mute"}
      lines = [[("removed %s from %s" % (since(line["ts"], s.now) if line["ts"] else "at a time not known", line["at"]), {}), ("it is back" if back(s, line) else "", {"fg": "green"})],
               [("u puts it back", {"bold": True}), ("tick it to remove it for good" if old(line) else "", mute)],
               [(by_hand(e, room), mute)], [("by hand its settings do not come back" if e["kind"] == "branch" else "", mute)],
               [("the backup is " + e["refs"][0][0], mute)], [(loose(line).lstrip(",; "), mute)]]
      self._heard(s)
      return footer(s, c, fh, act, line["name"], "fg", pack(lines, fh - 3, c.w))
    title, colour, rest = about(s, r, b, c.w)
    item, why, lines = line["item"], self.why_not(key), []
    if why:
      lines += fold("stays: " + why, 3, fg="orange", bold=True)
    else:
      link = {"link": b["merged"]["url"]} if item["why"].startswith("merged in #") and b["merged"] else {}
      lines.append([(item["why"], dict(link, fg="green" if item["exact"] else "yellow", bold=True))])
      if not item["exact"]:
        lines += fold(WEAKER, 2, fg="yellow")
      if item["kind"] == "branch":
        files = self.files.get(key, ())
        if files:
          lines += fold("it dropped, and no trunk ever had: " + ", ".join(files), 3, fg="orange")
        elif files is None:
          lines += fold("whether it dropped files that no trunk had cannot be told", 2, fg="orange")
        else:
          known = key in self.files
          said = "no file dropped on the way" if known else s.sign("looking for files it dropped on the way")
          lines.append([(said, {"fg": "fg_mute", "apart": True, "wait": not known})])
          self.want = None if known else key
    # the first line of a branch and the last of a stash say what the proof does
    lines += rest[1:] if item["kind"] == "branch" else rest[:-1]
    self._heard(s)
    footer(s, c, fh, act, title if item["kind"] == "branch" else line["name"], colour, pack(lines, fh - 3, c.w))


def _goes(names, room):
  """The words for what `git worktree remove` deletes without a word, as many names as fit."""
  if not names:
    return "nothing ignored goes along"
  return _named("goes for good: ", names, room, ("ignored name",))


def _named(head, names, room, what):
  """head and as many of the names as fit, else their number. Built forwards, as there may be thousands."""
  best, said = "", head
  for n, name in enumerate(names[:room]):
    said += (", " if n else "") + plain(name)
    if cells(said) > room:
      break
    full = said + (" and %d more" % (len(names) - n - 1) if n < len(names) - 1 else "")
    if cells(full) <= room:
      best = full
  return best or head + many(len(names), *what)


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
  if e["kind"] == "stash":
    return bool(r) and any(b["oid"] == e["oid"] and e["message"] in ("", b["subject"]) for b in r["stashes"])
  return bool(r) and any((b["name"], b["oid"]) == (e["name"], e["oid"]) for b in r["branches"])


def by_hand(e, room):
  """The git command that puts it back, whole or not at all. The name of a branch may be left to fill in."""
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
  return " and ".join(many(kinds.count(k), *words) for k, words in (("branch", ("branch", "branches")), ("stash", ("stash", "stashes"))) if k in kinds)


def ask(lines):
  """The question alone."""
  items, olds = [line for line in lines if "item" in line], [line for line in lines if "entry" in line]
  words = "Remove " + _count(items) if items else ""
  if olds:
    words += (", and " if items else "Remove ") + many(len(olds), "old backup") + " for good"
  return words + " in %s?" % many(len({line["key"][0] for line in lines}), "repo")


def named(line):
  return "%s: %s%s" % (line["at"], "stash " if line["key"][1] == "stash" or "entry" in line and line["entry"]["kind"] == "stash" else "", cut(line["name"], 60))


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


_KEPT = "Backups stay until you remove them, u puts one back."


def _olds(olds):
  """The notes that have to be read: what goes for good."""
  return ["For good, with no way back:"] * bool(olds) + [named(line) + loose(line) for line in olds]


def _weak(lines):
  weak = [named(line) for line in lines if not line["item"]["exact"]]
  return ["%s on the weaker proof: %s" % ("1 rests" if len(weak) == 1 else "%d rest" % len(weak), ", ".join(weak))] if weak else []


def _lost(line, files):
  """The note on the files an item dropped, "" for none."""
  if files is None:
    return "Whether %s dropped files that no trunk ever had cannot be told" % named(line)
  more = " and %d more" % (len(files) - NAMES) if len(files) > NAMES else ""
  return "%s dropped files that no trunk ever had: %s%s" % (named(line), ", ".join(files[:NAMES]), more) if files else ""


def rows(lines, files, room):
  """The lines of notes `question` may need for these ticked ones, before the look. Of a branch whose files are not known
  yet, room is kept to say that they cannot be told; that an item stays only the look can say."""
  items, olds = [line for line in lines if "item" in line], [line for line in lines if "entry" in line]
  notes = _olds(olds) + _weak(items) + [_lost(line, files.get(line["key"])) for line in items if line["item"]["kind"] == "branch"]
  return sum(len(popup._wrap(note, room)) for note in notes + [_KEPT] * bool(items))


def question(got, olds, action):
  """The box for what `judge` gave, [(line, (why, files, exact))], and the old backups. action: what a yes calls, with
  [("remove" or "empty", line)], each with the proof that is named here."""
  go = [dict(line, item=dict(line["item"], exact=exact)) for line, (why, _, exact) in got if not why]
  stay = ["%s stays: %s" % (named(line), why) for line, (why, *_) in got if why]
  if not go + olds:
    return popup.Done("nothing can go", stay, bad=False)
  notes = _olds(olds)
  must = len(notes)
  notes += _weak(go) + list(filter(None, (_lost(line, files) for line, (why, files, _) in got if not why))) + stay + [_KEPT] * bool(go)
  todo = [("remove", line) for line in go] + [("empty", line) for line in olds]
  return popup.Ask("clear", ask(go + olds), notes, lambda: action(todo), must=must)


# working ----------------------------------------------------------------
class Job:
  """As that of `act.py`. What has begun is never cut short, so there is nothing to end."""
  def __init__(self):
    self.stop, self.now = threading.Event(), []

  end = None

  def running(self):
    return self.now


def work(todo, job, tell):
  """Do [("remove", "restore" or "empty", line)] one by one, until all is done or the job stops. tell gets each with its
  result. The one place that writes, by `clean.py`."""
  halted = {}
  for what, line in todo:
    if job.stop.is_set():
      return
    path, job.now = line["key"][0], [named(line)]
    try:
      if what == "restore":
        got = clean.restore(path, line["entry"])
      elif what == "empty":
        got, = clean.empty(path, [line["entry"]], time.time())
      elif line["item"]["kind"] == "stash" and path in halted:
        got = clean._result(line["item"], halted[path])
      else:
        got, = clean.remove(path, [line["item"]], time.time())
        if clean.halts(got):
          halted[path] = "it was not begun, as another session is at work in the stashes"
    except Exception as e:
      got = clean._result(line.get("item") or line["entry"], "%s: %s" % (type(e).__name__, e))
    tell(what, line, got)


VERB = {"remove": ("stays", "is removed"), "empty": ("stays in the trash", "is gone for good"), "restore": ("is not put back", "is back")}


def open_ends(told, total, error="", undo=False):
  """What stayed and why, what is left to know, with the way back when asked, and how many were not begun."""
  stay = ["%s %s: %s" % (named(line), VERB[what][0], result["why"]) for what, line, result in told if not result["done"]]
  know = ["%s %s, but %s%s" % (named(line), VERB[what][1], result["why"], ". To put it back: " + result["undo"] if undo and result["undo"] else "")
          for what, line, result in told if result["done"] and result["why"]]
  left = total - len(told)
  return [error] * bool(error) + stay + know + ["%s not begun" % many(left, "other was", "others were")] * bool(left)


def results(told, total, error=""):
  """The box after it: what stayed and why, what is left to know, what went. told: [(what, line, result)]"""
  done = lambda *whats: sum(result["done"] for what, _, result in told if what in whats)
  gone_first = sorted(told, key=lambda one: one[0] != "empty")  # those are not on the page behind it
  fine = ["%s %s%s" % (named(line), VERB[what][1], loose(line) if what == "empty" else "") for what, line, result in gone_first if result["done"] and not result["why"]]
  stay, left = sum(not result["done"] for *_, result in told), total - len(told)
  lines = open_ends(told, total, error)
  bad = len(lines) > bool(left)
  lines += ["Select one below REMOVED, and u puts it back."] * bool(done("remove"))
  counts = [(done("remove"), "removed"), (done("empty"), "gone for good"), (done("restore"), "put back"), (stay, "not"), (left, "not begun")]
  return popup.Done(", ".join("%d %s" % c for c in counts if c[0]) or "nothing was done", lines + fine, "on the page behind this", bad)
