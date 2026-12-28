"""The dashboard's tmux tab reads `lidless`, and the window's own naming comes back, also beside
swarmdeck, which wraps the same format. Private tmux servers only, all cases side by side."""
import os
import shutil
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from . import ROOT

FMT = "automatic-rename-format"
SRC = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))
BIN = os.path.join(SRC, "..", "bin", "lidless")
OWN = "#{pane_current_command}"

# what swarmdeck's tabname does to the options, without swarmdeck
SWD = r'''
import os, subprocess
OPT = "automatic-rename-format"
INNER = "#{E:@swd_rename}"
FORMAT = ("#{?#{m:*|" + INNER + "|*,#{P:#{?#{&&:#{@swd_dash},#{==:#{@swd_dash},#{pane_current_command}}},"
          "|#{@swd_dash}|,}}},swd," + INNER + "}")

def tmux(*args):
  return subprocess.run(["tmux"] + list(args), stdout=subprocess.PIPE, universal_newlines=True, check=True).stdout.rstrip("\n")

def read(target, fmt):
  return tmux("display", "-p", "-t", target, fmt)

def run(n):
  pane = os.environ["TMUX_PANE"]
  win = read(pane, "#{window_id}")
  held = read(pane, "#{%s}" % OPT)
  tmux("set", "-p", "-t", pane, "@swd_dash", read(pane, "#{pane_current_command}"))
  tmux("set", "-p", "-t", pane, "@swd_dash_pid", str(os.getpid()))
  if held != FORMAT:
    own = tmux("show", "-w", "-t", win, OPT)
    tmux("set", "-w", "-t", win, "@swd_rename", held)
    tmux("set", "-w", "-t", win, *(["@swd_rename_own", "1"] if own else ["-u", "@swd_rename_own"]))
    tmux("set", "-w", "-t", win, OPT, FORMAT)
  print("ready-%d" % n, flush=True)
  input()
  live = False
  for line in tmux("list-panes", "-t", win, "-F", "#{pane_id} #{@swd_dash_pid}").splitlines():
    other, _, pid = line.partition(" ")
    if not pid:
      continue
    try:
      os.kill(int(pid), 0)
      if other != pane:
        live = True
        continue
    except ProcessLookupError:
      pass
    tmux("set", "-p", "-u", "-t", other, "@swd_dash")
    tmux("set", "-p", "-u", "-t", other, "@swd_dash_pid")
  if live or not read(win, "#{@swd_rename}"):
    return
  if read(win, "#{%s}" % OPT) == FORMAT:
    if read(win, "#{@swd_rename_own}"):
      tmux("set", "-w", "-t", win, OPT, read(win, "#{@swd_rename}"))
    else:
      tmux("set", "-w", "-u", "-t", win, OPT)
  tmux("set", "-w", "-u", "-t", win, "@swd_rename")
  tmux("set", "-w", "-u", "-t", win, "@swd_rename_own")
'''

LIDLESS = '''
from lidless import tabname
def run(n):
  with tabname.named():
    print("ready-%d" % n, flush=True)
    input()
'''


def wait_for(check, seconds=8):
  end = time.monotonic() + seconds
  while True:
    got = check()
    if got or time.monotonic() > end:
      return got
    time.sleep(0.03)


