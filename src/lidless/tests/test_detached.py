"""A worktree without a branch: where its commit stands, whose it is, whether it is merged."""
import contextlib
import io
import json
import os
from unittest import mock

from lidless import cli, config, github, repos, views

from . import fake
from .fake import answer, held, state
from .world import World, stops

SAM = "Sam <sam@example.invalid>"
KIM = "Kim <kim@example.invalid>"


class Case(World):
  def setUp(self):
    super().setUp()
    p = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": os.path.join(self.top, "cache"), "LIDLESS_GH": os.environ["LIDLESS_GH"]})
    p.start()
    self.addCleanup(p.stop)

  def repo(self):
    self.clone()
    self.path = os.path.join(self.at, "app")

  def detach(self, name="wt", at="main"):
    self.git("app", "worktree", "add", "-q", "--detach", "../" + name, at)
    return name

  def made(self, n=1, author=None, name="wt"):
    """A detached worktree with n commits of its own; gives their ids, the oldest first."""
    self.repo()
    self.detach(name)
    return [self.commit(name, "f%d" % i, **({"author": author} if author else {})) for i in range(n)]

  def answers(self, **k):
    os.environ["LIDLESS_GH"], self.log = fake.gh(self.top, {"data": {"r0": answer(**k)}})

  def forget(self):
    os.remove(github.cache_path())

  def look(self):
    return cli.look([self.path], config.Settings({}), True, others=True)[0]

  def check(self):
    with contextlib.redirect_stdout(io.StringIO()):
      return cli.main(["check", "-q", self.path])

  def item(self, r, name="wt"):
    return next(t for t in r["trees"] if t["name"] == name)

  def seen(self, r, name="wt", w=148, h=39, tier="nerd"):
    """(footer with the brick of that worktree selected, its colour, the canvas)"""
    s = state([r], tier)
    b = self.item(r, name)
    s.hot = ("brick", r["path"]) + views.ident(b)
    c = views.draw(s, w, h)
    return "\n".join(c.text()[-5:]), views.tone(b), c

  def shows(self, line, colour, name="wt", code=0, r=None):
    r = r or self.look()
    foot, tone, _ = self.seen(r, name)
    self.assertIn(line, foot)
    self.assertEqual((tone, self.check()), (colour, code), foot)
    return r, foot


