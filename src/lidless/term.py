"""Terminal plumbing: raw mode, alternate screen, SGR mouse with motion, input decoder. From swarmdeck.

`Terminal` puts the tty in raw mode and restores it on every way out: normal exit, an
exception, SIGTERM, SIGHUP and SIGINT (turned into SystemExit so the `with` unwinds), a
dead or stalled output (the final write is bounded) and a signal during the restore itself.
The same holds while `aside` has lent the terminal to another program.
SIGTSTP is ignored while active: a suspended dashboard would leave the tty raw. `Decoder` turns the bytes the terminal sends into events:

  ("key", name)      name: a character, or enter space tab btab backspace esc up down left
                     right home end pgup pgdn delete, ctrl-<letter>, alt-<key>
  ("click", x, y)    left button press, zero-based cell
  ("hover", x, y)    the pointer moved
  ("wheel", dy)      -1 up, +1 down
  ("resize",)        SIGWINCH (from Terminal.wait)
  ("wake",)          another thread called Terminal.wake
  ("eof",)           the input closed (from Terminal.wait)

A lone Esc is only an Esc once ESC_S passes with nothing after it; until then the decoder
holds it as a possible sequence start. A terminal without mode 1006 reports the mouse as `ESC [ M`
and three bytes: its clicks and wheel are events as well, everything else it tells is dropped.
"""
import codecs
import fcntl
import os
import re
import select
import signal
import struct
import termios
import time
import tty

ESC_S = 0.15  # an ssh hop can split an arrow's bytes by more than 50 ms
LEAVE_S = 0.5
_MAX_PENDING = 64
_OLD_MOUSE = re.compile(rb"\x1b\[M([\s\S]{3})")
_OLD_MOUSE_START = re.compile(rb"\x1b\[M[\s\S]{0,2}\Z")

ENTER = "\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[?1000h\x1b[?1003h\x1b[?1006h"  # clicks first: not every terminal knows motion
LEAVE = "\x1b[?2026l\x1b[0m\x1b[?1006l\x1b[?1003l\x1b[?1000l\x1b[?7h\x1b[?25h\x1b[?1049l"

_CSI_KEYS = {"A": "up", "B": "down", "C": "right", "D": "left", "H": "home", "F": "end", "Z": "btab"}
_CSI_TILDE = {"1": "home", "7": "home", "4": "end", "8": "end", "5": "pgup", "6": "pgdn", "3": "delete"}
_PLAIN = {"\r": "enter", "\n": "enter", " ": "space", "\t": "tab", "\x7f": "backspace",
          "\x08": "backspace", "\x03": "ctrl-c"}


def _name(ch):
  if ch in _PLAIN:
    return _PLAIN[ch]
  if ch < " ":
    return "ctrl-" + chr(ord(ch) + 96)
  return ch


def _mouse(params, final):
  """The event for an SGR mouse report, or None (release, other buttons)."""
  try:
    b, x, y = (int(p) for p in params.split(";"))
  except ValueError:
    return None
  if final != "M" or x < 1 or y < 1:
    return None
  b &= ~(4 | 8 | 16)  # shift, meta, ctrl
  if b == 0:
    return ("click", x - 1, y - 1)
  if 32 <= b <= 35:
    return ("hover", x - 1, y - 1)
  if b in (64, 65):
    return ("wheel", -1 if b == 64 else 1)
  return None


def _sgr(report):
  """An old mouse report as mode 1006 would have it, one of a release for what is dropped."""
  b, x, y = (v - 32 for v in report.group(1))
  return b"\x1b[<%d;%d;%dM" % ((b, x, y) if min(b, x, y) >= 0 and not b & 32 else (3, 1, 1))


