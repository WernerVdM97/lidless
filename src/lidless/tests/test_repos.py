import os
import shutil
import unittest
from unittest import mock

from lidless import repos

from .world import World, sh


class Case(World):
  def scan(self, name="app", **k):
    return repos.scan(repos.Found(os.path.join(self.at, name)), **k)

  def counts(self, r):
    self.assertEqual(r["error"], "")
    return r["commit"], r["edit"], r["new"], len(r["stashes"])


class NothingHereOnly(Case):
  def test_a_clone_in_sync_is_clean(self):
    self.clone()
    r = self.scan()
    self.assertEqual((self.counts(r), r["n"]), ((0, 0, 0, 0), 0))
    self.assertEqual((r["host"], r["owner"], r["repo"], r["web"]), ("github.com", "acme", "app", "https://github.com/acme/app"))
    self.assertIsNotNone(r["fetched"])

  def test_reading_changes_nothing(self):
    self.clone()
    self.write("app", "a", "changed")
    self.commit_marked("app")
    ran = os.path.join(self.top, "ran")
    hook = self.write("app/.git/hooks", "post-index-change", '#!/bin/sh\ntouch "%s"\n' % ran)
    os.chmod(hook, 0o755)

    def snap():
      out = {}
      for d, _, files in os.walk(os.path.join(self.at, "app")):
        for f in files:
          st = os.stat(os.path.join(d, f))
          out[os.path.join(d, f)] = (st.st_mtime_ns, st.st_ino, st.st_size)
      return out
    before = snap()
    r = self.scan()
    repos.sizes(r)
    self.assertEqual(snap(), before)
    self.assertEqual(self.counts(r)[1], 2)
    self.assertFalse(os.path.exists(ran))

  def commit_marked(self, d):
    """A second edited file, marked so that `status` says nothing about it."""
    self.write(d, "m", "one\n")
    self.git(d, "add", "m")
    self.git(d, "commit", "-q", "-m", "m", "--", "m")
    self.git(d, "update-index", "--assume-unchanged", "m")
    self.write(d, "m", "two\n")


