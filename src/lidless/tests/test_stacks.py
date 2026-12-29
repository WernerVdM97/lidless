"""A branch whose pull request went into another branch: green once that is in a trunk, grey while it is only in there,
red when in doubt. The git part is real, GitHub is `fake.hub`."""
import json
import os
import time
from unittest import mock

from lidless import github, repos, views

from . import fake
from .world import World


class Case(World):
  """main <- feature/a <- feature/b, a commit each, on origin until they are merged."""

  def setUp(self):
    super().setUp()
    p = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": os.path.join(self.top, "cache")})
    p.start()
    self.addCleanup(p.stop)
    self.clone()
    self.prs, self.live, self.default, self.log = [], {"main": self.rev("main"), "develop": self.rev("main")}, "main", None
    self.on("feature/a", "main")
    self.on("feature/b", "feature/a")

  def on(self, name, base):
    self.git("app", "checkout", "-q", "-b", name, base)
    self.put(name, self.commit("app", name))
    self.git("app", "checkout", "-q", "main")

  def rev(self, name):
    return self.git("app", "rev-parse", name)

  def put(self, name, oid):
    """A branch on GitHub, and here as after a fetch. "" deletes it."""
    self.live[name] = oid
    self.git("app", *(("update-ref", "refs/remotes/origin/" + name, oid) if oid else ("update-ref", "-d", "refs/remotes/origin/" + name)))

  def squash(self, number, head, base, drop=True, how="squash", **k):
    """GitHub merges head into base. Gives the merge commit."""
    tip = self.live[head]
    oids = self.git("app", "rev-list", "--reverse", "%s..%s" % (self.live[base], tip)).split()
    parents = ["-p", self.live[base]] + (["-p", tip] if how == "merge" else [])
    merge = self.git("app", "commit-tree", tip + "^{tree}", *parents, "-m", "#%d" % number)
    self.prs.insert(0, fake.stacked(number, head, base, tip, merge, oids, **k))
    self.put(base, merge)
    if drop:
      self.put(head, "")
    return merge

  def pr(self, number):
    return next(p for p in self.prs if p["number"] == number)

  def scan(self):
    r = repos.scan(repos.Found(os.path.join(self.at, "app")))
    self.assertEqual(r["error"], "")
    return r

  def ask(self, fresh=True):
    """The repo with what GitHub says now."""
    os.environ["LIDLESS_GH"], self.log = fake.hub(self.top, self.prs, self.live, self.default)
    r = self.scan()
    for data in github.fetch([r], fresh).values():
      github.apply(r, data, github.recount(r, data))
    return r

  def calls(self):
    with open(self.log) as f:
      return f.read().splitlines()

  def later(self, s=3600):
    """What an answer that old still shows."""
    r = self.scan()
    with mock.patch("time.time", return_value=time.time() + s):
      for data in github.known([r]).values():
        github.apply(r, data, github.recount(r, data))
    return r

  def item(self, r, name):
    return next(b for b in r["branches"] + r["trees"] if b["name"] == name)

  def is_(self, want, name="feature/b", r=None):
    r = r or self.ask()
    b = self.item(r, name)
    got = "green" if b["clear"] and b["merged"] else "grey" if b.get("stacked") else views.tone(b)
    self.assertEqual(got, want)
    if want == "red":
      self.assertEqual((b["commit"] > 0, b["merged"], b["clear"]), (True, None, False))
    else:
      self.assertEqual((b["commit"], b["other"], views.tone(b)), (0, 0, "green" if want == "green" else None))
    return r


