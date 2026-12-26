"""landed.py: what has reached a base in another form, and above all what has not."""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from lidless import landed, repos

from . import ROOT
from .world import sh, stops

LINES = "".join("line %d\n" % i for i in range(30))
BLOCK = "service %s:\n  a: 1\n  b: 2\n  c: 3\n  retries: 3\n  d: 4\n  e: 5\n  f: 6\n"


class Repo:
  """A repo with one commit on main, which origin has too, and the branch topic checked out."""

  def __init__(self, top, name, origin="origin"):
    self.d = os.path.join(top, name)
    self.origin = origin
    os.makedirs(self.d)
    self.g("init", "-q", "-b", "main")
    if origin:
      self.g("remote", "add", origin, "https://example.com/acme/app.git")
    self.write("f", LINES)
    self.write("other", "o\n")
    self.commit("first")
    self.publish()
    if origin:
      self.g("symbolic-ref", "refs/remotes/%s/HEAD" % origin, "refs/remotes/%s/main" % origin)
    self.g("checkout", "-q", "-b", "topic")

  def g(self, *args, **env):
    return sh(self.d, "git", *args, **env)

  def fails(self, *args):
    stops(mock.Mock(at=self.d), ".", *args)

  def rev(self, name):
    return self.g("rev-parse", name)

  def publish(self, *names):
    for n in (names or ("main",)) if self.origin else ():
      self.g("update-ref", "refs/remotes/%s/%s" % (self.origin, n), n)

  def write(self, name, text):
    with open(os.path.join(self.d, name), "wb") as f:
      f.write(text if isinstance(text, bytes) else text.encode())

  def read(self, name):
    with open(os.path.join(self.d, name)) as f:
      return f.read()

  def commit(self, msg="work", *args):
    self.g("add", "-A")
    self.g("commit", "-q", "-m", msg, *args)
    return self.rev("HEAD")

  def change(self, name, text, msg="work"):
    self.write(name, text)
    return self.commit(msg)

  def edit(self, name, old, new, msg="edit"):
    text = self.read(name)
    assert old in text, (old, text)
    return self.change(name, text.replace(old, new), msg)

  def work(self):
    self.edit("f", "line 5\n", "line 5 topic\n")
    self.change("new", "n\n")

  def main(self):
    self.g("checkout", "-q", "main")

  def topic(self):
    self.g("checkout", "-q", "topic")

  def move(self, name="z"):
    self.main()
    self.change(name, "moved\n")

  def squash(self):
    self.main()
    self.g("merge", "-q", "--squash", "topic")
    self.g("commit", "-q", "-m", "squashed")

  def make(self, parent, files, ref=None):
    """A commit of these files on top of parent, by the index alone: any name, any mode."""
    env = dict(os.environ, GIT_INDEX_FILE=os.path.join(self.d, ".git", "spare"))
    run = lambda *a, **k: subprocess.run(("git", "-C", self.d) + a, env=env, check=True, stdout=subprocess.PIPE, **k).stdout.strip()
    run("read-tree", parent)
    info, blobs = b"", {w: run("hash-object", "-w", "--stdin", input=w).decode() for w in set(files.values()) if isinstance(w, bytes)}
    for name, what in files.items():
      mode, oid = what if isinstance(what, tuple) else ("100644", blobs[what])
      info += b"%s %s\t%s\0" % ((mode if oid else "0").encode(), (oid or "0" * 40).encode(), os.fsencode(name))
    run("update-index", "-z", "--index-info", input=info)
    oid = run("commit-tree", run("write-tree").decode(), "-p", parent, "-m", "made").decode()
    os.remove(env["GIT_INDEX_FILE"])
    if ref:
      self.g("update-ref", "refs/heads/" + ref, oid)
    return oid

  def chain(self, name, texts):
    """A commit on main for each of these versions of one file: fast-import, as hundreds one by one take seconds."""
    data = "".join("commit refs/heads/main\ncommitter Me <me@example.invalid> %d +0000\ndata 1\nx\n%sM 100644 inline %s\ndata %d\n%s\n" %
                   (2_000_000_000 + i, "" if i else "from refs/heads/main^0\n", name, len(t), t) for i, t in enumerate(texts))
    subprocess.run(("git", "-C", self.d, "fast-import", "--quiet"), input=data.encode(), check=True)

  def bases(self):
    return landed.bases(repos.scan(repos.Found(self.d)))

  def prove(self, *names):
    tips = {self.rev(n): n for n in names or ("topic",)}
    return {tips[t]: p for t, p in landed.prove(self.d, list(tips), self.bases()).items()}

  def stashes(self):
    out = self.g("log", "-g", "--format=%H %P", "refs/stash", "--").split("\n")
    return [(oid, parents) for oid, *parents in (line.split() for line in out)]

  def stash_proof(self):
    (oid, parents), = self.stashes()
    return landed.prove_stashes(self.d, [(oid, parents)], self.bases()).get(oid)


# branches --------------------------------------------------------------
CASES = {}


def case(kind=None, commit="", base="origin/main", local=False):
  """What `prove` must say of topic once the builder has run: nothing, or this."""
  def add(build):
    CASES[build.__name__] = (build, kind and (kind, commit, base, local))
    return build
  return add


@case("ancestor", "topic")
def true_merge(r):
  r.work()
  r.main()
  r.g("merge", "-q", "--no-ff", "-m", "m", "topic")


@case("ancestor", "topic")
def octopus_merge(r):
  r.work()
  r.g("checkout", "-q", "-b", "second", "main")
  r.change("s", "s\n")
  r.main()
  r.g("merge", "-q", "--no-ff", "-m", "m", "topic", "second")


@case()
def criss_cross(r):
  r.change("t", "t\n")
  t = r.rev("topic")
  r.move()
  m = r.rev("main")
  r.g("merge", "-q", "--no-ff", "-m", "m", t)
  r.topic()
  r.g("merge", "-q", "--no-ff", "-m", "m", m)
  r.change("late", "l\n")
  r.main()
  r.change("late", "l\n")  # its content is on main, but there is no one fork to look from


@case("patch", "main")
def squash(r):
  r.work()
  r.squash()


@case("content")
def rebase_merge(r):
  r.work()
  r.move()
  r.g("cherry-pick", "main..topic")


@case("patch", "main~1")
def squash_then_base_edits_elsewhere(r):
  r.work()
  r.squash()
  r.edit("f", "line 25\n", "line 25 later\n")


