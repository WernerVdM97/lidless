"""Commits that no branch, worktree or remote holds, only a tag or another ref."""
import contextlib
import io
import json
import os
import re
import shlex
import shutil
from unittest import mock

from lidless import cli, config, glyphs, repos, views

from . import fake
from .fake import answer, state
from .world import World

SAM = "Sam <sam@example.invalid>"


class Case(World):
  def setUp(self):
    super().setUp()
    p = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": os.path.join(self.top, "cache"), "LIDLESS_GH": os.environ["LIDLESS_GH"]})
    p.start()
    self.addCleanup(p.stop)

  def scan(self, name="app", error=""):
    r = repos.scan(repos.Found(os.path.join(self.at, name)))
    self.assertIn(error, r["error"])
    self.assertEqual(bool(r["error"]), bool(error), r["error"])
    # never a count without a brick, nor a brick without a count
    self.assertEqual(sum(t["commit"] for t in r["tags"]), r["commit"] - repos.count(r)[0])
    self.assertTrue(all(t["commit"] for t in r["tags"]))
    self.assertEqual([t for t in r["bricks"] if t["kind"] in ("tag", "ref")], r["tags"])
    return r

  def loose(self, n=1, d="app", **k):
    """n commits on a detached HEAD, which goes back to where it was; gives the last."""
    self.git(d, "checkout", "-q", "--detach")
    for _ in range(n):
      oid = self.commit(d, "f", **k)
    self.git(d, "checkout", "-q", *["main"] if d == "app" else ["--detach", "main"])
    return oid

  def refs(self, r):
    return sorted((t["kind"], t["name"], t["commit"]) for t in r["tags"])


