"""Fetch all from the dashboard: the question, the work, the results. Remotes are folders on this disk."""
import os
import signal
import threading
import time
import unittest
from unittest import mock

from lidless import act, popup, remotes, report, views
from lidless.app import UNREAD, App

from . import test_app
from .fake import branch, repo, state
from .test_app import Later
from .world import World, sh

A, B = "1" * 40, "2" * 40


def answer(path, ok=True, error="", left_out="", skipped=(), **k):
  x = dict(act._result({"name": "origin", "url": "u"}, error), ok=ok, **k)
  return {"path": path, "ok": ok, "left_out": left_out, "skipped": list(skipped), "remotes": [] if left_out else [x]}


def plan(left_out="", kind="other", skipped=()):
  return {"left_out": left_out, "kind": kind, "skipped": list(skipped), "remotes": [] if left_out else [1]}


class Case(test_app.Case):
  """The dashboard with the threads of the test and an act.py that writes down what it was asked."""

  def setUp(self):
    super().setUp()
    self.later, self.asked = Later(), []
    self.fetch = lambda rs, tell, job: [tell(answer(r["path"])) for r in rs]
    self.log = os.path.join(os.environ["XDG_STATE_HOME"], self.id())
    for p in (mock.patch("lidless.app.threading", self.later), mock.patch.object(act, "plans", lambda rs: [(r, self.plans.get(r["name"], plan())) for r in rs]),
              mock.patch.object(act, "fetch_all", lambda rs, tell, job: (self.asked.append([r["name"] for r in rs]), self.fetch(rs, tell, job))),
              mock.patch.object(act, "yours", lambda r, tips: [t for t in tips if t[1] == A]), mock.patch.object(remotes, "keep"),
              mock.patch.dict(os.environ, XDG_STATE_HOME=self.log)):
      p.start()
      self.addCleanup(p.stop)
    self.plans, self.scans = {}, []
    self.app.start = lambda fresh=False: self.scans.append(fresh)
    self.load(repo("a", [branch("x", commit=1)]), repo("b"), repo("c"))

  def run_it(self, name):
    self.later.waiting.pop(name)()
    self.app.pump()

  def ask(self):
    self.key("ctrl-f")
    self.run_it("_plan")
    return self.said()

  def said(self, w=100, h=36):
    return " ".join("\n".join(self.app.draw(w, h).text()).replace("\u2503", " ").split())

  def click(self, *act):
    x, y = self.where(*act)
    return self.app.handle(("click", x, y))

  def yes(self):
    """A y once the question has been there long enough to be read."""
    self.app.draw(100, 36)
    self.app.boxed -= UNREAD
    self.app.handle(("key", "y"))
    self.app.draw(100, 36)


