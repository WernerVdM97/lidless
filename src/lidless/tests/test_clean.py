"""clean.py: what goes comes back, and what must stay stays. Only ever in throwaway repos."""
import json
import os
import random
import resource
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from lidless import clean, github, landed, repos

from . import ROOT
from .world import sh, stops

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
    self.assertRegex(clean.check(c.d, item, time.time()), why)
    got, = self.remove(item, c=c)
    self.assertEqual((got["done"], got["undo"]), (False, ""))
    self.assertRegex(got["why"], why)
    self.assertEqual(c.refs(), before)

  def goes(self, item=None, c=None):
    c = c or self.c
    item = item or c.branch("topic")
    self.assertEqual(clean.check(c.d, item, time.time()), "")
    got, = self.remove(item, c=c)
    self.assertEqual((got["done"], got["why"]), (True, ""))
    self.assertTrue(got["undo"])
    return got

  def undo(self, got):
    """As a person does: paste it into a shell, somewhere else."""
    sh(self.top, "sh", "-c", got["undo"])

  def merged(self, c=None, oid=None, name="topic", base="main", default="main"):
    """What GitHub said last time: #12 was merged."""
    c = c or self.c
    c.g("config", "remote.origin.url", "https://github.com/acme/app.git")
    path = os.path.join(c.common(), "FETCH_HEAD")
    with open(path) as f:
      text = f.read()
    with open(path, "w") as f:
      f.write(text.replace(URL, "https://github.com/acme/app"))
    r = repos.scan(repos.Found(c.d))
    pull = {"number": 12, "title": "t", "url": "u", "fork": False, "state": "merged", "checks": {}, "oid": oid or c.rev("refs/heads/" + name), "base": base}
    data = {"default": default, "checks": {}, "prs": 0, "open": [], "branches": {name: [pull]}, "commits": {}}
    github._save({r["path"]: {"at": time.time(), "for": github._signature(r), "tips": github._tips(r), "head": "", "data": data}})
    self.addCleanup(lambda: os.path.exists(github.cache_path()) and os.remove(github.cache_path()))
    return data


class Candidates(Case):
  def ask(self, c=None, data=None):
    r = repos.scan(repos.Found((c or self.c).d))
    proofs = landed.look(r)
    github.apply(r, data, github.recount(r, data, proofs), proofs)
    return {i["name"]: i for i in clean.candidates([r])}

  def test_a_squash_and_a_stash(self):
    c = self.c
    got = self.ask()
    self.assertEqual(set(got), {"topic", "stash@{1}"})
    at = c.rev("main~1")[:7]
    self.assertEqual(got["topic"], dict(c.branch("topic"), why="squashed into origin/main in " + at, exact=True))
    self.assertEqual(got["stash@{1}"]["oid"], c.stashes()[1])

  def test_the_weaker_proof_says_so(self):
    c = self.c
    c.g("checkout", "-qb", "part", "main~2")
    c.commit(1)
    with open(os.path.join(c.d, "own"), "w") as f:
      f.write("own\n")
    c.g("add", "own")
    c.g("commit", "-qm", "own")
    c.g("checkout", "-q", "main")
    c.g("checkout", "-q", "part", "--", "f")
    c.g("commit", "-qm", "half")
    c.g("checkout", "-q", "part", "--", "own")
    c.g("commit", "-qm", "other half")
    c.fetch("main")
    got = self.ask()["part"]
    self.assertEqual((got["why"], got["exact"]), ("every file reached origin/main", False))
    self.goes(got)

  def test_a_merged_pull_request(self):
    self.assertEqual(self.ask(data=self.merged())["topic"]["why"], "merged in #12")

  def test_a_new_branch_is_clear_but_none(self):
    self.c.g("branch", "new", "main")
    self.assertNotIn("new", self.ask())

  def test_a_proof_on_a_local_trunk_is_none(self):
    c = self.c
    c.fetch(main=c.rev("main~2"))
    r = repos.scan(repos.Found(c.d))
    self.assertTrue(landed.look(r)[c.rev("topic")]["local"])
    self.assertEqual(self.ask(), {})

  def test_a_checkout_and_an_error(self):
    self.c.g("checkout", "-q", "topic")
    self.assertNotIn("topic", self.ask())
    self.assertEqual(clean.candidates([repos.new_repo("/nowhere", "unread")]), [])