class Counted(Case):
  def test_tags_of_every_sort(self):
    self.clone()
    oid = self.loose(2)
    blob = self.git("app", "rev-parse", oid + ":f")
    self.git("app", "tag", "file", blob)
    self.git("app", "tag", "-a", "note", "-m", "x", blob)
    self.git("app", "tag", "folder", oid + "^{tree}")
    self.assertEqual(self.refs(self.scan()), [])
    for args in (("light",), ("-a", "full", "-m", "x"), ("-a", "outer", "-m", "x")):
      with self.subTest(args):
        name = args[-3] if len(args) > 1 else args[0]
        self.git("app", "tag", *args, "inner" if name == "outer" else oid)
        r = self.scan()
        self.assertEqual((self.refs(r), r["commit"], r["n"]), ([("tag", name, 2)], 2, 2))
        self.assertEqual((r["tags"][0]["oid"], r["tags"][0]["subject"]), (oid, "work"))
        if name == "full":
          self.git("app", "tag", "-a", "inner", "-m", "x", "full")
        self.git("app", "tag", "-d", name)
        if name == "outer":
          self.git("app", "tag", "-d", "inner")

  def test_a_ref_nobody_knows(self):
    self.clone()
    self.git("app", "update-ref", "refs/keep/x", self.loose())
    self.assertEqual(self.refs(self.scan()), [("ref", "keep/x", 1)])

  def test_a_ref_of_one_worktree(self):
    self.clone()
    self.bare("shell")
    for repo, tree in (("app", "../wt"), ("shell", "wt")):
      with self.subTest(repo):
        self.git(repo, "worktree", "add", "-q", "--detach", tree, "main")
        d = os.path.normpath(os.path.join(repo, tree))
        self.git(d, "update-ref", "refs/worktree/x", self.loose(d=d))
        r = self.scan(repo)
        self.assertEqual(self.refs(r), [("ref", "worktree/x", 1)])
        self.assertEqual(r["tags"][0]["tree"], os.path.realpath(os.path.join(self.at, d)))

  def test_the_same_name_in_two_worktrees(self):
    self.clone()
    for name in ("one", "two"):
      self.git("app", "worktree", "add", "-q", "--detach", "../" + name, "main")
      self.git(name, "update-ref", "refs/worktree/x", self.loose(d=name))
    r = self.scan()
    self.assertEqual(self.refs(r), [("ref", "worktree/x", 1)] * 2)
    self.assertEqual(len(set(map(views.ident, r["tags"]))), 2)

  def test_a_worktree_without_refs_costs_no_process(self):
    self.clone()
    self.git("app", "worktree", "add", "-q", "--detach", "../wt", "main")
    asked = []
    real = repos.git
    with mock.patch.object(repos, "git", lambda d, *a, **k: asked.append((d, a[0])) or real(d, *a, **k)):
      self.scan()
    self.assertNotIn("for-each-ref", [cmd for d, cmd in asked if d.endswith("wt")])
    self.assertNotIn("show-ref", [cmd for _, cmd in asked])

  def test_stacked_tags_count_each_commit_once(self):
    self.clone()
    self.git("app", "tag", "v1", self.loose())
    self.git("app", "checkout", "-q", "--detach", "v1")
    self.commit("app", "g")
    self.git("app", "tag", "v2")
    self.git("app", "tag", "-a", "v2-again", "-m", "x")
    self.git("app", "checkout", "-q", "--detach", "v1")
    self.commit("app", "h")
    self.git("app", "tag", "side")
    self.git("app", "checkout", "-q", "main")
    r = self.scan()
    self.assertEqual((r["commit"], len(r["tags"]), sorted(t["commit"] for t in r["tags"])), (3, 2, [1, 2]))
    self.git("app", "tag", "-d", "side")
    self.assertEqual([t["commit"] for t in self.scan()["tags"]], [2])

  def test_the_newest_of_two_tags_on_one_commit(self):
    self.clone()
    oid = self.loose()
    for name, day in (("b", 1), ("c", 3), ("a", 2)):
      self.git("app", "tag", "-a", name, "-m", "x", oid, GIT_COMMITTER_DATE="2030-01-0%dT00:00:00Z" % day)
    self.assertEqual(self.refs(self.scan()), [("tag", "c", 1)])

  def test_others_commits_are_dropped(self):
    self.clone()
    self.git("app", "tag", "theirs", self.loose(2, author=SAM))
    r = self.scan()
    self.assertEqual((r["n"], r["other"], r["tags"]), (0, 0, []))
    self.git("app", "checkout", "-q", "--detach", "theirs")
    self.commit("app", "g")
    self.git("app", "tag", "mine", self.commit("app", "h", author=SAM))
    self.git("app", "checkout", "-q", "main")
    r = self.scan()
    self.assertEqual((self.refs(r), r["commit"], r["other"]), ([("tag", "mine", 1)], 1, 0))

  def test_what_something_else_holds(self):
    self.clone()
    oid = self.loose()
    self.git("app", "tag", "v1", oid)
    self.git("app", "update-ref", "refs/remotes/origin/x", oid)
    self.assertEqual(self.scan()["n"], 0)
    self.git("app", "update-ref", "-d", "refs/remotes/origin/x")
    self.git("app", "branch", "x", oid)
    r = self.scan()
    self.assertEqual((r["commit"], r["tags"]), (1, []))
    self.git("app", "branch", "-D", "x")
    self.git("app", "worktree", "add", "-q", "--detach", "../wt", oid)
    r = self.scan()
    self.assertEqual((r["commit"], r["tags"]), (1, []))

  def test_names_that_do_not_count(self):
    self.clone()
    oid = self.loose()
    for name in ("lidless", "notes", "original", "prefetch", "jj", "bisect", "rewritten"):
      self.git("app", "update-ref", "refs/%s/a/b" % name, oid)
    self.git("app", "update-ref", "refs/replace/" + "1" * 40, oid)
    r = self.scan()
    self.assertEqual((r["n"], r["tags"]), (0, []))
    self.git("app", "update-ref", "refs/note/a", oid)
    self.assertEqual(self.refs(self.scan()), [("ref", "note/a", 1)])

  def test_a_stash_is_only_a_stash(self):
    self.clone()
    self.write("app", "a", "changed\n")
    self.git("app", "stash")
    r = self.scan()
    self.assertEqual((r["n"], r["tags"]), (1, []))

  def test_without_a_remote_every_commit_counts(self):
    os.makedirs(os.path.join(self.at, "app"))
    self.git("app", "init", "-q", "-b", "main")
    self.commit("app")
    self.git("app", "tag", "theirs", self.loose(author=SAM))
    r = self.scan()
    self.assertEqual((self.refs(r), r["commit"]), ([("tag", "theirs", 1)], 2))

  def test_without_an_address_no_tag_counts(self):
    self.clone()
    self.git("app", "tag", "theirs", self.loose(3, author=SAM))
    self.git("app", "tag", "mine", self.loose())
    nobody = self.write(".", "../config", "[init]\n  defaultBranch = main\n")
    with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": nobody}):
      r = self.scan()
      self.assertEqual((r["me"], r["n"], r["tags"]), ([], 0, []))
      self.git("app", "remote", "remove", "origin")
      self.assertEqual(sum(t["commit"] for t in self.scan()["tags"]), 4)

  def test_without_an_address_a_ref_made_here_counts(self):
    self.clone()
    self.git("app", "worktree", "add", "-q", "--detach", "../wt", "main")
    self.git("app", "tag", "v1", self.loose(author=SAM))
    self.git("app", "update-ref", "refs/keep/x", self.loose())
    self.git("wt", "update-ref", "refs/worktree/x", self.loose(d="wt"))
    shutil.rmtree(os.path.join(self.at, "wt"))
    nobody = self.write(".", "../config", "[init]\n  defaultBranch = main\n")
    with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": nobody}):
      r = self.scan(error="holds commits")
    self.assertEqual((sorted(self.refs(r)), r["commit"]), ([("ref", "keep/x", 1), ("ref", "worktree/x", 1)], 2))
    self.assertNotIn("prune", r["error"])

  def test_what_cannot_be_read_is_an_error(self):
    self.clone()
    self.git("app", "worktree", "add", "-q", "--detach", "../wt", "main")
    self.git("wt", "update-ref", "refs/worktree/x", self.loose(d="wt"))
    self.git("app", "branch", "ahead", self.loose())
    self.git("app", "tag", "v1", "main")
    git = os.path.join(self.at, "app", ".git")
    for d in (git + "/worktrees/wt/refs", git + "/worktrees/wt/refs/worktree", git + "/refs/tags"):
      with self.subTest(d):
        os.chmod(d, 0)
        try:
          r = repos.scan(repos.Found(os.path.join(self.at, "app")))
          self.assertIn("cannot read", r["error"])
          self.assertEqual(r["commit"], 1)  # what a branch holds is counted all the same
        finally:
          os.chmod(d, 0o755)
    with open(git + "/refs/tags/v1", "w") as f:
      f.write("1" * 40 + "\n")
    self.git("app", "branch", "x", "main")
    self.git("app", "checkout", "-q", "x")
    self.commit("app", "b")
    r = repos.scan(repos.Found(os.path.join(self.at, "app")))
    self.assertTrue(r["error"])
    self.assertEqual(r["commit"], 2)  # what was counted before stays

  def test_refs_of_a_worktree_that_was_moved(self):
    self.clone()
    self.git("app", "worktree", "add", "-q", "--detach", "../wt", "main")
    self.git("wt", "update-ref", "refs/worktree/x", self.loose(d="wt"))
    os.rename(os.path.join(self.at, "wt"), os.path.join(self.at, "gone"))
    self.assertEqual(self.refs(self.scan(error="wt is gone or moved: it holds commits")), [("ref", "worktree/x", 1)])

  def test_refs_in_a_folder_git_does_not_take_for_a_worktree(self):
    self.clone()
    self.git("app", "worktree", "add", "-q", "--detach", "../wt", "main")
    self.git("wt", "update-ref", "refs/worktree/x", self.loose(d="wt"))
    shutil.rmtree(os.path.join(self.at, "wt"))
    os.remove(os.path.join(self.at, "app", ".git", "worktrees", "wt", "HEAD"))
    self.assertIn("cannot read the refs of worktree wt", repos.scan(repos.Found(os.path.join(self.at, "app")))["error"])


