"""Real repos in a temporary folder."""
import os
import shutil
import subprocess
import tempfile
import unittest

from . import ROOT


def sh(d, *args, **env):
  p = subprocess.run(args, cwd=d, env=dict(os.environ, **env), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                     stderr=subprocess.STDOUT, universal_newlines=True, timeout=60)
  if p.returncode:
    raise AssertionError("%s: %s" % (" ".join(args), p.stdout))
  return p.stdout.strip()


class World(unittest.TestCase):
  def setUp(self):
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