class Green(Case):
  def test_the_branch_it_went_into_is_in_main(self):
    self.squash(2, "feature/b", "feature/a")
    self.squash(1, "feature/a", "main")
    r = self.is_("green")
    self.assertEqual(self.item(r, "feature/b")["merged"]["number"], 2)

  def test_a_stack_of_three(self):
    self.on("feature/c", "feature/b")
    self.squash(3, "feature/c", "feature/b")
    self.squash(2, "feature/b", "feature/a")
    self.squash(1, "feature/a", "main")
    self.git("app", "update-ref", "refs/remotes/origin/main", self.rev("main"))  # not fetched, so git here knows nothing of it
    self.is_("green", "feature/c")
    self.assertEqual(len(self.calls()), 3)  # b and c in one, a after that

  def test_git_sees_the_merge_commit_in_a_trunk(self):
    """As a stack that GitHub lands in one go, where a middle one may keep the branch below as its base."""
    merge = self.squash(2, "feature/b", "feature/a")
    self.put("feature/a", "")
    self.is_("red")
    for trunk in ("main", "develop"):
      was = self.live[trunk]
      self.put(trunk, merge)
      self.is_("green")
      self.put(trunk, was)
    self.default = "next"
    self.put("next", merge)
    self.is_("green")
    self.put("next", "")
    self.put("feature/other", merge)
    self.is_("red")

  def test_a_branch_that_looks_new(self):
    """Without a reflog, and fast-forwarded into the local main."""
    self.squash(2, "feature/b", "feature/a")
    self.squash(1, "feature/a", "main")
    self.git("app", "merge", "-q", "--ff-only", "feature/b")
    os.unlink(os.path.join(self.at, "app", ".git", "logs", "refs", "heads", "feature", "b"))
    r = self.is_("green")
    self.assertTrue(self.item(r, "feature/b")["fresh"])

  def test_the_upper_one_took_it_back(self):
    """Decided: its commit is in what was merged."""
    self.squash(2, "feature/b", "feature/a")
    self.put("feature/a", self.git("app", "commit-tree", "feature/a^{tree}", "-p", self.live["feature/a"], "-m", "revert"))
    self.squash(1, "feature/a", "main")
    self.is_("green")

  def test_the_upper_one_was_retargeted_after_the_lower_one_was_merged(self):
    """c into b, a into main, and then GitHub moves b's pull request from a to main."""
    self.on("feature/c", "feature/b")
    merge = self.squash(3, "feature/c", "feature/b")
    self.squash(1, "feature/a", "main")
    self.squash(2, "feature/b", "main")
    self.git("app", "update-ref", "refs/remotes/origin/main", self.rev("main"))
    self.is_("green", "feature/c")
    self.pr(2)["commits"]["nodes"] = [n for n in self.pr(2)["commits"]["nodes"] if n["commit"]["oid"] != merge]
    self.is_("red", "feature/c")  # it had been merged before c came in

  def test_a_detached_worktree_on_the_same_commit(self):
    self.git("app", "worktree", "add", "-q", "--detach", "../wt", "feature/b")
    self.squash(2, "feature/b", "feature/a")
    self.squash(1, "feature/a", "main")
    r = self.ask()
    self.assertTrue(self.item(r, "wt")["clear"])

  def test_what_the_branch_dropped_again_counts_elsewhere(self):
    self.git("app", "checkout", "-q", "feature/b")
    mid = self.commit("app", "notes")
    self.git("app", "rm", "-q", "notes")
    self.put("feature/b", self.commit("app", "f"))
    self.git("app", "tag", "keep", mid)
    self.git("app", "checkout", "-q", "main")
    self.squash(2, "feature/b", "feature/a")
    for want in ("grey", "green"):
      r = self.is_(want)
      self.assertEqual([(t["name"], t["commit"]) for t in r["tags"]], [("keep", 2)])
      if want == "grey":
        self.squash(1, "feature/a", "main")

  def test_files_keep_it(self):
    self.squash(2, "feature/b", "feature/a")
    self.squash(1, "feature/a", "main")
    self.git("app", "checkout", "-q", "feature/b")
    self.write("app", "new")
    b = self.item(self.ask(), "feature/b")
    self.assertEqual((b["commit"], b["clear"], views.tone(b)), (0, False, "yellow"))