class Rows(Case):
  def test_something_unfinished_has_no_advice(self):
    self.made()
    self.commit("wt", "f0", "two\n")
    self.git("app", "branch", "other", "main")
    self.git("app", "checkout", "-q", "other")
    self.commit("app", "f0", "theirs\n")
    stops(self, "wt", "rebase", "other")
    foot, _, _ = self.seen(self.look())
    self.assertIn("git rebase --continue", foot)
    for words in ("git switch", "only in this folder", "also on", "on origin"):
      self.assertNotIn(words, foot)

  def test_on_a_remote_branch(self):
    self.repo()
    self.detach()
    _, foot = self.shows("on origin/main", None)
    self.assertIn("in sync", foot)
    self.write("wt", "new")
    self.shows("on origin/main", "yellow", code=1)

  def test_the_most_telling_ref_is_named(self):
    self.repo()
    old = self.git("app", "rev-parse", "main")
    self.commit("app", "b")
    self.publish("app", "main")
    self.git("app", "update-ref", "refs/remotes/origin/aaa", "main")
    self.detach(at=old)
    self.shows("on origin/develop", None)  # its tip is the commit
    self.git("app", "update-ref", "-d", "refs/remotes/origin/develop")
    self.shows("on origin/main", None)  # the default branch, before the rest and origin/HEAD
    self.git("app", "update-ref", "refs/remotes/origin/zzz", old)
    self.shows("on origin/zzz", None)

  def test_a_remote_with_a_slash_in_its_name(self):
    self.repo()
    self.git("app", "remote", "add", "up/stream", "nowhere")
    self.git("app", "update-ref", "refs/remotes/up/stream/main", self.commit("app", "b"))
    self.git("app", "update-ref", "refs/remotes/up/stream/aaa", "main")
    self.git("app", "symbolic-ref", "refs/remotes/up/stream/HEAD", "refs/remotes/up/stream/main")
    self.detach()
    self.shows("on up/stream/main", None)

  def test_landed_commits_of_others_can_go(self):
    one, two = self.made(2, SAM)
    self.git("wt", "checkout", "-q", "--detach", one)
    self.answers(commits={0: [held(12, two, (one, two), head="feature/theirs")]})
    r, foot = self.shows("from feature/theirs, merged in #12, nothing of yours here", "green")
    self.assertNotIn("in sync", foot)
    self.assertEqual((r["other"], self.item(r)["other"], r["n"]), (0, 0, 0))
    self.assertTrue(views.on_wall(r))
    self.assertIn("1 to clear", views.draw(state([r]), 148, 39).text()[2])

  def test_landed_commits_of_yours_need_the_tip(self):
    one, two = self.made(2)
    self.answers(commits={0: [held(12, two, (one, two))]})
    r, foot = self.shows("from feature/x, merged in #12", "green")
    self.assertNotIn("nothing of yours", foot)
    self.assertEqual((r["commit"], self.item(r)["commit"]), (0, 0))
    self.git("wt", "checkout", "-q", "--detach", one)
    self.forget()
    self.answers(commits={0: [held(12, two, (one, two))]})
    r, _ = self.shows("git switch -c <name> keeps them", "red", code=1)
    self.assertEqual((r["commit"], self.item(r)["commit"]), (1, 1))

  def test_your_commit_on_top_of_a_merged_one(self):
    one, two = self.made(2)
    self.answers(commits={0: [held(12, one)]})
    self.shows("yours, on no branch", "red", code=1)

  def test_merged_into_another_branch_proves_nothing(self):
    oid, = self.made(1, SAM)
    self.answers(commits={0: [held(12, oid, base="feature/base")]})
    r, foot = self.shows("merged into feature/base in #12", None)
    self.assertIn("1 commit only in this folder, by Sam", foot)
    self.assertNotIn("in no merged", foot)
    self.assertFalse(self.item(r)["clear"])

  def test_the_pull_request_it_belongs_to_is_shown(self):
    one, two = self.made(2, SAM)
    self.git("wt", "checkout", "-q", "--detach", one)
    self.answers(commits={0: [held(11, two, (one, two), state="CLOSED"), held(12, two, (one, two), state="OPEN", fork=True)]})
    r, _ = self.shows("in no merged pull request", None)
    self.assertEqual((self.item(r)["pr"]["number"], self.item(r)["pr"]["state"]), (12, "open"))
    s = state([r], "plain")
    s.zoom(self.path)
    self.assertIn("#12", next(line for line in views.draw(s, 148, 39).text() if "wt detached" in line))

  def test_yours_in_a_merged_one_with_more_on_top_is_not_called_merged(self):
    one, two = self.made(2)
    self.git("wt", "checkout", "-q", "--detach", one)
    self.answers(commits={0: [held(12, two, (one, two))]})
    r, foot = self.shows("git switch -c <name> keeps them", "red", code=1)
    self.assertIsNone(self.item(r)["pr"])

  def test_only_who_shows_others_commits_asks_about_them(self):
    self.made(1, SAM)
    self.answers(commits={0: []})
    self.assertEqual(self.check(), 0)
    with contextlib.redirect_stdout(io.StringIO()):
      cli.main(["ls", self.path])
      self.assertFalse(os.path.exists(self.log))
      cli.main(["ls", "--json", self.path])
    self.assertTrue(os.path.exists(self.log))

  def test_a_merged_pull_request_of_a_fork(self):
    oid, = self.made()
    self.answers(commits={0: [held(12, oid, fork=True)]})
    self.shows("merged in #12", "green")

  def test_the_association_alone_is_not_believed(self):
    self.made()
    self.answers(commits={0: [held(12, "0" * 40, ("1" * 40,))]})
    self.shows("yours, on no branch", "red", code=1)

  def test_nor_is_it_for_the_commits_of_others(self):
    self.made(1, SAM)
    self.answers(commits={0: [held(12, "0" * 40, ("1" * 40,))]})
    r, _ = self.shows("in no merged pull request", None)
    self.assertFalse(self.item(r)["clear"])

  def test_landed_but_not_free_to_go(self):
    oid, = self.made(1, SAM)
    self.answers(commits={0: [held(12, oid)]})
    self.write("wt", "new")
    _, foot = self.shows("merged in #12", "yellow", code=1)
    self.assertNotIn("nothing of yours", foot)
    os.remove(os.path.join(self.at, "wt", "new"))
    self.git("app", "worktree", "lock", "../wt")
    r, _ = self.shows("merged in #12", None)
    self.assertEqual(r["other"], 0)

  def test_the_main_checkout_is_never_free_to_go(self):
    self.repo()
    self.git("app", "checkout", "-q", "--detach")
    oid = self.commit("app", "b", author=SAM)
    self.answers(commits={0: [held(12, oid)]})
    self.shows("merged in #12", None, name="app")

  def test_a_local_branch_holds_it(self):
    oid, = self.made()
    self.git("app", "branch", "keep", oid)
    self.shows("also on the branch keep", "red", code=1)

  def test_a_tag_holds_it(self):
    old, tip = self.made(2, SAM)
    blob = self.git("app", "rev-parse", "main:a")
    self.git("app", "tag", "file", blob)
    self.git("app", "tag", "-a", "v2", "-m", "x", tip)
    r, foot = self.shows("also in the tag v2", None)
    self.assertNotIn("only in this folder", foot)
    self.assertFalse(views.alone(self.item(r)))
    self.git("wt", "checkout", "-q", "--detach", old)
    self.shows("also in the tag v2", None)
    self.git("app", "tag", "v1", old)
    self.shows("also in the tag v1", None)  # its tip is the commit
    self.git("app", "branch", "keep", tip)
    self.shows("also on the branch keep", None)

  def test_yours_in_a_tag_too(self):
    self.made()
    self.git("app", "tag", "v1", self.git("wt", "rev-parse", "HEAD"))
    r, foot = self.shows("yours, on no branch: git switch -c <name> keeps them", "red", code=1)
    self.assertIn("also in the tag v1", foot)
    self.assertEqual((r["commit"], r["tags"]), (1, []))
    foot, _, _ = self.seen(r, w=50, h=40)
    self.assertIn("git switch -c <name> keeps them", foot)

  def test_a_second_worktree_holds_it(self):
    old, tip = self.made(2, SAM)
    self.detach("up", tip)
    self.shows("also in the worktree up", None)
    self.git("wt", "checkout", "-q", "--detach", old)
    r, _ = self.shows("also in the worktree up", None)
    self.assertFalse(views.alone(self.item(r)))
    self.shows("2 commits only in this folder, by Sam", None, name="up", r=r)  # the one below does not have it all
    self.detach("same", old)
    self.shows("also in the worktree same", None)

  def test_a_worktree_half_way_through_holds_nothing_for_long(self):
    oid, = self.made(1, SAM)
    self.detach("up", oid)
    self.git("up", "bisect", "start")
    self.shows("1 commit only in this folder, by Sam", None)

  def test_yours_on_no_branch(self):
    self.made()
    r, _ = self.shows("yours, on no branch: git switch -c <name> keeps them", "red", code=1)
    for w in (40, 46, 50, 62):
      foot, _, c = self.seen(r, w=w, tier="plain")
      self.assertIn("git switch -c <name> keeps them", foot, w)
      self.assertEqual(c.over, [])
    self.assertIn("on no branch: git", self.seen(r, w=50, tier="plain")[0])

  def test_others_in_no_merged_pull_request(self):
    self.made(3, SAM)
    self.answers(commits={0: []})
    r, foot = self.shows("3 commits only in this folder, by Sam, in no merged pull request", None)
    self.assertNotIn("in sync", foot)
    self.write("app", "new")  # nothing else puts the repo on the wall
    _, _, c = self.seen(self.look(), tier="plain")
    x, y = next((x, y) for y, row in enumerate(c.rows) for x in range(len(row)) if "".join(cell[0] for cell in row[x:x + 4]) == " W 3")
    self.assertTrue(c.rows[y][x + 3][4])  # italic
    foot = self.seen(r, w=50, tier="plain")[0]
    self.assertIn("3 commits only in this folder, by Sam", foot)
    self.assertIn("in no merged pull request", foot)

  def test_a_commit_github_does_not_know(self):
    self.made(1, SAM)
    self.answers(commits={0: None})
    self.shows("1 commit only in this folder, by Sam, in no merged pull request", None)

  def test_a_commit_github_failed_on_is_not_answered(self):
    self.made(1, SAM)
    os.environ["LIDLESS_GH"], self.log = fake.gh(self.top, {"data": {"r0": answer(commits={0: None})},
                                                            "errors": [{"type": "INTERNAL", "path": ["r0", "c0"]}]})
    _, foot = self.shows("1 commit only in this folder, by Sam", None)
    self.assertNotIn("pull request", foot)

  def test_a_list_that_is_null_is_not_answered(self):
    self.made(1, SAM)
    raw = answer()
    raw["c0"] = {"associatedPullRequests": None}
    os.environ["LIDLESS_GH"], self.log = fake.gh(self.top, {"data": {"r0": raw}})
    _, foot = self.shows("1 commit only in this folder, by Sam", None)
    self.assertNotIn("pull request", foot)

  def test_others_before_github_has_answered(self):
    self.made(1, SAM)
    self.commit("wt", "k", author=KIM)
    self.commit("wt", "s", author=SAM)
    self.commit("wt", "a2", author="A\u202ex <a@example.invalid>")
    r, foot = self.shows("4 commits only in this folder, by Sam and 2 others", None)
    self.assertNotIn("pull request", foot)


