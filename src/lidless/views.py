"""Draws four of the views: scan, wall, tree and help; `sweep.py` has the page that clears. Each takes the State and a size and gives a Canvas.

Colour carries one meaning everywhere: red commits on no remote, yellow uncommitted files or merge,
purple stashes, green merged or landed and ready to go, stashes too, grey nothing to do, with a green sprout on a
branch that was just made. A muted red is red still
being checked for having landed, a brick half grey and half green has landed on the local base only.
Orange words and the mark `half` say that something was started and not finished.
"""
import functools
import math
import os
import re
import shlex
import textwrap
import time
from urllib.parse import quote

from . import config, repos
from .canvas import Canvas
from .glyphs import NARROW, cells, clean, cut, spinner

DAY = 86400
HEAVY = 500 << 20
PATH = 16  # as few cells of a path as are worth showing in the footer
STILL = "still looking at the folder"  # said to a y, and gone with the answer
LOOKING = "looking at the folder once more"  # for the command that a y copies
# the words of github.py's digest: (word, glyph, colour). Checks worst first
CHECKS = {"failed": ("failed", "bad", "red"), "needs": ("needs you", "needs", "orange"), "running": ("running", "running", "yellow"),
          "waiting": ("waiting", "waiting", "yellow"), "passed": ("passed", "ok", "green"), "skipped": ("skipped", "skipped", "fg_mute")}
PULL = {"open": ("open", "open", "blue"), "draft": ("draft", "draft", "fg_mute"), "closed": ("closed", "closed", "red"),
        "merged": ("merged", "merged", "purple")}
# letter of a branch kind: its word, which names its glyph
KINDS = {"F": "feature", "H": "hotfix", "B": "bugfix", "R": "review", "L": "release", "C": "chore", "M": "main", "D": "develop",
         "W": "worktree", "T": "tag", "\u2022": "other"}
BUTTONS = (("open", "open"), ("copy", "copy path"), ("lazygit", "lazygit"))
MIN_W, MIN_H = 40, 14
# what was started and not finished: (in few words, what ends it)
HALF = {"merge": ("merge not committed", "git merge --continue or --abort"),
        "rebase": ("rebase not finished", "git rebase --continue or --abort"),
        "am": ("am not finished", "git am --continue or --abort"),
        "cherry-pick": ("cherry-pick not finished", "git cherry-pick --continue or --abort"),
        "revert": ("revert not finished", "git revert --continue or --abort"),
        "bisect": ("bisect running", "git bisect reset")}


# words -----------------------------------------------------------------
def human(n):
  for unit in "BKMG":
    if n < 1000 or unit == "G":
      return ("%.1f%s" if n < 10 and unit == "G" else "%d%s") % (n, unit)
    n /= 1024