@case("patch", "main~1")
def squash_then_base_edits_same_line(r):
  r.work()
  r.squash()
  r.edit("f", "line 5 topic\n", "line 5 topic v2\n")


@case()
def squash_with_conflict_solved(r):
  r.work()
  r.main()
  r.edit("f", "line 5\n", "line 5 main\n")
  r.fails("merge", "--squash", "topic")
  r.change("f", LINES.replace("line 5\n", "line 5 both\n"))


@case("patch", "main~1")
def squash_then_reverted(r):
  r.work()
  r.squash()
  r.g("revert", "--no-edit", "HEAD")


@case()
def not_merged(r):
  r.work()
  r.move()


@case()
def half_merged(r):
  r.work()
  r.main()
  r.g("cherry-pick", "topic~1")


@case()
def squash_then_more_work(r):
  r.work()
  r.squash()
  r.topic()
  r.change("late", "l\n")


@case()
def add_then_remove(r):
  r.change("idea", "precious\n")
  r.g("rm", "-q", "idea")
  r.g("commit", "-q", "-m", "drop idea")
  r.move()


@case()
def empty_commit(r):
  r.g("commit", "-q", "--allow-empty", "-m", "notes in a message")
  r.move()


@case()
def whitespace_differs(r):
  r.edit("f", "line 5\n", "    line 5 topic\n")
  r.main()
  r.edit("f", "line 5\n", "line 5 topic\n")


@case()
def ours_driver(r):
  r.main()
  r.change(".gitattributes", "f merge=ours\n")
  r.publish()
  r.g("config", "merge.ours.driver", "true")
  r.g("checkout", "-q", "-B", "topic")
  r.edit("f", "line 5\n", "line 5 topic\n")
  r.main()
  r.edit("f", "line 25\n", "line 25 main\n")


@case()
def binary(r):
  r.change("b", b"\0\1topic")
  r.main()
  r.change("b", b"\0\1main")


@case("patch", "main")
def binary_squashed(r):
  r.change("b", b"\0\1topic")
  r.move()
  r.squash()


@case()
def mode_only(r):
  os.chmod(os.path.join(r.d, "f"), 0o755)
  r.commit()
  r.move()


@case("patch", "main")
def mode_squashed(r):
  os.chmod(os.path.join(r.d, "f"), 0o755)
  r.commit()
  r.move()
  r.squash()


@case()
def same_text_other_mode(r):
  r.edit("f", "line 5\n", "line 5 topic\n")
  r.main()
  os.chmod(os.path.join(r.d, "f"), 0o755)
  r.commit()
  r.edit("f", "line 5\n", "line 5 topic\n")


@case("content", "main")
def deletion(r):
  r.g("rm", "-q", "other")
  r.g("commit", "-q", "-m", "gone")
  r.main()
  r.g("rm", "-q", "other")
  r.write("z", "z\n")
  r.commit()


def _services(r):
  r.main()
  r.change("s", BLOCK % "one" + BLOCK % "two")
  r.publish()
  r.g("checkout", "-q", "-B", "topic")


def _nth(r, n, old, new):
  parts = r.read("s").split("service ")
  parts[n] = parts[n].replace(old, new)
  r.change("s", "service ".join(parts))


@case()
def same_edit_other_block(r):
  _services(r)
  _nth(r, 2, "retries: 3", "retries: 9")
  r.main()
  _nth(r, 1, "retries: 3", "retries: 9")


@case()
def same_line_added_other_block(r):
  _services(r)
  _nth(r, 2, "  retries: 3\n", "  retries: 3\n  key: x\n")
  r.main()
  _nth(r, 1, "  retries: 3\n", "  retries: 3\n  key: x\n")


@case()
def copied_block_edited_on_base(r):
  r.main()
  r.change("s", BLOCK % "one")
  r.publish()
  r.g("checkout", "-q", "-B", "topic")
  r.edit("s", "retries: 3", "retries: 9")
  r.main()
  r.change("s", BLOCK % "one" + BLOCK % "one")  # unique at the fork, not where it is edited
  _nth(r, 2, "retries: 3", "retries: 9")


@case()
def its_block_moved_to_another_service_on_base(r):
  """Unique at the fork, and unique where it is edited, but there it is another service's."""
  one, two = BLOCK % "one", (BLOCK % "two").replace("b: 2", "b: 7")
  r.main()
  r.change("s", one + two)
  r.publish()
  r.g("checkout", "-q", "-B", "topic")
  _nth(r, 1, "retries: 3", "retries: 9")
  r.main()
  r.change("s", one.replace("b: 2", "b: 7") + two.replace("b: 7", "b: 2"))
  _nth(r, 2, "retries: 3", "retries: 9")


@case("patch", "main")
def its_block_pushed_down_on_base(r):
  _services(r)
  r.main()
  r.change("s", "# new\n" * 9 + BLOCK % "one" + "# more\n" * 9 + (BLOCK % "two").replace("b: 2", "b: 7"))
  r.publish()
  r.g("checkout", "-q", "-B", "topic")
  _nth(r, 2, "retries: 3", "retries: 9")
  r.main()
  r.change("s", "# newer\n" * 20 + r.read("s"))
  _nth(r, 2, "retries: 3", "retries: 9")


@case()
def a_line_added_among_equal_ones(r):
  r.main()
  r.change("s", "x\n" * 10)
  r.publish()
  r.g("checkout", "-q", "-B", "topic")
  r.change("s", "x\n" * 4 + "y\n" + "x\n" * 6)
  r.main()
  r.change("s", "x\n" * 5 + "y\n" + "x\n" * 5)


@case()
def its_block_removed_on_base_then_the_other_edited(r):
  _services(r)
  _nth(r, 2, "retries: 3", "retries: 9")
  r.main()
  r.change("s", BLOCK % "one")  # unique where it is edited, not at the fork
  r.edit("s", "retries: 3", "retries: 9")


@case()
def unrelated_history(r):
  r.g("checkout", "-q", "--orphan", "alone")
  r.commit("same files, no past")
  r.g("branch", "-q", "-M", "alone", "topic")


