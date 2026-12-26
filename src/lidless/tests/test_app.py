import fcntl
import json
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

from lidless import config, github, repos, views
from lidless.app import KEYS, App

from .fake import answer, branch, gh, pr, repo, tree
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


class Cached(World):
  """What GitHub said last time is on the first frame, with no `github` message handled."""

  def setUp(self):
    super().setUp()
    for p in (mock.patch.dict(os.environ, XDG_CACHE_HOME=os.path.join(self.top, "cache"), LIDLESS_GH="/nowhere/gh"),
              mock.patch.object(App, "_ask_github")):
      p.start()
      self.addCleanup(p.stop)
    self.app = App([self.at], config.Settings(), "nerd")
    self.tip = self.work("app")

  def work(self, name):
    self.clone(name)
    self.git(name, "checkout", "-q", "-b", "feature/x")
    oid = self.commit(name)
    self.git(name, "checkout", "-q", "main")
    return oid

  def remember(self, *answers):
    """Ask once, so that the cache holds these answers, one per repo in name order."""
    command, _ = gh(self.top, {"data": {"r%d" % i: a for i, a in enumerate(answers)}})
    with mock.patch.dict(os.environ, LIDLESS_GH=command):
      github.fetch(repos.load([self.at]), fresh=True)

  def scan(self, app=None):
    app = app or self.app
    app.run_id += 1
    app._work(app.run_id, True)
    app.pump()

  def look(self, name="app"):
    """(commits of the repo, the branch)"""
    r = next(r for r in self.app.s.repos if r["name"] == name)
    return r["commit"], next(b for b in r["branches"] if b["name"] == "feature/x")

  def move(self, name="app"):
    self.git(name, "checkout", "-q", "feature/x")
    self.commit(name, "b")
    self.git(name, "checkout", "-q", "main")

  def test_the_first_frame_has_it_and_so_does_the_one_after_ctrl_r(self):
    self.remember(answer(merged={0: (7, self.tip)}))
    for _ in range(2):
      self.scan()
      commits, b = self.look()
      self.assertEqual((commits, views.tone(b), b["merged"]["number"]), (0, "green", 7))

  def test_a_branch_that_moved_after_its_merge_is_not_green(self):
    self.remember(answer(merged={0: (7, self.tip)}))
    self.move()
    self.scan()
    commits, b = self.look()
    self.assertEqual((commits, b["commit"], views.tone(b), b["merged"]), (2, 2, "red", None))

  def test_checks_of_a_moved_branch_are_blank(self):
    self.remember(answer([pr(1, "feature/x"), pr(2, "gone", state="FAILURE")]))
    self.scan()
    self.assertEqual(self.look()[1]["pr"]["ci"], "SUCCESS")
    self.move()
    self.scan()
    r = self.app.s.repos[0]
    self.assertEqual((self.look()[1]["pr"]["number"], self.look()[1]["pr"]["ci"]), (1, ""))
    self.assertEqual((len(r["mine"]), r["fail"]), (2, 1))

  def pr_from_dev(self, state):
    """GitHub answered once about a pull request from dev, and `gh` fails from then on."""
    self.git("app", "branch", "dev")
    self.remember(answer([pr(1, "dev", state=state)]))

  def dev(self):
    """(check of the pull request from dev, checks that failed)"""
    self.scan()
    r = self.app.s.repos[0]
    return next(b for b in r["branches"] if b["name"] == "dev")["pr"]["ci"], r["fail"]

  def move_dev(self):
    self.git("app", "checkout", "-q", "dev")
    self.commit("app", "b")
    self.git("app", "checkout", "-q", "main")

  def test_a_failing_check_from_a_trunk_name_stays(self):
    self.pr_from_dev("FAILURE")
    for _ in range(2):
      self.assertEqual(self.dev(), ("FAILURE", 1))

  def test_a_passing_check_goes_once_the_trunk_name_has_moved(self):
    self.pr_from_dev("SUCCESS")
    self.assertEqual(self.dev(), ("SUCCESS", 0))
    self.move_dev()
    self.assertEqual(self.dev(), ("", 0))

  def test_an_entry_without_the_tips_counts_trunk_as_moved(self):
    self.pr_from_dev("SUCCESS")
    with open(github.cache_path()) as f:
      cache = json.load(f)
    for c in cache["repos"].values():
      c.pop("tips", None)
    with open(github.cache_path(), "w") as f:
      json.dump(cache, f)
    self.assertEqual(self.dev(), ("", 0))
    self.assertEqual(self.look()[0], 1)  # the rest of the entry is used

  def test_a_failure_on_a_moved_branch_is_not_counted(self):
    self.remember(answer([pr(1, "feature/x", state="FAILURE")]))
    self.move()
    self.scan()
    self.assertEqual((len(self.app.s.repos[0]["mine"]), self.app.s.repos[0]["fail"]), (1, 0))

  def test_an_odd_entry_or_a_failing_count_only_costs_that_repo(self):
    tips = {n: self.work(n) for n in ("bad", "odd")}
    tips["app"] = self.tip
    self.remember(*(answer(merged={0: (7, tips[n])}) for n in ("app", "bad", "odd")))
    with open(github.cache_path()) as f:
      cache = json.load(f)
    next(c for p, c in cache["repos"].items() if p.endswith("odd"))["data"] = {"ci": "NEW", "merged": []}
    cache["repos"]["/code/junk"] = 5
    with open(github.cache_path(), "w") as f:
      json.dump(cache, f)
    count = github.recount

    def recount(r, data):
      if r["name"] == "bad":
        raise repos.GitError("no")
      return count(r, data)

    with mock.patch("lidless.github.recount", recount):
      self.scan()
    self.assertEqual({n: self.look(n)[0] for n in tips}, {"app": 0, "bad": 1, "odd": 1})

  def test_a_damaged_cache_file_shows_the_scan(self):
    self.remember(answer(merged={0: (7, self.tip)}))
    for text in ("", "[]", "{" * 100000, '{"shape": 1, "repos": []}'):
      with open(github.cache_path(), "w") as f:
        f.write(text)
      self.scan()
      self.assertEqual(self.look()[0], 1, text[:20])

  def test_without_github_the_cache_is_not_used(self):
    self.remember(answer(merged={0: (7, self.tip)}))
    for app in (App([self.at], config.Settings(), "nerd", False), App([self.at], config.Settings({"github": "0"}), "nerd")):
      self.app = app
      self.scan()
      self.assertEqual(self.look()[0], 1)


class Order(Case):
  def test_the_answer_decides_the_order_and_wins_over_the_last_scan(self):
    def scan():
      return repo("a", [branch("x", commit=3)]), repo("b", [branch("x", commit=1)])

    self.load(*scan())
    self.s.repos[0].update(ci="FAILURE", fail=1)
    rs = scan()
    for r in rs:
      self.send("scanned", r)
    data = {"ci": "SUCCESS", "prs": 0, "open": [], "merged": {"x": {"number": 7, "url": "https://example.com/7", "oid": "x"}}}
    self.send("done", {"/code/a": (data, (0, 0))})
    self.assertEqual([(r["name"], r["commit"], r["ci"], r["fail"]) for r in self.s.repos], [("b", 1, "", 0), ("a", 0, "SUCCESS", 0)])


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