class Stays(Case):
  """One case for each rule, where something would be gone without it."""

  def test_it_would_go(self):
    self.goes()

  def test_the_tip_has_moved(self):
    item = self.c.branch("topic")
    self.c.g("checkout", "-q", "topic")
    self.c.commit(33, "only here")
    self.c.g("checkout", "-q", "main")
    self.stays("moved", item)
    self.c.g("branch", "-qD", "topic")
    self.stays("gone", item)

  def test_not_landed(self):
    self.c.g("checkout", "-q", "topic")
    self.c.commit(33, "only here")
    self.c.g("checkout", "-q", "main")
    self.stays("nothing shows that it has landed in origin/main")
    self.stays("nothing shows", self.c.stash(0))

  def test_the_base_was_put_back(self):
    self.c.fetch(main=self.c.rev("main~2"))
    self.stays("nothing shows")

  def test_only_on_a_local_trunk(self):
    self.c.g("branch", "develop", "main")
    self.c.fetch(main=self.c.rev("main~2"))
    self.stays("nothing shows")

  def test_the_kept_proofs_are_not_asked(self):
    r = repos.scan(repos.Found(self.c.d))
    landed.look(r)
    with mock.patch.object(landed, "look", side_effect=AssertionError), mock.patch.object(landed, "known", side_effect=AssertionError):
      self.goes()

  def test_the_base_is_gone(self):
    self.c.g("symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
    self.c.g("update-ref", "-d", "refs/remotes/origin/main")
    self.merged()
    self.stays("fetch first")

  def test_the_last_fetch(self):
    c = self.c
    for why, args in (("too old", {"age": DAY + 60}), ("of another remote", {"url": "https://example.com/fork/app"}), ("in the future", {"age": -DAY})):
      with self.subTest(why):
        c.fetch("main", **args)
        self.stays("fetch first")
    with self.subTest("of another branch only"):
      c.fetch(side=c.rev("main"))
      self.stays("fetch first")
    with self.subTest("of another commit"):
      c.fetch(main=c.rev("main~2"))
      c.g("update-ref", "refs/remotes/origin/main", "main")
      self.stays("fetch first")
    with self.subTest("failed"):
      open(os.path.join(c.d, ".git", "FETCH_HEAD"), "w").close()
      self.stays("fetch first")
    with self.subTest("none"):
      os.remove(os.path.join(c.d, ".git", "FETCH_HEAD"))
      self.stays("fetch first")
    with self.subTest("in a worktree"):
      t = self.tree("w", "--detach")
      c.fetch("main")
      os.rename(os.path.join(c.d, ".git", "FETCH_HEAD"), os.path.join(t.g("rev-parse", "--absolute-git-dir"), "FETCH_HEAD"))
      self.assertEqual(clean.check(c.d, c.branch("topic"), time.time()), "")

  def test_a_url_as_git_writes_it(self):
    for url, plain in (("git@example.com:acme/app.git", "example.com:acme/app"), ("https://me:pw@example.com/acme/app/", "https://example.com/acme/app"),
                       ("ssh://git@example.com:22/acme/app.git", "ssh://example.com:22/acme/app"), ("/srv/a@b/app.git", "/srv/a@b/app")):
      self.assertEqual(clean._plain(url), plain)

  def test_a_real_fetch_is_seen(self):
    c, up = self.c, os.path.join(self.top, "up.git")
    sh(self.top, "git", "clone", "-q", "--bare", c.d, up)
    c.g("config", "remote.origin.url", up)
    self.stays("fetch first")
    c.g("fetch", "-q")
    self.goes()

  def test_shallow(self):
    with open(os.path.join(self.c.d, ".git", "shallow"), "w") as f:
      f.write(self.c.rev("main~2") + "\n")
    self.stays("shallow")

  def test_a_trunk(self):
    c = self.c
    for name in ("develop", "dev", "Trunk"):
      c.g("branch", name, "topic")
      self.stays("trunk", c.branch(name))
    c.g("branch", "production", "topic")
    c.g("update-ref", "refs/remotes/origin/production", "topic")
    c.g("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/production")
    self.stays("trunk", c.branch("production"))

  def test_the_default_github_names(self):
    self.merged(default="topic")
    self.stays("trunk")

  def test_a_default_nobody_knows(self):
    self.c.g("symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
    self.stays("default branch of origin is not known")

  def test_checked_out(self):
    self.c.g("checkout", "-q", "topic")
    self.stays("checked out in the clone itself")
    self.c.g("checkout", "-q", "main")
    t = self.tree("w", "topic")
    self.stays("checked out in worktree w")
    self.stays("checked out in worktree w", c=t)
    shutil.rmtree(t.d)  # git calls it prunable
    self.stays("checked out in worktree w")
    os.remove(os.path.join(self.c.d, ".git", "worktrees", "w", "gitdir"))  # and now it leaves it out
    self.assertNotIn("topic", self.c.g("worktree", "list"))
    self.stays("checked out in worktree w")

  def test_checked_out_in_other_letters(self):
    self.c.g("symbolic-ref", "HEAD", "refs/heads/TOPIC")
    self.stays("checked out")

  def test_a_name_in_other_letters(self):
    c = self.c
    c.g("pack-refs", "--all")
    with open(os.path.join(c.d, ".git", "packed-refs"), "a") as f:
      f.write("%s refs/heads/topiC\n" % c.rev("topic"))
    self.stays("upper and lower case")

  def test_the_base_of_a_bare_clone(self):
    c = self.bare()
    base = Clone(os.path.join(c.d, "base"))
    base.g("checkout", "-q", "topic")
    self.stays("checked out in worktree base", c=c)
    base.g("checkout", "-q", "main")
    c.g("symbolic-ref", "HEAD", "refs/heads/topic")
    self.stays("checked out in the clone itself", c=c)

  def test_a_rebase_will_return_to_it(self):
    t = self.tree("w", "topic")
    stops(mock.Mock(at=self.top), "w", "rebase", "--force-rebase", "--exec", "false", "HEAD~2")
    self.stays("the rebase in worktree w will return to it")
    t.g("rebase", "--abort")
    t.g("checkout", "-q", "--detach")
    self.goes()

  def test_a_rebase_will_move_it(self):
    self.tree("w", "-b", "upper", "topic")
    folder = os.path.join(self.c.d, ".git", "worktrees", "w", "rebase-merge")
    os.makedirs(folder)
    for name, text in (("head-name", "refs/heads/upper"), ("orig-head", self.c.rev("topic")), ("update-refs", "refs/heads/topic\n%s\n%s" % (self.c.rev("topic"), "0" * 40))):
      with open(os.path.join(folder, name), "w") as f:
        f.write(text + "\n")
    self.stays("the rebase in worktree w will move it")

  def test_a_bisect_will_return_to_it(self):
    t = self.tree("w", "topic")
    t.g("bisect", "start", "HEAD", "HEAD~2")
    t.g("checkout", "-q", "--detach")
    self.stays("the bisect in worktree w will return to it")

  def test_a_merge_of_it(self):
    t = self.tree("w", "-b", "side", "main~2")
    t.g("merge", "-q", "--no-commit", "--no-ff", "topic")
    self.stays("the merge of it in worktree w")

  def test_a_state_that_cannot_be_read(self):
    folder = os.path.join(self.c.d, ".git", "rebase-merge")
    os.makedirs(folder)
    self.stays("cannot make sense of")

  def test_symbolic_refs(self):
    c = self.c
    c.g("symbolic-ref", "refs/heads/alias", "refs/heads/topic")
    self.stays("it is a symbolic ref", c.branch("alias"))
    self.stays("refs/heads/alias points at it")

  def test_an_upstream(self):
    self.c.g("branch", "upper", "topic")
    self.c.g("config", "branch.upper.remote", ".")
    self.c.g("config", "branch.upper.merge", "refs/heads/topic")
    self.stays("upper tracks it")

  def test_a_new_branch(self):
    c = self.c
    c.g("branch", "new", "main~1")
    self.stays("may be new", c.branch("new"))
    # one that a merge brought in stands beside the line of main
    c.g("checkout", "-qb", "side", "main~1")
    c.commit(15)
    c.g("checkout", "-q", "main")
    c.g("merge", "-q", "--no-ff", "-m", "merged", "side")
    c.fetch("main")
    self.goes(c.branch("side"))

  def test_a_merged_pull_request(self):
    c = self.c
    c.g("checkout", "-q", "topic")
    c.commit(33, "changed in review")
    c.g("checkout", "-q", "main")
    self.merged(oid=c.rev("topic~1"))
    self.stays("nothing shows")  # of the commit before
    self.merged(base="feature/lower")
    self.stays("nothing shows")
    self.merged()
    self.goes()

  def test_a_remote_that_fetches_into_the_trash(self):
    self.c.g("config", "remote.copy.url", "https://example.com/copy")
    self.c.g("config", "remote.copy.fetch", "+refs/*:refs/*")
    self.stays("where the backup would be")

  def test_no_repo_and_no_such_kind(self):
    self.assertIn("no git repo", clean.check(self.top, self.c.branch("topic"), time.time()))
    self.stays("only branches and stashes", dict(self.c.branch("topic"), kind="tree"))

  def test_an_autostash_or_a_stash_that_is_gone(self):
    self.stays("gone", dict(self.c.stash(1), oid=""))
    item = self.c.stash(1)
    self.c.g("stash", "drop", "-q", "stash@{1}")
    self.stays("gone", item)


class Branches(Case):
  def test_there_and_back(self):
    c = self.c
    refs, config, held, tip, draft = c.refs(), c.config(), c.held(), c.rev("topic"), c.rev("topic@{1}")
    c.g("pack-refs", "--all")
    got = self.goes()
    self.assertNotIn("refs/heads/topic", c.refs())
    self.assertEqual(c.config(), [])
    entry, = clean.trash(c.d)
    self.assertEqual((entry["kind"], entry["name"], entry["oid"]), ("branch", "topic", tip))
    self.assertRegex(entry["refs"][0][0], r"^refs/lidless/trash/\d{8}-\d{6}/branch/topic$")
    self.assertEqual(entry["refs"][1:], [["refs/lidless/trash/%s/reflog/%s" % (entry["folder"], draft), draft]])
    self.assertLess(entry["age"], 60)
    self.assertLessEqual(held | {draft}, c.held())
    self.undo(got)
    self.assertEqual(c.refs("refs/heads", "refs/remotes", "refs/stash"), refs)
    self.assertEqual(c.config(), config)

  def test_restore(self):
    c = self.c
    refs, config = c.refs(), c.config()
    self.goes()
    entry, = clean.trash(c.d)
    c.g("config", "branch.topic.remote", "left over")
    self.assertEqual(clean.restore(c.d, entry), {"item": entry, "done": True, "why": "", "undo": ""})
    self.assertEqual((c.refs("refs/heads", "refs/remotes", "refs/stash"), c.config()), (refs, config))
    c.g("update-ref", "refs/heads/topic", "main")
    got = clean.restore(c.d, entry)
    self.assertEqual((got["done"], got["why"]), (False, "there is a branch topic again"))
    self.assertEqual(c.rev("topic"), c.rev("main"))
    self.assertEqual(len(clean.trash(c.d)), 1)

  def test_restore_without_its_file(self):
    c = self.c
    self.goes()
    entry, = clean.trash(c.d)
    with open(os.path.join(c.d, ".git", "lidless", "trash", entry["folder"] + ".json"), "w") as f:
      f.write("{")
    got = clean.restore(c.d, entry)
    self.assertTrue(got["done"])
    self.assertIn("settings cannot be read", got["why"])
    self.assertEqual(c.rev("topic"), entry["oid"])

  def test_odd_names(self):
    c, tip = self.c, self.c.rev("topic")
    names = ["it's", 'a"b"', "$(touch${IFS}x)", "a&b;c|d", "x.y", "x.y.z", "ü/ñ", "#1", "a=b", "100%", "-dash", "feature/x", "`id`", "refs/heads/x", "a,b(c)!"]
    for name in names:
      c.g("update-ref", "refs/heads/" + name, tip)
      c.g("config", "branch.%s.merge" % name, "refs/heads/" + name)
    refs, config = c.refs(), c.config()
    got = self.remove(*map(c.branch, names))
    self.assertEqual([(i["done"], i["why"]) for i in got], [(True, "")] * len(names))
    self.assertEqual(c.refs("refs/heads"), {"refs/heads/main": c.rev("main"), "refs/heads/topic": tip})
    self.assertEqual([k for k in c.config() if not k.startswith(("branch.topic.", "and two"))], [])
    entries = clean.trash(c.d)
    self.assertEqual(sorted(e["name"] for e in entries), sorted(names))  # also: all within one second or two
    self.assertEqual(len({e["folder"] for e in entries}), len(names))
    for i in got[::2]:
      self.undo(i)
    for e in entries:
      if e["name"] in names[1::2]:
        self.assertEqual(clean.restore(c.d, e)["why"], "")
    self.assertEqual((c.refs("refs/heads", "refs/remotes", "refs/stash"), c.config()), (refs, config))
    self.assertEqual(sorted(os.listdir(self.top)), ["app"])

  def test_the_trash_is_taken_already(self):
    c, now, tip = self.c, time.time(), self.c.rev("topic")
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now))
    c.g("update-ref", "refs/lidless/trash/%s/branch/topic/below" % stamp, "main")
    c.g("update-ref", "refs/lidless/trash/%s-2/branch/topic" % stamp, "main")
    os.makedirs(os.path.join(c.d, ".git", "lidless", "trash"))
    open(os.path.join(c.d, ".git", "lidless", "trash", stamp + "-3.json"), "w").close()
    got, = clean.remove(c.d, [c.branch("topic")], now)
    self.assertTrue(got["done"])
    self.assertEqual(c.rev("refs/lidless/trash/%s-4/branch/topic" % stamp), tip)
    self.assertEqual(c.rev("refs/lidless/trash/%s-2/branch/topic" % stamp), c.rev("main"))

  def test_without_a_reflog(self):
    shutil.rmtree(os.path.join(self.c.d, ".git", "logs"))
    self.goes()
    self.assertEqual(len(clean.trash(self.c.d)[0]["refs"]), 1)

  def test_only_your_reflog_is_kept(self):
    c = self.c
    c.g("checkout", "-q", "topic")
    tip = c.rev("HEAD")
    c.commit(30, "theirs", "--author", "Other <other@example.invalid>")
    c.g("reset", "-q", "--hard", tip)
    mine = c.commit(31, "mine")
    c.g("commit", "-q", "--allow-empty", "-m", "on top")
    top = c.rev("HEAD")
    c.g("reset", "-q", "--hard", tip)
    c.g("checkout", "-q", "main")
    draft = next(line.split()[1] for line in clean._text(os.path.join(c.d, ".git/logs/refs/heads/topic")).splitlines() if "draft" in line)
    self.goes()
    self.assertEqual({oid for _, oid in clean.trash(c.d)[0]["refs"]}, {tip, top, draft})
    self.assertIn(mine, c.held())

  def test_an_older_backup_does_not_count_as_a_holder(self):
    c, draft = self.c, self.c.rev("topic@{1}")
    c.g("update-ref", "refs/lidless/trash/20200101-000000/branch/old", draft)
    self.goes()
    self.assertIn([draft], [[oid for _, oid in e["refs"][1:]] for e in clean.trash(c.d)])

  def test_a_bare_clone_and_a_linked_worktree(self):
    c = self.bare()
    for path in (c, Clone(os.path.join(c.d, "base"))):
      refs = c.refs("refs/heads")
      got = self.goes(c=path)
      self.assertNotIn("refs/heads/topic", c.refs())
      self.undo(got)
      self.assertEqual(c.refs("refs/heads"), refs)
    self.assertEqual(os.listdir(os.path.join(c.d, ".git", "lidless")), ["trash"])

  def test_a_hook_may_say_no(self):
    hook = os.path.join(self.c.d, ".git", "hooks", "reference-transaction")
    os.makedirs(os.path.dirname(hook), exist_ok=True)
    with open(hook, "w") as f:
      f.write("#!/bin/sh\n[ $1 != prepared ] || { echo not on my watch; exit 1; }\n")
    os.chmod(hook, 0o755)
    before = self.c.refs()
    got = self.remove(self.c.branch("topic"), self.c.stash(1))
    for i in got:
      self.assertFalse(i["done"])
      self.assertIn("not on my watch", i["why"])
    self.assertEqual(self.c.refs(), before)
    self.assertEqual(os.listdir(os.path.join(self.c.d, ".git", "lidless", "trash")), [])

  def test_the_settings_cannot_go(self):
    open(os.path.join(self.c.d, ".git", "config.lock"), "w").close()
    got, = self.remove(self.c.branch("topic"))
    self.assertTrue(got["done"])
    self.assertIn("its settings stay", got["why"])
    os.remove(os.path.join(self.c.d, ".git", "config.lock"))
    config = self.c.config()
    self.undo(got)
    self.assertEqual(self.c.config(), config)

  def test_several_at_once_go_one_by_one(self):
    self.c.g("branch", "fresh", "main")
    got = self.remove(self.c.branch("fresh"), self.c.stash(1), self.c.branch("topic"), self.c.branch("topic"))
    self.assertEqual([i["done"] for i in got], [False, True, True, False])