class Green(Case):
  """GitHub merged what a worktree stands on, but a ref of its own goes with it when it is removed."""
  def proven(self, tip, **k):
    os.environ["LIDLESS_GH"], _ = fake.gh(self.top, {"data": {"r0": answer(**k)}})
    return cli.look([os.path.join(self.at, "app")], config.Settings({}), True, others=True)[0]

  def foot(self, r, b):
    return "\n".join("  ".join(text for text, _ in line) for line in views.about(state([r]), r, b, 148)[1] if line)

  def test_a_detached_worktree(self):
    self.clone()
    os.symlink(self.at, os.path.join(self.top, "link"))
    for at in (os.path.join(self.top, "link", "wt"), os.path.join(self.at, "wu")):
      with self.subTest(at):
        name = os.path.basename(at)
        self.git("app", "worktree", "add", "-q", "--detach", at, "main")
        tip = self.commit(name, "f")
        r = self.proven(tip, commits={0: [fake.held(12, tip)]})
        self.assertEqual([t["clear"] for t in r["trees"] if t["name"] == name], [True])
        self.git(name, "update-ref", "refs/worktree/x", self.loose(d=name))
        self.git(name, "checkout", "-q", "--detach", tip)
        r = self.proven(tip, commits={0: [fake.held(12, tip)]})
        t = next(t for t in r["trees"] if t["name"] == name)
        self.assertEqual((t["clear"], views.tone(t), r["commit"]), (False, None, 2))  # the landed one too, as on a branch there
        self.assertIn("its own refs hold 2 commits", self.foot(r, t))
        self.assertNotIn("nothing", self.foot(r, t))
        self.git("app", "worktree", "remove", "--force", name)

  def test_the_branch_checked_out_in_it(self):
    self.clone()
    self.git("app", "worktree", "add", "-q", "-b", "feature/x", "../wt")
    tip = self.commit("wt", "f")
    look = lambda: next(b for b in self.proven(tip, merged={0: (12, tip)})["branches"] if b["name"] == "feature/x")
    self.assertTrue(look()["clear"])
    self.git("wt", "checkout", "-q", "--detach")
    self.git("wt", "update-ref", "refs/worktree/x", self.commit("wt", "g"))
    self.git("wt", "checkout", "-q", "feature/x")
    b = look()
    self.assertEqual((b["clear"], b["commit"], b["keeps"]), (False, 0, 2))


