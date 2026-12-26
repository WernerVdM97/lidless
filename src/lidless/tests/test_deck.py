import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from lidless import cli, config, deck, views
from lidless.app import App
from lidless.glyphs import TIERS

from . import ROOT
from .fake import agent, agents, branch, repo, state, swd, tree
from .world import World

ICON = "\U000F06A9"  # a Nerd Font one: private use
FACE = {"nerd": ICON, "plain": "\u03b1"}


def until(done, seconds=10):
  end = time.time() + seconds
  while not done():
    if time.time() > end:
      raise AssertionError("never happened")
    time.sleep(.005)


def gone(pid):
  try:
    os.kill(pid, 0)
  except ProcessLookupError:
    return True
  return False


def dead():
  """The pid of a process that has ended."""
  p = subprocess.Popen([sys.executable, "-c", ""])
  p.wait()
  return p.pid


class Folder(unittest.TestCase):
  def setUp(self):
    self.top = os.path.realpath(tempfile.mkdtemp(dir=ROOT))
    self.addCleanup(shutil.rmtree, self.top, True)

  def use(self, *args, **k):
    command, log = swd(self.top, *args, **k)
    p = mock.patch.dict(os.environ, LIDLESS_SWD=command)
    p.start()
    self.addCleanup(p.stop)
    return log

  def calls(self, log):
    if not os.path.exists(log):
      return []
    with open(log) as f:
      return f.read().splitlines()


class Parse(unittest.TestCase):
  def parse(self, said):
    return deck.parse(json.dumps(said))

  def test_folder_and_face_in_the_order_of_the_list(self):
    got = self.parse(agents(agent("/nowhere/b", nerd=ICON), agent("/nowhere/a", "Y", "y")))
    self.assertEqual(got, [("/nowhere/b", FACE), ("/nowhere/a", {"nerd": "Y", "plain": "y"})])

  def test_only_one_printable_character_of_one_cell_is_a_face(self):
    bad = ("", "ab", " ", "\x1b", "\x1b[31mX", "\n", "\x07", "\x9b", "\u202e", "\u200b", "\u0301", "\u4e16", "\U0001F600",
           "\ud800", "\u00a0", 7, None, ["X"])
    for g in bad:
      self.assertEqual(self.parse(agents(agent("/nowhere", g, g))), [("/nowhere", {})], repr(g))
    self.assertEqual(self.parse(agents(agent("/nowhere", "\x1b", "p"))), [("/nowhere", {"plain": "p"})])
    for glyph in ({}, None, "X", []):
      self.assertEqual(self.parse(agents(dict(agent("/nowhere"), glyph=glyph))), [("/nowhere", {})], glyph)

  def test_an_agent_that_is_not_as_promised_is_passed_over(self):
    good = agent("/nowhere/good")
    odd = [None, "x", [], {}, agent("relative"), agent(7), agent("/no\0where"), agent("/\ud800")]
    odd += [agent("/nowhere", pid=p) for p in (0, -1, "1", 1.5, True, 10 ** 30, dead())]
    self.assertEqual([cwd for cwd, _ in self.parse(agents(*odd, good))], ["/nowhere/good"])

  def test_an_agent_without_a_pid_may_well_be_alive(self):
    for a in (dict(agent("/nowhere"), pid=None), {k: v for k, v in agent("/nowhere").items() if k != "pid"}):
      self.assertEqual(len(self.parse(agents(a))), 1)

  def test_a_process_of_another_user_is_alive(self):
    with mock.patch("os.kill", side_effect=PermissionError):
      self.assertEqual(len(self.parse(agents(agent("/nowhere", pid=1)))), 1)