class Question(Case):
  def test_from_every_view_and_by_the_button(self):
    for before in ((), ("a",), ("?",)):
      self.key(*before)
      view = self.s.view
      self.assertIn("Fetch all 3 repos?", self.ask())
      self.key("n")
      self.assertEqual((self.s.view, self.s.box), (view, None))
      self.s.view = "wall"
    self.click("fetch-all")
    self.assertIsInstance(self.s.box, popup.Ask)
    self.assertEqual(self.asked, [])

  def test_only_a_yes_fetches(self):
    for event in (("key", "n"), ("key", "esc"), ("key", "q"), ("key", "enter"), ("click", 0, 0)):
      self.ask()
      self.assertTrue(self.app.handle(event))
      self.assertEqual((self.s.box, self.later.waiting), (None, {}), event)
    self.ask()
    for event in (("key", "x"), ("key", "ctrl-g"), ("wheel", 1), ("hover", 3, 6)):
      self.assertTrue(self.app.handle(event))
      self.assertIsInstance(self.s.box, popup.Ask, event)
    self.yes()
    self.assertEqual((list(self.later.waiting), self.asked), (["_fetching"], []))

  def test_no_yes_while_the_plan_is_made(self):
    self.key("ctrl-f", "y")
    self.assertNotIn(("yes",), [hit[-1] for hit in self.app.draw(100, 36).hits])  # its place is there, and deaf
    self.assertEqual(list(self.later.waiting), ["_plan"])
    self.app.handle(("key", "n"))
    self.run_it("_plan")
    self.assertIsNone(self.s.box)  # the answer to a question that is gone opens nothing

  def test_no_yes_before_it_can_be_read(self):
    for ev in (("key", "y"), None):
      self.ask()
      self.app.handle(ev or ("click",) + self.where("yes"))
      self.assertIsInstance(self.s.box, popup.Ask)
      self.assertEqual(self.later.waiting, {})
      self.assertIn("too early: click again" if not ev else "let go of y first", self.said())
      self.key("n")

  def test_a_yes_before_it_was_drawn_is_none(self):
    self.app.handle(("key", "ctrl-f"))
    self.run_it("_plan")
    self.app.handle(("key", "y"))
    self.assertIsInstance(self.s.box, popup.Ask)

  def inside(self):
    """What the box says, without the wall behind it."""
    x0, y0, x1, y1 = self.s.box.box
    return " ".join(" ".join("".join(cell[0] for cell in row[x0 + 1:x1 - 1]) for row in self.app.draw(100, 36).rows[y0 + 1:y1 - 1]).split())

  def test_the_number_and_what_is_left_out(self):
    self.load(*[repo(n) for n in "abcdef"])
    self.plans = {"b": plan("it is a submodule", "submodule"), "c": plan("it is a submodule", "submodule"), "d": plan("no", "mirror"),
                  "e": plan(skipped=[("backup", "is set to be skipped (skipFetchAll)")])}
    said = self.ask()
    self.assertIn("Fetch all 3 repos?", said)
    self.assertIn("3 left out: 2 submodules, 1 mirror", said)
    self.assertIn("backup of e is set to be skipped", said)
    self.assertIn("Your branches and files stay as they are.", self.inside())
    self.assertIn("--force-with-lease no longer protects", said)
    self.yes()
    self.run_it("_fetching")
    self.assertEqual(sorted(self.asked[0]), ["a", "e", "f"])

  def test_nothing_to_ask(self):
    self.plans = {n: plan("it has no remote", "no remote") for n in "abc"}
    said = self.ask()
    self.assertIn("nothing to fetch", said)
    self.assertIn("b: it has no remote", said)
    self.key("y")
    self.assertEqual(self.asked, [])

  def test_a_plan_that_breaks(self):
    with mock.patch.object(act, "plans", side_effect=ValueError("odd")):
      self.assertIn("nothing was fetched", self.ask())

  def test_ctrl_c_quits_from_every_box(self):
    self.ask()
    self.assertFalse(self.app.handle(("key", "ctrl-c")))
    self.yes()
    self.assertFalse(self.app.handle(("key", "ctrl-c")))
    self.run_it("_fetching")
    self.assertFalse(self.app.handle(("key", "ctrl-c")))
    self.assertFalse(self.app.handle(("eof",)))

  def test_the_pin_and_the_hover_hold(self):
    self.click("repo", "/code/b")
    pin = self.s.pin
    self.ask()
    self.app.handle(("hover", 3, 6))
    self.app.handle(("key", "n"))
    self.assertEqual((self.s.pin, self.s.shows(), self.s.pointed), (pin, pin, None))

  def twice(self, *act):
    """A double click there, the second half after the next frame."""
    at = self.where(*act)
    for _ in range(2):
      self.assertTrue(self.app.handle(("click",) + at))
      self.said()
    return at

  @mock.patch("lidless.app.TWICE", 20)  # however slow the machine
  def test_a_double_click_answers_once(self):
    self.twice("fetch-all")
    self.assertIsInstance(self.s.box, popup.Ask)
    self.app._turned = None
    self.key("n")
    self.ask()
    pin = self.s.pin
    with mock.patch.object(self.app, "_click") as click:
      at = self.twice("no")
      self.assertEqual((self.s.box, self.s.pin, click.called), (None, pin, False))
      with mock.patch.object(self.app.frame, "at", lambda y, x: ("repo", "/code/b")):
        self.app._turned = self.app._turned[0], self.app._turned[1] - 21
        self.app.handle(("click",) + at)  # later it is a click
      self.assertTrue(click.called)

  @mock.patch("lidless.app.TWICE", 20)  # however slow the machine
  def test_nor_does_one_on_yes_stop_it(self):
    self.ask()
    x, y = self.where("yes")
    self.app.boxed -= UNREAD
    self.app.handle(("click", x, y))
    self.said()
    with mock.patch.object(self.app.frame, "at", lambda *at: ("stop",)):
      self.app.handle(("click", x, y))
      self.assertFalse(self.s.box.stopping)
      self.app.handle(("click", x + 1, y))
      self.assertTrue(self.s.box.stopping)

  def test_a_double_tap_answers_once(self):
    self.ask()
    hot = self.s.hot
    self.click("no")
    self.app.handle(("key", "tab"))
    self.assertEqual((self.s.box, self.s.hot), (None, hot))


