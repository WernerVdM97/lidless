import json
import os
import stat
import unittest
from unittest import mock

from lidless import github, repos, views

from . import fake
from .world import World


class Case(World):
  def setUp(self):
    super().setUp()
    env = {"XDG_CACHE_HOME": os.path.join(self.top, "cache")}
    p = mock.patch.dict(os.environ, env)
    p.start()
    self.addCleanup(p.stop)

  def answers(self, *a, **k):
    os.environ["LIDLESS_GH"], self.log = fake.gh(self.top, *a, **k)

  def calls(self):
    try:
      with open(self.log) as f:
        return len(f.readlines())
    except OSError:
      return 0


class Merged(Case):
  """A squash merge whose remote branch is gone: git alone calls the branch unpushed."""

  def setUp(self):
    super().setUp()
    self.clone()
    self.git("app", "checkout", "-q", "-b", "feature/x")
    self.oid = self.commit("app")
    self.git("app", "checkout", "-q", "main")
    self.r = repos.scan(repos.Found(os.path.join(self.at, "app")))
    self.assertEqual(self.r["commit"], 1)

  def ask(self):
    for path, data in github.fetch([self.r]).items():
      github.apply(self.r, data, github.recount(self.r, data))
    return self.r

  def test_the_same_tip_is_safe_and_can_go(self):
    self.answers({"data": {"r0": fake.answer(merged={0: (7, self.oid)})}})
    r = self.ask()
    b = next(b for b in r["branches"] if b["name"] == "feature/x")
    self.assertEqual((r["commit"], r["n"], b["commit"], b["clear"], b["merged"]["number"]), (0, 0, 0, True, 7))

  def test_a_commit_after_the_merge_is_not(self):
    self.answers({"data": {"r0": fake.answer(merged={0: (7, "0" * 40)})}})
    r = self.ask()
    self.assertEqual((r["commit"], any(b["clear"] for b in r["branches"])), (1, False))

  def test_a_later_answer_takes_the_proof_back(self):
    def state():
      b = next(b for b in self.r["branches"] if b["name"] == "feature/x")
      return self.r["commit"], self.r["n"], b["commit"], b["clear"], bool(b["merged"])

    before = state()
    self.answers({"data": {"r0": fake.answer(merged={0: (7, self.oid)})}})
    self.ask()
    self.assertEqual(state(), (0, 0, 0, True, True))
    self.answers({"data": {"r0": fake.answer()}})
    for path, data in github.fetch([self.r], fresh=True).items():
      github.apply(self.r, data, github.recount(self.r, data))
    self.assertEqual(state(), before)

  def test_a_second_branch_on_top_keeps_its_own_commit(self):
    self.git("app", "checkout", "-q", "-b", "feature/y", "feature/x")
    self.commit("app", "b")
    self.r = repos.scan(repos.Found(os.path.join(self.at, "app")))
    self.answers({"data": {"r0": fake.answer(merged={0: (7, self.oid)})}})
    self.assertGreaterEqual(self.ask()["commit"], 1)

  def test_uncommitted_files_keep_a_merged_branch(self):
    self.git("app", "checkout", "-q", "feature/x")
    self.write("app", "new")
    self.r = repos.scan(repos.Found(os.path.join(self.at, "app")))
    self.answers({"data": {"r0": fake.answer(merged={0: (7, self.oid)})}})
    r = self.ask()
    self.assertEqual((r["n"], any(b["clear"] for b in r["branches"])), (1, False))


