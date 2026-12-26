"""Two sets of glyphs: Nerd Font v3 icons, and plain characters any font has.

A narrow terminal is most likely a phone without a Nerd Font, so under 63 columns the plain set
is picked by itself. Where plain has no fitting character it has none, and the words carry it.
"""
import unicodedata

NARROW = 63
TIERS = ("nerd", "plain")
_ALL = {
  "warn": ("\U000F0026", "!"), "ok": ("\U000F012C", "\u2713"), "bad": ("\U000F0156", "\u2717"),
  "commit": ("\U000F0167", "\u2191"), "edit": ("\U000F03EB", "\u00b1"), "new": ("\U000F0752", "+"), "stash": ("\U000F003C", "\u2261"),
  "down": ("\U000F0162", "\u2193"), "disk": ("\U000F02CA", ""), "clock": ("\U000F0150", ""), "broom": ("\U000F00E2", "\u2713"),
  "pr": ("\U000F04C2", "PR"), "branch": ("\U000F062C", ""), "tree": ("\U000F0645", ""), "back": ("\U000F0141", "<"),
  "link": ("\U000F03CC", ""), "ticket": ("\U000F0516", ""), "eye": ("\U000F0208", ""), "copy": ("\U000F018F", ""),
  "proving": ("\U000F051F", "~"), "sprout": ("\U000F0E66", "*"),
  "quit": ("\u00d7", "\u00d7"), "git": ("\U000F02A2", ""), "half": ("\U000F1238", "!"),
  # checks; "ok" and "bad" above are passed and failed
  "needs": ("\U000F0026", "?"), "running": ("\U000F040A", "\u25b8"), "waiting": ("\U000F0150", "\u2026"), "skipped": ("\U000F0374", "-"),
  # pull request states
  "open": ("\U000F04C2", "#"), "draft": ("\uf4dd", "\u25e6"), "closed": ("\uf4dc", "\u2298"), "merged": ("\U000F062D", "\u2713"),
  # branch kinds: the plain one is the letter
  "feature": ("\U000F0674", "F"), "hotfix": ("\U000F0238", "H"), "bugfix": ("\U000F00E4", "B"), "review": ("\U000F0420", "R"),
  "release": ("\U000F14DE", "L"), "chore": ("\U000F05B7", "C"), "worktree": ("\U000F14CB", "W"), "main": ("\U000F02DC", "M"),
  "develop": ("\U000F0169", "D"), "tag": ("\U000F04F9", "T"), "other": ("\U000F09DF", "\u2022"),
}


SPIN = "\u280b\u2819\u2839\u2838\u283c\u2834\u2826\u2827\u2807\u280f"


def spinner(now, tier):
  """The loading sign at a time, ten frames a second. The plain tier has one that stands still."""
  return SPIN[int(now * 10) % len(SPIN)] if tier == "nerd" else _ALL["proving"][1]


def tier(conf_tier, width):
  return conf_tier if conf_tier in TIERS else "plain" if width < NARROW else "nerd"


class Glyphs:
  def __init__(self, tier):
    self.tier = tier
    self._set = {k: v[TIERS.index(tier)] for k, v in _ALL.items()}

  def __getitem__(self, name):
    return self._set[name]

  def __call__(self, name, text=""):
    """The glyph before some text, or the text alone where this tier has no glyph for it."""
    g = self._set[name]
    return "%s %s" % (g, text) if g and str(text) else g or str(text)


def width(ch):
  """Terminal cells of one character."""
  if ch < "\u0300":
    return 1
  if unicodedata.category(ch) in ("Mn", "Me") or "\u1160" <= ch <= "\u11ff":  # Hangul vowels and finals join the initial
    return 0
  return 2 if unicodedata.east_asian_width(ch) in "WF" else 1


def cells(s):
  return sum(map(width, s))


def _dropped(c):
  # variation selectors and skin tones: terminals disagree on how wide they make an emoji
  return unicodedata.category(c) == "Cf" or "\ufe00" <= c <= "\ufe0f" or "\U0001f3fb" <= c <= "\U0001f3ff"


def clean(s):
  """Without what could move the cursor or reorder the line: names and subjects are other people's text."""
  if s.isascii() and s.isprintable():
    return s
  return "".join("?" if unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") else c for c in s if not _dropped(c))


def cut(s, n):
  """At most n cells, with an ellipsis when something had to go."""
  s = clean(s)
  if cells(s) <= n:
    return s
  out, used = "", 0
  for ch in s:
    used += width(ch)
    if used > n - 1:
      break
    out += ch
  return out + "\u2026" if n > 0 else ""