class WorkHereOnly(Case):
  def test_each_kind_is_counted(self):
    self.clone()
    self.commit("app")
    self.write("app", "a", "edited")
    self.git("app", "stash", "-q")
    self.write("app", "a", "edited again")
    self.write("app", "new1")
    self.write("app", "dir/new2")
    r = self.scan()
    self.assertEqual(self.counts(r), (1, 1, 2, 1))
    self.assertEqual(r["n"], 5)
    self.assertEqual([b["letter"] for b in r["bricks"]], ["M"])

  def test_config_cannot_hide_files(self):
    self.clone()
    self.write("app", "new")
    self.git("app", "config", "status.showUntrackedFiles", "no")
    self.git("app", "config", "log.showSignature", "true")
    self.assertEqual(self.counts(self.scan())[2], 1)

  def test_a_branch_that_tracks_a_local_branch_is_not_pushed(self):
    self.clone()
    self.git("app", "checkout", "-q", "-b", "feature/x", "--track", "main")
    self.commit("app")
    self.git("app", "branch", "-f", "main", "feature/x")  # in sync with its upstream, which is local
    self.git("app", "checkout", "-q", "--detach")
    r = self.scan()
    self.assertEqual(r["commit"], 1)
    self.assertEqual({b["name"]: b["commit"] for b in r["branches"]}, {"feature/x": 1, "main": 1})

  def test_a_deleted_upstream_is_not_pushed(self):
    self.clone()
    self.git("app", "checkout", "-q", "-b", "feature/x")
    self.commit("app")
    self.publish("app", "feature/x")
    self.git("app", "branch", "-q", "-u", "origin/feature/x")
    self.assertEqual(self.scan()["commit"], 0)
    self.git("app", "update-ref", "-d", "refs/remotes/origin/feature/x")
    self.assertEqual(self.scan()["commit"], 1)

  def test_a_commit_on_a_detached_worktree_counts_once(self):
    self.clone()
    oid = self.commit("app")
    for n in ("one", "two"):
      self.git("app", "worktree", "add", "-q", "--detach", "../app-" + n, oid)
    r = self.scan()
    self.assertEqual((r["commit"], len(r["trees"])), (1, 3))
    self.git("app", "reset", "-q", "--hard", "origin/main")
    self.assertEqual(self.scan()["commit"], 1)

  def test_without_a_remote_every_commit_counts(self):
    self.git(".", "init", "-q", "lone")
    self.commit("lone", author="Else <else@example.invalid>")
    r = self.scan("lone")
    self.assertEqual((r["commit"], r["other"], r["web"]), (1, 0, ""))

  def test_other_peoples_commits_are_set_apart(self):
    self.clone()
    self.commit("app", author="Else <else@example.invalid>")
    self.commit("app", "b", author="Me <ME@example.invalid>")
    self.commit("app", "c", author="Old me <old@example.invalid>")
    r = self.scan()
    self.assertEqual((r["commit"], r["other"]), (1, 2))
    r = self.scan(emails=["old@example.invalid"])
    self.assertEqual((r["commit"], r["other"]), (2, 1))
    self.git("app", "config", "author.email", "old@example.invalid")
    self.assertEqual(self.scan()["commit"], 2)

  def test_an_identity_of_one_worktree_and_a_mailmap(self):
    self.clone()
    self.git("app", "config", "extensions.worktreeConfig", "true")
    self.git("app", "worktree", "add", "-q", "-b", "wt", "../wt")
    self.git("wt", "config", "--worktree", "user.email", "other@example.invalid")
    self.commit("wt", author="Me <other@example.invalid>")
    self.assertEqual(self.scan()["commit"], 1)
    self.git("app", "config", "mailmap.file", self.write(".", "map", "Me <canon@example.invalid> <other@example.invalid>\n"))
    self.assertEqual(self.scan()["commit"], 1)

  def test_a_merge_counts_when_it_holds_a_resolution(self):
    self.clone()
    for b in ("one", "two"):
      self.git("app", "checkout", "-q", "-b", b, "main")
      self.commit("app", b, author="Else <else@example.invalid>")
    self.publish("app", "one", "two")
    self.git("app", "merge", "-q", "--no-edit", "one")
    r = self.scan()
    self.assertEqual((r["commit"], r["other"]), (0, 1))  # git can make that one again
    self.git("app", "reset", "-q", "--hard", "HEAD~1")
    self.git("app", "merge", "-q", "--no-commit", "--no-ff", "one")
    self.write("app", "two", "by hand")
    self.write("app", "one", "by hand")
    self.git("app", "add", "-A")
    self.git("app", "commit", "-q", "-m", "merged by hand")
    r = self.scan()
    self.assertEqual((r["commit"], r["other"]), (1, 0))

  def test_work_in_a_submodule(self):
    self.clone("lib")
    self.clone("app")
    self.git("app", "submodule", "--quiet", "add", os.path.join(self.top, "remotes", "lib.git"), "deps/lib")
    self.git("app", "commit", "-q", "-m", "add lib")
    self.publish("app", "main")
    self.assertEqual([(r["name"], r["n"]) for r in repos.load([self.at])], [("app", 0), ("lib", 0)])
    self.git("app/deps/lib", "checkout", "-q", "-b", "local")
    self.commit("app/deps/lib")
    self.git("app/deps/lib", "checkout", "-q", "main")
    self.assertEqual([(r["name"], r["n"]) for r in repos.load([self.at])], [("app/deps/lib", 1), ("app", 0), ("lib", 0)])

  def test_work_in_a_submodule_without_a_checkout(self):
    self.clone("lib")
    self.clone("app")
    self.git("app", "submodule", "--quiet", "add", os.path.join(self.top, "remotes", "lib.git"), "deps/lib")
    self.git("app", "commit", "-q", "-m", "add lib")
    self.publish("app", "main")
    self.git("app/deps/lib", "checkout", "-q", "--detach")
    self.commit("app/deps/lib")
    expect = [("app/deps/lib", 1, ""), ("app", 0, ""), ("lib", 0, "")]
    os.rename(os.path.join(self.at, "app/deps"), os.path.join(self.top, "gone"))
    # the missing folder itself is an edit of app
    self.assertEqual([(r["name"], r["n"], r["error"]) for r in repos.load([self.at])], [("app", 1, "")] + expect[:1] + expect[2:])
    os.rename(os.path.join(self.top, "gone"), os.path.join(self.at, "app/deps"))
    self.git("app", "submodule", "--quiet", "deinit", "-f", "deps/lib")
    self.assertEqual([(r["name"], r["n"], r["error"]) for r in repos.load([self.at])], expect)

  def test_a_clone_inside_an_ignored_folder(self):
    self.clone("app")
    self.write("app", ".git/info/exclude", "vendor/\n")
    os.makedirs(os.path.join(self.at, "app", "vendor"))
    self.git("app/vendor", "init", "-q", "inner")
    self.commit("app/vendor/inner")
    self.assertEqual([(r["name"], r["n"]) for r in repos.load([self.at])], [("inner", 1), ("app", 0)])

  def test_an_autostash_of_a_stopped_rebase(self):
    self.clone()
    self.commit("app", text="mine")
    self.git("app", "checkout", "-q", "-b", "other", "HEAD~1")
    self.commit("app", text="theirs")
    self.write("app", "b", "tracked")
    self.git("app", "add", "b")
    self.git("app", "commit", "-q", "-m", "b")
    self.write("app", "b", "precious")
    with self.assertRaises(AssertionError):
      self.git("app", "rebase", "-q", "--autostash", "main")
    self.assertEqual([s["name"] for s in self.scan()["stashes"]], ["autostash"])

  def test_an_odd_stash_message(self):
    self.clone()
    for text in ("a\rb", "c\x0cd"):
      self.write("app", "a", text)
      self.git("app", "stash", "save", "-q", text)
    self.assertEqual(self.counts(self.scan())[3], 2)

  def test_a_new_repo_without_a_commit(self):
    self.git(".", "init", "-q", "fresh")
    self.write("fresh", "a")
    r = self.scan("fresh")
    self.assertEqual(self.counts(r), (0, 0, 1, 0))
    self.assertEqual([b["name"] for b in r["branches"]], ["main"])

  def test_renames_conflicts_and_odd_names(self):
    self.clone()
    self.git("app", "mv", "a", "b c")
    self.write("app", "new\nline")
    self.assertEqual(repos.changes(os.path.join(self.at, "app")), [("edit", "b c"), ("new", "new\nline")])
    self.git("app", "rm", "-q", "--cached", "b c")
    self.git("app", "reset", "-q", "--hard")
    self.git("app", "checkout", "-q", "-b", "x")
    self.commit("app", text="1")
    self.git("app", "checkout", "-q", "main")
    self.commit("app", text="2")
    with self.assertRaises(AssertionError):
      self.git("app", "merge", "-q", "x")
    self.assertIn(("edit", "a"), repos.changes(os.path.join(self.at, "app")))