@case()
def on_a_side_the_base_threw_away(r):
  r.g("checkout", "-q", "-b", "side", "main")
  r.change("new", "n\n")
  r.edit("f", "line 5\n", "line 5 topic\n")
  r.topic()
  r.change("new", "n\n")  # in one commit here and two there, so no patch is alike
  r.edit("f", "line 5\n", "line 5 topic\n")
  r.g("reset", "-q", "--soft", "main")
  r.commit("both")
  r.move()
  r.g("merge", "-q", "--no-ff", "-s", "ours", "-m", "m", "side")


@case("patch", "main")
def blank_lines_around_it(r):
  r.main()
  r.change("s", "a\n\nb\n\nc\n")
  r.publish()
  r.g("checkout", "-q", "-B", "topic")
  r.edit("s", "b\n", "B\n")
  r.move()
  r.squash()


@case()
def a_submodule_the_config_ignores(r):
  ignore = '[submodule "sub"]\n\tpath = sub\n\turl = ./sub\n\tignore = all\n'
  r.change(".gitmodules", ignore)
  at = r.make("main", {"sub": ("160000", "1" * 40)}, "main")
  r.make(at, {"sub": ("160000", "2" * 40), "g": b"g\n"}, "topic")
  r.make(at, {"g": b"g\n"}, "main")
  r.publish()


@case()  # merged, but no telling which of the two blocks was meant
def right_block_squashed_base_moved(r):
  _services(r)
  _nth(r, 2, "retries: 3", "retries: 9")
  r.main()
  r.edit("s", "service one:", "# new\nservice one:")
  r.squash()


@case("patch", "main")
def unique_block_base_moved(r):
  r.work()
  r.main()
  r.edit("f", "line 25\n", "line 25 main\n")
  r.squash()


@case("patch", "main")
def dropped_idea_and_landed_rest(r):
  r.change("idea", "precious\n")
  r.g("rm", "-q", "idea")
  r.edit("f", "line 5\n", "line 5 t\n")
  r.squash()


@case()
def reverts_to_a_version_before_the_fork(r):
  r.main()
  r.edit("f", "line 5\n", "line 5 v2\n")
  r.publish()
  r.g("checkout", "-q", "-B", "topic")
  r.edit("f", "line 5 v2\n", "line 5\n")
  r.move()


@case("patch", "main")
def base_merged_into_it_then_squashed(r):
  r.work()
  r.move()
  r.topic()
  r.g("merge", "-q", "--no-edit", "main")
  r.change("more", "m\n")
  r.squash()


@case()
def takes_back_what_the_base_brought(r):
  r.work()
  r.move()
  r.topic()
  r.g("merge", "-q", "--no-edit", "main")
  r.g("rm", "-q", "z", "f")
  r.g("commit", "-q", "-m", "without z")
  r.move("y")


@case("content")
def landed_in_two_commits(r):
  r.work()
  r.main()
  r.change("new", "n\n")
  r.edit("f", "line 5\n", "line 5 topic\n")


@case()
def replaced_commit(r):
  r.work()
  r.move()
  true = r.rev("HEAD")
  r.g("checkout", "-q", "--detach", "HEAD~1")
  r.g("checkout", "-q", "topic", "--", "f", "new")
  fake = r.commit("fake")
  r.main()
  r.g("replace", true, fake)


@case()
def replaced_commit_and_a_setting_that_asks_for_it(r):
  """Git reads the setting after GIT_NO_REPLACE_OBJECTS, and it wins."""
  replaced_commit(r)
  r.g("config", "core.useReplaceRefs", "true")


@case()
def a_file_of_the_checkout_that_git_takes_for_its_blob(r):
  """When the index says that size and times agree, diff-tree reads the file in place of the blob."""
  r.g("config", "core.trustctime", "false")
  r.main()
  r.edit("f", "line 9\n", "line X\n")
  r.topic()
  r.edit("f", "line 9\n", "line T\n")
  p, when = os.path.join(r.d, "f"), (1_600_000_000, 1_600_000_000)
  os.utime(p, when)
  r.g("update-index", "--refresh")
  r.write("f", r.read("f").replace("line T\n", "line X\n"))
  os.utime(p, when)


@case()
def grafted_commit(r):
  r.work()
  r.move()
  with open(os.path.join(r.d, ".git", "info", "grafts"), "w") as f:
    f.write("%s %s\n" % (r.rev("main"), r.rev("topic")))


@case()
def shallow(r):
  r.work()
  r.squash()
  r.write(".git/shallow", r.rev("main~1") + "\n")


@case("ancestor", "topic")
def shallow_but_merged(r):
  true_merge(r)
  r.write(".git/shallow", r.rev("main~1") + "\n")


ODD = ["a b", 'q"uote', "new\nline", ":x", "-n", os.fsdecode(b"\xff\xfe"), "tab\there", "d/e f/g"]


@case("patch", "main~1")
def odd_names(r):
  files = {name: os.fsencode(name) + b"\n" for name in ODD}
  r.make("main", files, "topic")
  r.make(r.make("main", {"z": b"z\n"}), files, "main")
  r.make("main", {"later": b"l\n"}, "main")


@case()
def odd_name_differs(r):
  r.make("main", {ODD[5]: b"mine\n"}, "topic")
  r.make("main", {ODD[5]: b"theirs\n"}, "main")


@case("patch", "main")
def submodule_commit(r):
  r.make("main", {"sub": ("160000", "1" * 40)}, "topic")
  r.make(r.make("main", {"z": b"z\n"}), {"sub": ("160000", "1" * 40)}, "main")


@case("patch", "main")
def submodule_removed_and_the_base_moved(r):
  base = r.make("main", {"sub": ("160000", "1" * 40)}, "main")
  tip = LINES.replace("line 5\n", "line 5 topic\n")
  r.make(base, {"sub": (None, None), "f": tip.encode()}, "topic")
  moved = r.make(base, {"f": LINES.replace("line 25\n", "line 25 main\n").encode()}, "main")
  r.make(moved, {"sub": (None, None), "f": tip.replace("line 25\n", "line 25 main\n").encode()}, "main")


@case()
def other_submodule_commit(r):
  r.make("main", {"sub": ("160000", "1" * 40)}, "topic")
  r.make("main", {"sub": ("160000", "2" * 40)}, "main")


@case("patch", "main")
def thousands_of_files(r):
  files = {"some/rather/long/folder/name/file-%05d" % i: b"%d\n" % (i % 7) for i in range(3000)}
  r.make("main", files, "topic")
  r.make(r.make("main", {"z": b"z\n"}), files, "main")


