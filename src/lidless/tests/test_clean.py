"""clean.py: what must stay stays, whatever else goes on in the repo, and in the trash. The way back is in `test_clean_back`."""
import os
import shutil
import time
import unittest
from unittest import mock

from lidless import clean, github, landed, remotes, repos

from .clone import DAY, URL, Case, Clone, pull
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
    self.stays("only branches and stashes", dict(self.c.branch("topic"), kind="tree"))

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


if __name__ == "__main__":
  unittest.main()