class Stashes(Case):
  def test_there_and_back(self):
    c, before = self.c, self.c.stashes()
    got = self.goes(c.stash(1))
    self.assertEqual(c.stashes(), before[:1])
    self.assertLessEqual({before[1]}, c.held())
    self.undo(got)
    self.assertEqual(c.stashes(), before[::-1])
    self.assertIn("stash@{0}: On main: landed", c.g("stash", "list"))
    entry, = clean.trash(c.d)
    self.assertEqual((entry["kind"], entry["name"]), ("stash", before[1]))
    self.assertIn("in the list", clean.restore(c.d, entry)["why"])
    c.g("stash", "drop", "-q")
    self.assertTrue(clean.restore(c.d, entry)["done"])
    self.assertIn("stash@{0}: On main: landed", c.g("stash", "list"))

  def more(self, c=None):
    """Two more that have landed, above and below one another, and the very last one."""
    c = c or self.c
    keep, done = c.stashes()
    c.g("stash", "store", "-m", "again", done)
    c.g("checkout", "-q", "main~2")
    c.edit(20)
    c.g("stash", "push", "-qm", "third")
    c.g("checkout", "-q", "main")
    return c.stashes()

  def test_several(self):
    c, before = self.c, self.more()
    self.assertEqual(before[1], before[3])  # one commit twice in the list
    got = self.remove(c.stash(0), c.stash(1), c.stash(3))
    self.assertEqual([i["why"] for i in got], ["", "", ""])
    self.assertEqual(c.stashes(), [before[2]])
    self.undo(got[0])
    self.undo(got[1])
    self.assertEqual(set(c.stashes()), set(before))

  def test_the_last_one(self):
    c = self.c
    c.g("stash", "drop", "-q")
    item = c.stash(0)
    got = self.goes(item)
    self.assertEqual(c.stashes(), [])
    self.assertNotIn("refs/stash", c.refs())
    self.undo(got)
    self.assertEqual(c.stashes(), [item["oid"]])

  def test_a_bare_clone(self):
    c = self.bare()
    before = c.stashes()
    self.undo(self.goes(c.stash(1), c))
    self.assertEqual(set(c.stashes()), set(before))
    c.g("worktree", "remove", "base")
    c.g("symbolic-ref", "HEAD", "refs/heads/main")
    n = c.stashes().index(before[1])
    self.stays("wants a checkout", c.stash(n), c)
    c.g("reflog", "delete", "--updateref", "--rewrite", "refs/stash@{%d}" % (1 - n))
    self.undo(self.goes(c.stash(0), c))
    self.assertEqual(c.stashes(), [before[1]])

  def test_one_on_a_commit_that_only_it_holds(self):
    c = self.c
    c.g("checkout", "-q", "--detach", "main~2")
    c.commit(33, "only here")
    c.edit(20)
    c.g("stash", "push", "-qm", "on top")
    c.g("checkout", "-q", "main")
    self.stays("nothing shows", c.stash(0))


