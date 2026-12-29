"""Boxes over the dashboard: the question before anything that changes repos, the popup while it
works and what came of it.

Each draws on a view's canvas and takes it over: nothing under it can be clicked any more. A box that waits for its answer
has its place for good: what comes later, a question or the results, takes its frame, and no tile moves.
"""
import math
import re

from .glyphs import cells, clean, cut, spinner, tier as pick
from .views import eye, pixels

FRAME_S = .1  # the ring changes no more often than this
MAX_W = 52
DONE_W = 72  # git's errors are long
PAD = 2
TILE_W = 11
TALL = 14  # a screen this high has room for tiles that are easy to tap
RING = (11, 19)  # the rows of the ring: under the first it is no ring, over the second it is no popup
FRAME = "\u250f\u2501\u2513\u2503\u2517\u251b"
BG = "on_accent"  # the ground: dark in a dark theme, light in a light one
YES = ("yes", "(y)es", "on_accent", "red", "orange")  # act, label, text, fill, fill when pointed
NO = ("no", "(n)o", "fg", "surface_2", "surface_3")
SMALL = "The window is too small to name what goes for good.", "Make it larger, or tick fewer."
CLOSE = ("close", "ok", "fg", "surface_2", "surface_3")


class Ask:
  """must: how many of the notes, the first ones, have to be read before a yes: without room for them there is none.
  grow: how many of the first name a loss, the box grows for them while the window has room.
  shorter: the same with fewer names, [(notes, must, grow)], for a window that is too low.
  rows: the lines of notes a box that is not ready keeps free for those of the question to come. more: how many may come
  beyond these, for which it stands as much lower as the window allows."""
  def __init__(self, title, question, notes, action, ready=True, must=0, rows=0, grow=0, more=0, shorter=()):
    self.title, self.question, self.notes, self.action = title, question, list(notes), action
    self.ready = ready  # else it is still being worked out what to ask, and there is no yes
    self.rows, self.more, self.after = rows, more, None  # after: the waiting box this one takes the place of
    self.waiting = None  # (x0, y0, x1, y1) of the yes that is not one yet, as last drawn
    self.must, self.held, self.hasty = must, False, False  # was a y, or a click on the yes, swallowed just now
    self.grow, self.shorter = max(grow, must), list(shorter)
    self.box, self.tiles = None, {}  # (x0, y0, x1, y1) as last drawn


class Busy:
  """bad: the word after the number of what went wrong, hints: what esc does, before and after the first one."""
  def __init__(self, title, total, done=0, running=(), failed=0, stopping=False, bad="failed",
               hints=("esc stops after the running ones", "stopping, esc ends them now")):
    self.title, self.total, self.done, self.bad, self.hints = title, total, done, bad, hints
    self.running, self.failed, self.stopping = list(running), failed, stopping


# the frame ---------------------------------------------------------------
def room(w):
  """The cells of a line in a question, on a screen w wide."""
  return max(1, min(MAX_W, w - 2) - 2 - 2 * PAD)


def _sizes(c):
  """(tall, the height of a tile, the lines of a question that are neither its words nor its tiles)"""
  tall = c.h >= TALL
  return tall, 3 if tall else 1, 4 if tall else 0  # above the question, under it, above the tiles, under them