class Ask(Folder):
  def test_it_asks_for_the_list_as_json(self):
    log = self.use(agents(agent("/nowhere", nerd=ICON)))
    self.assertEqual(deck.Deck(None).ask_now(), [("/nowhere", FACE)])
    self.assertEqual(self.calls(log), ["ls --json"])

  def test_every_failure_is_no_face_and_no_word(self):
    good = agents(agent("/nowhere"))
    cases = {"status": dict(said=good, code=1), "broken": dict(said="{"), "empty": dict(said=""), "list": dict(said="[]"),
             "version": dict(said=agents(agent("/nowhere"), version=2)), "no version": dict(said={"agents": []}),
             "no agents": dict(said={"version": 1}), "agents": dict(said=agents(agents=7)), "deep": dict(said="[" * 100000),
             "endless": dict(said=" " * (deck.MOST + 1) + json.dumps(good)), "noise": dict(said="\x1b[2J")}
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
      for name, case in cases.items():
        self.use(**case)
        self.assertEqual(deck.Deck(None).ask_now(), [], name)
      for command in ("/nowhere/swd", self.top, __file__):
        with mock.patch.dict(os.environ, LIDLESS_SWD=command):
          self.assertEqual(deck.Deck(None).ask_now(), [], command)
      with mock.patch.dict(os.environ, LIDLESS_SWD=""), mock.patch("shutil.which", return_value=None):
        self.assertEqual(deck.Deck(None).ask_now(), [])
    self.assertEqual(err.getvalue(), "")

  def test_without_a_setting_it_is_swd_on_the_path(self):
    with mock.patch.dict(os.environ, LIDLESS_SWD=""), mock.patch("shutil.which", return_value="/bin/swd") as which:
      self.assertEqual((deck.command(), which.call_args[0]), ("/bin/swd", ("swd",)))

  def test_a_hanging_one_is_killed_with_what_it_started(self):
    pids = os.path.join(self.top, "pids")
    self.use(agents(agent("/nowhere")), then="sleep 60 &\necho $$ $! >'%s'\nwait" % pids)
    with mock.patch.object(deck, "LIMIT_S", 1):
      began = time.time()
      self.assertEqual(deck.Deck(None).ask_now(), [])
    self.assertLess(time.time() - began, 10)
    with open(pids) as f:
      for pid in map(int, f.read().split()):
        until(lambda: gone(pid))

  def test_an_endless_answer_is_cut_off_early(self):
    sizes = []

    class File:
      def __init__(self, f): self.f = f
      def __enter__(self): return self
      def __exit__(self, *_):
        sizes.append(os.fstat(self.f.fileno()).st_size)
        self.f.close()
      def __getattr__(self, name): return getattr(self.f, name)

    self.use("", then="exec yes")
    make, began = tempfile.TemporaryFile, time.time()
    with mock.patch.object(deck.tempfile, "TemporaryFile", lambda: File(make())), mock.patch.object(deck, "LIMIT_S", 5):
      self.assertEqual(deck.Deck(None).ask_now(), [])
    self.assertLess(time.time() - began, 4)
    self.assertGreater(sizes[0], deck.MOST)

  def test_what_it_leaves_running_does_not_hold_the_answer(self):
    pids = os.path.join(self.top, "pids")
    self.use(agents(agent("/nowhere")), then="sleep 60 &\necho $! >'%s'" % pids)
    began = time.time()
    self.assertEqual(len(deck.Deck(None).ask_now()), 1)
    self.assertLess(time.time() - began, 10)
    with open(pids) as f:
      os.kill(int(f.read()), 9)


class Schedule(Folder):
  def setUp(self):
    super().setUp()
    self.now, self.heard = 100.0, []
    self.deck = deck.Deck(self.heard.append, lambda: self.now)
    self.addCleanup(self.deck.stop)

  def answered(self, n):
    until(lambda: len(self.heard) == n and not self.deck.busy)

  def test_at_the_start_and_every_thirty_seconds(self):
    log = self.use(agents())
    self.assertEqual(self.deck.poll(), 30)
    self.answered(1)
    self.now += 29
    self.assertEqual(self.deck.poll(), 1)
    self.assertFalse(self.deck.busy)
    self.now += 1
    self.assertEqual(self.deck.poll(), 30)
    self.answered(2)
    self.assertEqual(len(self.calls(log)), 2)

  def test_a_hanging_call_does_not_pile_up_and_ends_with_lidless(self):
    pid = os.path.join(self.top, "pid")
    log = self.use("", then="echo $$ >'%s.new'\nmv '%s.new' '%s'\nexec sleep 60" % (pid, pid, pid))
    began = time.time()
    self.deck.poll()
    until(lambda: os.path.exists(pid))
    self.assertLess(time.time() - began, deck.LIMIT_S)
    self.now += 90
    self.deck.poll()
    self.deck.ask()
    self.deck.stop()
    with open(pid) as f:
      child = int(f.read())
    until(lambda: gone(child))
    until(lambda: not self.deck.busy)
    self.assertEqual((len(self.calls(log)), self.heard), (1, []))
    self.deck.ask()
    self.assertFalse(self.deck.busy)


  def test_one_call_at_a_time(self):
    go = os.path.join(self.top, "go")
    log = self.use(agents(), then="while [ ! -e '%s' ]; do sleep .01; done" % go)
    self.deck.ask()
    until(lambda: self.calls(log))
    for _ in range(3):
      self.deck.ask()
    open(go, "w").close()
    self.answered(1)
    self.assertEqual(len(self.calls(log)), 1)

  def test_quitting_while_it_is_being_started_leaves_nothing_behind(self):
    self.use("", then="exec sleep 60")
    start, starting, children = subprocess.Popen, threading.Event(), []

    def slow(*a, **k):
      children.append(start(*a, **k))
      starting.set()
      time.sleep(.2)  # stop() comes in here
      return children[0]

    with mock.patch.object(deck.subprocess, "Popen", slow):
      self.deck.ask()
      starting.wait(10)
      self.deck.stop()
      # lidless is gone from here on, and its threads with it
      self.assertIs(self.deck.child, children[0])
    until(lambda: gone(children[0].pid))
    until(lambda: not self.deck.busy)