def ago(t, now=None):
  if not t:
    return "never"
  s = max(0, (time.time() if now is None else now) - t)
  for n, unit in ((7 * DAY, "w"), (DAY, "d"), (3600, "h"), (60, "m")):
    if s >= n:
      return "%d%s" % (s // n, unit)
  return "now"


def many(n, one, more=None):
  return "%d %s" % (n, one if n == 1 else more or one + "s")


def home(path):
  for h in (os.path.expanduser("~"), os.path.realpath(os.path.expanduser("~"))):  # repos are found by their real path
    if path == h or path.startswith(h + os.sep):
      return "~" + path[len(h):]
  return path


def tail(s, n):
  """The end of a path in at most n cells, which tells more than its start."""
  s = clean(s)
  if cells(s) <= n:
    return s
  while s and cells(s) > n - 1:
    s = s[1:]
  return "\u2026" + s if n > 0 else ""


def since(t, now):
  """`ago` in whole words: 3 weeks ago."""
  short = ago(t or 1, now)
  if short == "now":
    return "just now"
  return many(int(short[:-1]), {"w": "week", "d": "day", "h": "hour", "m": "minute"}[short[-1]]) + " ago"


def forked(s, found):
  """What `repos.fork` found, in words."""
  name, behind, ts = found
  return "%d behind %s, forked %s" % (behind, name, since(ts, s.now)) if behind else "up to date with " + name


def verdict(rs):
  """(what to say, is it safe). The one place that decides."""
  risky, broken = sum(1 for r in rs if r["n"]), sum(1 for r in rs if r["error"])
  if risky:
    return "%s work only on this machine" % many(risky, "repo keeps", "repos keep"), False
  if broken:
    return "%s could not be read" % many(broken, "repo"), False
  if proving(rs):
    return "still checking %s" % many(proving(rs), "brick"), False
  return "it is safe, sign off", True


def proving(rs):
  """How many bricks are still being checked for having landed, but for those GitHub has cleared. The stashes are one."""
  return sum(b["proving"] and not b["merged"] for r in rs for b in r["bricks"]) + sum(any(b["proving"] for b in r["stashes"]) for r in rs)


def look(b):
  """What an item's commits are when its counts do not say: "proving", still being checked; "local", landed on
  the local base only; "landed"; else "". Files, a merge and anything unfinished win over all three."""
  if b["edit"] + b["new"] + b["merge"] or b["doing"]:
    return ""
  counts = b["commit"] or b["kind"] == "stash" and not repos.on_remote(b["landed"])
  if b["landed"]:
    return ("local" if counts else "") if b["landed"]["local"] else "" if counts else "landed"
  return "proving" if b["proving"] and counts else ""


def sprout(b):
  """Is it shown as a brand new branch? What GitHub knows of it wins, and so do commits that only it counts."""
  return bool(b.get("fresh")) and not (b["merged"] or b["pr"] or b["commit"] or b["other"])


def all_proving(r):
  """Is all of a repo's red still being checked?"""
  red = [b for b in r["bricks"] if b["commit"]]
  return not r["error"] and bool(red) and all(look(b) == "proving" for b in red)


def unfinished(r):
  """What a repo has started and not finished, each kind once."""
  words = {t["doing"] for t in r["trees"]} | ({"merge"} if r["merge"] else set())
  return [said for word, (said, _) in HALF.items() if word in words]


def stashes_landed(r):
  """Have all of a repo's stashes landed, so that their brick is green?"""
  return bool(r["stashes"]) and not repos.stashes(r)


def agent_face(s, r):
  """What stands before a repo's name: its face and a space, else "". On the wall it has the `s.seat` columns before
  every name."""
  face = (r["face"] or {}).get(s.g.tier)
  return face + " " if face else ""


def face_style(r, fg="fg"):
  """`fg` and bold while an agent works in the repo, else muted."""
  return {"fg": fg, "bold": True} if r.get("agent") else {"fg": "fg_mute"}


def ident(b):
  """What tells an item from the others of its repo. Two worktrees may well have the same name, or a ref of the same name,
  and stash@{0} is another one after a drop."""
  if b["kind"] == "stash":
    return "stash", b["folder"] or b["oid"] or b["name"]
  if b["kind"] == "ref":
    return "ref", b["name"] + ("\0" + b["folder"] if b["folder"] else "")
  return b["kind"], b.get("path") or b.get("folder") or b["name"]


def place(r, b):
  """The folder of an item, that of the repo where it has none of its own."""
  if b and b["kind"] == "ignored":
    return os.path.join(os.path.dirname(r["path"]), b["name"])
  return b and (b["tree"] or b["path"]) or r["path"]


def tone(b):
  """An item's colour: the one thing to do about it. None for one landed here, which is grey and green."""
  if b["kind"] == "stash":
    return "green" if look(b) == "landed" else "purple"
  if look(b) == "proving":
    return "red_mute"
  if look(b) == "local":
    return None
  if b["commit"]:
    return "red"
  if b["edit"] + b["new"] + b["merge"]:
    return "yellow"
  return "green" if b["clear"] else None


def groups(s, checks):
  """[(glyph, count, colour)] of a commit's checks, worst first."""
  return [(s.g[glyph], checks[group], colour) for group, (_, glyph, colour) in CHECKS.items() if group in checks]


# pieces ----------------------------------------------------------------
def pixels(c, y, x, h, w, pixel):
  """Draws in half blocks, two to a cell: pixel(column, row) gives a colour or None."""
  for r in range(h):
    for i in range(w):
      top, low = pixel(i, 2 * r), pixel(i, 2 * r + 1)
      if top and low:
        c.put(y + r, x + i, "\u2580", top, low)
      elif top or low:
        c.put(y + r, x + i, "\u2580" if top else "\u2584", top or low)


def eye(c, y, x, h, w, look=0.0, hues=("yellow", "orange", "red")):
  """Half-block pixels, two per cell. `look` turns the iris from -1 to 1."""
  def pixel(i, j):
    u, v = (i + .5) / w * 2 - 1, (j + .5) / h - 1
    if abs(v) > (1 - u * u) ** .9:
      return None
    dx, dy = (u - look * .45) * w / 2, v * h
    if abs(dx) < h * .11 * (1.2 - abs(v)) and abs(v) < .72:
      return None
    d = math.hypot(dx * .85, dy) / h
    return hues[0] if d < .42 else hues[1] if d < .72 else hues[2] if d < 1.05 else "surface_2"
  pixels(c, y, x, h, w, pixel)


def looking(s):
  """Is a scan under way or GitHub being asked. The scan view has a sign of its own."""
  return (s.busy or s.asking) and s.view != "scan"


def waiting(s):
  """Is anything out that no line of this view waits for by itself: the sign beside the cross. The help has no footer,
  so also the look for a copy."""
  page = s.page
  return s.view != "scan" and bool(looking(s) or s.sizing or s.deck() or proving(s.repos) or page and (page.due or page.reading)
                                   or s.view == "help" and s.reading)


def exit_button(s, c, fg="fg_mute", alone=True):
  """Three cells in the top right corner, the last one included, so that a thumb hits it. The first one has the sign of a
  look that is under way, where it moves nothing, unless there is one beside it already."""
  on = s.pointed == ("quit",)
  sign = s.sign() if alone and waiting(s) else " "
  c.put(0, c.w - 3, "%s%s " % (sign, s.g["quit"]), "fg" if on else fg, "surface_2" if on else None, bold=True, act=("quit",))


def headline(s, c):
  text, safe = verdict(s.repos)
  colour = "green" if safe else "red"
  c.fill(0, 0, c.w, colour)
  left = proving(s.repos)
  sign = spinner(s.now, s.g.tier)
  if left or looking(s):
    s.sign()
  short = "%s%d" % (sign, left) if left else ""
  # the sign has its room also where the verdict has to give some up
  said = s.sign(text) if text.startswith("still ") else s.g("ok" if safe else "warn", text)
  end = c.put(0, 1, cut(said, c.w - 4 - (left and cells(short) + 2)), "on_accent", bold=True) + 2
  notes, count = ["%s checking %d" % (sign, left)] if left else [], None
  if looking(s):  # until GitHub has answered too, and as wide all the time, so that the sign stays in its place
    count = "%s %*d/%d" % (sign, len(str(s.total)), s.scanned, s.total)
    notes = ["checking %d" % left] * bool(left) + [count]
  if s.now - s.seen >= 60:
    notes.append("seen %s ago" % ago(s.seen, s.now))
  broken = sum(1 for r in s.repos if r["error"])
  if broken and any(r["n"] for r in s.repos):
    notes.append(s.g("bad", "%d unreadable" % broken))
  half = sum(1 for r in s.repos for t in r["trees"] if t["doing"])
  if half:
    notes.append(s.g("half", "%d half done" % half))
  old = sum(1 for r in s.repos if r["remote"] and (not r["fetched"] or s.now - r["fetched"] > s.stale * DAY))
  if old:
    notes.append(s.g("clock", "%d stale" % old))
  while notes and end + cells("  ".join(notes)) > c.w - 3:
    if left and len(notes) == 1 and notes[0] != short:
      notes[0] = short
    else:
      notes.pop()
  if count in notes:  # it was the last to give way, and stands last
    notes.append(notes.pop(notes.index(count)))
  c.right(0, c.w - 3, "  ".join(notes), fg="on_accent")
  exit_button(s, c, "on_accent", sign not in "".join(notes))


def totals(s, c, y):
  t = lambda k: sum(r[k] for r in s.repos)
  clear = sum(b["clear"] for r in s.repos for b in r["branches"] + r["trees"]) + sum(map(stashes_landed, s.repos))
  here = sum(look(b) == "local" for r in s.repos for b in r["bricks"])
  parts = [("commit", t("commit"), "commit", "red"), ("edit", t("edit") + t("new"), "file", "yellow"),
           ("half", t("merge"), "merge", "yellow"),
           ("stash", sum(len(repos.stashes(r)) for r in s.repos), "stash", "purple"), ("broom", clear, "to clear", "green"),
           ("ok", here, "landed here", "green"),
           ("bad", t("fail"), "failing", "red"), ("pr", sum(len(r["mine"]) for r in s.repos), "your PR", "blue"),
           ("commit", t("other"), "not yours", "fg_mute")]
  # what opens the page that clears: with nothing left to clear the way back, last, so that it pushes nothing off
  way = (clear, "to clear", "green") if clear else (t("removed"), "removed", "fg_mute")
  parts += [("broom",) + way] * (not clear)
  # about the whole wall, so here and not among the buttons of the footer
  words = " fetch all "
  end = c.w - 1 - len(words) if c.w >= NARROW else c.w
  # beside the totals it would cost a phone the stashes; above them it is on the left, far from the cross
  c.put(*(y, end) if c.w >= NARROW else (y - 1, 1), words, bg="surface_3" if s.pointed == ("fetch-all",) else "surface_2", bold=True, act=("fetch-all",))
  x = 1
  for i, (icon, n, word, colour) in enumerate(p for p in parts if p[1]):
    word = word if word in ("to clear", "landed here", "failing", "not yours", "removed") else many(n, word, word + "es" if word == "stash" else None).split(" ", 1)[1]
    icon = s.g[icon] + " " if s.g[icon] and s.g[icon] != "PR" else ""
    size, act = cells(icon) + len(str(n)) + 1 + len(word), ("clear",) if word == way[1] else None
    if x + size > end - 1:
      break
    if act and s.pointed == act:
      c.fill(y, x, size, "surface_2")
    c.hits += [(y, x, x + size, act)] * bool(act)
    x = c.put(y, x, icon, colour)
    quiet = word in ("not yours", "removed")
    x = c.put(y, x, n, bold=not quiet, italic=quiet, fg="fg_mute" if quiet else "fg")
    x = c.put(y, x, " " + word, "fg_mute") + 2
  if way[0] and not any(act == ("clear",) for *_, act in c.hits):  # a thumb has no other way to that page
    x, act = len(words) + 3 if c.w < NARROW else 1, ("clear",)
    for text, style in ((s.g["broom"] + " ", {"fg": way[2]}), (way[0], {"bold": True} if clear else {"fg": "fg_mute", "italic": True}), (" " + way[1], {"fg": "fg_mute"})):
      x = c.put(y - 1, x, text, act=act, bg="surface_2" if s.pointed == act else None, **style)


def _fits(parts, w):
  """Do these fit on one line of the footer?"""
  return sum(cells(text) + style.get("gap", 2) for text, style in parts) - 2 <= w - 4


def follow(lines, part, w):
  """Puts a part behind the first of the lines, or below them all where it does not fit there."""
  if lines and lines[0] and _fits(lines[0] + [part], w):
    lines[0].append(part)
  else:
    lines.append([part])


def pack(lines, n, w):
  """At most n lines where the first ones fit beside each other, so that a low footer drops less. Where only one is
  left, what to do goes before how much, which the brick says too. A line that is still to come stays apart: nothing
  may move when it does."""
  lines = [p for p in lines if p]
  while len(lines) > max(n, 1) and not lines[1][0][1].get("apart"):
    both = [p for p in lines[0] + lines[1] if p[0]]
    if _fits(both, w):
      lines[:2] = [both]
    elif n < 2 and lines[1][0][1].get("bold"):
      del lines[0]
    else:
      break
  return lines


def _hints(s, act):
  """[(key, as it is read, its words, their rank among the general ones or None)] of what the keys do here and now."""
  key = act[1:] if s.view == "clean" and act[0] == "item" else None
  return [(name, shown, word, rank) for name, shown, rank, does in HINTS for word in [does(s, key)] if word]


def _take(hints, left, path):
  """The hints that a row has room for, whole and in the order in which they give way, and the cells they take, each with
  the two before it. left: cells after the buttons; path: those kept for the path."""
  taken, used = [], 0
  for hint in hints:
    size = cells(hint[1]) + cells(hint[2]) + 2
    if used + size + (path or -2) > left:
      break
    taken.append(hint)
    used += size
  return taken, used


def buttons(s, c, act):
  """The last inner line of the footer. Each button carries what it acts on: the item the footer shows. At its right end
  the keys of the moment, which give way to the buttons, and those that hold everywhere to the path too."""
  y, x = c.h - 2, 2
  each = list(BUTTONS)
  if act[0] == "item":  # its own action comes last, and is the last to give way
    each[2:] = s.page.buttons(act[1:])
    if act[2] == "tree":
      del each[0]  # no web page of its own, and the path wants the room
    while sum(len(words) + 4 for _, words in each) > c.w - 2:
      del each[0]
  for name, words in each:
    if name is None:  # its place, until it is known what it does
      x = c.put(y, x, " %s " % words, "fg_mute", "surface_1") + 2
    elif name != "lazygit" or s.lazygit:
      on = s.pointed and s.pointed[0] == name and len(s.pointed) > 1
      x = c.put(y, x, " %s " % words, bg="surface_3" if on else "surface_2", bold=True, act=(name, act)) + 2
  r, b = s.find(act)
  at, before = place(r, b), ""
  if at == r["path"] and (at not in (b["tree"], b["path"]) if b else act[0] == "brick"):
    before = "repo "  # the item has no folder of its own
  elif b and b["kind"] != "ignored" and s.g["tree"]:
    before = s.g["tree"] + " "
  at, left = home(at), c.w - 2 - x
  hints = _hints(s, act)
  moment = [h for h in hints if h[3] is None]
  mine, used = _take(moment, left, 0)
  path = cells(before) + min(PATH, cells(at))
  path = path if used + path <= left else 0
  general = [h for h in hints if h[3] is not None] if mine == moment else []  # the first to give way
  general, more = _take(sorted(general, key=lambda h: h[3]), left - used, path)
  used += more
  if path:
    c.put(y, c.put(y, x, before, "fg_mute"), tail(at, left - used - cells(before)), "fg_mute", italic=True)
  if s.box:  # the keys are the box's: the row is laid out as before, so that nothing in it moves
    return
  x = c.w - used
  for name, shown, word, _ in (h for h in hints if h in mine + general):
    if name == "ctrl-r" and s.busy:  # a scan runs: its place alone, or the others would move
      x += cells(shown) + cells(word) + 2
      continue
    live = name != "y" or s.page.command(act[1:]) and not s.reading  # else its place, while the folder is read
    on = s.pointed == ("key", name)
    k = dict(bg="surface_3" if on else None, act=("key", name) if live else None)
    x = c.put(y, x, shown, "fg" if live else "fg_mute", bold=bool(live), **k)
    x = c.put(y, x, word, "fg_mute", **k) + 2


SIZE = re.compile(r"((?:\bover )?(?<![\w.])\d+(?:\.\d)? [KMGT]?B\b|\bnot counted\b)")


def put_sized(c, y, x, text, fg, **style):
  """As Canvas.put, with the sizes in it in a quiet colour of their own, so that they and the names can be told apart."""
  for i, part in enumerate(SIZE.split(text)):
    x = c.put(y, x, part, "fg_dim" if i % 2 else fg, **style)
  return x


def footer(s, c, h, act, title, lines):
  """In h rows, of which the last inner one is kept free for buttons. The title has no colour: the lines below say it."""
  y = c.h - h
  c.box(y, 0, h, c.w, "fg_mute" if s.pin else "surface_3")
  c.put(y, 2, " %s " % cut(title, c.w - 8), bold=True)
  buttons(s, c, act)
  lines = [p for p in lines if p]
  if any(style.get("wait") for parts in lines[h - 3:] for _, style in parts):  # its line has no room, the sign stays
    c.put(y, c.w - 4, s.sign(), "fg_mute")
  for r, parts in enumerate(lines[:h - 3], 1):
    x = 2
    for text, style in parts:
      style.pop("apart", None)
      style.pop("wait", None)
      if x < c.w - 4 and text:
        gap, put = style.pop("gap", 2), functools.partial(put_sized, c) if style.pop("sizes", False) else c.put
        x = put(y + r, x, cut(text, c.w - 2 - x), **style) + gap
  if s.message == STILL and s.view != "clean":  # its page is gone, and no answer will come
    s.message = ""
  hint = s.message or s.reading or "? help"  # the look goes on once another key has cleared its message
  if hint in (STILL, LOOKING):  # no other message waits for anything
    hint = s.sign(hint)
  quiet = not (s.message or s.reading)
  c.right(c.h - 1, c.w - 2, " %s " % cut(hint, c.w - 6), fg="fg_mute" if quiet else "fg", act=("help",) if quiet else None)


def stopped(g, b, w):
  """The footer lines of an item with something unfinished: what, and what ends it, which goes below
  when the two do not fit on one."""
  said, end = HALF[b["doing"]]
  if b["merge"] and b["doing"] != "merge":
    said = said + ", " + HALF["merge"][0]
  if b["doing"] in ("rebase", "am") and b["step"]:
    at = " stopped at " + b["step"]
    of = " of " + cut(b["rebasing"], max(8, w - 4 - cells(g("half", b["doing"] + " of " + at)))) if b["rebasing"] else ""
    said = b["doing"] + of + at + (", " + HALF["merge"][0] if b["merge"] else "")
  what, how = (g("half", said), {"fg": "orange", "bold": True}), (end, {"fg": "fg_mute"})
  return [[what, how]] if cells(what[0]) + 2 + cells(end) <= w - 4 else [[what], [how]]


def alone(b):
  """A detached worktree whose others' commits nothing else holds."""
  return repos.detached(b) and not (b["doing"] or b["upon"] or b["local"] or b["tag"] or b["twin"] or b["commit"]) and bool(b["other"])


def standing(b, w):
  """The footer lines that say where a detached worktree stands and what to do. Words give way before
  a branch name is cut, and a command never is."""
  if not repos.detached(b) or b["doing"]:
    return []
  room, dim = w - 4, {"fg": "fg_mute"}
  if b["upon"]:
    return [[("on " + cut(b["upon"], room - 3), dim)]]
  if b["merged"]:
    p = b["merged"]
    head, end = "from " + p["branch"], ", merged in #%d" % p["number"]
    tail = "" if b["scanned"][0] or b["files"] or b["keeps"] else ", nothing of yours here"
    if cells(head + end + tail) > room:
      head, tail = "from " + cut(p["branch"], room - 5 - cells(end)), ""
    return [[(head + end + tail, {"fg": "green" if b["clear"] else "fg_mute", "link": p["url"]})]]
  also = next((words + cut(b[k], room - cells(words)) for k, words in (
    ("local", "also on the branch "), ("tag", "also in the tag "), ("twin", "also in the worktree ")) if b[k]), "")
  if b["commit"] and not b["local"]:  # a tag is no remote, and is not where work goes on
    end = "git switch -c <name> keeps them"
    said = next((x for x in ("yours, on no branch: " + end, "on no branch: " + end) if cells(x) <= room), end)
    return [[(said, {"fg": "red", "bold": True}), (also if cells(said) + 2 + cells(also) <= room else "", dim)]]
  if also:
    return [[(also, dim)]]
  if not b["other"]:
    return []
  head = "%s only in this folder, by " % many(b["other"], "commit")
  head, more = head + cut(b["by"], max(8, room - cells(head))), "in no merged pull request"
  if not b["unproven"]:
    return [[(head, {})]]
  return [[(head + ", " + more, {})]] if cells(head) + 2 + cells(more) <= room else [[(head, {})], [(more, {})]]


def keeping(r, b, w):
  """The footer line of a tag or another ref: that only it holds the commits, and what puts them on a branch, to
  be pushed as any other. A pushed tag would do only until the answer of the remote is too old: git keeps no note of the tags one has."""
  it = "it" if b["commit"] == 1 else "them"
  what = "only %s holds %s" % (("the tag " if b["kind"] == "tag" else "refs/") + b["name"], it)
  if not r["remotes"]:
    said = [what + ", and there is no remote to push to", "no remote to push %s to" % it]
  else:
    # the id where the name is too long, is not shown as it is, or means something only in its own worktree
    exact = ("tags/" if b["kind"] == "tag" else "refs/") + b["name"]  # a branch or ORIG_HEAD may have the bare name
    names = ([shlex.quote(exact)] if clean(b["name"]) == b["name"] and not b["name"].startswith("worktree/") else []) + [b["oid"][:10]]
    commands = ["git branch <name> " + name for name in names]
    said = [before + command + after for before, after in ((what + ": ", ", then push it"), ("", ", then push it"), ("", "")) for command in commands]
  return [[(next((x for x in said if cells(x) <= w - 4), said[-1]), {"fg": "red", "bold": True})]]


def saving(r, b, w):
  """The footer line of a worktree whose files are out of sight: what puts its commits on a branch, one id at a time."""
  if not b["keep"]:
    return []
  command = "git branch <name> " + b["keep"][:10]
  push = ", then push it" if r["remotes"] else ""
  said = "only what git keeps about it holds %s: " % ("it" if b["commit"] == 1 else "them") + command + push
  return [[(next((x for x in (said, command + push) if cells(x) <= w - 4), command), {"fg": "red", "bold": True})]]


def checked(s, b):
  """The words for what is known of an item having landed: what, on which base, by which commit. None for nothing."""
  g = s.g
  proof = b["landed"]
  if look(b) == "landed":
    return g("broom", "landed in %s%s" % (proof["base"], " as " + proof["commit"][:7] if proof["commit"] else ", in several commits"))
  if look(b) == "local":
    return g("ok", "landed in %s here, %s is not pushed" % (proof["base"], proof["base"]))
  return s.sign("checking whether it has landed") if look(b) == "proving" else None


def about(s, r, b, w):
  """Footer for one item: (title, lines)."""
  g, dim = s.g, {"fg": "fg_mute"}
  if b["kind"] == "ignored":
    return b["name"], [[(human(b["size"]), {"fg": "orange", "bold": True}), ("ignored by git, so only on this disk", dim)]]
  if b["kind"] == "stash":
    said = checked(s, b)
    return b["name"], [[(b["subject"], {})], [("%s old" % ago(b["ts"], s.now), dim), ("shared by every worktree", {"fg": "fg_mute", "italic": True})],
                                said and [(said, dict(dim, wait=True) if look(b) == "proving" else {"fg": "green", "bold": True})]]
  state = []
  for n, icon, text, style in ((b["commit"], "commit", "%d on no remote", {"fg": "red", "bold": True}),
                               (b["edit"], "edit", "%d edited", {"fg": "yellow", "bold": True}),
                               (b["new"], "new", "%d new", {"fg": "sky", "bold": True}),
                               (b["other"], "commit", "%d on no remote, merges or not yours", {"fg": "fg_mute", "italic": True}),
                               (b["behind"], "down", "%d behind", {"fg": "teal"})):
    if n:
      state.append((g(icon, text % n), style))
  if b["keeps"]:
    state.append((g("commit", "%s own refs hold %s" % ("its" if b["kind"] == "tree" else "its worktree's", many(b["keeps"], "commit"))), {"fg": "red", "bold": True}))
  if b["merged"] and repos.detached(b):  # its own line says from where
    if b["clear"]:
      state.append((g("broom", "nothing on it that is not merged"), {"fg": "green", "bold": True}))
    elif not state:
      state.append((g("broom", "merged"), {"fg": "fg_mute"}))
  elif b["merged"]:
    state.append((g("broom", "merged in #%d" % b["merged"]["number"]), {"fg": "fg_mute" if b["held"] or b["keeps"] else "green", "bold": True, "link": b["merged"]["url"]}))
  elif sprout(b):
    state.append((g("sprout", "new, nothing committed yet"), {"fg": "green"}))
  elif look(b) == "landed":
    state.append((checked(s, b), {"fg": "green" if b["clear"] else "fg_mute", "bold": True}))
  elif b["clear"]:
    state.append((g("broom", "nothing on it that is not merged"), {"fg": "green", "bold": True}))
  p = b["pr"]
  if b.get("stacked"):  # from github.py: in a branch on the remote, so no longer counted, and in no trunk
    up = b["stacked"]
    number = " (#%d)" % up["number"] if up["number"] else ""
    ends = [number + ", not in %s yet" % up["trunk"], ", not in %s yet" % up["trunk"]]
    end = next((x for x in ends if cells(up["base"] + x) + 9 <= w), ends[-1])
    state.append((g("merged", "in " + cut(up["base"], max(8, w - 9 - cells(end))) + end), {"fg": "purple", "bold": True, "link": up["pull"]["url"]}))
  elif p and p["state"] == "merged" and not b["merged"]:  # not into a trunk, so its commits still count
    state.append((g("merged", "merged into %s in #%d" % (p["base"], p["number"])), {"fg": "purple", "bold": True, "link": p["url"]}))
  here = []
  if look(b) == "local":
    here = [[(checked(s, b), {"fg": "green", "bold": True})]]
  elif look(b) == "proving":
    here = [[(checked(s, b), {"fg": "red_soft", "wait": True})]]
  lines = [state or (None if b["held"] else [(g("ok", "in sync"), {"fg": "green"})])] + here
  if b["astray"]:
    follow(lines, (b["astray"], dim), w)
  lines += keeping(r, b, w) if b["letter"] == "T" else saving(r, b, w) or standing(b, w)
  if b["doing"]:
    lines += stopped(g, b, w)
  if b["subject"]:
    lines.append([(ago(b["ts"], s.now), dim), (b["subject"], {})])
  at = repos.bases(r, b)
  if at:  # its line is there before the answer is, so that nothing moves when it comes
    s.want = (r["path"], b["oid"]), b["ts"], at
    key = s.want[0]
    found, style = s.bases.get(key), {"fg": "fg_mute", "apart": True}
    said = forked(s, found) if found else ""
    if key not in s.bases and s.late(key):
      said, style["wait"] = s.sign(), True
    lines.append([(said, style)])
  if p:
    word, glyph, colour = PULL[p["state"]]
    number = "PR #%d" % p["number"] if g.tier == "plain" else g(glyph, "#%d" % p["number"])
    marks = [(icon + str(n), {"fg": hue, "gap": 1}) for icon, n, hue in groups(s, p["checks"])]
    if marks:
      del marks[-1][1]["gap"]
    lines.append([(number, {"fg": colour, "bold": True, "link": p["url"]}), (word if p["state"] != "open" else "", {"fg": colour})] + marks +
                 [(p["title"], {"link": p["url"]})])
  if b["files"]:
    lines.append([(os.path.basename(n.rstrip("/")), {"fg": "sky" if k == "new" else "yellow"}) for k, n in b["files"][:8]])
  links = []
  t = config.ticket(b["branch"] or b["name"], s.conf)
  if t:
    links.append((g("ticket", t[0]), {"fg": "blue", "link": t[1]}))
  if b["kind"] == "branch":
    links.append((g("link", "remote"), {"fg": "blue", "link": branch_url(r, b)}) if b["up"] and r["web"] else
                 ("" if b["up"] or b["astray"] else "no upstream", dim))
  lines.append(links)
  if look(b) == "proving":
    for parts in filter(None, lines):
      for _, style in parts:
        if style.get("fg") == "red":
          style["fg"] = "red_soft"
  return b["name"], lines


def branch_url(r, b):
  return "%s/tree/%s" % (r["web"], quote(os.fsencode(b["name"]), safe="/"))


def about_repo(s, r):
  g, dim = s.g, {"fg": "fg_mute"}
  if r["error"]:
    return r["name"], [[(g("bad", r["error"]), {"fg": "red", "bold": True})], [(home(r["path"]), {"fg": "fg_mute", "italic": True})]]
  looking, left = all_proving(r), len(repos.stashes(r))
  landed = len(r["stashes"]) - left
  state = [(s.sign(text) if icon == "proving" else g(icon, text), dict(fg=colour, bold=True, **({"wait": True} if icon == "proving" else {}))) for n, icon, text, colour in (
    (r["commit"], "proving" if looking else "commit", many(r["commit"], "commit") + (", being checked" if looking else ""),
     "red_soft" if looking else "red"), (r["edit"] + r["new"], "edit", many(r["edit"] + r["new"], "file"), "yellow"),
    (left, "stash", many(left, "stash", "stashes"), "purple"), (landed, "broom", many(landed, "stash", "stashes") + " landed", "green")) if n]
  state += [(g("half", said), {"fg": "orange", "bold": True}) for said in unfinished(r)]
  if not state:
    state = [(g("ok", "clean"), {"fg": "green"})]
  if r["behind"]:
    state.append((g("down", "%d behind" % r["behind"]), {"fg": "teal"}))
  if r["other"]:
    state.append(("%d not yours" % r["other"], {"fg": "fg_mute", "italic": True}))
  links = []
  if r["web"]:
    links.append((g("link", "%s/%s" % (r["owner"], r["repo"])), {"fg": "blue", "link": r["web"]}))
  if r["prs"]:
    yours = ", %d yours" % len(r["mine"]) if r["mine"] else ""
    links.append((("%d PRs open%s" if g.tier == "plain" else g("pr", "%d open%s")) % (r["prs"], yours), {"fg": "blue", "link": r["web"] + "/pulls"}))
  if r["ci"]:
    icon, n, colour = groups(s, r["ci"])[0]
    links.append(("%s%d checks" % (icon, n) + (" on %s" % clean(r["ci_on"]) if r["ci_on"] else ""), {"fg": colour, "link": r["web"] + "/actions"}))
  disk = [(g("clock", "fetched %s" % ago(r["fetched"], s.now)) if r["remote"] else "never pushed or fetched" if r["remotes"] else "no remote", dim)]
  weight = sum(n for n, _ in r["ignored"] or ())
  if weight > 5 << 20:
    disk += [(g("disk", "%s ignored" % human(weight)), {"fg": "orange" if weight > HEAVY else "fg_mute"}), (r["ignored"][0][1], {"fg": "fg_mute", "italic": True})]
  elif r["ignored"] is None and r["path"] in s.sizing:
    disk.append((s.sign(), {"fg": "fg_mute", "wait": True}))
  return r["name"], [state, links, disk]


def tell(s, c, h, act, r, b):
  """The footer for an item, or for a repo."""
  title, lines = about(s, r, b, c.w) if b else about_repo(s, r)
  footer(s, c, h, act, title, pack(lines, h - 3, c.w))


# scan ------------------------------------------------------------------
def scan(s, w, h):
  c = Canvas(w, h)
  c.fill(0, 0, w, "surface_1")
  c.put(0, 1, s.sign("looking at %s" % many(s.total, "repo") if s.total else "looking for repos"), bold=True)
  if s.total:
    c.right(0, w - 3, "%d/%d" % (s.scanned, s.total), fg="fg_mute")
  exit_button(s, c)
  eh = max(3, min(9, h // 3))
  ew = min(w - 4, eh * 5)
  look = math.sin(s.now * 2.4) if s.g.tier == "nerd" else 0
  eye(c, 2, (w - ew) // 2, eh, ew, look)
  y, x = 3 + eh, 1
  for n, (path, name) in enumerate(s.found):
    r = s.partial.get(path)
    name = cut(name, w - 4)
    if x + cells(name) > w - 1:
      y, x = y + 1, 1
    if y >= h - (len(s.found) - n > 1):
      c.put(h - 1, 1, "+%d more" % (len(s.found) - n), "fg_mute", italic=True)
      break
    x = c.put(y, x, name, "surface_3" if r is None else "red" if r["error"] or r["commit"] else "yellow" if r["edit"] + r["new"] else
              "purple" if r["stashes"] else "yellow" if r["merge"] else "orange" if unfinished(r) else "green",
              bold=bool(r and (r["n"] or r["error"]))) + 3
  return c


# wall ------------------------------------------------------------------
def shortcut(r):
  """What follows a repo's name: the key that opens it."""
  return " " + r["key"].lower() if r["key"] else ""


def weight(r):
  """What the size of a tile goes by: its bricks."""
  return max(len(r["bricks"]) + bool(r["stashes"]), 1)


def on_wall(r):
  """Has it a tile? An answer that comes later neither takes one away nor brings one, see `App._done`, but for work
  that only this machine has."""
  if r["wall"] is not None:
    return bool(r["wall"] or r["n"] or r["error"])
  return bool(r["n"] or r["error"] or r["mine"] or unfinished(r) or stashes_landed(r) or any(b["clear"] for b in r["branches"] + r["trees"]))


NARROWEST, LOWEST = 16, 3  # a tile with room for a brick
LONGEST = 28  # as much of a name as widens a tile: four tiles of that stand side by side in 160 columns


def halves(items):
  """A tree of [(weight, least columns)]: (columns, None) of a tile, or (share of the first, (first, second))."""
  if len(items) == 1:
    return items[0][1], None
  total, acc, best = sum(v for v, _ in items), 0, None
  for i, (v, _) in enumerate(items[:-1], 1):
    acc += v
    if best is None or abs(acc - total / 2) < best[0]:
      best = (abs(acc - total / 2), i, acc / total)
  _, i, part = best
  return part, (halves(items[:i]), halves(items[i:]))


def above(part, h):
  """The rows of the upper of two."""
  return min(max(round(h * part), LOWEST), h - LOWEST)


def least(node, h, known):
  """The least columns the tiles of a tree need in h rows. known: the answers so far."""
  size, two = node
  if not two:
    return size if h >= LOWEST else math.inf
  key = id(node), h
  if key not in known:
    a = above(size, h)
    known[key] = min(least(two[0], h, known) + least(two[1], h, known),
                     max(least(two[0], a, known), least(two[1], h - a, known)) if h >= 2 * LOWEST else math.inf)
  return known[key]


def split(node, y, x, h, w, known):
  """Treemap: halve the weight, cut the longer side (a cell is about twice as tall as wide), or the other one
  where the names would not fit. The tree has to fit, see `least`. Gives [(y, x, h, w)]."""
  part, two = node
  if not two:
    return [(y, x, h, w)]
  first, second = two
  left, right = least(first, h, known), least(second, h, known)
  a = above(part, h)
  stacks = h >= 2 * LOWEST and max(least(first, a, known), least(second, h - a, known)) <= w
  if left + right <= w and (not stacks or w > h * 2.4 or h < 8):
    a = min(max(round(w * part), left), w - right)
    return split(first, y, x, h, a, known) + split(second, y, x + a, h, w - a, known)
  return split(first, y, x, a, w, known) + split(second, y + a, x, h - a, w, known)


def grid(n, h, w):
  """How a tile shows n bricks: (bricks in a row, rows of one, bricks there is room for)."""
  per = max(1, (w - 3) // 6)
  tall = 2 if -(-n // per) * 2 <= h - 1 else 1
  return per, tall, per * ((h - 2 + (tall == 2)) // tall)


@functools.lru_cache(8)  # for the frames of a loading sign
def fill(sizes, h, w):
  """The places (y, x, h, w) of tiles that fill h rows, every one tall enough to show a brick, or None. sizes: (bricks,
  cells of the name, columns beside it, rows above the bricks) of each. Of the ways to share the room, from by size to
  all the same and from whole names to cut ones, the one that hides the least, a brick for three letters."""
  best = None
  for longest in range(LONGEST, -1, -2):
    for power in (.8, .4, 0):
      tree, known = halves([(max(n, 3) ** power, max(NARROWEST, beside + min(name, longest))) for n, name, beside, _ in sizes]), {}
      if least(tree, h, known) > w:
        continue
      places = split(tree, 0, 0, h, w, known)
      lost = sum(3 * max(0, n - grid(n, th - over, tw)[2]) + max(0, min(name, LONGEST) + beside - tw) for (n, name, beside, over), (_, _, th, tw) in zip(sizes, places))
      if best is None or lost < best[0]:
        best = lost, places
      if not lost:
        return places
  return best and best[1]


def fit(s, risky, h, w):
  """The tiles of the wall, none where they do not fit. They go by what a scan leaves as it is: room for the checks is there before
  GitHub answers, and for a face before swarmdeck has told of one, so that neither moves a tile."""
  sizes = tuple((r["wall"] or weight(r), cells(clean(r["name"])), 6 + s.seat + len(shortcut(r)) + 2 * (r["host"] == "github.com"), int(bool(r["error"] and (r["bricks"] or r["stashes"])))) for r in risky)
  return [(r,) + at for r, at in zip(risky, fill(sizes, h, w) or ())]


def detail(s, b):
  n = b["commit"] or b["edit"] + b["new"] or alone(b) and b["other"]
  if n:
    return "%2s" % (n if n < 100 else "++")
  p = b["pr"]
  if p and p["checks"]:  # only an open one has them
    icon, n, _ = groups(s, p["checks"])[0]
    return icon + (str(n) if n < 10 else "+")
  if p:
    return " " + s.g[PULL[p["state"]][1]]
  if sprout(b):
    return " " + s.g["sprout"]
  return " " + s.g["broom"] if b["clear"] and look(b) == "landed" else "  "


def half_mark(s, b):
  """The first cell of a brick and of a row's letter. An icon for being checked would crowd that of the branch."""
  return s.g["half"] if b["doing"] else s.g["proving"] if look(b) == "proving" and s.g.tier == "plain" else " "


def face(s, c, y, x, b, stashes=0, hot=False, act=None, over=False):
  """The five cells of a brick, b None for that of the stashes, of which none are left when all have landed. Selected
  (hot) it is inverted, under the pointer (over) its colour goes from the ground to the text.
  Gives the backgrounds of its left three and its right two."""
  colour = tone(b) if b else "purple" if stashes else "green"
  bg, fg = ("fg", "on_accent") if hot else (colour or "surface_2", "on_accent" if colour and colour != "red_mute" else "fg")
  over = over and not hot
  if over:
    bg, fg = "surface_3", "red_soft" if colour == "red_mute" else colour or "fg"
  here = b is not None and look(b) == "local"
  if b is None:
    text = " %s%2s " % (s.g["stash"], ("++" if stashes > 99 else stashes) if stashes else s.g["broom"])
  else:
    text = "%s%s%s " % (half_mark(s, b), s.g[KINDS[b["letter"]]], " " + s.g["ok"] if here else detail(s, b))
  c.put(y, x, text, fg, bg, bold=True, act=act)
  tail = bg
  if here and not hot:
    mark, tail = ("green", bg) if over else ("on_accent", "green")
    c.put(y, x + 3, text[-2:], mark, tail, bold=True, act=act)
  if b and alone(b) and not b["edit"] + b["new"]:  # the number of others' commits, leaning
    c.put(y, x + 2, detail(s, b), fg, bg, bold=True, italic=True, act=act)
  p = b and b["pr"]
  if p and not colour and not hot and not (b["commit"] or b["edit"] + b["new"] or alone(b) or p["checks"]):
    c.put(y, x + 3, s.g[PULL[p["state"]][1]], PULL[p["state"]][2], bg, bold=True, act=act)  # a plain brick has room for its colour
  if b and sprout(b) and not (colour or hot or b["commit"] or b["edit"] + b["new"]):
    c.put(y, x + 3, s.g["sprout"], "green", bg, bold=True, act=act)
  return bg, tail


def more(n):
  """The mark for the bricks a tile has no room for."""
  return " +%d " % n


def working(r, b):
  """Would hiding this brick hide work? b is None for the stashes."""
  return bool(repos.stashes(r) if b is None else b["commit"] or b["edit"] + b["new"] + b["merge"] or b["doing"])


def order(r, bricks, room):
  """A tile's bricks: the checked-out branch, main, develop, then as they come, by urgency. Urgency alone
  when that would push a brick with work out of sight."""
  main = next((t for t in r["trees"] if t["main"]), None)

  def rank(brick):
    kind, _, b = brick
    if main and b and (b is main if not main["branch"] else kind == "branch" and b["name"] == main["branch"]):
      return 0
    return {"M": 1, "D": 2}.get(b["letter"], 3) if b and kind == "branch" else 3

  pinned = sorted(bricks, key=rank)
  return bricks if any(working(r, b) for _, _, b in pinned[room:]) else pinned


def tile(s, c, r, y, x, h, w):
  hot = s.hot and s.hot[0] == "repo" and s.hot[1] == r["path"]
  c.box(y, x, h, w, "fg" if hot else "fg_mute" if s.hover == ("repo", r["path"]) else "red" if r["error"] else "surface_3")
  c.area(y, x, h, w, ("repo", r["path"]))
  key = shortcut(r)
  room = w - 6 - s.seat - len(key) - 2 * bool(r["ci"])
  if s.seat and agent_face(s, r):
    c.put(y, x + 2, " " + agent_face(s, r), **face_style(r))
  at = c.put(y, x + 2 + s.seat, " " + cut(r["name"], room), bold=True)
  at = c.put(y, c.put(y, at, key, "fg_mute"), " ")
  if r["ci"]:
    icon, n, colour = groups(s, r["ci"])[0]
    full = icon + str(n)
    c.put(y, at, (full if at + cells(full) + 1 < x + w else icon) + " ", colour)
  if r["error"]:
    c.put(y + 1, x + 2, cut(r["error"], w - 4), "red")
    y, h = y + 1, h - 1  # what was read stands below it
  bricks = [ident(b) + (b,) for b in r["bricks"]]
  if r["stashes"]:  # after the bricks that hold work
    bricks.insert(sum(working(r, b) for b in r["bricks"]), ("stash", "", None))
  per, tall, room = grid(len(bricks), h, w)
  bricks = order(r, bricks, room)
  for n, (kind, name, b) in enumerate(bricks[:room]):
    by, bx, act = y + 1 + n // per * tall, x + 2 + n % per * 6, ("brick", r["path"], kind, name)
    bg, tail = face(s, c, by, bx, b, len(repos.stashes(r)), s.hot == act, act, s.hover == act)
    if tall == 2 and by + 1 < y + h - 1:
      c.put(by + 1, bx, "\u2580" * 3, bg, act=act)
      c.put(by + 1, bx + 3, "\u2580" * 2, tail, act=act)
  if len(bricks) > room:
    c.right(y + h - 1, x + w - 2, more(len(bricks) - room))


def ledger(s, c, y, h, risky):
  """The wall when there are more repos than tiles fit: a line each."""
  for i, r in enumerate(risky[:h]):
    if i == h - 1 and len(risky) > h:
      c.put(y + i, 1, "+%d more" % (len(risky) - i), "fg_mute", italic=True)
      return
    hot = s.hot and s.hot[1] == r["path"]
    if hot or s.hover and s.hover[1] == r["path"]:
      c.fill(y + i, 0, c.w, "surface_2" if hot else "surface_1")
    c.area(y + i, 0, 1, c.w, ("repo", r["path"]))
    key = shortcut(r)
    if s.seat:
      c.put(y + i, 1, agent_face(s, r), **face_style(r, "red" if r["error"] else "fg"))
    e = c.put(y + i, 1 + s.seat, cut(r["name"], c.w - 22 - s.seat - len(key) - 2 * bool(unfinished(r))), "red" if r["error"] else "fg", bold=True)
    e = c.put(y + i, e, key, "fg_mute")
    if unfinished(r):
      c.put(y + i, e + 1, s.g["half"], "orange", bold=True)
      e += 2
    if r["ci"] and not r["error"]:
      icon, n, colour = groups(s, r["ci"])[0]
      full = icon + str(n)
      c.put(y + i, e + 1, full if e + 1 + cells(full) <= c.w - 20 else icon, colour)
    if r["error"]:
      c.right(y + i, c.w - 1, "unreadable", fg="red")
      continue
    looking = all_proving(r)
    for x, n, icon, colour in ((c.w - 13, r["commit"], "proving" if looking else "commit", "red_soft" if looking else "red"), (c.w - 7, r["edit"] + r["new"], "edit", "yellow"),
                               (c.w - 1, len(repos.stashes(r)), "stash", "purple")):
      if n:
        c.right(y + i, x, "%s%d" % (s.g[icon] + (" " if s.g.tier == "nerd" else ""), n), fg=colour, bold=True)


def heights(h):
  """(first row of the tiles, rows of the footer). They go by the screen alone: with what is selected, a click
  would move the tiles. A low screen has no blank row above the tiles."""
  return (4, 8) if h >= 32 else (3, 7) if h >= 28 else (3, 5)


def wall(s, w, h):
  c = Canvas(w, h)
  headline(s, c)
  totals(s, c, 2)
  risky, clean = [r for r in s.repos if on_wall(r)], [r for r in s.repos if not on_wall(r)]
  s.shown = [r["path"] for r in risky + clean]
  top, fh = heights(h)
  gap = 2 if s.seat else 3  # a seat is most of a gap
  lines = []
  for r in clean:
    size = s.seat + len(shortcut(r)) + cells(cut(r["name"], w - 12 - s.seat)) + (len(str(r["behind"])) + 2 if r["behind"] else 0) + gap
    if not lines or lines[-1][0] + size > w - 4 + gap:
      lines.append([0, []])
    lines[-1][0] += size
    lines[-1][1].append(r)
  space = h - top - fh  # between the totals and the footer
  panel = len(lines) + 2 if clean else 0
  if clean and space - panel < (10 if risky else 0):
    panel = 1
  used = 0
  if risky:
    for ch in sorted({panel, min(panel, 1)}, reverse=True):
      tiles = fit(s, risky, space - ch, w)
      if tiles:
        panel, used = ch, space - ch
        break
    if tiles:
      for r, y, x, th, tw in tiles:
        tile(s, c, r, y + top, x, th, tw)
    else:
      panel = min(panel, 1)
      used = min(len(risky), space - panel)
      ledger(s, c, top, used, risky)
      used += used < space - panel
  elif space - panel >= 5:
    eh = min(9, space - panel - 1)
    eye(c, 3, (w - min(w - 4, eh * 5)) // 2, eh, min(w - 4, eh * 5), 0, ("yellow", "green", "teal"))
    used = eh + 1
  y = top + used
  if panel > 1:
    c.box(y, 0, panel, w)
    c.put(y, 2, " %s " % s.g("ok", "%d CLEAN" % len(clean)), "green", bold=True)
    for i, (_, line) in enumerate(lines, 1):
      x = 2
      for r in line:
        act = ("repo", r["path"])
        fg, bg = ("on_accent", "fg") if s.hot == act else ("fg", None) if s.hover == act else ("fg_mute", None)
        if s.seat:
          mark = "fg" if r.get("agent") and fg == "fg_mute" else fg  # one that is selected or hovered follows the name
          c.put(y + i, x, agent_face(s, r) or "  ", mark, bg if agent_face(s, r) else None, act=act)
        x = c.put(y + i, x + s.seat, cut(r["name"], w - 12 - s.seat), fg, bg, act=act)
        x = c.put(y + i, x, shortcut(r), "surface_3", act=act)
        if r["behind"]:
          x = c.put(y + i, x, " \u2193%d" % r["behind"], "teal")
        x += gap
  elif panel:
    c.put(y, 1, s.g("ok", "%d clean" % len(clean)), "green")
  act = s.shows()
  r, b = s.find(act)
  if act[0] == "brick" and act[2] == "stash":
    left = repos.stashes(r)
    landed = len(r["stashes"]) - len(left)
    footer(s, c, fh, act, "%s  %s%s" % (r["name"], many(len(left or r["stashes"]), "stash", "stashes"), (", %d landed" % landed if left else ", landed") if landed else ""),
           [[(ago(b["ts"], s.now), {"fg": "fg_mute"}), ("" if b in left else checked(s, b), {"fg": "green"}), (b["subject"], {})] for b in left or r["stashes"]])
  else:
    tell(s, c, fh, act, r, b)
  return c


# tree ------------------------------------------------------------------
def pr_marks(s, p, level):
  """[(text, colour)] of a pull request on its line: state, checks, number. Level 0 has every group of
  checks, 1 the worst one, 2 none."""
  _, glyph, colour = PULL[p["state"]]
  marks = [(icon + str(n), hue) for icon, n, hue in groups(s, p["checks"])[:(None, 1, 0)[level]]]
  if p["state"] == "open" and not marks:
    return [("#%d" % p["number"], colour)]
  state = [] if p["state"] == "open" else [(s.g[glyph], colour)]
  return state + marks + [(str(p["number"]), marks[0][1] if marks else colour)]


def marks_width(marks):
  return sum(cells(text) + 1 for text, _ in marks) - 1


def rows(r):
  """What the tree lists: dicts are items, tuples the headings and gaps between them."""
  out = []
  heavy = [{"kind": "ignored", "name": p, "size": n} for n, p in r["ignored"] or () if n > 1 << 20][:12]
  for icon, name, items in (("branch", "BRANCHES", r["branches"]), ("tree", "WORKTREES", r["trees"]),
                            ("tag", "TAGS AND REFS" if any(t["kind"] == "ref" for t in r["tags"]) else "TAGS", r["tags"]),
                            ("stash", "STASHES", r["stashes"]), ("disk", "IGNORED", heavy)):
    if items:
      out += ([()] if out else []) + [(icon, name, len(items))] + items
  return out


def scrollbar(c, vh, top, total):
  """Down the right edge of the vh lines from the third on, where they do not show it all."""
  if total > vh:
    k = max(1, vh * vh // total)
    t = round(top / (total - vh) * (vh - k))
    for i in range(vh):
      c.put(i + 2, c.w - 1, "\u2588" if t <= i < t + k else "\u2502", "fg_mute" if t <= i < t + k else "surface_3")


def tree(s, w, h):
  c, r, g = Canvas(w, h), s.repo_at(s.open), s.g
  c.fill(0, 0, w, "surface_1")
  x = c.put(0, 1, g["back"] + " ", "fg_mute", act=("back",))
  mark = agent_face(s, r)
  name = cut(r["name"], w - 24 - cells(mark))
  if mark:
    x = c.put(0, x, mark, act=("back",), **face_style(r))
  x = c.put(0, x, name, bold=True, act=("back",)) + 2
  prs = ("%d PRs" if g.tier == "plain" else g("pr", "%d")) % r["prs"] if r["prs"] else ""
  button = " %s " % g("git", "lazygit") if s.lazygit else ""
  if r["ci"]:
    icon, n, colour = groups(s, r["ci"])[0]
    full = icon + str(n)
  if button:
    fits = lambda x, checks: x + checks + cells(prs) + 1 + cells(button) <= w - 3
    # the word goes where the icon of the checks has no room, or where a face would cost them their count
    if not fits(x, 2 * bool(r["ci"])) or mark and r["ci"] and not fits(x, cells(full) + 1) and fits(3 + cells(cut(r["name"], w - 24)) + 2, cells(full) + 1):
      button = " %s " % (g["git"] or "lg")
  end = w - 3
  if button:
    on = s.pointed == ("lazygit",)
    c.right(0, end, button, fg="fg", bg="surface_3" if on else "surface_2", act=("lazygit",))
    end -= cells(button) + 1
  room = end - 1 - cells(prs) - x - 4
  if r["owner"] and room > 6:
    x = c.put(0, x, cut(r["owner"], room), "fg_mute", italic=True, link=r["web"]) + 2
  if r["ci"]:
    c.put(0, x, full if x + cells(full) <= end - cells(prs) - 1 else icon, colour, link=r["web"] + "/actions")
  c.right(0, end, prs, fg="blue", link=r["web"] + "/pulls" if prs else "")
  exit_button(s, c)
  if r["error"]:
    c.put(1, 1, cut(g("bad", r["error"]), w - 2), "red", bold=True)
  fh = 9 if h >= 24 else 6  # a row more than the wall's, for the links
  s.height = vh = h - 2 - fh
  s.keep_in_view()
  # as much of a pull request as leaves the names room; the columns before it move over
  pulls = [b["pr"] for b in s.rows if isinstance(b, dict) and b.get("pr")]
  shifts = [max([marks_width(pr_marks(s, p, level)) - 5 for p in pulls] + [0]) for level in range(3)]
  level = next(i for i, names in enumerate((24, 8, 0)) if w - 35 - shifts[i] >= names or i and shifts[i] == shifts[2])
  shift = shifts[level]
  cols = {"commit": w - 24 - shift, "edit": w - 19 - shift, "new": w - 14 - shift, "pr": w - 7, "age": w - 2}
  for i in range(s.top, min(len(s.rows), s.top + vh)):
    y, b = i - s.top + 2, s.rows[i]
    if not b:
      continue
    if isinstance(b, tuple):
      # the plain glyph of a tag is a letter, which would read as a word
      e = c.put(y, 1, b[1] if g[b[0]].isalpha() else g(b[0], b[1]), "fg_mute", bold=True)
      c.put(y, e + 2, b[2], "surface_3", bold=True)
      if b[1] in ("BRANCHES", "WORKTREES"):
        for k in ("commit", "edit", "new") + (("pr",) if b[1] == "BRANCHES" else ()):
          if cols[k] - cells(g[k]) > e + 2 + len(str(b[2])):  # not over the heading
            c.right(y, cols[k], g[k], fg="surface_3")
      continue
    on = i == s.row
    act = ("row", r["path"]) + ident(b)
    if on or act == s.hover:
      c.fill(y, 0, w - 1, "surface_2" if on else "surface_1")
    c.area(y, 0, 1, w - 1, act)
    last = i + 1 >= len(s.rows) or isinstance(s.rows[i + 1], tuple)
    c.put(y, 1, "\u2514" if last else "\u251c", "surface_3")
    if b["kind"] == "ignored":
      c.put(y, 3, cut(b["name"], w - 14))
      c.right(y, cols["age"], human(b["size"]), fg="orange" if b["size"] > HEAVY else "fg_mute", bold=b["size"] > HEAVY)
      continue
    c.right(y, cols["age"], ago(b["ts"], s.now) if b["ts"] else "", fg="fg_mute")
    if b["kind"] == "stash":
      sign = (g["broom"] if g.tier == "nerd" else "landed") if look(b) == "landed" else ""
      c.put(y, 3, cut(b["subject"], w - 11 - (sign and cells(sign) + 1 or 0)), "green" if sign else "fg" if on else "fg_mute")
      c.right(y, cols["pr"], sign, fg="green")
      continue
    colour, here = tone(b), look(b) == "local"
    mark = half_mark(s, b) + s.g[KINDS[b["letter"]]]
    if here:
      c.put(y, 3, mark, "fg", "surface_2", bold=True)
      c.put(y, 5, s.g["ok"], "on_accent", "green", bold=True)
    else:
      c.put(y, 3, mark + " ", "on_accent" if colour and colour != "red_mute" else "fg", colour or "surface_1", bold=True)
    name = b["name"].split("/", 1)[-1] if b["letter"] not in ("T", "\u2022") else b["name"]
    e = c.put(y, 7, cut(name, cols["commit"] - 11), bold=on or bool(colour) or here)
    room = cols["commit"] - 5 - e
    if b["kind"] == "tree" and room > 6:
      c.put(y, e + 1, cut(b["branch"] or "detached", room), "fg_mute", italic=True)
    elif b["tree"] and room > 2:
      c.put(y, e + 1, g["tree"], "fg_mute")
    if b["other"] and not b["commit"]:
      c.right(y, cols["commit"], b["other"], fg="fg_mute", italic=True)
    for k, col in (("commit", "red_soft" if look(b) == "proving" else "red"), ("edit", "yellow"), ("new", "sky")):
      if b[k]:
        c.right(y, cols[k], b[k], fg=col, bold=True)
    if b["pr"]:
      # where the page has no room for all checks, a line still has its worst when that fits
      each = [pr_marks(s, b["pr"], i) for i in range(min(level, 1), 3)]
      marks = next(m for m in each if marks_width(m) - 5 <= shift)
      x = cols["pr"] - marks_width(marks)
      for n, (text, hue) in enumerate(marks):
        x = c.put(y, x, text + " " * (n < len(marks) - 1), hue, link=b["pr"]["url"])
    elif sprout(b):
      c.right(y, cols["pr"], g["sprout"], fg="green")
    elif b["clear"]:
      c.right(y, cols["pr"], g["broom"] if g.tier == "nerd" else "landed" if look(b) == "landed" and not b["merged"] else "merged", fg="green")
  scrollbar(c, vh, s.top, len(s.rows))
  act = s.shows()
  tell(s, c, fh, act, *s.find(act))
  return c


# help ------------------------------------------------------------------
WIDE = 100  # from here two columns
SAMPLE = 8  # a brick and the gap after it
BESIDE = 62  # from here what to do stands beside the meaning, else below it
# the one list of keys: (as App names them, what they do, where: "" is the wall and a repo's page)
KEYMAP = (("a-z enter", "open that repo", "wall"),
          ("down up right left wheel", "next, previous", "wall"),
          ("tab btab", "next, previous", "wall"),
          ("esc", "unpin, then quit", "wall"),
          ("down up j k wheel", "line down, up", "repo"),
          ("pgup pgdn", "a page", "repo"),
          ("home end g G", "top, end", "repo"),
          ("enter o", "open its web page", "repo"),
          ("tab btab", "next with work", "repo"),
          ("y", "copy the path", "repo"),
          ("esc left h backspace", "back; Esc unpins", "repo"),
          ("click", "pin, again opens", ""),
          ("ctrl-f ctrl-r", "fetch, look again", ""),
          ("ctrl-g ctrl-x", "lazygit, clear", ""),
          ("? q ctrl-c", "help, quit", ""),
          ("space a", "tick one, all", "clean"),
          ("enter u y", "remove, undo, copy", "clean"),
          ("down up j k pgup pgdn home end g G wheel", "scroll; others close", "help"))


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


def _lazygit_word(s, key):
  found = s.view in ("wall", "tree") and s.lazygit and s.shows() and s.find(s.shows())
  return " lazygit" if found and checkout(*found) else ""


def _to_clear(s):
  """Is there anything for the page that ctrl-x opens here, to clear or in its trash?"""
  rs = [s.repo_at(s.open)] if s.view == "tree" else s.repos
  return any(r["removed"] or stashes_landed(r) or any(b["clear"] for b in r["branches"] + r["trees"]) for r in rs)


def _tick_word(s, key):
  return (" untick" if key in s.page.ticks else " tick") if key and s.page.may(key) else ""


def _all_word(s, key):
  if s.view != "clean":
    return ""
  return " all" if set(s.page.sure()) - set(s.page.ticks) else " none" if s.page.ticks else ""


def _remove_word(s, key):
  return " remove %d" % len(s.page.ticks) if s.view == "clean" and s.page.ticks else ""


def _fetch_word(s, key):
  return " fetch" if s.view in ("wall", "tree") or s.view == "clean" and s.page.unfetched(s.repos) else ""


# the keys of the moment, at the right of the footer's buttons, from left to right: (as App names it, as it is read, when it
# gives way among those that hold everywhere, the lowest last, None for one of this moment, what it does here or ""). The
# words come with the space before them: test_act takes a bare name of a git command that writes for a call of it
HINTS = (("space", "space", None, _tick_word),
         ("a", "a", None, _all_word),
         ("enter", "enter", None, _remove_word),
         ("u", "u", None, lambda s, key: " put back" if key and key[1] == "trash" and not s.page.is_back(s, key) else ""),
         ("y", "y", None, lambda s, key: " copy command" if key and key[1] == "tree" and (s.page.command(key) or s.page.coming(key)) else ""),
         ("ctrl-x", "^x", 0, lambda s, key: " clear" if s.view in ("wall", "tree") and _to_clear(s) else ""),
         ("ctrl-g", "^g", 3, _lazygit_word),
         ("ctrl-f", "^f", 1, _fetch_word),
         ("ctrl-r", "^r", 2, lambda s, key: " reload" if s.view in ("wall", "tree", "clean") else ""))
WHERE = {"wall": "on the wall", "repo": "in a repo", "": "on both", "clean": "on the page to clear", "help": "in the help"}
SHOWN = {"a-z": "a to z", "up": "\u2191", "down": "\u2193", "left": "\u2190", "right": "\u2192", "enter": "Enter", "tab": "Tab",
         "btab": "Shift-Tab", "backspace": "Bksp", "esc": "Esc", "pgup": "PgUp", "pgdn": "PgDn", "home": "Home", "end": "End"}


def prose(c, y, x, w, text, **style):
  """Wrapped, never cut. Gives the line after it, as every piece of the help does."""
  for line in textwrap.wrap(text, w, break_on_hyphens=False):
    c.put(y, x, line, **style)
    y += 1
  return y


def heading(c, y, x, w, text):
  return prose(c, y, x, w, text, fg="fg_mute", bold=True)


def flow(c, y, x, w, items):
  """(glyph, word, colour) side by side."""
  at = x
  for glyph, word, colour in items:
    size = cells(glyph) + 1 + cells(word)
    if at > x and at + size > x + w:
      y, at = y + 1, x
    c.put(y, at, glyph, colour, bold=True)
    c.put(y, at + cells(glyph) + 1, word, "fg_mute")
    at += size + 3
  return y + 1


def explain(c, y, x, w, meaning, todo=""):
  """What the sample left of it means, and what to do: beside that where there is room, else below."""
  beside, x, w = w >= BESIDE, x + SAMPLE, w - SAMPLE
  if beside:
    return max(prose(c, y, x, 34, meaning), prose(c, y, x + 36, w - 36, todo, fg="fg_mute"), y + 1)
  return prose(c, prose(c, y, x, w, meaning), x, w, todo, fg="fg_mute")


def sample(kind="branch", letter="F", **k):
  """An item to draw a brick of."""
  return repos._item(kind, "", letter=letter, **k)


def state_of(state, **checks):
  return {"state": state, "checks": checks}


def help_colours(s, c, y, x, w):
  y = heading(c, y, x, w, "COLOURS")
  proof = {"kind": "content", "commit": "", "base": "main", "local": False}
  for b, meaning, todo in ((sample(commit=3), "your commits on no remote", "push them"),
                           (sample(commit=3, proving=True), "your commits, being checked", "wait"),
                           (sample(edit=2), "files or a merge not committed", "commit, then push"),
                           (None, "stashes", "open the repo to see them"),
                           (sample(clear=True, pr=state_of("merged")), "merged into a trunk, nothing left to lose",
                            "can go; if in a worktree, look at ignored files first"),
                           (sample(clear=True, landed=proof), "landed in main another way", "can go, as above"),
                           (sample(commit=3, landed=dict(proof, local=True)), "landed in main here, not pushed", "push main"),
                           (sample(), "nothing to do", ""),
                           (sample(fresh=True), "new branch, nothing committed yet", "")):
    face(s, c, y, x, b, 4)
    y = explain(c, y, x, w, meaning, todo) + (w < BESIDE)
  y = prose(c, y + (w >= BESIDE), x, w, "The number counts those commits, files or stashes; ++ is 100 or more.", fg="fg_mute")
  return prose(c, y, x, w, "%s being checked: the bar says checking 7 while 7 bricks are." % s.g["proving"], fg="fg_mute")


def help_bricks(s, c, y, x, w):
  y = heading(c, y, x, w, "BRICKS")
  y = prose(c, y, x, w, "A brick is a branch, a worktree without one, the stashes, or a tag or ref that alone holds commits. First comes its kind:")
  per = max(1, w // 12)
  for i, word in enumerate(KINDS.values()):
    c.put(y + i // per, x + i % per * 12, s.g[word], bold=True)
    c.put(y + i // per, x + i % per * 12 + 2, word, "fg_mute")
  y += -(-len(KINDS) // per) + 1
  tree = dict(kind="tree", letter="W", path="w", oid="w")
  marks = list(HALF)
  for b, meaning, todo in ((sample(**tree), "worktree without a branch", "usual for a review"),
                           (sample(clear=True, pr=state_of("merged"), **tree), "merged, so it can be removed", "look at ignored files first"),
                           (sample(commit=1, **tree), "your commits, on no branch", "git switch -c <name>"),
                           (sample(other=16, **tree), "not yours, only here (in italics)", "removing can lose them"),
                           (sample(edit=2, doing=marks[0]), "%s or %s not finished" % (", ".join(marks[:-1]), marks[-1]),
                            "the footer says how")):
    face(s, c, y, x, b)
    y = explain(c, y, x, w, meaning, todo) + (w < BESIDE)
  c.put(y, x, more(4))
  y = explain(c, y, x, w, "more bricks than fit", "open the repo")
  return prose(c, y, x, w, "First the checked-out branch, main and develop, then the most urgent, "
               "or urgency alone where a brick with work would be hidden.", fg="fg_mute")


def help_marks(s, c, y, x, w):
  y = heading(c, y, x, w, "OTHER MARKS")
  y = flow(c, y, x, w, [(s.g[glyph], word, colour) for glyph, word, colour in (
    ("commit", "commits", "red"), ("edit", "edited", "yellow"), ("new", "new", "sky"), ("down", "behind", "teal"), ("broom", "merged", "green"),
    ("tree", "checked out", "fg_mute")) if s.g[glyph]])
  return prose(c, y, x, w, "A swarmdeck face, the name, its letter, its default branch's checks.")


def help_pulls(s, c, y, x, w):
  y = heading(c, y, x, w, "PULL REQUESTS AND CHECKS")
  y = prose(c, y, x, w, "No number on a brick: its pull request's worst checks, else its state.")
  for table in (PULL, CHECKS):
    y = flow(c, y, x, w, [(s.g[glyph], word, colour) for word, glyph, colour in table.values()])
  y = prose(c, y, x, w, "Merged on grey: in another branch, usually not in main yet.") + 1
  face(s, c, y, x, sample(pr=state_of("open", failed=1)))
  return explain(c, y, x, w, "1 check failed; + is 10 or more", "Enter on its line opens it")


def help_green(s, c, y, x, w):
  y = heading(c, y, x, w, "WHAT A GREEN BAR MEANS")
  c.put(y, x, " %s " % s.g("ok", verdict([])[0]), "on_accent", "green", bold=True)
  y = prose(c, y + 2, x, w, "Every repo found could be read. In them your commits are on a remote, merged into a trunk or landed "
            "there, and nothing else is uncommitted or stashed. Commits of others are not counted.") + 1
  return prose(c, y, x, w, "Not checked: repos elsewhere, skipped or deeper than the setting depth; commits under an address of yours "
               "that git and the setting emails do not name; files git ignores; tag names a remote may lack; commits only the "
               "reflog holds; tool refs (notes, original, prefetch, replace, jj); merges without a conflict or solved by "
               "taking one side whole; clones in ignored folders you may not read; whether a remote is on this disk; remotes "
               "since the last fetch.", fg="fg_mute")


def help_keys(s, c, y, x, w):
  label = 14

  def group(y, x, w, where):
    y = prose(c, y, x, w, WHERE[where], fg="fg_mute", italic=True)
    for names, words, at in KEYMAP:
      if at == where:
        keys = " ".join(SHOWN.get(n, n) for n in names.split())
        if label + 16 > w:  # no room beside it
          y = prose(c, prose(c, y, x, w, keys, bold=True), x + 16, w - 16, words, fg="fg_mute")
          continue
        y = max(prose(c, y, x, label, keys, bold=True), prose(c, y, x + label + 2, w - label - 2, words, fg="fg_mute"))
    return y

  y = heading(c, y, x, w, "KEYS")
  if w < 68:
    for where in WHERE:
      y = group(y, x, w, where) + 1
    return y - 1
  half = (w - 2) // 2
  return max(group(group(group(y, x, half, "wall") + 1, x, half, "") + 1, x, half, "clean"), group(group(y, x + half + 2, half, "repo") + 1, x + half + 2, half, "help"))


def help(s, w, h):
  # drawn whole on a canvas of its own, of which the screen shows what fits
  body, c = Canvas(w, max(400, h)), Canvas(w, h)

  def column(x, width, *sections):
    y = 0
    for section in sections:
      y = section(s, body, y, x, width) + 1
    return y - 1

  if w >= WIDE:
    half = (w - 5) // 2
    total = max(column(1, half, help_colours, help_pulls, help_green), column(half + 4, half, help_bricks, help_marks, help_keys))
  else:
    total = column(1, w - 3, help_colours, help_bricks, help_pulls, help_marks, help_green, help_keys)
  vh = h - 2
  s.help_page, s.help_max = max(1, vh - 1), max(0, total - vh)
  s.help_top = min(s.help_top, s.help_max)
  c.rows[2:] = [body.rows[y] for y in range(s.help_top, s.help_top + vh)]
  c.over += body.over
  c.fill(0, 0, w, "surface_1")
  c.put(0, 1, s.g["back"] + " ", "fg_mute", act=("back",))
  c.put(0, 3, cut("what the wall shows", w - 6), bold=True, act=("back",))
  exit_button(s, c)
  scrollbar(c, vh, s.help_top, total)
  return c


def draw(s, w, h):
  s.want, s.spin = None, False  # what the footer of this frame asks of git, and whether something in it turns
  if w < MIN_W or h < MIN_H:
    c = Canvas(w, h)
    c.put(0, 0, cut("needs %dx%d" % (MIN_W, MIN_H), w), "fg_mute")
    return c
  if s.view == "clean":
    return s.page.draw(s, w, h)
  return {"scan": scan, "wall": wall, "tree": tree, "help": help}[s.view](s, w, h)
