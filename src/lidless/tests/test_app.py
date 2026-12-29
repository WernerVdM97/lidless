import fcntl
import json
import os
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
import unittest
from unittest import mock

from lidless import config, github, glyphs, landed, repos, views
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


class Checks(Case):
  def test_the_footer_says_which_branch_they_are_of(self):
    """Those of the default branch, while another one may well have passed since."""
    data = {"checks": {"failed": 4, "passed": 4}, "default": "main", "prs": 0, "open": [], "branches": {}}
    rs = lambda: repo("a", [branch("dev"), branch("main")], web="https://example.com/a")
    said = lambda: " ".join(part[0] for part in views.about_repo(self.s, self.s.repos[0])[2][1])
    self.load(rs())
    self.send("answer", "/code/a", data, (0, 0, [], {}), {})
    self.assertIn("4 checks on main", said())
    self.load(rs())  # the next look, before GitHub speaks again
    self.assertIn("4 checks on main", said())
    for name, words in (("", "4 checks"), ("ma\x1bin", "4 checks on ma?in")):
      self.send("answer", "/code/a", dict(data, default=name), (0, 0, [], {}), {})
      self.assertTrue(said().endswith(words), said())


class Looking(Case):
  """A sign beside the cross, and nothing else, says that a look is under way."""

  def setUp(self):
    super().setUp()
    self.app.use_github = True
    self.load(repo("a", [branch("x", commit=1)]), repo("b", [branch("main")]))
    self.was = {}
    for view in ("wall", "tree"):
      self.at(view)
      self.was[view] = self.frame()

  def at(self, view):
    self.s.view, self.s.open = view, "/code/a" if view == "tree" else ""
    self.app._relist()

  def frame(self, w=100):
    return [line[:] for line in self.app.draw(w, 36).text()]

  def signs(self, view):
    """The sign, or " ". The rest of the frame is as it was, but for what the wall's bar says before the cross, and for
    the key that starts a scan, whose place is blank while one runs."""
    self.at(view)
    now, hint = self.frame(), "^r reload"
    self.assertIn(hint, self.was[view][-2])
    self.assertEqual(now[1:], [line.replace(hint, " " * len(hint)) if self.s.busy else line for line in self.was[view][1:]])
    top, sign = now[0][:97], now[0][97]
    if view == "wall" and (self.s.busy or self.s.asking):
      self.assertEqual((sign, self.s.total), (" ", 2))  # the total of the last look, until this one has its own
      top, sign, count = re.fullmatch("(.*)  (.) (./.)", top).groups()
      self.assertEqual(count, "%d/2" % self.s.scanned)
    self.assertEqual((top.rstrip(), now[0][98:]), (self.was[view][0][:97].rstrip(), self.was[view][0][98:]))
    return sign

  def test_from_the_key_to_the_last_answer(self):
    self.assertEqual([self.signs(v) for v in self.was], [" ", " "])
    self.assertGreater(self.app.patience(), 1)
    with mock.patch("threading.Thread"):
      self.app.handle(("key", "ctrl-r"))
    run = self.app.run_id
    a, b = repo("a", [branch("x", commit=1)]), repo("b", [branch("main")])
    for message in (("found", [("/code/a", "a"), ("/code/b", "b")]), ("scanned", a), ("scanned", b), ("done",)):
      for view in self.was:
        self.assertIn(self.signs(view), glyphs.SPIN, (message, view))
        self.assertLessEqual(self.app.patience(), .1)
      self.send(*message, run_id=run)
    self.assertFalse(self.s.busy)
    self.assertIn(self.signs("wall"), glyphs.SPIN)  # GitHub has not answered yet
    self.assertLessEqual(self.app.patience(), .1)
    self.send("asked", run_id=run - 1)
    self.assertIn(self.signs("wall"), glyphs.SPIN)
    self.send("asked", run_id=run)
    self.assertEqual([self.signs(v) for v in self.was], [" ", " "])
    self.assertGreater(self.app.patience(), 1)

  def test_a_look_by_itself_waits_for_github(self):
    self.app.conf = config.Settings({"refresh": "1"})
    self.s.seen, ran = 0, []
    with mock.patch.object(self.app, "start", lambda fresh=False: ran.append(fresh)):
      for self.s.busy, self.s.asking in ((True, True), (False, True), (False, False)):
        self.assertEqual(ran, [])
        self.app.patience()
        if self.s.asking:
          self.app.handle(("key", "ctrl-r"))  # a key does not wait
          self.assertEqual(ran, [] if self.s.busy else [True])
          ran.clear()
    self.assertEqual(ran, [False])

  def test_the_scan_view_has_its_own_sign(self):
    self.s.view, self.s.busy, self.s.asking = "scan", True, True
    self.assertEqual(self.frame()[0][97], " ")

  def test_without_github_it_ends_with_the_scan(self):
    self.app.use_github = False
    with mock.patch("threading.Thread"):
      self.app.start()
    self.assertIn(self.signs("wall"), glyphs.SPIN)
    self.send("found", [("/code/a", "a")], run_id=self.app.run_id)
    self.send("scanned", repo("a", [branch("x", commit=1)]), run_id=self.app.run_id)
    self.send("done", run_id=self.app.run_id)
    self.assertFalse(self.s.asking)

  def test_the_sign_stands_left_of_the_count_and_keeps_its_place(self):
    """What else the bar says moves over once, and gives way first where there is little room."""
    self.load(repo("a", [branch("x", commit=1)], [tree("w", doing="merge")]))
    self.at("wall")
    self.assertIn("1 half done ", self.frame()[0])
    where = set()
    self.s.total = 33
    for self.s.scanned, self.s.busy, self.s.asking in ((0, True, True), (9, True, True), (33, True, False), (33, False, True)):
      top = self.frame()[0]
      self.assertRegex(top, "1 half done  [%s] %2d/33 " % (glyphs.SPIN, self.s.scanned))
      self.assertEqual(top[96:98], "3 ")
      where.add(top.index("1 half done"))
    self.assertEqual(len(where), 1)
    top = self.frame(60)[0]
    self.assertRegex(top[:58], "machine +[%s] 33/33 $" % glyphs.SPIN)

  def test_one_sign_while_work_is_checked_too(self):
    self.s.asking = True
    self.load(repo("a", [branch("x", commit=1, proving=True)]))
    self.at("wall")
    self.s.scanned, self.s.total = 1, 1
    for w, said in ((100, "checking 1  [%s] 1/1 "), (50, "[%s]1 ")):
      top = self.frame(w)[0]
      self.assertEqual(sum(top.count(c) for c in glyphs.SPIN), 1)
      self.assertRegex(top, said % glyphs.SPIN)
    self.s.asking = False
    self.assertRegex(self.frame()[0], "[%s] checking 1 " % glyphs.SPIN)

  def test_on_a_narrow_and_a_plain_screen(self):
    self.s.asking, self.s.total = True, 33
    self.at("wall")
    top = self.frame(46)[0]  # no room for the count
    self.assertIn(top[43], glyphs.SPIN)
    self.assertNotIn("/33", top)
    self.s.tier = "plain"
    self.assertEqual(self.frame(46)[0][43], glyphs.spinner(0, "plain"))
    self.assertGreater(self.app.patience(), 1)

  def test_github_that_does_not_answer_ends_it(self):
    for broken in (mock.Mock(side_effect=OSError), mock.Mock(return_value={})):
      said = []
      with mock.patch("lidless.github.fetch", broken):
        self.app._ask_github(lambda *m: said.append(m[0]), mock.Mock(rs={}), True)
      self.assertEqual(said[-1], "asked")