class Red(Case):
  """Each starts from a stack that would be green."""

  def setUp(self):
    super().setUp()
    self.merge = self.squash(2, "feature/b", "feature/a")
    self.squash(1, "feature/a", "main")
    # no fetch since, so that only GitHub can tell
    self.git("app", "update-ref", "refs/remotes/origin/main", self.rev("main"))
    r = super().scan()
    self.scan = lambda: r  # only GitHub's side changes below, and every answer starts from the scan

  def test_it_would_be_green(self):
    self.is_("green")

  def test_it_stays_green_as_long_as_any_merged_one(self):
    self.is_("green")
    self.is_("green", r=self.later())  # what was merged stays merged

  def test_a_commit_after_the_merge(self):
    self.pr(2)["headRefOid"] = "0" * 40
    self.is_("red")

  def test_the_upper_one_was_merged_first(self):
    self.pr(1)["commits"]["nodes"].pop()
    self.assertNotIn(self.merge, str(self.pr(1)["commits"]))
    self.is_("red")

  def test_the_upper_one_is_not_merged(self):
    for state in ("OPEN", "CLOSED"):
      self.pr(1)["state"] = state
      self.is_("red")

  def test_one_in_the_middle_is_not_merged(self):
    self.pr(1).update(baseRefName="feature/top", state="CLOSED")
    self.prs.append(fake.stacked(4, "feature/top", "main", "1" * 40, "2" * 40, [self.pr(1)["mergeCommit"]["oid"]]))
    self.is_("red")
    self.pr(1)["state"] = "MERGED"
    self.is_("green")

  def test_only_what_was_seen_counts(self):
    self.pr(1)["commits"]["nodes"] = [{"commit": {"oid": "%040x" % i}} for i in range(100)]
    self.is_("red")

  def test_no_merge_commit(self):
    self.pr(2)["mergeCommit"] = None
    self.pr(1)["commits"]["nodes"].append({"commit": {"oid": ""}})
    self.is_("red")

  def test_forks(self):
    for number in (1, 2):
      self.pr(number)["isCrossRepository"] = True
      self.is_("red")
      self.pr(number)["isCrossRepository"] = False

  def test_a_trunk_of_that_name_in_a_fork(self):
    """`dev` is no branch of origin, and somebody's fork has one that was merged."""
    self.pr(2)["baseRefName"] = self.pr(1)["headRefName"] = "dev"
    self.is_("green")  # a dev of origin's own, gone since
    self.pr(1)["isCrossRepository"] = True
    self.is_("red")

  def test_the_base_was_renamed(self):
    self.pr(1)["headRefName"] = "feature/renamed"
    self.is_("red")

  def test_the_upper_one_went_nowhere(self):
    self.pr(1)["baseRefName"] = "feature/gone"
    self.is_("red")
    self.pr(1)["baseRefName"] = ""
    self.is_("red")

  def test_round_in_circles(self):
    self.pr(1).update(baseRefName="feature/b")
    self.pr(2)["commits"]["nodes"].append({"commit": {"oid": self.pr(1)["mergeCommit"]["oid"]}})
    self.is_("red")
    self.assertLessEqual(len(self.calls()), 3)

  def test_a_stack_without_end(self):
    self.prs = [self.pr(2)]
    at, merge = "feature/a", self.merge
    for i in range(30):
      self.prs.append(fake.stacked(10 + i, at, "up/%d" % i, "%040x" % i, "%040x" % (100 + i), [merge]))
      at, merge = "up/%d" % i, "%040x" % (100 + i)
    self.prs.append(fake.stacked(99, at, "main", "1" * 40, "2" * 40, [merge]))
    self.is_("red")
    self.assertEqual(len(self.calls()), 1 + github.DEPTH)

  def test_two_with_the_same_head(self):
    """One closed, one merged without the commit, one merged with it."""
    good = self.pr(1)
    self.prs = [self.pr(2), fake.stacked(5, "feature/a", "main", "3" * 40, "4" * 40, ["5" * 40]),
                fake.stacked(4, "feature/a", "main", good["headRefOid"], "", [self.merge], state="CLOSED")]
    self.is_("red")
    self.prs.append(good)
    self.is_("green")

  def test_two_of_the_branch_itself(self):
    other = fake.stacked(7, "feature/b", "feature/gone", self.pr(2)["headRefOid"], "6" * 40)
    self.prs = [other] + self.prs
    r = self.is_("green")
    b = self.item(r, "feature/b")
    self.assertEqual((b["merged"]["number"], b["pr"]["number"]), (2, 2))

  def test_the_answer_about_the_base_is_missing(self):
    gh = github._gh
    for spoil in (lambda got: got["data"].update(r0=None), lambda got: got["data"]["r0"].update(s0=None), lambda got: got["data"]["r0"].update(s0={"nodes": 5})):
      def half(query):
        got = gh(query)
        if "s0:" in query:
          spoil(got)
        return got
      with mock.patch("lidless.github._gh", half):
        self.is_("red")
      os.remove(self.log)
      self.is_("green", r=self.ask(fresh=False))  # it is asked again, not kept for ten minutes
      self.assertEqual(len(self.calls()), 2)
      self.is_("green", r=self.ask(fresh=False))
      self.assertEqual(len(self.calls()), 2)