class Unreadable(Case):
  def test_a_broken_repo_is_an_error_not_clean(self):
    self.clone()
    with open(os.path.join(self.at, "app", ".git", "config"), "a") as f:
      f.write("[broken\n")
    self.assertNotEqual(self.scan()["error"], "")

  def test_a_broken_checkout_is_an_error(self):
    self.clone()
    with open(os.path.join(self.at, "app", ".git", "index"), "w") as f:
      f.write("nonsense")
    self.assertNotEqual(self.scan()["error"], "")

  def test_a_checkout_whose_repo_is_gone(self):
    self.clone()
    self.git("app", "worktree", "add", "-q", "--detach", "../left")
    shutil.rmtree(os.path.join(self.at, "app"))
    got = repos.load([self.at])
    self.assertEqual([(r["name"], bool(r["error"])) for r in got], [("left", True)])

  def test_a_worktree_moved_by_hand(self):
    self.clone()
    self.git("app", "worktree", "add", "-q", "--detach", "../left")
    self.commit("left")
    os.rename(os.path.join(self.at, "left"), os.path.join(self.at, "right"))
    got = repos.load([self.at])
    self.assertEqual([(r["name"], r["commit"], "left is gone or moved" in r["error"]) for r in got], [("app", 1, True)])

  @unittest.skipIf(os.geteuid() == 0, "root may read everything")
  def test_folders_without_permission(self):
    self.clone()
    self.write("app", "secret/f")
    self.git(".", "init", "-q", "closed")
    for d in ("app/secret", "closed"):
      path = os.path.join(self.at, d)
      os.chmod(path, 0)
      self.addCleanup(os.chmod, path, 0o700)
    self.assertEqual({r["name"]: bool(r["error"]) for r in repos.load([self.at])}, {"app": True, "closed": True})

  def test_damaged_refs(self):
    self.clone()
    self.git("app", "branch", "work")
    self.write("app", "a", "edit")
    self.git("app", "stash", "-q")
    for ref in ("heads/work", "stash"):
      path = os.path.join(self.at, "app", ".git", "refs", ref)
      with open(path) as f:
        was = f.read()
      open(path, "w").close()
      self.assertNotEqual(self.scan()["error"], "", ref)
      with open(path, "w") as f:
        f.write(was)
    self.assertEqual(self.scan()["error"], "")

  def test_a_copy_of_a_ref_by_a_file_sync(self):
    self.clone()
    self.git("app", "branch", "work")
    refs = os.path.join(self.at, "app", ".git", "refs", "heads")
    os.rename(os.path.join(refs, "work"), os.path.join(refs, "work 2"))
    self.assertIn("broken name", self.scan()["error"])

  def test_a_damaged_git_folder(self):
    self.clone()
    os.remove(os.path.join(self.at, "app", ".git", "HEAD"))
    os.makedirs(os.path.join(self.at, "empty", ".git"))
    self.assertEqual([(r["name"], r["error"]) for r in repos.load([self.at])], [("app", "its .git folder has no HEAD")])

  @unittest.skipIf(os.geteuid() == 0, "root may read everything")
  def test_a_git_folder_without_permission(self):
    self.clone()
    path = os.path.join(self.at, "app", ".git")
    os.chmod(path, 0)
    self.addCleanup(os.chmod, path, 0o700)
    self.assertIn("no permission", repos.load([self.at])[0]["error"])

  def test_a_bug_in_reading_is_an_error_too(self):
    self.clone()
    with mock.patch.object(repos, "changes", side_effect=TypeError("oops")):
      self.assertEqual(self.scan()["error"], "TypeError: oops")

  def test_git_missing(self):
    self.clone()
    path, os.environ["PATH"] = os.environ["PATH"], "/nowhere"
    try:
      self.assertIn("git did not start", self.scan()["error"])
    finally:
      os.environ["PATH"] = path


