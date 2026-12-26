"""Checkouts that git itself does not show: worktrees it leaves out of its list, and core.bare on a checkout."""
import contextlib
import io
import os
import re
import shutil
import unittest
from unittest import mock

from lidless import cli, repos, views

from .fake import state
from .world import World, half_done, sh


class Case(World):
  def scan(self, name="app"):
    return repos.scan(repos.Found(os.path.join(self.at, name)))

  def read(self, name):
    with open(os.path.join(self.at, name)) as f:
      return f.read()


class LeftOut(Case):
  def left(self, *how, commit=True):
    """A clone and a worktree `left` of it, with an edit and an ignored file. Gives its folder in .git."""
    self.clone()
    self.git("app", "worktree", "add", "-q", *(how or ("--detach",)), "../left")
    if commit:
      self.commit("left")
    self.write("app", ".git/info/exclude", "kept\n")
    self.write("left", "a", "edit")
    self.write("left", "kept")
    return os.path.join(self.at, "app", ".git", "worktrees", "left")

  def lose(self, admin, how):
    gitdir = os.path.join(admin, "gitdir")
    if how == "missing":
      os.remove(gitdir)
    elif how == "empty":
      open(gitdir, "w").close()
    else:
      path = admin if how == "folder" else gitdir
      os.chmod(path, 0)
      self.addCleanup(os.chmod, path, 0o700)

  def assertLeftOut(self, r, commits):
    self.assertIn("git leaves out worktree left:", r["error"])
    self.assertIn("git worktree repair", r["error"])
    self.assertEqual(r["commit"], commits)

  def test_without_its_gitdir(self):
    admin = self.left()
    for how in ("missing", "empty"):
      self.lose(admin, how)
      r = self.scan()
      self.assertLeftOut(r, 1)
      self.assertEqual([(t["name"], t["commit"]) for t in r["bricks"] if t["kind"] == "tree"], [("left", 1)], how)

  def test_without_a_commit_of_its_own(self):
    self.lose(self.left(commit=False), "missing")
    self.assertLeftOut(self.scan(), 0)

  def test_on_a_branch(self):
    self.lose(self.left("-b", "feature/x"), "empty")
    r = self.scan()
    self.assertLeftOut(r, 1)
    self.assertEqual([t["name"] for t in r["bricks"] if t["kind"] == "tree"], [])

  def test_its_branch_is_not_clear_to_delete(self):
    self.lose(self.left("-b", "feature/x", commit=False), "missing")
    self.publish("app", "feature/x:develop")
    self.assertEqual([b["clear"] for b in self.scan()["branches"] if b["name"] == "feature/x"], [False])

  def test_asked_from_inside_it(self):
    self.lose(self.left(), "missing")
    got = repos.load([os.path.join(self.at, "left")])
    self.assertEqual([r["name"] for r in got], ["app"])
    self.assertLeftOut(got[0], 1)

  def test_check(self):
    self.lose(self.left(commit=False), "missing")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
      code = cli.main(["check", "--no-github", self.at])
    self.assertEqual((code, out.getvalue()), (2, "1 repo could not be read: app\n"))

  def test_the_advice_brings_it_back_and_loses_nothing(self):
    admin = self.left()
    head = self.git("left", "rev-parse", "HEAD")
    for how in ("missing", "empty"):
      self.lose(admin, how)
      self.git("app", "worktree", "repair", "../left")
      r = self.scan()
      self.assertEqual((r["error"], r["commit"], r["edit"]), ("", 1, 1), how)
    self.assertEqual((self.git("left", "rev-parse", "HEAD"), self.read("left/a"), self.read("left/kept")), (head, "edit", "x\n"))

  @unittest.skipIf(os.geteuid() == 0, "root may read everything")
  def test_without_permission(self):
    admin = self.left()
    for how in ("gitdir", "folder"):
      self.lose(admin, how)
      error = self.scan()["error"]
      self.assertIn("cannot read " + os.path.join(os.path.realpath(admin), ""), error, how)
      self.assertIn("Permission denied: give yourself access", error, how)
      self.assertNotIn("repair", error)
    self.assertTrue(all(r["error"] for r in repos.load([os.path.join(self.at, "left")])))

  def test_a_stopped_merge_in_it(self):
    name, d = half_done(self, "merge", "tree")
    self.lose(os.path.join(self.at, name, ".git", "worktrees", d), "missing")
    r = self.scan(name)
    self.assertEqual((r["merge"], "git leaves out" in r["error"]), (1, True))

  def test_the_branch_a_rebase_in_it_returns_to(self):
    self.left("-b", "feature/x")
    self.publish("app", "feature/x:develop")
    os.remove(os.path.join(self.at, "left", "a"))
    self.git("left", "checkout", "-q", "a")
    self.git("left", "-c", "sequence.editor=echo break >", "rebase", "-q", "-i", "HEAD~1")
    shutil.rmtree(os.path.join(self.at, "left"))
    for how in ("gone", "missing"):
      if how == "missing":
        self.lose(os.path.join(self.at, "app", ".git", "worktrees", "left"), how)
      b = next(b for b in self.scan()["branches"] if b["name"] == "feature/x")
      self.assertEqual((b["held"], b["clear"]), (True, False), how)

  def test_the_commit_a_rebase_in_it_started_from(self):
    admin = self.left(commit=False)
    self.git("left", "checkout", "-q", "a")
    self.commit("left", "f")
    self.git("left", "-c", "sequence.editor=echo break >", "rebase", "-q", "-i", "HEAD~1")
    self.lose(admin, "missing")
    r = self.scan()
    self.assertLeftOut(r, 1)
    self.assertEqual([t["commit"] for t in r["bricks"] if t["kind"] == "tree"], [1])

  def test_a_gitdir_written_another_way(self):
    admin = self.left()
    os.symlink(self.at, os.path.join(self.top, "link"))
    self.git("app", "worktree", "list")
    os.remove(os.path.join(admin, "gitdir"))
    with open(os.path.join(admin, "gitdir"), "w") as f:
      f.write(os.path.join(self.top, "link", ".", "left", ".git") + "\n")
    real = repos.git

    def listing(d, *a, **k):  # git may list the real path
      out = real(d, *a, **k)
      return out.replace(os.path.join(self.top, "link", ".", "left"), os.path.realpath(os.path.join(self.at, "left"))) if a[0] == "worktree" else out
    with mock.patch.object(repos, "git", listing):
      self.assertEqual(self.scan()["error"], "")

  def test_an_earlier_error_stays(self):
    self.lose(self.left(), "missing")
    self.git("app", "worktree", "add", "-q", "--detach", "../moved")
    os.rename(os.path.join(self.at, "moved"), os.path.join(self.at, "away"))
    self.assertIn("moved is gone or moved", self.scan()["error"])

  def test_what_is_no_worktree(self):
    self.clone()
    os.makedirs(os.path.join(self.at, "app", ".git", "worktrees", "empty"))
    self.write("app", ".git/worktrees/.DS_Store")
    self.assertEqual(self.scan()["error"], "")

  def test_a_relative_gitdir(self):
    admin = self.left()
    with open(os.path.join(admin, "gitdir"), "w") as f:
      f.write("../../../../left/.git\n")
    # git before 2.48 lists the path as written and calls the worktree moved: that is not for this check
    self.assertNotIn("leaves out", self.scan()["error"])