class Grey(Case):
  def setUp(self):
    super().setUp()
    self.prs.append(fake.stacked(1, "feature/a", "main", self.live["feature/a"], state="OPEN"))
    self.merge = self.squash(2, "feature/b", "feature/a")

  def foot(self, r, w=148, name="feature/b"):
    b = self.item(r, name)
    _, lines = views.about(fake.state([r]), r, b, w)
    return views.tone(b) or "fg", " ".join(text for line in lines if line for text, _ in line)

  def test_in_the_branch_and_not_in_main(self):
    r = self.is_("grey")
    b = self.item(r, "feature/b")
    self.assertEqual((b["clear"], b["merged"], b["stacked"]["number"]), (False, None, 1))
    self.assertIn("in feature/a (#1), not in main yet", self.foot(r)[1])
    self.assertNotIn("in sync", self.foot(r)[1])

  def test_the_number_is_that_of_an_open_one(self):
    self.pr(1)["state"] = "CLOSED"
    self.assertIn("in feature/a, not in main yet", self.foot(self.is_("grey"))[1])
    self.pr(1).update(state="OPEN", isCrossRepository=True)
    self.assertIn("in feature/a, not in main yet", self.foot(self.is_("grey"))[1])

  def test_the_default_branch_is_named(self):
    self.default = "develop"
    self.assertIn("not in develop yet", self.foot(self.is_("grey"))[1])

  def test_merged_into_the_middle(self):
    self.on("feature/c", "feature/b")
    self.put("feature/b", self.rev("feature/b"))
    self.squash(3, "feature/c", "feature/b")
    self.is_("grey", "feature/c")

  def test_not_fetched_or_moved_since(self):
    self.live["feature/a"] = "1" * 40
    self.is_("red")
    self.live["feature/a"] = self.merge
    self.is_("grey")
    self.git("app", "update-ref", "refs/remotes/origin/feature/a", self.rev("feature/a"))
    self.is_("red")

  def test_the_base_was_deleted(self):
    self.live["feature/a"] = ""  # and not pruned here
    self.is_("red")
    self.put("feature/a", "")
    self.is_("red")

  def test_the_base_was_force_pushed_after_the_merge(self):
    self.put("feature/a", self.rev("feature/a"))
    self.is_("red")

  def test_merged_after_the_upper_one(self):
    """The classic loss: the base went to main without it, and only the base has it."""
    self.pr(1)["state"] = "MERGED"
    self.pr(1)["mergeCommit"] = {"oid": self.rev("main")}
    self.assertIn("in feature/a, not in main yet", self.foot(self.is_("grey"))[1])
    self.put("feature/a", "")
    self.is_("red")

  def test_a_fork(self):
    self.pr(2)["isCrossRepository"] = True
    self.is_("red")

  def test_an_old_answer_shows_no_grey(self):
    self.is_("grey")
    self.is_("red", r=self.later())
    self.git("app", "update-ref", "refs/remotes/origin/main", self.merge)
    self.is_("green", r=self.later())

  def test_what_git_has_proven_wins(self):
    """With files it cannot go, so it is not green, but it is in main."""
    self.git("app", "checkout", "-q", "feature/b")
    self.write("app", "new")
    r = self.ask()
    self.assertIn("not in main yet", self.foot(r)[1])
    data = github.known([r])[r["path"]]
    proof = {self.rev("feature/b"): {"kind": "patch", "base": "origin/main", "commit": self.merge, "local": False}}
    github.apply(r, data, github.recount(r, data, proof), proof)
    self.assertNotIn("yet", str(self.foot(r)))

  def test_a_green_of_the_same_commit_stays(self):
    """Two branches on one commit, one went into main by way of a, the other into z."""
    tip = self.rev("feature/b")
    for name in ("feature/0", "feature/c"):  # before and after it in the list
      self.git("app", "branch", name, tip)
      self.live[name] = tip
    self.put("feature/z", self.rev("main"))
    n = 7
    for name in ("feature/0", "feature/c"):
      n += 1
      self.squash(n, name, "feature/z")
    self.git("app", "update-ref", "refs/remotes/origin/main", self.rev("main"))
    self.squash(1, "feature/a", "main")
    for name in ("feature/0", "feature/b", "feature/c"):
      b = self.item(self.ask(), name)
      self.assertEqual((b["clear"], views.tone(b)), (True, "green"), name)

  def test_a_fetch_asks_again(self):
    self.git("app", "update-ref", "refs/remotes/origin/feature/a", self.rev("feature/a"))
    self.is_("red")
    self.git("app", "update-ref", "refs/remotes/origin/feature/a", self.merge)
    n = len(self.calls())
    self.is_("grey", r=self.ask(fresh=False))
    self.live["feature/a"] = "1" * 40
    self.is_("grey", r=self.ask(fresh=False))  # nothing has changed here
    self.assertEqual(len(self.calls()), n + 2)

  def test_a_later_answer_takes_it_back(self):
    r = self.is_("grey")
    github.apply(r, None, github.recount(r, None))
    self.is_("red", r=r)

  def test_a_replace_ref_proves_nothing(self):
    self.put("feature/a", self.rev("feature/a"))
    self.git("app", "replace", "--graft", "origin/feature/a", self.merge)
    self.is_("red")

  def test_the_branch_it_went_into_does_not_say_so_of_itself(self):
    self.git("app", "branch", "-q", "-f", "feature/a", "feature/b")
    self.assertIsNone(self.item(self.ask(), "feature/a").get("stacked"))

  def test_a_detached_worktree_and_files(self):
    self.git("app", "worktree", "add", "-q", "--detach", "../wt", "feature/b")
    self.git("app", "checkout", "-q", "feature/b")
    self.write("app", "new")
    r = self.ask()
    t, b = self.item(r, "wt"), self.item(r, "feature/b")
    self.assertEqual((t["commit"], t["clear"], views.tone(t), views.tone(b), r["commit"], r["n"]), (0, False, None, "yellow", 0, 1))
    for name in ("wt", "feature/b"):
      self.assertIn("in feature/a (#1), not in main yet", self.foot(r, name=name)[1])

  def test_the_footer_on_a_phone(self):
    r = self.is_("grey")
    self.assertIn("in feature/a (#1), not in main yet", self.phone(r))
    self.item(r, "feature/b")["stacked"]["base"] = "feature/" + "long-" * 20
    self.assertRegex(self.phone(r), r"in feature/long-.*, not in main yet")

  def phone(self, r):
    s = fake.state([r], "plain")
    s.view, s.open = "tree", r["path"]
    s.list("branch", "feature/b")
    c = views.draw(s, 50, 39)
    self.assertEqual(c.over, [])
    return "\n".join(c.text())


