"""Every known way to hide work, judged as a user would: what `lidless check` says. A new way is a new row."""
import os
import shutil
import unittest

from lidless import cli, repos

from .world import World, _resolve, half_done, sh

SAFE, WORK, UNSURE = cli.SAFE, cli.WORK, cli.UNSURE
SAM = "Sam <sam@example.invalid>"


def app(then):
  """A row that starts from a clone in sync with its remote."""
  def make(w):
    w.clone()
    then(w)
  return make


def do(w, *commands, d="app"):
  for c in commands:
    w.git(d, *c.split())


def on_branch(w, d="app"):
  """A commit on a branch of its own, and back to main."""
  do(w, "checkout -q -b x", d=d)
  w.commit(d, "f")
  do(w, "checkout -q main", d=d)


def loose(w, d="app", **k):
  """A commit that the detached HEAD it was made on has left again."""
  do(w, "checkout -q --detach", d=d)
  oid = w.commit(d, "f", **k)
  do(w, "checkout -q --detach main", d=d)
  return oid


def pushed(w, *names):
  for name in names:
    w.commit("app", name)
  w.publish("app", "main")


def second(w):
  do(w, "worktree add -q --detach ../wt main")


def detached_commit(w):
  second(w)
  w.commit("wt")


def bare_clone(w):
  sh(w.at, "git", "clone", "-q", "--bare", os.path.join(w.top, "remotes", "app.git"), "x.git")
  do(w, "config remote.origin.fetch +refs/heads/*:refs/remotes/origin/*", "fetch -q", d="x.git")
  do(w, "update-ref refs/heads/main " + w.git("x.git", "commit-tree", "main^{tree}", "-p", "main", "-m", "work"), d="x.git")


def merged_here(w):
  on_branch(w)
  do(w, "merge -q --no-ff -m merged x")


def squashed(w):
  on_branch(w)
  do(w, "merge -q --squash x", "commit -q -m squashed")
  w.publish("app", "main")


def dropped_again(w):
  """x stands on old and drops what old added, then lands: old is the only one that has it."""
  do(w, "checkout -q -b old")
  w.commit("app", "g")
  do(w, "checkout -q -b x", "rm -q g")
  w.commit("app", "f")
  do(w, "checkout -q main", "merge -q --squash x", "commit -q -m squashed")
  w.publish("app", "main")


def landed_with_an_edit(w):
  squashed(w)
  do(w, "worktree add -q ../wt x")
  w.write("wt", "a", "edit\n")


def landed_here_only(w):
  on_branch(w)
  do(w, "merge -q --squash x", "commit -q -m squashed")


def landed_detached(w):
  squashed(w)
  do(w, "worktree add -q --detach ../wt x", "branch -q -D x")


def two_trunks(w):
  w.commit("app", "f")
  do(w, "branch dev")


def stash_landed(w):
  stash(w)
  w.commit("app", "a", "edit\n")
  w.publish("app", "main")


def stash_on_a_lost_commit(w):
  do(w, "checkout -q -b x")
  w.commit("app", "f")
  stash(w)
  do(w, "checkout -q main", "branch -q -D x")
  w.commit("app", "a", "edit\n")
  w.publish("app", "main")


def solved(w):
  _resolve(w, half_done(w, "merge")[1])


def worktree_ref(w):
  second(w)
  loose(w, "wt")
  do(w, "update-ref refs/worktree/x HEAD@{1}", d="wt")


def deleted(then):
  """A second worktree with something in it, whose folder is deleted afterwards."""
  def make(w):
    second(w)
    then(w)
    shutil.rmtree(os.path.join(w.at, "wt"))
  return app(make)


def marked(flag):
  def make(w):
    do(w, "update-index --%s a" % flag)
    w.write("app", "a", "edit\n")
  return app(make)


def stash(w):
  w.write("app", "a", "edit\n")
  do(w, "stash -q")


def autostash(w):
  pushed(w, "b")
  w.write("app", "a", "edit\n")
  w.git("app", "-c", "rebase.autoStash=true", "-c", "sequence.editor=echo break >", "rebase", "-q", "-i", "HEAD~1")


