"""Real repos in a temporary folder."""
import os
import shutil
import subprocess
import tempfile
import unittest

from lidless import act

from . import ROOT


def sh(d, *args, **env):
  p = subprocess.run(args, cwd=d, env=dict(os.environ, **env), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                     stderr=subprocess.STDOUT, universal_newlines=True, timeout=60)
  if p.returncode:
    raise AssertionError("%s: %s" % (" ".join(args), p.stdout))
  return p.stdout.strip()


class World(unittest.TestCase):
  def setUp(self):
    act._over.clear()  # a test before this one in the same process may have ended lidless
    self.addCleanup(act._over.clear)
    self.top = tempfile.mkdtemp(dir=ROOT)
    self.addCleanup(shutil.rmtree, self.top, True)
    self.at = os.path.join(self.top, "code")
    os.makedirs(self.at)

  def git(self, d, *args, **env):
    return sh(os.path.join(self.at, d), "git", *args, **env)

  def write(self, d, name, text="x\n"):
    path = os.path.join(self.at, d, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
      f.write(text)
    return path

  def commit(self, d, name="a", text=None, author="Me <me@example.invalid>", msg="work"):
    self.write(d, name, text or os.urandom(4).hex())
    self.git(d, "add", "-A")
    self.git(d, "commit", "-q", "-m", msg, "--author", author)
    return self.git(d, "rev-parse", "HEAD")

  def used(self, d, name, at="main"):
    """A branch at a commit that had one of its own before, so not a brand new one."""
    self.git(d, "branch", name, at)
    self.git(d, "update-ref", "-m", "commit: elsewhere", "refs/heads/" + name, self.git(d, "commit-tree", "-m", "elsewhere", at + "^{tree}"))
    self.git(d, "branch", "-f", name, at)

  def clone(self, name="app", url="https://github.com/acme/%s.git"):
    """A clone in sync with its remote, one commit on main and one on develop."""
    up = os.path.join(self.top, "remotes", name + ".git")
    os.makedirs(up)
    sh(up, "git", "init", "-q", "--bare")
    sh(self.at, "git", "clone", "-q", up, name)
    self.commit(name, msg="first")
    self.publish(name, "main", "main:develop")
    self.git(name, "remote", "set-head", "origin", "main")
    self.git(name, "branch", "-q", "-u", "origin/main")
    if url:
      self.git(name, "config", "remote.origin.url", url % name)
    return name

  def publish(self, d, *refs):
    """As after a push: the remote has the commits and the clone knows. The remote fetches them, nothing is pushed."""
    name = d.split("/")[0]
    up = os.path.join(self.top, "remotes", name + ".git")
    sh(up, "git", "fetch", "-q", os.path.join(self.at, d), *["+" + r if ":" in r else "+%s:%s" % (r, r) for r in refs])
    self.git(d, "fetch", "-q", up, "+refs/heads/*:refs/remotes/origin/*")

  def bare(self, name="app"):
    """The same clone with its checkout inside, as `ghq get --clean-bare` lays it out."""
    d = os.path.join(self.at, name)
    self.clone(name)
    os.rename(d, d + ".old")
    os.makedirs(d)
    os.rename(os.path.join(d + ".old", ".git"), os.path.join(d, ".git"))
    shutil.rmtree(d + ".old")
    self.git(name, "config", "core.bare", "true")
    self.git(name, "worktree", "add", "-q", "--force", "main", "main")
    return name


def stops(w, d, *args):
  """git that has to stop half way: it fails, and leaves its state behind."""
  p = subprocess.run(("git",) + args, cwd=os.path.join(w.at, d), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                     stderr=subprocess.STDOUT, universal_newlines=True, timeout=60)
  if not p.returncode:
    raise AssertionError("git %s did not stop: %s" % (" ".join(args), p.stdout))


def _resolve(w, d):
  w.write(d, "f", "both\n")
  w.git(d, "add", "f")
  w.git(d, "commit", "-q", "--no-edit")


def _am(w, d):
  patch = os.path.join(w.top, os.path.basename(w.at.rstrip("/") + d.replace("/", "-")) + ".patch")
  with open(patch, "w") as f:
    f.write(w.git(d, "format-patch", "-1", "--stdout", "other~1") + "\n")
  stops(w, d, "am", patch)


def _series(w, d, *args):
  """Two picks, the first solved with a plain commit: only sequencer/ is left."""
  stops(w, d, *args)
  _resolve(w, d)


def _bisect(w, d):
  w.git(d, "bisect", "start")
  w.git(d, "bisect", "bad", "HEAD")
  w.git(d, "bisect", "good", "HEAD~2")


def _nested(w, d):
  stops(w, d, "rebase", "--exec", "false", "HEAD~1")
  w.git(d, "merge", "-q", "--no-commit", "-s", "ours", "other")


HALF = {
  "merge": lambda w, d: stops(w, d, "merge", "other"),
  "ours": lambda w, d: w.git(d, "merge", "-q", "--no-commit", "-s", "ours", "other"),
  "rebase": lambda w, d: stops(w, d, "rebase", "other"),
  "am": _am,
  "pick": lambda w, d: stops(w, d, "cherry-pick", "other~1"),
  "picks": lambda w, d: _series(w, d, "cherry-pick", "other~1", "other"),
  "revert": lambda w, d: stops(w, d, "revert", "--no-edit", "HEAD~2"),
  "reverts": lambda w, d: _series(w, d, "revert", "--no-edit", "HEAD~2", "HEAD~1"),
  "bisect": _bisect,
  "nested": _nested,
}


def half_done(w, case, where="main"):
  """A clone with feature/x, merged into develop, left in the half done state `case`. Its checkout is the
  main one, a second worktree, or one inside a bare repo. Gives (repo, checkout)."""
  name = "%s-%s" % (where, case)
  if where == "bare":
    w.bare(name)
    d = name + "/x"
    w.git(name, "worktree", "add", "-q", "-b", "feature/x", "x")
  else:
    w.clone(name)
    d = name
    if where == "tree":
      d = name + "-wt"
      w.git(name, "worktree", "add", "-q", "-b", "feature/x", "../" + d)
    else:
      w.git(name, "checkout", "-q", "-b", "feature/x")
  w.commit(d, "f", "base\n")
  w.git(d, "branch", "other")
  w.commit(d, "g", "mine\n")
  w.commit(d, "f", "ours\n")
  w.git(d, "checkout", "-q", "other")
  w.commit(d, "f", "theirs\n")
  w.commit(d, "h", "theirs too\n")
  w.git(d, "checkout", "-q", "feature/x")
  w.publish(name, "feature/x", "other", "feature/x:develop")
  HALF[case](w, d)
  return name, d