class Proving(Case):
  """The screen moves by itself only while the sign turns."""

  def test_as_often_as_the_scan_view_and_no_more(self):
    self.s.view = "scan"
    self.s.g = glyphs.Glyphs("nerd")
    scan = self.app.patience()
    self.load(repo("a", [branch("x", commit=1, proving=True)]))
    self.assertEqual(self.app.patience(), scan)

  def test_it_stops_when_nothing_is_left(self):
    self.load(repo("a", [branch("x", commit=1, proving=True)]))
    self.load(repo("a", [branch("x", commit=1)]))
    self.assertGreater(self.app.patience(), 1)

  def test_a_still_glyph_needs_no_frames(self):
    self.app.s.tier = "plain"
    self.load(repo("a", [branch("x", commit=1, proving=True)]))
    self.assertGreater(self.app.patience(), 1)

  def test_a_repos_page_has_the_sign_too(self):
    self.load(repo("a", [branch("x", commit=1, proving=True)]))
    self.key("A")
    self.assertEqual(self.app.patience(), .1)

  def test_no_sign_no_frames(self):
    self.load(repo("a", [branch("x", commit=1, proving=True)]))
    self.app.draw(30, 10)  # too small for anything but that it is
    self.assertGreater(self.app.patience(), 1)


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
              mock.patch.object(App, "_ask_github"), mock.patch.object(App, "_prove")):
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
    self.assertEqual((commits, b["commit"], views.tone(b), b["merged"]), (2, 2, "red_mute", None))  # git is asked next

  def test_checks_of_a_moved_branch_are_blank(self):
    self.remember(answer([pr(1, "feature/x"), pr(2, "gone", state="FAILURE")]))
    self.scan()
    self.assertEqual(self.look()[1]["pr"]["checks"], {"passed": 1})
    self.move()
    self.scan()
    r = self.app.s.repos[0]
    self.assertEqual((self.look()[1]["pr"]["number"], self.look()[1]["pr"]["checks"]), (1, {}))
    self.assertEqual((len(r["mine"]), r["fail"]), (2, 1))

  def pr_from_dev(self, state):
    """GitHub answered once about a pull request from dev, and `gh` fails from then on."""
    self.git("app", "branch", "dev")
    self.remember(answer([pr(1, "dev", state=state)]))

  def dev(self):
    """(check of the pull request from dev, checks that failed)"""
    self.scan()
    r = self.app.s.repos[0]
    return next(b for b in r["branches"] if b["name"] == "dev")["pr"]["checks"], r["fail"]

  def move_dev(self):
    self.git("app", "checkout", "-q", "dev")
    self.commit("app", "b")
    self.git("app", "checkout", "-q", "main")

  def test_a_failing_check_from_a_trunk_name_stays(self):
    self.pr_from_dev("FAILURE")
    for _ in range(2):
      self.assertEqual(self.dev(), ({"failed": 1}, 1))

  def test_a_passing_check_goes_once_the_trunk_name_has_moved(self):
    self.pr_from_dev("SUCCESS")
    self.assertEqual(self.dev(), ({"passed": 1}, 0))
    self.move_dev()
    self.assertEqual(self.dev(), ({}, 0))

  def test_an_entry_without_the_tips_counts_trunk_as_moved(self):
    self.pr_from_dev("SUCCESS")
    with open(github.cache_path()) as f:
      cache = json.load(f)
    for c in cache["repos"].values():
      c.pop("tips", None)
    with open(github.cache_path(), "w") as f:
      json.dump(cache, f)
    self.assertEqual(self.dev(), ({}, 0))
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
    next(c for p, c in cache["repos"].items() if p.endswith("odd"))["data"] = {"checks": "NEW", "branches": []}
    cache["repos"]["/code/junk"] = 5
    with open(github.cache_path(), "w") as f:
      json.dump(cache, f)
    count = github.recount

    def recount(r, *answers):
      if r["name"] == "bad":
        raise repos.GitError("no")
      return count(r, *answers)

    with mock.patch("lidless.github.recount", recount):
      self.scan()
    self.assertEqual({n: self.look(n)[0] for n in tips}, {"app": 0, "bad": 1, "odd": 1})

  def test_a_damaged_cache_file_shows_the_scan(self):
    self.remember(answer(merged={0: (7, self.tip)}))
    for text in ("", "[]", "{" * 100000, '{"shape": %d, "repos": []}' % github.SHAPE):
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


