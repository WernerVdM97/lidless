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
from lidless.app import App, run
from lidless.glyphs import TIERS

from . import ROOT
from .fake import agent, agents, branch, repo, state, swd, tree
from .world import World

ICON = "\U000F06A9"  # a Nerd Font one: private use
FACE = {"nerd": ICON, "plain": "\u03b1"}
OWN = {"nerd": "\U000F011B", "plain": "\u03b2"}


def own(faces, **k):
  return dict({"version": 1, "faces": faces}, **k)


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


def patient(case):
  """A busy machine may take longer than lidless gives swd."""
  p = mock.patch.object(deck, "LIMIT_S", 30)
  p.start()
  case.addCleanup(p.stop)


class Folder(unittest.TestCase):
  def setUp(self):
    patient(self)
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

  def test_no_answer_is_not_nobody(self):
    good = agents(agent("/nowhere"))
    silent = {"status": dict(said=good, code=1), "broken": dict(said="{"), "empty": dict(said=""), "list": dict(said="[]"),
              "no version": dict(said={"agents": []}), "no agents": dict(said={"version": 1})}
    for name, case in silent.items():
      self.use(**case)
      self.assertIsNone(deck.Deck(None).who(), name)
    self.use("", then="exec sleep 60")
    with mock.patch.object(deck, "LIMIT_S", .1):
      self.assertIsNone(deck.Deck(None).who())
    for said, want in ((agents(), []), (agents(agent("/nowhere"), version=2), []), (good, ["/nowhere"])):
      self.use(said)
      self.assertEqual([d for d, _ in deck.Deck(None).who()], want)
    for command in ("/nowhere/swd", ""):
      with mock.patch.dict(os.environ, LIDLESS_SWD=command, PATH="/nowhere"):
        self.assertEqual(deck.Deck(None).who(), [], command)

  def test_what_asks_beside_it_ends_with_lidless(self):
    pids = os.path.join(self.top, "pids")
    self.use("", then="echo $$ >>'%s'\nexec sleep 60" % pids)
    app = App(["/nowhere"], config.Settings(), "nerd", False)
    lines = lambda: self.calls(pids)
    got = []
    threads = [threading.Thread(target=lambda: got.append(app._who()), daemon=True) for _ in range(2)]
    for t in threads:
      t.start()
    until(lambda: len(lines()) == 2)
    app.hush()
    for t in threads:
      t.join(10)
    self.assertEqual(got, [None, None])
    for pid in lines():
      until(lambda: gone(int(pid)))
    self.assertIsNone(app._who())  # and none is started after that
    self.assertEqual(len(lines()), 2)
    self.assertEqual(app.askers, set())

  def test_every_way_out_ends_what_asks(self):
    for loop in (mock.Mock(return_value=0), mock.Mock(side_effect=KeyboardInterrupt)):
      app = mock.Mock()
      with mock.patch("lidless.app._loop", loop), contextlib.suppress(KeyboardInterrupt):
        run(app)
      app.hush.assert_called_once_with()

  def test_without_a_setting_it_is_swd_on_the_path(self):
    with mock.patch.dict(os.environ, LIDLESS_SWD=""), mock.patch("shutil.which", return_value="/bin/swd") as which:
      self.assertEqual((deck.command(), which.call_args[0]), ("/bin/swd", ("swd",)))

  def test_a_hanging_one_is_killed_with_what_it_started(self):
    pids = os.path.join(self.top, "pids")
    self.use(agents(agent("/nowhere")), then="sleep 60 &\necho $$ $! >'%s'\nwait" % pids)
    for limit in (1, 5, 20):  # a busy machine may not get as far as the pids in the first
      began, found = time.time(), []
      with mock.patch.object(deck, "LIMIT_S", limit):
        self.assertEqual(deck.Deck(None).ask_now(), [])
      self.assertLess(time.time() - began, limit + 20)
      if os.path.exists(pids):
        with open(pids) as f:
          found = [int(pid) for pid in f.read().split()]
      if len(found) == 2:
        break
    self.assertEqual(len(found), 2)
    for pid in found:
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
    with mock.patch.object(deck.tempfile, "TemporaryFile", lambda: File(make())), mock.patch.object(deck, "LIMIT_S", 50):
      self.assertEqual(deck.Deck(None).ask_now(), [])
    self.assertLess(time.time() - began, 40)
    self.assertGreater(sizes[0], deck.MOST)

  def test_what_it_leaves_running_does_not_hold_the_answer(self):
    pids = os.path.join(self.top, "pids")
    self.use(agents(agent("/nowhere")), then="sleep 60 &\necho $! >'%s'" % pids)
    began = time.time()
    with mock.patch.object(deck, "LIMIT_S", 30):
      self.assertEqual(len(deck.Deck(None).ask_now()), 1)
    self.assertLess(time.time() - began, 50)
    with open(pids) as f:
      os.kill(int(f.read()), 9)