class Work(Case):
  def begin(self):
    self.ask()
    self.yes()
    self.app.draw(100, 36)

  def test_the_ring_only_while_it_is_shown(self):
    self.assertGreater(self.app.patience(), 1)
    self.begin()
    self.assertEqual(self.app.patience(), .1)
    self.run_it("_fetching")
    self.app.draw(100, 36)  # the sign goes with the frame that has the answer
    self.assertGreater(self.app.patience(), 1)

  def test_what_runs_and_how_far(self):
    self.begin()
    self.app.job.now["/code/b"] = 1
    self.app._post(None, "told", report.Told(self.s.repo_at("/code/a"), answer("/code/a", False, "no such host")))
    self.app.pump()
    said = self.said()
    for words in ("1/3", "1 failed", " b ", "esc stops after the running ones"):
      self.assertIn(words, said)

  def test_a_scan_and_its_answers_go_on_behind_it(self):
    self.begin()
    box = self.s.box
    self.load(repo("a", [branch("x", commit=7)]), repo("b"))
    self.assertIs(self.s.box, box)
    self.assertEqual(self.s.repos[0]["commit"], 7)

  @mock.patch("lidless.app.TWICE", 20)  # however slow the machine
  def test_escape_drops_what_waits_then_ends_what_runs(self):
    for stop in (("key", "esc"), ("key", "q"), "tap"):
      self.begin()
      ended = []
      self.app.job.end = lambda: ended.append(1)
      do = lambda: self.click("stop") if stop == "tap" else self.app.handle(stop)
      do()
      self.assertEqual((self.app.job.stop.is_set(), ended), (True, []))
      if stop == "tap":
        do()  # the same tap, twice
        self.assertNotIn("end", self.later.waiting)
        self.app.stopped -= 20
      with mock.patch.object(self.later, "Thread", lambda target, daemon, args=(): mock.Mock(start=target)):
        do()
      self.assertEqual(ended, [1])
      self.run_it("_fetching")
      self.app.boxed = 1e-9
      self.key("x")

  def test_other_keys_do_nothing(self):
    self.begin()
    for k in ("a", "y", "ctrl-f", "ctrl-r", "ctrl-g", "?", "enter", "tab"):
      self.assertTrue(self.app.handle(("key", k)))
    self.assertTrue(self.app.handle(("click", 0, 0)))
    self.assertIsInstance(self.s.box, popup.Busy)
    self.assertEqual((self.s.view, list(self.later.waiting), self.scans), ("wall", ["_fetching"], []))

  def test_the_log_gets_a_moment_at_the_end(self):
    self.app.worker = threading.Thread(target=time.sleep, args=(.2,), daemon=True)
    self.app.worker.start()
    with mock.patch.object(act, "end"):
      self.app.end()
    self.assertFalse(self.app.worker.is_alive())

  def test_one_scan_at_the_end(self):
    self.begin()
    self.run_it("_fetching")
    self.assertEqual(self.scans, [True])  # GitHub too, however new its last answer is

  def test_a_fetch_that_breaks_ends_all_the_same(self):
    def fetch(rs, tell, job):
      raise ValueError("odd")
    self.fetch = fetch
    self.begin()
    self.run_it("_fetching")
    self.assertIn("ValueError: odd", self.said())