def rebase_from_detached(w, d="app"):
  do(w, "checkout -q --detach", d=d)
  w.commit(d, "f")
  w.git(d, "-c", "sequence.editor=echo break >", "rebase", "-q", "-i", "HEAD~1")


def bisect_from_detached(w):
  pushed(w, "b", "c")
  do(w, "checkout -q --detach")
  w.commit("app", "f")
  do(w, "bisect start", "bisect bad main", "bisect good main~2")


def left_out(how):
  """Only an edit in the worktree, so that nothing but the error can tell."""
  def make(w):
    second(w)
    w.write("wt", "a", "edit\n")
    admin = os.path.join(w.at, "app", ".git", "worktrees", "wt")
    if how == "missing":
      os.remove(os.path.join(admin, "gitdir"))
    elif how == "empty":
      w.write("app", ".git/worktrees/wt/gitdir", "")
    else:
      os.chmod(admin, 0)
      w.addCleanup(os.chmod, admin, 0o700)
  return app(make)


def moved(w):
  second(w)
  w.write("wt", "a", "edit\n")
  os.rename(os.path.join(w.at, "wt"), os.path.join(w.at, "away"))


def marked_bare(w):
  w.write("app", "a", "edit\n")
  do(w, "config core.bare true")


def submodules_marked_bare(w):
  w.clone("lib", None)
  for name in ("s1", "s2", "s3", "s4"):
    w.git("app", "submodule", "--quiet", "add", os.path.join(w.top, "remotes", "lib.git"), name)
  do(w, "commit -q -m lib")
  w.publish("app", "main")
  marked_bare(w)


def only_tags(author):
  """A repo with a remote, of which it has nothing but a tag."""
  def make(w):
    w.clone()
    w.git("app", "tag", "v1", w.git("app", "commit-tree", "main^{tree}", "-m", "work", GIT_AUTHOR_EMAIL=author))
    do(w, "init -q ../two")
    do(w, "remote add origin ../app", "fetch -q origin refs/tags/v1:refs/tags/v1", d="two")
    shutil.rmtree(os.path.join(w.at, "app"))
  return make


def submodule(then):
  def make(w):
    w.clone("lib", None)
    shutil.rmtree(os.path.join(w.at, "lib"))
    w.git("app", "submodule", "--quiet", "add", os.path.join(w.top, "remotes", "lib.git"), "lib")
    do(w, "commit -q -m lib")
    w.publish("app", "main")
    on_branch(w, "app/lib")
    then(w)
  return app(make)


def clone_inside(w):
  w.clone("lib", None)
  os.rename(os.path.join(w.at, "lib"), os.path.join(w.at, "app", "lib"))
  w.write("app", ".git/info/exclude", "lib/\n")
  w.commit("app/lib", "f")