class Answers(Case):
  def test_pull_requests_and_checks(self):
    r = fake.repo("app", [fake.branch("main"), fake.branch("feature/x")])
    self.answers({"data": {"r0": fake.answer([fake.pr(1, "feature/x", state="FAILURE"), fake.pr(2, "else", mine=False, state="FAILURE")], ci="PENDING")}})
    data = github.fetch([r])[r["path"]]
    github.apply(r, data, (0, 0, [], {}))
    self.assertEqual((r["ci"], r["prs"], len(r["mine"]), r["fail"]), ({"waiting": 1}, 2, 1, 1))
    self.assertEqual([(b["pr"] or {}).get("number") for b in sorted(r["branches"], key=lambda b: b["name"])], [1, None])

  def test_a_fork_or_an_older_pull_request_does_not_take_the_branch(self):
    r = fake.repo("app", [fake.branch("patch")])
    self.answers({"data": {"r0": fake.answer([fake.pr(9, "patch", mine=False, fork=True), fake.pr(8, "patch"), fake.pr(3, "patch")])}})
    github.apply(r, github.fetch([r])[r["path"]], (0, 0, [], {}))
    self.assertEqual(r["branches"][0]["pr"]["number"], 8)

  def test_many_branches_and_odd_names(self):
    r = fake.repo("app", [fake.branch("b%04d" % i) for i in range(3000)] + [fake.branch("bad\udcff"), fake.branch('q"uote')])
    self.answers({"data": {"r0": fake.answer()}})
    self.assertEqual(len(github.fetch([r])), 1)
    with open(self.log + ".in") as f:
      asked = json.load(f)["query"]
    self.assertIn("b2999", asked)
    self.assertIn(r'"q\"uote"', asked)
    self.assertNotIn("udcff", asked)

  def test_a_null_in_a_list_is_skipped(self):
    r = fake.repo("app", [fake.branch("feature/x", oid="1")])
    raw = fake.answer([None, fake.pr(1, "feature/x"), fake.pr(2, "else")], branches={0: [None, fake.node(7, "1")]})
    commits = raw["open"]["nodes"][1]["commits"]["nodes"]
    commits.insert(0, None)
    contexts = commits[1]["commit"]["statusCheckRollup"]["contexts"]
    contexts["checkRunCountsByState"].insert(0, None)
    contexts["statusContextCountsByState"].append(None)
    raw["open"]["nodes"][2]["commits"]["nodes"] = [None]
    self.answers({"data": {"r0": raw}})
    data = github.fetch([r]).get(r["path"])
    self.assertIsNotNone(data)
    self.assertEqual([(p["number"], p["checks"]) for p in data["open"]], [(1, {"passed": 1}), (2, {})])
    self.assertEqual(github.merged_oids(r, data), {"1"})

  def test_the_commits_asked_about_count_for_a_batch(self):
    rs = [fake.repo(n, trees=[fake.tree("%s%d" % (n, i), oid="%s%d" % (n, i), other=1) for i in range(github.BATCH // 2)]) for n in "ab"]
    self.assertEqual(github._batches(rs), [[rs[0]], [rs[1]]])

  def test_nothing_useful_means_no_answer(self):
    r = fake.repo("app")
    for text, code in (("", 1), ("not json", 0), ("[]", 0), ('{"data": null}', 1), ('{"data": {"r0": null}}', 1), ('{"data": {"r0": {"open": 5}}}', 0)):
      self.answers(text, code)
      self.assertEqual(github.fetch([r]), {}, text)
    os.environ["LIDLESS_GH"] = "/nowhere/gh"
    self.assertEqual(github.fetch([r]), {})

  def test_only_github_is_asked(self):
    self.answers({"data": {}})
    self.assertEqual(github.fetch([fake.repo("a", host="gitlab.com"), fake.repo("b", error="broken"), fake.repo("c", host="")]), {})
    self.assertEqual(self.calls(), 0)


class Proof(Case):
  """Only a merge into a trunk takes commits off the count. Anything else would show unsafe work as safe."""

  def setUp(self):
    super().setUp()
    self.clone()
    self.git("app", "checkout", "-q", "-b", "feature/x")
    self.oid = self.commit("app")
    self.git("app", "checkout", "-q", "main")

  def ask(self, *nodes, **k):
    self.answers({"data": {"r0": fake.answer(branches={0: nodes}, **k)}})
    r = repos.scan(repos.Found(os.path.join(self.at, "app")))
    for data in github.fetch([r], fresh=True).values():
      github.apply(r, data, github.recount(r, data))
    again = repos.scan(repos.Found(r["path"]))  # as the first frame and `check` without gh do
    for data in github.known([again]).values():
      github.apply(again, data, github.recount(again, data))
    both = [self.look(x) for x in (r, again)]
    self.assertEqual(both[0], both[1])
    return both[0]

  def look(self, r):
    """(commits of the repo, colour of the brick, proof, the pull request shown)"""
    b = next(b for b in r["branches"] if b["name"] == "feature/x")
    return r["commit"], views.tone(b), b["merged"] and b["merged"]["number"], b["pr"] and (b["pr"]["number"], b["pr"]["state"])

  def test_a_merge_into_a_trunk_or_the_default_branch_is(self):
    for base in ("master", "dev", "trunk"):  # main and develop are on origin already
      self.git("app", "update-ref", "refs/remotes/origin/" + base, "origin/main")
    for base, default in (("main", "main"), ("master", "main"), ("develop", "main"), ("dev", "main"), ("trunk", "main"), ("next", "next")):
      self.assertEqual(self.ask(fake.node(7, self.oid, base=base), default=default), (0, "green", 7, (7, "merged")), base)

  def test_a_merge_into_another_branch_is_not(self):
    for base, default in (("feature/base", "main"), ("release/2", "main"), ("Main", "main"), ("", ""), ("main-old", "main")):
      self.assertEqual(self.ask(fake.node(7, self.oid, base=base), default=default), (1, "red", None, (7, "merged")), base)

  def test_a_trunk_name_that_origin_does_not_have_is_not(self):
    for base in ("master", "dev", "trunk"):
      self.assertEqual(self.ask(fake.node(7, self.oid, base=base)), (1, "red", None, (7, "merged")), base)

  def test_closed_is_not(self):
    self.assertEqual(self.ask(fake.node(7, self.oid, "CLOSED")), (1, "red", None, (7, "closed")))

  def test_one_with_another_tip_is_not_shown(self):
    for state in ("MERGED", "CLOSED"):
      self.assertEqual(self.ask(fake.node(7, "0" * 40, state)), (1, "red", None, None))

  def test_a_newer_closed_one_does_not_hide_an_older_merged_one(self):
    got = self.ask(fake.node(9, self.oid, "CLOSED"), fake.node(8, self.oid, base="feature/base"), fake.node(7, self.oid))
    self.assertEqual(got, (0, "green", 7, (7, "merged")))
    got = self.ask(fake.node(9, self.oid, "CLOSED"), fake.node(8, self.oid, base="feature/base"))
    self.assertEqual(got, (1, "red", None, (8, "merged")))

  def test_an_open_one_is_shown_first_and_the_proof_stands(self):
    got = self.ask(fake.node(9, "0" * 40, "OPEN", draft=True), fake.node(7, self.oid))
    self.assertEqual(got, (0, "green", 7, (9, "draft")))
    got = self.ask(fake.node(7, self.oid), prs=[fake.pr(9, "feature/x")])
    self.assertEqual(got, (0, "green", 7, (9, "open")))

  def test_an_open_one_of_a_fork_does_not_take_the_branch(self):
    self.assertEqual(self.ask(fake.node(9, "0" * 40, "OPEN", fork=True)), (1, "red", None, None))

  def test_two_branches_on_the_merged_tip(self):
    self.git("app", "branch", "feature/y", "feature/x")
    self.answers({"data": {"r0": fake.answer(branches={1: [fake.node(7, self.oid)]})}})
    r = repos.scan(repos.Found(os.path.join(self.at, "app")))
    for data in github.fetch([r]).values():
      github.apply(r, data, github.recount(r, data))
    self.assertEqual(self.look(r), (0, "green", 7, None))


class Checks(Case):
  def data(self, **k):
    r = fake.repo("app", [fake.branch("main"), fake.branch("feature/x")])
    self.answers({"data": {"r0": fake.answer(**k)}})
    return r, github.fetch([r], fresh=True)[r["path"]]

  def test_every_state_has_its_group_and_a_new_one_waits(self):
    want = {"failed": "FAILURE ERROR TIMED_OUT STARTUP_FAILURE CANCELLED", "needs": "ACTION_REQUIRED", "running": "IN_PROGRESS",
            "waiting": "QUEUED WAITING PENDING EXPECTED SOMETHING_NEW", "passed": "SUCCESS COMPLETED", "skipped": "SKIPPED NEUTRAL STALE"}
    for group, states in want.items():
      for state in states.split():
        self.assertEqual(self.data(ci=state)[1]["checks"], {group: 1}, state)

  def test_counts_of_both_kinds_add_up_worst_first_and_zeros_go(self):
    raw = fake.answer(prs=[fake.pr(1, "feature/x", state={"SKIPPED": 1, "SUCCESS": 3, "CANCELLED": 1, "QUEUED": 0})])
    raw["open"]["nodes"][0]["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["statusContextCountsByState"] = [{"state": "SUCCESS", "count": 2}]
    r = fake.repo("app", [fake.branch("feature/x")])
    self.answers({"data": {"r0": raw}})
    data = github.fetch([r])[r["path"]]
    self.assertEqual(list(data["open"][0]["checks"].items()), [("failed", 1), ("passed", 5), ("skipped", 1)])
    github.apply(r, data, (0, 0, [], {}))
    self.assertEqual(r["fail"], 1)

  def test_what_is_asked(self):
    self.data()
    with open(self.log + ".in") as f:
      query = json.load(f)["query"]
    for part in ("checkRunCountsByState { state count }", "statusContextCountsByState { state count }", "first: 5",
                 "number url title state isDraft headRefOid baseRefName", "defaultBranchRef { name"):
      self.assertIn(part, query)
    self.assertNotIn("states: MERGED", query)

  def test_the_default_branch_loses_its_checks_once_its_tip_on_origin_moved(self):
    r = fake.repo("app", origin={"main": "1"})
    self.answers({"data": {"r0": fake.answer()}})
    github.fetch([r])
    path = r["path"]
    self.assertEqual(github.known([r])[path]["checks"], {"passed": 1})
    r["origin"] = {"main": "2"}
    self.assertEqual(github.known([r])[path]["checks"], {})
    self.assertEqual(github.fetch([r])[path]["checks"], {"passed": 1})  # asking again is up to the branches
    self.assertEqual(self.calls(), 1)

  def test_the_scan_knows_the_tips_on_origin(self):
    self.clone()
    tip = self.git("app", "rev-parse", "HEAD")
    self.commit("app")
    r = repos.scan(repos.Found(os.path.join(self.at, "app")))
    self.assertEqual(r["origin"]["main"], tip)


class Cache(Case):
  def setUp(self):
    super().setUp()
    self.r = fake.repo("app", [fake.branch("main"), fake.branch("feature/x", oid="1")])
    self.answers({"data": {"r0": fake.answer()}})
    github.fetch([self.r])

  def test_it_is_private_and_used(self):
    self.assertEqual(stat.S_IMODE(os.stat(github.cache_path()).st_mode), 0o600)
    github.fetch([self.r])
    self.assertEqual(self.calls(), 1)

  def test_it_is_not_used_when_asked_again_or_when_a_branch_moved(self):
    github.fetch([self.r], fresh=True)
    self.assertEqual(self.calls(), 2)
    self.r["branches"][1]["oid"] = self.r["branches"][0]["oid"] = "2"
    github.fetch([self.r])
    self.assertEqual(self.calls(), 3)

  def test_showing_is_laxer_than_asking(self):
    self.answers({"data": {"r0": fake.answer([fake.pr(1, "feature/x")])}})
    github.fetch([self.r], fresh=True)
    path = self.r["path"]
    self.r["branches"][1]["oid"] = "2"
    self.assertEqual(github.known([self.r])[path]["open"][0]["checks"], {})
    self.assertEqual(github._load()[path]["data"]["open"][0]["checks"], {"passed": 1})
    self.assertEqual(github.known([dict(self.r, repo="else")]), {})
    self.assertEqual(github.known([self.r], 0), {})

  def test_a_repo_that_is_gone_takes_its_proof_along(self):
    null = lambda kind: {"data": {"r0": None}, "errors": [{"type": kind, "path": ["r0"]}]}
    self.answers({"data": {"r0": fake.answer(merged={0: (7, "1")})}})
    github.fetch([self.r], fresh=True)
    for kind, safe in (("SOMETHING_ELSE", {"1"}), ("NOT_FOUND", set())):
      self.answers(null(kind), code=1)
      got = dict(github.known([self.r]), **github.fetch([self.r], fresh=True))  # as the wall and `check` do
      self.assertEqual(github.merged_oids(self.r, got[self.r["path"]]), safe, kind)
      self.assertEqual(github.merged_oids(self.r, github.known([self.r])[self.r["path"]]), safe, kind)  # and next time

  def test_a_pull_request_state_that_is_new_to_us_is_left_out(self):
    self.answers({"data": {"r0": fake.answer(branches={0: [fake.node(9, "1", "SOMETHING_NEW"), fake.node(7, "1")]})}})
    github.fetch([self.r], fresh=True)
    got = github.known([self.r])  # one kept would make the whole entry unreadable
    self.assertEqual([p["number"] for p in got[self.r["path"]]["branches"]["feature/x"]], [7])

  def test_another_remote_is_another_question(self):
    github.fetch([dict(self.r, repo="else")])
    self.assertEqual(self.calls(), 2)

  def test_an_entry_of_another_shape_inside_is_dropped(self):
    self.answers({"data": {"r0": fake.answer([fake.pr(1, "feature/x")], branches={0: [fake.node(7, "1")]})}})
    github.fetch([self.r], fresh=True)
    with open(github.cache_path()) as f:
      good = f.read()
    self.assertEqual(len(github._load()), 1)
    for spoil in (lambda c: c.pop("head"), lambda c: c["data"].pop("default"), lambda c: c["data"].update(checks={"odd": 1}),
                  lambda c: c["data"].update(checks={"passed": "1"}), lambda c: c["data"].update(branches={"feature/x": {}}),
                  lambda c: c["data"]["open"][0].update(state="merged"), lambda c: c["data"]["open"][0].pop("checks"),
                  lambda c: c["data"]["branches"]["feature/x"][0].update(state="gone"), lambda c: c["data"]["branches"]["feature/x"][0].pop("base"),
                  lambda c: c["data"]["branches"]["feature/x"][0].update(oid=1)):
      cache = json.loads(good)
      spoil(cache["repos"][self.r["path"]])
      with open(github.cache_path(), "w") as f:
        json.dump(cache, f)
      self.assertEqual(github._load(), {}, cache)

  def test_a_damaged_cache_is_ignored(self):
    entry = '{"shape": %d, "repos": {"/code/app": %%s}}' % github.SHAPE
    for text in ("", "[]", '{"shape": 0, "repos": {}}', '{"shape": %d}' % github.SHAPE, entry % 5,
                 entry % '{"at": "x", "data": {}}', entry % '{"at": 99999999999, "data": 1}'):
      with open(github.cache_path(), "w") as f:
        f.write(text)
      self.assertEqual(len(github.fetch([self.r])), 1, text)


if __name__ == "__main__":
  unittest.main()