class Results(Case):
  def results(self, *answers):
    self.fetch = lambda rs, tell, job: [tell(a) for a in answers]
    self.ask()
    self.yes()
    self.run_it("_fetching")
    return self.said()

  def test_what_was_lost_first_then_what_failed(self):
    gone = [("refs/remotes/origin/feature/x", A), ("refs/remotes/origin/t1", B), ("refs/remotes/origin/t2", B)]
    moved = [("refs/remotes/origin/y", A)]
    said = self.results(answer("/code/a", gone=gone, moved=moved, lost=gone + moved), answer("/code/b", False, "no such host"), answer("/code/c"))
    want = ("2 fetched, 1 not", "a: origin/feature/x is gone, its last commit was 1111111111", "a: origin/y has moved, its old commit was 1111111111",
            "and 2 branches of others", "fetch.log", "b: origin: no such host")
    self.assertEqual([said.index(w) for w in want], sorted(said.index(w) for w in want))
    with open(report.log_path()) as f:
      log = f.read()
    for words in ("a: origin/feature/x is gone, its last commit was " + A, "a: origin/t1 is gone, its last commit was %s (not yours)" % B, "b: origin: no such host", "c: origin fetched"):
      self.assertIn(words, log)
    self.assertEqual(os.stat(report.log_path()).st_mode & 0o777, 0o600)

  def test_all_is_well(self):
    said = self.results(*[answer("/code/" + n) for n in "abc"])
    self.assertIn("3 fetched ", said)
    self.assertNotIn("not", said.split("3 fetched")[1][:20])

  def test_lines_that_do_not_fit_are_in_the_log(self):
    lost = [("refs/remotes/origin/b%02d" % n, A) for n in range(60)]
    self.assertRegex(self.results(answer("/code/a", gone=lost, lost=lost)), r"\+\d+ more in .*fetch\.log|\+\d+ more in ")

  def test_stopped_ones_are_one_line(self):
    said = self.results(answer("/code/a"), *[answer("/code/" + n, False, act.LATE) for n in "bc"])
    self.assertIn("1 fetched, 2 not", said)
    self.assertIn("2 repos stopped before they were asked", said)

  def test_no_place_for_the_log_is_said(self):
    with open(self.log, "w"):
      pass
    self.assertIn("could not be written", self.results(answer("/code/a")))

  def test_a_key_closes_it_but_not_the_one_that_was_on_its_way(self):
    self.results(answer("/code/a"))
    self.key("esc")
    self.assertIsInstance(self.s.box, popup.Done)
    self.app.boxed -= UNREAD
    self.assertTrue(self.app.handle(("key", "q")))
    self.assertIsNone(self.s.box)
    self.assertEqual(self.s.view, "wall")

  def test_the_next_question_closes_it(self):
    self.results(answer("/code/a"))
    self.app.boxed -= UNREAD
    self.app.handle(("key", "ctrl-f"))
    self.assertIsInstance(self.s.box, popup.Ask)


class Log(unittest.TestCase):
  def test_the_last_200_kb(self):
    with mock.patch.dict(os.environ, XDG_STATE_HOME=os.path.join(os.environ["XDG_STATE_HOME"], "long")):
      for n in range(30):
        self.assertTrue(report.log(["%d %s" % (n, "x" * 9990)]))
      with open(report.log_path()) as f:
        lines = f.read().split("\n")
      self.assertLessEqual(os.path.getsize(report.log_path()), report.ROOM)
      self.assertEqual(os.stat(report.log_path()).st_mode & 0o777, 0o600)
    self.assertIn(" 29 x", lines[-2][:40])
    self.assertRegex(lines[0], r"^\d{4}-\d\d-\d\d ")
    self.assertGreater(len(lines), 15)


