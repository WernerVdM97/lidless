"""What has landed leaves the count, and only that. See test_app.Answers for the threads."""
import os
import unittest
from unittest import mock

from lidless import github, glyphs, landed, repos, views

from .fake import branch, repo, state
from .world import World, stops


def settle(r, data=None):
  """Put the proofs on a repo, and with data what GitHub says."""
  proofs = landed.look(r)
  github.apply(r, data, github.recount(r, data, proofs), proofs)
  return proofs


def said(name, oid):
  """GitHub's answer: that branch was merged."""
  p = {"number": 7, "url": "https://example.com/7", "title": "A change", "state": "merged", "oid": oid, "base": "main", "fork": False, "checks": {}}
  return {"checks": {}, "default": "main", "prs": 0, "open": [], "branches": {name: [p]}, "commits": {}}


class Case(World):
  def setUp(self):
    super().setUp()
    self.clone()

  def on(self, name, start="main", file=None):
    """A new branch with one commit, and back to main."""
    self.git("app", "checkout", "-q", "-b", name, start)
    oid = self.commit("app", file or name)
    self.git("app", "checkout", "-q", "main")
    return oid

  def squash(self, name, push=True):
    self.git("app", "merge", "-q", "--squash", name)
    self.git("app", "commit", "-q", "-m", "squashed")
    if push:
      self.publish("app", "main")

  def scan(self):
    r = repos.scan(repos.Found(os.path.join(self.at, "app")))
    self.assertEqual(r["error"], "")
    return r

  def item(self, r, name):
    return next(b for b in r["branches"] + r["trees"] + r["stashes"] if b["name"] == name)


class Commits(Case):
  def test_a_landed_branch(self):
    self.on("x")
    self.squash("x")
    r = self.scan()
    self.assertEqual((r["commit"], self.item(r, "x")["clear"]), (1, False))
    settle(r)
    b = self.item(r, "x")
    self.assertEqual((r["commit"], r["n"], b["commit"], b["clear"], b["landed"]["base"], b["landed"]["local"]), (0, 0, 0, True, "origin/main", False))

  def test_the_branches_below_and_on_top_of_a_landed_one(self):
    self.on("below", file="g")
    self.git("app", "checkout", "-q", "-b", "x", "below")
    self.git("app", "rm", "-q", "g")
    self.commit("app", "f")
    self.git("app", "checkout", "-q", "main")
    self.squash("x")
    r = self.scan()
    settle(r)
    self.assertEqual({b["name"]: b["commit"] for b in r["branches"]}, {"below": 1, "x": 0, "main": 0})
    self.assertEqual(r["commit"], 1)
    self.on("above", "x")
    r = self.scan()
    settle(r)
    self.assertEqual({b["name"]: b["commit"] for b in r["branches"]}, {"below": 1, "x": 0, "main": 0, "above": 3})
    self.assertEqual(r["commit"], 3)

  def test_what_can_go(self):
    self.on("x")
    self.squash("x")
    self.git("app", "branch", "dev", "x")
    for name in ("plain", "locked", "edited", "keeps"):
      self.git("app", "worktree", "add", "-q", "--detach", "../" + name, "x")
    self.git("app", "worktree", "lock", "../locked")
    self.write("edited", "a", "edit\n")
    self.git("keeps", "update-ref", "refs/worktree/x", self.git("keeps", "commit-tree", "x^{tree}", "-p", "x", "-m", "work"))
    self.git("app", "checkout", "-q", "--detach", "x")
    r = self.scan()
    settle(r)
    self.assertEqual({i["name"]: i["clear"] for i in r["branches"] + r["trees"] if i["landed"]},
                     {"x": True, "dev": False, "app": False, "plain": True, "locked": False, "edited": False, "keeps": False})
    self.assertEqual(r["commit"], 2)  # what the ref of one worktree holds, as a branch there would

  def test_a_branch_a_bisect_returns_to(self):
    self.on("x")
    self.squash("x")
    self.git("app", "checkout", "-q", "x")
    self.git("app", "bisect", "start")
    r = self.scan()
    settle(r)
    self.assertEqual((r["commit"], self.item(r, "x")["clear"]), (0, False))

  def test_landed_here_only_changes_nothing_but_the_look(self):
    self.on("x")
    self.squash("x", push=False)
    r = self.scan()
    was = r["n"], r["commit"], [(b["name"], b["commit"], b["clear"]) for b in r["bricks"]]
    settle(r)
    self.assertEqual((r["n"], r["commit"], [(b["name"], b["commit"], b["clear"]) for b in r["bricks"]]), was)
    self.assertEqual((views.look(self.item(r, "x")), self.item(r, "main")["landed"]), ("local", None))

  def test_trunks_do_not_prove_each_other_nor_themselves(self):
    self.commit("app", "f")
    self.git("app", "branch", "dev")
    self.assertEqual(landed.look(self.scan()), {})
    self.used("app", "new")
    r = self.scan()
    settle(r)
    self.assertEqual([self.item(r, n)["landed"] for n in ("main", "dev")], [None, None])
    self.assertEqual((self.item(r, "new")["landed"]["local"], r["commit"]), (True, 1))

  def test_nothing_to_ask_costs_no_git(self):
    self.git("app", "branch", "same")
    r = self.scan()
    with mock.patch("subprocess.run", side_effect=AssertionError("asked")):
      self.assertEqual(settle(r), {})
    r["error"] = "x"  # as for GitHub, one that could not be read proves nothing
    self.on("x")
    self.assertEqual(repos.asked(dict(self.scan(), error="x")), [])

  def test_with_both_proofs_the_pull_request_is_named(self):
    oid = self.on("x")
    self.squash("x")
    r = self.scan()
    settle(r, said("x", oid))
    b = self.item(r, "x")
    self.assertEqual((b["merged"]["number"], b["landed"]["base"], b["clear"], r["commit"]), (7, "origin/main", True, 0))
    s = state([r])
    self.assertIn("merged in #7", str(views.about(s, r, b, 148)))
    self.assertNotIn("landed in", str(views.about(s, r, b, 148)))

  def test_every_answer_starts_from_the_scan(self):
    oid = self.on("x")
    self.squash("x")
    r = self.scan()
    proofs, data = landed.look(r), said("x", oid)
    look = lambda: (r["commit"], self.item(r, "x")["commit"], self.item(r, "x")["clear"], bool(self.item(r, "x")["merged"]), bool(self.item(r, "x")["landed"]))
    for d, p, want in ((data, proofs, (0, 0, True, True, True)), (None, proofs, (0, 0, True, False, True)), (data, {}, (0, 0, True, True, False)),
                       (None, {}, (1, 1, False, False, False)), (None, None, (1, 1, False, False, False))):
      github.apply(r, d, github.recount(r, d, p), p)
      self.assertEqual(look(), want)