class Decoder:
  """Incremental input decoder. feed() returns the events the new bytes complete."""

  def __init__(self):
    self._buf = b""

  def feed(self, data):
    # the bytes of an old report may be anything, so it is taken out before they are read as text
    data = _OLD_MOUSE.sub(_sgr, self._buf + data)
    start = _OLD_MOUSE_START.search(data)
    at = start.start() if start else len(data)
    utf8 = codecs.getincrementaldecoder("utf-8")("replace")
    out, rest = self._parse(utf8.decode(data[:at]))
    self._buf = rest.encode() + utf8.getstate()[0] + data[at:]
    return out

  def pending(self):
    """True while the buffer holds the start of an escape sequence or of a letter."""
    return bool(self._buf)

  def flush(self):
    """The wait for the rest of a sequence ran out: a lone Esc is Esc, anything longer is
    dropped."""
    out = [("key", "esc")] if self._buf == b"\x1b" else []
    self._buf = b""
    return out

  def _parse(self, buf):
    """(events, the start of a sequence that is left)."""
    n, i, out = len(buf), 0, []
    while i < n:
      ch = buf[i]
      if ch != "\x1b":
        out.append(("key", _name(ch)))
        i += 1
        continue
      if i + 1 >= n:
        break
      nxt = buf[i + 1]
      if nxt == "[":
        j = i + 2
        while j < n and "0" <= buf[j] <= "?":
          j += 1
        k = j
        while k < n and " " <= buf[k] <= "/":
          k += 1
        if k >= n:
          break
        params, final = buf[i + 2:j], buf[k]
        i = k + 1 if "@" <= final <= "~" else k
        ev = self._csi(params, final) if "@" <= final <= "~" else None
        if ev:
          out.append(ev)
      elif nxt == "O":
        if i + 2 >= n:
          break
        name = _CSI_KEYS.get(buf[i + 2])
        if name:
          out.append(("key", name))
        i += 3
      elif nxt == "\x1b":
        out.append(("key", "esc"))
        i += 1
      else:
        out.append(("key", "alt-" + _name(nxt)))
        i += 2
    return out, buf[i:] if n - i <= _MAX_PENDING else ""

  @staticmethod
  def _csi(params, final):
    if params.startswith("<") and final in "Mm":
      ev = _mouse(params[1:], final)
      return ev
    if final == "~":
      name = _CSI_TILDE.get(params.split(";")[0])
    else:
      name = _CSI_KEYS.get(final)
    return ("key", name) if name else None