def found(*rs):
  return {r["name"]: r["face"] for r in rs}


class Assign(Folder):
  def setUp(self):
    super().setUp()
    for d in ("app/src", "app/lib/sub", "app-wt/x", "other", "apple"):
      os.makedirs(os.path.join(self.top, d))
    self.app = self.repo("app", trees=[tree("app-wt", path=self.at("app-wt"))])
    self.sub = self.repo("app/lib")
    self.other = self.repo("other")

  def at(self, d):
    return os.path.join(self.top, d)

  def repo(self, d, **k):
    return repo(d, path=self.at(d), **k)

  def assign(self, *said):
    rs = (self.app, self.sub, self.other)
    deck.assign(rs, deck.parse(json.dumps(agents(*said))))
    return {r["name"]: r["face"]["plain"] for r in rs if r["face"]}

  def test_the_deepest_checkout_a_folder_lies_in(self):
    self.assertEqual(self.assign(agent(self.at("app/src"))), {"app": "\u03b1"})
    self.assertEqual(self.assign(agent(self.at("app/lib/sub"))), {"lib": "\u03b1"})
    self.assertEqual(self.assign(agent(self.at("app"))), {"app": "\u03b1"})
    self.assertEqual(self.assign(agent(self.at("app-wt/x"))), {"app": "\u03b1"})
    self.assertEqual(self.assign(agent(self.at("apple")), agent(self.top), agent("/")), {})

  def test_never_by_name(self):
    self.assertEqual(self.assign(agent("/nowhere/app")), {})

  def test_links_are_resolved_on_both_sides(self):
    os.symlink(self.at("app/src"), self.at("in"))
    self.assertEqual(self.assign(agent(self.at("in"))), {"app": "\u03b1"})
    os.symlink(self.at("other"), self.at("door"))
    self.other["path"] = self.at("door")
    self.assertEqual(self.assign(agent(self.at("other"))), {"other": "\u03b1"})

  def test_the_first_of_the_list_and_one_each(self):
    said = [agent(self.at("app-wt"), plain="1"), agent(self.at("other"), plain="2"), agent(self.at("app"), plain="3")]
    self.assertEqual(self.assign(*said), {"app": "1", "other": "2"})
    self.assertEqual(self.assign(*said[::-1]), {"app": "3", "other": "2"})

  def test_one_without_a_face_leaves_the_place_to_the_next(self):
    self.assertEqual(self.assign(agent(self.at("app"), "\x1b", "\x1b"), agent(self.at("app"))), {"app": "\u03b1"})

  def test_a_repo_where_a_lost_worktree_of_another_was(self):
    self.other["trees"].append(tree("app", path=self.at("app")))
    self.assertEqual(self.assign(agent(self.at("app"))), {"app": "\u03b1"})

  def test_a_folder_by_another_name_of_the_same_place(self):
    if not os.path.exists(self.at("APP")):
      self.skipTest("this file system tells app from APP")
    self.app["path"] = self.at("APP")
    self.assertEqual(self.assign(agent(self.at("app/src"))), {"app": "\u03b1"})

  def test_a_folder_that_is_gone_counts_for_the_one_around_it(self):
    self.assertEqual(self.assign(agent(self.at("app/gone/deep"))), {"app": "\u03b1"})
    shutil.rmtree(self.at("app-wt"))
    self.assertEqual(self.assign(agent(self.at("app-wt/x"))), {"app": "\u03b1"})

  def test_one_that_has_ended_counts_for_nothing(self):
    self.assertEqual(self.assign(agent(self.at("app"), plain="1", pid=dead()), agent(self.at("app"), plain="2")), {"app": "2"})

  def test_a_face_goes_with_its_agent(self):
    self.assign(agent(self.at("app")))
    self.assertEqual(self.assign(), {})


