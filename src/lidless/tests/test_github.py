import json
import os
import stat
import unittest
from unittest import mock

from lidless import github, repos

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
    github.apply(r, data, (0, 0))
    self.assertEqual((r["ci"], r["prs"], len(r["mine"]), r["fail"]), ("PENDING", 2, 1, 1))
    self.assertEqual([(b["pr"] or {}).get("number") for b in sorted(r["branches"], key=lambda b: b["name"])], [1, None])

  def test_a_fork_or_an_older_pull_request_does_not_take_the_branch(self):
    r = fake.repo("app", [fake.branch("patch")])
    self.answers({"data": {"r0": fake.answer([fake.pr(9, "patch", mine=False, fork=True), fake.pr(8, "patch"), fake.pr(3, "patch")])}})
    github.apply(r, github.fetch([r])[r["path"]], (0, 0))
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
    self.assertEqual(github.known([self.r])[path]["open"][0]["ci"], "")
    self.assertEqual(github._load()[path]["data"]["open"][0]["ci"], "SUCCESS")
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

  def test_another_remote_is_another_question(self):
    github.fetch([dict(self.r, repo="else")])
    self.assertEqual(self.calls(), 2)

  def test_a_damaged_cache_is_ignored(self):
    for text in ("", "[]", '{"shape": 0, "repos": {}}', '{"shape": 1}', '{"shape": 1, "repos": {"/code/app": 5}}',
                 '{"shape": 1, "repos": {"/code/app": {"at": "x", "data": {}}}}', '{"shape": 1, "repos": {"/code/app": {"at": 99999999999, "data": 1}}}'):
      with open(github.cache_path(), "w") as f:
        f.write(text)
      self.assertEqual(len(github.fetch([self.r])), 1, text)


if __name__ == "__main__":
  unittest.main()