class AskFaces(Folder):
  def setUp(self):
    super().setUp()

  def test_it_asks_for_the_faces_of_the_folders(self):
    log = self.use(agents(), faces=own({"/nowhere/a": OWN, "/nowhere/c": {"plain": "c"}}))
    self.assertEqual(deck.Deck(None).faces_now(["/nowhere/a", "/nowhere/b", "/nowhere/c"]), {"/nowhere/a": OWN, "/nowhere/c": {"plain": "c"}})
    self.assertEqual(self.calls(log), ["faces --json /nowhere/a /nowhere/b /nowhere/c"])

  def test_an_answer_for_what_was_not_asked_counts_for_nothing(self):
    self.use(agents(), faces=own({"/nowhere/other": OWN, "relative": OWN}))
    self.assertEqual(deck.Deck(None).faces_now(["/nowhere/a"]), {})

  def test_the_same_rule_for_a_glyph_as_for_an_agent(self):
    for glyph in ({"nerd": "ab", "plain": "\x1b"}, "X", None, [], 7):
      self.use(agents(), faces=own({"/nowhere": glyph}))
      self.assertEqual(deck.Deck(None).faces_now(["/nowhere"]), {"/nowhere": {}}, glyph)

  def test_every_failure_is_no_face_and_no_word(self):
    good = own({"/nowhere": OWN})
    cases = {"old": dict(), "status": dict(faces=good, faces_code=1), "broken": dict(faces="{"), "list": dict(faces="[]"),
             "version": dict(faces=own(good["faces"], version=2)), "no version": dict(faces={"faces": good["faces"]}),
             "no faces": dict(faces={"version": 1}), "string": dict(faces=own("/nowhere")), "faces list": dict(faces=own(["/nowhere"])),
             "endless": dict(faces=" " * (deck.MOST + 1) + json.dumps(good))}
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
      for name, case in cases.items():
        self.use(agents(), **case)
        self.assertIsNone(deck.Deck(None).faces_now(["/nowhere"]), name)
    self.assertEqual(err.getvalue(), "")