class Below(Case):
  """What a landed branch dropped again is only here, so whatever else holds it counts from then on."""

  def dropped(self):
    """x: notes come and go again, f stays, squashed into origin's main. Gives the commit with the notes and the tip."""
    self.git("app", "checkout", "-q", "-b", "x", "main")
    mid = self.commit("app", "notes")
    self.git("app", "rm", "-q", "notes")
    tip = self.commit("app", "f")
    self.git("app", "checkout", "-q", "main")
    self.squash("x")
    return mid, tip

  def held(self, r):
    return sorted((t["kind"], t["name"], t["commit"]) for t in r["tags"])

  def test_a_tag_or_a_ref(self):
    mid, tip = self.dropped()
    for args, want in ((("tag", "keep", mid), ("tag", "keep", 1)), (("tag", "-a", "-m", "keep", "keep", mid), ("tag", "keep", 1)),
                       (("update-ref", "refs/keep/notes", mid), ("ref", "keep/notes", 1))):
      self.git("app", *args)
      r = self.scan()
      self.assertEqual((r["commit"], self.held(r)), (2, []))  # x holds them all
      for data, proofs in ((None, landed.look(r)), (said("x", tip), None), (said("x", tip), {}), (said("x", tip), landed.look(r))):
        github.apply(r, data, github.recount(r, data, proofs), proofs)
        self.assertEqual((r["n"], r["commit"], self.held(r), self.item(r, "x")["clear"]), (1, 1, [want], True), (args, bool(data)))
        self.assertIn(want[1], [b["name"] for b in r["bricks"]])
        self.assertFalse(views.verdict([r])[1])
      github.apply(r, None, github.recount(r, None, {}), {})  # taken back
      self.assertEqual((r["commit"], self.held(r)), (2, []))
      self.git("app", "update-ref", "-d", "refs/tags/keep" if want[0] == "tag" else "refs/keep/notes")

  def test_a_tag_on_the_tip_landed_with_it(self):
    self.git("app", "tag", "-a", "-m", "v1", "v1", self.dropped()[1])
    self.git("app", "tag", "v2", "x")
    r = self.scan()
    settle(r)
    self.assertEqual((r["n"], self.held(r), views.verdict([r])[1]), (0, [], True))

  def test_a_tag_counts_without_an_address_too_when_the_branch_held_it(self):
    mid = self.dropped()[0]
    self.git("app", "tag", "keep", mid)
    self.git("app", "checkout", "-q", "--detach", "main")
    self.git("app", "tag", "cloned", self.commit("app", "theirs"))  # as if it had come with the clone
    self.git("app", "checkout", "-q", "main")
    with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": self.write(".", "../config", "[init]\n  defaultBranch = main\n")}):
      r = self.scan()
      self.assertEqual((r["me"], r["commit"], self.held(r)), ([], 2, []))
      settle(r)
    self.assertEqual((r["commit"], self.held(r)), (1, [("tag", "keep", 1)]))

  def test_below_a_landed_detached_worktree(self):
    mid, tip = self.dropped()
    self.git("app", "tag", "keep", mid)
    self.git("app", "worktree", "add", "-q", "--detach", "../wt", tip)
    self.git("app", "branch", "-q", "-D", "x")
    r = self.scan()
    settle(r)
    self.assertEqual((r["commit"], self.held(r), self.item(r, "wt")["clear"]), (1, [("tag", "keep", 1)], True))

  def test_a_ref_of_the_landed_worktree_itself(self):
    mid = self.dropped()[0]
    self.git("app", "worktree", "add", "-q", "../wt", "x")
    self.git("wt", "update-ref", "refs/worktree/keep", mid)
    r = self.scan()
    settle(r)
    self.assertEqual((r["commit"], self.item(r, "wt")["keeps"]), (1, 1))
    self.assertEqual((self.item(r, "x")["keeps"], self.item(r, "x")["clear"]), (1, False))  # it goes with the worktree
    github.apply(r, None, github.recount(r, None, {}), {})
    self.assertEqual((r["commit"], self.item(r, "wt")["keeps"], self.item(r, "x")["keeps"]), (2, 0, 0))

  def test_a_ref_of_another_worktree(self):
    mid = self.dropped()[0]
    self.git("app", "branch", "done", "main")
    self.git("app", "worktree", "add", "-q", "--detach", "../wt", "x")
    self.git("wt", "update-ref", "refs/worktree/keep", mid)
    r = self.scan()
    settle(r)
    self.assertEqual((r["commit"], [(i["name"], i["clear"]) for i in r["branches"] + r["trees"] if i["landed"]]), (1, [("x", True), ("wt", False)]))

  def test_what_a_stopped_rebase_came_from_is_red_somewhere(self):
    mid = self.dropped()[0]
    self.git("app", "checkout", "-q", "--detach", mid)
    stops(self, "app", "rebase", "--exec", "false", "HEAD~1")
    self.git("app", "checkout", "-q", "x")
    r = self.scan()
    settle(r)
    self.assertEqual((r["commit"], [b["commit"] for b in r["bricks"] if b["commit"]]), (1, [1]))