class InTheApp(Folder):
  def setUp(self):
    super().setUp()
    self.app = App(["/code"], config.Settings(), "nerd", False)
    self.s, self.app.run_id = self.app.s, 1
    self.addCleanup(self.app.deck.stop)
    self.log = self.use(agents(agent("/code/a", nerd=ICON)))

  def scan(self, *rs):
    for r in rs:
      self.app.inbox.put((self.app.run_id, "scanned", r))
    self.app.inbox.put((self.app.run_id, "done"))
    self.app.pump()

  def heard(self):
    until(lambda: not self.app.deck.busy)
    self.app.pump()

  def test_waiting_for_the_screen_asks_and_the_answer_names_the_repo(self):
    self.scan(repo("a"), repo("b"))
    self.assertLessEqual(self.app.patience(), 30)
    self.heard()
    self.assertEqual(found(*self.s.repos), {"a": FACE, "b": None})

  def test_an_answer_before_the_scan_or_during_the_next_one_still_counts(self):
    self.app.patience()
    until(lambda: not self.app.deck.busy)
    self.app.run_id += 1  # a new look began
    self.app.pump()
    self.scan(repo("a"))
    self.assertEqual(found(*self.s.repos), {"a": FACE})
    self.scan(repo("a"))
    self.assertEqual(found(*self.s.repos), {"a": FACE})

  def test_ctrl_r_asks_again_also_while_scanning(self):
    self.scan(repo("a"))
    for busy in (False, True):
      self.s.busy = busy
      with mock.patch.object(self.app, "start"):
        self.app.handle(("key", "ctrl-r"))
      self.heard()
    self.assertEqual(len(self.calls(self.log)), 2)


  def test_the_end_of_lidless_is_the_end_of_the_call(self):
    from lidless import app
    for ended in (None, KeyboardInterrupt, OSError(5, "gone")):
      with mock.patch.object(app, "_loop", side_effect=ended), mock.patch.object(self.app.deck, "stop") as stop, contextlib.suppress(KeyboardInterrupt):
        app.run(self.app)
      stop.assert_called_once_with()


class NotAsked(World):
  def test_check_and_ls_leave_swd_alone(self):
    command, log = swd(self.top, agents())
    self.clone("app")
    with mock.patch.dict(os.environ, LIDLESS_SWD=command), contextlib.redirect_stdout(io.StringIO()):
      for args in (["check", "--no-github", self.at], ["ls", "--no-github", "--all", self.at], ["ls", "--no-github", "--json", self.at]):
        cli.main(args)
    self.assertFalse(os.path.exists(log))


ROW = {"wall": 4, "tree": 0}  # of the title of the first tile, and of the top of a page


class Title(unittest.TestCase):
  """The face before the name on a tile and on a repo's page."""

  def work(self, name="app", face=None, ci=None):
    r = repo(name, [branch("x", commit=1)], ci=ci or {})
    r["face"] = face
    return r

  def draw(self, r, w, tier, view="wall"):
    s = state([r], tier)
    s.view, s.open, s.lazygit = view, r["path"], "/bin/lazygit"
    s.list()
    c = views.draw(s, w, 39)
    self.assertEqual(c.over, [], (tier, w, view))
    return s, c

  def test_before_the_name_in_its_colour_by_tier(self):
    for view in ("wall", "tree"):
      for tier, w in (("nerd", 148), ("plain", 50)):
        _, c = self.draw(self.work(face=FACE), w, tier, view)
        y = ROW[view]
        x = c.text()[y].index(FACE[tier] + " app")
        self.assertEqual(c.rows[y][x][1:4], c.rows[y][x + 2][1:4], (view, tier))
        self.assertNotIn(FACE["plain" if tier == "nerd" else "nerd"], "\n".join(c.text()))

  def test_without_an_agent_or_a_face_for_the_tier_nothing_moves(self):
    for view in ("wall", "tree"):
      for tier in TIERS:
        was = self.draw(self.work(), 50, tier, view)[1].rows
        for face in ({}, {"plain" if tier == "nerd" else "nerd": "z"}):
          self.assertEqual(self.draw(self.work(face=face), 50, tier, view)[1].rows, was)

  def test_it_takes_its_room_from_the_name_only(self):
    """Every length of name: the letter stays, and whatever count there was."""
    for view in ("wall", "tree"):
      for w, tier in ((40, "plain"), (50, "plain"), (63, "nerd"), (148, "nerd")):
        # short names, and those about as long as the row holds
        for n, prs in ((n, prs) for n in (1, 8, *range(max(9, w - 36), w - 1)) for prs in (0, 3, 120)):
          r = lambda face: dict(self.work("a" * n, face, {"passed": 12}), prs=prs)
          (s, was), (_, now) = (self.draw(r(f), w, tier, view) for f in (None, FACE))
          before, after = was.text()[ROW[view]], now.text()[ROW[view]]
          self.assertIn(FACE[tier] + " a", after, (view, w, n))
          count = s.g["ok"] + "12"
          if count in before:
            self.assertIn(count, after, (view, w, n, prs, before, after))
          self.assertIn(s.g["ok"], after, (view, w, n))
          if prs and view == "tree":
            self.assertIn(str(prs), after, (w, n))
          if view == "wall":
            self.assertIn(" a ", after[after.index("a"):], (w, n))


if __name__ == "__main__":
  unittest.main()