class Both(Folder):
  def setUp(self):
    super().setUp()
    self.now, self.heard, self.drawn = 100.0, [], []
    self.deck = deck.Deck(self.heard.append, lambda: self.now, self.drawn.append)
    self.addCleanup(self.deck.stop)
    self.go = os.path.join(self.top, "go")
    self.wait = "while [ ! -e '%s' ]; do sleep .01; done" % self.go

  def idle(self):
    until(lambda: not self.deck.busy)

  def test_no_repos_no_second_call(self):
    log = self.use(agents(), faces=own({}))
    self.deck.know([])
    self.assertFalse(self.deck.busy)
    self.deck.poll()
    self.idle()
    self.assertEqual((self.calls(log), self.drawn), (["ls --json"], []))

  def test_a_repo_not_asked_about_is_asked_about_at_once(self):
    log = self.use(agents(), faces=own({"/nowhere/a": OWN}))
    self.deck.poll()
    self.idle()
    self.deck.know(["/nowhere/a"])
    self.idle()
    self.assertEqual(self.calls(log), ["ls --json", "ls --json", "faces --json /nowhere/a"])
    self.assertEqual(self.drawn, [{"/nowhere/a": OWN}])
    self.deck.know(["/nowhere/a"])
    self.assertFalse(self.deck.busy)
    self.assertEqual(self.deck.poll(), 30)
    self.now += 30
    self.deck.poll()
    self.idle()
    self.assertEqual(self.calls(log)[3:], ["ls --json", "faces --json /nowhere/a"])
    self.deck.know(["/nowhere/a", "/nowhere/b"])
    self.idle()
    self.assertEqual(self.calls(log)[-1], "faces --json /nowhere/a /nowhere/b")

  def test_one_found_during_a_call_is_asked_about_as_soon_as_it_ends(self):
    log = self.use(agents(), then=self.wait, faces=own({"/nowhere/a": OWN}))
    self.deck.ask()
    until(lambda: self.calls(log))
    self.deck.know(["/nowhere/a"])
    self.assertEqual(len(self.calls(log)), 1)
    open(self.go, "w").close()
    self.idle()
    self.assertEqual(self.calls(log), ["ls --json", "ls --json", "faces --json /nowhere/a"])
    self.assertEqual((len(self.heard), self.drawn), (2, [{"/nowhere/a": OWN}]))

  def test_no_swd_or_an_old_one_is_asked_once(self):
    log = self.use(agents(agent("/nowhere")))
    self.deck.know(["/nowhere/a"])
    self.idle()
    self.deck.know(["/nowhere/a"])
    self.assertFalse(self.deck.busy)
    self.assertEqual((len(self.calls(log)), len(self.heard[0]), self.drawn), (2, 1, []))
    with mock.patch.dict(os.environ, LIDLESS_SWD="/nowhere/swd"):
      self.deck.know(["/nowhere/b"])
      self.idle()
    self.assertEqual((self.heard[1], self.drawn), ([], []))

  def test_the_answers_fail_apart(self):
    self.use(agents(), code=1, faces=own({"/nowhere/a": OWN}))
    self.deck.know(["/nowhere/a"])
    self.idle()
    self.assertEqual((self.heard, self.drawn), ([[]], [{"/nowhere/a": OWN}]))

  def test_a_hanging_second_call_holds_no_agent_back_and_ends_with_lidless(self):
    pid = os.path.join(self.top, "pid")
    log = self.use(agents(agent("/nowhere")), faces_then="echo $$ >'%s.new'\nmv '%s.new' '%s'\nexec sleep 60" % (pid, pid, pid))
    with mock.patch.object(deck, "LIMIT_S", 50):
      self.deck.know(["/nowhere/a"])
      until(lambda: os.path.exists(pid))
      self.assertEqual((len(self.heard), self.drawn), (1, []))
      self.now += 90
      self.deck.poll()
      self.deck.know(["/nowhere/b"])
      self.deck.stop()
    with open(pid) as f:
      child = int(f.read())
    until(lambda: gone(child))
    self.idle()
    self.assertEqual((len(self.calls(log)), self.drawn), (2, []))

  def test_a_second_call_over_its_time_is_no_glyph(self):
    self.use(agents(agent("/nowhere")), faces=own({"/nowhere/a": OWN}), faces_then="exec sleep 60")
    with mock.patch.object(deck, "LIMIT_S", 3):
      self.deck.know(["/nowhere/a"])
      self.idle()
    self.assertEqual((len(self.heard), self.drawn), (1, []))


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


