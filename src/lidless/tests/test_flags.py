"""Files marked assume-unchanged or skip-worktree, which `git status` says nothing about."""
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from lidless import repos

from .world import World

FLAGS = ("--assume-unchanged", "--skip-worktree")


class Flags(World):
  def setUp(self):
    super().setUp()
    self.git(".", "init", "-q", "app")

  def add(self, name, text="one\n", d="app"):
    path = self.write(d, name, text)
    self.git(d, "add", "-f", "--", name)
    return path

  def save(self, d="app"):
    self.git(d, "commit", "-q", "-m", "work")

  def mark(self, *names, flag=FLAGS[0], d="app"):
    self.git(d, "update-index", flag, "--", *names)

  def changes(self, d="app"):
    return sorted(repos.changes(os.path.join(self.at, d)))

  def edits(self, *names):
    return sorted(("edit", n) for n in names)

  def test_an_edit_is_seen_and_the_rest_is_not(self):
    for n in ("a", "s", "same", "touched"):
      self.add(n)
    self.save()
    self.mark("a", "same", "touched")
    self.mark("s", flag=FLAGS[1])
    self.write("app", "a", "two\n")
    self.write("app", "s", "two\n")
    os.utime(os.path.join(self.at, "app", "touched"), (1, 1))
    self.assertEqual(self.git("app", "status", "--porcelain"), "")
    self.assertEqual(self.changes(), self.edits("a", "s"))

  def test_both_flags_on_one_file(self):
    self.add("a")
    self.save()
    self.mark("a")
    self.mark("a", flag=FLAGS[1])
    self.write("app", "a", "two\n")
    self.assertEqual(self.changes(), self.edits("a"))

  def test_line_endings_are_not_an_edit(self):
    self.add("old.txt", "one\r\n")  # stored with CRLF, before the attributes said otherwise
    self.add(".gitattributes", "*.c text eol=crlf\n*.txt text=auto\n")
    self.add("w.c", "one\r\n")
    self.add("edited.c", "one\r\n")
    self.save()
    self.mark("old.txt", "w.c", "edited.c")
    self.write("app", "edited.c", "two\r\n")
    self.assertEqual(self.changes(), self.edits("edited.c"))

  def test_links_and_modes(self):
    at = lambda n: os.path.join(self.at, "app", n)
    for n in ("same", "moved", "unlinked"):
      os.symlink("target", at(n))
      self.git("app", "add", n)
    for n in ("mode", "linked", "folder"):
      self.add(n)
    self.save()
    self.mark("same", "moved", "unlinked", "mode", "linked", "folder")
    for n in ("moved", "unlinked", "linked", "folder"):
      os.remove(at(n))
    os.symlink("elsewhere", at("moved"))
    self.write("app", "unlinked", "target")
    os.symlink("one", at("linked"))
    os.mkdir(at("folder"))
    os.chmod(at("mode"), 0o755)
    self.assertEqual(self.changes(), self.edits("moved", "unlinked", "mode", "linked", "folder"))
    self.git("app", "config", "core.fileMode", "false")
    self.git("app", "config", "core.symlinks", "false")
    self.assertEqual(self.changes(), self.edits("moved", "linked", "folder"))

  def test_a_deleted_file_counts_unless_the_checkout_is_sparse(self):
    for n in ("a", "s", "dir/s"):
      self.add(n)
    self.save()
    self.mark("a")
    self.mark("s", "dir/s", flag=FLAGS[1])
    for n in ("a", "s", "dir/s"):
      os.remove(os.path.join(self.at, "app", n))
    os.rmdir(os.path.join(self.at, "app", "dir"))
    self.assertEqual(self.changes(), self.edits("a", "s", "dir/s"))
    self.git("app", "config", "core.sparseCheckout", "true")
    self.assertEqual(self.changes(), self.edits("a"))

  def test_a_sparse_checkout(self):
    self.add("in/a")
    self.add("out/b")
    self.save()
    self.git("app", "sparse-checkout", "set", "in")
    self.assertEqual(self.changes(), [])
    self.write("app", "out/b", "two\n")
    self.assertEqual(self.changes(), self.edits("out/b"))  # once: git takes the flag off
    self.git("app", "config", "sparse.expectFilesOutsideOfPatterns", "true")
    self.assertEqual(self.changes(), self.edits("out/b"))  # the flag stays

  def test_sparse_is_asked_of_each_worktree(self):
    self.add("a")
    self.save()
    self.git("app", "config", "extensions.worktreeConfig", "true")
    self.git("app", "worktree", "add", "-q", "../wt")
    self.git("wt", "config", "--worktree", "core.sparseCheckout", "true")
    for d in ("app", "wt"):
      self.mark("a", flag=FLAGS[1], d=d)
      os.remove(os.path.join(self.at, d, "a"))
    self.assertEqual(self.changes(), self.edits("a"))
    self.assertEqual(self.changes("wt"), [])

  def test_a_linked_worktree_has_its_own_flags(self):
    self.add("a")
    self.save()
    self.git("app", "worktree", "add", "-q", "../wt")
    self.mark("a", d="wt")
    self.write("wt", "a", "two\n")
    self.assertEqual((self.changes(), self.changes("wt")), ([], self.edits("a")))

  def test_staged_and_marked_is_one_edit(self):
    self.add("a")
    self.save()
    self.add("a", "two\n")
    self.mark("a")
    self.assertEqual(self.changes(), self.edits("a"))
    self.write("app", "a", "three\n")
    self.assertEqual(self.changes(), self.edits("a"))

  def filtered(self):
    """A marked file with a clean filter, and how often that has run since asked last."""
    log = self.write(".", "../log", "")
    clean = self.write(".", "../clean.sh", "#!/bin/sh\necho ran >>'%s'\ntr a b\n" % log)
    os.chmod(clean, 0o755)
    self.git("app", "config", "filter.f.clean", "'%s'" % clean)
    self.git("app", "config", "filter.f.smudge", "tr b a")
    self.add(".gitattributes", "*.bin filter=f\n")
    self.add("a.bin", "aaa\n")
    self.save()
    self.mark("a.bin")

    def runs():
      with open(log) as f:
        n = len(f.read().split())
      open(log, "w").close()
      return n
    runs()
    return runs

  def test_a_filter_runs_only_when_size_and_time_do_not_tell(self):
    runs = self.filtered()
    self.assertEqual((self.changes(), runs()), ([], 0))
    self.write("app", "a.bin", "aaaa\n")
    self.assertEqual((self.changes(), runs()), (self.edits("a.bin"), 0))
    self.write("app", "a.bin", "aca\n")
    self.assertEqual((self.changes(), runs()), (self.edits("a.bin"), 1))
    self.write("app", "a.bin", "aaa\n")
    self.assertEqual((self.changes(), runs()), ([], 1))

  def test_what_git_says_of_times_is_not_understood(self):
    runs = self.filtered()
    real = repos.git
    for odd in ("", "a.bin\0  size: 4\n", "a.bin"):
      with mock.patch.object(repos, "git", lambda d, *a, **k: odd if "--debug" in a else real(d, *a, **k)):
        self.write("app", "a.bin", "aaa\n")
        self.assertEqual((self.changes(), runs()), ([], 1))
        self.write("app", "a.bin", "zz\n")
        self.assertEqual((self.changes(), runs()), (self.edits("a.bin"), 1))

  def test_an_edit_of_the_same_size_with_the_old_time(self):
    path = self.add("a")
    self.save()
    self.mark("a")
    st = os.stat(path)
    self.write("app", "a", "two\n")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    self.assertEqual(self.changes(), self.edits("a"))

  def test_an_edit_in_the_tick_of_the_index(self):
    path = self.add("a")
    self.save()
    self.mark("a")
    self.write("app", "a", "two\n")
    st = os.stat(path)
    # as if all three were of one tick: the index has the very times the edited file has
    times = [n for ns in (st.st_ctime_ns, st.st_mtime_ns) for n in divmod(ns, 10 ** 9)]
    for written, want in ((st.st_mtime_ns, self.edits("a")), (st.st_mtime_ns + 1, [])):
      with mock.patch.object(repos, "_known", lambda d: {"a": (4, times, written)}):
        self.assertEqual(self.changes(), want)

  def test_times_without_nanoseconds_say_nothing(self):
    whole = SimpleNamespace(st_ctime_ns=5 * 10 ** 9, st_mtime_ns=5 * 10 ** 9)
    self.assertFalse(repos._untouched(whole, [5, 0, 5, 0], 7 * 10 ** 9))
    st = SimpleNamespace(st_ctime_ns=5 * 10 ** 9 + 7, st_mtime_ns=5 * 10 ** 9 + 7)
    for times, written, want in (([5, 7, 5, 7], 5 * 10 ** 9 + 8, True), ([5, 7, 5, 7], 5 * 10 ** 9 + 7, False), ([5, 6, 5, 7], 6 * 10 ** 9, False),
                                 ([5, 0, 5, 0], 6 * 10 ** 9, False), ([5, 7, 5, 0], 6 * 10 ** 9, False), ([5, 0, 5, 0], 5 * 10 ** 9 + 8, False), ([4, 0, 5, 0], 6 * 10 ** 9, False)):
      self.assertEqual(repos._untouched(st, times, written), want, (times, written))

  def test_a_size_beyond_32_bits(self):
    path = self.write(".", "big", "")
    for size, kept, want in ((1 << 32, 1 << 31, False), ((1 << 32) + 4, 4, False), ((1 << 32) + 4, 5, True)):
      os.truncate(path, size)
      st = os.stat(path)
      times = [n for ns in (st.st_ctime_ns, st.st_mtime_ns) for n in divmod(ns, 10 ** 9)]
      self.assertIs(repos._differs(path, "100644", "0" * 40, True, True, (kept, times, st.st_mtime_ns + 1)), want)

  def test_the_attributes_are_not_on_disk(self):
    self.add(".gitattributes", "*.txt text eol=crlf\n")
    self.add("in/a.txt", "one\r\n")
    self.save()
    self.git("app", "sparse-checkout", "set", "--no-cone", "/in/")
    self.mark("in/a.txt")
    self.assertEqual(self.changes(), [])

  def test_without_a_commit(self):
    self.add("a")
    self.mark("a")
    self.write("app", "a", "two\n")
    self.assertEqual(self.changes().count(("edit", "a")), 1)

  def test_odd_names(self):
    names = ["a b", 'say "so"', '"led', "back\\slash", "two\nlines", "cr\r", "-x", "é", "dir/in it"]
    try:
      self.write("app", os.fsdecode(b"raw\xff"))
      names.append(os.fsdecode(b"raw\xff"))
    except OSError:
      pass  # a file system that only takes UTF-8
    for n in names + ["same " + n for n in names if "/" not in n]:
      self.add(n)
    self.save()
    self.git("app", "update-index", FLAGS[0], "--", *names, *["same " + n for n in names if "/" not in n])
    for n in names:
      self.write("app", n, "two\n")
    self.assertEqual(self.changes(), self.edits(*names))

  def test_more_files_than_a_command_line_takes(self):
    d = os.path.join(self.at, "app")
    names = ["%s/%04d" % ("d" * 200, i) for i in range(6000)]  # 1.2 MB of names
    os.makedirs(os.path.dirname(os.path.join(d, names[0])))
    for n in names:
      with open(os.path.join(d, n), "w") as f:
        f.write("one\n")
    self.git("app", "add", "-A")
    self.save()
    repos.git(d, "update-index", FLAGS[0], "--stdin", input="\n".join(names).encode())
    for n in names:
      with open(os.path.join(d, n), "w") as f:
        f.write("two\n")
    self.assertEqual(len(self.changes()), 6000)

  def test_a_marked_submodule_is_left_out(self):
    self.git(".", "init", "-q", "lib")
    self.add("f", d="lib")
    self.save("lib")
    self.git("app", "-c", "protocol.file.allow=always", "submodule", "add", "-q", os.path.join(self.at, "lib"), "lib")
    self.save()
    self.mark("lib")
    self.assertEqual(self.changes(), [])

  @unittest.skipIf(os.geteuid() == 0, "root reads everything")
  def test_a_file_that_cannot_be_read_is_an_error(self):
    path = self.add("a")
    self.save()
    self.mark("a")
    os.chmod(path, 0)
    r = repos.scan(repos.Found(os.path.join(self.at, "app")))
    self.assertIn("cannot read", r["error"])


if __name__ == "__main__":
  unittest.main()