class Asking(Case):
  def test_no_stack_no_request(self):
    self.squash(1, "feature/a", "main")
    self.prs.insert(0, fake.stacked(2, "feature/b", "feature/a", self.live["feature/b"], state="OPEN"))
    self.ask()
    self.assertEqual(len(self.calls()), 1)
    self.assertIn("mergeCommit { oid }", self.calls()[0])

  def test_an_entry_of_another_shape_inside_is_dropped(self):
    self.squash(2, "feature/b", "feature/a")
    self.squash(1, "feature/a", "main")
    path = self.ask()["path"]
    with open(github.cache_path()) as f:
      good = f.read()
    self.assertIn(path, github._load())
    base = lambda c: c["data"]["bases"]["feature/a"]
    for spoil in (lambda c: c["data"].pop("bases"), lambda c: c["data"].update(bases=[]), lambda c: base(c).pop("oid"), lambda c: base(c).update(oid=None),
                  lambda c: base(c).update(pulls={}), lambda c: base(c)["pulls"][0].pop("merge"), lambda c: base(c)["pulls"][0].update(fork="no"),
                  lambda c: base(c)["pulls"][0].update(commits="abc"), lambda c: base(c)["pulls"][0].update(commits=[1]),
                  lambda c: c["data"]["branches"]["feature/b"][0].pop("merge"), lambda c: c["data"]["branches"]["feature/b"][0].update(merge=None),
                  lambda c: c.pop("stood"), lambda c: c.update(stood={"feature/a": 1})):
      cache = json.loads(good)
      spoil(cache["repos"][path])
      with open(github.cache_path(), "w") as f:
        json.dump(cache, f)
      self.assertEqual(github._load(), {})
    with open(github.cache_path(), "w") as f:
      f.write(good.replace('"shape": %d' % github.SHAPE, '"shape": 2'))
    self.assertEqual(github._load(), {})