class Own(Folder):
  """The repo's own glyph, behind that of an agent in it."""

  def setUp(self):
    super().setUp()
    os.makedirs(os.path.join(self.top, "app"))
    self.app = repo("app", path=os.path.join(self.top, "app"))

  def assign(self, faces, *said):
    deck.assign([self.app], deck.parse(json.dumps(agents(*said))), faces)
    return self.app["face"], self.app["agent"]

  def test_without_an_agent_the_repo_has_its_own(self):
    self.assertEqual(self.assign({self.app["path"]: OWN}), (OWN, False))
    self.assertEqual(self.assign({}), (None, False))

  def test_that_of_an_agent_goes_first(self):
    self.assertEqual(self.assign({self.app["path"]: OWN}, agent(self.app["path"], ICON, "\u03b1")), (FACE, True))
    self.assertEqual(self.assign({self.app["path"]: OWN}, agent(self.app["path"], "\x1b", "p")), (dict(OWN, plain="p"), True))

  def test_an_agent_without_a_face_is_there_all_the_same(self):
    a = agent(self.app["path"], "\x1b", "\x1b")
    self.assertEqual(self.assign({self.app["path"]: OWN}, a), (OWN, True))
    self.assertEqual(self.assign({}, a), (None, True))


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
    self.heard()
    for busy in (False, True):
      self.s.busy = busy
      with mock.patch.object(self.app, "start"):
        self.app.handle(("key", "ctrl-r"))
      self.heard()
    self.assertEqual(self.calls(self.log).count("ls --json"), 3)

  def test_a_glyph_stays_when_a_call_fails_and_when_the_agents_go(self):
    self.use(agents(), faces=own({"/code/a": OWN}))
    self.scan(repo("a"))
    self.heard()
    self.use(agents(), faces="what is this")
    self.app.deck.ask()
    self.heard()
    self.assertEqual(found(*self.s.repos), {"a": OWN})
    for said in ([("/code/a", FACE)], []):
      self.app.inbox.put((None, "agents", said))
      self.app.pump()
      self.assertEqual(found(*self.s.repos), {"a": FACE if said else OWN})
    self.use(agents(), faces=own({}))  # taken away in swarmdeck
    self.app.deck.ask()
    self.heard()
    self.assertEqual(found(*self.s.repos), {"a": None})

  def test_a_repo_has_its_glyph_without_an_agent_and_keeps_it_over_a_rescan(self):
    log = self.use(agents(), faces=own({"/code/a": OWN, "/code/b": FACE}))
    self.scan(repo("a"))
    self.heard()
    self.assertEqual(found(*self.s.repos), {"a": OWN})
    self.scan(repo("a"))
    self.assertFalse(self.app.deck.busy)
    self.assertEqual(found(*self.s.repos), {"a": OWN})
    self.scan(repo("a"), repo("b"))  # b is new: no 30 seconds for it
    self.assertEqual(found(*self.s.repos), {"a": OWN, "b": None})
    self.heard()
    self.assertEqual(found(*self.s.repos), {"a": OWN, "b": FACE})
    self.assertEqual(self.calls(log)[-1], "faces --json /code/a /code/b")


  def test_room_for_a_face_where_there_is_swarmdeck_and_only_from_a_scan_on(self):
    self.scan(repo("a"))
    self.assertEqual(self.s.seat, 2)
    with mock.patch.dict(os.environ, LIDLESS_SWD="/nowhere/swd"):
      self.app.pump()
      self.assertEqual(self.s.seat, 2)
      self.scan(repo("a"))
    self.assertEqual(self.s.seat, 0)

  def test_the_end_of_lidless_is_the_end_of_the_call(self):
    from lidless import act, app
    self.addCleanup(act._over.clear)  # the real end of lidless lets no git start in this process again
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

  def work(self, name="app", face=None, ci=None, busy=True):
    r = repo(name, [branch("x", commit=1)], ci=ci or {})
    r["face"], r["agent"] = face, busy and face is not None
    return r

  def draw(self, r, w, tier, view="wall"):
    s = state([r], tier)
    s.view, s.open, s.lazygit, s.seat = view, r["path"], "/bin/lazygit", 2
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

  def test_without_an_agent_it_is_muted_and_nothing_moves(self):
    for view in ("wall", "tree"):
      for tier, w in (("nerd", 148), ("plain", 50)):
        (s, here), (_, away) = (self.draw(self.work(face=FACE, busy=b), w, tier, view) for b in (True, False))
        y = ROW[view]
        x = here.text()[y].index(FACE[tier] + " app")
        self.assertEqual((here.text(), here.hits), (away.text(), away.hits), (view, tier))
        self.assertEqual((here.rows[y][x][1], here.rows[y][x][3]), ("fg", True), (view, tier))
        self.assertEqual((away.rows[y][x][1], away.rows[y][x][3]), ("fg_mute", False), (view, tier))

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


