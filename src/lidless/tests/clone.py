"""A clone in which a branch and a stash have landed, and what the tests of clean.py ask of it. Only ever in throwaway repos."""
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from lidless import clean, github, repos

from . import ROOT
from .world import sh

LINES = "".join("line %d\n" % i for i in range(240))
URL = "https://example.com/acme/app"
DAY = 86400
_made = {}


class Clone:
  """A clone at a path. A fetch is made up: refs and FETCH_HEAD are written as git does."""

  def __init__(self, d):
    self.d = d

  def g(self, *args, **env):
    return sh(self.d, "git", *args, **env)

  def rev(self, name):
    return self.g("rev-parse", name)

  def edit(self, n, text="new"):
    path = os.path.join(self.d, "f")
    with open(path) as f:
      lines = f.read().split("\n")
    lines[n] = "line %d %s" % (n, text)
    with open(path, "w") as f:
      f.write("\n".join(lines))

  def commit(self, n, text="new", *args):
    self.edit(n, text)
    self.g("commit", "-qam", "edit %d %s" % (n, text), *args)
    return self.rev("HEAD")

  def fetch(self, *names, url=URL, age=0, **more):
    """The remote has these branches as they are here, more: {name: commit}."""
    found = dict({n: self.rev("refs/heads/" + n) for n in names}, **more)
    lines = ""
    for name, oid in found.items():
      self.g("update-ref", "refs/remotes/origin/" + name, oid)
      lines += "%s\t%s\tbranch '%s' of %s\n" % (oid, "not-for-merge" if lines else "", name, url)
    path = os.path.join(self.common(), "FETCH_HEAD")
    with open(path, "w") as f:
      f.write(lines)
    os.utime(path, (time.time() - age,) * 2)

  def age(self, s):
    """The clone was made that long ago."""
    os.utime(os.path.join(self.common(), "description"), (time.time() - s,) * 2)

  def hook(self, text):
    """What the repo's reference-transaction runs."""
    path = os.path.join(self.common(), "hooks", "reference-transaction")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
      f.write("#!/bin/sh\n" + text)
    os.chmod(path, 0o755)

  def common(self):
    return os.path.realpath(os.path.join(self.d, self.g("rev-parse", "--git-common-dir")))

  def branch(self, name, **k):
    return dict({"repo": self.d, "kind": "branch", "name": name, "oid": self.rev("refs/heads/" + name)}, **k)

  def stash(self, n=0):
    return {"repo": self.d, "kind": "stash", "name": "stash@{%d}" % n, "oid": self.stashes()[n]}

  def stashes(self):
    out = subprocess.run(["git", "-C", self.d, "log", "-g", "--format=%H", "refs/stash", "--"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return out.stdout.decode().split()

  def refs(self, *under):
    return dict(line.split(" ")[::-1] for line in self.g("for-each-ref", "--format=%(objectname) %(refname)", *under).splitlines())

  def config(self):
    return sorted(line for line in self.g("config", "--local", "--list").splitlines() if line.startswith("branch."))

  def held(self):
    """Every commit that a branch, a remote, a stash or the trash holds."""
    tips = sorted(set(self.refs().values()) | set(self.stashes()))
    return set(self.g("rev-list", *tips).split())


def _template(top):
  """topic has two commits and an amended one, squashed into main. Of two stashes the older one has landed."""
  c = Clone(os.path.join(top, "app"))
  os.makedirs(c.d)
  c.g("init", "-q", "-b", "main")
  c.g("remote", "add", "origin", URL + ".git")
  with open(os.path.join(c.d, "f"), "w") as f:
    f.write(LINES)
  c.g("add", "f")
  c.g("commit", "-qm", "first")
  c.g("checkout", "-qb", "topic")
  c.commit(5)
  c.commit(10, "draft")
  c.commit(10, "new", "--amend")
  c.g("config", "branch.topic.remote", "origin")
  c.g("config", "branch.topic.merge", "refs/heads/topic")
  c.g("config", "branch.topic.description", "it's \"mine\"\nand two lines")
  c.g("checkout", "-q", "main")
  c.edit(20)
  c.g("stash", "push", "-qm", "landed")
  c.edit(30)
  c.g("stash", "push", "-qm", "keep")
  c.g("merge", "-q", "--squash", "topic")
  c.g("commit", "-qm", "squashed")
  c.commit(20)
  c.fetch("main")
  c.g("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
  c.age(30 * DAY)
  return c.d


class Case(unittest.TestCase):
  def setUp(self):
    if "app" not in _made:
      _made["app"] = _template(tempfile.mkdtemp(dir=ROOT))
    self.top = tempfile.mkdtemp(dir=ROOT)
    self.addCleanup(shutil.rmtree, self.top, True)
    self.c = self.copy("app")

  def copy(self, name):
    d = os.path.join(self.top, name)
    shutil.copytree(_made["app"], d, symlinks=True)
    path = os.path.join(d, ".git", "FETCH_HEAD")
    os.utime(path)
    return Clone(d)

  def bare(self):
    """The same clone, bare, with a checkout of main inside."""
    d = os.path.join(self.top, "bare")
    os.makedirs(d)
    shutil.copytree(os.path.join(self.c.d, ".git"), os.path.join(d, ".git"))
    c = Clone(d)
    c.g("config", "core.bare", "true")
    c.g("worktree", "add", "-q", "--force", "base", "main")
    return c

  def tree(self, name, *args, c=None):
    c = c or self.c
    d = os.path.join(self.top, name)
    c.g("worktree", "add", "-q", *(args[:1] if args[:1] == ("-b",) else ()), *(args[1:2] if args[:1] == ("-b",) else ()), d,
        *(args[2:] if args[:1] == ("-b",) else args))
    return Clone(d)

  def remove(self, *items, c=None):
    return clean.remove((c or self.c).d, items, time.time())

  def stays(self, why, item=None, c=None):
    c, before = c or self.c, (c or self.c).refs()
    item = item or c.branch("topic")
    self.assertRegex(clean.check(c.d, item, time.time())[0], why)
    got, = self.remove(item, c=c)
    self.assertEqual((got["done"], got["undo"]), (False, ""))
    self.assertRegex(got["why"], why)
    self.assertEqual(c.refs(), before)

  def goes(self, item=None, c=None):
    c = c or self.c
    item = item or c.branch("topic")
    self.assertEqual(clean.check(c.d, item, time.time())[0], "")
    got, = self.remove(item, c=c)
    self.assertEqual((got["done"], got["why"]), (True, ""))
    self.assertTrue(got["undo"])
    return got

  def undo(self, got):
    """As a person does: paste it into a shell, somewhere else."""
    sh(self.top, shutil.which("dash") or "sh", "-c", got["undo"])  # dash is the sh of Debian and Ubuntu

  def during(self, name, act, n=1, after=False):
    """Do act before, or right after, the nth call of a function of clean."""
    real, calls = getattr(clean, name), []

    def run(*args, **k):
      calls.append(1)
      if len(calls) == n and not after:
        act()
      out = real(*args, **k)
      if len(calls) == n and after:
        act()
      return out
    return mock.patch.object(clean, name, run)

  def merged(self, c=None, oid=None, name="topic", base="main", default="main", merge=None, bases=None):
    """What GitHub said last time: #12 was merged, as the commit merge. bases: see github.py."""
    c = c or self.c
    c.g("config", "remote.origin.url", "https://github.com/acme/app.git")
    path = os.path.join(c.common(), "FETCH_HEAD")
    with open(path) as f:
      text = f.read()
    with open(path, "w") as f:
      f.write(text.replace(URL, "https://github.com/acme/app"))
    r = repos.scan(repos.Found(c.d))
    data = {"default": default, "checks": {}, "prs": 0, "open": [], "commits": {}, "bases": bases or {},
            "branches": {name: [pull(12, oid or c.rev("refs/heads/" + name), base, c.rev("main~1") if merge is None else merge)]}}
    github._save({r["path"]: {"at": time.time(), "for": github._signature(r), "tips": github._tips(r), "head": "", "stood": {}, "data": data}})
    self.addCleanup(lambda: os.path.exists(github.cache_path()) and os.remove(github.cache_path()))
    return data


class TreeCase(Case):
  """Worktrees on topic, which has landed, and the items of them as the page hands them to clean.py."""

  def add(self, name="wt", branch="", c=None, at="topic"):
    c = c or self.c
    d = os.path.join(os.path.realpath(self.top), name)
    c.g("worktree", "add", "-q", *(() if branch else ("--detach",)), "--", d, branch or at)
    return Clone(d)

  def item(self, t, c=None, **k):
    c = c or self.c
    head = t.rev("HEAD")
    branch = subprocess.run(["git", "-C", t.d, "symbolic-ref", "-q", "HEAD"], stdout=subprocess.PIPE).stdout.decode().strip()
    main = "" if c.g("config", "--type=bool", "core.bare") == "true" else os.path.realpath(c.d)
    return dict({"repo": c.d, "kind": "tree", "name": os.path.realpath(t.d), "oid": head, "branch": branch[len("refs/heads/"):],
                 "main": main, "why": "", "exact": True, "goes": [], "repos": []}, **k)

  def listed(self, c=None):
    return [line[len("worktree "):] for line in (c or self.c).g("worktree", "list", "--porcelain").splitlines() if line.startswith("worktree ")]

  def put(self, d, name, text="mine\n"):
    at = os.path.join(d, name)
    os.makedirs(os.path.dirname(at), exist_ok=True)
    with open(at, "w") as f:
      f.write(text)
    return at

  def ignore(self, *patterns, c=None):
    self.put((c or self.c).common(), "info/exclude", "".join(p + "\n" for p in patterns))

  def layouts(self):
    """(what, the clone, its worktree, the item) of a plain and a bare clone, detached and on topic."""
    for bare in (False, True):
      for branch in ("", "topic"):
        with self.subTest(bare=bare, branch=branch):
          self.c = self.copy("l%d%d" % (bare, bool(branch)))
          self.c.g("config", "core.logAllRefUpdates", "true")
          c = self.bare() if bare else self.c
          t = self.add("wt%d%d" % (bare, bool(branch)), branch, c)
          yield c, t, self.item(t, c)
          if bare:
            shutil.rmtree(os.path.join(self.top, "bare"))


def pull(number, oid, base, merge, **more):
  return dict({"number": number, "title": "t", "url": "u", "fork": False, "state": "merged", "checks": {}, "oid": oid, "base": base, "merge": merge}, **more)