class Trunks(Case):
  def test_the_default_branch_by_another_name_is_one(self):
    self.git("app", "checkout", "-q", "-b", "production", "main")
    self.publish("app", "production")
    self.git("app", "remote", "set-head", "origin", "production")
    self.git("app", "branch", "-q", "-u", "origin/production")
    oid = self.commit("app", "p")
    r = self.scan()
    settle(r)
    self.assertEqual((r["commit"], self.item(r, "production")["landed"], self.item(r, "production")["clear"]), (1, None, False))
    settle(r, dict(said("production", oid), default="production"))
    self.assertFalse(self.item(r, "production")["clear"])  # the checkout everything starts from

  def test_a_branch_on_its_tip_is_the_one_that_landed(self):
    self.git("app", "remote", "set-head", "origin", "develop")
    self.git("app", "branch", "-m", "main", "production")
    self.git("app", "update-ref", "refs/remotes/origin/production", "production")
    self.git("app", "remote", "set-head", "origin", "production")
    self.commit("app", "p")
    self.used("app", "x", "production")
    r = self.scan()
    settle(r)
    self.assertEqual([(b["name"], bool(b["landed"])) for b in sorted(r["branches"], key=lambda b: b["name"])], [("production", False), ("x", True)])

  def test_the_scan_does_not_offer_it(self):
    self.used("app", "production")
    self.git("app", "update-ref", "refs/remotes/origin/production", "main")
    self.assertTrue(self.item(self.scan(), "production")["clear"])
    self.git("app", "remote", "set-head", "origin", "production")
    self.assertFalse(self.item(self.scan(), "production")["clear"])


