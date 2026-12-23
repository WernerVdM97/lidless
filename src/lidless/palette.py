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
  "fg": "#cdd6f4", "fg_mute": "#7f849c", "on_accent": "#11111b",
}
# Any of these in a file without our bg and fg says it has Catppuccin's names. Such a file is left
# alone: red, green or sky from it on our built-in greys would be neither theme.
CATPPUCCIN_ONLY = frozenset((
  "rosewater", "flamingo", "mauve", "maroon", "peach", "sapphire", "lavender", "text", "subtext1", "subtext0",
  "overlay2", "overlay1", "overlay0", "surface2", "surface1", "surface0", "base", "mantle", "crust"))
HUEMAX_DOCS = "https://github.com/WernerVdM97/hue-maxxing/blob/main/docs/themes.md#palettes-from-elsewhere"
_LINE = re.compile(r"^\s*([a-z0-9_]+)\s*=\s*[\"']?(#[0-9a-fA-F]{6})\b", re.M)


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
  return not {"bg", "fg"} <= set(names) and not CATPPUCCIN_ONLY.isdisjoint(names)


def is_catppuccin(conf):
  """Whether the file in use has Catppuccin's names, so that load() gives the built-in palette."""
  return _is_catppuccin(_names(conf))


def load(conf):
  names = _names(conf)
  if _is_catppuccin(names):
    names = {}
  return {name: names.get(name, hexa) for name, hexa in BUILTIN.items()}