class Proven(Case):
  """GitHub merged the branch: what a tag holds beyond it still counts."""
  def look(self, tip):
    os.environ["LIDLESS_GH"], _ = fake.gh(self.top, {"data": {"r0": answer(merged={0: (12, tip)})}})
    return cli.look([os.path.join(self.at, "app")], config.Settings({}), True)[0]

  def test_a_tag_on_and_above_a_merged_tip(self):
    self.clone()
    self.git("app", "checkout", "-q", "-b", "feature/x")
    tip = self.commit("app", "f")
    self.git("app", "tag", "on")
    self.git("app", "checkout", "-q", "main")
    r = self.look(tip)
    self.assertEqual((r["n"], r["tags"]), (0, []))
    self.git("app", "checkout", "-q", "--detach", tip)
    self.commit("app", "g")
    self.git("app", "tag", "above")
    self.git("app", "checkout", "-q", "main")
    r = self.look(tip)
    self.assertEqual((r["commit"], self.refs(r)), (2, [("tag", "above", 2)]))  # as a branch there would
    self.git("app", "tag", "-d", "above")
    self.git("app", "branch", "-D", "feature/x")
    r = self.look(tip)  # no remote has it, and that is all lidless knows
    self.assertEqual((r["commit"], self.refs(r)), (1, [("tag", "on", 1)]))


