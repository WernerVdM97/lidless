"""A merge, rebase, cherry-pick, revert or bisect that is not finished."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from lidless import cli, github, repos, views

from . import ROOT
from .fake import answer, branch, node, repo, state, tree
from .world import World, half_done, stops

# (case, where): word, (commit, files, merge) counted. A merge with conflicts also holds the file that came over, a rebase at its second commit the first one
CASES = {
  ("merge", "main"): ("merge", (0, 2, 1)), ("merge", "tree"): ("merge", (0, 2, 1)), ("merge", "bare"): ("merge", (0, 2, 1)),
  ("ours", "main"): ("merge", (0, 0, 1)), ("ours", "tree"): ("merge", (0, 0, 1)), ("ours", "bare"): ("merge", (0, 0, 1)),
  ("rebase", "main"): ("rebase", (1, 1, 0)), ("rebase", "tree"): ("rebase", (1, 1, 0)), ("rebase", "bare"): ("rebase", (1, 1, 0)),
  ("am", "main"): ("am", (0, 0, 0)),
  ("pick", "main"): ("cherry-pick", (0, 1, 0)), ("picks", "main"): ("cherry-pick", (1, 0, 0)),
  ("revert", "main"): ("revert", (0, 1, 0)), ("reverts", "main"): ("revert", (1, 0, 0)),
  ("bisect", "main"): ("bisect", (0, 0, 0)),
  ("nested", "main"): ("rebase", (0, 0, 1)),  # a merge inside a rebase: the outer one names it
}
DETACHED = ("rebase", "bisect", "nested")


def setUpModule():
  """Slow to make and only ever read, so built once, side by side."""
  global WORLD, MADE
  WORLD = World.__new__(World)
  WORLD.top = tempfile.mkdtemp(dir=ROOT)
  WORLD.at = os.path.join(WORLD.top, "code")
  os.makedirs(WORLD.at)
  with ThreadPoolExecutor(8) as pool:
    MADE = dict(zip(CASES, pool.map(lambda k: half_done(WORLD, *k), CASES)))


def tearDownModule():
  shutil.rmtree(WORLD.top, True)


def path(case, where="main"):
  return os.path.join(WORLD.at, MADE[case, where][0])


def scan(case, where="main"):
  return repos.scan(repos.Found(path(case, where)))


def item(r, case, where="main"):
  """The item whose brick stands for the checkout in that state."""
  if case in DETACHED:
    return next(b for b in r["bricks"] if b["kind"] == "tree" and b["doing"])
  return next(b for b in r["bricks"] if b["name"] == "feature/x")


def of_checkout(r):
  return [b for b in r["branches"] + r["trees"] if b["name"] == "feature/x" or b["doing"]]


def run(*args):
  out = io.StringIO()
  with contextlib.redirect_stdout(out):
    code = cli.main(list(args) + ["--no-github"])
  return code, out.getvalue()


def text(s, w=148, h=39):
  return "\n".join(views.draw(s, w, h).text())


class States(unittest.TestCase):
  def test_each_is_named_counted_and_never_green(self):
    def one(key):
      r = scan(*key)
      b, (word, counts) = item(r, *key), CASES[key]
      self.assertEqual(r["error"], "", key)
      self.assertEqual((b["doing"], (r["commit"], r["edit"] + r["new"], r["merge"])), (word, counts), key)
      self.assertEqual(r["n"], sum(counts), key)
      self.assertEqual([x["name"] for x in of_checkout(r) if x["clear"] or views.tone(x) == "green"], [], key)
      self.assertEqual(run("check", "-q", path(*key))[0], 1 if sum(counts) else 0, key)
    with ThreadPoolExecutor(8) as pool:
      list(pool.map(one, [k for k in CASES]))

  def test_the_brick_carries_the_marker(self):
    for key in CASES:
      r = scan(*key)
      mark = "!W" if key[0] in DETACHED else "!F"
      for w, h in ((148, 39), (50, 40)):
        self.assertIn(mark, text(state([r], "plain"), w, h), key + (w,))
      s = state([r], "plain")
      s.zoom(r["path"])
      self.assertIn(mark, text(s), key)

  def test_a_merge_that_changes_nothing_is_yellow_work(self):
    r = scan("ours")
    self.assertEqual(views.tone(item(r, "ours")), "yellow")
    self.assertEqual(r["bricks"][0]["name"], "feature/x")
    self.assertFalse(views.verdict([r])[1])

  def test_a_rebase_says_what_and_where(self):
    r = scan("rebase")
    b = item(r, "rebase")
    self.assertEqual((b["rebasing"], b["step"]), ("feature/x", "2 of 2"))

  def test_an_answer_from_github_keeps_it_and_so_does_a_second(self):
    for case in ("ours", "am", "bisect"):
      r = scan(case)
      oid = next(b["oid"] for b in r["branches"] if b["name"] == "feature/x")
      i = [n for n, _ in github._branches(r)].index("feature/x")
      data = github._digest(r, answer(merged={i: (9, oid)}))
      for _ in range(2):
        github.apply(r, data, github.recount(r, data))
        self.assertEqual([x["name"] for x in of_checkout(r) if x["clear"]], [], case)
        self.assertEqual((r["merge"], r["n"]), (int(case == "ours"), int(case == "ours")), case)


class Words(unittest.TestCase):
  def test_the_footer_says_what_ends_it(self):
    for case, said, end in (("ours", "merge not committed", "git merge --continue or --abort"),
                            ("rebase", "rebase of feature/x stopped at 2 of 2", "git rebase --continue or --abort"),
                            ("am", "am stopped at 1 of 1", "git am --continue or --abort"),
                            ("picks", "cherry-pick not finished", "git cherry-pick --continue or --abort"),
                            ("reverts", "revert not finished", "git revert --continue or --abort"),
                            ("bisect", "bisect running", "git bisect reset"),
                            ("nested", "merge not committed", "git rebase --continue or --abort")):
      r = scan(case)
      s = state([r], "plain")
      b = item(r, case)
      s.hot = ("brick", r["path"]) + views.ident(b)
      for w, h in ((148, 39), (148, 24)):  # a footer of three lines, and of two
        foot = text(s, w, h)
        self.assertIn(said, foot, case)
        self.assertIn(end, foot, case)
        if case in ("ours", "am", "bisect"):
          self.assertNotIn("in sync", foot, case)

  def test_a_narrow_footer_keeps_the_step_and_the_way_out(self):
    b = tree("t", doing="rebase", held=True, rebasing="feature/" + "long-name-" * 6, step="3 of 5", subject="work")
    s = state([repo("a", [], [b])], "plain")
    s.hot = ("brick", s.repos[0]["path"]) + views.ident(b)
    foot = text(s, 50, 40)
    self.assertIn("stopped at 3 of 5", foot)
    self.assertIn("git rebase --continue or --abort", foot)

  def test_the_repo_is_not_called_clean(self):
    r = scan("ours")
    s = state([r], "plain")
    foot = text(s)
    self.assertIn("merge not committed", foot)
    self.assertNotIn("\u2713 clean", foot)
    self.assertIn("1 merge", text(s))
    self.assertIn("1 half done", text(s))
    s.g.__init__("nerd")
    self.assertNotIn("clean", "".join(p[0] for p in views.about_repo(s, r)[1][0]))

  def test_nothing_half_done_says_nothing(self):
    s = state([repo("a", [branch("x", commit=1)])], "plain")
    for word in ("half done", "merge", "!F"):
      self.assertNotIn(word, text(s))

  def test_the_bar_drops_the_note_without_room(self):
    s = state([repo("a", [], [tree("t", doing="bisect")])], "plain")
    self.assertIn("1 half done", text(s).split("\n")[0])
    self.assertNotIn("half done", text(s, 40, 14).split("\n")[0])

  def test_the_wall_has_a_place_for_a_repo_with_only_a_bisect(self):
    r = scan("bisect")
    self.assertTrue(views.on_wall(r))
    self.assertNotIn("\u2713 1 clean", text(state([r], "plain")))

  def test_the_one_line_per_repo_shows_it(self):
    rs = [repo("repo%d" % i, [branch("x", commit=1)]) for i in range(27)]
    rs.append(repo("zz", [branch("x", merge=1, doing="merge")], [tree("t", branch="x", merge=1, doing="merge")]))
    s = state(rs, "plain")
    line = next(line for line in text(s, 50, 40).split("\n") if " zz " in line)
    self.assertIn("!", line)

  def test_ls_and_json(self):
    out = run("ls", path("ours"))[1]
    self.assertRegex(out, r"ours +merge not committed")
    self.assertIn("work only on this machine", out)
    self.assertRegex(run("ls", path("rebase", "tree"))[1], r" 1 +rebase not finished")
    self.assertIn("bisect running", run("ls", path("bisect"))[1])
    got = json.loads(run("ls", "--json", path("ours"))[1])
    self.assertEqual((got["safe"], got["repos"][0]["merge"]), (False, 1))
    self.assertEqual([(i["name"], i["doing"]) for i in got["repos"][0]["items"]], [("feature/x", "merge")])


class Started(World):
  """A rebase or bisect that started from a detached HEAD: only git's state files still name its commits."""

  def start(self, name, detach=True):
    self.clone(name)
    self.git(name, "checkout", "-q", "-b", "other")
    self.commit(name, "o")
    self.publish(name, "other")
    self.git(name, "checkout", "-q", *(["--detach"] if detach else ["-b", "feature/x"]), "main")
    for i in range(3):
      self.commit(name, "f%d" % i)
    return os.path.join(self.at, name)

  def rebase(self, name):
    """Stopped before the first pick."""
    edit = 'f(){ { echo break; cat "$1"; } > "$1.n"; mv "$1.n" "$1"; }; f'
    self.git(name, "rebase", "-q", "-i", "other", GIT_SEQUENCE_EDITOR=edit)

  def bisect(self, name):
    self.git(name, "bisect", "start")
    self.git(name, "bisect", "bad", "HEAD")
    self.git(name, "bisect", "good", "main")

  def seen(self, path):
    """(commits of the repo, {(kind, branch): commits} of the bricks that hold any)"""
    r = repos.scan(repos.Found(path))
    self.assertEqual(r["error"], "")
    self.assertEqual(run("check", "-q", path)[0], 1)
    return r["commit"], {(b["kind"], b["name"] if b["kind"] == "branch" else b["branch"]): b["commit"] for b in r["bricks"] if b["commit"]}

  def test_its_commits_count_and_its_brick_has_them(self):
    path = self.start("a")
    self.rebase("a")
    self.assertEqual(self.seen(path), (3, {("tree", ""): 3}))
    path = self.start("b")
    self.bisect("b")
    self.assertEqual(self.seen(path), (3, {("tree", ""): 3}))  # its HEAD holds some of them too
    self.git("b", "checkout", "-q", "main")  # the checkout has a branch now, which does not hold them
    self.assertEqual(self.seen(path), (3, {("tree", "main"): 3}))
    self.git("b", "checkout", "-q", "-b", "keep", self.git("b", "rev-parse", "refs/bisect/bad"))
    self.assertEqual(self.seen(path), (3, {("branch", "keep"): 3}))  # now one does

  def test_those_of_a_branch_are_shown_once(self):
    for name, start in (("a", self.rebase), ("b", self.bisect)):
      path = self.start(name, detach=False)
      start(name)
      self.git(name, "checkout", "-q", "--detach", "main")
      self.assertEqual(self.seen(path), (3, {("branch", "feature/x"): 3}), name)
    r = repos.scan(repos.Found(os.path.join(self.at, "a")))
    tip = next(b["oid"] for b in r["branches"] if b["name"] == "feature/x")
    self.assertEqual(repos.count(r, {tip}), (0, 0))  # a proof covers what the rebase started from

  def test_a_start_that_cannot_be_followed_is_an_error(self):
    self.start("a")
    self.rebase("a")
    self.start("b")
    self.bisect("b")
    for name, state, bad in (("a", "rebase-merge/orig-head", ("f" * 40, "junk", "", None)), ("b", "BISECT_START", ("f" * 40, "junk", "", None))):
      at = os.path.join(self.at, name, ".git", state)
      with open(at) as f:
        good = f.read()
      tree = self.git(name, "rev-parse", "HEAD^{tree}")  # an id, but of no commit
      for text in bad + (tree,):
        os.remove(at)
        if text is not None:
          self.write(name, ".git/" + state, text + "\n")
        r = repos.scan(repos.Found(os.path.join(self.at, name)))
        self.assertNotEqual(r["error"], "", (state, text))
        self.assertFalse(views.verdict([r])[1])
        self.write(name, ".git/" + state, good)


