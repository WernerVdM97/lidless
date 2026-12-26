"""The dashboard's tmux tab reads `lidless`; tmux would name it after `python`.

Only a window tmux names itself (`automatic-rename` on). Its format is wrapped, not replaced: what
it gives stays, unless that is the command of a pane where a dashboard runs, so the tab heals by
itself when lidless is killed. `named` puts it back on exit, the next start what a killed one left.

A tool that had wrapped the format already (swarmdeck: `#{E:@swd_rename}`) removes the option it
refers to when it goes. So lidless goes underneath: it wraps what is in that option, and takes
itself out from there again. Two tools that each wrap the other would leave the tab empty.

  window  @lidless_rename the wrapped format, @lidless_rename_own set when it was the slot's own
  pane    @lidless_dash the command tmux sees for this dashboard, @lidless_dash_pid its process
"""
import contextlib
import os
import re
import subprocess

TIMEOUT = 1  # seconds; a stuck tmux may not hold up the dashboard
RS, US = "\x1e", "\x1f"
OPT = "automatic-rename-format"
_INNER = "#{E:@lidless_rename}"
# the pane in front is swarmdeck's: the name is for it to give, though both run a `python`
_THEIRS = "#{?#{@lidless_dash},0,#{==:#{@swd_dash},#{pane_current_command}}}"
FORMAT = ("#{?" + _THEIRS + "," + _INNER + ",#{?#{m:*|" + _INNER + "|*,#{P:#{?#{&&:#{@lidless_dash},"
          "#{==:#{@lidless_dash},#{pane_current_command}}},|#{@lidless_dash}|,}}},lidless," + _INNER + "}}")
PANE_OPTS = ("@lidless_dash", "@lidless_dash_pid")
WIN_OPTS = ("@lidless_rename", "@lidless_rename_own")


def _tmux(*cmds):
  """One tmux call for all the commands; its output, or None."""
  argv = []
  for cmd in cmds:
    # tmux reads a trailing ; as the end of a command unless it is escaped
    argv += [a[:-1] + "\\;" if a.endswith(";") else a for a in cmd] + [";"]
  try:
    p = subprocess.run(["tmux", "-u"] + argv[:-1], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, encoding="utf-8", errors="surrogateescape", timeout=TIMEOUT)
  except (OSError, subprocess.SubprocessError, ValueError):
    return None
  return p.stdout if p.returncode == 0 else None


def _records(text):
  """What came before the first separator, and the RS/US separated records, each a list of fields."""
  if RS not in text:  # tmux 3.4 and 3.5 print the separators as text
    text = text.replace("\\036", RS).replace("\\037", US)
  head, *rows = text.split(RS)
  return head, [(r[:-1] if r.endswith("\n") else r).split(US) for r in rows]


def _show(target, *fmts):
  return ["display-message", "-p", "-t", target, RS + US.join(fmts)]


def _set(scope, target, name, value):
  """`value` None unsets."""
  if value is None:
    return ["set-option", scope, "-u", "-t", target, name]
  return ["set-option", scope, "-t", target, "--", name, str(value)]


# every pane: its id, window, whether that window's format was wrapped, the dashboard's process
_PANES = ["list-panes", "-a", "-F",
          RS + US.join(["P", "#{pane_id}", "#{window_id}", "#{?@lidless_rename,1,}", "#{@lidless_dash_pid}"])]


def _panes(rows):
  return [r[1:] for r in rows if r[0] == "P" and len(r) == 5]


def _alive(pid):
  if not pid.isdigit() or not int(pid):
    return False
  try:
    os.kill(int(pid), 0)
  except ProcessLookupError:
    return False
  except OSError:
    return True
  return True