class Shown(Case):
  def tagged(self, name="v1.2"):
    self.clone()
    self.oid = self.loose(3)
    self.git("app", "tag", name, self.oid)
    return self.scan()

  def foot(self, r, w=148, h=39, tier=""):
    s = state([r], tier or glyphs.tier("auto", w))
    s.hot = ("brick", r["path"]) + views.ident(r["tags"][0])
    c = views.draw(s, w, h)
    self.assertFalse(c.over)
    return "\n".join(c.text()[-7:]), c

  def test_check_and_json(self):
    self.tagged()
    path = os.path.join(self.at, "app")
    with contextlib.redirect_stdout(io.StringIO()) as out:
      self.assertEqual(cli.main(["check", "--no-github", path]), 1)
      self.assertEqual(cli.main(["ls", "--json", "--no-github", path]), 0)
    said = json.loads(out.getvalue().split("\n", 1)[1])
    self.assertEqual((said["safe"], said["repos"][0]["commit"]), (False, 3))
    self.assertEqual([(i["kind"], i["name"], i["commit"]) for i in said["repos"][0]["items"]], [("tag", "v1.2", 3)])

  def test_a_red_brick(self):
    r = self.tagged()
    self.assertEqual(views.tone(r["tags"][0]), "red")
    foot, c = self.foot(r, tier="plain")
    self.assertIn(" T 3 ", "\n".join(c.text()[:-5]))
    self.assertIn("3 on no remote", foot)

  def test_a_row_of_its_own(self):
    r = self.tagged("release/1.2")
    self.git("app", "update-ref", "refs/keep/x", self.loose())
    r = self.scan()
    for w, h in ((148, 39), (50, 40)):
      with self.subTest(w):
        s = state([r], "plain")
        s.zoom(r["path"], "ref", "keep/x")
        self.assertEqual(s.current()["name"], "keep/x")
        text = "\n".join(views.draw(s, w, h).text())
        self.assertRegex(text, r"(?m)^ TAGS AND REFS +2")
        self.assertRegex(text, r"T +release/1\.2 +3 ")
        self.assertRegex(text, r"T +keep/x +1 ")

  def test_the_footer_names_what_holds_them(self):
    r = self.tagged()
    self.assertIn("only the tag v1.2 holds them: git branch <name> tags/v1.2, then push it", self.foot(r)[0])
    for w, h in ((50, 40), (50, 20), (40, 14)):
      self.assertIn("git branch <name> tags/v1.2", self.foot(r, w, h)[0])
    self.git("app", "tag", "-m", "x", "a-name-that-is-far-too-long-for-the-footer-of-a-phone", "v1.2")
    self.git("app", "tag", "-d", "v1.2")
    for w in (40, 50):
      self.assertIn("git branch <name> " + self.oid[:10], self.foot(self.scan(), w, 40)[0])

  def test_a_name_the_shell_would_run(self):
    self.assertIn("git branch <name> 'tags/v1;reboot'", self.foot(self.tagged("v1;reboot"))[0])

  def test_without_a_remote_there_is_no_command(self):
    os.makedirs(os.path.join(self.at, "app"))
    self.git("app", "init", "-q", "-b", "main")
    self.commit("app")
    self.git("app", "tag", "v1", self.loose())
    for w in (148, 50, 40):
      foot, _ = self.foot(self.scan(), w, 40)
      self.assertIn("no remote to push", foot)
      self.assertNotIn("git ", foot)

  def test_one_commit_is_it(self):
    self.clone()
    self.git("app", "tag", "v1", self.loose())
    self.assertIn("only the tag v1 holds it: git branch", self.foot(self.scan())[0])

  def test_the_command_names_no_other_ref(self):
    self.clone()
    one, two = self.loose(), self.loose()
    for name in ("keep/x", "stash", "heads/main", "ORIG_HEAD", "remotes/origin/main"):
      with self.subTest(name):
        self.git("app", "tag", name, one)
        self.git("app", "update-ref", "refs/keep/x", two)
        r = self.scan()
        for t, oid in zip(sorted(r["tags"], key=lambda t: t["kind"]), (two, one)):
          r["tags"] = [t]
          command = re.search(r"git branch <name> (\S+),", self.foot(r)[0])[1]
          self.assertEqual(self.git("app", "rev-parse", "-q", "--verify", command), oid)
        self.git("app", "update-ref", "-d", "refs/tags/" + name)

  def test_the_advice_is_right(self):
    """Followed to the letter, and then pushed, the repo is safe and nothing is lost."""
    self.clone()
    self.git("app", "worktree", "add", "-q", "--detach", "../wt", "main")
    makes = {"tag": lambda oid: self.git("app", "tag", "-a", "v1", "-m", "x", oid),
             "ref": lambda oid: self.git("app", "update-ref", "refs/keep/x", oid),
             "private": lambda oid: self.git("wt", "update-ref", "refs/worktree/x", oid)}
    for name, make in makes.items():
      with self.subTest(name):
        oid = self.loose()
        make(oid)
        self.write("app", "a", "an edit\n")
        r = self.scan()
        command = re.search(r"git branch <name> \S+(?=, then push it)", self.foot(r)[0])[0]
        self.git("app", *shlex.split(command.replace("<name>", "save-" + name))[1:])
        self.assertEqual(self.git("app", "rev-parse", "save-" + name), oid)
        r = self.scan()
        self.assertEqual((r["commit"], r["edit"], r["tags"]), (1, 1, []))
        self.publish("app", "save-" + name)
        self.assertEqual(self.scan()["commit"], 0)