class Later:
  """`threading` for app.py: its threads wait until the test runs them."""
  Lock = staticmethod(threading.Lock)

  def __init__(self):
    self.waiting = {}

  def Thread(self, target, args, daemon):
    return mock.Mock(start=lambda: self.waiting.__setitem__(target.__name__, lambda: target(*args)))


class Answers(World):
  """GitHub knows that feature/x was merged, git finds that feature/y was squashed. Either may be first."""

  def setUp(self):
    super().setUp()
    self.clone()
    self.tip = self.branch("feature/x")
    self.branch("feature/y")
    self.git("app", "merge", "-q", "--squash", "feature/y")
    self.git("app", "commit", "-q", "-m", "squashed")
    self.publish("app", "main")
    command, _ = gh(self.top, {"data": {"r0": answer(merged={0: (7, self.tip)})}})
    self.later = Later()
    for p in (mock.patch.dict(os.environ, XDG_CACHE_HOME=os.path.join(self.top, "cache"), LIDLESS_GH=command),
              mock.patch("lidless.app.threading", self.later)):
      p.start()
      self.addCleanup(p.stop)
    self.app = App([self.at], config.Settings(), "nerd")

  def branch(self, name):
    self.git("app", "checkout", "-q", "-b", name, "main")
    oid = self.commit("app", name)
    self.git("app", "checkout", "-q", "main")
    return oid

  def forget(self):
    shutil.rmtree(os.path.join(self.top, "cache"), True)
    landed._mem.clear()

  def scan(self):
    """Up to the first frame. Gives {name: what runs that thread}."""
    self.app.start(fresh=True)
    self.later.waiting.pop("_work")()
    self.app.pump()
    waiting, self.later.waiting = self.later.waiting, {}
    return waiting

  def run_it(self, thread):
    thread()
    self.app.pump()

  def seen(self):
    r = self.app.s.repos[0]
    x, y = (next(b for b in r["branches"] if b["name"] == n) for n in ("feature/x", "feature/y"))
    self.assertEqual(r["commit"], sum(b["commit"] for b in r["bricks"]))
    self.assertEqual(r["n"], r["commit"])
    return views.tone(x), views.tone(y), x["proving"] or y["proving"]

  def test_either_may_be_first(self):
    for order in (("_ask_github", "_prove"), ("_prove", "_ask_github")):
      self.forget()
      threads = self.scan()
      self.assertEqual(self.seen(), ("red_mute", "red_mute", True))
      self.run_it(threads[order[0]])
      self.assertEqual(self.seen(), ("green", "red_mute", True) if order[0] == "_ask_github" else ("red", "green", False))
      self.run_it(threads[order[1]])
      self.assertEqual(self.seen(), ("green", "green", False), order)

  def test_what_github_said_before_outlives_the_proofs(self):
    self.run_it(self.scan()["_ask_github"])
    threads = self.scan()
    self.assertEqual(self.seen(), ("green", "red_mute", True))
    self.run_it(threads["_prove"])
    self.assertEqual(self.seen(), ("green", "green", False))

  def test_checking_ends_for_a_stash_that_did_not_land(self):
    self.write("app", "a", "only here\n")
    self.git("app", "stash", "-q")
    threads = self.scan()
    self.assertEqual([b["proving"] for b in self.app.s.repos[0]["stashes"]], [True])
    self.run_it(threads["_prove"])
    self.assertEqual(([b["proving"] for b in self.app.s.repos[0]["stashes"]], views.proving(self.app.s.repos)), ([False], 0))

  def test_what_was_proven_is_in_the_first_frame_and_checked_again(self):
    self.run_it(self.scan()["_prove"])
    self.assertTrue(os.path.exists(landed.cache_path()))
    landed._mem.clear()  # another start of lidless
    threads = self.scan()
    self.assertEqual(self.seen(), ("red", "green", False))
    with mock.patch("lidless.landed.look", return_value={}) as asked:  # the file may have been wrong
      self.run_it(threads["_prove"])
    self.assertTrue(asked.called)
    self.assertEqual(self.seen(), ("red", "red", False))

  def test_a_base_that_moved_is_muted_red_until_it_is_asked(self):
    self.run_it(self.scan()["_prove"])
    self.commit("app", "more")
    self.publish("app", "main")
    threads = self.scan()
    self.assertEqual(self.seen(), ("red_mute", "red_mute", True))
    self.run_it(threads["_prove"])
    self.assertEqual(self.seen(), ("red", "green", False))

  def test_a_later_answer_takes_an_earlier_one_back(self):
    self.run_it(self.scan()["_prove"])
    self.git("app", "update-ref", "refs/remotes/origin/main", "main~1")
    self.run_it(self.scan()["_prove"])
    self.assertEqual(self.seen()[1:], (None, False))  # on the local main only, so it counts again
    self.git("app", "reset", "-q", "--hard", "main~1")
    self.run_it(self.scan()["_prove"])
    self.assertEqual(self.seen()[1:], ("red", False))

  def test_whatever_goes_wrong_it_ends_in_plain_red(self):
    for what, error in (("landed.prove", repos.GitError("no")), ("landed._bases", RuntimeError("bug")), ("landed.look", RuntimeError("bug")),
                        ("github.recount", repos.GitError("no"))):
      self.forget()
      thread = self.scan()["_prove"]
      with mock.patch("lidless." + what, side_effect=error):
        self.run_it(thread)
      self.assertEqual(self.seen(), ("red", "red", False), what)
    thread = self.scan()["_prove"]
    with mock.patch("lidless.repos.each", side_effect=RuntimeError("can't start new thread")):
      self.run_it(thread)
    self.assertEqual(self.seen(), ("red", "red", False))

  def test_a_rescan_in_the_middle(self):
    old = self.scan()["_prove"]
    new = self.scan()["_prove"]
    with mock.patch("lidless.landed.look") as asked:
      self.run_it(old)  # nobody waits for its answer
    self.assertFalse(asked.called)
    self.assertEqual(self.seen(), ("red_mute", "red_mute", True))
    self.run_it(new)
    self.assertEqual(self.seen(), ("red", "green", False))

  def test_github_that_fails_says_so_and_costs_no_proof(self):
    threads = self.scan()
    with mock.patch("lidless.github.fetch", side_effect=RuntimeError("bug")):
      self.run_it(threads["_ask_github"])
    self.assertEqual(self.app.s.message, "GitHub did not answer")
    self.run_it(threads["_prove"])
    self.assertEqual(self.seen(), ("red", "green", False))

  def test_the_threads_read_nothing_that_is_drawn(self):
    threads = self.scan()
    r = self.app.s.repos[0]
    r["branches"][:] = r["trees"][:] = []
    self.run_it(threads["_prove"])
    self.assertEqual(self.app.s.repos[0]["commit"], 1)


