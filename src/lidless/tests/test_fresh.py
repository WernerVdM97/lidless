"""A branch that was just made, and how far behind and how old the base of the selected one is."""
import os
import threading
import time
from unittest import mock

from lidless import config, repos, views
from lidless.app import App

from .fake import NOW, branch, repo, state
from .test_counting import said, settle
from .test_repos import Case
from .world import sh

DAY = 86400


class Fresh(Case):
  """What is new: its reflog holds its creation and nothing else, and its tip is on a base."""

  def setUp(self):
    super().setUp()
    self.clone()
    self.commit("app", msg="second")
    self.publish("app", "main", "main:develop")

  def fresh(self, name="x", app="app"):
    r = self.scan(app)
    self.assertEqual(r["error"], "")
    return next(b for b in r["branches"] if b["name"] == name)["fresh"]

  def reflog(self, name="x", d="app"):
    return os.path.join(self.at, d, ".git", "logs", "refs", "heads", name)

  def aside(self, message="off"):
    return self.git("app", "commit-tree", "-p", "HEAD", "-m", message, "HEAD^{tree}")

  def test_just_made_it_is_new(self):
    self.git("app", "branch", "x")
    self.assertTrue(self.fresh())

  def test_it_counts_nothing_and_is_not_to_be_cleared(self):
    self.git("app", "branch", "x")
    r = self.scan()
    b = next(b for b in r["branches"] if b["name"] == "x")
    self.assertEqual((b["fresh"], b["clear"], r["n"]), (True, False, 0))

  def test_made_from_an_unpushed_trunk_that_one_carries_the_red(self):
    self.commit("app", msg="third")
    self.git("app", "branch", "x")
    self.git("app", "worktree", "add", "-q", "-b", "y", "../wt")
    self.write("wt", "f")
    r = self.scan()
    settle(r)
    self.assertEqual({b["name"]: (b["fresh"], b["commit"], views.tone(b)) for b in r["branches"]},
                     {"main": (False, 1, "red"), "x": (True, 0, None), "y": (True, 0, "yellow")})
    self.assertEqual((r["commit"], views.verdict([r])[1]), (1, False))
    s = state([r])
    x = next(b for b in r["branches"] if b["name"] == "x")
    said = str(views.about(s, r, x, 148))
    self.assertIn("new, nothing committed yet", said)
    self.assertNotIn("landed", said)
    self.assertNotIn("on no remote", said)
    self.git("app", "reset", "-q", "--hard", "main~1")  # now nothing else has it
    self.git("app", "worktree", "remove", "--force", "../wt")
    self.git("app", "branch", "-D", "y")
    r = self.scan()
    self.assertEqual([(b["name"], b["fresh"], b["commit"]) for b in r["branches"] if b["commit"]], [("x", False, 1)])

  def test_trunks_and_a_worktree_without_a_branch_are_not(self):
    self.git("app", "branch", "dev")
    self.git("app", "worktree", "add", "-q", "--detach", "../wt")
    r = self.scan()
    self.assertEqual([i["name"] for i in r["branches"] + r["trees"] if i["fresh"]], [])

  def test_fast_forwarded_into_the_base_is_merged_not_new(self):
    self.git("app", "switch", "-q", "-c", "x")
    self.commit("app", msg="third")
    self.git("app", "switch", "-q", "main")
    self.git("app", "merge", "-q", "--ff-only", "x")
    self.publish("app", "main")
    self.assertFalse(self.fresh())

  def test_without_a_reflog_only_on_the_first_parent_line(self):
    self.git("app", "switch", "-q", "-c", "side")
    self.commit("app", "s", msg="side")
    self.git("app", "switch", "-q", "main")
    self.git("app", "merge", "-q", "--no-ff", "--no-edit", "side")
    self.publish("app", "main")
    self.git("app", "branch", "x", "HEAD~1")
    os.remove(self.reflog("x"))
    os.remove(self.reflog("side"))
    self.assertTrue(self.fresh("x"))
    self.assertFalse(self.fresh("side"))

  def test_without_a_reflog_and_not_on_a_base(self):
    self.git("app", "update-ref", "refs/heads/x", self.aside())
    os.remove(self.reflog())
    self.assertFalse(self.fresh())

  def test_an_emptied_reflog_is_none(self):
    self.git("app", "branch", "x")
    open(self.reflog(), "w").close()
    self.assertTrue(self.fresh())

  def test_a_reflog_without_its_creation(self):
    self.git("app", "switch", "-q", "-c", "x", "HEAD~1")
    self.git("app", "merge", "-q", "--ff-only", "main")
    with open(self.reflog()) as f:
      last = f.readlines()[-1]
    with open(self.reflog(), "w") as f:
      f.write(last)
    self.assertFalse(self.fresh())

  def test_a_bare_clone_has_none(self):
    self.git("app", "branch", "x")
    sh(self.at, "git", "clone", "-q", "--bare", "app", "copy.git")
    self.assertFalse(os.path.exists(os.path.join(self.at, "copy.git", "logs")))
    self.assertTrue(self.fresh("x", "copy.git"))

  def test_the_checkout_of_a_fresh_clone(self):
    self.git("app", "branch", "x")
    sh(self.at, "git", "clone", "-q", "-b", "x", "app", "copy")
    with open(self.reflog("x", "copy")) as f:
      self.assertIn("clone: from", f.read())
    self.assertTrue(self.fresh("x", "copy"))

  def test_renamed(self):
    self.git("app", "branch", "w")
    self.git("app", "branch", "-m", "w", "x")
    self.assertTrue(self.fresh())

  def test_reset_rebase_and_force_that_leave_it_where_it_was(self):
    self.git("app", "switch", "-q", "-c", "x")
    for args in (("reset", "-q", "HEAD"), ("reset", "-q", "--hard", "HEAD"), ("rebase", "-q", "main")):
      self.git("app", *args)
      self.assertTrue(self.fresh(), args)
    self.git("app", "switch", "-q", "main")
    self.git("app", "branch", "-f", "x", "main")
    self.assertTrue(self.fresh())

  def test_moved_along_with_the_trunk_it_still_holds_nothing(self):
    moves = {"merge": lambda: self.git("app", "merge", "-q", "--ff-only", "main"),
             "pull": lambda: self.git("app", "pull", "-q", "--ff-only", ".", "main"),
             "rebase": lambda: self.git("app", "rebase", "-q", "main"),
             "cherry-pick": lambda: self.git("app", "cherry-pick", "--ff", "main"),
             "reset": lambda: self.git("app", "reset", "-q", "--hard", "main")}
    for name, move in moves.items():
      with self.subTest(name):
        self.git("app", "switch", "-q", "-c", name, "main~1")
        move()
        self.assertTrue(self.fresh(name))

  def test_a_copy_has_the_reflog_of_another(self):
    self.commit("app", msg="third")
    self.publish("app", "main")
    self.git("app", "branch", "-c", "main", "x")
    self.assertTrue(self.fresh())
    self.git("app", "switch", "-q", "x")
    self.commit("app", msg="fourth")
    self.git("app", "switch", "-q", "main")
    self.git("app", "merge", "-q", "--ff-only", "x")
    self.publish("app", "main")
    self.assertFalse(self.fresh())

  def test_moved_onto_what_was_merged_it_is_not(self):
    self.git("app", "switch", "-q", "-c", "side", "main")
    self.commit("app", "s", msg="side")
    self.git("app", "switch", "-q", "-c", "x", "main")
    self.git("app", "merge", "-q", "--ff-only", "side")
    self.git("app", "switch", "-q", "main")
    self.git("app", "merge", "-q", "--no-ff", "-m", "m", "side")
    self.publish("app", "main")
    self.assertFalse(self.fresh())

  def test_one_of_the_remote_that_was_pulled_is_not(self):
    self.git("app", "update-ref", "refs/remotes/origin/x", "main~1")
    self.git("app", "switch", "-q", "x")
    self.git("app", "update-ref", "refs/remotes/origin/x", "main")
    self.git("app", "merge", "-q", "--ff-only", "origin/x")
    self.assertFalse(self.fresh())

  def test_amend_is_work(self):
    self.git("app", "switch", "-q", "-c", "x")
    self.git("app", "commit", "-q", "--amend", "-m", "other words")
    self.assertFalse(self.fresh())

  def test_forced_elsewhere_on_the_base(self):
    self.git("app", "branch", "x")
    self.git("app", "branch", "-f", "x", "main~1")
    self.assertTrue(self.fresh())  # it still holds nothing

  def test_a_commit_taken_back_was_still_there(self):
    self.git("app", "switch", "-q", "-c", "x")
    self.commit("app", msg="third")
    self.git("app", "reset", "-q", "--hard", "main")
    self.assertFalse(self.fresh())

  def test_a_reflog_that_misses_the_last_move(self):
    self.git("app", "switch", "-q", "-c", "x")
    self.commit("app", "b", msg="mine")
    self.git("app", "reflog", "delete", "x@{0}")
    self.git("app", "switch", "-q", "main")
    self.git("app", "merge", "-q", "--ff-only", "x")
    self.publish("app", "main")
    self.assertFalse(self.fresh())

  def test_put_back_by_id_after_its_merge(self):
    self.git("app", "switch", "-q", "-c", "x")
    tip = self.commit("app", "b", msg="mine")
    self.git("app", "switch", "-q", "main")
    self.git("app", "merge", "-q", "--no-ff", "-m", "merge", "x")
    self.publish("app", "main")
    self.git("app", "fetch", "-q", ".", "x")
    for start in (tip, tip[:9], tip[:5], tip.upper(), tip + "^0", "FETCH_HEAD"):
      self.git("app", "branch", "-D", "x")
      self.git("app", "branch", "x", start)
      self.assertFalse(self.fresh(), start)
    self.git("app", "branch", "y", self.git("app", "rev-parse", "main"))  # as a script does
    self.assertTrue(self.fresh("y"))

  def test_the_remote_has_that_name_elsewhere(self):
    self.git("app", "branch", "x")
    self.git("app", "update-ref", "refs/remotes/origin/x", self.aside())  # and nothing says that x follows it
    self.assertFalse(self.fresh())

  def test_from_a_tag(self):
    self.git("app", "tag", "v1", "main~1")
    self.git("app", "branch", "x", "v1")
    self.git("app", "tag", "v2", self.aside())
    self.git("app", "branch", "y", "v2")
    self.assertEqual((self.fresh("x"), self.fresh("y")), (True, False))

  def test_from_another_feature_branch(self):
    self.git("app", "switch", "-q", "-c", "feature/a")
    self.commit("app", msg="third")
    self.git("app", "branch", "x")
    self.assertFalse(self.fresh())

  def test_on_a_local_trunk_only(self):
    self.commit("app", msg="not pushed")
    self.git("app", "branch", "x")
    self.assertTrue(self.fresh())

  def test_pushed_right_away_is_still_new(self):
    self.git("app", "branch", "x")
    self.publish("app", "x")
    self.git("app", "branch", "-q", "-u", "origin/x", "x")
    self.assertTrue(self.fresh())

  def test_the_remote_had_more_under_its_name(self):
    self.git("app", "switch", "-q", "-c", "x")
    self.publish("app", "x")
    self.git("app", "branch", "-q", "-u", "origin/x")
    self.git("app", "update-ref", "refs/remotes/origin/x", self.aside("more"))
    self.assertFalse(self.fresh())
    self.git("app", "update-ref", "-d", "refs/remotes/origin/x")  # merged and deleted there
    self.assertFalse(self.fresh())

  def test_checked_out_from_the_remote_after_its_merge(self):
    self.git("app", "switch", "-q", "-c", "x")
    self.commit("app", "s", msg="side")
    self.publish("app", "x")
    self.git("app", "switch", "-q", "main")
    self.git("app", "merge", "-q", "--no-ff", "--no-edit", "x")
    self.publish("app", "main")
    self.git("app", "branch", "-q", "-D", "x")
    self.git("app", "switch", "-q", "x")
    self.assertFalse(self.fresh())

  def test_fetched_into_being(self):
    self.git("app", "fetch", "-q", ".", "main:x")
    self.assertFalse(self.fresh())

  def test_reftable_is_in_doubt(self):
    self.git("app", "branch", "x")
    os.makedirs(os.path.join(self.at, "app", ".git", "reftable"))
    self.assertFalse(self.fresh())

  def test_files_keep_it_new_and_their_colour_wins(self):
    self.git("app", "switch", "-q", "-c", "x")
    self.write("app", "n")
    r = self.scan()
    b = next(b for b in r["branches"] if b["name"] == "x")
    self.assertEqual((b["fresh"], views.tone(b)), (True, "yellow"))

  def test_no_git_call_per_branch(self):
    calls, real = [], repos.git
    def count(d, *args, **k):
      if "--count" not in args:  # what counts the commits of a branch without upstream, as before
        calls.append(args[0])
      return real(d, *args, **k)
    self.git("app", "branch", "a0", "main~1")
    with mock.patch("lidless.repos.git", count):
      self.scan()
      one = len(calls)
      for i in range(1, 6):
        self.git("app", "branch", "a%d" % i, "main~1")
      del calls[:]
      self.scan()
    self.assertEqual(len(calls), one)