class MarkedBare(Case):
  def assertMarked(self, r):
    self.assertIn("core.bare=true", r["error"])
    self.assertIn("git config core.bare false", r["error"])

  def test_an_edit(self):
    self.clone()
    self.write("app", "a", "edit")
    self.git("app", "config", "core.bare", "true")
    self.assertMarked(self.scan())
    self.git("app", "config", "core.bare", "false")
    r = self.scan()
    self.assertEqual((r["error"], r["edit"], self.read("app/a")), ("", 1, "edit"))

  def test_an_uncommitted_merge(self):
    name, _ = half_done(self, "merge")
    self.git(name, "config", "core.bare", "true")
    self.assertMarked(self.scan(name))
    self.git(name, "config", "core.bare", "false")
    self.assertEqual((self.scan(name)["merge"], self.read(name + "/h")), (1, "theirs too\n"))

  def test_a_file_in_a_folder(self):
    self.clone()
    self.commit("app", "docs/README.md")
    os.remove(os.path.join(self.at, "app", "a"))
    self.git("app", "config", "core.bare", "true")
    self.assertMarked(self.scan())

  def test_the_bare_layout_is_clean(self):
    self.bare()
    self.assertEqual(self.scan()["error"], "")

  def test_a_stray_file_beside_the_checkouts(self):
    self.bare()
    for name in ("NOTES.md", "docs/README.md", "z"):
      self.commit("app/main", name)
    self.git("app", "read-tree", "main")
    self.write("app", "NOTES.md", "a copy")
    self.assertEqual(self.scan()["error"], "")

  def test_a_sparse_checkout_is_one_too(self):
    self.clone()
    for name in ("b/f", "c/f", "d/f"):
      self.commit("app", name)
    self.git("app", "sparse-checkout", "set")
    self.assertEqual(sorted(os.listdir(os.path.join(self.at, "app"))), [".git", "a"])
    self.git("app", "config", "core.bare", "true")
    self.assertMarked(self.scan())

  def test_a_worktree_named_like_a_tracked_folder(self):
    self.bare()
    self.commit("app/main", "docs/README.md")
    self.git("app", "read-tree", "main")
    self.git("app/main", "worktree", "add", "-q", "-b", "docs", "../docs")
    self.assertTrue(os.path.isfile(os.path.join(self.at, "app", "docs", "docs", "README.md")))
    os.rename(os.path.join(self.at, "app", "docs", "docs", "README.md"), os.path.join(self.at, "app", "docs", "README.md"))
    self.assertEqual(self.scan()["error"], "")
    # left out by git it is still a checkout of its own, not the files of this one
    os.remove(os.path.join(self.at, "app", ".git", "worktrees", "docs", "gitdir"))
    self.assertNotIn("core.bare", self.scan()["error"])

  def test_submodules_do_not_make_it_a_bare_layout(self):
    self.clone("lib", None)
    self.clone()
    for name in ("s1", "s2", "s3", "s4"):
      self.git("app", "submodule", "--quiet", "add", os.path.join(self.top, "remotes", "lib.git"), name)
    self.write("app", "a", "edit")
    self.git("app", "config", "core.bare", "true")
    self.assertMarked(self.scan())

  def test_a_real_bare_clone(self):
    self.clone()
    sh(self.at, "git", "clone", "-q", "--bare", "app", "x.git")
    # an index there is left over, and its `config` is git's own
    self.commit("app", "config")
    self.git("x.git", "fetch", "-q", os.path.join(self.at, "app"), "main")
    self.git("x.git", "read-tree", "FETCH_HEAD")
    self.assertEqual(self.scan("x.git")["error"], "")