class Still(Case):
  """No tile moves when the answers come."""

  def tiles(self):
    self.s.hot = None
    return [h[:4] + h[-1:] for h in self.app.draw(100, 36).hits if h[-1][0] == "repo"]

  def proof(self, *names):
    return {n: {"kind": "patch", "commit": "", "base": "origin/main", "local": False} for n in names}

  def rs(self):
    review = tree("w", other=3)
    return (repo("a", [branch("main", commit=9)]), repo("b", [branch("x", commit=3)], [tree("t", commit=2, branch="x")] + [tree("u%d" % i) for i in range(4)]),
            repo("c", [branch("x", commit=1)]), repo("theirs", trees=[review]), repo("clean"))

  def test_no_tile_comes_goes_or_grows(self):
    self.load(*self.rs())
    was = self.tiles()
    self.send("answer", "/code/a", None, (0, 0, [], {}), self.proof("main"))  # nothing left to do in it
    self.send("answer", "/code/b", None, (0, 0, [], {"/code/x/t": (0, 0)}), self.proof("x"))  # a brick less
    self.send("answer", "/code/theirs", None, (0, 0, [], {"/code/x/w": (0, 0)}), self.proof("w"))  # one to clear
    self.assertEqual([r["n"] for r in self.s.repos], [0, 0, 1, 0, 0])
    self.assertEqual(self.tiles(), was)

  def said(self, mine=(), branches=None):
    pull = {"number": 7, "url": "https://example.com/7", "title": "A change", "state": "open", "oid": "x", "base": "main", "fork": False,
            "checks": {}, "branch": "x", "mine": True}
    return {"checks": {}, "default": "main", "prs": len(mine), "open": [dict(pull, branch=n) for n in mine], "commits": {},
            "branches": {n: [dict(pull, branch=n, state="merged", oid=n)] for n in branches or ()}}

  def test_a_clean_repo_gets_no_tile_before_the_next_look(self):
    rs = lambda: self.rs() + (repo("merged", [branch("main"), branch("x")]),)
    self.load(*rs())
    was = self.tiles()
    self.send("answer", "/code/clean", self.said(mine=["main"]), (0, 0, [], {}), {})
    self.send("answer", "/code/merged", self.said(branches=["x"]), (0, 0, [], {}), {})
    r = {r["name"]: r for r in self.s.repos}
    self.assertEqual((len(r["clean"]["mine"]), {b["name"]: b["clear"] for b in r["merged"]["branches"]}), (1, {"main": False, "x": True}))
    self.assertEqual(self.tiles(), was)
    for one in rs():
      self.send("scanned", one)
    self.send("done", {"/code/clean": (self.said(mine=["main"]), (0, 0, [], {}), {}), "/code/merged": (self.said(branches=["x"]), (0, 0, [], {}), {})})
    self.assertLessEqual({"clean", "merged"}, {r["name"] for r in self.s.repos if views.on_wall(r)})

  def test_work_only_here_is_never_held_back(self):
    self.load(*self.rs())
    self.send("answer", "/code/clean", None, (1, 0, [], {}), {})
    self.assertIn("/code/clean", {r["path"] for r in self.s.repos if views.on_wall(r)})

  def test_the_next_look_lays_the_wall_out_again(self):
    rs = self.rs()
    self.send("found", [(r["path"], r["name"]) for r in rs])
    for r in rs:
      self.send("scanned", r)
    self.send("done", {"/code/a": (None, (0, 0, [], {}), self.proof("main")), "/code/theirs": (None, (0, 0, [], {"/code/x/w": (0, 0)}), self.proof("w"))})
    self.app.draw(100, 36)
    self.assertEqual([r["name"] for r in self.s.repos if views.on_wall(r)], ["b", "c", "theirs"])