def made(**k):
  return branch("feature/new", **dict({"fresh": True, "up": False}, **k))


def brick(s, w=110):
  c = views.draw(s, w, 30)
  y, x = next((y, x) for y, x, _, a in c.hits if a[0] == "brick" and a[-1] == "feature/new")
  return c.text()[y][x:x + 5], [cell[1:3] for cell in c.rows[y][x:x + 5]]


class Below(Case):
  """A new branch on commits of a trunk that is not pushed. The trunk counts them, until it has landed itself."""

  def setUp(self):
    super().setUp()
    self.clone()

  def work(self, drop):
    self.commit("app", "keep", msg="A")
    self.git("app", "branch", "x")
    if drop:
      self.git("app", "rm", "-q", "keep")
    self.commit("app", "b", msg="B")
    self.commit("app", "c", msg="C")

  def land(self):
    """origin/main gets all of main as one commit."""
    tip = self.git("app", "rev-parse", "main")
    self.git("app", "update-ref", "refs/remotes/origin/main", self.git("app", "commit-tree", tip + "^{tree}", "-p", "origin/main", "-m", "all"))

  def look(self, data=None):
    r = self.scan()
    settle(r, data)
    return r, {b["name"]: b for b in r["branches"]}

  def said(self, r, b):
    return str(views.about(state([r]), r, b, 148))

  def test_what_the_trunk_dropped_counts_once_the_trunk_has_landed(self):
    self.work(drop=True)
    r, b = self.look()
    self.assertEqual((r["commit"], b["main"]["commit"], b["x"]["commit"], views.sprout(b["x"])), (3, 3, 0, True))
    self.land()
    r, b = self.look()
    self.assertEqual((r["commit"], b["main"]["commit"], b["x"]["commit"], views.look(b["x"])), (1, 0, 1, "local"))
    self.assertNotIn("nothing committed", self.said(r, b["x"]))
    self.assertIn("1 on no remote", self.said(r, b["x"]))
    self.assertFalse(views.verdict([r])[1])

  def test_so_it_does_when_github_merged_the_trunk(self):
    self.work(drop=True)
    r, b = self.look(said("main", self.git("app", "rev-parse", "main")))
    self.assertEqual((r["commit"], b["main"]["commit"], b["x"]["commit"], views.look(b["x"])), (1, 0, 1, "local"))

  def test_what_the_trunk_kept_has_landed_with_it(self):
    self.work(drop=False)
    self.land()
    r, b = self.look()
    self.assertEqual((r["commit"], b["x"]["commit"], views.verdict([r])[1]), (0, 0, True))
    self.assertEqual((b["x"]["clear"], views.tone(b["x"]), views.sprout(b["x"])), (False, None, True))

  def test_on_the_tip_of_what_was_merged_it_is_still_new(self):
    self.work(drop=False)
    self.git("app", "branch", "y")
    self.used("app", "feature/login")
    data = said("feature/login", self.git("app", "rev-parse", "main"))
    r, b = self.look(data)
    self.assertEqual((b["y"]["commit"], b["y"]["clear"], b["y"]["merged"], views.sprout(b["y"])), (0, False, None, True))
    r, b = self.look(said("y", self.git("app", "rev-parse", "main")))  # its own pull request
    self.assertEqual((b["y"]["commit"], b["y"]["clear"], b["y"]["merged"]["number"], views.sprout(b["y"])), (0, True, 7, False))

  def test_only_a_trunk_that_has_it(self):
    self.work(drop=True)
    self.git("app", "branch", "develop", "origin/main")
    self.git("app", "worktree", "add", "-q", "../wt", "develop")
    self.commit("wt", "d", msg="D")
    self.land()
    r, b = self.look()
    self.assertEqual((b["develop"]["commit"], b["x"]["commit"], r["commit"]), (1, 1, 2))