@case("patch", "main~20")
def squash_among_many_alike(r):
  r.edit("f", "line 5\n", "line 5 topic\n")
  r.move()
  versions = lambda to: LINES.replace("line 5\n", "line 5 %s\n" % to)
  # the same file changed, more than one batch of patches before the right one is reached
  r.chain("f", [versions("v%d" % i) for i in range(20)] + [LINES, versions("topic")] + [versions("w%d" % i) for i in range(20)])
  r.g("reset", "-q", "--hard")


@case("patch", "main~450")
def base_grew_long_after(r):
  r.work()
  r.squash()
  r.chain("new", ["%d\n" % i for i in range(450)])


def build(top, name):
  r = Repo(top, name)
  CASES[name][0](r)
  r.publish()
  return r


def expected(r, want):
  if not want:
    return {}
  kind, commit, base, local = want
  return {"topic": {"kind": kind, "commit": commit and r.rev(commit), "base": base, "local": local}}


class Table(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    """Slow to make and only ever read, so built and asked once, side by side."""
    global TOP, MADE, SAID
    TOP = tempfile.mkdtemp(dir=ROOT)
    cls.addClassCleanup(shutil.rmtree, TOP, True)
    with ThreadPoolExecutor(8) as pool:
      MADE = dict(zip(CASES, pool.map(lambda n: build(TOP, n), CASES)))
      SAID = dict(zip(CASES, pool.map(lambda n: MADE[n].prove(), CASES)))

  def test_every_case(self):
    for name, (_, want) in CASES.items():
      with self.subTest(name):
        self.assertEqual(SAID[name], expected(MADE[name], want))

  def test_no_setting_changes_an_answer(self):
    settings = [("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"), ("diff.context", "0"), ("diff.submodule", "log"),
                ("diff.orderFile", "/nowhere"), ("diff.external", "false"), ("diff.suppressBlankEmpty", "true"), ("diff.ignoreSubmodules", "all"),
                ("diff.renames", "copies"), ("diff.interHunkContext", "9"), ("diff.algorithm", "histogram"), ("diff.indentHeuristic", "true"),
                ("core.quotePath", "false"), ("diff.x.textconv", "false"), ("log.decorate", "full")]
    config = os.path.join(TOP, "config")
    with open(config, "w") as f:
      f.write("".join('[%s]\n  %s = %s\n' % (k.rsplit(".", 1)[0].replace(".x", ' "x"'), k.rsplit(".", 1)[1], v) for k, v in settings))
      f.write("[core]\n  attributesFile = %s.attributes\n" % config)
    with open(config + ".attributes", "w") as f:
      f.write("* diff=x\n")
    names = ["squash", "unique_block_base_moved", "same_edit_other_block", "copied_block_edited_on_base", "odd_names",
             "submodule_commit", "other_submodule_commit", "binary", "binary_squashed", "squash_then_reverted",
             "blank_lines_around_it", "same_line_added_other_block", "a_submodule_the_config_ignores"]
    with mock.patch.dict(os.environ, GIT_CONFIG_GLOBAL=config, GIT_DIFF_OPTS="-u0", GIT_EXTERNAL_DIFF="false"):
      with ThreadPoolExecutor(8) as pool:
        said = dict(zip(names, pool.map(lambda n: landed.prove(MADE[n].d, [MADE[n].rev("topic")], MADE[n].bases()), names)))
    for name in names:
      with self.subTest(name):
        self.assertEqual(list(said[name].values()), list(expected(MADE[name], CASES[name][1]).values()))


# stashes ---------------------------------------------------------------
class Stashes(unittest.TestCase):
  def setUp(self):
    self.top = tempfile.mkdtemp(dir=ROOT)
    self.addCleanup(shutil.rmtree, self.top, True)

  def repo(self, name="app", **k):
    r = Repo(self.top, name, **k)
    r.main()
    return r

  def land(self, r, **files):
    """These files reach main and origin."""
    r.main()
    for name, text in files.items():
      r.write(name, text)
    r.commit()
    r.publish()

  def proof(self, r, kind, commit="main"):
    return {"kind": kind, "commit": commit and r.rev(commit), "base": "origin/main", "local": False}

  def test_work_only(self):
    r = self.repo()
    r.write("other", "stashed\n")
    r.g("stash", "-q")
    self.assertIsNone(r.stash_proof())
    self.land(r, other="stashed\n")
    self.assertEqual(r.stash_proof(), self.proof(r, "patch"))

  def test_the_same_edit_in_a_block_that_moved_is_not_it(self):
    r = self.repo()
    one, two = BLOCK % "one", (BLOCK % "two").replace("b: 2", "b: 7")
    self.land(r, s=one + two)
    r.write("s", one.replace("retries: 3", "retries: 9") + two)
    r.g("stash", "-q")
    one, two = one.replace("b: 2", "b: 7"), two.replace("b: 7", "b: 2")
    self.land(r, s=one + two)
    self.land(r, s=one + two.replace("retries: 3", "retries: 9"))
    self.assertIsNone(r.stash_proof())

  def test_what_was_staged_has_to_land_too(self):
    r = self.repo()
    r.write("other", "staged\n")
    r.g("add", "other")
    r.write("other", "work\n")
    r.g("stash", "-q")
    self.land(r, other="work\n")
    self.assertIsNone(r.stash_proof())
    self.land(r, other="staged\n")
    self.assertEqual(r.stash_proof(), self.proof(r, "content", ""))

  def test_staged_only(self):
    r = self.repo()
    r.write("other", "staged\n")
    r.g("add", "other")
    r.write("other", "o\n")
    r.g("stash", "-q")
    self.assertIsNone(r.stash_proof())
    self.land(r, other="staged\n")
    self.assertEqual(r.stash_proof(), self.proof(r, "patch"))

  def test_untracked_files(self):
    r = self.repo()
    r.write("other", "work\n")
    r.write("loose", "l\n")
    r.g("stash", "-q", "-u")
    self.land(r, other="work\n")
    self.assertIsNone(r.stash_proof())
    self.land(r, loose="other words\n")
    self.assertIsNone(r.stash_proof())
    self.land(r, loose="l\n")
    self.assertEqual(r.stash_proof(), self.proof(r, "content", ""))

  def test_untracked_files_alone(self):
    r = self.repo()
    r.write("loose", "l\n")
    r.g("stash", "-q", "-u")
    self.assertIsNone(r.stash_proof())
    self.land(r, loose="l\n")
    self.assertEqual(r.stash_proof(), self.proof(r, "content"))

  def test_made_on_a_commit_nothing_else_holds(self):
    r = self.repo()
    r.topic()
    r.change("mine", "only here\n")
    r.write("other", "work\n")
    r.g("stash", "-q")
    r.main()
    r.g("branch", "-q", "-f", "topic", "main")
    self.land(r, other="work\n")
    self.assertIsNone(r.stash_proof())
    self.land(r, mine="only here\n")  # now the commit under it has landed as well
    self.assertEqual(r.stash_proof(), self.proof(r, "patch", "main~1"))

  def test_the_commit_under_it_has_to_be_on_a_remote_base(self):
    r = self.repo()
    r.topic()
    r.change("mine", "only here\n")
    r.write("other", "work\n")
    r.g("stash", "-q")
    self.land(r, other="work\n")
    r.write("mine", "only here\n")
    r.commit()  # main alone has it, and is not pushed
    self.assertIsNone(r.stash_proof())

  def test_made_on_a_pushed_branch_that_is_not_merged(self):
    r = self.repo()
    r.topic()
    r.change("mine", "pushed\n")
    r.publish("topic")
    r.write("other", "work\n")
    r.g("stash", "-q")
    self.land(r, other="work\n")
    self.assertEqual(r.stash_proof(), self.proof(r, "patch"))

  def test_parents_that_are_not_git_s_are_refused(self):
    r = self.repo()
    r.write("other", "work\n")
    r.write("loose", "l\n")
    r.g("stash", "-q", "-u")
    self.land(r, other="work\n")
    (oid, parents), = r.stashes()
    self.assertEqual(landed.prove_stashes(r.d, [(oid, parents[:2])], r.bases()), {})

  def test_one_bad_stash_costs_the_others_nothing(self):
    r = self.repo()
    r.write("other", "work\n")
    r.g("stash", "-q")
    self.land(r, other="work\n")
    (oid, parents), = r.stashes()
    said = landed.prove_stashes(r.d, [("0" * 40, parents), (oid, parents), (r.rev("main"), [r.rev("main~1")])], r.bases())
    self.assertEqual(list(said), [oid])

  def test_without_origin_nothing_is_proven(self):
    r = self.repo(origin="")
    r.write("other", "work\n")
    r.g("stash", "-q")
    self.land(r, other="work\n")
    self.assertIsNone(r.stash_proof())


# bases, and what cannot be read ----------------------------------------
class Bases(unittest.TestCase):
  setUp = Stashes.setUp

  def squashed(self, name="app", push=True, **k):
    r = Repo(self.top, name, **k)
    r.work()
    r.squash()
    if push:
      r.publish()
    return r

  def test_a_base_that_is_only_local(self):
    r = self.squashed(push=False)
    self.assertEqual(r.bases(), [("origin/main", r.rev("main~1"), False), ("main", r.rev("main"), True)])
    self.assertEqual(r.prove()["topic"], {"kind": "patch", "commit": r.rev("main"), "base": "main", "local": True})

  def test_the_remote_goes_first_even_with_a_weaker_proof(self):
    r = self.squashed()
    r.g("branch", "develop", "topic")  # there the tip itself, but only here
    self.assertEqual((r.prove()["topic"]["base"], r.prove()["topic"]["kind"]), ("origin/main", "patch"))

  def test_no_origin(self):
    r = self.squashed(origin="")
    self.assertEqual(r.bases(), [("main", r.rev("main"), True)])
    self.assertTrue(r.prove()["topic"]["local"])

  def test_a_remote_by_another_name(self):
    r = self.squashed(origin="upstream")
    self.assertEqual(r.bases(), [("upstream/main", r.rev("main"), False)])
    self.assertEqual(r.prove()["topic"]["base"], "upstream/main")

  def test_each_commit_once_the_default_branch_first(self):
    r = self.squashed()
    for name in ("develop", "release", "trunk"):
      r.g("branch", name, "main~1" if name == "trunk" else "main")
    r.publish("develop", "release", "trunk")
    self.assertEqual([b[0] for b in r.bases()], ["origin/main", "origin/trunk"])
    r.g("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/release")
    self.assertEqual([b[0] for b in r.bases()], ["origin/release", "origin/trunk"])

  def test_many_tips_read_the_patches_of_the_base_once(self):
    r = Repo(self.top, "app")
    r.chain("other", ["%d\n" % i for i in range(40)])
    r.publish()
    tips = [r.make("main~40", {"other": b"tip %d\n" % i}, "t%d" % i) for i in range(6)]
    calls, run = [], landed._git
    with mock.patch.object(landed, "_git", lambda d, *a, **k: calls.append(a) or run(d, *a, **k)):
      self.assertEqual(landed.prove(r.d, tips, r.bases()), {})
    self.assertEqual(sum("--stdin" in a and "-p" in a for a in calls), 3)  # 40 of them, 16 at a time

  def test_an_older_tip_does_not_stretch_what_is_after_the_fork(self):
    r = Repo(self.top, "app")
    r.edit("f", "line 5\n", "line 5 old\n")  # topic forks at the first commit
    r.main()
    for to in ("v2", "v3"):
      r.change("g", to + "\n")
    r.g("checkout", "-q", "-b", "young")
    r.change("g", "v2\n")  # back to a version from before its fork
    r.move()
    r.publish()
    self.assertEqual(r.prove("young", "topic"), {})

  def test_tips_that_cannot_be_read_cost_the_others_nothing(self):
    r = self.squashed()
    said = landed.prove(r.d, ["0" * 40, r.rev("topic"), r.rev("main^{tree}")], r.bases() + [("gone", "1" * 40, False)])
    self.assertEqual(list(said), [r.rev("topic")])

  def drop(self, r, name):
    oid = r.rev(name)
    os.remove(os.path.join(r.d, ".git", "objects", oid[:2], oid[2:]))
    return oid

  def test_a_missing_blob_is_no_and_is_never_fetched(self):
    r = Repo(self.top, "app")
    r.work()
    r.main()
    r.edit("f", "line 25\n", "line 25 main\n")
    r.squash()
    r.publish()
    bases, tip = r.bases(), r.rev("topic")
    self.assertEqual(landed.prove(r.d, [tip], bases)[tip]["kind"], "patch")
    whole = os.path.join(self.top, "whole")
    shutil.copytree(r.d, whole)
    r.g("config", "remote.origin.url", whole)
    r.g("config", "remote.origin.promisor", "true")
    oid = self.drop(r, "main~1:f")  # what the commit on main was made on
    self.assertEqual(landed.prove(r.d, [tip], bases), {})
    self.assertFalse(os.path.exists(os.path.join(r.d, ".git", "objects", oid[:2], oid[2:])))

  def test_a_blob_that_only_the_checkout_still_has_is_no(self):
    r = Repo(self.top, "app")
    r.work()
    r.main()
    r.edit("f", "line 25\n", "line 25 main\n")  # no content proof, which needs no blob
    r.squash()
    r.publish()
    bases, tip = r.bases(), r.rev("topic")
    r.g("checkout", "-q", "main~1")  # git diffs the file it finds there, and only reading the blob fails
    self.drop(r, "main~1:f")
    self.assertEqual(landed.prove(r.d, [tip], bases), {})

  def test_an_old_fork_that_cannot_be_read_costs_the_others_nothing(self):
    r = Repo(self.top, "app")
    r.change("old", "o\n")
    r.move("a")
    r.g("rm", "-q", "a")
    r.g("commit", "-q", "-m", "a gone")
    r.g("checkout", "-q", "-b", "young")
    r.change("y", "y\n")
    r.main()
    r.change("y", "y\n", "landed")
    r.publish()
    bases, tips = r.bases(), [r.rev("topic"), r.rev("young")]
    self.drop(r, "main~2^{tree}")  # between the two forks
    self.assertEqual(list(landed.prove(r.d, tips, bases)), [tips[1]])

  def test_a_timeout_is_no(self):
    r = self.squashed()
    bases, tip = r.bases(), r.rev("topic")
    with mock.patch.object(repos, "TIMEOUT", 0):
      self.assertEqual(landed.prove(r.d, [tip], bases), {})
      self.assertEqual(landed.prove_stashes(r.d, [(tip, [tip, tip])], bases), {})

  def test_nothing_is_written_and_no_hook_runs(self):
    r = self.squashed()
    r.write("other", "work\n")
    r.g("stash", "-q")
    r.change("other", "work\n")
    r.publish()
    ran = os.path.join(self.top, "ran")
    hook = os.path.join(self.top, "hook")
    with open(hook, "w") as f:
      f.write("#!/bin/sh\ntouch '%s'\n" % ran)
    os.chmod(hook, 0o755)
    for name in ("post-index-change", "reference-transaction", "post-checkout", "pre-auto-gc"):
      shutil.copy(hook, os.path.join(r.d, ".git", "hooks", name))
    for key in ("core.fsmonitor", "diff.external", "diff.x.textconv"):
      r.g("config", key, hook)
    r.write(".git/info/attributes", "* diff=x\n")
    bases, stashes, tip = r.bases(), r.stashes(), r.rev("topic")
    if os.path.exists(ran):
      os.remove(ran)

    def seen():
      return {p: os.stat(p).st_mtime_ns for d, _, files in os.walk(r.d) for p in [d] + [os.path.join(d, f) for f in files]}
    before = seen()
    self.assertEqual((len(landed.prove(r.d, [tip], bases)), len(landed.prove_stashes(r.d, stashes, bases))), (1, 1))
    self.assertEqual(seen(), before)
    self.assertFalse(os.path.exists(ran))


# kept answers ------------------------------------------------------------
class Kept(unittest.TestCase):
  def setUp(self):
    self.top = tempfile.mkdtemp(dir=ROOT)
    self.addCleanup(shutil.rmtree, self.top, True)
    env = mock.patch.dict(os.environ, XDG_CACHE_HOME=os.path.join(self.top, "cache"))
    env.start()
    self.addCleanup(env.stop)
    landed._mem.clear()
    self.addCleanup(landed._mem.clear)
    self.file = os.path.join(self.top, "cache", "lidless", "landed.json")

  def repo(self, name="app", squashed=True):
    """topic is squashed into main, which origin has: a yes. side is nowhere: a no."""
    r = Repo(self.top, name)
    r.work()
    r.g("branch", "side", "main")
    r.g("checkout", "-q", "side")
    r.change("only", "here\n")
    if squashed:
      r.squash()
      r.publish()
    return r

  def scan(self, r):
    return repos.scan(repos.Found(r.d))

  def look(self, r):
    """(answer, the git commands it took), saved as at the end of a run."""
    seen, git = [], landed._git

    def counted(d, *args, **k):
      seen.append(args[0])
      return git(d, *args, **k)

    scanned = self.scan(r)
    with mock.patch.object(landed, "_git", counted), mock.patch.object(repos, "git", side_effect=AssertionError):
      got = landed.look(scanned)
    landed.save()
    return got, seen

  def known(self, r):
    scanned = self.scan(r)
    with mock.patch.object(landed, "_git", side_effect=AssertionError), mock.patch.object(repos, "git", side_effect=AssertionError):
      return landed.known([scanned]).get(scanned["path"])

  def stored(self):
    with open(self.file) as f:
      return json.load(f)

  def put(self, data):
    with open(self.file, "w") as f:
      f.write(data if isinstance(data, str) else json.dumps(data))

  def yes(self, r, kind="patch", base="origin/main", local=False, commit="main"):
    return {"kind": kind, "commit": commit and r.rev(commit), "base": base, "local": local}

  def test_a_second_look_is_at_most_one_call_per_base(self):
    r = self.repo()
    want = {r.rev("topic"): self.yes(r)}
    self.assertIsNone(self.known(r))
    first, calls = self.look(r)
    self.assertEqual(first, want)
    self.assertIn("diff-tree", calls)
    self.assertEqual(self.look(r), (want, ["rev-list"]))
    self.assertEqual(self.known(r), {r.rev("topic"): want[r.rev("topic")], r.rev("side"): None})

  def test_only_noes_cost_nothing(self):
    r = self.repo(squashed=False)
    self.assertEqual(self.look(r)[0], {})
    self.assertEqual(self.look(r), ({}, []))
    self.assertEqual(self.known(r), {r.rev("topic"): None, r.rev("side"): None})

  def test_nothing_to_ask_is_no_call(self):
    r = Repo(self.top, "app")
    self.assertEqual(self.look(r), ({}, []))
    self.assertEqual(self.known(r), {})
    self.assertFalse(os.path.exists(self.file))

  def test_a_local_base_and_no_trunk_against_it(self):
    r = self.repo(squashed=False)
    r.squash()
    r.g("branch", "develop", "topic")
    r.g("branch", "-D", "side")
    r.g("branch", "-D", "topic")
    self.assertEqual(self.look(r)[0], {})  # only a trunk stands there, which would be landed on itself
    for name in ("a", "topic"):  # listed before the trunk and after it
      r.g("branch", "-f", name, "main")
      r.g("branch", "-f", name, "develop")  # moved, so not a brand new one
      self.assertEqual(self.look(r)[0], {r.rev(name): self.yes(r, "ancestor", "develop", True, "develop")})
      r.g("branch", "-m", name, "topic")
    r.g("branch", "-D", "develop")
    want = {r.rev("topic"): self.yes(r, base="main", local=True)}
    self.assertEqual(self.look(r)[0], want)
    got, calls = self.look(r)
    self.assertEqual((got, calls), (want, ["rev-list"]))

  def test_a_yes_holds_for_a_later_base(self):
    r = self.repo()
    at = r.rev("main")
    self.look(r)
    r.move()
    r.publish()
    self.assertEqual(self.look(r)[0], {r.rev("topic"): self.yes(r, commit=at)})
    self.assertEqual(self.look(r)[1], ["rev-list"])
    self.assertEqual(self.known(r)[r.rev("topic")]["commit"], at)

  def test_a_later_base_is_one_call_when_only_the_yes_is_asked(self):
    r = self.repo()
    r.g("branch", "-D", "side")
    self.look(r)
    r.move()
    r.publish()
    got, calls = self.look(r)
    self.assertEqual(list(got), [r.rev("topic")])
    # the bases have moved, so they are read again; nothing is proven again
    self.assertEqual([c for c in calls if c not in ("remote", "symbolic-ref")], ["rev-list"])

  def test_a_rewritten_base_is_asked_again(self):
    r = self.repo()
    self.look(r)
    r.g("reset", "-q", "--hard", "HEAD~1")
    r.publish()
    self.assertIsNone(self.known(r))
    got, calls = self.look(r)
    self.assertEqual(got, {})
    self.assertIn("merge-base", calls)

  def test_a_rewritten_base_is_asked_again_when_the_yes_names_no_commit(self):
    r = self.repo(squashed=False)
    r.move()
    r.g("cherry-pick", "main~1..topic")
    r.publish()
    want = {r.rev("topic"): self.yes(r, "content", commit="")}
    self.assertEqual((self.look(r)[0], self.look(r)[0]), (want, want))
    r.g("reset", "-q", "--hard", "HEAD~2")
    r.change("z2", "rewritten\n")
    r.publish()
    self.assertIsNone(self.known(r))
    self.assertEqual(self.look(r)[0], {})

  def test_a_remote_by_another_name_is_said_so(self):
    r = self.repo()
    self.look(r)
    r.g("remote", "rename", "origin", "upstream")
    self.assertEqual(self.look(r)[0], {r.rev("topic"): self.yes(r, base="upstream/main")})

  def test_a_no_is_for_one_commit_of_the_base(self):
    r = self.repo(squashed=False)
    self.look(r)
    r.squash()
    r.publish()
    self.assertIsNone(self.known(r))
    self.assertEqual(self.look(r)[0], {r.rev("topic"): self.yes(r)})

  def test_what_failed_is_not_kept(self):
    r = self.repo()
    scanned, git = self.scan(r), landed._git
    for command in ("merge-base", "diff-tree", "rev-parse"):
      with self.subTest(command):

        def broken(d, *args, **k):
          if args[0] == command:
            raise repos.GitError("git %s took longer than 60 s" % command)
          return git(d, *args, **k)

        with mock.patch.object(landed, "_git", broken):
          self.assertEqual(landed.look(scanned), {})
        landed.save()
        self.assertEqual(self.stored()["repos"][scanned["path"]]["answers"], {})
    self.assertEqual(landed.look(scanned), {r.rev("topic"): self.yes(r)})

  def test_an_unreadable_object_is_not_kept(self):
    r = self.repo(squashed=False)
    r.main()
    r.edit("f", "line 25\n", "line 25 main\n")
    r.g("merge", "-q", "--squash", "topic")
    r.g("commit", "-q", "-m", "squashed")
    r.publish()
    blob = r.rev("topic~2:f")  # the old side of the patch
    at = os.path.join(r.d, ".git", "objects", blob[:2], blob[2:])
    os.rename(at, at + ".away")
    scanned = self.scan(r)
    landed.look(scanned)
    landed.save()
    os.rename(at + ".away", at)
    self.assertIn(r.rev("topic"), self.look(r)[0])

  def test_a_damaged_file_says_nothing(self):
    r = self.repo()
    want, _ = self.look(r)
    scanned, good = self.scan(r), self.stored()
    path, = good["repos"]
    broken = ["", "{", "[]", '"x"', "[" * 100000, {"shape": landed.SHAPE}, {"shape": landed.SHAPE, "repos": []},
              {"shape": landed.SHAPE, "repos": {path: 1}}, {"shape": landed.SHAPE, "repos": {path: {"depth": "", "answers": []}}},
              {"shape": landed.SHAPE - 1, "repos": good["repos"]}]
    for entry in (None, 1, [], ["x"] * 6, [1, 2, 3, 4, 5, 6]):
      answers = {k: entry for k in good["repos"][path]["answers"]}
      broken.append({"shape": landed.SHAPE, "repos": {path: dict(good["repos"][path], answers=answers, bases=entry)}})
    for data in broken:
      with self.subTest(str(data)[:80]):
        self.put(data)
        self.assertEqual(landed.known([scanned]), {})
    self.assertEqual(landed.look(scanned), want)
    landed.save()
    self.assertEqual(self.look(r), (want, ["rev-list"]))

  def test_an_edited_file_does_not_say_yes(self):
    r = self.repo(squashed=False)
    self.look(r)
    data = self.stored()
    for entry in next(iter(data["repos"].values()))["answers"].values():
      entry[1] = "content"
    self.put(data)
    self.assertIsNone(self.known(r))
    self.assertEqual(self.look(r)[0], {})

  def test_a_yes_names_a_commit_that_is_in_the_base(self):
    r = self.repo(squashed=False)
    self.look(r)
    data = self.stored()
    (path, repo), = data["repos"].items()
    for key, entry in repo["answers"].items():
      for commit in (r.rev("side"), "1" * 40):
        entry[1:3] = "patch", commit  # sealed as if lidless had written it
        entry[5] = landed._seal(path, repo["depth"], key, entry[0], entry[1], entry[2], entry[4])
    self.put(data)
    got, calls = self.look(r)
    self.assertEqual(got, {})
    self.assertIn("merge-base", calls)

  def test_a_shallower_or_deeper_clone_asks_again(self):
    r = self.repo()
    want, _ = self.look(r)
    r.write(".git/shallow", r.rev("main~1") + "\n")
    self.assertIsNone(self.known(r))
    self.assertEqual(self.look(r)[0], {})
    os.remove(os.path.join(r.d, ".git", "shallow"))
    self.assertIsNone(self.known(r))
    self.assertEqual(self.look(r)[0], want)

  def test_what_nobody_asks_for_goes_after_30_days(self):
    a, b = self.repo("a"), self.repo("b")
    now, day = time.time(), 86400
    with mock.patch("time.time", return_value=now - 40 * day):
      self.look(a)
      self.look(b)
    self.assertIsNone(self.known(a))
    with mock.patch("time.time", return_value=now - 20 * day):
      self.look(a)
      self.look(b)
    self.look(a)  # asked again: stays
    with mock.patch("time.time", return_value=now + 15 * day):
      self.look(a)
      self.assertEqual(list(self.stored()["repos"]), [self.scan(a)["path"]])

  def test_private_and_whole(self):
    rs = [self.repo(n) for n in "abcd"]
    scans = [self.scan(r) for r in rs]
    with ThreadPoolExecutor(4) as pool:
      list(pool.map(landed.look, scans))
      self.assertFalse(os.path.exists(self.file))  # nothing is written per repo
      list(pool.map(lambda _: landed.save(), scans))
    self.assertEqual(os.stat(self.file).st_mode & 0o777, 0o600)
    self.assertEqual(os.listdir(os.path.dirname(self.file)), ["landed.json"])
    self.assertEqual(len(landed.known(scans)), 4)

  def test_another_run_s_answers_stay(self):
    a, b = self.repo("a"), self.repo("b")
    landed.look(self.scan(a))
    mine = dict(landed._mem)
    landed._mem.clear()
    self.look(b)
    landed._mem.update(mine)
    landed.save()
    self.assertEqual(len(self.stored()["repos"]), 2)

  def test_works_without_a_cache(self):
    r = self.repo()
    want = {r.rev("topic"): self.yes(r)}
    with open(os.path.join(self.top, "cache"), "w"):
      pass
    self.assertEqual(self.look(r)[0], want)
    self.assertEqual(self.look(r)[0], want)
    os.remove(os.path.join(self.top, "cache"))
    landed._mem.clear()
    os.makedirs(os.path.dirname(self.file))
    for name, fault in (("replace", OSError(28, "No space left on device")), ("fdopen", OSError(30, "Read-only file system"))):
      with self.subTest(name), mock.patch("os." + name, side_effect=fault):
        landed.look(self.scan(r))
        landed.save()
      self.assertEqual(os.listdir(os.path.dirname(self.file)), [])

  def test_never_raises(self):
    r = self.repo()
    scanned = self.scan(r)
    with mock.patch.object(landed, "_git", side_effect=RuntimeError):
      self.assertEqual(landed.look(scanned), {})
    self.assertEqual(landed.look({}), {})
    self.assertEqual(landed.known([{}]), {})

  def stash(self, r):
    r.g("checkout", "-q", "main")
    r.edit("f", "line 25\n", "line 25 stashed\n")
    r.g("reset", "-q", "--soft", "HEAD~1")
    r.g("stash", "-q")
    return r.rev("refs/stash")

  def test_stashes(self):
    r = Repo(self.top, "app")
    r.main()
    r.write("f", r.read("f").replace("line 25\n", "line 25 s\n"))
    r.g("stash", "-q")
    stash = r.rev("refs/stash")
    r.edit("f", "line 25\n", "line 25 s\n")
    r.publish()
    want = {stash: self.yes(r, "patch")}
    self.assertEqual(self.look(r)[0], want)
    self.assertEqual(self.look(r), (want, ["rev-list"]))
    self.assertEqual(self.known(r), want)

  def test_a_stash_is_asked_again_when_a_remote_ref_changes(self):
    r = Repo(self.top, "app")
    r.g("remote", "add", "fork", "https://example.com/me/app.git")
    r.main()
    r.change("held", "h\n")
    r.g("update-ref", "refs/remotes/fork/wip", "HEAD")  # only the other remote has what it stands on
    r.write("f", r.read("f").replace("line 25\n", "line 25 s\n"))
    r.g("stash", "-q")
    stash = r.rev("refs/stash")
    r.g("checkout", "-q", "-b", "up", "origin/main")
    r.edit("f", "line 25\n", "line 25 s\n")
    r.g("update-ref", "refs/remotes/origin/main", "up")
    self.assertIn(stash, self.look(r)[0])
    r.g("update-ref", "-d", "refs/remotes/fork/wip")
    self.assertIsNone(self.known(r))
    self.assertNotIn(stash, self.look(r)[0])

  def test_no_autostash(self):
    r = Repo(self.top, "app")
    r.write("f", "changed\n")
    r.write(".git/MERGE_AUTOSTASH", r.g("stash", "create") + "\n")
    r.g("checkout", "-q", "f")
    self.assertEqual(self.look(r), ({}, []))

  def test_a_branch_on_a_stash_has_the_stash_s_answer(self):
    r = Repo(self.top, "app")
    r.main()
    r.write("f", r.read("f").replace("line 25\n", "line 25 s\n"))
    r.write("loose", "only here\n")
    r.g("stash", "-q", "-u")
    stash = r.rev("refs/stash")
    r.g("branch", "kept", stash)
    r.edit("f", "line 25\n", "line 25 s\n")  # the work, not the untracked file
    r.publish()
    for _ in range(2):
      self.assertNotIn(stash, self.look(r)[0])

  def test_a_stash_dropped_since_the_scan_costs_the_tips_nothing(self):
    r = self.repo()
    r.write("f", "changed\n")
    r.g("stash", "-q")
    scanned = self.scan(r)
    r.g("stash", "drop", "-q")
    self.assertEqual(landed.look(scanned), {r.rev("topic"): self.yes(r)})


if __name__ == "__main__":
  unittest.main()