class Order(Case):
  def test_the_answer_decides_the_order_and_wins_over_the_last_scan(self):
    def scan():
      return repo("a", [branch("x", commit=3)]), repo("b", [branch("x", commit=1)])

    self.load(*scan())
    self.s.repos[0].update(ci={"failed": 1}, fail=1)
    rs = scan()
    for r in rs:
      self.send("scanned", r)
    merged = {"number": 7, "url": "https://example.com/7", "title": "A change", "state": "merged", "oid": "x", "base": "main", "fork": False, "checks": {}}
    data = {"checks": {"passed": 1}, "default": "main", "prs": 0, "open": [], "branches": {"x": [merged]}}
    self.send("done", {"/code/a": (data, (0, 0, [], {}))})
    self.assertEqual([(r["name"], r["commit"], r["ci"], r["fail"]) for r in self.s.repos], [("b", 1, {}, 0), ("a", 0, {"passed": 1}, 0)])


class Input(Case):
  def setUp(self):
    super().setUp()
    self.load(repo("a", [branch("x", commit=3), branch("y", commit=2, up=False)], [tree("w", new=1)]), repo("b", [branch("x", commit=1)]), repo("clean"))
    self.opened, self.copied = [], []
    def copy(text, message):
      self.copied.append(text)
      self.s.message = message
    for name, to in (("browse", self.opened.append), ("copy", copy)):
      p = mock.patch.object(self.app, name, to)
      p.start()
      self.addCleanup(p.stop)

  def test_hover_and_click(self):
    x, y = self.where("brick", "/code/b")
    self.app.handle(("hover", x, y))
    self.assertEqual((self.s.hover[:2], self.s.hot[:2]), (("brick", "/code/b"), ("repo", "/code/a")))
    self.app.handle(("click", x, y))
    self.assertEqual((self.s.view, self.s.hot[:2]), ("wall", ("brick", "/code/b")))
    self.app.handle(("click", x, y))
    self.assertEqual((self.s.view, self.s.open, self.s.current()["name"]), ("tree", "/code/b", "x"))
    self.app.draw(100, 36)
    self.app.handle(("click", 99, 35))  # nothing there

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

  def test_a_long_path_that_is_copied_keeps_its_end(self):
    path = "/srv/" + "deep-folder/" * 14 + "code/app"
    self.load(repo("app", [branch("x", commit=1)], path=path))
    for w in (148, 50):
      self.s.message = ""
      self.app.draw(w, 39)
      self.app._copy_path(("repo", path))
      said = self.s.message
      self.assertRegex(said, "^copied \u2026.*/code/app$")
      self.assertEqual(len(said), w - 6)  # all the room the message has
      self.assertIn(said, "".join(cell[0] for cell in self.app.draw(w, 39).rows[-1]))
    self.assertEqual(self.copied[-2:], [path, path])

  def test_a_click_on_the_cross_quits_from_any_view(self):
    for keys in ((), ("a",), ("?",)):
      self.s.view = "wall"
      self.key(*keys)
      self.app.handle(("hover", 99, 0))
      self.assertEqual(self.s.pointed, ("quit",))
      self.assertFalse(self.app.handle(("click", 99, 0)), self.s.view)
    self.s.view = "scan"
    self.app.draw(100, 36)
    self.assertFalse(self.app.handle(("click", 97, 0)))

  def test_quit(self):
    self.assertFalse(self.key("q"))
    self.assertFalse(self.app.handle(("eof",)))