class Look(Case):
  def work(self, tier="nerd", **k):
    s = state([repo("a", [made(**k), branch("bugfix/x", commit=1)])], tier)
    s.hot = ("brick", "/code/a", "branch", "feature/new")
    return s

  def said(self, s, w=148, h=39):
    return "\n".join(views.draw(s, w, h).text())

  def test_grey_with_a_green_sprout(self):
    for tier, mark in (("nerd", "\U000F0E66"), ("plain", "*")):
      s = self.work(tier)
      s.hot = None
      text, colours = brick(s)
      self.assertEqual((text[3], colours[1], colours[3]), (mark, ("fg", "surface_2"), ("green", "surface_2")))

  def test_the_footer_says_so_and_not_merged(self):
    for w in (148, 50):
      said = self.said(self.work(), w)
      self.assertIn("new, nothing committed yet", said)
      self.assertNotIn("nothing on it that is not merged", said)

  def test_the_colour_of_files_wins(self):
    s = self.work(new=2)
    s.hot = None
    self.assertEqual(brick(s)[1][1], ("on_accent", "yellow"))

  def test_the_tree_row(self):
    s = self.work()
    s.zoom("/code/a", "branch", "feature/new")
    line = views.draw(s, 110, 30).text()[s.row - s.top + 2]
    self.assertIn("\U000F0E66", line)
    self.assertNotIn("\U000F00E2", line)

  def test_github_knows_better(self):
    s = self.work(merged={"number": 3, "url": "https://example.com/3"}, clear=True)
    self.assertNotIn("nothing committed", self.said(s))
    for k in ({"merged": {"number": 3}}, {"pr": {"number": 3}}, {"commit": 1}, {"other": 1}):
      self.assertFalse(views.sprout(made(**k)), k)

  def test_the_help(self):
    s = self.work()
    s.view = "help"
    self.assertIn("new branch, nothing committed", self.said(s, 148, 200))