class BareLayout(Case):
  def test_worktrees_inside_a_bare_clone(self):
    self.bare()
    self.git("app/main", "worktree", "add", "-q", "--detach", "../RP-1")
    self.write("app/main", "a", "edit")
    self.git("app/main", "stash", "-q")
    self.write("app/RP-1", "new")
    r = self.scan()
    self.assertEqual(self.counts(r), (0, 0, 1, 1))
    self.assertEqual(sorted(t["name"] for t in r["trees"]), ["RP-1", "main"])
    self.assertEqual([b["name"] for b in r["bricks"]], ["RP-1", "main"])

  def test_a_fetch_in_any_worktree_counts(self):
    self.bare()
    self.git("app/main", "worktree", "add", "-q", "--detach", "../RP-1")
    own = os.path.join(self.at, "app", ".git", "worktrees", "RP-1", "FETCH_HEAD")
    with open(own, "w"):
      pass
    os.utime(own, (4e9, 4e9))
    self.assertEqual(self.scan()["fetched"], 4e9)

  def test_a_bare_repo_folder(self):
    self.clone()
    sh(self.at, "git", "clone", "-q", "--bare", "app", "copy.git")
    # it has a remote but no tracking refs, so nothing here can say its commit was pushed
    self.assertEqual([(r["name"], r["commit"]) for r in repos.load([self.at])], [("copy.git", 1), ("app", 0)])

  def test_a_bare_repo_whose_head_stands_alone(self):
    self.clone()
    oid = self.commit("app")
    sh(self.at, "git", "clone", "-q", "--bare", "app", "copy")
    self.git("copy", "update-ref", "refs/remotes/origin/main", oid + "~1")
    self.git("copy", "update-ref", "--no-deref", "HEAD", oid)
    for b in ("main", "develop"):
      self.git("copy", "update-ref", "-d", "refs/heads/" + b)
    self.assertEqual([(r["name"], r["commit"]) for r in repos.load([os.path.join(self.at, "copy")])], [("copy", 1)])

  def test_a_worktree_of_a_bare_repo_without_the_suffix(self):
    self.clone()
    sh(self.at, "git", "clone", "-q", "--bare", "app", "plain")
    self.git("plain", "worktree", "add", "-q", "../plain-wt", "main")
    self.write("plain-wt", "new")
    for start in ("plain", "plain-wt"):
      self.assertEqual([(r["name"], r["new"], r["error"]) for r in repos.load([os.path.join(self.at, start)])], [("plain", 1, "")])