LOSES = [
  ("a commit on a branch", app(on_branch), WORK),
  ("a commit on a detached worktree", app(detached_commit), WORK),
  ("a commit in a bare clone", app(bare_clone), WORK),
  ("a branch merged into a main that is not pushed", app(merged_here), WORK),
  ("a branch squashed into a main that is not pushed", app(landed_here_only), WORK),
  ("a branch below a landed one that dropped its file again", app(dropped_again), WORK),
  ("a landed branch with an edit in its worktree", app(landed_with_an_edit), WORK),
  ("main and dev with the same unpushed commit", app(two_trunks), WORK),
  ("a landed stash made on a commit nothing else holds", app(stash_on_a_lost_commit), WORK),
  ("a merge solved by hand", solved, WORK),
  ("only a tag holds it", app(lambda w: do(w, "tag v1 " + loose(w))), WORK),
  ("only an annotated tag holds it", app(lambda w: do(w, "tag -a -m x v1 " + loose(w))), WORK),
  ("only refs/keep/x holds it", app(lambda w: do(w, "update-ref refs/keep/x " + loose(w))), WORK),
  ("only refs/worktree/x of a second worktree holds it", app(worktree_ref), WORK),
  ("only refs/worktree/x of a deleted worktree holds it", deleted(lambda w: do(w, "update-ref refs/worktree/x " + loose(w, "wt"), d="wt")), WORK),
  ("the commit a rebase started from, in a deleted worktree", deleted(lambda w: rebase_from_detached(w, "wt")), WORK),
  ("only a tag holds it, and nothing else was fetched", only_tags("me@example.invalid"), WORK),
  ("an edit", app(lambda w: w.write("app", "a", "edit\n")), WORK),
  ("a new file", app(lambda w: w.write("app", "new")), WORK),
  ("an edit marked assume-unchanged", marked("assume-unchanged"), WORK),
  ("an edit marked skip-worktree", marked("skip-worktree"), WORK),
  ("a stash", app(stash), WORK),
  ("the autostash of a stopped rebase", app(autostash), WORK),
  ("a merge not committed that changes nothing", lambda w: half_done(w, "ours"), WORK),
  ("the commit a rebase started from, detached", app(rebase_from_detached), WORK),
  ("the commit a bisect started from, detached", app(bisect_from_detached), WORK),
  ("a worktree without its gitdir file", left_out("missing"), UNSURE),
  ("a worktree with an empty gitdir file", left_out("empty"), UNSURE),
  ("a worktree moved by hand", app(moved), UNSURE),
  ("a checkout marked bare", app(marked_bare), UNSURE),
  ("a checkout marked bare that is mostly submodules", app(submodules_marked_bare), UNSURE),
  ("work in a submodule", submodule(lambda w: None), WORK),
  ("work in a submodule without a checkout", submodule(lambda w: do(w, "submodule --quiet deinit -f lib")), WORK),
  ("work in a clone inside another repo", app(clone_inside), WORK),
]
if os.geteuid():  # root may read everything
  LOSES.append(("a worktree whose folder in .git cannot be read", left_out("unreadable"), UNSURE))


def all_pushed(w):
  on_branch(w)
  w.publish("app", "x")
  second(w)


def bisect(w):
  pushed(w, "b", "c")
  do(w, "bisect start", "bisect bad main", "bisect good main~2")


def edit_stop(w):
  pushed(w, "b")
  w.git("app", "-c", "sequence.editor=sed -i.bak 1s/pick/edit/", "rebase", "-q", "-i", "HEAD~1")


def sparse(w):
  pushed(w, "b/f")
  do(w, "sparse-checkout set")


def unchanged(w):
  pushed(w, "b")
  do(w, "update-index --assume-unchanged a", "update-index --skip-worktree b")


KEEPS = [
  ("all pushed", app(all_pushed), SAFE),
  ("a branch squashed into a pushed main", app(squashed), SAFE),
  ("a detached worktree on a commit that was squashed into a pushed main", app(landed_detached), SAFE),
  ("a stash whose edit is on a pushed main", app(stash_landed), SAFE),
  ("a bisect with everything pushed", app(bisect), SAFE),
  ("a rebase -i stopped at an edit with everything pushed", app(edit_stop), SAFE),
  ("the bare layout with checkouts inside", lambda w: w.bare(), SAFE),
  ("a sparse checkout", app(sparse), SAFE),
  ("others' commits that only a tag holds", app(lambda w: do(w, "tag v1 " + loose(w, author=SAM))), SAFE),
  ("others' commits that only a tag holds, and nothing else was fetched", only_tags("sam@example.invalid"), SAFE),
  ("a note", app(lambda w: do(w, "notes add -m x")), SAFE),
  ("marked files without an edit", app(unchanged), SAFE),
  ("an empty leftover folder in .git/worktrees", app(lambda w: os.makedirs(os.path.join(w.at, "app", ".git", "worktrees", "x"))), SAFE),
]


def check(row):
  """What `check` says of a world of its own, or why the world could not be made."""
  w = World()
  w.setUp()
  try:
    row[1](w)
    return cli.main(["check", "--quiet", "--no-github", w.at])
  except Exception as e:
    return repr(e)
  finally:
    w.doCleanups()


class Verdict(unittest.TestCase):
  def judge(self, table):
    got = {row[0]: said for row, said in repos.each(check, table)}
    self.assertEqual(got, {name: want for name, _, want in table})

  def test_no_way_to_hide_work_gives_safe(self):
    self.judge(LOSES)

  def test_what_loses_nothing_is_safe(self):
    self.judge(KEEPS)


if __name__ == "__main__":
  unittest.main()