class Fork(Case):
  """The base of a branch: how far it is behind and when it left."""

  def setUp(self):
    super().setUp()
    self.clone()
    self.git("app", "switch", "-q", "-c", "x")
    self.commit("app", "x", msg="mine")
    self.git("app", "switch", "-q", "main")

  def found(self, name="x", app="app"):
    r = self.scan(app)
    b = next(i for i in r["branches"] + r["trees"] if i["name"] == name)
    at = repos.bases(r, b)
    return repos.fork(r["path"], b["oid"], b["ts"], at) if at else None

  def move(self, ref="main", n=2):
    for _ in range(n):
      self.commit("app", msg="theirs")
    self.publish("app", "HEAD:" + ref)

  def test_behind_and_the_date_of_the_fork(self):
    fork = int(self.git("app", "log", "-1", "--format=%ct", "main"))
    self.move()
    self.assertEqual(self.found(), ("main", 2, fork))

  def test_the_trunk_it_left_last(self):
    self.git("app", "switch", "-q", "-c", "d", "main")
    self.move("develop", 1)
    self.git("app", "switch", "-q", "-c", "y")
    self.commit("app", "y", msg="mine")
    self.git("app", "switch", "-q", "d")
    self.move("develop", 2)
    self.assertEqual(self.found("y")[:2], ("develop", 2))

  def test_up_to_date(self):
    self.git("app", "branch", "y", "main")
    self.assertEqual(self.found("y")[:2], ("main", 0))

  def test_a_detached_worktree(self):
    self.git("app", "worktree", "add", "-q", "--detach", "../wt", "main")
    self.move(n=1)
    self.assertEqual(self.found("wt")[:2], ("main", 1))

  def test_without_a_remote_the_local_trunk(self):
    self.git("app", "remote", "remove", "origin")
    self.commit("app", msg="more")
    self.assertEqual(self.found()[:2], ("main", 1))

  def test_no_line_for_a_trunk_or_without_history_in_common(self):
    self.assertIsNone(self.found("main"))
    self.git("app", "branch", "y", self.git("app", "commit-tree", "-m", "alone", "main^{tree}"))
    self.assertIsNone(self.found("y"))

  def test_no_line_in_a_shallow_clone(self):
    sh(self.at, "git", "clone", "-q", "--depth", "1", "file://" + os.path.join(self.top, "remotes", "app.git"), "copy")
    self.git("copy", "switch", "-q", "-c", "y")
    r = self.scan("copy")
    self.assertEqual(repos.bases(r, next(b for b in r["branches"] if b["name"] == "y")), [])

  def test_no_other_base_when_git_fails_on_one(self):
    self.git("app", "update-ref", "refs/remotes/origin/develop", "main")
    git = repos.git
    with mock.patch("lidless.repos.git", side_effect=lambda d, *a, **k: git(d, *(a if a[:2] != ("merge-base", self.git("app", "rev-parse", "origin/main")) else ("cat-file", "-p", "gone")), **k)):
      self.move()
      self.assertIsNone(self.found())

  def test_no_line_when_git_fails(self):
    self.assertIsNone(repos.fork(os.path.join(self.at, "gone"), "1" * 40, 0, [("main", "2" * 40)]))