def checkout(path, **k):
  return tree(os.path.basename(path), path=path, **k)


class Lazygit(Case):
  def setUp(self):
    super().setUp()
    self.s.lazygit = "/bin/lazygit"
    self.ran = []
    for p in (mock.patch.dict(os.environ, LIDLESS_LAZYGIT="/bin/lazygit"), mock.patch("subprocess.Popen", self.popen),
              mock.patch.object(self.app, "start", lambda fresh=False: self.ran.append(("look", fresh)))):
      p.start()
      self.addCleanup(p.stop)
    self.code = 0

  def popen(self, argv, cwd, env):
    self.ran.append((argv, cwd, env))
    return mock.Mock(**{"wait.return_value": self.code})

  def folders(self):
    return [r[1] for r in self.ran if r[0] != "look"]

  def one(self):
    return repo("a", [branch("x", commit=3, tree="/code/x/w"), branch("y", commit=2), branch("main", tree="/code/a")],
                [checkout("/code/a"), checkout("/code/x/w", new=1)], stashes=1)

  def test_it_opens_in_the_selected_items_own_folder(self):
    self.load(self.one())
    self.key("a", "ctrl-g")  # x, checked out in a worktree
    self.key("down", "ctrl-g")  # y, checked out nowhere
    self.key("end", "ctrl-g")  # a stash
    self.s.zoom("/code/a", "tree", "/code/x/w")
    self.key("ctrl-g")
    self.assertEqual(self.folders(), ["/code/x/w", "/code/a", "/code/a", "/code/x/w"])
    self.assertEqual(self.ran[0][0], ["/bin/lazygit"])
    self.assertEqual(self.ran[1], ("look", False))

  def test_on_the_wall_it_takes_the_selected_brick(self):
    self.load(self.one())
    self.app.handle(("click",) + self.where("brick", "/code/a", "branch", "x"))
    self.key("ctrl-g")
    self.s.hot = ("repo", "/code/a")
    self.key("ctrl-g")
    self.assertEqual((self.folders(), self.s.view), (["/code/x/w", "/code/a"], "wall"))

  def test_a_bare_repo_opens_base_else_its_first_checkout(self):
    self.load(repo("a", [branch("x", commit=1)], [checkout("/code/a/main"), checkout("/code/a/base")]),
              repo("b", [branch("x", commit=1)], [checkout("/code/b/one"), checkout("/code/b/two")]))
    self.key("a", "ctrl-g", "esc", "b", "ctrl-g")
    self.assertEqual(self.folders(), ["/code/a/base", "/code/b/one"])

  def test_without_a_checkout_nothing_opens(self):
    self.load(repo("a", [branch("x", commit=1)]))
    self.key("a", "ctrl-g")
    self.assertEqual((self.ran, self.s.message), ([], "no checkout to open lazygit in"))

  def test_the_view_and_the_line_stay(self):
    self.load(self.one())
    self.key("a", "down", "ctrl-g")
    self.assertEqual((self.s.view, self.s.open, self.s.current()["name"]), ("tree", "/code/a", "y"))

  def test_what_arrived_meanwhile_is_taken_in_before_the_next_look(self):
    self.load(self.one())
    self.key("a")

    def aside(run):
      self.app.inbox.put((1, "sized", "/code/a", [(5 << 20, "old")]))  # of the run that the next look ends
      return run()

    self.app.aside = aside
    self.key("ctrl-g")
    self.assertEqual(self.s.repos[0]["ignored"], [(5 << 20, "old")])

  def test_git_variables_stay_behind(self):
    self.load(self.one())
    with mock.patch.dict(os.environ, GIT_DIR="/x", GIT_WORK_TREE="/x", GIT_PAGER="cat"):
      self.key("a", "ctrl-g")
    env = self.ran[0][2]
    self.assertEqual((env.get("GIT_DIR"), env.get("GIT_WORK_TREE"), env.get("GIT_PAGER")), (None, None, "cat"))

  def test_a_failure_is_told(self):
    self.load(self.one())
    self.code = 3
    self.key("a")
    self.app.handle(("key", "ctrl-g"))
    self.assertEqual(self.s.message, "lazygit exited with status 3")
    with mock.patch("subprocess.Popen", side_effect=OSError(2, "No such file or directory")):
      self.assertTrue(self.app.handle(("key", "ctrl-g")))
    self.assertEqual(self.s.message, "lazygit did not start: No such file or directory")

  def test_not_installed(self):
    self.load(self.one())
    with mock.patch.dict(os.environ, LIDLESS_LAZYGIT=""), mock.patch("shutil.which", return_value=None):
      self.key("a", "ctrl-g")
      app = App(["/code"], config.Settings(), "nerd", False)
    self.assertEqual((self.ran, self.s.message, app.s.lazygit), ([], "lazygit is not installed", None))

  def test_the_button_opens_it(self):
    self.load(self.one())
    self.key("a")
    self.app.handle(("click",) + self.where("lazygit"))
    self.assertEqual(self.folders(), ["/code/x/w"])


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

  def spawn(self, *args, rows=30, cols=100, under=(), **env):
    pid, fd = pty.fork()
    if not pid:
      signal.signal(signal.SIGINT, signal.SIG_DFL)  # a suite that runs as a background job has it ignored
      os.execve(sys.executable, [sys.executable, *under, BIN] + list(args), dict(os.environ, TERM="xterm-256color", **env))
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

  def rest(self, seconds):
    """Wait, and go on reading as a terminal does: a frame that it has not taken yet cannot have been read."""
    end = time.time() + seconds
    while time.time() < end:
      if select.select([self.fd], [], [], max(0, end - time.time()))[0]:
        self.out += os.read(self.fd, 65536).decode("utf-8", "replace")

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

  def lazygit(self):
    """A stand-in that notes where it ran, waits for a line in normal mode and changes the repo."""
    path, log = os.path.join(self.top, "lazygit"), os.path.join(self.top, "lazygit.log")
    with open(path, "w") as f:
      f.write("#!/bin/sh\npwd >'%s'\necho \"args $# dir ${GIT_DIR-none}\" >>'%s'\necho STANDIN\nread line\necho \"read $line\" >>'%s'\nrm -f new\n" % (log, log, log))
    os.chmod(path, 0o755)
    return path, log

  def test_lazygit_takes_the_terminal_and_gives_it_back(self):
    self.clone("app")
    self.write("app", "new")
    path, log = self.lazygit()
    self.spawn("--no-github", self.at, LIDLESS_LAZYGIT=path, GIT_DIR="/nowhere")
    self.read("only on this machine")
    os.write(self.fd, b"a")
    self.read("BRANCHES")
    os.write(self.fd, b"\x07q")  # what was typed ahead is not for the screen that comes back
    self.read("STANDIN")
    self.assertIn("\033[?1049l", self.out)
    os.kill(self.pid, signal.SIGINT)  # ctrl-c in normal mode reaches lidless too
    seen = len(self.out)
    os.write(self.fd, b"done\r")  # arrives as a line only when the terminal is out of raw mode
    self.assertTrue(self.read("in sync"), "it quit")
    self.assertIn("\033[?1049h", self.out[seen:])
    self.assertIn("\033[2J", self.out[seen:])  # the screen that came back is empty
    with open(log) as f:
      self.assertEqual(f.read().split("\n")[:3], [os.path.join(self.at, "app"), "args 0 dir none", "read done"])
    os.write(self.fd, b"q")
    self.assertEqual(self.status(), 0)

  def test_a_signal_while_lazygit_runs_ends_both(self):
    self.clone("app")
    self.spawn("--no-github", self.at, LIDLESS_LAZYGIT=self.lazygit()[0])
    self.read("safe")
    os.write(self.fd, b"a")
    self.read("BRANCHES")
    os.write(self.fd, b"\x07")
    self.read("STANDIN")
    os.kill(self.pid, signal.SIGTERM)
    self.assertEqual(self.status(), 143)
    self.assertNotIn("Traceback", self.out)

  def press(self, words, then="", button=0):
    """A click on the words as they stand on the screen, and what is typed right after it."""
    rows = {}
    for y, line in re.findall(r"\033\[(\d+);1H(.*?)(?=\033\[\d+;1H|\033\[\?2026l|\Z)", self.out, re.S):
      rows[int(y)] = re.sub(r"\033\[[\d;?]*[A-Za-z]|\033\].*?(\033\\|\a)", "", line)
    x, y = next((line.index(words) + 1, y) for y, line in sorted(rows.items()) if words in line)
    at = "\033[<%d;%d;%d" % (button, x, y)
    os.write(self.fd, (at + "M" + (at + "m") * (not button) + then).encode())

  def still(self, words, seconds=.4):
    """Nothing new on the screen has the words."""
    seen = len(self.out)
    end = time.time() + seconds
    while time.time() < end:
      if select.select([self.fd], [], [], .05)[0]:
        self.out += os.read(self.fd, 65536).decode("utf-8", "replace")
    self.assertNotIn(words, self.out[seen:])

  def test_the_mouse_pins_and_opens(self):
    self.clone("app")
    self.git("app", "config", "remote.origin.url", "https://github.com/acme/app.git")
    self.write("app", "new")
    self.spawn("--no-github", self.at, SSH_CONNECTION="x", LIDLESS_LAZYGIT="", PATH="/usr/bin:/bin")
    self.read("only on this machine")
    self.assertLess(self.out.index("\033[?1000h"), self.out.index("\033[?1003h"))
    self.press("app a", button=35)
    self.press("app a")
    self.still("BRANCHES")
    self.press("app a")
    self.read("BRANCHES")
    self.press("main")
    self.still("\033]52;")  # over SSH a page is a link to paste
    self.press("main")
    self.read("link copied")
    self.assertIn("\033]52;c;", self.out)
    self.press("copy path")
    self.read("copied .*app")
    os.write(self.fd, b"\033")  # the pin, the page, lidless
    self.still("only on this machine")
    os.write(self.fd, b"\033")
    self.read("(?s)copied .*only on this machine")
    os.write(self.fd, b"\033")
    self.assertEqual(self.status(), 0)

  def test_a_quick_double_tap_of_a_phone(self):
    self.clone("app")
    self.write("app", "new")
    self.spawn("--no-github", self.at, SSH_CONNECTION="x")
    self.read("only on this machine")
    self.press("app a", "\t")
    self.read("BRANCHES")
    self.press("main", "\t")
    self.read("link copied")
    os.write(self.fd, b"q")
    self.assertEqual(self.status(), 0)

  def rude(self, end):
    """Open a stand-in that takes raw mode, the other screen and the mouse, and gives none back.
    lidless runs under a shell of sorts, which says at the end whether the tty is as it was.
    Gives the file with the process id of lidless."""
    path, pid = os.path.join(self.top, "lazygit"), os.path.join(self.top, "pid")
    with open(path, "w") as f:
      f.write("#!%s\nimport os, signal, sys, tty\ntty.setraw(0)\n"
              "open(%r, 'w').write(str(os.getppid()))\n"
              "os.write(1, b'\\033[?1049h\\033[?25l\\033[?1003h\\033[?1006hSTANDIN')\n%s\n" % (sys.executable, pid, end))
    os.chmod(path, 0o755)
    shell = ("import subprocess, sys, termios\n"
             "def mode():\n"
             "  i, o, c, l = termios.tcgetattr(0)[:4]\n"
             "  return l & (termios.ICANON | termios.ECHO | termios.ISIG), o & termios.OPOST, i & termios.ICRNL\n"
             "was = mode()\n"
             "code = subprocess.call(sys.argv[1:])\n"
             "print('code', code, 'tty', 'kept' if mode() == was else 'broken')\n")
    self.clone("app")
    self.spawn("--no-github", self.at, under=("-c", shell, sys.executable), LIDLESS_LAZYGIT=path)
    self.read("safe")
    os.write(self.fd, b"a")
    self.read("BRANCHES")
    os.write(self.fd, b"\x07")
    self.read("STANDIN")
    return pid

  def left_right(self, code):
    """The shell's last line, and every mode switched off after it was last switched on."""
    self.read("code %d tty (kept|broken)" % code)
    self.assertIn("tty kept", self.out)
    for mode, on, off in (("1049", "h", "l"), ("25", "l", "h"), ("1000", "h", "l"), ("1003", "h", "l"), ("1006", "h", "l")):
      self.assertGreater(self.out.rfind("\033[?" + mode + off), self.out.rfind("\033[?" + mode + on), mode)
    self.assertNotIn("Traceback", self.out)

  def ended(self, sig, end):
    with open(self.rude(end)) as f:
      os.kill(int(f.read()), sig)
    self.left_right(128 + sig)

  def test_term_and_a_lazygit_that_just_leaves(self):
    self.ended(signal.SIGTERM, "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\nsignal.pause()")

  def test_hup_and_a_lazygit_that_is_killed(self):
    self.ended(signal.SIGHUP, "signal.pause()")

  def test_a_lazygit_that_ends_in_raw_mode(self):
    self.rude("")
    self.read("(?s)STANDIN.*BRANCHES")
    os.write(self.fd, b"q")
    self.left_right(0)



if __name__ == "__main__":
  unittest.main()