def _inmost(win, fmt):
  """Where the wrapping ends, going from the window's format into the options other tools keep what
  they wrapped in: (tool or None for the window itself, the format there, the tool's own flag)."""
  tool, own, seen = None, "", set()
  while _INNER not in fmt:
    m = re.search(r"#\{E:@(\w+)_rename\}", fmt)
    if not m or m.group(1) in seen:
      break
    seen.add(m.group(1))
    out = _tmux(_show(win, "#{@%s_rename}" % m.group(1), "#{@%s_rename_own}" % m.group(1)))
    got = _records(out)[1] if out is not None else []
    if not got or len(got[0]) != 2 or not got[0][0]:
      break
    tool, (fmt, own) = m.group(1), got[0]
  return tool, fmt, own


def _put(win, tool, fmt, own):
  """Commands that write a format where `_inmost` found one."""
  if tool is None:
    return [_set("-w", win, OPT, fmt if own else None)]
  return [_set("-w", win, "@%s_rename" % tool, fmt), _set("-w", win, "@%s_rename_own" % tool, 1 if own else None)]


def _refers(win, fmt):
  """Whether an option the format expands leads back to our wrapped one."""
  names = re.findall(r"#\{E:(@[\w-]+)\}", fmt)
  out = _tmux(_show(win, *["#{%s}" % n for n in names])) if names else None
  return out is not None and _INNER in out


def _restore(win):
  out = _tmux(_show(win, "#{%s}" % OPT, "#{@lidless_rename}", "#{@lidless_rename_own}"))
  got = _records(out)[1] if out is not None else []
  if not got or len(got[0]) != 3:
    return
  held, wrapped, own = got[0]
  tool, found, _ = _inmost(win, held)
  if found != FORMAT and (_INNER in found or _refers(win, found)):
    return  # built upon in a way we cannot undo: what it refers to has to stay
  cmds = _put(win, tool, wrapped, own) if found == FORMAT else []  # else theirs stays
  _tmux(*cmds + [_set("-w", win, o, None) for o in WIN_OPTS])


def _sweep(panes, keep=None):
  """Put back every window whose dashboards have gone. `keep`: a window about to be named."""
  wrapped, live, dead = set(), set(), []
  for pane, win, held, pid in panes:
    if held:
      wrapped.add(win)
    if _alive(pid):
      live.add(win)
    elif pid:
      dead += [_set("-p", pane, o, None) for o in PANE_OPTS]
  if dead:
    _tmux(*dead)
  for win in wrapped - live - {keep}:
    _restore(win)


def _start(pane):
  """Name the pane's window, when tmux names it; clear up after killed dashboards on the way."""
  out = _tmux(["show-options", "-w", "-t", pane, OPT],  # prints only when the window has its own
              _show(pane, "#{window_id}", "#{automatic-rename}", "#{pane_current_command}", "#{%s}" % OPT), _PANES)
  if out is None:
    return
  own, rows = _records(out)
  if not rows or len(rows[0]) != 4:
    return
  win, auto, command, held = rows[0]
  ours = auto == "1" and "python" in command.lower()
  # this pane's process is about to be written: whatever it says now is an old one
  _sweep([p for p in _panes(rows) if not (ours and p[0] == pane)], win if ours else None)
  if not ours:
    return
  cmds = [_set("-p", pane, "@lidless_dash", command), _set("-p", pane, "@lidless_dash_pid", os.getpid())]
  tool, found, its_own = _inmost(win, held)
  if _INNER not in found and not _refers(win, found):
    cmds += [_set("-w", win, "@lidless_rename", found),
             _set("-w", win, "@lidless_rename_own", 1 if (its_own if tool else own.strip()) else None)]
    cmds += _put(win, tool, FORMAT, True)
  _tmux(*cmds)


@contextlib.contextmanager
def named():
  """The tab of the pane lidless runs in reads `lidless` meanwhile. Never raises, silent outside tmux."""
  pane = os.environ.get("TMUX_PANE") if os.environ.get("TMUX") else None
  if pane:
    try:
      _start(pane)
    except Exception:
      pass
  try:
    yield
  finally:
    if pane:
      try:
        out = _tmux(*[_set("-p", pane, o, None) for o in PANE_OPTS] + [_PANES])
        if out is not None:
          _sweep(_panes(_records(out)[1]))
      except Exception:
        pass
