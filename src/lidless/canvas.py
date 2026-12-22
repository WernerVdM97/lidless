"""A grid of cells with places that react to the mouse.

Colours are palette names, None is the terminal's own. What is drawn later lies on top, for the
eye and for the mouse. Anything past the right edge is dropped and noted in `over`, which the
tests keep empty.
"""
import re

from .glyphs import cells, clean, width

_URL = re.compile(r"https?://[!-~]+\Z")  # printable ASCII only: it goes into an escape sequence as it is


def _rgb(h):
  return "%d;%d;%d" % (int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16))


class Canvas:
  def __init__(self, w, h):
    self.w, self.h, self.hits, self.over = w, h, [], []
    self.rows = [[(" ", None, None, False, False, "")] * w for _ in range(h)]

  def put(self, y, x, s, fg="fg", bg=None, bold=False, italic=False, link="", act=None):
    """Draws s and gives the column after it. A link is a place to click, `act` any other action."""
    s, link = clean(str(s)), link if _URL.match(link) else ""
    end = x + cells(s)
    if not 0 <= y < self.h:
      return end
    if end > self.w and s.strip():
      self.over.append((y, s))
    at = x
    for ch in s:
      n = width(ch)
      if n == 0:
        base = at - 1 if 0 < at <= self.w and self.rows[y][at - 1][0] else at - 2  # after a wide one lies an empty cell
        if x <= base < self.w:
          c = self.rows[y][base]
          self.rows[y][base] = (c[0] + ch,) + c[1:]
        continue
      if at >= 0 and at + n <= self.w:
        style = (fg, bg or self.rows[y][at][2], bold, italic, link)
        self.rows[y][at] = (ch,) + style
        if n == 2:
          self.rows[y][at + 1] = ("",) + style
      at += n
    if act or link:
      self.hits.append((y, x, end, act or ("url", link)))
    return end

  def right(self, y, x, s, **k):
    """Draws s so that it ends before column x."""
    self.put(y, x - cells(clean(str(s))), s, **k)

  def fill(self, y, x, w, bg):
    self.put(y, x, " " * max(0, min(w, self.w - x)), bg=bg)

  def box(self, y, x, h, w, fg="surface_3"):
    self.put(y, x, "\u256d" + "\u2500" * (w - 2) + "\u256e", fg)
    for r in range(y + 1, y + h - 1):
      self.put(r, x, "\u2502", fg)
      self.put(r, x + w - 1, "\u2502", fg)
    self.put(y + h - 1, x, "\u2570" + "\u2500" * (w - 2) + "\u256f", fg)

  def area(self, y, x, h, w, act):
    """A place to click under everything drawn on it, whenever that was."""
    self.hits[:0] = [(r, x, x + w, act) for r in range(y, y + h)]

  def at(self, y, x):
    return next((a for r, a0, a1, a in reversed(self.hits) if r == y and a0 <= x < a1), None)

  def text(self):
    return ["".join(c[0] for c in row).rstrip() for row in self.rows]

  def lines(self, palette):
    """One string of SGR text per row, each complete in itself."""
    return [self._line(row, palette) for row in self.rows]

  @staticmethod
  def _line(row, palette):
    out, now, link = [], None, ""
    for ch, *style in row:
      if style != now:
        fg, bg, bold, italic, to = now = style
        if to != link:
          out.append("\033]8;;%s\033\\" % to)
          link = to
        out.append("\033[0%s%s%s%sm" % (";1" * bold, ";3" * italic, ";38;2;" + _rgb(palette[fg]) if fg else "",
                                       ";48;2;" + _rgb(palette[bg]) if bg else ""))
      out.append(ch)
    return "".join(out) + ("\033]8;;\033\\" if link else "") + "\033[0m"