class Races(Case):
  """Another session does something between two steps."""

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

  def move(self):
    c = self.c
    oid = c.g("commit-tree", "topic^{tree}", "-p", "topic", "-m", "only here")
    c.g("update-ref", "refs/heads/topic", oid)
    return oid

  def test_the_tip_moves(self):
    c = self.c
    for step in ("_loose", "_claim"):
      with self.subTest(step), self.during(step, self.move):
        got, = self.remove(c.branch("topic"))
        self.assertIn("but expected", got["why"])
        self.assertEqual(c.g("log", "-1", "--format=%s", "topic"), "only here")
        self.assertEqual(clean.trash(c.d), [])
      c.g("update-ref", "refs/heads/topic", "topic~1")

  def test_the_tip_goes_and_comes_back(self):
    def act():
      kept.append(self.move())
      c.g("update-ref", "refs/heads/topic", "topic~1")
    c, kept = self.c, []
    with self.during("_claim", act):
      got, = self.remove(c.branch("topic"))
    self.assertIn("moved", got["why"])
    self.goes()
    self.assertIn(kept[0], c.held())

  def test_the_base_moves(self):
    c = self.c
    with self.during("_claim", lambda: c.g("update-ref", "refs/remotes/origin/main", "main~2")):
      got, = self.remove(c.branch("topic"))
    self.assertIn("refs/remotes/origin/main", got["why"])
    self.assertFalse(got["done"])
    c.fetch("main")
    with self.during("_claim", lambda: c.g("update-ref", "refs/remotes/origin/main", "main~2")):
      got, = self.remove(c.stash(1))
    self.assertFalse(got["done"])
    self.assertEqual((len(c.stashes()), clean.trash(c.d)), (2, []))

  def test_a_checkout_is_made(self):
    for n in (1, 2):  # before the last look, and in the moment after it
      t = self.tree("w%d" % n, "--detach", "topic")
      with self.subTest(n), self.during("_held", lambda: t.g("symbolic-ref", "HEAD", "refs/heads/topic"), n, True):
        before = self.c.config()
        got, = self.remove(self.c.branch("topic"))
        self.assertEqual((got["done"], got["why"]), (False, "checked out in worktree w%d" % n))
        self.assertEqual(sh(os.path.join(self.top, "w%d" % n), "git", "status", "--porcelain"), "")
        self.assertEqual(self.c.config(), before)
      self.c.g("worktree", "remove", t.d)

  def push(self):
    self.c.edit(35, "of another session")
    self.c.g("stash", "push", "-qm", "of another session")

  def test_a_stash_is_pushed(self):
    c = self.c
    keep, done = c.stashes()
    with self.during("_act", self.push):
      got, = self.remove(c.stash(1))
    self.assertFalse(got["done"])
    self.assertIn("was put back on top", got["why"])
    self.assertEqual((len(c.stashes()), {keep, done} < set(c.stashes())), (3, True))
    self.goes(next(c.stash(n) for n in range(3) if c.stashes()[n] == done))

  def test_a_new_one_goes_by_mistake(self):
    """What was made a moment ago is in no list we have read, and it is what git takes."""
    c = self.c
    c.g("stash", "drop", "-q", "stash@{0}")
    c.g("checkout", "-q", "main~2")
    c.edit(20)
    c.g("stash", "push", "-qm", "third")
    c.g("checkout", "-q", "main")
    old = c.stashes()
    with self.during("_act", self.push):
      got = self.remove(c.stash(0), c.stash(1))
    self.assertEqual([i["done"] for i in got], [False, False])  # and there it stops
    self.assertLess(set(old), set(c.stashes()))
    self.assertIn("stash@", c.g("stash", "list", "--grep-reflog=of another session"))

  def test_a_stash_is_dropped(self):
    c, before = self.c, self.c.stashes()
    with self.during("_act", lambda: c.g("stash", "drop", "-q", "stash@{0}")):
      got, = self.remove(c.stash(1))
    self.assertFalse(got["done"])
    self.assertIn(before[1], c.stashes())
    c = self.c = self.copy("other")
    item = c.stash(1)
    with self.during("_drop", lambda: c.g("stash", "drop", "-q", "stash@{1}")):
      got, = self.remove(item)
    self.assertEqual((got["done"], got["why"]), (False, "it is gone already"))
    self.assertIn(item["oid"], c.held())

  def test_a_stash_is_pushed_on_the_last_one(self):
    c = self.c
    c.g("stash", "drop", "-q")
    with self.during("_transact", self.push, 2):
      got, = self.remove(c.stash(0))
    self.assertIn("but expected", got["why"])
    self.assertEqual(len(c.stashes()), 2)

  def test_a_lock_of_another_git(self):
    c, before = self.c, self.c.refs()
    for name in ("refs/heads/topic.lock", "packed-refs.lock"):
      with self.subTest(name):
        c.g("pack-refs", "--all")
        path = os.path.join(c.d, ".git", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
        got, = self.remove(c.branch("topic"))
        self.assertIn("File exists", got["why"])
        self.assertEqual(c.refs(), before)
        os.remove(path)
    open(os.path.join(c.d, ".git", "refs", "stash.lock"), "w").close()
    got, = self.remove(c.stash(1))
    self.assertFalse(got["done"])
    self.assertEqual(len(c.stashes()), 2)


class Broken(Case):
  """Whatever stops half way, the commits are held by a branch, a stash or the trash."""

  @unittest.skipIf(os.geteuid() == 0, "root may write anywhere")
  def test_a_folder_that_is_read_only(self):
    c, before = self.c, self.c.refs()
    for name in ("", "refs", "refs/heads"):
      with self.subTest(name):
        path = os.path.join(c.d, ".git", name)
        os.chmod(path, 0o500)
        try:
          got = self.remove(c.branch("topic"), c.stash(1))
        finally:
          os.chmod(path, 0o700)
        self.assertFalse(got[0]["done"])
        self.assertTrue(got[0]["why"])
        self.assertEqual(c.refs("refs/heads"), {k: v for k, v in before.items() if "heads" in k})
        self.assertIn(before["refs/stash"], c.stashes())
        for i in got[1:]:
          self.assertIn(i["item"]["oid"], c.held())

  def test_a_full_disk(self):
    limits = resource.getrlimit(resource.RLIMIT_FSIZE)
    c, before, real = self.c, self.c.refs(), clean._transact

    def full(fn):
      def run(*args, **k):
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, limits[1]))  # no file may grow
        try:
          return fn(*args, **k)
        finally:
          resource.setrlimit(resource.RLIMIT_FSIZE, limits)
      return run
    with mock.patch.object(clean, "_claim", full(clean._claim)):
      got, = self.remove(c.branch("topic"))
    self.assertIn("no backup", got["why"])
    with mock.patch.object(clean, "_transact", full(real)):
      got, = self.remove(c.branch("topic"))
    self.assertFalse(got["done"])
    self.assertEqual(c.refs(), before)

  def test_git_is_killed(self):
    """By a hook, in each state of each transaction."""
    for state in ("prepared", "committed"):
      for nth in (1, 2):
        with self.subTest(state=state, nth=nth):
          c = self.copy("%s-%d" % (state, nth))
          held, draft = c.held(), c.rev("topic@{1}")
          c.g("stash", "drop", "-q")
          hook = os.path.join(c.d, ".git", "hooks", "reference-transaction")
          os.makedirs(os.path.dirname(hook), exist_ok=True)
          with open(hook, "w") as f:
            f.write("#!/bin/sh\n[ $1 = %s ] || exit 0\necho >> '%s/n'\n[ $(wc -l < '%s/n') -ne %d ] || kill -9 $PPID\n" % (state, c.d, c.d, nth))
          os.chmod(hook, 0o755)
          stash = c.stash(0)
          got = self.remove(c.branch("topic"), stash, c=c)
          os.remove(hook)
          self.assertLessEqual(held - {c.d} - self.dropped(held, c), c.held())
          self.assertIn(stash["oid"], c.held())
          there = "refs/heads/topic" in c.refs()
          self.assertNotEqual(there, got[0]["done"], got)
          if not there:
            self.assertIn(draft, c.held())

  def dropped(self, held, c):
    """The stash the test itself has dropped."""
    return held - set(c.g("rev-list", "--reflog", "--all").split())

  def test_lidless_is_killed(self):
    """Before every step that writes or looks again, until one run comes to its end."""
    for n in range(1, 40):
      c = self.copy("k%d" % n)
      held, draft = c.held(), c.rev("topic@{1}")
      items = [c.branch("topic"), c.stash(1)]
      pid = os.fork()
      if not pid:
        self.die(n, c, items)
      _, status = os.waitpid(pid, 0)
      self.assertLessEqual(held, c.held(), n)
      if "refs/heads/topic" not in c.refs():
        self.assertIn(draft, c.held())
      if not os.WIFSIGNALED(status):
        break
      for e in clean.trash(c.d):  # and what was half done can be taken back
        clean.restore(c.d, e)
      self.wait(c)
      self.assertEqual((c.rev("topic"), set(c.stashes())), (items[0]["oid"], set(self.c.stashes())))
      shutil.rmtree(c.d)
    self.assertEqual(os.WEXITSTATUS(status), 0)
    self.assertGreater(n, 8)

  def wait(self, c):
    """For a git that was left alone to undo what it had not finished."""
    end = time.time() + 10
    while time.time() < end and any(f.endswith(".lock") for _, _, files in os.walk(os.path.join(c.d, ".git")) for f in files):
      time.sleep(0.01)

  def die(self, n, c, items):
    calls = []

    def deadly(real):
      def run(*args, **k):
        calls.append(1)
        if len(calls) == n:
          os.kill(os.getpid(), signal.SIGKILL)
        return real(*args, **k)
      return run
    try:
      for name in ("_start", "_held", "_claim", "_unset", "_drop", "_stashes"):
        setattr(clean, name, deadly(getattr(clean, name)))
      done = all(i["done"] for i in clean.remove(c.d, items, time.time()))
      os._exit(0 if done else 3)
    except BaseException:
      os._exit(4)