class Stashes(Case):
  def stash(self, text):
    self.write("app", "a", text)
    self.git("app", "stash", "-q")

  def land(self, text):
    self.commit("app", "a", text)
    self.publish("app", "main")

  def test_only_those_left_count(self):
    self.stash("one\n")
    self.stash("two\n")
    self.land("one\n")
    r = self.scan()
    self.assertEqual(r["n"], 2)
    settle(r)
    self.assertEqual((r["n"], [bool(b["landed"]) for b in r["stashes"]]), (1, [False, True]))
    self.assertFalse(views.verdict([r])[1])
    self.land("two\n")
    r = self.scan()
    settle(r)
    self.assertEqual((r["n"], views.verdict([r])[1], views.on_wall(r)), (0, True, True))

  def test_landed_here_only_still_counts(self):
    self.stash("one\n")
    self.commit("app", "a", "one\n")
    r = self.scan()
    settle(r)
    self.assertEqual((r["stashes"][0]["landed"]["local"], r["n"], views.tone(r["stashes"][0])), (True, 2, "purple"))

  def test_an_autostash_is_not_asked_about(self):
    self.land("b\n")
    self.write("app", "a", "edit\n")
    self.git("app", "-c", "rebase.autoStash=true", "-c", "sequence.editor=echo break >", "rebase", "-q", "-i", "HEAD~1")
    r = self.scan()
    self.assertEqual((len(r["stashes"]), repos.asked(r)), (1, []))


PROOF = {"kind": "patch", "commit": "3b8f21a9c4d5e6f7", "base": "origin/main", "local": False}


class Drawn(unittest.TestCase):
  """The brick of the stashes and their lines."""

  def draw(self, which, w, tier, view="wall", hot=True, **k):
    r = repo("app", [branch("main")], stashes=3)
    for i in which:
      r["stashes"][i].update(dict({"landed": PROOF}, **k))
    repos.tally(r)
    s = state([r], tier)
    if view == "tree":
      s.zoom("/code/app", "stash", "stash@{0}")
    elif hot:
      s.hot = ("brick", "/code/app", "stash", "")
    c = views.draw(s, w, 39)
    self.assertEqual(c.over, [])
    return s, c, "\n".join(c.text())

  def back(self, c):
    y, x = next((y, x) for y, x, _, a in c.hits if a[0] == "brick" and a[2] == "stash")
    return "".join(cell[0] for cell in c.rows[y][x:x + 5]), c.rows[y][x][2]

  def every(self):
    return [(w, tier) for w in (148, 50) for tier in glyphs.TIERS if tier != "auto"]

  def test_all_landed(self):
    for w, tier in self.every():
      s, c, _ = self.draw((0, 1, 2), w, tier, hot=False)
      brick, back = self.back(c)
      self.assertEqual((back, s.g["broom"] in brick), ("green", True))
      self.assertIn("1 to clear", c.text()[2])
      self.assertNotIn("3 stash", c.text()[2])
      self.assertNotIn("clean", "\n".join(c.text()).lower().replace("clear", ""))
      _, c, text = self.draw((0, 1, 2), w, tier)
      self.assertIn("3 stashes, landed", text)
      self.assertIn("landed in origin/main", text)

  def test_some_landed(self):
    for w, tier in self.every():
      s, c, _ = self.draw((1,), w, tier, hot=False)
      brick, back = self.back(c)
      self.assertEqual((back, brick.strip()[-1]), ("purple", "2"))
      self.assertIn("2 stashes", c.text()[2])
      self.assertNotIn("to clear", c.text()[2])
      self.assertIn("2 stashes, 1 landed", self.draw((1,), w, tier)[2])

  def test_on_the_repos_page(self):
    for w, tier in self.every():
      s, c, text = self.draw((0,), w, tier, view="tree")
      self.assertIn("landed in origin/main as 3b8f21a", text)
      self.assertEqual(views.tone(s.current()), "green")
      s.row += 1
      row = next(y for y, x, _, a in views.draw(s, w, 39).hits if a == ("row", "/code/app") + views.ident(s.rows[s.row - 1]))
      self.assertEqual(c.rows[row][3][1], "green")

  def test_being_checked(self):
    for w, tier in self.every():
      s, c, text = self.draw((0, 1), w, tier, view="tree", landed=None, proving=True)
      self.assertIn("checking whether it has landed", text)
      self.assertEqual((views.proving(s.repos), views.tone(s.current())), (1, "purple"))

  def test_a_landed_brick_out_of_sight_hides_no_work(self):
    r = repo("app", [branch("main")], stashes=1)
    self.assertTrue(views.working(r, None))
    r["stashes"][0]["landed"] = PROOF
    self.assertFalse(views.working(r, None))


class Words(unittest.TestCase):
  def test_others_commits_that_landed_here_only_have_not_landed(self):
    self.assertEqual(views.look(branch("x", other=3, landed=dict(PROOF, local=True))), "")

  def test_what_github_has_proven_is_no_longer_being_checked(self):
    self.assertEqual(views.proving([repo("a", [branch("x", proving=True, merged={"number": 7}), branch("y", commit=1, proving=True)])]), 1)


if __name__ == "__main__":
  unittest.main()
