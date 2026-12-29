"""The agents that swarmdeck (`swd`) watches and the face it gives each, and the glyph it keeps for every repo: what
stands before a repo's name.

`swd ls --json` and `swd faces --json` run off the thread that draws. Their answers are not trusted, and anything wrong with
one means no faces of its kind, without a word.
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


def parse_faces(text, paths):
  """{folder: face} of those of `paths` that have a glyph, None when it cannot be told."""
  said = json.loads(text)
  if said["version"] != 1:
    return None
  return {p: _face(said["faces"][p]) for p in paths if p in said["faces"]}


def _place(d):
  """What a folder is whatever it is called: macOS takes `/Code` for `/code`. One that is gone has only its name."""
  try:
    st = os.stat(d)
  except OSError:
    return os.path.realpath(d)
  return st.st_dev, st.st_ino


def inside(folder, cwds):
  """Is one of these folders `folder` or below it, whatever either is called?"""
  want = _place(folder)
  for d in cwds:
    d = os.path.realpath(d)
    while _place(d) != want and d != os.path.dirname(d):
      d = os.path.dirname(d)
    if _place(d) == want:
      return True
  return False


def assign(repos, agents, faces={}):
  """Give each repo its face, that of the first agent in it that has one and else its own from `faces`, and say whether
  an agent is in it. The deepest checkout a folder lies in has it, and a repo's own folder is its own, also where another
  one lost a worktree."""
  homes = {}
  for r in repos:
    r["face"], r["agent"] = None, False
  if agents:
    homes.update((_place(t["path"]), r) for r in repos for t in r["trees"] if t["path"])
    homes.update((_place(r["path"]), r) for r in repos)
  for d, face in agents:
    while _place(d) not in homes and d != os.path.dirname(d):
      d = os.path.dirname(d)
    r = homes.get(_place(d))
    if r:
      r["agent"] = True
      r["face"] = r["face"] or face or None
  for r in repos:
    own = faces.get(r["path"])
    if own:
      r["face"] = {**own, **(r["face"] or {})}  # tier by tier


class Deck:
  """Asks on a thread of its own, one call at a time. Tells `heard` what parse() gave and then, where there are
  repos, `drawn` what parse_faces() gave, or nothing when that call failed: the glyphs known by then still hold."""

  def __init__(self, heard, clock=time.monotonic, drawn=lambda got: None, answered=lambda: None):
    self.heard, self.clock, self.drawn = heard, clock, drawn
    self.answered = answered  # for when a first answer has nothing to tell
    self.first, self.there = {"ls", "faces"}, False  # what was never answered; is there a swarmdeck to wait for
    self.due, self.busy, self.stopped, self.child = 0, False, False, None
    self.paths, self.asked = [], set()  # the repos there are, and those of the last asking
    self.lock = threading.Lock()
    self.starting = threading.Lock()  # a child we do not know of yet could not be killed

  def waiting(self):
    """Is a first answer still out? A poll that repeats it is waited for by nobody."""
    return self.there and self.busy and ("ls" in self.first or bool(self.paths) and "faces" in self.first)

  def poll(self):
    """Ask when it is time to. Gives the seconds until it is again."""
    if self.clock() >= self.due:
      self.ask()
    return self.due - self.clock()

  def know(self, paths):
    """These are the repos now. One that was not asked about is not left waiting."""
    with self.lock:
      self.paths = paths
      if self.asked.issuperset(paths):
        return
    self.ask()  # a call that is running asks again when it ends

  def ask(self):
    self.due = self.clock() + EVERY_S
    with self.lock:
      if self.busy or self.stopped:
        return
      self.busy = True
    self.there = bool(self.first) and bool(shutil.which(command() or ""))
    threading.Thread(target=self._work, daemon=True).start()

  def _work(self):
    more = True
    try:
      while more:
        with self.lock:
          paths = self.paths
          self.asked = set(paths)
        got = self.ask_now()
        self.first.discard("ls")  # before the message, whose frame has no sign
        if not self.stopped:
          self.heard(got)
        if paths:
          got = self.faces_now(paths)
          self.first.discard("faces")
          if got is not None and not self.stopped:
            self.drawn(got)
          else:
            self.answered()
        with self.lock:
          more = self.busy = not (self.stopped or self.asked.issuperset(self.paths))
    finally:
      if more:  # it broke off: else busy may be of the next thread by now
        self.busy = False

  def ask_now(self):
    return self._call(["ls", "--json"], parse, [])

  def who(self):
    """As `ask_now`, but None when there is an swd that does not answer, which is not the same as nobody."""
    return self._call(["ls", "--json"], parse, None) if shutil.which(command() or "") else []

  def faces_now(self, paths):
    return self._call(["faces", "--json", *paths], lambda text: parse_faces(text, paths), None)

  def _call(self, args, read, nothing):
    try:
      path = command()
      if not path:
        return nothing
      # a file, not a pipe: what swd leaves running cannot keep us reading
      with tempfile.TemporaryFile() as out:
        with self.starting:
          if self.stopped:
            return nothing
          self.child = subprocess.Popen([path, *args], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL,
                                        start_new_session=True)  # a group to kill as one
        end, code = time.monotonic() + LIMIT_S, None
        while code is None:
          try:
            code = self.child.wait(.05)
          except subprocess.TimeoutExpired:
            if time.monotonic() > end or os.fstat(out.fileno()).st_size > MOST:
              self._kill()
              self.child.wait()
              return nothing
        out.seek(0)
        return read(out.read(MOST)) if code == 0 else nothing
    except Exception:  # whatever it was: no faces
      return nothing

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