class Button(unittest.TestCase):
  def test_on_the_wall_at_every_width(self):
    s = state([repo("a", [branch("x", commit=1234, edit=99)], stashes=9), repo("b", [branch("y", clear=True, other=3)])])
    for w in (148, 63, 62, 50):
      c = views.draw(s, w, 39)
      self.assertEqual(c.over, [], w)
      y, x0, x1, _ = next(h for h in c.hits if h[3] == ("fetch-all",))
      self.assertEqual((y, x0, x1), (2, w - 12, w - 1) if w >= 63 else (1, 1, 12))
      self.assertEqual([part.split() for part in c.text()[y].split("fetch all")[1:]], [[s.g["broom"], "1", "to", "clear"] if w == 50 else []])
      self.assertEqual("\n".join(c.text()).count("1 to clear"), 1)  # what clears is in reach at every width
      self.assertIn("1234", c.text()[2])
      self.assertIn("9 stashes", c.text()[2])


class Yours(World):
  def test_yours_and_those_of_others(self):
    self.clone(url=None)
    make = lambda who, *parents: self.git("app", "commit-tree", *sum((["-p", p] for p in parents), []), "-m", "x", "main^{tree}", GIT_AUTHOR_EMAIL=who)
    mine, theirs = make("ME@example.invalid", "main"), make("sam@example.invalid", "main")
    over, held = make("sam@example.invalid", mine), make("me@example.invalid", "main")
    self.git("app", "branch", "holds", held)
    on_held = make("sam@example.invalid", held)
    r = {"path": os.path.join(self.at, "app"), "me": ["me@example.invalid"]}
    tips = [("mine", mine), ("theirs", theirs), ("over", over), ("held", on_held), ("missing", A)]
    self.assertEqual([n for n, _ in act.yours(r, tips)], ["mine", "over", "missing"])
    self.assertEqual(act.yours(dict(r, me=[]), tips), tips)


