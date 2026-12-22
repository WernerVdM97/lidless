import fcntl
import os
import pty
import re
import select
import signal
import struct
import subprocess
import sys
import termios
import time
import unittest
from unittest import mock

from lidless import config, views
from lidless.app import KEYS, App

from .fake import answer, branch, gh, repo, tree
from .world import World

BIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "bin", "lidless")


class Case(unittest.TestCase):
  def setUp(self):
    self.app = App(["/code"], config.Settings(), "nerd", False)
    self.s = self.app.s
    self.app.run_id = 1

  def load(self, *rs):
    self.s.busy = True
    self.send("found", [(r["path"], r["name"]) for r in rs])
    for r in rs:
      self.send("scanned", r)
    self.send("done")
    self.app.draw(100, 36)

  def send(self, *message, run_id=1):
    self.app.inbox.put((run_id,) + message)
    self.app.pump()

  def key(self, *keys):
    for k in keys:
      self.app.draw(100, 36)
      if not self.app.handle(("key", k)):
        return False
    self.app.draw(100, 36)
    return True

  def where(self, *act):
    """(x, y) of the first cell that does `act`."""
    y, x, *_ = next(h for h in self.app.draw(100, 36).hits if h[-1][:len(act)] == act)
    return x, y


class Refresh(Case):
  def test_letters_stay_with_their_repo(self):
    self.load(repo("a", [branch("x", commit=3)]), repo("b", [branch("x", commit=1)]))
    self.assertEqual([(r["name"], r["key"]) for r in self.s.repos], [("a", "A"), ("b", "B")])
    self.load(repo("a"), repo("b", [branch("x", commit=1)]), repo("c", [branch("x", edit=9)]))
    self.assertEqual({r["name"]: r["key"] for r in self.s.repos}, {"a": "A", "b": "B", "c": "C"})

  def test_more_repos_than_letters(self):
    self.load(*[repo("r%02d" % i, [branch("x", edit=1)]) for i in range(40)])
    keys = [r["key"] for r in self.s.repos if r["key"]]
    self.assertEqual((len(keys), len(set(keys)), "Q" in keys), (len(KEYS), len(KEYS), False))

  def test_a_repo_that_went_away(self):
    self.load(repo("a", [branch("x", commit=3)]), repo("b", [branch("x", commit=1)]))
    self.key("A")
    self.assertEqual((self.s.view, self.s.open), ("tree", "/code/a"))
    self.load(repo("b", [branch("x", commit=1)]))
    self.assertEqual((self.s.view, self.s.hot), ("wall", ("repo", "/code/b")))

  def test_the_selection_stays_on_its_line(self):
    self.load(repo("a", [branch("x", commit=3), branch("y", commit=2), branch("z", commit=1)]))
    self.key("A", "down", "down")
    self.assertEqual(self.s.current()["name"], "z")
    self.load(repo("a", [branch("new", commit=9), branch("x", commit=3), branch("y", commit=2), branch("z", commit=1)]))
    self.assertEqual(self.s.current()["name"], "z")

  def test_answers_of_an_earlier_run_are_dropped(self):
    self.load(repo("a", [branch("x", commit=3)]))
    self.app.run_id = 2
    self.send("sized", "/code/a", [(5 << 20, "old")], run_id=1)
    self.assertIsNone(self.s.repos[0]["ignored"])
    self.send("sized", "/code/gone", [], run_id=2)

  def test_a_failure_is_not_swallowed(self):
    with mock.patch("lidless.repos.scan", side_effect=RuntimeError("bug")), mock.patch("lidless.repos.discover", return_value=[mock.Mock()]):
      self.app._work(1, False)
    with self.assertRaisesRegex(RuntimeError, "bug"):
      self.app.pump()