class Terminal:
  """Raw mode, alternate screen, hidden cursor and SGR mouse for the life of a `with`."""

  def __init__(self, fd_in=0, fd_out=1):
    self.fd_in, self.fd_out = fd_in, fd_out
    self.decoder = Decoder()
    self._saved = None
    self._old = {}
    self._pipe = None
    self._pend_at = 0.0
    self._active = False

  def __enter__(self):
    self.enter()
    return self

  def __exit__(self, *exc):
    self.leave()
    return False

  def enter(self):
    if self._active:
      return
    self._saved = termios.tcgetattr(self.fd_in)
    self._pipe = os.pipe()
    for fd in self._pipe:
      os.set_blocking(fd, False)
    self._active = True
    try:
      for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        self._old[sig] = signal.signal(sig, self._die)
      self._old[signal.SIGTSTP] = signal.signal(signal.SIGTSTP, signal.SIG_IGN)
      self._old[signal.SIGWINCH] = signal.signal(signal.SIGWINCH, self._winch)
      tty.setraw(self.fd_in)
      self.write(ENTER)
    except BaseException:
      self.leave()
      raise

  def leave(self):
    if not self._active:
      return
    self._active = False
    held = {}  # a signal during the restore must not skip it
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
      try:
        held[sig] = signal.signal(sig, signal.SIG_IGN)
      except (ValueError, OSError):
        pass
    try:
      try:
        self.write(LEAVE, LEAVE_S)
      except (OSError, ValueError):
        pass
    finally:
      try:
        termios.tcsetattr(self.fd_in, termios.TCSANOW, self._saved)  # DRAIN can hang on a stalled tty
      except (termios.error, OSError):
        pass
      for sig in set(held) | set(self._old):
        try:
          signal.signal(sig, self._old.get(sig, held.get(sig)))
        except (ValueError, OSError, TypeError):
          pass
      self._old = {}
      for fd in self._pipe or ():
        try:
          os.close(fd)
        except OSError:
          pass
      self._pipe = None

  def aside(self, run):
    """Give the terminal back while `run` has another program on it."""
    self.leave()
    try:
      out = run()
    except BaseException:  # lidless is ending, and so did the program, perhaps halfway
      if not self._in_front():
        raise  # suspended together: the shell has the terminal, and touching it would stop us
      held = {sig: signal.signal(sig, signal.SIG_IGN) for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)}
      try:
        self._cooked()
        try:
          self.write(LEAVE, LEAVE_S)
        except (OSError, ValueError):
          pass
      finally:
        for sig, was in held.items():
          signal.signal(sig, was)
      raise
    self._cooked()
    self.enter()
    return out

  def _in_front(self):
    try:
      return os.tcgetpgrp(self.fd_in) == os.getpgrp()
    except OSError:  # not our controlling terminal, so nobody else's turn either
      return True

  def _cooked(self):
    try:
      termios.tcsetattr(self.fd_in, termios.TCSANOW, self._saved)  # it may have died in raw mode
    except (termios.error, OSError):
      pass

  @staticmethod
  def _die(signum, frame):
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):  # a second one must not cut the restore short
      signal.signal(sig, signal.SIG_IGN)
    raise SystemExit(128 + signum)

  def _winch(self, signum, frame):
    self._poke(b"r")

  def wake(self):
    """Make wait() return. Safe from any thread, also after leave()."""
    self._poke(b"w")

  def _poke(self, byte):
    try:
      os.write(self._pipe[1], byte)
    except (OSError, TypeError):
      pass

  def size(self):
    """(columns, rows) of the output tty."""
    try:
      rows, cols = struct.unpack("HHHH", fcntl.ioctl(self.fd_out, termios.TIOCGWINSZ, b"\0" * 8))[:2]
    except (OSError, struct.error):
      rows = cols = 0
    if cols < 1 or rows < 1:
      try:
        cols, rows = os.get_terminal_size(self.fd_out)
      except OSError:
        cols = int(os.environ.get("COLUMNS") or 80)
        rows = int(os.environ.get("LINES") or 24)
    return max(1, cols), max(1, rows)

  def write(self, text, deadline=None):
    """Write all of text. With a deadline (seconds) an output that stays full raises
    TimeoutError instead of waiting for it."""
    data = text.encode("utf-8") if isinstance(text, str) else text
    end = None if deadline is None else time.monotonic() + deadline
    view = memoryview(data)
    while view:
      if end is not None:  # also bounds a blocking fd: write only once it is writable
        left = end - time.monotonic()
        if left <= 0 or not select.select([], [self.fd_out], [], left)[1]:
          raise TimeoutError("output is not draining")
      try:
        n = os.write(self.fd_out, view)
      except BlockingIOError:
        select.select([], [self.fd_out], [], 1 if end is None else max(0.0, end - time.monotonic()))
        continue
      view = view[n:]

  def wait(self, timeout=None):
    """Events that arrive within `timeout` seconds (None: until something does); [] when
    nothing did. A resize is ("resize",), a closed input ("eof",)."""
    if self.decoder.pending():
      left = ESC_S - (time.monotonic() - self._pend_at)
      timeout = max(0.0, left) if timeout is None else min(timeout, max(0.0, left))
    try:
      ready, _, _ = select.select([self.fd_in, self._pipe[0]], [], [], timeout)
    except (OSError, ValueError):
      return [("eof",)]
    out = []
    if self._pipe[0] in ready:
      seen = b""
      try:
        while True:
          seen += os.read(self._pipe[0], 256)
      except (BlockingIOError, OSError):
        pass
      out += [("resize",)] * (b"r" in seen) + [("wake",)] * (b"w" in seen)
    if self.fd_in in ready:
      try:
        data = os.read(self.fd_in, 4096)
      except OSError:
        data = b""
      if not data:
        out.append(("eof",))
      else:
        out.extend(self.decoder.feed(data))
        self._pend_at = time.monotonic()  # what is pending now may have begun in this very read
    elif self.decoder.pending() and time.monotonic() - self._pend_at >= ESC_S:
      out.extend(self.decoder.flush())
    return out
