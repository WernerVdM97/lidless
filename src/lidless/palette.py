"""Colour names to hex: the current huemax theme, a palette file, or built-in Catppuccin Mocha.

The file is parsed, never executed: `name=#rrggbb` or `name = "#rrggbb"`, `#` starts a comment.
The names are the hues and roles swarmdeck and nocap use too. Other palettes are huemax's to translate.
"""
import os
import re

BUILTIN = {
  "red": "#f38ba8", "orange": "#fab387", "yellow": "#f9e2af", "green": "#a6e3a1", "teal": "#94e2d5",
  "sky": "#74c7ec", "blue": "#89b4fa", "purple": "#cba6f7",
  "surface_1": "#313244", "surface_2": "#45475a", "surface_3": "#585b70",
  "fg": "#cdd6f4", "fg_dim": "#a6adc8", "fg_mute": "#7f849c", "on_accent": "#11111b",
}
DERIVED = ("red_mute", "red_soft")  # worked out from the others, so that no theme has to know them
# Shared names lidless has no use for, so that only the others count as unknown
UNUSED = frozenset((
  "coral", "amber", "lime", "cyan", "indigo", "magenta", "pink", "rose", "bg_sunk", "bg", "border",
  "fg_faint", "accent", "ok", "warn", "error", "info", "muted"))
HUEMAX_DOCS = "https://github.com/WernerVdM97/hue-maxxing/blob/main/docs/themes.md#palettes-from-elsewhere"
_LINE = re.compile(r"^\s*([a-z0-9_]+)\s*=\s*[\"']?(#[0-9a-fA-F]{6})\b", re.M)


def _mix(a, b, part):
  """`part` of a, the rest of b."""
  return "#" + "".join("%02x" % round(int(a[i:i + 2], 16) * part + int(b[i:i + 2], 16) * (1 - part)) for i in (1, 3, 5))


def _light(h):
  """Relative luminance."""
  v = (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))
  return sum(k * (c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4) for k, c in zip((.2126, .7152, .0722), v))


def _contrast(a, b):
  low, high = sorted((_light(a), _light(b)))
  return (high + .05) / (low + .05)


def muted(colours):
  """(red_mute, red_soft): the red of work still being looked at, as a background and as text. The background
  is the strongest red, at most .6, on which the text colour reads at 4.5:1. It goes towards on_accent, and in a
  light theme towards white, since its greyish on_accent would leave grey."""
  red, fg = colours["red"], colours["fg"]
  to = "#ffffff" if _light(fg) < _light(colours["on_accent"]) else colours["on_accent"]
  part = next((n for n in range(60, 0, -1) if _contrast(fg, _mix(red, to, n / 100)) >= 4.5), 40)
  return _mix(red, to, part / 100), _mix(red, colours["fg_mute"], .6)


BUILTIN.update(zip(DERIVED, muted(BUILTIN)))


def huemax_path():
  state = os.environ.get("XDG_STATE_HOME", "")
  if not os.path.isabs(state):
    state = os.path.join(os.path.expanduser("~"), ".local", "state")
  return os.path.join(state, "huemax", "current", "palette.env")


def path(conf):
  """The palette file in use, or None for the built-in one."""
  p = conf.text("palette")
  p = os.path.expanduser(p) if p else huemax_path()
  return p if os.access(p, os.R_OK) and os.path.isfile(p) else None


def _names(conf):
  p = path(conf)
  if not p:
    return {}
  try:
    with open(p, encoding="utf-8", errors="replace") as f:
      return dict(_LINE.findall(f.read()))
  except OSError:
    return {}


def _is_catppuccin(names):
  """A whole palette in Catppuccin's names, by huemax's rule. It is left alone: red, green or sky from it
  on our built-in greys would be neither theme."""
  return {"base", "text"} <= names.keys() and not {"bg", "fg"} <= names.keys()


def is_catppuccin(conf):
  """Whether the file in use is a Catppuccin palette, so that load() gives the built-in one."""
  return _is_catppuccin(_names(conf))


def unknown(conf):
  """The names in the file in use that no tool knows."""
  return [name for name in _names(conf) if (name not in BUILTIN or name in DERIVED) and name not in UNUSED]


def load(conf):
  names = _names(conf)
  if _is_catppuccin(names):
    names = {}
  out = {name: names.get(name, hexa) for name, hexa in BUILTIN.items()}
  out.update(zip(DERIVED, muted(out)))
  return out
