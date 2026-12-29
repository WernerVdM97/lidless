"""clean.py: what must stay stays, whatever else goes on in the repo, and in the trash. The way back is in `test_clean_back`."""
import os
import subprocess
import shutil
import time
import unittest
from unittest import mock

from lidless import clean, config, github, landed, remotes, repos

from .clone import DAY, URL, Case, Clone, TreeCase, pull
from .world import sh, stops


class Candidates(Case):
  def ask(self, c=None, data=None):
    r = repos.scan(repos.Found((c or self.c).d))
    proofs = landed.look(r)
    github.apply(r, data, github.recount(r, data, proofs), proofs)
    return {i["name"]: i for i in clean.candidates([r])}

  def test_a_squash_and_a_stash(self):
    c = self.c
    got = self.ask()
    self.assertEqual(set(got), {"topic", "stash@{1}"})
    at = c.rev("main~1")[:7]
    self.assertEqual(got["topic"], dict(c.branch("topic"), why="squashed into origin/main in " + at, exact=True))
    self.assertEqual(got["stash@{1}"]["oid"], c.stashes()[1])

  def test_the_weaker_proof_says_so(self):
    c = self.c
    c.g("checkout", "-qb", "part", "main~2")
    c.commit(1)
    with open(os.path.join(c.d, "own"), "w") as f:
      f.write("own\n")
    c.g("add", "own")
    c.g("commit", "-qm", "own")
    c.g("checkout", "-q", "main")
    c.g("checkout", "-q", "part", "--", "f")
    c.g("commit", "-qm", "half")
    c.g("checkout", "-q", "part", "--", "own")
    c.g("commit", "-qm", "other half")
    c.fetch("main")
    got = self.ask()["part"]
    self.assertEqual((got["why"], got["exact"]), ("every file reached origin/main", False))
    self.goes(got)

  def test_a_merged_pull_request(self):
    self.assertEqual(self.ask(data=self.merged())["topic"]["why"], "merged in #12")

  def test_one_that_only_moved_is_none(self):
    self.c.g("branch", "moved", "origin/main~1")
    self.c.g("branch", "-f", "moved", "origin/main")
    self.assertNotIn("moved", self.ask())

  def test_a_new_branch_is_none(self):
    c = self.c
    c.g("branch", "new", "main")
    self.assertNotIn("new", self.ask())
    self.land("side")
    c.g("branch", "newer", "side")
    for name in ("side", "newer"):  # nor when a pull request of its own name is merged there
      self.assertNotIn("newer", self.ask(data=self.merged(name=name, merge=c.rev("main"))))

  def land(self, name, *how):
    """A branch that plain git has merged."""
    c = self.c
    c.g("checkout", "-qb", name, "main")
    c.commit(60 + len(c.refs("refs/heads")))
    c.g("checkout", "-q", "main")
    c.g("merge", "-q", *(how or ("--no-ff", "-m", "merged")), name)
    c.fetch("main")

  def test_merged_with_plain_git(self):
    c = self.c
    self.land("side")
    self.land("quick", "--ff-only")
    c.fetch("main", develop=c.rev("quick~1"))
    got = self.ask()
    self.assertEqual({n: (got[n]["why"], got[n]["exact"]) for n in ("side", "quick")}, dict.fromkeys(("side", "quick"), ("merged into origin/main", True)))
    c.fetch(main=c.rev("main~2"), develop=c.rev("side"))
    self.assertEqual(self.ask()["side"]["why"], "merged into origin/develop")
    c.fetch("main")
    self.goes(c.branch("side"))
    self.goes(c.branch("quick"))

  def test_a_stack(self):
    c = self.c
    data = self.merged(base="feature/api", merge="1" * 40,
                       bases={"feature/api": {"oid": "", "pulls": [pull(14, "2" * 40, "main", c.rev("main~1"), commits=["1" * 40])]}})
    self.assertEqual(self.ask(data=data)["topic"]["why"], "merged in #12, with feature/api into main")
    self.goes()

  def test_a_proof_on_a_local_trunk_is_none(self):
    c = self.c
    c.fetch(main=c.rev("main~2"))
    r = repos.scan(repos.Found(c.d))
    self.assertTrue(landed.look(r)[c.rev("topic")]["local"])
    self.assertEqual(self.ask(), {})

  def test_a_checkout_and_an_error(self):
    self.c.g("checkout", "-q", "topic")
    self.assertNotIn("topic", self.ask())
    self.assertEqual(clean.candidates([repos.new_repo("/nowhere", "unread")]), [])