class Proof(Case):
  def test_the_next_answer_takes_it_back(self):
    oid, = self.made()
    r = self.look()
    before = r["commit"], r["other"], self.item(r)["commit"]

    def put(**k):
      data = github._digest(r, answer(**k))
      github.apply(r, data, github.recount(r, data))
      b = self.item(r)
      return (r["commit"], r["other"], b["commit"]), b["clear"], bool(b["merged"])

    self.assertEqual(put(commits={0: [held(12, oid)]}), ((0, 0, 0), True, True))
    self.assertEqual(put(commits={0: []}), (before, False, False))

  def test_an_old_answer_after_head_moved(self):
    one, = self.made(1, SAM)
    self.answers(commits={0: []})
    self.look()
    self.commit("wt", "g", author=SAM)
    r = repos.scan(repos.Found(self.path))
    said = github.known([r])[r["path"]]
    github.apply(r, said, github.recount(r, said))
    foot = self.seen(r)[0]
    self.assertIn("2 commits only in this folder, by Sam", foot)
    self.assertNotIn("pull request", foot)
    self.look()
    with open(self.log) as f:
      self.assertEqual(len(f.readlines()), 2)  # asked again

  def test_two_worktrees_on_one_commit_ask_once(self):
    oid, = self.made(1, SAM)
    self.detach("wt2", oid)
    self.answers(commits={0: [held(12, oid)]})
    r = self.look()
    self.assertEqual([self.item(r, n)["clear"] for n in ("wt", "wt2")], [True, True])
    with open(self.log + ".in") as f:
      self.assertEqual(f.read().count("object(oid:"), 1)

  def test_a_branch_and_a_worktree_share_it(self):
    oid, = self.made()
    self.git("app", "branch", "feature/x", oid)
    for k in ({"commits": {0: [held(12, oid)]}}, {"merged": {0: (12, oid)}}):
      r = repos.scan(repos.Found(self.path))
      data = github._digest(r, answer(**k))
      github.apply(r, data, github.recount(r, data))
      b = next(b for b in r["branches"] if b["name"] == "feature/x")
      self.assertEqual((b["clear"], self.item(r)["clear"], r["commit"], b["commit"], self.item(r)["commit"]), (True, True, 0, 0, 0), k)
      self.assertIn("from feature/x, merged in #12", self.seen(r)[0])

  def test_a_null_in_a_list_is_skipped(self):
    oid, = self.made(1, SAM)
    p = held(12, "0" * 40, (oid,))
    p["commits"]["nodes"].insert(0, None)
    self.answers(commits={0: [None, p]})
    self.assertTrue(self.item(self.look())["clear"])

  def test_of_two_starts_only_the_proven_one_goes(self):
    oid, = self.made()
    self.git("app", "branch", "feature/x", oid)
    stops(self, "wt", "rebase", "--exec", "false", "HEAD~1")
    self.commit("wt", "more")
    self.answers(branches={0: [fake.node(12, oid)]})
    r = self.look()
    self.assertEqual((r["commit"], self.item(r)["commit"], self.check()), (2, 2, 1))

  def test_what_the_branch_holds_stays_on_its_own_brick(self):
    done, = self.made()
    self.git("app", "branch", "feature/x", done)
    self.git("wt", "bisect", "start")  # the first start, which is proven
    self.git("wt", "checkout", "-q", "--detach", "main")
    first = self.commit("wt", "g0")
    self.commit("wt", "g1")
    stops(self, "wt", "rebase", "--exec", "false", "HEAD~1")  # the second
    self.git("wt", "checkout", "-q", "-b", "keep", first)
    self.answers(branches={0: [fake.node(12, done)]})
    r = self.look()
    self.assertEqual({b["name"]: b["commit"] for b in r["bricks"]}, {"main": 0, "feature/x": 0, "keep": 1, "wt": 1})

  def test_a_covered_start_of_a_rebase_is_neither_red_nor_green(self):
    oid, = self.made()
    self.git("app", "branch", "feature/x", oid)
    stops(self, "wt", "rebase", "--exec", "false", "HEAD~1")
    self.answers(branches={0: [fake.node(12, oid)]})
    r = self.look()
    b = self.item(r)
    self.assertEqual((b["commit"], views.tone(b), r["n"], self.check()), (0, None, 0, 0))

  def test_json_and_ls_agree(self):
    oid, = self.made(1, SAM)
    self.answers(commits={0: [held(12, oid)]})
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
      cli.main(["ls", "--json", self.path])
    self.assertEqual(json.loads(out.getvalue())["repos"][0]["other"], 0)

  def test_a_damaged_cache_entry_is_dropped(self):
    oid, = self.made()
    self.answers(commits={0: [held(12, oid)]})
    self.look()
    with open(github.cache_path()) as f:
      good = f.read()
    r = repos.scan(repos.Found(self.path))
    self.assertIn(r["path"], github.known([r]))
    unnamed = json.loads(good)["repos"][r["path"]]["data"]["commits"][oid][0]
    del unnamed["branch"]
    for bad in (None, [], {oid: 1}, {oid: [{}]}, {oid: [{"number": 1}]}, {oid: [unnamed]}):
      got = json.loads(good)
      data = got["repos"][r["path"]]["data"]
      if bad is None:
        del data["commits"]
      else:
        data["commits"] = bad
      with open(github.cache_path(), "w") as f:
        json.dump(got, f)
      self.assertEqual(github.known([r]), {}, bad)


class Bare(Case):
  def test_a_detached_worktree_and_a_detached_base(self):
    self.bare()
    self.path = os.path.join(self.at, "app")
    self.git("app", "worktree", "add", "-q", "--detach", "base", "main")
    self.git("app", "worktree", "add", "-q", "--detach", "rev", "main")
    a = self.commit("app/base", "b", author=SAM)
    b = self.commit("app/rev", "r")
    order = sorted([a, b])
    self.answers(commits={order.index(a): [held(12, a)], order.index(b): [held(13, b)]})
    r = self.look()
    self.assertEqual([(self.item(r, n)["clear"], self.item(r, n)["merged"]["number"]) for n in ("base", "rev")], [(False, 12), (True, 13)])
    self.assertEqual((r["commit"], self.check()), (0, 0))
    self.assertEqual([x["name"] for x in r["trees"] if x["main"]], ["base"])