class Footer(Case):
  """The line in the footer, and when git is asked for it."""

  def work(self):
    r = repo("a", [branch("feature/a", commit=2), branch("feature/b", commit=1), branch("main")], origin={"main": "m"})
    app = App(["/code"], config.Settings(), "nerd", False)
    app.run_id = 1
    app.s.repos, app.s.view, app.s.shown = [r], "wall", [r["path"]]
    app.s.hot = self.on("a")
    return app

  def on(self, name):
    return "brick", "/code/a", "branch", "feature/" + name

  def text(self, app, w=148):
    return app.draw(w, 39).text()

  def wait(self, app, done):
    end = time.monotonic() + 5
    while not done() and time.monotonic() < end:
      time.sleep(.01)
      app.pump()
      app.draw(148, 39)
    self.assertTrue(done())

  def test_the_words(self):
    for w in (148, 50):
      for found, said in ((("dev", 142, NOW - 21 * DAY), "142 behind dev, forked 3 weeks ago"),
                          (("dev", 1, NOW - DAY), "1 behind dev, forked 1 day ago"), (("dev", 0, NOW - DAY), "up to date with dev")):
        app = self.work()
        app.s.bases[("/code/a", "feature/a")] = found
        with mock.patch("time.time", return_value=NOW):
          self.assertIn(said, "\n".join(self.text(app, w)))

  def test_nothing_moves_when_it_comes(self):
    app = self.work()
    with mock.patch("time.time", return_value=NOW):
      before = self.text(app)
      app.s.bases[("/code/a", "feature/a")] = ("main", 4, NOW - DAY)
      after = self.text(app)
    changed = [b for a, b in zip(before, after) if a != b]
    self.assertEqual(len(changed), 1)
    self.assertIn("4 behind main", changed[0])
    for line in ("about feature/a", "remote"):
      self.assertIn(line, "\n".join(after))

  def test_it_waits_for_the_selection_to_rest_and_asks_once(self):
    app, asked = self.work(), []
    with mock.patch("lidless.repos.fork", side_effect=lambda *a: asked.append(a[1]) or ("main", 4, NOW)):
      self.text(app)
      self.assertLessEqual(app.patience(), .15)
      app.s.hot = self.on("b")
      self.text(app)
      self.assertEqual(asked, [])
      self.wait(app, lambda: ("/code/a", "feature/b") in app.s.bases)
      self.text(app)
    self.assertEqual(asked, ["feature/b"])
    self.assertIn("4 behind main", "\n".join(self.text(app)))
    self.assertGreater(app.patience(), 1)

  def test_one_at_a_time_and_an_old_scan_is_dropped(self):
    app, asked, go = self.work(), [], threading.Event()
    def slow(path, oid, *a):
      asked.append(oid)
      go.wait(5)
      return "main", 4, NOW
    with mock.patch("lidless.repos.fork", side_effect=slow):
      self.text(app)
      self.wait(app, lambda: asked)
      app.s.hot = self.on("b")
      self.text(app)
      time.sleep(.2)
      self.text(app)
      self.assertEqual(asked, ["feature/a"])
      app.looks += 1  # as `_done` does
      app.s.bases = {}
      go.set()
      self.wait(app, lambda: ("/code/a", "feature/b") in app.s.bases)
    self.assertNotIn(("/code/a", "feature/a"), app.s.bases)

  def test_it_goes_on_after_a_fault(self):
    app = self.work()
    with mock.patch("lidless.repos.fork", side_effect=RuntimeError), mock.patch("threading.excepthook"):
      self.text(app)
      self.wait(app, lambda: ("/code/a", "feature/a") in app.s.bases)
    self.assertFalse(app.fork.busy)

  def test_a_new_scan_forgets(self):
    app = self.work()
    app.s.bases[("/code/a", "feature/a")] = ("main", 4, NOW)
    app.inbox.put((1, "done"))
    app.pump()
    self.assertEqual(app.s.bases, {})