class Trash(Case):
  def test_only_what_is_old_and_named(self):
    c, now = self.c, time.time()
    got = clean.remove(c.d, [c.branch("topic"), c.stash(1)], now)
    self.assertTrue(all(i["done"] for i in got))
    stamp = lambda age: time.strftime("%Y%m%d-%H%M%S", time.gmtime(now - age))
    c.g("update-ref", "refs/lidless/trash/%s/branch/feature/x/y" % stamp(31 * DAY), "main")
    c.g("update-ref", "refs/lidless/trash/%s/reflog/%s" % (stamp(31 * DAY), c.rev("main~1")), "main~1")
    c.g("update-ref", "refs/lidless/trash/%s/branch/feature/x" % stamp(32 * DAY), "main")
    c.g("update-ref", "refs/lidless/trash/by-hand/branch/z", "main")
    entries = {e["name"]: e for e in clean.trash(c.d)}
    self.assertEqual(len(entries), 5)
    self.assertAlmostEqual(entries["feature/x/y"]["age"], 31 * DAY, delta=30)
    self.assertIsNone(entries["z"]["age"])
    before = c.refs()
    for name in ("topic", "z"):
      got, = clean.empty(c.d, [dict(entries[name], at=0, age=99 * DAY)], now)
      self.assertEqual((got["done"], got["why"]), (False, "it is not older than 30 days"))
    self.assertEqual(clean.empty(c.d, [dict(entries["feature/x"], oid=c.rev("topic@{0}") if "refs/heads/topic" in before else "0" * 40)], now)[0]["done"], False)
    self.assertEqual(clean.empty(c.d, [], now), [])
    self.assertEqual(c.refs(), before)
    got, = clean.empty(c.d, [entries["feature/x/y"]], now)
    self.assertTrue(got["done"])
    self.assertEqual({ref for ref in before if ref not in c.refs()}, {ref for ref, _ in entries["feature/x/y"]["refs"]})
    self.assertEqual(len(entries["feature/x/y"]["refs"]), 2)
    later = clean.empty(c.d, [entries["topic"]], now + 31 * DAY)
    self.assertTrue(later[0]["done"])
    self.assertEqual(len(os.listdir(os.path.join(c.d, ".git", "lidless", "trash"))), 1)
    self.assertIn("not in the trash", clean.restore(c.d, entries["topic"])["why"])

  def test_a_name_beside_an_old_one_below_it(self):
    c = self.c
    c.g("update-ref", "refs/lidless/trash/20200101-000000/branch/feature/x/y", "main")
    c.g("branch", "feature/x", "topic")
    self.goes(c.branch("feature/x"))
    self.assertEqual(len(clean.trash(c.d)), 2)

  def test_gc_leaves_it(self):
    c, tip, draft = self.c, self.c.rev("topic"), self.c.rev("topic@{1}")
    stash = c.stash(1)
    self.assertTrue(all(i["done"] for i in self.remove(c.branch("topic"), stash)))
    c.g("reflog", "expire", "--expire=now", "--all")
    c.g("gc", "-q", "--prune=now")
    for oid in (tip, draft, stash["oid"]):
      self.assertEqual(c.g("cat-file", "-t", oid), "commit")
    self.assertTrue(clean.restore(c.d, next(e for e in clean.trash(c.d) if e["kind"] == "branch"))["done"])
    self.assertIn("branch.topic.remote=origin", c.config())