def _kept(c, box):
  """What a box that waited keeps: (lines of the question, lines of notes, the top, the height). It goes by the screen and
  by that box alone, so that whatever takes its place finds the same."""
  tall, th, pads = _sizes(c)
  free = max(0, c.h - 2 - pads - th)
  n = room(c.w)
  asked = min(len(_wrap(box.question, n)), free)
  area = min(max(box.rows, sum(len(_wrap(t, n)) for t in box.notes)), free - asked)
  h = asked + area + (3 if area else 2) * tall + th + 2 + tall
  above = max(0, c.h - h)
  return asked, area, max(above // 2, min(box.more, above)), min(h, c.h)


def _frame(c, w, h, edge, title="", y=None):
  """A box of at most w by h, centred unless y is given, over a canvas that stops reacting. Gives (x, y, w, h)."""
  c.hits.clear()
  for row in c.rows:  # a terminal can open a hyperlink by itself, past the question
    row[:] = [cell[:5] + ("",) for cell in row]
  w, h = min(w, c.w), min(h, c.h)
  x, y = (c.w - w) // 2, (c.h - h) // 2 if y is None else y
  for row in c.rows[y:y + h]:  # half of a wide character would push the rest of the row along
    for at, half in ((x - 1, x), (x + w, x + w)):
      if half < c.w and not row[half][0]:
        row[at] = (" ",) + row[at][1:]
  tl, bar, tr, side, bl, br = FRAME
  for r in range(y, y + h):
    c.fill(r, x, w, BG)
  c.put(y, x, tl + bar * (w - 2) + tr, edge)
  for r in range(y + 1, y + h - 1):
    c.put(r, x, side, edge)
    c.put(r, x + w - 1, side, edge)
  c.put(y + h - 1, x, bl + bar * (w - 2) + br, edge)
  if title:
    c.put(y, x + 2, " %s " % cut(title, w - 6), bold=True)
  return x, y, w, h


def _tile(c, x, y, w, h, tile, pointed):
  act, label, fg, bg, lit = tile
  bg = lit if pointed == (act,) else bg
  for r in range(y, y + h):
    c.fill(r, x, w, bg)
  c.put(y + h // 2, x + (w - len(label)) // 2, label, fg, bg, bold=True)
  c.area(y, x, h, w, (act,))
  return x, y, x + w, y + h


def _skeleton(c, x, y, w, h, label, sign):
  """The place of a tile that is still to come: muted, and nothing to click or point at."""
  for r in range(y, y + h):
    c.fill(r, x, w, "surface_1")
  said = sign + " " + label
  said = said if cells(said) <= w else sign
  c.put(y + h // 2, x + (w - cells(said)) // 2, said, "fg_mute", "surface_1")
  return x, y, x + w, y + h


def _wrap(text, n):
  """Lines of at most n cells, broken at spaces where there are any."""
  lines, line = [], ""
  # a size keeps its unit: \0 holds them together, as split() would not part them there
  for word in re.sub(r"(\d) (?=[KMGT]?B\b)", "\\1\0", clean(str(text))).split():
    word = word.replace("\0", " ")
    joined = line + " " + word if line else word
    if cells(joined) <= n:
      line = joined
      continue
    if line:
      lines.append(line)
    while cells(word) > n:
      head = cut(word, n + 1)[:-1] or word[:1]
      lines.append(head)
      word = word[len(head):]
    line = word
  return lines + [line] if line else lines


class Done:
  """lines: the first ones are the last to go. more: what is said of those that do not fit, bad: whether something went
  wrong or was lost, None for whenever there are lines."""
  def __init__(self, title, lines=(), more="not shown", bad=None):
    self.title, self.lines, self.more, self.bad = title, list(lines), more, bool(lines) if bad is None else bad
    self.after = None  # the waiting box whose frame it takes


def _fit(items, n, more="not shown"):
  """The lines of as many whole items as fit in n, the last saying how many do not."""
  whole = [line for item in items for line in item]
  if len(whole) <= n:
    return whole
  shown, out = 0, []
  while shown < len(items) and len(out) + len(items[shown]) < n:
    out += items[shown]
    shown += 1
  return out + ["+%d more %s" % (len(items) - shown, more)]


# the question ------------------------------------------------------------
def _sign(now, tier):
  """For a box drawn without a State, which has the helper that also asks for the short frames."""
  return lambda words="": (spinner(now, tier) + " " + words).rstrip()


def _words(ask, n, free):
  """(the notes, how many have to be read, how many name a loss), with as many names as leave room for all that names a
  loss, else for all that has to be read, else with the fewest. free: the lines there are, of n cells."""
  tries = [(ask.notes, ask.must, ask.grow)] + ask.shorter
  lines = lambda notes, k: sum(len(_wrap(t, n)) for t in notes[:k]) + (len(notes) > k)
  return next((t for least in (2, 1) for t in tries if lines(t[0], t[least]) <= free), tries[-1])


def draw_ask(c, ask, pointed=None, now=0, tier=None, sign=None):
  first = ask.after or ask
  steady = ask.after or not ask.ready  # in the place the waiting box has, else as large as its words
  widest = min(MAX_W, c.w - 2)
  n = room(c.w)
  tall, th, pads = _sizes(c)
  sign = sign or _sign(now, tier or pick("auto", c.w))
  loading = [] if ask.ready else [sign(ask.notes[0])] + ask.notes[1:] if ask.notes else []
  question, notes = _wrap(ask.question, n), [_wrap(t, n) for t in (loading or ask.notes)]
  free = c.h - 2 - pads - th
  seen = len(question) + bool(notes) <= free  # the question, and the notes or how many there are
  question = question[:max(0, free)]
  left = max(0, free - len(question))
  asked, area, top, kept = _kept(c, first) if steady else (0, 0, 0, 0)
  taken = lambda k: len(sum(notes[:k], [])) + (len(notes) > k)  # the lines that the first k take
  must, grow = ask.must, ask.grow
  if ask.shorter and ask.ready:
    words, must, grow = _words(ask, n, left)
    notes = [_wrap(t, n) for t in words]
  warn = len(sum(notes[:must], []))  # the lines in the warning colour
  if taken(must) > left and must:
    seen, notes = False, [_wrap(t, n) for t in SMALL]
    while len(sum(notes, [])) > left:
      notes.pop()
    notes = sum(notes, [])
    warn = len(notes)
  else:
    fit = min(left, max(area, taken(grow) if grow else 0)) if steady else left
    notes = _fit(notes, fit) if seen else []
  # a line of the waiting question stays blank, unless what has to be read needs its room
  question += [""] * (min(asked, free - len(notes)) - len(question))
  notes += [""] * (area - len(notes))
  gap = [""] if tall else []
  said = [(t, "orange" if i < warn else "fg_mute", False) for i, t in enumerate(notes)]
  lines = gap + [(t, "fg", True) for t in question] + (gap if notes else []) + said + gap
  tw = min(TILE_W, max(1, (n - PAD) // 2))
  inner = max([2 * tw + PAD, cells(clean(ask.title)) + 2] + [cells(line[0]) for line in lines if line])
  h = len(lines) + th + 2 + tall
  if steady:  # what is more than was kept goes up, away from the tiles
    x, y, w, h = _frame(c, widest, h, "red", ask.title, max(0, top - max(0, h - kept)))
  else:
    x, y, w, h = _frame(c, min(inner + 2 * PAD + 2, widest), h, "red", ask.title)
  for r, line in enumerate(lines[:max(0, h - 2)], y + 1):
    if line:
      c.put(r, x + 1 + PAD, cut(line[0], w - 2 - PAD), line[1], bold=line[2])
  ty = y + 1 + len(lines)
  ask.box, ask.tiles, ask.waiting = (x, y, x + w, y + h), {}, None
  if ty + th <= y + h - 1 and 2 * tw + PAD <= w - 2:
    left = x + (w - 2 * tw - PAD) // 2
    for tile, tx in ((YES, left), (NO, left + tw + PAD)):
      if tile is NO:
        ask.tiles["no"] = _tile(c, tx, ty, tw, th, tile, pointed)
      elif seen and tw >= len(YES[1]):
        if ask.ready:
          ask.tiles["yes"] = _tile(c, tx, ty, tw, th, tile, pointed)
        else:
          ask.waiting = _skeleton(c, tx, ty, tw, th, tile[1], sign())
  if (ask.held or ask.hasty) and ("yes" in ask.tiles or not ask.ready):  # on the frame, where it moves nothing
    c.put(y + h - 1, x + 2, cut(" let go of y first " if ask.held else " too early: click again ", w - 4), "orange", bold=True)


def _inside(rect, x, y):
  return bool(rect) and rect[0] <= x < rect[2] and rect[1] <= y < rect[3]


def answer(ask, event):
  """True for yes, False for no, None for what is no answer. There is no yes to a box that was
  never drawn, or that had no room for what it asks."""
  if event[0] == "key":
    if event[1] in ("y", "Y"):
      return True if "yes" in ask.tiles else None
    return False if event[1] in ("n", "esc", "q", "enter") else None
  if event[0] != "click" or not ask.box:
    return None
  x, y = event[1], event[2]
  if _inside(ask.tiles.get("yes"), x, y):
    return True
  return False if _inside(ask.tiles.get("no"), x, y) or not _inside(ask.box, x, y) else None


def means_yes(ask, event):
  """"y" or "click" for what is a yes, or would be one if there were a yes by now, else ""."""
  if event[0] == "key":
    return "y" if event[1] in ("y", "Y") else ""
  return "click" if event[0] == "click" and any(_inside(at, *event[1:3]) for at in (ask.tiles.get("yes"), ask.waiting)) else ""


# at work -----------------------------------------------------------------
def _ring(c, y, x, n, part, t):
  """A burning ring n rows high and 2n columns wide, in half-block pixels. `part` of it, clockwise
  from the top, is done and burns brighter."""
  def pixel(i, j):
    dx, dy = i + .5 - n, j + .5 - n
    r, a = math.hypot(dx, dy) / n, math.atan2(dx, -dy) % math.tau
    tongue = (math.sin(9 * a - 1.9 * t) + .7 * math.sin(14 * a + 2.3 * t) + .6 * math.sin(5 * a - t + 2)) / 2.3
    outer = .85 + .15 * tongue + .06 * max(0, math.sin(23 * a + 1.3 * t))  # and small licks
    if not .65 <= r <= outer:
      return None
    glow = max(0, 1 - (1.6 * t - a) % math.tau / 1.8)  # a flare that goes round, with a tail
    crust = .22 * math.sin(11 * a + 17 * r - 1.5 * t)  # lava moves inside the band too
    heat = 1 - (r - .65) / (outer - .65) + .4 * glow + .15 * tongue + crust
    if a < part * math.tau:
      return "yellow" if heat > .8 else "orange" if heat > .35 else "red"
    return "red" if heat > .95 else "surface_3" if heat > .4 else "surface_2"
  pixels(c, y, x, n, 2 * n, pixel)


def _running(names, n):
  """The names that fit, and how many more there are."""
  names = [clean(str(x)) for x in names]
  for k in range(len(names), 0, -1):
    said = "  ".join(names[:k]) + ("  +%d" % (len(names) - k) if k < len(names) else "")
    if cells(said) <= n:
      return said
  return cut(names[0], n - 4) + ("  +%d" % (len(names) - 1) if len(names) > 1 else "") if names else ""


def draw_busy(c, state, now, tier=None, sign=None):
  sign = sign or _sign(now, tier or pick("auto", c.w))
  part = min(1, state.done / state.total) if state.total else 0
  count = "%d/%d" % (state.done, state.total)
  failed = "%d %s" % (state.failed, state.bad) if state.failed else ""
  hint = state.hints[bool(state.stopping)]
  n = min(RING[1], c.h - 8)
  burns = (tier or pick("auto", c.w)) == "nerd" and n >= RING[0] and c.w >= 2 * n + 8
  w = min(c.w - 2, max(2 * n + 8, 46) if burns else 46)
  room = max(1, w - 2 - 2 * PAD)
  h = n + 7 if burns else 6 + 2 * (c.h >= 8)
  x, y, w, h = _frame(c, w, h, "orange", state.title)

  def middle(row, parts):
    at = x + (w - sum(cells(p[0]) for p in parts)) // 2
    for text, style in parts:
      at = c.put(row, at, text, **style)

  said = [(sign(count), {"bold": True})] + ([("  " + failed, {"fg": "red"})] if failed else [])
  rows = [said, [(_running(state.running, room), {"fg": "fg_mute"})],
          [(cut(hint, room), {"fg": "orange" if state.stopping else "fg_mute", "italic": True, "act": ("stop",)})]]
  if burns:
    t = math.floor(now / FRAME_S) * FRAME_S
    _ring(c, y + 2, x + (w - 2 * n) // 2, n, part, t)
    ew = int(n * 1.15) // 2 * 2
    eh = max(3, ew // 4)
    eh += (n - eh) & 1  # or it sits half a row off the middle
    eye(c, y + 2 + (n - eh) // 2, x + (w - ew) // 2, eh, ew, .7 * math.sin(1.1 * t) + .3 * math.sin(2.9 * t))
    top = y + 3 + n
  else:
    bar = min(room, 30)
    full = int(bar * part)
    rows.insert(1, [("\u2588" * full, {"fg": "orange"}), ("\u2591" * (bar - full), {"fg": "fg_mute"})])
    top = y + 1 + (h >= 8)
  for row, parts in enumerate(rows[:max(0, y + h - 1 - top)], top):
    middle(row, parts)


# what came of it ---------------------------------------------------------
def draw_done(c, title, lines, pointed=None, more="not shown", bad=None, after=None):
  """after: the waiting box whose frame it takes, growing upwards where the lines need more."""
  widest = min(MAX_W if after else DONE_W, c.w - 2)
  n = max(1, widest - 2 - 2 * PAD)
  tall, th, pads = _sizes(c)
  gap = [""] if tall else []
  top, kept = _kept(c, after)[2:] if after else (0, 0)
  free = (top + kept if after else c.h) - 2 - th - pads - 1
  body = [cut(t, n) for t in _fit([_wrap(t, n) for t in lines], max(1, free), more)] if lines else []
  said = gap + [(cut(title, n), "fg", True)] + (gap if body else []) + [(t, "fg", False) for t in body] + gap
  said += [""] * (kept - th - 2 - tall - len(said))
  inner = max([TILE_W] + [cells(line[0]) for line in said if line])
  h = len(said) + th + 2 + tall
  edge = "red" if (lines if bad is None else bad) else "green"
  if after:
    x, y, w, h = _frame(c, widest, h, edge, after.title, max(0, top + kept - h))
  else:
    x, y, w, h = _frame(c, min(inner + 2 * PAD + 2, widest), h, edge)
  for r, line in enumerate(said[:max(0, h - 2)], y + 1):
    if line:
      c.put(r, x + 1 + PAD, cut(line[0], w - 2 - PAD), line[1], bold=line[2])
  ty = y + 1 + len(said)
  if ty + th <= y + h - 1:
    tw = min(TILE_W, max(2, w - 2))
    _tile(c, x + (w - tw) // 2, ty, tw, th, CLOSE, pointed)


def closes(event):
  """Whether an event closes the results: any key or click."""
  return event[0] in ("key", "click")