class Server:
  """A tmux of its own per case: an exiting tool sweeps every window it can see."""

  def __init__(self, name):
    self.socket = "lidless-test-%d-%s" % (os.getpid(), name)
    self.started = 0
    self.env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
    self.env.update(PYTHONPATH=os.pathsep.join((ROOT, SRC)), PYTHONDONTWRITEBYTECODE="1", SHELL="/bin/sh")
    self.tmux("new-session", "-d", "-s", "t", "-x", "100", "-y", "40", "exec /bin/sh")  # else dash, as tmux's shell, stays in between
    self.win, self.pane = self.tmux("display", "-p", "-t", "t:", "#{window_id} #{pane_id}").split()
    self.ready(self.pane, "$")
    self.shell = self.get(self.pane, "#{pane_current_command}")  # macOS says bash for /bin/sh

  def tmux(self, *args):
    p = subprocess.run(["tmux", "-L", self.socket, "-f", "/dev/null"] + list(args), env=self.env,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=10)
    assert p.returncode == 0, (args, p.stderr)
    return p.stdout.rstrip("\n")

  def get(self, target, fmt):
    return self.tmux("display", "-p", "-t", target, fmt)

  def split(self):
    pane = self.tmux("split-window", "-d", "-P", "-F", "#{pane_id}", "-t", self.win, "exec /bin/sh")
    self.ready(pane, "$")
    return pane

  def ready(self, pane, text):
    screen = lambda: self.tmux("capture-pane", "-p", "-t", pane)
    assert wait_for(lambda: text in screen()), "no %r in %r" % (text, screen())

  def start(self, pane, tool):
    self.started += 1  # by its number: what the one before it said may still be on the screen
    self.tmux("send-keys", "-t", pane, "clear; %s -c 'import %s as t; t.run(%d)'" %
              (sys.executable, {"lidless": "run_lidless", "swd": "run_swd"}[tool], self.started), "Enter")
    self.ready(pane, "ready-%d" % self.started)

  def stop(self, pane, how="exit"):
    if how == "exit":
      self.tmux("send-keys", "-t", pane, "", "Enter")
    else:
      shell = self.get(pane, "#{pane_pid}")
      kids = subprocess.run(["pgrep", "-P", shell], stdout=subprocess.PIPE, universal_newlines=True).stdout.split()
      assert kids, "nothing to kill"
      for pid in kids:
        os.kill(int(pid), 9)
    assert wait_for(lambda: self.get(pane, "#{pane_current_command}") == self.shell), "still running"

  def front(self, pane):
    """tmux names the window after the pane in front."""
    self.tmux("select-pane", "-t", pane)

  def tab(self, name, step):
    """What the format in force says now, without waiting for tmux to get round to it."""
    got = self.get(self.win, "#{E:%s}" % FMT)
    assert got == name, "%s: tab is %r, not %r" % (step, got, name)

  def settles(self, name):
    self.tmux("send-keys", "-t", self.pane, "", "Enter")
    assert wait_for(lambda: self.get(self.win, "#{window_name}") == name), \
      "window is %r, not %r" % (self.get(self.win, "#{window_name}"), name)

  def options(self):
    """The window's own options and every pane's @ options."""
    out = [x for x in self.tmux("show", "-w", "-t", self.win).splitlines() if not x.startswith("automatic-rename ")]
    for pane in self.tmux("list-panes", "-t", self.win, "-F", "#{pane_id}").splitlines():
      out += [x for x in self.tmux("show", "-p", "-t", pane).splitlines() if x.startswith("@")]
    return out


def beside_swd(t, first, leaves, how, own):
  """The first tool in the first pane, the second in another one; `leaves` goes first."""
  if own:
    t.tmux("set", "-w", "-t", t.win, FMT, OWN)
  before = t.options()
  second = "swd" if first == "lidless" else "lidless"
  panes = {first: t.pane, second: t.split()}
  last = second if leaves == first else first
  t.start(panes[first], first)
  t.tab(first, "one")
  t.start(panes[second], second)
  t.tab(first, "both")
  t.front(panes[second])
  t.tab(second, "both, the second in front")
  t.stop(panes[leaves], how)
  t.front(panes[last])
  t.tab(last, "one left")
  t.stop(panes[last])
  t.tab(t.shell, "none")
  t.settles(t.shell)
  if how == "exit":
    assert t.options() == before, t.options()


def alone(t):
  before = t.options()
  t.start(t.pane, "lidless")
  t.tab("lidless", "running")
  assert wait_for(lambda: t.get(t.win, "#{window_name}") == "lidless"), t.get(t.win, "#{window_name}")
  t.stop(t.pane)
  t.settles(t.shell)
  assert t.options() == before, t.options()


def killed(t):
  """The tab heals at once, the next start anywhere clears up."""
  before = t.options()
  t.start(t.pane, "lidless")
  t.stop(t.pane, "kill")
  t.settles(t.shell)
  assert t.options() != before
  other = t.tmux("new-window", "-d", "-P", "-F", "#{pane_id}", "exec /bin/sh")
  t.ready(other, "$")
  t.start(other, "lidless")
  assert t.options() == before, t.options()
  t.stop(other)


def killed_then_again(t):
  before = t.options()
  t.start(t.pane, "lidless")
  t.stop(t.pane, "kill")
  t.start(t.pane, "lidless")
  t.tab("lidless", "again")
  t.stop(t.pane)
  t.tab(t.shell, "none")
  assert t.options() == before, t.options()


def by_hand(t):
  t.tmux("rename-window", "-t", t.win, "mine")
  before = t.options()
  t.start(t.pane, "lidless")
  assert t.get(t.win, "#{window_name}") == "mine"
  assert t.options() == before, t.options()
  t.stop(t.pane)
  assert t.get(t.win, "#{window_name}") == "mine"


def own_format(t):
  t.tmux("set", "-w", "-t", t.win, FMT, "#{?pane_dead,x,label;}")  # a trailing ; splits a tmux command
  before = t.options()
  t.start(t.pane, "lidless")
  t.tab("lidless" if "label;" == t.shell else "label;", "another command keeps its label")
  t.stop(t.pane)
  assert t.options() == before, t.options()


def changed_meanwhile(t):
  t.start(t.pane, "lidless")
  t.tmux("set", "-w", "-t", t.win, FMT, "other")
  t.stop(t.pane)
  assert t.options() == ['%s other' % FMT], t.options()


