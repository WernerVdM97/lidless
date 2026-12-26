"""The agents that swarmdeck (`swd`) watches, and the face it gives each, for the name of the repo one works in.

`swd ls --json` runs off the thread that draws. Its answer is not trusted, and anything wrong with it means no faces, without a word.
"""
import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import unicodedata

from .glyphs import TIERS, cells

EVERY_S, LIMIT_S, MOST = 30, 2, 1 << 20


def command():
  return os.environ.get("LIDLESS_SWD") or shutil.which("swd")


def _face(glyph):
  """{tier: character}, of the tiers where it is one printable character of one cell."""
  got = {t: glyph.get(t) for t in TIERS} if isinstance(glyph, dict) else {}
  # private use (Co) is where Nerd Font icons live, which isprintable() says no to
  return {t: c for t, c in got.items() if isinstance(c, str) and len(c) == 1 and not c.isspace()
          and (c.isprintable() or unicodedata.category(c) == "Co") and cells(c) == 1}


def _alive(pid):
  if pid is None:  # swarmdeck does not know it
    return True
  if type(pid) is not int or pid <= 0:
    return False
  try:
    os.kill(pid, 0)
  except PermissionError:  # another user's
    return True
  except (OSError, OverflowError):
    return False
  return True


def parse(text):
  """[(folder, face)] of the agents that still run, in the order of the list."""
  said = json.loads(text)
  if said["version"] != 1:
    return []
  out = []
  for a in said["agents"]:
    try:
      cwd = a["cwd"]
      if os.path.isabs(cwd) and b"\0" not in os.fsencode(cwd) and _alive(a.get("pid")):
        out.append((os.path.realpath(cwd), _face(a.get("glyph"))))
    except (KeyError, TypeError, ValueError, OSError):  # this one is not as promised
      pass
  return out


def _place(d):
  """What a folder is whatever it is called: macOS takes `/Code` for `/code`. One that is gone has only its name."""
  try:
    st = os.stat(d)
  except OSError:
    return os.path.realpath(d)
  return st.st_dev, st.st_ino


def assign(repos, agents):
  """Give each repo its face: that of the first agent in it that has one. The deepest checkout a folder lies in
  has it, and a repo's own folder is its own, also where another one lost a worktree."""
  homes = {}
  for r in repos:
    r["face"] = None
  if agents:
    homes.update((_place(t["path"]), r) for r in repos for t in r["trees"] if t["path"])
    homes.update((_place(r["path"]), r) for r in repos)
  for d, face in agents:
    while _place(d) not in homes and d != os.path.dirname(d):
      d = os.path.dirname(d)
    r = homes.get(_place(d))
    if r and not r["face"]:
      r["face"] = face


class Deck:
  """Asks on a thread of its own, one call at a time, and tells `heard` what parse() gave."""

  def __init__(self, heard, clock=time.monotonic):
    self.heard, self.clock = heard, clock
    self.due, self.busy, self.stopped, self.child = 0, False, False, None
    self.starting = threading.Lock()  # a child we do not know of yet could not be killed

  def poll(self):
    """Ask when it is time to. Gives the seconds until it is again."""
    if self.clock() >= self.due:
      self.ask()
    return self.due - self.clock()

  def ask(self):
    self.due = self.clock() + EVERY_S
    if not (self.busy or self.stopped):
      self.busy = True
      threading.Thread(target=self._work, daemon=True).start()

  def _work(self):
    try:
      got = self.ask_now()
      if not self.stopped:
        self.heard(got)
    finally:
      self.busy = False

  def ask_now(self):
    try:
      path = command()
      if not path:
        return []
      # a file, not a pipe: what swd leaves running cannot keep us reading
      with tempfile.TemporaryFile() as out:
        with self.starting:
          if self.stopped:
            return []
          self.child = subprocess.Popen([path, "ls", "--json"], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL,
                                        start_new_session=True)  # a group to kill as one
        end, code = time.monotonic() + LIMIT_S, None
        while code is None:
          try:
            code = self.child.wait(.05)
          except subprocess.TimeoutExpired:
            if time.monotonic() > end or os.fstat(out.fileno()).st_size > MOST:
              self._kill()
              self.child.wait()
              return []
        out.seek(0)
        return parse(out.read(MOST)) if code == 0 else []
    except Exception:  # whatever it was: no faces
      return []

  def _kill(self):
    child = self.child
    if child and child.returncode is None:
      try:
        os.killpg(child.pid, signal.SIGKILL)
      except OSError:
        pass

  def stop(self):
    """lidless is quitting: nothing of ours stays behind."""
    with self.starting:
      self.stopped = True
      self._kill()
