"""Colour names to hex: the current huemax theme, a palette file, or built-in Catppuccin Mocha.

The file is parsed, never executed: `name=#rrggbb` or `name = "#rrggbb"`, `#` starts a comment.
Both the shared names (hues and roles, as swarmdeck and nocap use) and Catppuccin's own work.
"""
import os
import re

BUILTIN = {
  "red": "#f38ba8", "orange": "#fab387", "yellow": "#f9e2af", "green": "#a6e3a1", "teal": "#94e2d5",
  "sky": "#74c7ec", "blue": "#89b4fa", "purple": "#cba6f7",
  "surface_1": "#313244", "surface_2": "#45475a", "surface_3": "#585b70",
  "fg": "#cdd6f4", "fg_mute": "#7f849c", "on_accent": "#11111b",
}
CATPPUCCIN = {
  "orange": "peach", "sky": "sapphire", "purple": "mauve", "surface_1": "surface0", "surface_2": "surface1",
  "surface_3": "surface2", "fg": "text", "fg_mute": "overlay1", "on_accent": "crust",
}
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


def load(conf):
  names, p = {}, path(conf)
  if p:
    try:
      with open(p, encoding="utf-8", errors="replace") as f:
        names = dict(_LINE.findall(f.read()))
    except OSError:
      pass
  catppuccin = any(c in names for c in CATPPUCCIN.values())
  out = {}
  for name, hexa in BUILTIN.items():
    theirs = CATPPUCCIN.get(name)
    # in a Catppuccin file `sky` is another blue than ours
    mine = None if catppuccin and name == "sky" else names.get(name)
    out[name] = mine or names.get(theirs) or hexa
  return out