class Gone(Case):
  """Worktrees whose folder is deleted, or that git leaves out as well: what only they hold can be brought to a branch."""
  def setUp(self):
    super().setUp()
    self.clone()
    self.commit("app", "b")
    self.commit("app", "c")
    self.publish("app", "main")

  def add(self, name, how):
    """A worktree with commits by each way of `how`, on nothing else. Gives their ids."""
    self.git("app", "worktree", "add", "-q", "--detach", "../" + name, "main")
    out = []
    for way in how:
      self.git(name, "checkout", "-q", "--detach", "main")
      out.append(self.commit(name, "f"))
      if way == "ref":
        self.git(name, "update-ref", "refs/worktree/x", out[-1])
        self.git(name, "checkout", "-q", "--detach", "main")
      elif way == "rebase":
        self.git(name, "-c", "sequence.editor=echo break >", "rebase", "-q", "-i", "HEAD~1")
      elif way == "rebase further":
        self.git(name, "-c", "sequence.editor=echo break >", "rebase", "-q", "-i", "HEAD~1")
        out.append(self.commit(name, "g"))
      elif way == "bisect":
        for args in (("start",), ("bad", "main"), ("good", "main~2")):
          self.git(name, "bisect", *args)
    return out

  def lose(self, name, gitdir=False):
    shutil.rmtree(os.path.join(self.at, name))
    if gitdir:
      os.remove(os.path.join(self.at, "app", ".git", "worktrees", name, "gitdir"))

  def commands(self, r, w=148):
    """What the footers of the red bricks of worktrees that are out of sight say to do."""
    out = []
    for b in r["trees"] + r["tags"]:
      if b["commit"] and b["folder"]:
        s = state([r], "plain")
        s.zoom(r["path"], *views.ident(b))
        text = "\n".join(views.draw(s, w, 39).text()[-7:])
        out.append(re.search(r"git branch <name> (\S+?)(?=[, ]|$)", text)[1])
    return out

  def follow(self):
    """Does what they say until none is red, then prunes. Gives the number of rounds."""
    for n in range(9):
      r = self.scan()
      self.assertEqual(sum(b["commit"] for b in r["bricks"]), r["commit"])
      todo = self.commands(r)
      if not todo:
        break
      self.assertIn("holds commits", r["error"])
      self.assertNotIn("prune", r["error"])
      for i, oid in enumerate(todo):
        self.git("app", "branch", "save-%s-%d-%d" % (oid, n, i), oid)
    self.assertIn("prune", r["error"])
    self.git("app", "worktree", "prune")
    self.assertEqual(self.scan()["error"], "")
    return n

  def assertKept(self, oids):
    for oid in oids:
      self.assertTrue(self.git("app", "for-each-ref", "--contains", oid, "refs/heads"), oid)
    self.assertEqual(cli.main(["check", "-q", "--no-github", self.at]), cli.WORK)

  def test_each_way_alone(self):
    def alone(case):
      w = Gone()
      w.setUp()
      try:
        oids = w.add("wt", [case[0]])
        w.lose("wt", case[1])
        r = w.scan()
        w.assertEqual((r["commit"], sum(b["commit"] for b in r["bricks"])), (len(oids), len(oids)))
        w.follow()
        w.assertKept(oids)
      except Exception as e:
        return repr(e)
      finally:
        w.doCleanups()

    cases = [(how, gitdir) for how in ("commit", "ref", "rebase", "rebase further", "bisect") for gitdir in (False, True)]
    self.assertEqual([(case, said) for case, said in repos.each(alone, cases) if said], [])

  def test_all_at_once(self):
    oids = self.add("one", ["ref", "rebase further"]) + self.add("two", ["ref", "bisect"]) + self.add("three", ["commit"]) + self.add("four", ["commit"])
    for name in ("one", "two", "three"):
      self.lose(name)
    self.lose("four", True)
    r = self.scan()
    self.assertEqual(r["commit"], len(oids))
    self.assertGreater(self.follow(), 1)
    self.assertKept(oids)

  def test_two_of_one_name(self):
    oids = self.add("x/wt", ["commit"]) + self.add("y/wt", ["ref"])
    self.lose("x/wt")
    self.lose("y/wt")
    r = self.scan()
    trees = [t for t in r["trees"] if t["folder"]]
    self.assertEqual(sorted((t["name"], t["commit"], t["keeps"]) for t in trees), [("wt", 0, 1), ("wt", 1, 0)])
    self.assertEqual(len(set(map(views.ident, trees))), 2)
    self.follow()
    self.assertKept(oids)

  def test_the_command_fits_a_phone(self):
    oids = self.add("wt", ["commit"])
    self.lose("wt")
    self.assertEqual(self.commands(self.scan(), 50), [oids[0][:10]])

  def test_nothing_in_it(self):
    self.add("wt", [])
    self.lose("wt")
    self.assertEqual(self.scan()["error"], "worktree wt is gone or moved: git worktree repair, or prune")
    self.add("wt2", ["commit"])
    self.lose("wt2")
    self.assertIn("wt is gone or moved: wt2 holds commits, so git worktree repair", self.scan()["error"])
    self.assertNotIn("prune", self.scan()["error"])

  def test_a_tag_on_its_commit_is_no_second_one(self):
    self.git("app", "tag", "v1", self.add("wt", ["commit"])[0])
    self.lose("wt")
    r = self.scan()
    self.assertEqual((r["commit"], [(b["kind"], b["commit"]) for b in r["bricks"] if b["commit"]]), (1, [("tree", 1)]))

  def test_an_autostash_or_a_merge_in_it_bars_a_prune(self):
    self.add("wt", [])
    self.write("wt", "a", "edit\n")
    self.git("wt", "-c", "rebase.autoStash=true", "-c", "sequence.editor=echo break >", "rebase", "-q", "-i", "HEAD~1")
    self.lose("wt")
    r = self.scan()
    self.assertIn("it holds an autostash", r["error"])
    self.assertNotIn("prune", r["error"])
    name, d = half_done(self, "ours", "tree")
    self.lose(d)
    r = self.scan(name)
    self.assertEqual((r["merge"], "it holds a merge" in r["error"], "prune" in r["error"]), (1, True, False))

  def test_what_one_holds_does_not_hide_the_commits_of_another(self):
    self.add("one", [])
    self.write("one", "a", "edit\n")
    self.git("one", "-c", "rebase.autoStash=true", "-c", "sequence.editor=echo break >", "rebase", "-q", "-i", "HEAD~1")
    oids = self.add("two", ["commit"]) + self.add("three", ["ref"])
    for name in ("one", "two", "three"):
      self.lose(name)
    error = self.scan()["error"]
    self.assertTrue(error.startswith("worktree one is gone or moved: "), error)
    for said in ("two holds commits", "three holds commits", "one holds an autostash", "or keep the commits on a branch first"):
      self.assertIn(said, error)
    for oid in oids:
      self.assertIn("holds commits", self.scan()["error"])
      self.git("app", "branch", "save-" + oid, oid)
    self.assertIn("gone or moved: it holds an autostash, so git worktree repair", self.scan()["error"])

  def test_a_submodule_in_it_bars_a_prune(self):
    self.clone("lib", None)
    shutil.rmtree(os.path.join(self.at, "lib"))
    self.git("app", "submodule", "--quiet", "add", os.path.join(self.top, "remotes", "lib.git"), "sub")
    self.git("app", "commit", "-q", "-m", "sub")
    self.publish("app", "main")
    self.add("wt", [])
    self.git("wt", "submodule", "--quiet", "update", "--init")
    oid = self.commit("wt/sub", "f")
    self.lose("wt")
    error = self.scan()["error"]
    self.assertIn("it holds a submodule, so git worktree repair", error)
    self.assertNotIn("prune", error)
    # as the docs say: a copy of its clone has everything
    kept = os.path.join(self.top, "kept")
    shutil.copytree(os.path.join(self.at, "app", ".git", "worktrees", "wt", "modules", "sub"), kept)
    self.git("app", "worktree", "prune")
    self.assertEqual(sh(self.at, "git", "--git-dir=" + kept, "--work-tree=.", "rev-parse", "HEAD"), oid)

  def test_an_autostash_is_kept_as_the_docs_say(self):
    self.add("wt", [])
    self.write("wt", "a", "edit\n")
    self.git("wt", "-c", "rebase.autoStash=true", "-c", "sequence.editor=echo break >", "rebase", "-q", "-i", "HEAD~1")
    self.lose("wt")
    self.git("app", "stash", "store", self.read("app/.git/worktrees/wt/rebase-merge/autostash").strip())
    self.git("app", "worktree", "prune")
    self.assertEqual([s["name"] for s in self.scan()["stashes"]], ["stash@{0}"])
    self.git("app", "stash", "pop")
    self.assertEqual(self.read("app/a"), "edit\n")

  def test_what_cannot_be_understood_is_an_error(self):
    self.add("wt", ["rebase further"])
    self.lose("wt")
    self.write("app", ".git/worktrees/wt/rebase-merge/orig-head", "nonsense")
    r = self.scan()
    self.assertIn("cannot make sense of", r["error"])
    self.assertEqual(r["commit"], 1)  # its HEAD