class Everywhere(unittest.TestCase):
  """The face on every form of the wall. Its columns are kept, so nothing moves as agents come and go."""
  SIZES = ((160, 45), (148, 39), (120, 30), (100, 30), (80, 24), (63, 20), (50, 39), (40, 20))

  def draw(self, rs, w, h, tier, seat=2):
    s = state(rs, tier)
    s.seat = seat
    c = views.draw(s, w, h)
    self.assertEqual(c.over, [], (w, h, tier))
    return c

  def names(self, c, *names):
    """{name: what stands in the two columns before it}"""
    out = {}
    for y, line in enumerate(c.text()):
      for name in names:
        x = line.find(name)
        if x > 1 and name not in out:
          out[name] = line[x - 2:x]
    return out

  def test_in_the_clean_panel(self):
    rs = [repo("app", [branch("x", commit=1)])] + [repo("tidy-%d" % i, behind=i) for i in range(4)]
    rs[2]["face"] = FACE
    for w, h in ((148, 39), (80, 24), (50, 39)):
      for tier in TIERS:
        got = self.names(self.draw(rs, w, h, tier), "tidy-0", "tidy-1", "tidy-2")
        self.assertEqual(got, {"tidy-0": "  ", "tidy-1": FACE[tier] + " ", "tidy-2": "  "}, (w, tier))

  def test_in_the_ledger(self):
    rs = [repo("app%02d" % i, [branch("x", commit=1)]) for i in range(40)]
    rs[1]["face"] = FACE
    for w, h in ((80, 24), (50, 39), (40, 20)):
      for tier in TIERS:
        c = self.draw(rs, w, h, tier)
        self.assertFalse([a for *_, a in c.hits if a[0] == "brick"])
        self.assertEqual(self.names(c, "app00", "app01"), {"app00": "  ", "app01": FACE[tier] + " "}, (w, tier))

  def style(self, c, mark):
    for y, line in enumerate(c.text()):
      if mark in line:
        return c.rows[y][line.index(mark)][1:4]

  def test_bright_while_an_agent_is_there_and_muted_when_none_is(self):
    for n, w, h in ((1, 148, 39), (1, 50, 39), (40, 80, 24), (40, 50, 39)):
      for tier in TIERS:
        rs = [repo("app%02d" % i, [branch("x", commit=1)]) for i in range(n)]
        rs += [repo("tidy")] if n == 1 else []
        for r in rs:
          if r["name"] in ("app00", "tidy"):
            r["face"] = FACE
        for r in rs[-1:] if n == 1 else rs[:1]:
          got = []
          for busy in (False, True):
            r["agent"] = busy
            got.append(self.draw(rs, w, h, tier))
          was, now = got
          self.assertEqual((was.text(), was.hits), (now.text(), now.hits), (n, w, tier))
          line = next(y for y, text in enumerate(now.text()) if FACE[tier] + " " + r["name"] in text)
          x = now.text()[line].index(FACE[tier] + " " + r["name"])
          self.assertEqual((was.rows[line][x][1], was.rows[line][x][3]), ("fg_mute", False), (n, w, tier))
          self.assertEqual(now.rows[line][x][1], "fg", (n, w, tier))

  def test_the_selected_and_the_hovered_clean_one_follow_the_name(self):
    for busy in (False, True):
      rs = [repo("app", [branch("x", commit=1)]), repo("tidy")]
      rs[1]["face"], rs[1]["agent"] = FACE, busy
      s = state(rs, "plain")
      s.seat, act = 2, ("repo", rs[1]["path"])
      s.hot = act
      self.assertEqual(self.style(views.draw(s, 148, 39), FACE["plain"] + " tidy")[:2], ("on_accent", "fg"), busy)
      s.hot, s.hover = ("repo", rs[0]["path"]), act
      self.assertEqual(self.style(views.draw(s, 148, 39), FACE["plain"] + " tidy")[0], "fg", busy)

  def test_nothing_moves_as_agents_come_and_go(self):
    for w, h in self.SIZES:
      for tier in TIERS:
        for n in (1, 8, 15, 40):
          for long in ("", "-with-a-name-that-is-long"):
            rs = [repo("r%d%s" % (i, long), [branch("x", commit=1)] if i % 4 else None, ci={"passed": 12} if i % 3 else {}) for i in range(n + 1)]
            was = self.draw(rs, w, h, tier)
            for r in rs:
              r["face"] = FACE
            now = self.draw(rs, w, h, tier)
            self.assertIn(FACE[tier], "\n".join(now.text()), (w, h, tier, n))
            self.assertEqual([x for x in now.hits], [x for x in was.hits], (w, h, tier, n))
            for a, b in zip(was.rows, now.rows):
              for old, new in zip(a, b):
                if new[0] != FACE[tier] and old != new:
                  self.assertEqual(new[0], " ", (w, h, tier, n))  # beside the face
            for r in rs:
              r["face"] = None

  def test_without_swarmdeck_no_column_is_kept(self):
    c = self.draw([repo("app", [branch("x", commit=1)]), repo("tidy")], 100, 36, "nerd", 0)
    self.assertIn("\u256d\u2500 app a \u2500", c.text()[4])
    self.assertTrue(any(line.startswith("\u2502 tidy b") for line in c.text()))


if __name__ == "__main__":
  unittest.main()