class Live(test_app.Live):
  """The real command, over folders as remotes."""

  def setUp(self):
    super().setUp()
    self.clone("app", url=None)
    self.up = os.path.join(self.top, "remotes", "app.git")
    self.env = {"XDG_CACHE_HOME": os.path.join(self.top, "cache"), "XDG_STATE_HOME": os.path.join(self.top, "state")}

  def lose(self):
    """A branch that only origin/feature/x holds, and that the remote no longer has."""
    self.git("app", "checkout", "-q", "-b", "feature/x")
    oid = self.commit("app")
    self.publish("app", "feature/x")
    self.git("app", "checkout", "-q", "main")
    self.git("app", "branch", "-D", "feature/x")
    sh(self.up, "git", "update-ref", "-d", "refs/heads/feature/x")
    self.git("app", "config", "fetch.prune", "true")
    return oid

  def logged(self):
    with open(os.path.join(self.top, "state", "lidless", "fetch.log")) as f:
      return f.read()

  def test_the_whole_way(self):
    oid = self.lose()
    self.write("app", "new")
    self.spawn("--no-github", self.at, **self.env)
    self.read("only on this machine")
    os.write(self.fd, b"\x06")
    self.read(r"Fetch 1 repo\?")
    self.read(r"\(y\)es")
    self.assertIn("feature/x", self.git("app", "branch", "-r"))
    self.rest(UNREAD + .1)
    os.write(self.fd, b"y")
    self.read("1 fetched")
    self.read("its last commit was")
    self.assertNotIn("feature/x", self.git("app", "branch", "-r"))
    self.rest(UNREAD + .1)
    os.write(self.fd, b"q")
    time.sleep(.3)
    os.write(self.fd, b"q")
    self.assertEqual(self.status(), 0)
    self.assertIn("app: origin/feature/x is gone, its last commit was " + oid, self.logged())
    self.assertNotIn("Traceback", self.out)

  def hang(self):
    """An ssh that never answers. Gives the file with its process id."""
    ssh, pid = os.path.join(self.top, "ssh"), os.path.join(self.top, "pid")
    with open(ssh, "w") as f:
      f.write("#!/bin/sh\necho $$ > '%s'\nexec sleep 60\n" % pid)
    os.chmod(ssh, 0o755)
    self.git("app", "config", "remote.origin.url", "me@hang.example.com:app.git")
    return self.yes(pid, GIT_SSH=ssh)

  def yes(self, pid, **env):
    """Fetch, until what hangs has written its process id to this file."""
    self.spawn("--no-github", self.at, **dict(self.env, **env))
    self.read("safe")
    os.write(self.fd, b"\x06")
    self.read(r"Fetch 1 repo\?[\s\S]*\(y\)es")  # "(y)es" stands there before the question does
    self.rest(UNREAD + .1)
    os.write(self.fd, b"y")
    until = time.time() + 20
    while time.time() < until and not (os.path.exists(pid) and os.path.getsize(pid)):
      time.sleep(.05)
    with open(pid) as f:
      return int(f.read())

  def dead(self, pid):
    until = time.time() + 5
    while time.time() < until:
      try:
        os.kill(pid, 0)
      except ProcessLookupError:
        return True
      time.sleep(.05)
    return False

  def test_ctrl_c_takes_git_with_it(self):
    pid = self.hang()
    os.write(self.fd, b"\x03")
    self.assertEqual(self.status(), 0)
    self.assertTrue(self.dead(pid))
    self.assertIn("origin: stopped before it was fetched", self.logged())
    self.assertNotIn("fsck", self.logged())

  def test_ctrl_c_in_the_fetch_itself(self):
    pack, asked, pid = (os.path.join(self.top, n) for n in ("pack", "asked", "pid"))
    with open(pack, "w") as f:
      f.write('#!/bin/sh\n[ -e "%s" ] && { echo $$ > "%s"; exec sleep 60; }\ntouch "%s"\nexec git-upload-pack "$@"\n' % (asked, pid, asked))
    os.chmod(pack, 0o755)
    self.git("app", "config", "remote.origin.uploadpack", pack)
    pid = self.yes(pid)
    os.write(self.fd, b"\x03")
    self.assertEqual(self.status(), 0)
    self.assertTrue(self.dead(pid))
    self.assertIn("fsck --lost-found", self.logged())

  def test_so_does_a_terminal_that_goes_away(self):
    pid = self.hang()
    os.close(self.fd)
    self.fd = None
    self.assertTrue(self.dead(pid))

  def test_so_does_a_signal(self):
    pid = self.hang()
    os.kill(self.pid, signal.SIGTERM)
    self.assertEqual(self.status(), 143)
    self.assertTrue(self.dead(pid))

  def test_escape_twice_and_a_fetch_after_it(self):
    pid = self.hang()
    os.write(self.fd, b"\033")
    self.read("esc ends them now")
    os.write(self.fd, b"\033")
    self.read("0 fetched, 1 not")
    self.assertTrue(self.dead(pid))
    self.git("app", "config", "remote.origin.url", self.up)
    self.rest(UNREAD + .1)
    seen = len(self.out)
    os.write(self.fd, b"\x06")
    self.read(r"(?s)0 fetched.*Fetch 1 repo\?.*\(y\)es")  # the question, not the box that waits for it
    self.rest(UNREAD + .1)
    os.write(self.fd, b"y")
    self.read("1 fetched")
    self.assertGreater(len(self.out), seen)


# only its own, not those it is made from
for _name in [n for n in dir(test_app.Live) if n.startswith("test_") and n not in vars(Live)]:
  setattr(Live, _name, None)


if __name__ == "__main__":
  unittest.main()