class Input(Case):
  def setUp(self):
    super().setUp()
    self.load(repo("a", [branch("x", commit=3), branch("y", commit=2, up=False)], [tree("w", new=1)]), repo("b", [branch("x", commit=1)]), repo("clean"))
    self.opened, self.copied = [], []
    for name, to in (("browse", self.opened.append), ("copy", lambda text, message: self.copied.append(text))):
      p = mock.patch.object(self.app, name, to)
      p.start()
      self.addCleanup(p.stop)

  def test_hover_and_click(self):
    x, y = self.where("brick", "/code/b")
    self.app.handle(("hover", x, y))
    self.assertEqual(self.s.hot[:2], ("brick", "/code/b"))
    self.app.handle(("click", x, y))
    self.assertEqual((self.s.view, self.s.open, self.s.current()["name"]), ("tree", "/code/b", "x"))
    self.app.draw(100, 36)
    self.app.handle(("click", 99, 0))  # nothing there

  def test_a_letter_opens_and_escape_closes(self):
    self.key("b")
    self.assertEqual(self.s.open, "/code/b")
    self.key("tab")
    self.assertEqual(self.s.open, "/code/a")
    self.key("esc")
    self.assertEqual(self.s.view, "wall")
    self.assertFalse(self.key("esc"))

  def test_help_returns_to_where_it_came_from(self):
    self.key("a", "?")
    self.assertEqual(self.s.view, "help")
    self.key("x")
    self.assertEqual((self.s.view, self.s.open), ("tree", "/code/a"))

  def test_enter_opens_the_page_and_y_copies_the_path(self):
    self.key("a", "enter", "y", "down", "enter", "down", "y")
    self.assertEqual(self.opened, ["https://github.com/acme/a/tree/x", "https://github.com/acme/a"])
    self.assertEqual(self.copied, ["/code/a", "/code/x/w"])

  def test_quit(self):
    self.assertFalse(self.key("q"))
    self.assertFalse(self.app.handle(("eof",)))


class Links(Case):
  def test_only_https_is_opened(self):
    with mock.patch("subprocess.Popen") as p:
      self.app.browse("file:///etc/passwd")
      self.app.browse("https://github.com/acme/a")
    self.assertEqual([c[0][0][1] for c in p.call_args_list], ["https://github.com/acme/a"])

  def test_over_ssh_the_link_is_copied(self):
    with mock.patch.dict(os.environ, SSH_CONNECTION="x"), mock.patch("subprocess.Popen") as p:
      self.app.browse("https://github.com/acme/a")
    self.assertFalse(p.called)
    self.assertTrue(self.app.raw[0].startswith("\033]52;c;"))


class Live(World):
  """The real command on a real terminal."""

  def spawn(self, *args, rows=30, cols=100, **env):
    pid, fd = pty.fork()
    if not pid:
      os.execve(sys.executable, [sys.executable, BIN] + list(args), dict(os.environ, TERM="xterm-256color", **env))
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    os.kill(pid, signal.SIGWINCH)
    self.pid, self.fd, self.out = pid, fd, ""
    self.addCleanup(self.close)

  def close(self):
    if self.pid:
      os.kill(self.pid, signal.SIGKILL)
      os.waitpid(self.pid, 0)
    if self.fd is not None:
      os.close(self.fd)

  def read(self, until=None, seconds=20):
    """Everything on screen since the start, until the pattern shows or the program ends."""
    end = time.time() + seconds
    while time.time() < end:
      if until and re.search(until, re.sub(r"\033\[[\d;?]*[A-Za-z]|\033\].*?(\033\\|\a)", "", self.out)):
        return True
      if select.select([self.fd], [], [], .1)[0]:
        try:
          got = os.read(self.fd, 65536)
        except OSError:
          got = b""
        if not got:
          return until is None
        self.out += got.decode("utf-8", "replace")
    self.fail("waited for %s in %r" % (until, self.out[-2000:]))

  def status(self):
    self.read()
    _, st = os.waitpid(self.pid, 0)
    self.pid = 0
    return os.WEXITSTATUS(st) if os.WIFEXITED(st) else -os.WTERMSIG(st)

  def test_the_whole_way(self):
    self.clone("app")
    self.write("app", "new")
    self.spawn("--no-github", self.at)
    self.read("only on this machine")
    os.write(self.fd, b"a")
    self.read("BRANCHES")
    os.write(self.fd, b"q")
    self.assertEqual(self.status(), 0)
    self.assertTrue(self.out.rstrip().endswith("\033[?1049l") or "\033[?1049l" in self.out[-200:])

  def test_no_repos(self):
    self.spawn("--no-github", self.at)
    self.assertEqual(self.status(), 2)
    self.assertIn("no git repos", self.out)

  def test_a_signal_restores_the_terminal(self):
    self.clone("app")
    self.spawn("--no-github", self.at)
    self.read("safe")
    os.kill(self.pid, signal.SIGTERM)
    self.assertEqual(self.status(), 143)
    self.assertIn("\033[?1049l", self.out)
    self.assertNotIn("Traceback", self.out)

  def test_github_marks_a_merged_branch(self):
    self.clone("app")
    self.git("app", "checkout", "-q", "-b", "done")
    oid = self.commit("app")
    self.git("app", "checkout", "-q", "main")
    command, _ = gh(self.top, {"data": {"r0": answer(merged={0: (7, oid)})}})
    self.spawn(self.at, LIDLESS_GH=command, XDG_CACHE_HOME=os.path.join(self.top, "cache"))
    self.read("it is safe")
    os.write(self.fd, b"q")
    self.assertEqual(self.status(), 0)


if __name__ == "__main__":
  unittest.main()