def wrapped_otherwise(t):
  """Another tool keeps our format in an option of its own naming: what that refers to stays."""
  t.start(t.pane, "lidless")
  t.tmux("set", "-w", "-t", t.win, "@other", t.get(t.win, "#{%s}" % FMT))
  t.tmux("set", "-w", "-t", t.win, FMT, "#{E:@other}")
  t.stop(t.pane)
  t.tab(t.shell, "none")
  t.start(t.pane, "lidless")  # wrapping it once more would close a circle
  t.tab("lidless", "again")
  t.stop(t.pane)
  t.tab(t.shell, "none again")


def two(t, first_out):
  before = t.options()
  panes = [t.pane, t.split()]
  for pane in panes:
    t.start(pane, "lidless")
    t.tab("lidless", "running")
  t.stop(panes[first_out])
  assert t.get(t.win, "#{@lidless_rename}"), "put back under a running one"
  t.stop(panes[1 - first_out])
  t.tab(t.shell, "none")
  assert t.options() == before, t.options()


def around_swd(t):
  """A second lidless while swd wraps the first may not wrap the two in a circle."""
  before = t.options()
  one, swd, three = t.pane, t.split(), t.split()
  t.start(one, "lidless")
  t.start(swd, "swd")
  t.start(three, "lidless")
  t.tab("lidless", "all")
  t.stop(one)
  t.stop(three)
  t.front(swd)
  t.tab("swd", "swd left")
  t.stop(swd)
  t.tab(t.shell, "none")
  assert t.options() == before, t.options()


def dashboard(t):
  """The real program, from the key press that starts it to the one that ends it."""
  repo = os.path.join(ROOT, "tabrepo")
  subprocess.run(["git", "init", "-q", repo], check=True)
  before = t.options()
  t.tmux("send-keys", "-t", t.pane, "%s %s --no-github %s" % (sys.executable, BIN, repo), "Enter")
  assert wait_for(lambda: t.get(t.win, "#{window_name}") == "lidless"), t.get(t.win, "#{window_name}")
  t.tmux("send-keys", "-t", t.pane, "q")
  assert wait_for(lambda: t.options() == before), t.options()


CASES = {"%s_first_%s_leaves_%s%s" % (first, leaves, how, "_own" if own else ""): (beside_swd, first, leaves, how, own)
         for first in ("swd", "lidless") for leaves in ("swd", "lidless") for how in ("exit", "kill")
         for own in (False, True)}
CASES.update(alone=(alone,), killed=(killed,), killed_then_again=(killed_then_again,), by_hand=(by_hand,),
             own_format=(own_format,), changed_meanwhile=(changed_meanwhile,), two_first_out=(two, 0),
             two_second_out=(two, 1), wrapped_otherwise=(wrapped_otherwise,), around_swd=(around_swd,), dashboard=(dashboard,))


def run_case(name):
  case, args = CASES[name][0], CASES[name][1:]
  t = Server(name)
  try:
    case(t, *args)
  finally:
    subprocess.run(["tmux", "-L", t.socket, "kill-server"], env=t.env, stderr=subprocess.DEVNULL)


@unittest.skipUnless(shutil.which("tmux"), "no tmux")
class TabNameTest(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    for tool, text in (("run_lidless", LIDLESS), ("run_swd", SWD)):
      with open(os.path.join(ROOT, tool + ".py"), "w") as f:
        f.write(text)
    cls.pool = ThreadPoolExecutor(8)
    cls.runs = {name: cls.pool.submit(run_case, name) for name in CASES}

  @classmethod
  def tearDownClass(cls):
    cls.pool.shutdown()


for _name in CASES:
  setattr(TabNameTest, "test_" + _name, lambda self, name=_name: self.runs[name].result())


class NoTmuxTest(unittest.TestCase):
  def run_named(self, **env):
    from lidless import tabname
    with mock.patch.dict(os.environ, env), mock.patch.object(tabname, "TIMEOUT", 0.2):
      start = time.monotonic()
      with tabname.named():
        pass
    return time.monotonic() - start

  def test_silent_outside_tmux(self):
    with mock.patch("subprocess.run") as run:
      self.run_named(TMUX_PANE="%0")
      self.run_named(TMUX="/nowhere,1,0")
    run.assert_not_called()

  def test_a_hanging_or_missing_tmux_does_not_hold_up_the_start(self):
    bin_dir = os.path.join(ROOT, "slow-bin")
    os.makedirs(bin_dir, exist_ok=True)
    with open(os.path.join(bin_dir, "tmux"), "w") as f:
      f.write("#!/bin/sh\nexec sleep 5\n")
    os.chmod(f.name, 0o755)
    for path in (bin_dir + os.pathsep + os.environ["PATH"], "/nowhere"):
      self.assertLess(self.run_named(PATH=path, TMUX="/nowhere,1,0", TMUX_PANE="%0"), 1)


if __name__ == "__main__":
  unittest.main()