class Stays(Case):
  """One case for each rule, where something would be gone without it."""

  def test_it_would_go(self):
    self.goes()

  def test_the_tip_has_moved(self):
    item = self.c.branch("topic")
    self.c.g("checkout", "-q", "topic")
    self.c.commit(33, "only here")
    self.c.g("checkout", "-q", "main")
    self.stays("moved", item)
    self.c.g("branch", "-qD", "topic")
    self.stays("gone", item)

  def test_not_landed(self):
    self.c.g("checkout", "-q", "topic")
    self.c.commit(33, "only here")
    self.c.g("checkout", "-q", "main")
    self.stays("nothing shows that it has landed in origin/main")
    self.stays("nothing shows", self.c.stash(0))

  def test_the_base_was_put_back(self):
    self.c.fetch(main=self.c.rev("main~2"))
    self.stays("nothing shows")

  def test_only_on_a_local_trunk(self):
    self.c.g("branch", "develop", "main")
    self.c.fetch(main=self.c.rev("main~2"))
    self.stays("nothing shows")

  def test_the_kept_proofs_are_not_asked(self):
    r = repos.scan(repos.Found(self.c.d))
    landed.look(r)
    with mock.patch.object(landed, "look", side_effect=AssertionError), mock.patch.object(landed, "known", side_effect=AssertionError):
      self.goes()

  def test_the_base_is_gone(self):
    self.c.g("symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
    self.c.g("update-ref", "-d", "refs/remotes/origin/main")
    self.merged()
    self.stays("fetch first")

  def test_the_last_fetch(self):
    c = self.c
    for why, args in (("too old", {"age": DAY + 60}), ("of another remote", {"url": "https://example.com/fork/app"}), ("in the future", {"age": -DAY})):
      with self.subTest(why):
        c.fetch("main", **args)
        self.stays("fetch first")
    with self.subTest("of another branch only"):
      c.fetch(side=c.rev("main"))
      self.stays("fetch first")
    with self.subTest("of another commit"):
      c.fetch(main=c.rev("main~2"))
      c.g("update-ref", "refs/remotes/origin/main", "main")
      self.stays("fetch first")
    with self.subTest("failed"):
      open(os.path.join(c.d, ".git", "FETCH_HEAD"), "w").close()
      self.stays("fetch first")
    with self.subTest("none"):
      os.remove(os.path.join(c.d, ".git", "FETCH_HEAD"))
      self.stays("fetch first")
    with self.subTest("in a worktree"):
      t = self.tree("w", "--detach")
      c.fetch("main")
      os.rename(os.path.join(c.d, ".git", "FETCH_HEAD"), os.path.join(t.g("rev-parse", "--absolute-git-dir"), "FETCH_HEAD"))
      self.assertEqual(clean.check(c.d, c.branch("topic"), time.time())[0], "")

  def test_a_fetch_head_that_was_not_written_whole(self):
    c, path = self.c, os.path.join(self.c.d, ".git", "FETCH_HEAD")
    main = "%s\t\tbranch 'main' of %s\n" % (c.rev("main"), URL)
    fork = "%s\t\tbranch 'main' of https://example.com/fork/app\n" % c.rev("main~2")
    side, tag = ("%s\tnot-for-merge\t%s of %s\n" % (c.rev("main"), what, URL) for what in ("branch 'side'", "tag 'v1'"))
    pulled = "%s\tnot-for-merge\t'refs/pull/1/head' of %s\n" % (c.rev("main"), URL)
    for text, why in ((main + side + tag + pulled, ""), (main + fork, "fetch first"), (fork + main, "fetch first"), (main + side + main, "fetch first"),
                      (side + main, "fetch first"), (main + main, "fetch first"), (main + "what is this\n", "fetch first")):
      with open(path, "w") as f:
        f.write(text)
      self.assertRegex(clean.check(c.d, c.branch("topic"), time.time())[0], "^%s" % why if not why else why, text)

  def test_a_real_append(self):
    c, up, fork = self.c, os.path.join(self.top, "up.git"), os.path.join(self.top, "fork.git")
    for d in (up, fork):
      sh(self.top, "git", "clone", "-q", "--bare", c.d, d)
    c.g("config", "remote.origin.url", up)
    c.g("fetch", "-q")
    self.assertEqual(clean.check(c.d, c.branch("topic"), time.time())[0], "")
    os.utime(os.path.join(c.d, ".git", "FETCH_HEAD"), (time.time() - 9 * DAY,) * 2)
    self.stays("fetch first")
    c.g("fetch", "-q", "--append", fork, "main")
    self.stays("fetch first")

  def test_a_copy_of_the_clone(self):
    os.utime(os.path.join(self.c.d, ".git", "FETCH_HEAD"), (time.time() - 9 * DAY,) * 2)
    d = os.path.join(self.top, "copied")
    sh(self.top, "cp", "-R", self.c.d, d)
    self.stays("fetch first", c=Clone(d))
    if hasattr(os.stat(d), "st_birthtime"):  # written again since: by now that can be told
      os.utime(os.path.join(d, ".git", "FETCH_HEAD"), (time.time() + 30,) * 2)
      self.goes(c=Clone(d))

  def test_a_url_as_git_writes_it(self):
    for url, plain in (("git@example.com:acme/app.git", "example.com:acme/app"), ("https://me:pw@example.com/acme/app/", "https://example.com/acme/app"),
                       ("ssh://git@example.com:22/acme/app.git", "ssh://example.com:22/acme/app"), ("/srv/a@b/app.git", "/srv/a@b/app")):
      self.assertEqual(clean._plain(url), plain)

  def test_a_real_fetch_is_seen(self):
    c, up = self.c, os.path.join(self.top, "up.git")
    sh(self.top, "git", "clone", "-q", "--bare", c.d, up)
    c.g("config", "remote.origin.url", up)
    self.stays("fetch first")
    c.g("fetch", "-q")
    self.goes()

  def test_shallow(self):
    with open(os.path.join(self.c.d, ".git", "shallow"), "w") as f:
      f.write(self.c.rev("main~2") + "\n")
    self.stays("shallow")

  def test_a_trunk(self):
    c = self.c
    for name in ("develop", "dev", "Trunk"):
      c.g("branch", name, "topic")
      self.stays("trunk", c.branch(name))
    c.g("branch", "production", "topic")
    c.g("update-ref", "refs/remotes/origin/production", "topic")
    c.g("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/production")
    self.stays("trunk", c.branch("production"))

  def test_the_default_github_names(self):
    self.merged(default="topic")
    self.stays("trunk")

  def test_a_default_nobody_knows(self):
    self.c.g("symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
    self.stays("default branch of origin is not known")

  def test_checked_out(self):
    self.c.g("checkout", "-q", "topic")
    self.stays("checked out in the clone itself")
    self.c.g("checkout", "-q", "main")
    t = self.tree("w", "topic")
    self.stays("checked out in worktree w")
    self.stays("checked out in worktree w", c=t)
    shutil.rmtree(t.d)  # git calls it prunable
    self.stays("checked out in worktree w")
    os.remove(os.path.join(self.c.d, ".git", "worktrees", "w", "gitdir"))  # and now it leaves it out
    self.assertNotIn("topic", self.c.g("worktree", "list"))
    self.stays("checked out in worktree w")

  def test_checked_out_in_other_letters(self):
    self.c.g("symbolic-ref", "HEAD", "refs/heads/TOPIC")
    self.stays("checked out")

  def test_checked_out_in_the_other_unicode_form(self):
    c, tip = self.c, self.c.rev("topic")
    c.g("config", "core.precomposeunicode", "false")
    c.g("update-ref", "refs/heads/caf\u00e9", tip)
    with open(os.path.join(c.d, ".git", "HEAD"), "w", encoding="utf-8") as f:
      f.write("ref: refs/heads/cafe\u0301\n")
    self.stays("checked out", {"repo": c.d, "kind": "branch", "name": "caf\u00e9", "oid": tip})

  def test_another_git_is_at_work(self):
    t = self.tree("w", "--detach")
    for folder, where in ((os.path.join(self.c.d, ".git"), "the clone itself"), (t.g("rev-parse", "--absolute-git-dir"), "worktree w")):
      path = os.path.join(folder, "index.lock")
      open(path, "w").close()
      self.stays("at work in %s" % where)
      self.stays("at work in %s" % where, self.c.stash(1))
      os.remove(path)

  def test_a_symbolic_ref_of_a_worktree(self):
    self.tree("w", "--detach").g("symbolic-ref", "refs/worktree/deep/cur", "refs/heads/topic")
    self.stays("refs/worktree/deep/cur of worktree w points at it")

  def test_refs_in_a_reftable(self):
    os.mkdir(os.path.join(self.c.d, ".git", "reftable"))
    self.stays("in a reftable")

  def test_no_remote(self):
    self.c.g("remote", "remove", "origin")
    self.stays("the clone has no remote")
    self.stays("the clone has no remote", self.c.stash(1))

  def test_a_checkout_elsewhere(self):
    d = os.path.join(self.top, "elsewhere")
    os.makedirs(d)
    self.c.g("config", "core.worktree", d)
    self.stays("^git stash wants a checkout, and none", self.c.stash(1))

  def test_a_name_in_other_letters(self):
    c = self.c
    c.g("pack-refs", "--all")
    with open(os.path.join(c.d, ".git", "packed-refs"), "a") as f:
      f.write("%s refs/heads/topiC\n" % c.rev("topic"))
    self.stays("upper and lower case")

  def test_the_base_of_a_bare_clone(self):
    c = self.bare()
    base = Clone(os.path.join(c.d, "base"))
    base.g("checkout", "-q", "topic")
    self.stays("checked out in worktree base", c=c)
    base.g("checkout", "-q", "main")
    c.g("symbolic-ref", "HEAD", "refs/heads/topic")
    self.stays("checked out in the clone itself", c=c)

  def test_a_rebase_will_return_to_it(self):
    t = self.tree("w", "topic")
    stops(mock.Mock(at=self.top), "w", "rebase", "--force-rebase", "--exec", "false", "HEAD~2")
    self.stays("the rebase in worktree w will return to it")
    t.g("rebase", "--abort")
    t.g("checkout", "-q", "--detach")
    self.goes()

  def test_a_rebase_will_move_it(self):
    self.tree("w", "-b", "upper", "topic")
    folder = os.path.join(self.c.d, ".git", "worktrees", "w", "rebase-merge")
    os.makedirs(folder)
    for name, text in (("head-name", "refs/heads/upper"), ("orig-head", self.c.rev("topic")), ("update-refs", "refs/heads/topic\n%s\n%s" % (self.c.rev("topic"), "0" * 40))):
      with open(os.path.join(folder, name), "w") as f:
        f.write(text + "\n")
    self.stays("the rebase in worktree w will move it")

  def test_a_bisect_will_return_to_it(self):
    t = self.tree("w", "topic")
    t.g("bisect", "start", "HEAD", "HEAD~2")
    t.g("checkout", "-q", "--detach")
    self.stays("the bisect in worktree w will return to it")

  def test_a_merge_of_it(self):
    t = self.tree("w", "-b", "side", "main~2")
    t.g("merge", "-q", "--no-commit", "--no-ff", "topic")
    self.stays("the merge of it in worktree w")

  def test_a_state_that_cannot_be_read(self):
    folder = os.path.join(self.c.d, ".git", "rebase-merge")
    os.makedirs(folder)
    self.stays("cannot make sense of")

  def test_symbolic_refs(self):
    c = self.c
    c.g("symbolic-ref", "refs/heads/alias", "refs/heads/topic")
    self.stays("it is a symbolic ref", c.branch("alias"))
    self.stays("refs/heads/alias points at it")

  def test_an_upstream(self):
    self.c.g("branch", "upper", "topic")
    self.c.g("config", "branch.upper.remote", ".")
    self.c.g("config", "branch.upper.merge", "refs/heads/topic")
    self.stays("upper tracks it")

  def test_a_new_branch(self):
    c = self.c
    c.g("branch", "new", "main~1")
    self.stays("may be new", c.branch("new"))
    # one that a merge brought in stands beside the line of main
    c.g("checkout", "-qb", "side", "main~1")
    c.commit(15)
    c.g("checkout", "-q", "main")
    c.g("merge", "-q", "--no-ff", "-m", "merged", "side")
    c.fetch("main")
    self.goes(c.branch("side"))
    c.g("branch", "newer", "main^2")
    self.stays("may be new", c.branch("newer"))
    self.merged(name="side", oid=c.rev("newer"), merge=c.rev("main"))  # of another branch on this commit
    self.stays("may be new", c.branch("newer"))
    self.merged(name="newer", merge=c.rev("main"))
    self.goes(c.branch("newer"))

  def told(self, heads, off={}, at=60, url=None, path=None):
    """What origin said when lidless fetched, see remotes.py."""
    url = url or self.c.g("remote", "get-url", "origin")
    remotes.keep({"path": path or self.c.d, "remotes": [{"name": "origin", "at": time.time() - at, "sign": repos.sign(url), "heads": heads, "tags": {}, "off": off}]})

  def test_a_fetch_by_lidless_counts(self):
    c = self.c
    path, main = os.path.join(c.d, ".git", "FETCH_HEAD"), c.rev("origin/main")
    open(path, "w").close()  # act.py writes no more than its time
    self.stays("no fetch", c.branch("topic"))
    self.told({"main": c.rev("main~1")})
    self.stays("no fetch", c.branch("topic"))  # it is elsewhere by now
    self.told({"main": main}, url="https://example.com/other")
    self.stays("no fetch", c.branch("topic"))
    self.told({"main": main}, at=2 * DAY)
    self.stays("no fetch", c.branch("topic"))
    self.told({"main": main})
    self.goes(c.branch("topic"))

  def test_a_clone_known_by_a_link(self):
    c, link = self.c, os.path.join(self.top, "link")
    os.symlink(c.d, link)
    open(os.path.join(c.d, ".git", "FETCH_HEAD"), "w").close()
    self.told({"main": c.rev("origin/main")}, path=link)
    self.assertEqual(clean.check(link, c.branch("topic"), time.time())[0], "")

  def test_what_the_remote_denied_is_no_trunk(self):
    """The time of FETCH_HEAD is new after a fetch by lidless, what it says is not."""
    c, ref = self.c, "refs/remotes/origin/main"
    main = c.rev(ref)
    for has in ("", c.rev("main~1")):
      self.told({"main": has} if has else {}, {ref: [main, has]})
      self.stays("no fetch", c.branch("topic"))
    self.told({}, {ref: [c.rev("main~1"), ""]})  # a git fetch since has moved it
    self.goes(c.branch("topic"))

  def test_an_answer_that_was_denied_since_is_no_trunk(self):
    """The heads of the last whole answer, and a newer one that says the trunk is gone."""
    c, ref = self.c, "refs/remotes/origin/main"
    main = c.rev(ref)
    open(os.path.join(c.d, ".git", "FETCH_HEAD"), "w").close()
    self.told({"main": main}, {ref: [main, ""]})
    self.stays("no fetch", c.branch("topic"))
    self.told({"main": main}, {ref: [c.rev("main~1"), ""]})  # it has moved here since
    self.goes(c.branch("topic"))

  def test_what_was_denied_holds_at_any_age(self):
    """The newer "gone" is kept under the time of the answer before it, which may be days old."""
    c, ref = self.c, "refs/remotes/origin/main"
    main = c.rev(ref)
    r = clean._open(c.d)
    self.assertEqual(clean._seen(r, time.time()), {"main"})
    for url, seen in ((None, set()), ("https://example.com/other", {"main"})):
      self.told({"main": main}, {ref: [main, ""]}, at=2 * DAY, url=url)
      self.assertEqual(clean._seen(r, time.time()), seen)

  def weaker(self):
    """side is squashed into main; every version of its file was on develop, which alone the last fetch saw."""
    c = self.c
    c.g("checkout", "-qb", "side", "main~1")
    c.commit(100)
    c.commit(110)
    c.g("branch", "develop", "main~1")
    c.g("checkout", "-q", "main")
    c.g("merge", "-q", "--squash", "side")
    c.g("commit", "-qm", "squash side")
    c.g("checkout", "-q", "develop")
    c.g("checkout", "-q", "side", "--", "f")
    c.edit(111, "x")
    c.g("commit", "-qam", "odd")
    c.g("checkout", "-q", "side", "--", "f")
    c.g("commit", "-qm", "the version itself")
    c.g("checkout", "-q", "main")
    c.fetch("develop", "main")
    c.fetch("develop")
    return c.branch("side")

  def test_the_kind_of_proof(self):
    c = self.c
    self.assertEqual(clean.check(c.d, c.branch("topic"), time.time()), ("", True))
    item = self.weaker()
    self.assertEqual(clean.check(c.d, item, time.time()), ("", False))
    got, = self.remove(dict(item, exact=True))
    self.assertFalse(got["done"])
    self.assertIn("its proof is weaker by now", got["why"])
    self.assertEqual((c.rev("side"), clean.trash(c.d)), (item["oid"], []))
    got, = self.remove(dict(item, exact=False))
    self.assertTrue(got["done"])

  def test_a_stash_whose_proof_got_weaker(self):
    c, real = self.c, landed.prove_stashes
    weak = lambda *a: {oid: dict(proof, kind="content") for oid, proof in real(*a).items()}
    with mock.patch.object(landed, "prove_stashes", weak):
      got, = self.remove(dict(c.stash(1), exact=True))
      self.assertIn("its proof is weaker by now", got["why"])
      self.assertEqual((len(c.stashes()), clean.trash(c.d)), (2, []))
      self.assertTrue(self.remove(dict(c.stash(1), exact=False))[0]["done"])

  def test_one_that_only_moved_may_be_new(self):
    c = self.c
    moves = {"forwarded": lambda: c.g("merge", "-q", "--ff-only", "origin/main"), "reset": lambda: c.g("reset", "-q", "--hard", "origin/main"),
             "pointed": lambda: c.g("update-ref", "refs/heads/pointed", "origin/main")}
    for name, move in moves.items():
      with self.subTest(name):
        c.g("checkout", "-qb", name, "origin/main~1")
        move()
        c.g("checkout", "-qf", "main")
        self.stays("may be new", c.branch(name))

  def test_one_whose_creation_has_expired(self):
    c = self.c
    c.g("branch", "old", "origin/main~1")
    c.g("branch", "-f", "old", "origin/main")
    path = os.path.join(c.d, ".git", "logs", "refs", "heads", "old")
    with open(path) as f:
      lines = f.readlines()
    with open(path, "w") as f:
      f.writelines(lines[1:])
    self.stays("may be new", c.branch("old"))

  def test_a_trunk_that_was_pushed_since_the_fetch(self):
    """What has landed there may go after a fetch, and the reason says so. It is not about a trunk that never had it."""
    c = self.c
    c.g("checkout", "-qb", "dev", "main")
    c.g("checkout", "-qb", "side")
    c.commit(15)
    c.g("checkout", "-q", "dev")
    c.g("merge", "-q", "--no-ff", "-m", "merged", "side")
    c.edit(25)
    c.g("stash", "push", "-qm", "in dev")
    c.commit(25)
    c.g("checkout", "-q", "main")
    c.g("update-ref", "refs/remotes/origin/dev", "dev")  # as a push does
    c.g("update-ref", "refs/remotes/origin/develop", "main~1")
    for item in (c.branch("side"), c.stash()):
      self.stays("^origin/dev has it, but no fetch of the last 24 hours saw that as it is here: fetch first", item)
    c.g("branch", "work", "side")
    c.g("checkout", "-q", "work")
    c.commit(28)
    c.g("checkout", "-q", "main")
    self.stays("nothing shows that it has landed in origin/main$", c.branch("work"))
    self.told({"main": c.rev("main")}, {"refs/remotes/origin/dev": [c.rev("dev"), ""]})
    self.stays("^origin/dev has it, but the remote does not have that as it is here", c.branch("side"))
    c.fetch("main", "dev")
    self.told({"main": c.rev("main"), "dev": c.rev("dev")})
    self.goes(c.branch("side"))
    self.goes(c.stash())

  def test_one_that_was_fast_forwarded(self):
    c = self.c
    c.g("checkout", "-qb", "quick", "main")
    c.commit(15)
    c.g("checkout", "-q", "main")
    c.g("merge", "-q", "--ff-only", "quick")
    c.commit(16)
    c.fetch("main")
    log = os.path.join(c.d, ".git", "logs", "refs", "heads", "quick")
    os.rename(log, log + "-away")
    self.stays("may be new", c.branch("quick"))
    open(log, "w").close()
    self.stays("may be new", c.branch("quick"))
    os.rename(log + "-away", log)
    self.goes(c.branch("quick"))

  def test_one_from_the_remote_is_not_new(self):
    c = self.c
    c.g("checkout", "-qb", "side", "main~1")
    c.commit(15)
    c.g("checkout", "-q", "main")
    c.g("merge", "-q", "--no-ff", "-m", "merged", "side")
    c.fetch("main", "side")
    c.g("branch", "-qD", "side")
    c.g("branch", "-q", "side", "origin/side")
    self.goes(c.branch("side"))

  def test_a_merged_pull_request(self):
    c = self.c
    c.g("checkout", "-q", "topic")
    c.commit(33, "changed in review")
    c.g("checkout", "-q", "main")
    self.merged(oid=c.rev("topic~1"))
    self.stays("nothing shows")  # of the commit before
    self.merged(base="feature/lower", merge="1" * 40)
    self.stays("nothing shows")
    self.merged()
    self.goes()

  def test_a_merge_that_the_trunk_no_longer_has(self):
    """The trunk was put back by force, and the fetch knows."""
    c = self.c
    c.g("checkout", "-q", "topic")
    c.commit(33, "changed in review")
    c.g("checkout", "-q", "main")
    self.merged()
    c.fetch(main=c.rev("main~2"), url="https://github.com/acme/app")
    self.stays("^it was merged in #12, but origin/main does not have it: fetch, or look why$")
    c.fetch("main", url="https://github.com/acme/app")
    self.merged(merge="")
    self.stays("merged in #12, but origin/main does not have it")
    self.merged(merge="1" * 40)
    self.stays("merged in #12, but origin/main does not have it")
    c.fetch("main", develop=c.rev("main~2"), url="https://github.com/acme/app")
    self.merged(base="develop", merge="1" * 40)
    self.stays("merged in #12, but origin/develop does not have it")

  def test_a_stack(self):
    c = self.c
    c.g("checkout", "-q", "topic")
    c.commit(33, "changed in review")
    c.g("checkout", "-q", "main")
    one, two = "1" * 40, "2" * 40
    top = lambda merge, **k: {"feature/api": {"oid": "", "pulls": [pull(14, two, "main", merge, **dict({"commits": [one]}, **k))]}}
    for bases, why in ((top(two), "merged in #12, with feature/api, but origin/main does not have it"), ({}, "nothing shows"),
                       (top(c.rev("main~1"), commits=[]), "nothing shows"), (top(c.rev("main~1"), state="closed"), "nothing shows")):
      self.merged(base="feature/api", merge=one, bases=bases)
      self.stays(why)
    self.merged(base="feature/api", merge=one, bases=top(c.rev("main~1")))
    self.goes()

  def test_a_stack_that_git_sees_in_the_trunk(self):
    c = self.c
    c.g("checkout", "-q", "topic")
    c.commit(33, "changed in review")
    c.g("checkout", "-q", "main")
    self.merged(base="feature/api", merge=c.rev("main~1"))
    self.goes()

  def test_a_remote_that_fetches_into_the_trash(self):
    c = self.c
    c.g("config", "remote.copy.url", "https://example.com/copy")
    for spec in ("+refs/*:refs/*", "+*:*", "+refs/l*:refs/l*", "refs/heads/*:refs/lidless/copy/*", "refs/heads/x:refs/lidless/trash/x"):
      c.g("config", "remote.copy.fetch", spec)
      self.stays("where the backup would be")
    for spec in ("refs/heads/*:refs/copy/*", "refs/heads/main", "^refs/heads/x"):
      c.g("config", "remote.copy.fetch", spec)
      self.assertEqual(clean.check(c.d, c.branch("topic"), time.time())[0], "")

  def test_no_repo_and_no_such_kind(self):
    self.assertIn("no git repo", clean.check(self.top, self.c.branch("topic"), time.time())[0])
    self.stays("only branches, stashes and worktrees", dict(self.c.branch("topic"), kind="tag"))

  def test_an_autostash_or_a_stash_that_is_gone(self):
    self.stays("gone", dict(self.c.stash(1), oid=""))
    item = self.c.stash(1)
    self.c.g("stash", "drop", "-q", "stash@{1}")
    self.stays("gone", item)


class Races(Case):
  """Another session does something between two steps."""

  def move(self):
    c = self.c
    oid = c.g("commit-tree", "topic^{tree}", "-p", "topic", "-m", "only here")
    c.g("update-ref", "refs/heads/topic", oid)
    return oid

  def test_the_tip_moves(self):
    c = self.c
    for step in ("_loose", "_claim"):
      with self.subTest(step), self.during(step, self.move):
        got, = self.remove(c.branch("topic"))
        self.assertIn("but expected", got["why"])
        self.assertEqual(c.g("log", "-1", "--format=%s", "topic"), "only here")
        self.assertEqual(clean.trash(c.d), [])
      c.g("update-ref", "refs/heads/topic", "topic~1")

  def test_the_tip_goes_and_comes_back(self):
    def act():
      kept.append(self.move())
      c.g("update-ref", "refs/heads/topic", "topic~1")
    c, kept = self.c, []
    with self.during("_claim", act):
      got, = self.remove(c.branch("topic"))
    self.assertIn("moved", got["why"])
    self.goes()
    self.assertIn(kept[0], c.held())

  def test_the_base_moves(self):
    c = self.c
    with self.during("_claim", lambda: c.g("update-ref", "refs/remotes/origin/main", "main~2")):
      got, = self.remove(c.branch("topic"))
    self.assertIn("refs/remotes/origin/main", got["why"])
    self.assertFalse(got["done"])
    c.fetch("main")
    with self.during("_claim", lambda: c.g("update-ref", "refs/remotes/origin/main", "main~2")):
      got, = self.remove(c.stash(1))
    self.assertFalse(got["done"])
    self.assertEqual((len(c.stashes()), clean.trash(c.d)), (2, []))

  def test_a_checkout_is_made(self):
    for n in (1, 2):  # before the last look, and in the moment after it
      t = self.tree("w%d" % n, "--detach", "topic")
      with self.subTest(n), self.during("_held", lambda: t.g("symbolic-ref", "HEAD", "refs/heads/topic"), n, True):
        before = self.c.config()
        got, = self.remove(self.c.branch("topic"))
        self.assertFalse(got["done"])
        self.assertRegex(got["why"], "^checked out in worktree w%d%s$" % (n, "" if n == 1 else "; it was put back, .* in the trash"))
        self.assertEqual(sh(os.path.join(self.top, "w%d" % n), "git", "status", "--porcelain"), "")
        self.assertEqual(self.c.config(), before)
      self.c.g("worktree", "remove", t.d)

  def test_a_checkout_begins(self):
    lock = os.path.join(self.c.d, ".git", "index.lock")
    for item in (self.c.branch("topic"), self.c.stash(1)):
      with self.during("_claim", lambda: open(lock, "w").close()):
        got, = self.remove(item)
      self.assertFalse(got["done"])
      self.assertIn("at work in the clone itself", got["why"])
      os.remove(lock)
    self.assertEqual((len(self.c.stashes()), clean.trash(self.c.d)), (2, []))

  def test_an_upstream_is_made(self):
    c = self.c
    with self.during("_claim", lambda: c.g("branch", "-q", "--track", "child", "topic")):
      got, = self.remove(c.branch("topic"))
    self.assertEqual((got["done"], got["why"]), (False, "child tracks it as its upstream"))

  def push(self):
    self.c.edit(35, "of another session")
    self.c.g("stash", "push", "-qm", "of another session")

  def test_a_stash_is_pushed(self):
    c = self.c
    keep, done = c.stashes()
    with self.during("_act", self.push):
      got, = self.remove(c.stash(1))
    self.assertFalse(got["done"])
    self.assertIn("was put back on top", got["why"])
    self.assertEqual((len(c.stashes()), {keep, done} < set(c.stashes())), (3, True))
    self.goes(next(c.stash(n) for n in range(3) if c.stashes()[n] == done))

  def test_a_new_one_goes_by_mistake(self):
    """What was made a moment ago is in no list we have read, and it is what git takes."""
    c = self.c
    c.g("stash", "drop", "-q", "stash@{0}")
    c.g("checkout", "-q", "main~2")
    c.edit(20)
    c.g("stash", "push", "-qm", "third")
    c.g("checkout", "-q", "main")
    old = c.stashes()
    with self.during("_act", self.push):
      got = self.remove(c.stash(0), c.stash(1))
    self.assertEqual([i["done"] for i in got], [False, False])  # and there it stops
    self.assertLess(set(old), set(c.stashes()))
    self.assertIn("stash@", c.g("stash", "list", "--grep-reflog=of another session"))

  def test_a_stash_is_dropped(self):
    c, before = self.c, self.c.stashes()
    with self.during("_act", lambda: c.g("stash", "drop", "-q", "stash@{0}")):
      got, = self.remove(c.stash(1))
    self.assertFalse(got["done"])
    self.assertEqual(c.stashes(), before[1:])  # what was dropped on purpose does not come back
    self.assertNotIn("went instead", got["why"])
    c = self.c = self.copy("other")
    item = c.stash(1)
    with self.during("_drop", lambda: c.g("stash", "drop", "-q", "stash@{1}")):
      got, = self.remove(item)
    self.assertEqual((got["done"], got["why"]), (False, "it is gone already"))
    self.assertIn(item["oid"], c.held())
    c = self.c = self.copy("third")
    item = c.stash(1)
    with self.during("_trunks", lambda: c.g("stash", "drop", "-q", "stash@{1}")):  # between two looks of the check
      self.assertEqual(clean.check(c.d, item, time.time())[0], "it is gone already")

  def test_git_is_killed_after_it_has_dropped_the_wrong_one(self):
    c, before, real = self.c, self.c.stashes(), clean._act
    calls = []

    def act(*args):
      calls.append(1)
      if len(calls) == 1:
        self.push()
        real(*args)
        return -9, ""
      return real(*args)
    with mock.patch.object(clean, "_act", act):
      got, = self.remove(c.stash(1))
    self.assertFalse(got["done"])
    self.assertLess(set(before), set(c.stashes()))

  def test_a_stash_is_pushed_on_the_last_one(self):
    c = self.c
    c.g("stash", "drop", "-q")
    with self.during("_transact", self.push, 2):
      got, = self.remove(c.stash(0))
    self.assertIn("but expected", got["why"])
    self.assertEqual(len(c.stashes()), 2)

  def test_a_lock_of_another_git(self):
    c, before = self.c, self.c.refs()
    for name in ("refs/heads/topic.lock", "packed-refs.lock"):
      with self.subTest(name):
        c.g("pack-refs", "--all")
        path = os.path.join(c.d, ".git", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
        got, = self.remove(c.branch("topic"))
        self.assertIn("File exists", got["why"])
        self.assertEqual(c.refs(), before)
        os.remove(path)
    open(os.path.join(c.d, ".git", "refs", "stash.lock"), "w").close()
    got, = self.remove(c.stash(1))
    self.assertFalse(got["done"])
    self.assertEqual(len(c.stashes()), 2)


class Trash(Case):
  def test_only_what_is_old_and_named(self):
    c, now = self.c, time.time()
    got = clean.remove(c.d, [c.branch("topic"), c.stash(1)], now)
    self.assertTrue(all(i["done"] for i in got))
    stamp = lambda age: time.strftime("%Y%m%d-%H%M%S", time.gmtime(now - age))
    c.g("update-ref", "refs/lidless/trash/%s/branch/feature/x/y" % stamp(31 * DAY), "main")
    c.g("update-ref", "refs/lidless/trash/%s/reflog/%s" % (stamp(31 * DAY), c.rev("main~1")), "main~1")
    c.g("update-ref", "refs/lidless/trash/%s/branch/feature/x" % stamp(32 * DAY), "main")
    c.g("update-ref", "refs/lidless/trash/by-hand/branch/z", "main")
    entries = {e["name"]: e for e in clean.trash(c.d)}
    self.assertEqual(len(entries), 5)
    self.assertAlmostEqual(entries["feature/x/y"]["age"], 31 * DAY, delta=30)
    self.assertIsNone(entries["z"]["age"])
    before = c.refs()
    for name, why in (("topic", "it is not older than 30 days"), ("z", "its age is not known, as lidless did not make its folder")):
      got, = clean.empty(c.d, [dict(entries[name], at=0, age=99 * DAY)], now)
      self.assertEqual((got["done"], got["why"]), (False, why))
    self.assertEqual(clean.empty(c.d, [dict(entries["feature/x"], oid=c.rev("topic@{0}") if "refs/heads/topic" in before else "0" * 40)], now)[0]["done"], False)
    self.assertEqual(clean.empty(c.d, [], now), [])
    self.assertEqual(c.refs(), before)
    got, = clean.empty(c.d, [entries["feature/x/y"]], now)
    self.assertTrue(got["done"])
    self.assertEqual({ref for ref in before if ref not in c.refs()}, {ref for ref, _ in entries["feature/x/y"]["refs"]})
    self.assertEqual(len(entries["feature/x/y"]["refs"]), 2)
    later = clean.empty(c.d, [entries["topic"]], now + 31 * DAY)
    self.assertTrue(later[0]["done"])
    self.assertEqual(len(os.listdir(os.path.join(c.d, ".git", "lidless", "trash"))), 1)
    self.assertIn("not in the trash", clean.restore(c.d, entries["topic"])["why"])

  def test_a_symbolic_ref_in_there_goes_alone(self):
    c = self.c
    c.g("symbolic-ref", "refs/lidless/trash/20200101-000000/branch/x", "refs/heads/topic")
    entry, = clean.trash(c.d)
    self.assertTrue(clean.empty(c.d, [entry], time.time())[0]["done"])
    self.assertEqual(clean.trash(c.d), [])
    self.assertIn("refs/heads/topic", c.refs())

  def test_a_name_beside_an_old_one_below_it(self):
    c = self.c
    c.g("update-ref", "refs/lidless/trash/20200101-000000/branch/feature/x/y", "main")
    c.g("branch", "feature/x", "topic")
    self.goes(c.branch("feature/x"))
    self.assertEqual(len(clean.trash(c.d)), 2)

  def test_gc_leaves_it(self):
    c, tip, draft = self.c, self.c.rev("topic"), self.c.rev("topic@{1}")
    stash = c.stash(1)
    self.assertTrue(all(i["done"] for i in self.remove(c.branch("topic"), stash)))
    c.g("reflog", "expire", "--expire=now", "--all")
    c.g("gc", "-q", "--prune=now")
    for oid in (tip, draft, stash["oid"]):
      self.assertEqual(c.g("cat-file", "-t", oid), "commit")
    self.assertTrue(clean.restore(c.d, next(e for e in clean.trash(c.d) if e["kind"] == "branch"))["done"])
    self.assertIn("branch.topic.remote=origin", c.config())


class Trees(TreeCase):
  """A worktree stays wherever something would be gone that the question did not name and no backup holds."""

  def stays_tree(self, why, item, c=None, near=()):
    c = c or self.c
    before, there = c.refs(), os.path.lexists(item["name"])
    self.assertRegex(clean.check(c.d, item, time.time(), near)[0], why)
    got, = clean.remove(c.d, [item], time.time(), near)
    self.assertEqual((got["done"], got["undo"]), (False, ""))
    self.assertRegex(got["why"], why)
    self.assertEqual((c.refs(), os.path.lexists(item["name"])), (before, there))

  def test_it_would_go(self):
    for c, t, item in self.layouts():
      before = c.refs("refs/heads")
      self.assertEqual(clean.check(c.d, item, time.time()), ("", True))
      got, = clean.remove(c.d, [item], time.time())
      self.assertEqual((got["done"], got["why"]), (True, ""))
      self.assertTrue(got["undo"])
      self.assertFalse(os.path.exists(t.d))
      self.assertNotIn(item["name"], self.listed(c))
      self.assertEqual(c.refs("refs/heads"), before)
      self.assertEqual(sorted(ref.split("/")[4] for ref in c.refs("refs/lidless")), ["tree"])

  def test_the_main_checkout(self):
    self.c.g("checkout", "-q", "--detach", "topic")
    self.stays_tree("main checkout", self.item(self.c))

  def test_one_of_another_clone(self):
    other = self.copy("other")
    self.stays_tree("no worktree of this clone", self.item(self.add(c=other), other))

  def test_locked(self):
    t = self.add()
    self.c.g("worktree", "lock", "--reason", "on a stick", t.d)
    self.stays_tree("^it is locked: on a stick$", self.item(t))

  def test_moved(self):
    t = self.add()
    item = self.item(t)
    t.g("checkout", "-q", "--detach", "main")
    self.stays_tree("it has moved", item)
    t.g("checkout", "-q", "topic")
    self.stays_tree("it has moved", item)  # on the commit, but on a branch now
    self.c.g("worktree", "move", t.d, t.d + "-new")
    self.stays_tree("gone or moved", item)

  def test_a_link_in_its_place(self):
    t = self.add()
    item = self.item(t)
    os.rename(t.d, t.d + "-new")
    os.symlink(t.d + "-new", t.d)
    self.stays_tree("gone or moved", item)

  def test_not_finished(self):
    t = self.add("wt", "topic")
    t.g("merge", "-q", "--no-commit", "--no-ff", "-s", "ours", "main")
    self.stays_tree("not finished", self.item(t))

  def test_edits_and_new_files(self):
    for n, change in enumerate((lambda t: self.put(t.d, "f"), lambda t: self.put(t.d, "new"),
                                lambda t: (t.g("update-index", "--assume-unchanged", "f"), self.put(t.d, "f")))):
      t = self.add("wt%d" % n)
      item = self.item(t)
      change(t)
      self.c.g("config", "status.showUntrackedFiles", "no")
      self.stays_tree("edits or new files", item)

  def test_submodules(self):
    t = self.add()
    os.makedirs(os.path.join(t.g("rev-parse", "--absolute-git-dir"), "modules"))
    self.stays_tree("submodules", self.item(t))

  def test_a_ref_of_its_own(self):
    t = self.add()
    t.g("update-ref", "refs/worktree/x", "main")
    self.stays_tree("a ref of its own, refs/worktree/x", self.item(t))

  def test_a_repo_in_a_folder_of_the_index(self):
    t = self.add("wt", "topic")
    self.put(t.d, "lib/code")
    t.g("add", "lib")
    t.g("commit", "-qm", "lib")
    t.g("init", "-q", "lib")
    self.c.fetch("main", "topic")
    self.merged_into_main(t)
    self.stays_tree("lib/.git", self.item(t))

  def merged_into_main(self, t):
    """All of its HEAD squashed into origin/main."""
    was = self.c.rev("origin/main")
    self.c.fetch(main=self.c.g("commit-tree", "-p", was, "-m", "squash", t.g("rev-parse", "HEAD^{tree}")))

  def test_a_worktree_or_a_repo_below(self):
    t = self.add()
    self.ignore(".claude/", "vendor/")
    inner = self.add("wt/.claude/in", at="main")
    self.stays_tree("the worktree .claude/in is in it: look at that one first", self.item(t, goes=[".claude/"]))
    self.stays_tree("the worktree .claude/in is in it", self.item(t, goes=[".claude/"]), near=[inner.d])
    self.c.g("worktree", "remove", inner.d)
    t.g("init", "-q", "docs/x")  # below no ignored name, so nothing would name it
    with mock.patch.object(repos, "changes", lambda d: []):
      self.stays_tree("docs/x is a repo", self.item(t, goes=[".claude/"]), near=[os.path.join(t.d, "docs", "x")])

  def test_a_clone_below_an_ignored_name_that_the_scan_knows(self):
    t = self.add()
    self.ignore("vendor/")
    t.g("init", "-q", "vendor/x")
    at, near = os.path.join(t.d, "vendor", "x"), [os.path.join(t.d, "vendor", "x")]
    item = self.item(t, goes=["vendor/"])
    self.assertEqual(clean.check(self.c.d, item, time.time(), near)[0], "")  # a warning, not a block
    got, = clean.remove(self.c.d, [item], time.time(), near)
    self.assertEqual(got["why"], "a git repo has changed since the question: vendor/x")
    marks = {p["path"]: p["mark"] for p in clean.look(t.d, ["vendor/"], 60)[1]}
    got, = clean.remove(self.c.d, [dict(item, repos=marks)], time.time(), near)
    self.assertEqual((got["done"], os.path.exists(at)), (True, False))

  def test_moved_by_hand(self):
    t = self.add()
    item = self.item(t)
    os.rename(t.d, t.d + "-new")
    self.stays_tree("no worktree of this clone, or was moved by hand", dict(item, name=t.d + "-new"))

  def test_a_trunk_by_the_default_of_the_remote(self):
    self.c.g("branch", "release", "topic")
    self.c.g("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/release")
    self.c.fetch("main", release=self.c.rev("origin/main"))
    self.stays_tree("on a trunk, release", self.item(self.add("wt", "release")))

  def test_a_submodule_that_is_filled_in(self):
    t = self.add()
    with mock.patch.object(clean, "_links", lambda d: ["sub"]):
      self.put(t.d, "sub/.git", "gitdir: /nowhere\n")
      with mock.patch.object(repos, "changes", lambda d: []):
        self.stays_tree("has submodules", self.item(t))

  def test_weaker_at_each_look(self):
    for nth in (1, 2):
      with self.subTest(look=nth):
        self.c = self.copy("w%d" % nth)
        t = self.add("wt%d" % nth)
        item, real, seen = self.item(t), clean._landed, []

        def landed(*a):
          seen.append(1)
          why, base, exact = real(*a)
          return why, base, exact and len(seen) != nth
        with mock.patch.object(clean, "_landed", landed):
          got, = clean.remove(self.c.d, [item], time.time())
        self.assertEqual((got["done"], len(seen), os.path.isdir(t.d)), (False, nth, True))
        self.assertIn("weaker", got["why"])
        self.assertEqual(clean.trash(self.c.d), [])

  def test_a_new_name_before_the_backup(self):
    self.ignore("*.env")
    t = self.add()
    self.put(t.d, "a.env")
    with mock.patch.object(clean, "_claim", side_effect=AssertionError("a backup was begun")):
      got, = clean.remove(self.c.d, [self.item(t)], time.time())
    self.assertEqual(got["why"], "new since the question: a.env")

  def test_a_link_to_the_main_checkout_into_the_folder(self):
    self.ignore("*.env", "conf")
    t = self.add()
    self.put(t.d, "conf/a.env")
    os.symlink(os.path.join(t.d, "conf"), os.path.join(self.c.d, "conf"))  # no copy: it is that very file
    got = clean.worktree(dict(self.item(t), path=t.d, main=False), self.c.d)
    self.assertIn("conf/", got["goes"])
    self.assertFalse(clean._copy(os.path.join(t.d, "conf", "a.env"), os.path.join(self.c.d, "conf", "a.env"), t.d))

  def test_no_name_that_holds_another_and_every_ignored_file_below_one(self):
    t = self.add()
    self.ignore("node_modules/", "*.env", "data/*")
    for name in ("packages/x/node_modules/a/b", "packages/s.env", "packages/x/t.env", "data/h", "data/i/j", "p/q/r.env", "p/q/plain.env"):
      self.put(t.d, name)
    names = clean._goes(t.d, "", [])
    self.assertEqual([n for n in names if n.endswith("/") and any(m != n and m.startswith(n) for m in names)], [])
    files = [f for f in t.g("ls-files", "-o", "-i", "--exclude-standard").split("\n") if f]
    self.assertEqual([f for f in files if not any(f == n or n.endswith("/") and f.startswith(n) for n in names)], [])

  def test_sparse_patterns_of_its_own_alone(self):
    self.c.g("config", "core.sparseCheckout", "true")
    t = self.add()
    self.put(t.g("rev-parse", "--absolute-git-dir"), "info/sparse-checkout", "/*\n")
    self.stays_tree("settings of its own", self.item(t))

  def test_sparse_once_and_whole_again(self):
    t = self.add()
    t.g("sparse-checkout", "set", "--no-cone", "/f")
    t.g("sparse-checkout", "disable")
    self.assertEqual(clean.check(self.c.d, self.item(t), time.time())[0], "")

  def test_commits_that_only_a_ref_in_the_admin_folder_names(self):
    t = self.add()
    admin = t.g("rev-parse", "--absolute-git-dir")
    make = lambda m: t.g("commit-tree", "-p", "HEAD", "-m", m, "HEAD^{tree}")
    saved, fetched = make("saved"), make("fetched")
    before = make("before")
    t.g("update-ref", "SAVED_HEAD", saved)
    t.g("update-ref", "ORIG_HEAD", before)
    self.put(admin, "FETCH_HEAD", fetched + "\t\tbranch 'x' of https://example.com/acme/app\n")
    self.assertTrue(clean.remove(self.c.d, [self.item(t)], time.time())[0]["done"])
    self.assertLessEqual({saved, fetched, before}, self.c.held())

  def test_the_undo_in_interactive_shells_with_a_bang(self):
    self.c = self.copy("app!b")
    t = self.add("w!t", "topic")
    got, = clean.remove(self.c.d, [self.item(t)], time.time())
    shells = [[s] + flags + ["-i"] for s, flags in (("/bin/sh", []), ("/bin/dash", []), ("/bin/bash", ["--norc"]), ("/bin/zsh", ["-f"])) if os.path.exists(s)]
    for shell in shells:
      with self.subTest(shell[0]):
        p = subprocess.run(shell, input=(got["undo"] + "\nexit\n").encode(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           env=dict(os.environ, HISTFILE="/dev/null"), start_new_session=True, timeout=60)
        self.assertEqual(os.path.isdir(t.d) and t.g("symbolic-ref", "HEAD"), "refs/heads/topic", p.stdout.decode())
        self.c.g("worktree", "remove", t.d)

  def test_put_back_detached_where_the_branch_will_not_do(self):
    name = "0123456789" * 4
    self.c.g("update-ref", "refs/heads/" + name, "topic")
    t = self.add("wt", at="main")
    t.g("symbolic-ref", "HEAD", "refs/heads/" + name)
    t.g("reset", "-q", "--hard")
    oid = t.rev("HEAD")
    self.assertTrue(clean.remove(self.c.d, [self.item(t)], time.time())[0]["done"])
    got = clean.restore(self.c.d, clean.trash(self.c.d)[0])
    self.assertTrue(got["done"], got)
    self.assertEqual(t.rev("HEAD"), oid)

  def test_unreadable(self):
    t = self.add()
    with mock.patch.object(repos, "changes", side_effect=repos.GitError("odd")):
      self.stays_tree("cannot be told: odd", self.item(t))

  def test_another_git_at_work(self):
    t = self.add()
    for name in ("index.lock", "HEAD.lock"):
      lock = self.put(t.g("rev-parse", "--absolute-git-dir"), name, "")
      self.stays_tree("another git is at work in it.*" + name, self.item(t))
      self.assertTrue(os.path.exists(lock))  # it is not ours to take away
      os.remove(lock)

  def test_settings_of_its_own(self):
    self.c.g("config", "extensions.worktreeConfig", "true")
    self.c.g("config", "--worktree", "user.name", "Me")
    t = self.add()
    self.assertEqual(clean.check(self.c.d, self.item(t), time.time())[0], "")  # what a new one gets too
    t.g("config", "--worktree", "user.email", "other@example.invalid")
    self.stays_tree("settings of its own", self.item(t))

  def test_sparse(self):
    t = self.add()
    t.g("sparse-checkout", "set", "--no-cone", "/f")
    self.stays_tree("settings of its own", self.item(t))

  def test_not_landed(self):
    t = self.add("wt", "topic")
    t.commit(33, "only here")
    self.stays_tree("nothing shows that it has landed", self.item(t))

  def test_a_branch_that_may_be_new(self):
    self.c.g("branch", "new", "main")
    self.stays_tree("may be new", self.item(self.add("wt", "new")))

  def test_on_a_trunk(self):
    self.c.g("checkout", "-q", "topic")
    self.stays_tree("on a trunk, main", self.item(self.add("wt", "main")))

  def test_barred_and_weaker(self):
    t = self.add()
    item = self.item(t)
    self.c.fetch("main", age=2 * DAY)
    self.stays_tree(clean.FETCH_FIRST, item)
    self.c.fetch("main")
    with mock.patch.object(clean, "_landed", lambda r, i, data, now: ("", ("refs/remotes/origin/main", self.c.rev("origin/main")), False)):
      got, = clean.remove(self.c.d, [item], time.time())
    self.assertIn("weaker", got["why"])
    self.assertTrue(os.path.exists(t.d))

  def test_the_repo_lies_in_its_folder(self):
    t = self.add()
    self.ignore("store/")
    store = os.path.join(t.d, "store")
    os.rename(self.c.common(), store)
    for at, git in ((self.c.d, store), (t.d, store + "/worktrees/wt")):
      with open(os.path.join(at, ".git"), "w") as f:
        f.write("gitdir: %s\n" % git)
    self.stays_tree("the repo itself lies in its folder", self.item(t, goes=["store/"]))

  def test_an_ignored_name_the_question_did_not_have(self):
    t = self.add()
    self.ignore("*.env", "log/")
    self.put(t.d, "a.env")
    self.put(t.d, "log/x")
    before = self.c.refs()
    for goes, new in (([], "a.env, log/"), (["log/"], "a.env")):
      got, = clean.remove(self.c.d, [self.item(t, goes=goes)], time.time())
      self.assertEqual((got["done"], got["why"]), (False, "new since the question: " + new))
    self.assertEqual((self.c.refs(), clean.trash(self.c.d), os.path.exists(t.d)), (before, [], True))
    got, = clean.remove(self.c.d, [self.item(t, goes=["a.env", "log/"])], time.time())
    self.assertEqual((got["done"], os.path.exists(t.d)), (True, False))

  def test_a_copy_of_what_the_main_checkout_has(self):
    t = self.add()
    self.ignore("*.env")
    self.put(t.d, "a.env")
    self.put(self.c.d, "a.env")
    other = self.add("other")
    self.put(other.d, "a.env")
    got, = clean.remove(self.c.d, [self.item(t, main=other.d)], time.time())  # only the main checkout counts
    self.assertEqual(got["why"], "new since the question: a.env")
    self.assertTrue(clean.remove(self.c.d, [self.item(t)], time.time())[0]["done"])


class HeldByAPull(TreeCase):
  """A detached worktree on a commit of others that a merged pull request holds, though it is not its last one."""

  def setUp(self):
    super().setUp()
    c = self.c
    c.g("checkout", "-qb", "sam", "main~2")
    c.commit(5, "of Sam", "--author=Sam <sam@example.com>")
    self.oid = c.commit(33, "changed in review", "--author=Sam <sam@example.com>")
    c.g("checkout", "-q", "main")
    self.t = self.add(at="sam")

  def said(self, **k):
    """What GitHub said last time of the commit the worktree stands on."""
    p = dict(pull(12, "9" * 40, "main", self.c.rev("main~1"), branch="feature/x"), **k)
    data = self.merged(name="another", oid="8" * 40)
    data["branches"], data["commits"] = {}, {self.oid: [p]}
    r = repos.scan(repos.Found(self.c.d))
    github._save({r["path"]: {"at": time.time(), "for": github._signature(r), "tips": github._tips(r), "head": "", "stood": {}, "data": data}})

  def why(self):
    return clean.check(self.c.d, self.item(self.t), time.time())

  def test_it_goes_as_the_page_says(self):
    self.assertIn("nothing shows that it has landed", self.why()[0])
    self.said()
    self.assertEqual(self.why(), ("", True))
    got, = clean.remove(self.c.d, [self.item(self.t)], time.time())
    self.assertEqual((got["done"], got["why"], os.path.exists(self.t.d)), (True, "", False))
    self.c.g("branch", "-D", "sam")
    self.assertIn(self.oid, self.c.held())

  def test_not_with_a_commit_of_yours(self):
    self.said()
    self.c.g("config", "user.email", "sam@example.com")
    self.assertIn("nothing shows that it has landed", self.why()[0])

  def test_not_while_the_trunk_as_fetched_does_not_have_it(self):
    for k, why in (({"merge": "1" * 40}, "it was merged in #12, but origin/main does not have it"), ({"merge": ""}, "origin/main does not have it"),
                   ({"state": "closed"}, "nothing shows"), ({"base": "feature/lower", "merge": "1" * 40}, "nothing shows")):
      with self.subTest(k):
        self.said(**k)
        self.assertIn(why, self.why()[0])

  def test_not_on_a_branch(self):
    self.said()
    t = self.add("on", "sam")
    self.assertIn("nothing shows that it has landed", clean.check(self.c.d, self.item(t), time.time())[0])


class TreeRaces(TreeCase):
  """Another session does something between two steps. `_claim` follows the first look, `_act` is git removing."""

  def go(self, step, act, item, after=False):
    with self.during(step, act, after=after):
      got, = clean.remove(self.c.d, [item], time.time())
    return got

  def held_back(self, t, got):
    """The worktree is there as it was, and no lock of ours."""
    self.assertEqual((got["done"], got["undo"], os.path.isdir(t.d)), (False, "", True), got)
    admin = t.g("rev-parse", "--absolute-git-dir")
    self.assertEqual([f for f in os.listdir(admin) if f.endswith(".lock")], [])

  def acts(self, t):
    return {"an edit": (lambda: self.put(t.d, "f"), "edits or new files"),
            "a commit": (lambda: t.g("commit", "-q", "--allow-empty", "-m", "late"), "moved"),
            "an ignored file": (lambda: self.put(t.d, "late.env"), "new since the question: late.env"),
            "a lock": (lambda: self.c.g("worktree", "lock", t.d), "locked"),
            "the branch": (lambda: self.c.g("update-ref", "refs/heads/topic", "main"), "moved|but expected"),
            "another in its place": (lambda: (self.c.g("worktree", "remove", t.d), self.add(os.path.basename(t.d), at="main")), "moved")}

  def test_after_the_first_look(self):
    for n, what in enumerate(self.acts(self.c)):
      for after in (False, True):
        with self.subTest(what, after=after):
          self.c = self.copy("a%d%d" % (n, after))
          self.ignore("*.env")
          t = self.add("wt%d%d" % (n, after), "topic" if what == "the branch" else "")
          act, why = self.acts(t)[what]
          got = self.go("_claim", act, self.item(t), after)
          self.assertFalse(got["done"], got)
          self.assertRegex(got["why"], why)
          self.assertTrue(os.path.isdir(t.d))

  def test_nobody_commits_between_the_last_look_and_git(self):
    t = self.add()
    item, failed = self.item(t), []

    def act():
      for args in (("commit", "-q", "--allow-empty", "-m", "late"), ("checkout", "-q", "main~1"), ("update-ref", "HEAD", "main"),
                   ("update-index", "--force-remove", "f")):
        try:
          t.g(*args)
        except AssertionError as e:
          failed.append("lock" in str(e))
    got = self.go("_act", act, item)
    self.assertEqual((failed, got["done"]), ([True] * 4, True))

  def test_git_refuses_what_came_late(self):
    for n, (what, why) in enumerate((("an edit", "modified or untracked"), ("a lock", "locked"), ("the branch", "modified or untracked"))):
      with self.subTest(what):
        self.c = self.copy("g%d" % n)
        t = self.add("wt%d" % n, "topic" if what == "the branch" else "")
        got = self.go("_act", self.acts(t)[what][0], self.item(t))
        self.held_back(t, got)
        self.assertIn(why, got["why"])
        self.assertIn("a backup is in the trash", got["why"])
        self.assertEqual([e["kind"] for e in clean.trash(self.c.d)], ["tree"])

  def test_replaced_between_the_last_look_and_git(self):
    t = self.add()
    item, oid = self.item(t), self.c.rev("topic")

    def act():
      self.c.g("worktree", "remove", "--force", t.d)
      self.add("wt", at="main")
      self.put(t.d, "f")
    got = self.go("_act", act, item)
    self.assertFalse(got["done"])
    with open(os.path.join(t.d, "f")) as f:
      self.assertEqual(f.read(), "mine\n")
    self.assertEqual([e["oid"] for e in clean.trash(self.c.d)], [oid])

  def test_an_ignored_file_that_comes_at_the_very_last_goes(self):
    """A known gap: git has no way to hold it back."""
    self.ignore("*.env")
    t = self.add()
    self.assertTrue(self.go("_act", lambda: self.put(t.d, "late.env"), self.item(t))["done"])

  def test_a_commit_before_the_backup_leaves_none(self):
    t = self.add()
    got = self.go("_claim", lambda: t.g("commit", "-q", "--allow-empty", "-m", "late"), self.item(t))
    self.held_back(t, got)
    self.assertEqual(clean.trash(self.c.d), [])

  def test_a_trunk_that_moves_on_before_the_backup(self):
    t = self.add()
    more = self.c.g("commit-tree", "-p", self.c.rev("origin/main"), "-m", "on", "origin/main^{tree}")
    got = self.go("_claim", lambda: self.c.fetch(main=more), self.item(t))
    self.held_back(t, got)
    self.assertIn("but expected", got["why"])

  def test_the_branch_is_held_while_the_backup_is_made(self):
    t, real, tried = self.add("wt", "topic"), clean._left, []

    def left(*args):
      if len(tried) == 1:
        try:
          self.c.g("update-ref", "refs/heads/topic", "main")
          tried.append("moved")
        except AssertionError as e:
          tried.append("lock" in str(e))
      else:
        tried.append(None)
      return real(*args)
    item = self.item(t)
    with mock.patch.object(clean, "_left", left):
      got, = clean.remove(self.c.d, [item], time.time())
    self.assertEqual((tried[1], got["done"]), (True, True), got)

  def test_what_only_the_reflog_got_since_the_backup(self):
    t = self.add()

    def act():
      t.g("commit", "-q", "--allow-empty", "-m", "late")
      t.g("reset", "-q", "--hard", "HEAD~1")
    got = self.go("_hold", act, self.item(t))
    self.held_back(t, got)
    self.assertEqual(got["why"], "it has moved since; a backup is in the trash")
    self.assertEqual(len(clean.trash(self.c.d)), 1)

  def test_a_lock_of_another_is_not_taken(self):
    lock = self.put(self.top, "HEAD.lock", "")
    with self.assertRaisesRegex(repos.GitError, "another git is at work in it: HEAD.lock"):
      clean._hold(self.top)
    self.assertEqual((os.path.exists(lock), os.path.exists(os.path.join(self.top, "index.lock"))), (True, False))

  def test_a_new_file_at_the_last_moment_where_status_hides_them(self):
    self.c.g("config", "status.showUntrackedFiles", "no")
    t = self.add()
    got = self.go("_act", lambda: self.put(t.d, "new"), self.item(t))
    self.held_back(t, got)
    self.assertIn("modified or untracked", got["why"])

  def test_what_is_said_of_a_folder_that_is_not_as_git_left_it(self):
    for n, (act, done, why) in enumerate(((lambda t: shutil.rmtree(t.d) or (1, "odd"), True, "git still lists it: git worktree remove takes it off the list"),
                                          (lambda t: (0, ""), True, "there is something in its folder again"))):
      with self.subTest(why):
        self.c = self.copy("s%d" % n)
        t = self.add("wt%d" % n)
        with mock.patch.object(clean, "_act", lambda *a: act(t)):
          got, = clean.remove(self.c.d, [self.item(t)], time.time())
        self.assertEqual((got["done"], got["why"]), (done, why))

  def test_put_back_only_when_it_is_there(self):
    t = self.add()
    self.assertTrue(clean.remove(self.c.d, [self.item(t)], time.time())[0]["done"])
    with mock.patch.object(clean, "_act", lambda *a: (0, "")):
      got = clean.restore(self.c.d, clean.trash(self.c.d)[0])
    self.assertEqual((got["done"], got["why"]), (False, "git did not make it"))

  def test_nested_work_made_after_the_first_look(self):
    self.ignore("tmp/")
    t = self.add()
    d = os.path.join(t.d, "tmp", "probe")
    self.c.g("clone", "-q", self.c.d, d)
    item = self.item(t, goes=["tmp/"], repos={p["path"]: p["mark"] for p in clean.look(t.d, ["tmp/"], 60)[1]})
    got = self.go("_claim", lambda: Clone(d).commit(1), item)
    self.held_back(t, got)
    self.assertIn("a git repo has changed since the question: tmp/probe", got["why"])

  def test_moved_at_the_very_last(self):
    t = self.add()
    got = self.go("_act", lambda: self.c.g("worktree", "move", t.d, t.d + "-new"), self.item(t))
    self.assertEqual((got["done"], got["undo"], os.path.isdir(t.d + "-new")), (False, "", True), got)
    self.assertIn("it was moved to %s-new" % t.d, got["why"])

  def test_moved_and_written_down_as_a_relative_path(self):
    """As git may do from 2.48 on."""
    t = self.add()
    item, admin = self.item(t), t.g("rev-parse", "--absolute-git-dir")
    os.rename(t.d, t.d + "-new")
    self.put(admin, "gitdir", os.path.relpath(t.d + "-new/.git", admin) + "\n")
    got = clean._removed(item, t.d, admin, 128, "said", "undo")
    self.assertEqual((got["done"], got["why"].split(",")[0]), (False, "it was moved to %s-new" % t.d))

  def test_ctrl_c_while_git_runs(self):
    t = self.add()
    admin, real, seen = t.g("rev-parse", "--absolute-git-dir"), clean._lines, []

    def lines(p):
      if "remove" in p.args and not seen:
        seen.append(p)
        raise KeyboardInterrupt
      return real(p)
    release = clean._release

    def done(held):
      seen.append(seen[0].poll())
      release(held)
    with mock.patch.object(clean, "_lines", lines), mock.patch.object(clean, "_release", done):
      with self.assertRaises(KeyboardInterrupt):
        clean.remove(self.c.d, [self.item(t)], time.time())
    self.assertEqual(seen[1:], [0])  # git had ended by the time the locks went

  def test_no_release_when_git_has_done_it(self):
    t = self.add()
    with mock.patch.object(clean, "_release") as release:
      self.assertTrue(clean.remove(self.c.d, [self.item(t)], time.time())[0]["done"])
    self.assertEqual([c.args for c in release.call_args_list], [([],)])

  def test_a_lock_that_is_not_ours_by_its_time(self):
    held = clean._hold(self.top)
    path = held[0][0]
    os.utime(path, ns=(1, 1))  # as a lock of another that got the same number
    clean._release(held)
    self.assertEqual([os.path.exists(p) for p, _ in held], [True, False])

  def test_git_is_killed_before_it_begins(self):
    t = self.add()
    with mock.patch.object(clean, "_act", lambda *a: (-9, "")):
      got, = clean.remove(self.c.d, [self.item(t)], time.time())
    self.held_back(t, got)
    self.assertRegex(got["why"], "git was killed.*a backup is in the trash")

  def test_git_says_no(self):
    t = self.add()
    with mock.patch.object(clean, "_act", lambda *a: (128, "fatal: no")):
      got, = clean.remove(self.c.d, [self.item(t)], time.time())
    self.held_back(t, got)
    self.assertEqual(got["why"], "fatal: no; a backup is in the trash")

  @unittest.skipIf(os.geteuid() == 0, "root may write anywhere")
  def test_git_stops_half_way(self):
    self.ignore("log/")
    t = self.add()
    self.put(t.d, "log/x")
    at = os.path.join(t.d, "log")
    os.chmod(at, 0o500)
    self.addCleanup(lambda: os.path.isdir(at) and os.chmod(at, 0o700))
    got, = clean.remove(self.c.d, [self.item(t, goes=["log/"])], time.time())
    self.assertEqual((got["done"], got["undo"]), (False, ""))
    self.assertRegex(got["why"], "git stopped half way: part of it is left in .*a backup is in the trash")
    self.assertTrue(os.path.exists(os.path.join(at, "x")))
    self.assertEqual(len(clean.trash(self.c.d)), 1)


class Nested(TreeCase):
  """A repo below an ignored name is named before it goes."""

  def setUp(self):
    super().setUp()
    self.ignore("tmp/", "vendor/", "node_modules/")
    self.t = self.add()

  def clone(self, name="tmp/probe"):
    at = os.path.join(self.t.d, name)
    self.c.g("clone", "-q", self.c.d, at)
    return Clone(at)

  def init(self, name="tmp/probe"):
    at = os.path.join(self.t.d, name)
    self.c.g("init", "-q", "-b", "main", at)
    return Clone(at)

  def marks(self, *names):
    return {r["path"]: r["mark"] for r in self.look(*names)}

  def look(self, *names, seconds=60):
    return clean.look(self.t.d, list(names or ["tmp/"]), seconds)[1]

  def said(self, *names):
    return {r["path"]: r["what"] for r in self.look(*names)}

  def stays_for(self, path, why="a git repo has changed since the question: ", goes=("tmp/",), repos={}):
    got, = clean.remove(self.c.d, [self.item(self.t, goes=list(goes), repos=repos)], time.time())
    self.assertEqual((got["done"], got["why"]), (False, why + path))
    self.assertEqual((os.path.isdir(self.t.d), clean.trash(self.c.d)), (True, []))

  def named_then_goes(self, what, path="tmp/probe", goes=("tmp/",)):
    self.assertEqual(self.said(*goes), {path: what})
    self.stays_for(path, goes=goes)
    got, = clean.remove(self.c.d, [self.item(self.t, goes=list(goes), repos=self.marks(*goes))], time.time())
    self.assertEqual((got["done"], got["why"], os.path.exists(self.t.d)), (True, "", False))

  def test_a_commit_of_its_own(self):
    probe = self.clone()
    probe.commit(1)
    probe.commit(2)
    self.named_then_goes("2 commits on no remote")

  def test_one_right_in_a_folder_of_which_only_the_content_is_ignored(self):
    """git names what is in the folder, and the folder itself is dropped as the outer name of that."""
    self.ignore("data/*")
    for name, ruin in (("no HEAD", lambda d: os.remove(os.path.join(d, ".git", "HEAD"))),
                       ("points at nothing", lambda d: (shutil.rmtree(os.path.join(d, ".git")), self.put(d, ".git", "gitdir: /gone\n")))):
      with self.subTest(name):
        probe = self.clone("data")
        probe.commit(1)
        ruin(probe.d)
        goes = clean._goes(self.t.d, "", [])
        self.assertNotIn("data/", goes)
        self.assertEqual(self.said(*goes), {"data": "cannot be read"})
        self.stays_for("data", "whether a git repo with work of its own is there cannot be told: ", goes=goes)
        shutil.rmtree(probe.d)
    self.c.g("clone", "-q", "--bare", self.c.d, os.path.join(self.t.d, "data"))
    goes = clean._goes(self.t.d, "", [])
    self.assertIn("data", self.said(*goes))

  def test_a_bare_repo_in_a_bare_repo(self):
    self.c.g("init", "-q", "--bare", os.path.join(self.t.d, "tmp/out.git"))
    self.c.g("clone", "-q", "--bare", self.c.d, os.path.join(self.t.d, "tmp/out.git/in.git"))
    self.assertEqual(set(self.said()), {"tmp/out.git", "tmp/out.git/in.git"})

  def test_a_remote_whose_folder_is_gone(self):
    probe = self.clone()
    for url in ("/gone/away.git", "file:///gone/away.git", "../gone.git"):
      probe.g("remote", "set-url", "origin", url)
      self.assertRegex(self.said()["tmp/probe"], "no remote$", url)
    probe.g("remote", "set-url", "origin", "https://example.com/acme/app.git")
    self.assertEqual(self.said(), {"tmp/probe": "all of it is on its remote"})
    up = os.path.join(os.path.realpath(self.top), "a b")
    self.c.g("clone", "-q", "--bare", self.c.d, up)
    for host in ("", "localhost"):
      probe.g("remote", "set-url", "origin", "file://" + host + up.replace(" ", "%20"))
      self.assertEqual(self.said(), {"tmp/probe": "all of it is on its remote"}, host)

  def test_a_remote_without_an_address(self):
    probe = self.init()
    probe.g("config", "remote.origin.fetch", "+refs/pull/*/head:refs/remotes/origin/pr/*")
    self.assertEqual(self.said(), {"tmp/probe": "no remote"})

  def test_an_ignored_file_made_during_the_last_look_at_the_repos(self):
    probe = self.clone()
    self.ignore("tmp/", "*.env")
    with self.during("_found", lambda: self.put(self.t.d, "late.env"), n=2, after=True):
      got, = clean.remove(self.c.d, [self.item(self.t, goes=["tmp/"], repos=self.marks())], time.time())
    self.assertEqual((got["done"], got["why"], os.path.exists(probe.d)), (False, "new since the question: late.env", True))

  def test_only_a_stash(self):
    probe = self.clone()
    probe.edit(1)
    probe.g("stash", "push", "-q")
    self.named_then_goes("a stash")

  def test_only_a_tag(self):
    probe = self.clone()
    probe.g("tag", "keep", probe.g("commit-tree", "-p", "HEAD", "-m", "x", "HEAD^{tree}"))
    self.named_then_goes("1 commit on no remote")

  def test_nothing_of_its_own(self):
    self.clone()
    self.named_then_goes("all of it is on its remote")

  def test_without_a_remote(self):
    probe = self.init()
    self.put(probe.d, "a")
    probe.g("add", "a")
    probe.g("commit", "-qm", "a")
    self.named_then_goes("1 commit, no remote")

  def test_an_empty_one(self):
    self.init()
    self.named_then_goes("no remote")

  def test_edits(self):
    probe = self.clone()
    probe.edit(1)
    self.named_then_goes("edits in 1 file")

  def test_files_that_status_does_not_look_at(self):
    probe = self.clone()
    probe.g("update-index", "--assume-unchanged", "f")
    self.assertEqual(self.said(), {"tmp/probe": "files that status does not look at"})

  def test_a_submodule_on_another_commit(self):
    probe = self.clone()
    probe.g("-c", "protocol.file.allow=always", "submodule", "add", "-q", self.c.d, "sub")
    probe.g("commit", "-qm", "sub")
    probe.g("update-ref", "refs/remotes/origin/main", "HEAD")
    Clone(os.path.join(probe.d, "sub")).g("checkout", "-q", "--detach", "HEAD~1")
    self.assertEqual(self.said()["tmp/probe"], "edits in 1 file")

  def test_a_file_that_is_skipped_but_there(self):
    probe = self.clone()
    probe.g("update-index", "--skip-worktree", "f")
    self.assertEqual(self.said(), {"tmp/probe": "files that status does not look at"})

  def test_a_filter_that_cannot_be_switched_off(self):
    self.clone().g("config", "filter.a=b.clean", "false")
    self.assertEqual(self.said(), {"tmp/probe": "cannot be read"})

  def test_notes_and_what_git_keeps_for_itself(self):
    probe = self.clone()
    probe.g("notes", "add", "-m", "note")
    for ref in ("refs/original/refs/heads/main", "refs/prefetch/x"):
      probe.g("update-ref", ref, probe.g("commit-tree", "-p", "HEAD", "-m", "x", "HEAD^{tree}"))
    self.assertEqual(self.said(), {"tmp/probe": "all of it is on its remote"})

  def test_a_gem_that_bundler_has_rewritten(self):
    name = "vendor/bundle/ruby/3.0/bundler/gems/x-1a2b"
    gem = self.clone(name)
    self.put(gem.d, "x.gemspec", "as written\n")
    gem.g("add", "x.gemspec")
    gem.g("commit", "-qm", "spec")
    gem.g("update-ref", "refs/remotes/origin/main", "HEAD")
    self.put(gem.d, "x.gemspec", "by bundler\n")
    self.assertEqual(self.said("vendor/"), {})
    gem.edit(1)
    self.assertEqual(self.said("vendor/"), {name: "edits in 2 files"})

  def test_two_levels_deep_and_the_name_itself(self):
    self.clone("tmp/a/b/probe").commit(1)
    self.init("vendor")
    self.assertEqual(self.said("tmp/", "vendor/"), {"tmp/a/b/probe": "1 commit on no remote", "vendor": "no remote"})

  def test_a_link_to_a_repo_elsewhere(self):
    other = self.copy("other")
    os.makedirs(os.path.join(self.t.d, "tmp"))
    os.symlink(other.d, os.path.join(self.t.d, "tmp", "away"))
    self.assertEqual(self.said(), {})

  def test_one_that_comes_after_the_question(self):
    self.put(self.t.d, "tmp/x")
    self.assertEqual(self.said(), {})
    self.init()
    self.stays_for("tmp/probe")

  def test_one_without_work_that_gets_some(self):
    probe = self.clone()
    marks = self.marks()
    probe.commit(1)
    self.stays_for("tmp/probe", repos=marks)

  def changed(self, path="tmp/probe", goes=("tmp/",), *acts):
    """Each of the acts keeps a worktree whose question was before it."""
    for act in acts:
      marks = self.marks(*goes)
      act()
      self.stays_for(path, goes=goes, repos=marks)

  def test_more_work_since_the_question(self):
    probe = self.clone()
    probe.commit(1)
    other = self.put(probe.d, "new/a")
    probe.edit(2)
    self.changed("tmp/probe", ("tmp/",),
                 lambda: probe.g("commit", "-q", "--allow-empty", "-m", "more"),
                 lambda: self.put(probe.d, "f", "other\n"),
                 lambda: self.put(probe.d, "new/a", "longer than it was\n"),
                 lambda: os.utime(other, (1, 1)),
                 lambda: self.put(probe.d, "new/b"),
                 lambda: probe.g("add", "new/b"),
                 lambda: probe.g("stash", "push", "-q"),
                 lambda: probe.g("tag", "t"),
                 lambda: probe.g("checkout", "-q", "-b", "other"))
    self.assertEqual(self.said(), {"tmp/probe": "2 commits on no remote, a stash, edits in 1 file"})

  def test_edits_are_counted(self):
    probe = self.clone()
    probe.edit(1)
    self.put(probe.d, "new/a")
    self.put(probe.d, "new/b")
    self.assertEqual(self.said(), {"tmp/probe": "edits in 3 files"})

  def test_one_that_cannot_be_read_and_changes(self):
    self.put(self.t.d, "tmp/probe/.git", "gitdir: /nowhere\n")
    marks = self.marks()
    self.put(self.t.d, "tmp/probe/work")
    self.stays_for("tmp/probe", repos=marks)
    got, = clean.remove(self.c.d, [self.item(self.t, goes=["tmp/"], repos=self.marks())], time.time())
    self.assertTrue(got["done"], got)

  def test_pushed_to_a_bare_beside_it(self):
    up = os.path.join(self.t.d, "tmp", "up.git")
    self.c.g("clone", "-q", "--bare", self.c.d, up)
    self.c.g("clone", "-q", up, os.path.join(self.t.d, "tmp", "probe"))
    probe = Clone(os.path.join(self.t.d, "tmp", "probe"))
    probe.commit(1)
    probe.g("update-ref", "refs/remotes/origin/x", "HEAD")
    self.assertIn("no remote", self.said()["tmp/probe"])
    self.assertIn("commit", self.said()["tmp/probe"])

  def test_a_git_folder_without_its_checkout(self):
    probe = self.init("tmp/probe")
    store = os.path.join(self.t.d, "tmp", "store")
    probe.g("init", "-q", "--separate-git-dir", store)
    probe.g("commit", "-q", "--allow-empty", "-m", "only here")
    self.assertEqual(self.said(), {"tmp/probe": "1 commit, no remote"})  # once, at its checkout
    shutil.rmtree(probe.d)
    self.named_then_goes("1 commit, no remote", "tmp/store")

  def test_a_bare_repo_and_bundlers_cache(self):
    probe = self.init("vendor/x")
    probe.g("commit", "-q", "--allow-empty", "-m", "only here")
    os.makedirs(os.path.join(self.t.d, "tmp"))
    os.rename(os.path.join(probe.d, ".git"), os.path.join(self.t.d, "tmp", "x.git"))
    self.c.g("clone", "-q", "--bare", self.c.d, os.path.join(self.t.d, "vendor/bundle/ruby/3.0/cache/bundler/git/y-1a"))
    self.assertEqual(self.said("tmp/", "vendor/"), {"tmp/x.git": "1 commit, no remote"})

  def test_a_mirror_of_a_remote_elsewhere(self):
    self.c.g("clone", "-q", "--mirror", self.c.d, os.path.join(self.t.d, "tmp", "m.git"))
    self.assertEqual(self.said(), {"tmp/m.git": "all of it is on its remote"})

  def test_another_disk(self):
    self.put(self.t.d, "tmp/mnt/photo")
    real, at = clean._dev, os.path.join(self.t.d, "tmp", "mnt")
    with mock.patch.object(clean, "_dev", lambda path, info=None: -1 if path == at else real(path, info)):
      self.assertEqual(self.said(), {"tmp/mnt": "another disk is mounted there"})
      self.assertEqual(clean.weigh(self.t.d, ["tmp/"], 60), {"tmp/": (0, False)})
      got, = clean.remove(self.c.d, [self.item(self.t, goes=["tmp/"], repos=self.marks())], time.time())
    self.assertEqual((got["done"], got["why"]), (False, "another disk is mounted at tmp/mnt"))

  @unittest.skipIf(os.geteuid() == 0, "root may read anywhere")
  def test_below_a_folder_that_cannot_be_read(self):
    self.init("tmp/shut/probe")
    at = os.path.join(self.t.d, "tmp", "shut")
    os.chmod(at, 0)
    self.addCleanup(lambda: os.path.isdir(at) and os.chmod(at, 0o700))
    self.assertEqual(self.said(), {"tmp/shut": "cannot be read"})
    self.stays_for("tmp/shut", "whether a git repo with work of its own is there cannot be told: ")

  def test_a_repo_that_cannot_be_read(self):
    self.put(self.t.d, "tmp/probe/.git", "gitdir: /nowhere\n")
    self.assertEqual(self.said(), {"tmp/probe": "cannot be read"})
    self.stays_for("tmp/probe", "whether a git repo with work of its own is there cannot be told: ")

  def test_no_time_is_never_nothing(self):
    self.clone().commit(1)
    self.assertEqual(clean.look(self.t.d, ["tmp/"], 0), ({"tmp/": (0, False)}, [{"path": "tmp", "what": "not all of it was looked through", "read": False, "mark": ""}]))
    with mock.patch.object(clean, "weigh", lambda d, names, seconds, found: found.append((os.path.join(d, "tmp", "probe"), "")) or {}):
      self.assertEqual(self.said_at(0), {"tmp/probe": "not looked into"})

  def said_at(self, seconds):
    return {r["path"]: r["what"] for r in self.look(seconds=seconds)}

  def test_a_worktree_of_another_repo(self):
    other = self.copy("other")
    at = os.path.join(self.t.d, "tmp", "wt")
    other.g("worktree", "add", "-q", "--detach", at, "topic")
    self.assertEqual([p["keeps"] for p in self.look()], ["the worktree tmp/wt is in it: look at that one first"])
    self.stays_for("", "the worktree tmp/wt is in it: look at that one first", repos=self.marks())

  def test_a_checkout_whose_repo_lies_elsewhere(self):
    at = os.path.join(self.t.d, "tmp", "probe")
    self.c.g("clone", "-q", "--separate-git-dir", os.path.join(self.top, "store"), self.c.d, at)
    self.assertEqual(self.said(), {})  # what its branches hold stays with that repo
    Clone(at).g("checkout", "-q", "--detach")
    Clone(at).commit(1)
    self.named_then_goes("1 commit on no branch or remote")

  def test_its_config_runs_nothing(self):
    probe = self.clone()
    ran = os.path.join(self.top, "ran")
    program = self.put(self.top, "program", "#!/bin/sh\ntouch %s\ncat\n" % ran)
    os.chmod(program, 0o755)
    self.put(probe.d, ".git/info/attributes", "f filter=x\ng filter=y\n")
    for key in ("core.fsmonitor", "filter.x.clean", "filter.y.process"):
      probe.g("config", key, program)
    probe.g("config", "filter.x.required", "true")
    for name in ("post-index-change", "reference-transaction"):
      os.chmod(self.put(probe.d, ".git/hooks/" + name, "#!/bin/sh\ntouch %s\n" % ran), 0o755)
    os.utime(os.path.join(probe.d, "f"), (1, 1))  # so that git has to read it
    self.assertEqual(self.said(), {"tmp/probe": "all of it is on its remote"})
    self.assertFalse(os.path.exists(ran))


class TreeRefused(TreeCase):
  """What `check` refuses a worktree for, `worktree` says too."""

  def both(self, t, why):
    item = self.item(t)
    read = clean.worktree(dict(item, path=item["name"], main=False), item["main"])
    self.assertRegex(read["why"], why)
    self.assertEqual((read["why"], read["goes"]), (clean.check(self.c.d, item, time.time())[0], None))

  def test_on_a_trunk(self):
    self.c.g("checkout", "-q", "topic")
    self.both(self.add("wt", "main"), "on a trunk, main")

  def test_another_git_at_work(self):
    t = self.add()
    for name in ("index.lock", "HEAD.lock"):
      lock = self.put(t.g("rev-parse", "--absolute-git-dir"), name, "")
      self.both(t, name)
      os.remove(lock)

  def test_settings_of_its_own(self):
    t = self.add()
    t.g("sparse-checkout", "set", "--no-cone", "/f")
    self.both(t, "settings of its own")

  def test_the_repo_lies_in_its_folder(self):
    t = self.add()
    self.ignore("store/")
    store = os.path.join(t.d, "store")
    os.rename(self.c.common(), store)
    for at, git in ((self.c.d, store), (t.d, store + "/worktrees/wt")):
      with open(os.path.join(at, ".git"), "w") as f:
        f.write("gitdir: %s\n" % git)
    self.both(t, "the repo itself lies in its folder")


class Sizes(TreeCase):
  def test_weigh(self):
    d = self.top + "/w"
    self.put(d, "log/a", "x" * 100)
    self.put(d, "log/deep/b", "x" * 20)
    self.put(d, "one", "x" * 5)
    self.put(self.top, "outside/big", "x" * 9000)
    os.symlink(self.top + "/outside", d + "/log/link")
    os.link(d + "/log/a", d + "/log/again")
    os.symlink(self.top + "/outside", d + "/away")
    got = clean.weigh(d, ["log/", "one", "away", "gone"], 60)
    link = os.lstat(d + "/log/link").st_size
    self.assertEqual(got, {"log/": (120 + link, True), "one": (5, True), "away": (os.lstat(d + "/away").st_size, True), "gone": (0, True)})
    self.assertEqual(clean.weigh(d, ["log/", "one"], 0), {"log/": (0, False), "one": (0, False)})

  @unittest.skipIf(os.geteuid() == 0, "root may read anywhere")
  def test_what_cannot_be_read_is_not_whole(self):
    d = self.top + "/w"
    self.put(d, "log/shut/a")
    os.chmod(d + "/log/shut", 0)
    self.addCleanup(os.chmod, d + "/log/shut", 0o700)
    self.assertEqual(clean.weigh(d, ["log/"], 60), {"log/": (0, False)})

  def test_said(self):
    for n, words in ((0, "0 B"), (512, "512 B"), (999, "999 B"), (1000, "1.0 KB"), (48000, "48 KB"), (7300000, "7.3 MB"),
                     (999999, "1.0 MB"), (1200000000, "1.2 GB"), (3400000000000, "3.4 TB")):
      self.assertEqual(clean.say_size(n), words)
    self.assertEqual(clean.say_size(1200000000, False), "over 1.2 GB")


class Expected(unittest.TestCase):
  def split(self, patterns, *names):
    return clean.expected(list(names), patterns)[0]

  def test_the_default_list(self):
    patterns = config.Settings().items("clean_ignored")
    self.assertEqual(patterns, [".DS_Store", "__pycache__", "node_modules", "log", "tmp"])
    on = [".DS_Store", "lib/__pycache__/", "node_modules/", "web/node_modules/", "log/development.log", "tmp/"]
    off = [".env", "logs/", "catalog", "config/master.key"]
    self.assertEqual(clean.expected(on + off, patterns), (on, off))

  def test_a_bracket_is_a_bracket(self):
    self.assertEqual(self.split(["[id]"], "[id]/x", "i", "d"), ["[id]/x"])

  def test_a_name_and_a_path(self):
    self.assertEqual(self.split(["*.log"], "a.log", "x/b.log", "a.log.bak", "c.log/"), ["a.log", "x/b.log", "c.log/"])
    self.assertEqual(self.split(["web/dist"], "web/dist/", "web/dist/x", "dist/", "a/web/dist/", "web/"), ["web/dist/", "web/dist/x"])
    self.assertEqual(self.split(["/dist", "log/"], "dist/", "a/dist/", "a/log/"), ["dist/", "a/log/"])
    self.assertEqual(self.split(["a/*", "v?"], "a/b", "a/b/c", "x/a/b", "v1", "v10"), ["a/b", "a/b/c", "v1"])
    self.assertEqual(self.split([], "a"), [])

  def test_the_setting_takes_the_place_of_the_default(self):
    conf = config.Settings(config.parse("clean_ignored = .env , dist\n"))
    self.assertEqual((conf.items("clean_ignored"), conf.unknown()), ([".env", "dist"], []))


if __name__ == "__main__":
  unittest.main()