class Odd(World):
  def scan(self, name):
    return repos.scan(repos.Found(os.path.join(self.at, name)))

  def test_odd_files_do_not_crash(self):
    name, d = half_done(self, "rebase")
    self.write(d, ".git/rebase-merge/msgnum", "soon\n")
    self.write(d, ".git/rebase-merge/head-name", "detached HEAD\n")
    r = self.scan(name)
    b = next(t for t in r["trees"] if t["doing"])
    self.assertEqual((r["error"], b["doing"], b["rebasing"], b["step"]), ("", "rebase", "", ""))

  @unittest.skipIf(os.geteuid() == 0, "root reads everything")
  def test_what_cannot_be_read_is_an_error(self):
    name, d = half_done(self, "rebase")
    at = os.path.join(self.at, d, ".git", "rebase-merge", "msgnum")
    os.chmod(at, 0)
    self.addCleanup(os.chmod, at, 0o600)
    r = self.scan(name)
    self.assertIn("msgnum", r["error"])
    self.assertFalse(views.verdict([r])[1])

  def test_a_submodule_with_and_without_its_checkout(self):
    self.clone("lib")
    self.clone("app")
    self.git("app", "submodule", "add", "-q", os.path.join(self.top, "remotes", "lib.git"), "sub")
    sub = "app/sub"  # its .git file points there relatively
    self.git(sub, "checkout", "-q", "-b", "feature/x", "origin/develop")
    self.git(sub, "merge", "-q", "--no-commit", "--no-ff", "-s", "ours", self.commit_on(sub))
    for gone in (False, True):
      if gone:
        self.git("app", "submodule", "deinit", "-q", "-f", "sub")
      rs = [r for r in repos.load([os.path.join(self.at, "app")]) if r["nested"]]
      self.assertEqual([(r["error"], r["merge"]) for r in rs], [("", 1)], gone)

  def test_one_branch_in_two_checkouts_adds_up(self):
    name, d = half_done(self, "ours")
    self.write(d, "one")
    self.git(name, "worktree", "add", "-q", "--force", "../twice", "feature/x")
    self.write("twice", "two")
    r = self.scan(name)
    b = next(b for b in r["branches"] if b["name"] == "feature/x")
    self.assertEqual((b["new"], sorted(n for _, n in b["files"]), b["merge"], b["doing"], b["held"], b["clear"]),
                     (2, ["one", "two"], 1, "merge", True, False))
    github.apply(r, github._digest(r, answer(branches={[n for n, _ in github._branches(r)].index("feature/x"): [node(9, b["oid"])]})), (0, 0, [], {}))
    b = next(b for b in r["branches"] if b["name"] == "feature/x")
    self.assertEqual((views.tone(b), b["clear"]), ("yellow", False))

  def test_a_marker_that_cannot_be_read_is_not_taken_as_absent(self):
    name, _ = half_done(self, "ours")
    real = os.lstat

    def lstat(path, *a, **k):
      if str(path).endswith("MERGE_HEAD"):
        raise PermissionError(13, "Permission denied")
      return real(path, *a, **k)
    with mock.patch("os.lstat", lstat):
      r = self.scan(name)
    self.assertIn("MERGE_HEAD", r["error"])
    self.assertFalse(views.verdict([r])[1])

  def test_a_branch_without_a_commit_keeps_what_was_started(self):
    self.clone()
    oid = self.git("app", "rev-parse", "HEAD")
    self.git("app", "checkout", "-q", "--orphan", "fresh")
    self.git("app", "rm", "-q", "-r", "-f", ".")
    self.write("app", ".git/MERGE_HEAD", oid + "\n")
    b = next(b for b in self.scan("app")["branches"] if b["name"] == "fresh")
    self.assertEqual((b["doing"], b["merge"], b["held"]), ("merge", 1, True))

  def commit_on(self, d):
    """A commit on origin/main that HEAD does not have."""
    self.commit(d, "z")
    oid = self.git(d, "rev-parse", "HEAD")
    self.git(d, "update-ref", "refs/remotes/origin/main", oid)
    self.git(d, "reset", "-q", "--hard", "HEAD~1")
    return oid


if __name__ == "__main__":
  unittest.main()