class Finding(Case):
  def names(self, *roots, **k):
    return [f.name for f in repos.discover(roots or [self.at], **k)]

  def test_one_entry_per_clone_wherever_you_start(self):
    self.bare()
    self.git("app/main", "worktree", "add", "-q", "--detach", "../../elsewhere")
    self.assertEqual(self.names(), ["app"])
    self.assertEqual(self.names(os.path.join(self.at, "elsewhere")), ["app"])
    self.assertEqual(self.names(os.path.join(self.at, "app", "main")), ["app"])
    self.assertEqual(self.names(self.at, os.path.join(self.at, "app")), ["app"])

  def test_depth_and_skipped_folders(self):
    for d in ("a/b/deep", "node_modules/dep", "top"):
      os.makedirs(os.path.join(self.at, d))
      self.git(d, "init", "-q")
    self.assertEqual(self.names(), ["deep", "top"])
    self.assertEqual(self.names(skip=["b"]), ["top"])
    self.assertEqual(self.names(depth=1), ["top"])

  def test_an_empty_git_folder_is_no_repo(self):
    os.makedirs(os.path.join(self.at, "x", ".git"))
    self.git(".", "init", "-q", "x/real")
    self.assertEqual(self.names(), ["real"])

  def test_the_repo_a_root_lies_in(self):
    self.clone()
    self.clone("clean")
    self.write("app", "src/new")
    self.git("app/src", "init", "-q", "inner")
    self.assertEqual(self.names(os.path.join(self.at, "app", "src"), os.path.join(self.at, "clean")), ["app", "clean", "inner"])

  def test_git_variables_from_a_hook_do_not_leak_in(self):
    self.clone()
    self.clone("other")
    self.write("other", "new")
    os.environ["GIT_DIR"] = os.path.join(self.at, "app", ".git")
    try:
      self.assertEqual({r["name"]: r["new"] for r in repos.load([self.at])}, {"app": 0, "other": 1})
    finally:
      del os.environ["GIT_DIR"]


class Details(Case):
  def test_web_address(self):
    for url, want in (("git@github.com:acme/app.git", ("github.com", "acme", "app")),
                      ("https://user:secret@github.com/acme/app", ("github.com", "acme", "app")),
                      ("ssh://git@git.example.org:2222/team/sub/app.git", ("git.example.org", "team/sub", "app")),
                      ("/srv/git/app.git", ("", "", "")), ("../up/app.git", ("", "", "")), ("file:///srv/git/app", ("", "", ""))):
      self.assertEqual(repos.web(url), want, url)

  def test_letters(self):
    got = [repos.letter(b) for b in ("main", "develop", "feature/x", "hotfix/x", "fix/x", "review/x", "release/1", "me/x", "plain")]
    self.assertEqual(got, ["M", "D", "F", "H", "B", "R", "L", "•", "•"])

  def test_merged_branches_can_go_unless_checked_out(self):
    self.clone()
    self.used("app", "feature/old")
    self.used("app", "feature/checked-out")
    self.git("app", "checkout", "-q", "feature/checked-out")
    self.git("app", "branch", "feature/just-made")
    self.assertEqual({b["name"] for b in self.scan()["branches"] if b["clear"]}, {"feature/old"})

  def test_behind(self):
    self.clone()
    self.commit("app")
    self.publish("app", "main")
    self.git("app", "reset", "-q", "--hard", "HEAD~1")
    r = self.scan()
    self.assertEqual((r["behind"], r["n"]), (1, 0))

  def test_ignored_files_by_size(self):
    self.clone()
    self.write("app", ".gitignore", "*.dump\nbuild/\n")
    self.git("app", "add", "-A")
    self.write("app", "db.dump", "x" * 300000)
    self.write("app", "build/deep/out", "x" * 9000)
    got = repos.sizes(self.scan())
    self.assertEqual([p for _, p in got], ["app/db.dump", "app/build"])
    self.assertGreaterEqual(got[0][0], 300000)

  def test_work_comes_first(self):
    self.clone("aaa")
    self.clone("zzz")
    self.write("zzz", "new")
    self.assertEqual([r["name"] for r in repos.load([self.at])], ["zzz", "aaa"])


if __name__ == "__main__":
  unittest.main()