class Everything(Case):
  seeds = range(3)

  def build(self, rnd, c):
    """Branches off old commits of main, some landed one way or another, with worktrees and stashes in between."""
    lines, pulls = list(range(0, 240, 6)), {}
    rnd.shuffle(lines)
    c.g("stash", "clear")
    c.g("branch", "-qD", "topic")
    for n in range(rnd.randint(4, 6)):
      name = rnd.choice(("feature/%d", "it's-%d", "x.%d")) % n
      c.g("checkout", "-qb", name, "main~%d" % rnd.randint(0, 2))
      mine = [lines.pop() for _ in range(rnd.randint(1, 3))]
      for i in mine:
        c.commit(i, "by %d" % n)
      if rnd.random() < 0.4:
        c.commit(mine[-1], "again by %d" % n, "--amend")
      c.g("config", "branch.%s.remote" % name, "origin")
      c.g("checkout", "-q", "main")
      how = rnd.choice(("squash", "merge", "pick", "github", "half", "none"))
      if how == "squash":
        c.g("merge", "-q", "--squash", name)
        c.g("commit", "-qm", "squashed")
      elif how == "merge":
        c.g("merge", "-q", "--no-ff", "-m", "merged", name)
      elif how == "pick":
        c.g("cherry-pick", *c.g("rev-list", "--reverse", "main.." + name).split())
      elif how == "half" and len(mine) > 1:
        c.g("cherry-pick", c.g("rev-list", "--reverse", "main.." + name).split()[0])
      elif how == "github":
        c.g("merge", "-q", "--squash", name)
        c.edit(lines.pop(), "in review")
        c.g("commit", "-qam", "squashed with more")
        pulls[name] = c.rev(name)
      if rnd.random() < 0.3:
        c.g("worktree", "add", "-q", c.d + "-w%d" % n, name)
      if rnd.random() < 0.6:
        i = lines.pop()
        c.edit(i, "stashed")
        c.g("stash", "push", "-qm", "stash %d" % n)
        if rnd.random() < 0.6:
          c.commit(i, "stashed")
    c.fetch("main")
    return pulls

  def test_all_that_may_go_goes_and_comes_back(self):
    gone = 0
    for seed in self.seeds:
      with self.subTest(seed=seed):
        c, rnd = self.copy("r%d" % seed), random.Random(seed)
        pulls = self.build(rnd, c)
        data = None
        if pulls:
          for name, oid in pulls.items():
            data = data or self.merged(c, name=name)
            data["branches"].setdefault(name, [dict(next(iter(data["branches"].values()))[0], oid=oid)])
          cache = github._load()
          next(iter(cache.values()))["data"] = data
          github._save(cache)
          c.fetch("main", url="https://github.com/acme/app")
        r = repos.scan(repos.Found(c.d))
        proofs = landed.look(r)
        github.apply(r, data, github.recount(r, data, proofs), proofs)
        items = clean.candidates([r])
        refs, stashes, config, held = c.refs(), c.stashes(), c.config(), c.held()
        every = set(c.g("rev-list", "--reflog", "--all", "--author=me@example.invalid").split())
        got = clean.remove(c.d, items, time.time())
        self.assertEqual([(i["item"]["name"], i["why"]) for i in got if i["why"]], [])
        self.assertLessEqual(held, c.held())
        self.assertLessEqual(every, set(c.g("rev-list", "--reflog", "--all").split()) | c.held())
        main = c.g("show", "origin/main:f").split("\n")
        for i in items:  # by another way than the proofs: its lines are on the remote
          tip = i["oid"]
          diff = c.g("diff", "-U0", c.g("merge-base", "origin/main", tip), tip)
          for line in (x[1:] for x in diff.split("\n") if x[:1] == "+" and x[:3] != "+++"):
            self.assertIn(line, main)
        self.assertEqual(c.g("status", "--porcelain"), "")
        for i in got[::-1]:
          self.undo(i)
        drop = lambda x: {k: v for k, v in x.items() if not k.startswith("refs/lidless/") and k != "refs/stash"}
        self.assertEqual((drop(c.refs()), sorted(c.stashes()), c.config()), (drop(refs), sorted(stashes), config))
        gone += len(items)
    self.assertGreater(gone, 2 * len(self.seeds))


class Never(unittest.TestCase):
  def test_no_push_fetch_or_gc(self):
    with open(clean.__file__) as f:
      text = f.read()
    for word in ('"push"', '"fetch"', '"gc"', '"prune"', "--no-verify", "hooksPath", "timeout"):
      self.assertNotIn(word, text)


if __name__ == "__main__":
  unittest.main()
