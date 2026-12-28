"""Fetching: what it may change, that it never asks, and that a failed one says so.

Remotes are folders on this disk. An ssh one is a script that writes down what it was given and serves the folder;
the real ssh is out of reach, since PATH starts with a false one."""
import ast
import functools
import glob
import http.server
import json
import os
import pty
import shutil
import signal
import subprocess
import sys
import threading
import time
from unittest import mock

import lidless
from lidless import act, repos

from . import ROOT
from .world import World, sh

MAIN = "refs/remotes/origin/main"
SSH = """#!/bin/sh
[ "$1" = -G ] && exit 0
for a; do [ "$a" = -G ] && exit 0; done
{ echo "args $*"; env | grep -E '^(GIT_|SSH_|GCM_)'; } >> "$LOG"
for last; do :; done
case "$*" in *hang.example.com*) sleep 60 & echo $! >> "$LOG.child"; wait;; esac
eval "$last"
"""


class Case(World):
  def setUp(self):
    super().setUp()
    self.log = os.path.join(self.top, "log")
    self.marks = os.path.join(self.top, "marks")
    os.makedirs(os.path.join(self.top, "bin"))
    self.ssh = self.script("ssh", SSH)
    ask = self.script("ask", "#!/bin/sh\necho asked >> '%s'\necho secret\n" % self.marks)
    env = {"PATH": os.path.dirname(self.ssh) + os.pathsep + os.environ["PATH"], "LOG": self.log,
           "GIT_ASKPASS": ask, "SSH_ASKPASS": ask, "SSH_ASKPASS_REQUIRE": "force", "DISPLAY": ":9"}
    p = mock.patch.dict(os.environ, env)
    p.start()
    self.addCleanup(p.stop)
    self.stop = threading.Event()
    act._over.clear()
    self.addCleanup(act._over.clear)

  def tearDown(self):
    self.assertFalse(os.path.exists(self.marks), "something was asked")

  def script(self, name, text):
    path = os.path.join(self.top, "bin", name)
    with open(path, "w") as f:
      f.write(text)
    os.chmod(path, 0o755)
    return path

  def up(self, name="app"):
    return os.path.join(self.top, "remotes", name + ".git")

  def app(self, name="app"):
    """A clone whose remote is one commit ahead on main, with a new branch, a tag on it and one beside it, and
    without the branch `old` that the clone still knows. Made once, then copied."""
    kept = os.path.join(ROOT, "act-" + name)
    if not os.path.exists(kept):
      self.make(name)
      shutil.copytree(self.top, kept, symlinks=True, ignore=lambda d, names: {"bin"} & set(names))
    else:
      for d in ("code", "remotes"):
        shutil.copytree(os.path.join(kept, d, name if d == "code" else name + ".git"),
                        os.path.join(self.top, d, name if d == "code" else name + ".git"), symlinks=True)
      self.git(name, "config", "remote.origin.url", self.up(name))
      self.git(name, "status")  # the copies are new files to the index
    return name

  def make(self, name):
    self.clone(name, url=None)
    self.publish(name, "main:old")
    other = os.path.join(self.top, name + "-other")
    sh(self.top, "git", "clone", "-q", self.up(name), other)
    self.commit(other, "b", msg="theirs")
    self.git(other, "tag", "-a", "v1", "-m", "v1")
    self.git(other, "branch", "next")
    self.commit(other, "c", msg="loose")
    self.git(other, "tag", "loose")
    sh(self.up(name), "git", "fetch", "-q", other, "+refs/tags/*:refs/tags/*", "+next:refs/heads/main", "+next:refs/heads/feature/login")
    sh(self.up(name), "git", "update-ref", "-d", "refs/heads/old")
    # hold what a wrong fetch or a gc would take
    self.git(name, "branch", "mine")
    self.git(name, "tag", "local")
    self.write(name, "new", "mine")

  def scan(self, name="app"):
    r = repos.scan(repos.Found(os.path.join(self.at, name)))
    self.assertEqual(r["error"], "")
    return r

  def fetch(self, name="app"):
    return act.fetch(self.scan(name), self.stop)

  def refs(self, d="app"):
    return dict(line.split(" ") for line in self.git(d, "for-each-ref", "--format=%(refname) %(objectname)").split("\n"))

  def text(self, *path):
    path = os.path.join(self.at, *path)
    if not os.path.exists(path):
      return ""
    with open(path) as f:
      return f.read()

  def state(self, d="app"):
    """All a fetch may not change."""
    common = os.path.join(self.at, d, self.git(d, "rev-parse", "--git-common-dir"))
    objects = os.path.join(common, "objects")
    packs = sorted(n for n in os.listdir(os.path.join(objects, "pack")) if n.endswith(".pack"))
    return {"refs": {k: v for k, v in self.refs(d).items() if not k.startswith("refs/remotes/")}, "config": self.text(common, "config"), "packs": packs,
            "info": sorted(os.listdir(os.path.join(objects, "info"))), "status": self.git(d, "status", "--porcelain") if d == "app" else "",
            "head": self.git(d, "symbolic-ref", "HEAD"), "remote head": self.git(d, "symbolic-ref", "refs/remotes/origin/HEAD")}

  def locks(self):
    return [f for _, _, files in os.walk(self.top) for f in files if f.endswith(".lock")]


class Changes(Case):
  """What a fetch changes, whatever the config says."""
  def check(self, *config, tags=("v1",), left_out=None, d="app"):
    for args in config:
      self.git(d, "config", *args)
    before, known = self.state(d), self.refs(d)
    got = self.fetch(d)
    after = self.state(d)
    new = {k: after["refs"].pop(k) for k in list(after["refs"]) if k not in before["refs"]}
    self.assertEqual(before, after)
    self.assertEqual(sorted(new), ["refs/tags/" + t for t in tags])
    if left_out is None:
      self.assertEqual((got["ok"], got["left_out"], got["skipped"]), (True, "", []), got)
      self.assertEqual(self.refs(d)[MAIN], sh(self.up(), "git", "rev-parse", "main"))
    else:
      self.assertEqual((got["ok"], got["remotes"]), (False, []))
      self.assertIn(left_out, got["left_out"])
      self.assertEqual(self.refs(d), known)
    return got

  def test_plain(self):
    self.app()
    got = self.check()
    remote, = got["remotes"]
    self.assertEqual((remote["name"], remote["url"], remote["error"], remote["gone"]), ("origin", self.up(), "", []))
    tip = sh(self.up(), "git", "rev-parse", "main")
    self.assertEqual(remote["heads"], {"main": tip, "feature/login": tip, "develop": self.git("app", "rev-parse", "main")})
    # peeled: v1 is an object of its own
    self.assertEqual(remote["tags"], {"v1": tip, "loose": sh(self.up(), "git", "rev-parse", "loose")})
    self.assertIn("refs/remotes/origin/old", self.refs())
    self.assertLess(time.time() - self.scan()["fetched"], 60)

  def test_prune_takes_remote_branches_only(self):
    for n, config in enumerate(([("fetch.prune", "true")], [("remote.origin.prune", "true")],
                                [("fetch.prune", "true"), ("fetch.pruneTags", "true")],
                                [("fetch.prune", "true"), ("remote.origin.pruneTags", "true")])):
      with self.subTest(config=config):
        shutil.rmtree(self.at), shutil.rmtree(os.path.join(self.top, "remotes"), True)
        os.makedirs(self.at)
        self.app()
        oid = self.refs()["refs/remotes/origin/old"]
        got = self.check(*config)
        self.assertEqual(got["remotes"][0]["gone"], [("refs/remotes/origin/old", oid)])
        self.assertNotIn("refs/remotes/origin/old", self.refs())

  def test_what_nothing_holds_any_more(self):
    self.app()
    self.git("app", "config", "fetch.prune", "true")
    made = {}
    for n, name in enumerate(("none", "tagged", "branch", "tag", "stash", "tree", "other", "feature/login", "develop")):
      made[name] = self.git("app", "commit-tree", "-p", "main", "-m", name, "main^{tree}")
      self.git("app", "update-ref", "refs/remotes/origin/" + name, made[name])
    self.git("app", "tag", "-a", "-m", "x", "x", made["tagged"])  # a tag object, whose commit nothing else holds
    self.git("app", "update-ref", "refs/remotes/origin/tagged", "refs/tags/x")
    made["tagged"] = self.git("app", "rev-parse", "refs/tags/x")
    self.git("app", "tag", "-d", "x")
    self.git("app", "branch", "holds", made["branch"])
    self.git("app", "tag", "holds", made["tag"])
    for oid in (made["stash"], self.git("app", "rev-parse", "main")):  # not the last stash
      self.git("app", "update-ref", "--create-reflog", "-m", "x", "refs/stash", oid)
    self.git("app", "worktree", "add", "-q", "--detach", "../tree", made["tree"])
    self.git("app", "update-ref", "refs/remotes/else/x", self.git("app", "commit-tree", "-p", made["other"], "-m", "on top", "main^{tree}"))
    self.git("app", "tag", "develop", made["develop"])
    old = self.refs()["refs/remotes/origin/old"]
    remote, = self.fetch()["remotes"]
    named = lambda *names: sorted(("refs/remotes/origin/" + n, made[n]) for n in names)
    self.assertEqual(remote["gone"], sorted(named("none", "tagged", "branch", "tag", "stash", "tree", "other") + [("refs/remotes/origin/old", old)]))
    self.assertEqual(remote["moved"], named("develop", "feature/login"))  # main has moved too, but forward
    self.assertEqual(remote["lost"], named("feature/login", "none", "tagged"))

  def test_lost_when_git_cannot_say(self):
    self.app()
    self.git("app", "config", "fetch.prune", "true")
    real = repos.git

    def git(d, *args, **k):
      if args[0] == "rev-list":
        raise repos.GitError("no")
      return real(d, *args, **k)

    r = self.scan()
    with mock.patch.object(repos, "git", git):
      remote, = act.fetch(r, self.stop)["remotes"]
    self.assertEqual((remote["ok"], [ref for ref, _ in remote["lost"]]), (True, ["refs/remotes/origin/old"]))

  def test_as_many_calls_for_many_branches(self):
    self.app()
    self.git("app", "config", "fetch.prune", "true")
    calls, real, r = [], repos.git, self.scan()
    with mock.patch.object(repos, "git", lambda d, *args, **k: calls.append(args[0]) or real(d, *args, **k)):
      act.fetch(r, self.stop)
      few = len(calls)
      for n in range(30):
        self.git("app", "update-ref", "refs/remotes/origin/b%d" % n, "main")
      del calls[:]
      remote, = act.fetch(r, self.stop)["remotes"]
    self.assertEqual((len(remote["gone"]), len(calls)), (30, few))

  def test_from_a_hook_of_another_repo(self):
    self.app()
    self.clone("lib", url=None)
    other = os.path.join(self.at, "lib", ".git")
    before = self.refs("lib")
    with mock.patch.dict(os.environ, GIT_DIR=other, GIT_COMMON_DIR=other, GIT_OBJECT_DIRECTORY=other + "/objects", GIT_NAMESPACE="x"):
      got = self.fetch()
    self.assertTrue(got["ok"], got)
    self.assertEqual(self.refs("lib"), before)
    self.assertFalse(os.path.exists(os.path.join(other, "FETCH_HEAD.lock")))
    self.assertEqual(self.refs()[MAIN], sh(self.up(), "git", "rev-parse", "main"))

  def test_prune_as_the_remote_has_it(self):
    self.app()
    got = self.check(("fetch.prune", "true"), ("remote.origin.prune", "false"))
    self.assertEqual(got["remotes"][0]["gone"], [])

  def test_a_symbolic_ref_is_not_gone(self):
    self.app()
    self.git("app", "config", "fetch.prune", "true")
    self.git("app", "remote", "set-head", "origin", "old")
    self.assertEqual([ref for ref, _ in self.fetch()["remotes"][0]["gone"]], ["refs/remotes/origin/old"])
    self.assertEqual(self.git("app", "symbolic-ref", "refs/remotes/origin/HEAD"), "refs/remotes/origin/old")

  def test_mirror(self):
    self.app()
    for fetch in ("+refs/*:refs/*", "+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*", "+main:mine", "refs/heads/main"):
      with self.subTest(fetch):
        self.check(("remote.origin.fetch", fetch), ("fetch.prune", "true"), tags=(), left_out="origin has only refspecs that write outside refs/remotes/")

  def test_a_real_mirror_clone(self):
    self.app()
    sh(self.at, "git", "clone", "-q", "--mirror", self.up(), "mirror.git")
    self.git("mirror.git", "update-ref", "refs/heads/mine", "main~1")
    self.git("mirror.git", "config", "fetch.prune", "true")
    before = self.refs("mirror.git")
    got = self.fetch("mirror.git")
    self.assertFalse(got["ok"])
    self.assertIn("+refs/*:refs/*", got["left_out"])
    self.assertEqual(self.refs("mirror.git"), before)

  def test_a_bare_clone_without_a_refspec(self):
    self.app()
    sh(self.at, "git", "clone", "-q", "--bare", self.up(), "bare.git")
    self.assertIn("origin has no refspec", self.fetch("bare.git")["left_out"])

  def test_other_refspecs_beside_the_good_one(self):
    self.app()
    self.check(("--add", "remote.origin.fetch", "+refs/heads/*:refs/heads/*"), ("--add", "remote.origin.fetch", "+refs/tags/*:refs/tags/*"),
               ("--add", "remote.origin.fetch", "^refs/heads/feature/*"), ("fetch.prune", "true"))
    self.assertNotIn("refs/remotes/origin/feature/login", self.refs())

  def test_tags_as_the_user_has_it(self):
    self.app()
    self.check(("remote.origin.tagOpt", "--no-tags"), tags=())

  def test_a_tag_of_yours_stays(self):
    self.app()
    self.git("app", "tag", "v1", "main")
    self.check(tags=())

  def test_all_tags_where_the_user_wants_them(self):
    self.app()
    self.check(("remote.origin.tagOpt", "--tags"), tags=("loose", "v1"))
    self.git("app", "tag", "-f", "loose", "main")
    got = self.fetch()  # git keeps yours and calls the fetch failed
    self.assertRegex(got["remotes"][0]["error"], "rejected.*loose.*would clobber existing tag")
    self.assertEqual(self.refs()["refs/tags/loose"], self.refs()["refs/heads/main"])

  def test_every_remote(self):
    self.app()
    self.check(("fetch.all", "true"), ("remote.next.url", self.up()), ("remote.next.fetch", "+refs/heads/*:refs/remotes/next/*"))
    self.assertIn("refs/remotes/next/main", self.refs())

  def test_no_housekeeping(self):
    self.app()
    for n in range(3):  # more packs than gc.autoPackLimit
      self.commit("app", "p%d" % n)
      self.git("app", "repack", "-q")
    self.git("app", "update-ref", MAIN, "main~3")
    # without it, git unpacks a small fetch and writes no commit-graph
    self.check(("gc.auto", "1"), ("gc.autoPackLimit", "1"), ("gc.autoDetach", "false"), ("fetch.writeCommitGraph", "true"))

  def test_submodules_are_left(self):
    self.app()
    self.clone("lib", url=None)
    self.git("app", "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", self.up("lib"), "lib")
    self.git("app", "commit", "-q", "-m", "lib")
    before = self.refs("app/lib")
    sh(self.up("lib"), "git", "update-ref", "refs/heads/later", "main")
    self.git("app", "config", "fetch.recurseSubmodules", "true")
    self.git("app", "config", "submodule.recurse", "true")
    self.assertTrue(self.fetch()["ok"])
    self.assertEqual(self.refs("app/lib"), before)

  def test_a_ref_that_leads_to_a_branch(self):
    self.app()
    self.git("app", "symbolic-ref", "refs/remotes/origin/feature/login", "refs/heads/mine")
    self.check(tags=(), left_out="refs/remotes/origin/feature/login points out of refs/remotes/")

  def test_a_worktree_of_a_bare_clone(self):
    self.app()
    d = os.path.join(self.at, "app")
    os.rename(d, d + ".old")
    os.makedirs(d)
    os.rename(os.path.join(d + ".old", ".git"), os.path.join(d, ".git"))
    shutil.rmtree(d + ".old")
    self.git("app", "config", "core.bare", "true")
    self.git("app", "worktree", "add", "-q", "--force", "main", "main")
    self.write("app/main", "new", "mine")
    before = self.git("app/main", "status", "--porcelain"), self.git("app/main", "rev-parse", "HEAD")
    self.assertTrue(self.fetch()["ok"])
    self.assertEqual((self.git("app/main", "status", "--porcelain"), self.git("app/main", "rev-parse", "HEAD")), before)
    self.assertEqual(self.refs()[MAIN], sh(self.up(), "git", "rev-parse", "main"))

  def test_shallow_and_partial(self):
    self.app()
    for name, *args in (("shallow", "--depth=1"), ("partial", "--filter=blob:none", "--no-checkout")):
      with self.subTest(name):
        sh(self.up(), "git", "config", "uploadpack.allowFilter", "true")
        sh(self.at, "git", "clone", "-q", *args, "--no-single-branch", "file://" + self.up(), name)
        kept = [self.text(name, ".git", f) for f in ("shallow", "config")]
        self.assertEqual(bool(kept[0]), name == "shallow")
        tree = sh(self.up(), "git", "rev-parse", "main^{tree}")
        tip = sh(self.up(), "git", "commit-tree", "-p", "main", "-m", name, tree, GIT_COMMITTER_NAME="Sam", GIT_AUTHOR_NAME="Sam")
        sh(self.up(), "git", "update-ref", "refs/heads/main", tip)
        self.assertTrue(self.fetch(name)["ok"])
        self.assertEqual(self.refs(name)[MAIN], tip)
        self.assertEqual([self.text(name, ".git", f) for f in ("shallow", "config")], kept)

  def test_hooks_run_as_ever(self):
    self.app()
    hook = os.path.join(self.at, "app", ".git", "hooks", "reference-transaction")
    os.makedirs(os.path.dirname(hook), exist_ok=True)
    with open(hook, "w") as f:
      f.write("#!/bin/sh\ntouch '%s'\n" % os.path.join(self.top, "hooked"))
    os.chmod(hook, 0o755)
    self.assertTrue(self.fetch()["ok"])
    self.assertTrue(os.path.exists(os.path.join(self.top, "hooked")))


class Plan(Case):
  def test_left_out(self):
    self.app()
    r = self.scan()
    for change, why in (({"nested": True}, "submodule"), ({"error": "no permission"}, "no permission")):
      self.assertIn(why, act.fetch(dict(r, **change), self.stop)["left_out"])
    self.git("app", "remote", "remove", "origin")
    self.assertEqual(self.fetch()["left_out"], "it has no remote")
    self.git("app", "config", "remote.origin.prune", "true")  # as from a global config, for every repo
    self.assertEqual(self.fetch()["left_out"], "it has no remote")

  def test_skipped(self):
    self.app()
    for key in ("skipFetchAll", "skipDefaultUpdate"):
      self.git("app", "config", "remote.%s.url" % key, "/nowhere")
      self.git("app", "config", "remote.%s.fetch" % key, "+refs/heads/*:refs/remotes/%s/*" % key)
      self.git("app", "config", "remote.%s.%s" % (key, key), "yes")
    with open(os.path.join(self.at, "app", ".git", "config"), "a") as f:
      f.write('[remote "bare"]\n\turl = /nowhere\n\tfetch = +refs/heads/*:refs/remotes/bare/*\n\tskipFetchAll\n')
    got = self.fetch()
    self.assertTrue(got["ok"])
    self.assertEqual([r["name"] for r in got["remotes"]], ["origin"])
    self.assertEqual([name for name, _ in got["skipped"]], ["skipFetchAll", "skipDefaultUpdate", "bare"])

  def test_the_clone_itself(self):
    self.app()
    self.git("app", "worktree", "add", "-q", "--detach", "../tree")
    d = os.path.join(self.at, "app")
    os.symlink(d, os.path.join(self.at, "link.git"))
    self.git("app", "config", "remote.self.fetch", "+refs/heads/*:refs/remotes/self/*")
    for url in (".", d, d + "/.git", "file://" + d.replace("app", "%61pp"), "../tree", "../link"):
      with self.subTest(url):
        self.git("app", "config", "remote.self.url", url)
        got = self.fetch()
        self.assertEqual((got["ok"], [r["name"] for r in got["remotes"]]), (True, ["origin"]))
        self.assertEqual(got["skipped"], [("self", "leads to this clone itself")])
        self.assertNotIn("refs/remotes/self/main", self.refs())

  def test_a_remote_without_an_address_is_not_the_clone_itself(self):
    """git cannot fetch it, so the clone must not look fresh."""
    self.app()
    self.git("app", "config", "remote.other.url", "")
    self.git("app", "config", "remote.other.fetch", "+refs/heads/*:refs/remotes/other/*")
    head = os.path.join(self.at, "app", ".git", "FETCH_HEAD")
    open(head, "a").close()
    os.utime(head, (time.time() - 5000,) * 2)
    got = self.fetch()
    self.assertEqual((got["ok"], got["skipped"], [(r["name"], r["ok"]) for r in got["remotes"]]), (False, [], [("origin", True), ("other", False)]))
    self.assertTrue(got["remotes"][1]["error"])
    self.assertGreater(time.time() - os.path.getmtime(head), 4000)

  def test_a_link_out_of_the_remote_branches(self):
    for at, to, out in (("origin", "../heads", True), ("origin/x", "../../heads", True), ("origin/main", "../../heads/mine", True), ("else", "origin", False)):
      with self.subTest(at):
        shutil.rmtree(self.at), shutil.rmtree(os.path.join(self.top, "remotes"), True)
        os.makedirs(self.at)
        self.app()
        self.git("app", "pack-refs", "--all")
        path = os.path.join(self.at, "app", ".git", "refs", "remotes", at)
        if os.path.isdir(path):
          shutil.rmtree(path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        os.symlink(to, path)
        r = {"path": os.path.join(self.at, "app"), "nested": False, "error": ""}
        mine = self.git("app", "rev-parse", "refs/heads/main", "refs/heads/mine")
        got = act.fetch(r, self.stop)
        self.assertEqual(self.git("app", "rev-parse", "refs/heads/main", "refs/heads/mine"), mine)
        self.assertEqual("refs/remotes/%s is a link" % at in got["left_out"], out, got)
        self.assertEqual(got["ok"], not out)

  def test_an_old_git(self):
    self.app()
    real, r = repos.git, self.scan()
    for version, fine in (("2.28.1", False), ("1.9.5", False), ("2.29.0", True), ("3.0.rc1", True)):
      with mock.patch.object(repos, "git", lambda d, *args, **k: "git version %s\n" % version if args == ("version",) else real(d, *args, **k)):
        self.assertEqual(act.plan(r)["left_out"], "" if fine else "fetching needs git 2.29 or newer, this is " + version)

  def test_odd_names(self):
    self.app()
    self.git("app", "remote", "remove", "origin")
    names = ["a b", "a=b", "a.b", "-x", "é", 'q"q', "--upload-pack=touch x", "$(touch x)"]
    for n, name in enumerate(names):
      self.git("app", "config", "remote.%s.url" % name, self.up())
      self.git("app", "config", "remote.%s.fetch" % name, "+refs/heads/*:refs/remotes/n%d/*" % n)
    got = self.fetch()
    self.assertEqual([(r["name"], r["error"]) for r in got["remotes"]], [(name, "") for name in names])
    self.assertTrue(all(r["heads"] for r in got["remotes"]))
    self.assertEqual({ref.split("/")[2] for ref in self.refs() if ref.endswith("/main") and "remotes" in ref}, {"n%d" % n for n in range(len(names))})

  def test_hosts(self):
    for url, host in (("git@Example.com:acme/app.git", "example.com"), ("work:acme/app", "work"), ("ssh://git@example.com:22/a", "example.com"),
                      ("https://me:pw@example.com/a", "example.com"), ("/srv/a:b", ""), ("file:///srv/a", ""), ("../a", ""), ("ssh://[::1]:22/a", "[::1]")):
      self.assertEqual(act._host(url), host, url)

  def test_urls_without_secrets(self):
    for url, bare in (("https://me:p@ss@example.com/a", "https://example.com/a"), ("https://token@example.com/a?key=x", "https://example.com/a"),
                      ("git@example.com:a/b", "git@example.com:a/b"), ("could not read 'https://me:pw@example.com/a': no", "could not read 'https://example.com/a': no"),
                      ("https://example.com/@acme/a", "https://example.com/@acme/a")):
      self.assertEqual(act.bare_url(url), bare)

  def test_addresses_without_secrets(self):
    for url, shown in (("https://me:p@ss@example.com/a", "https://example.com/a"), ("https://example.com:8443/a.git", "https://example.com:8443/a.git"),
                       ("https://example.com/@acme/a", "https://example.com/@acme/a"), ("https://me:pw@example.com/@acme/a", "https://example.com/@acme/a"),
                       ("https://example.com:8443/@acme/a", "https://example.com"), ("https://example.com/a@b", "https://example.com"),
                       ("https://me:hun/ter2@example.com/a", "https://..."), ("https://me:12/@example.com/a", "https://..."), ("https://hun/ter2@example.com/a", "https://..."),
                       ("https://me:p@hun.x/ter2@example.com/a", "https://..."), ("https://me:hun ter2@example.com/a", "https://example.com/a"),
                       ("https://intranet/a?b=c@hunter2", "https://..."), ("https://example.com?hunter2/a@b", "https://example.com"),
                       ("https://example.com/a#hunter2", "https://example.com/a"), ("https://example.com/a?x='hunter2", "https://example.com/a"),
                       ("https:/me:hunter2@example.com/a", "https:/example.com/a"), ("https::https://me:hunter2@example.com/a", "https::https://example.com/a"),
                       ("me:hunter2@example.com:x", "me:..."), ("//me:hunter2@example.com/a", "//example.com/a"), ("ssh://git@example.com:22/a", "ssh://example.com:22/a"),
                       ("git@example.com:a/b", "git@example.com:a/b"), ("work:a/b", "work:a/b"), ("/srv/me@x/a", "/srv/me@x/a"), ("file:///srv/me@x/a", "file:///srv/me@x/a"), ("../a", "../a")):
      self.assertEqual(act._shown(url), shown, url)

  def test_control_characters_in_an_address(self):
    self.app()
    self.git("app", "config", "remote.origin.url", "/nowhere/\x1b[31m")
    self.assertNotIn("\x1b", act.plan(self.scan())["remotes"][0]["url"])


class Failing(Case):
  """A failed fetch says so in one line and leaves no trace of having been fresh."""
  def fails(self, why, name="app", ago=5000):
    head = os.path.join(self.at, name, ".git", "FETCH_HEAD")
    if ago:
      open(head, "a").close()
      os.utime(head, (time.time() - ago,) * 2)
    elif os.path.exists(head):
      os.unlink(head)
    before, refs = self.scan(name)["fetched"], self.refs(name)
    got = self.fetch(name)
    self.assertFalse(got["ok"])
    bad = [r for r in got["remotes"] if not r["ok"]][0]
    self.assertRegex(bad["error"], why)
    self.assertNotRegex(bad["error"], r"[\n\x1b]|\A(fatal|error):")
    self.assertEqual((bad["heads"], bad["tags"]), (None, None))
    self.assertEqual(self.scan(name)["fetched"], before)
    if len(got["remotes"]) == 1:
      self.assertEqual(self.refs(name), refs)
    return got

  def test_a_dead_remote(self):
    self.app()
    shutil.rmtree(self.up())
    self.fails("does not appear to be a git repository")
    self.fails("does not appear to be a git repository", ago=None)
    self.assertEqual(self.text("app", ".git", "FETCH_HEAD"), "")  # made with the old time, since a prune rewrites what counts without it

  def aged(self, secs=5000):
    """No FETCH_HEAD, and the files that tell the age instead are old."""
    self.git("app", "pack-refs", "--all")
    for f in ("refs/remotes/origin/HEAD", "packed-refs"):
      os.utime(os.path.join(self.at, "app", ".git", f), (time.time() - secs,) * 2)
    if os.path.exists(os.path.join(self.at, "app", ".git", "FETCH_HEAD")):
      os.unlink(os.path.join(self.at, "app", ".git", "FETCH_HEAD"))

  def test_a_prune_that_worked_before_it(self):
    self.app()
    self.git("app", "config", "fetch.prune", "true")
    self.git("app", "config", "remote.z.url", "/nowhere")
    self.git("app", "config", "remote.z.fetch", "+refs/heads/*:refs/remotes/z/*")
    self.aged()
    got = self.fails("does not appear", ago=None)
    self.assertEqual([len(r["gone"]) for r in got["remotes"]], [1, 0])
    self.assertGreater(time.time() - self.scan()["fetched"], 4000)

  def test_one_that_never_heard(self):
    self.app()
    self.git(".", "init", "-q", "new")
    self.git("new", "commit", "-q", "--allow-empty", "-m", "x")
    self.git("new", "update-ref", "refs/remotes/origin/dead", "main")
    for name, url in (("origin", self.up()), ("z", "/nowhere")):
      self.git("new", "config", "remote.%s.url" % name, url)
      self.git("new", "config", "remote.%s.fetch" % name, "+refs/heads/*:refs/remotes/%s/*" % name)
    self.git("new", "config", "fetch.prune", "true")
    self.assertIsNone(self.scan("new")["fetched"])
    got = self.fetch("new")  # the prune makes packed-refs
    self.assertEqual((got["ok"], len(got["remotes"][0]["gone"])), (False, 1))
    self.assertIsNone(self.scan("new")["fetched"])  # and not 1970

  def test_a_prune_and_a_rejected_branch(self):
    self.app()
    self.git("app", "config", "fetch.prune", "true")
    self.git("app", "config", "remote.origin.fetch", "refs/heads/*:refs/remotes/origin/*")
    self.git("app", "commit", "-q", "--allow-empty", "-m", "x")
    self.git("app", "update-ref", MAIN, "main")
    self.aged()
    remote, = self.fetch()["remotes"]
    self.assertFalse(remote["ok"])
    self.assertEqual([ref for ref, _ in remote["gone"]], ["refs/remotes/origin/old"])
    self.assertGreater(time.time() - self.scan()["fetched"], 4000)

  def test_a_worktree_that_heard_last(self):
    self.app()
    self.git("app", "worktree", "add", "-q", "--detach", "../tree")
    self.aged(0)  # as after a gc
    head = os.path.join(self.at, "app", ".git", "worktrees", "tree", "FETCH_HEAD")
    open(head, "w").close()
    os.utime(head, (time.time() - 5000,) * 2)
    self.git("app", "config", "remote.origin.url", "/nowhere")
    self.fails("does not appear", ago=None)
    self.assertGreater(time.time() - self.scan()["fetched"], 4000)

  def test_what_fetch_head_held(self):
    self.app()
    self.git("app", "fetch", "-q", self.up(), "refs/tags/loose")
    held = self.text("app", ".git", "FETCH_HEAD")
    self.assertTrue(held)
    self.git("app", "config", "remote.origin.url", "/nowhere")
    self.fails("does not appear")
    self.git("app", "config", "remote.origin.url", self.up())
    self.assertTrue(self.fetch()["ok"])
    self.assertLess(time.time() - self.scan()["fetched"], 60)
    self.assertEqual(self.text("app", ".git", "FETCH_HEAD"), held)

  def test_a_fetch_head_of_somebody_else(self):
    self.app()
    self.git("app", "config", "fetch.prune", "true")
    r = self.scan()
    with mock.patch("lidless.act.os.utime", side_effect=PermissionError(1, "Operation not permitted")):
      open(os.path.join(self.at, "app", ".git", "FETCH_HEAD"), "a").close()
      remote, = act.fetch(r, self.stop)["remotes"]
      self.assertEqual((remote["name"], remote["ok"], len(remote["gone"])), ("origin", True, 1))
      self.git("app", "config", "remote.origin.url", "/nowhere")
      self.assertIn("does not appear", act.fetch(r, self.stop)["remotes"][0]["error"])

  def test_a_shallow_remote(self):
    self.app()
    d = os.path.join(self.top, "shallow.git")
    sh(self.top, "git", "clone", "-q", "--bare", "--depth=1", "file://" + self.up(), d)
    new = sh(d, "git", "commit-tree", "-p", "main", "-m", "n", "main^{tree}", GIT_COMMITTER_NAME="Sam", GIT_AUTHOR_NAME="Sam")
    sh(d, "git", "update-ref", "refs/heads/main", new)
    self.git("app", "config", "remote.origin.url", d)
    self.git("app", "config", "remote.origin.tagOpt", "--no-tags")
    self.fails("rejected refs/remotes/origin/main because shallow roots are not allowed to be updated")

  def test_what_is_hidden_is_still_read(self):
    """A password may be a word of git's own."""
    self.app()
    words = "warning: rejected refs/remotes/origin/main because of sw0rdfish"
    env = dict(os.environ, SAID=words)
    out, said, error = act._run(os.path.join(self.at, "app"), ["-c", "alias.x=!echo \"$SAID\" >&2; exit 1", "x"], env, time.monotonic() + 20,
                                act._Job(threading.Event()), "https://me:sw0rdfish@example.com/x")
    self.assertIn("sw0rdfish", said)
    self.assertNotIn("sw0rdfish", error)
    with mock.patch.object(act, "_run", return_value=("", words + "\n", "")):
      got = act._remote(os.path.join(self.at, "app"), dict(conf={}, common=os.path.join(self.at, "app", ".git"), names=["origin"]),
                        {"name": "origin", "url": "", "raw": "https://me:rejected@example.com/app", "refspecs": []}, act._Job(threading.Event()))
    self.assertEqual((got["ok"], got["error"]), (False, "... refs/remotes/origin/main because of sw0rdfish"))

  def test_passwords_in_odd_addresses(self):
    self.app()
    for url in ("https://me:hun/ter2@127.0.0.1:1/a.git", "https://me:hun ter2@127.0.0.1:1/a.git", "https://127.0.0.1:1/a.git#hunter2", "https://127.0.0.1:1/a.git?x='hunter2",
                "http://127.0.0.1:1/a.git?a=b c=hunter2", "ssh://me:hun/ter2@example.com/x", "me:hunter2@example.com:x", "https:/me:hunter2@127.0.0.1:1/a", "//me:hunter2@example.com/a"):
      with self.subTest(url):
        self.git("app", "config", "remote.origin.url", url)
        said = dict(self.fails("..."), path="")  # its folder has a random name
        self.assertNotRegex(json.dumps(said), "hun|ter2")

  def test_a_list_that_fails(self):
    self.app()
    real = act._run

    def run(d, args, *rest):
      return ("", "", "no") if "ls-remote" in args else real(d, args, *rest)

    r, before = self.scan(), self.refs()
    with mock.patch.object(act, "_run", run):
      remote, = act.fetch(r, self.stop)["remotes"]
    self.assertEqual((remote["ok"], remote["error"], remote["heads"], remote["tags"]), (False, "no", None, None))
    self.assertEqual((self.refs(), self.scan()["fetched"]), (before, r["fetched"]))  # nothing was fetched from it

  def test_an_exception_in_one_remote(self):
    self.app()
    self.git("app", "config", "remote.next.url", self.up())
    self.git("app", "config", "remote.next.fetch", "+refs/heads/*:refs/remotes/next/*")
    real, r = act._remote, self.scan()

    def remote(p, what, todo, job):
      if todo["name"] == "origin":
        raise ValueError("odd")
      return real(p, what, todo, job)

    with mock.patch.object(act, "_remote", remote):
      got = act.fetch(r, self.stop)
    self.assertEqual([(x["name"], x["ok"], x["error"]) for x in got["remotes"]], [("origin", False, "ValueError: odd"), ("next", True, "")])
    self.assertFalse(got["ok"])

  def test_a_silent_http_server(self):
    self.assertIn("http.lowSpeedTime=60", act._options({}))
    self.assertNotIn("http.lowSpeedTime=60", act._options({"http.lowspeedtime": ["5"]}))

  def test_wrong_urls(self):
    self.app()
    self.git("app", "config", "protocol.allow", "always")
    for url, why in (("nonsense://x/y", "nonsense"), ("ext::sh -c 'touch %s/ran'" % self.top, "transport 'ext' not allowed"),
                     ("https://me:hunter2@127.0.0.1:1/a.git", "unable to access 'https://127.0.0.1:1/a.git/'")):
      with self.subTest(url):
        self.git("app", "config", "remote.origin.url", url)
        self.assertNotIn("hunter2", json.dumps(self.fails(why)))
    self.assertFalse(os.path.exists(os.path.join(self.top, "ran")))

  def test_one_of_two(self):
    self.app()
    for n, name in enumerate(("before", "zlast")):  # whatever comes last, the answer is old
      self.git("app", "config", "remote.%s.url" % name, self.up() if n else "/nowhere")
      self.git("app", "config", "remote.%s.fetch" % name, "+refs/heads/*:refs/remotes/%s/*" % name)
    got = self.fails("does not appear")
    self.assertEqual([r["ok"] for r in got["remotes"]], [True, False, True])

  def test_a_rejected_branch(self):
    self.app()
    self.git("app", "config", "remote.origin.fetch", "refs/heads/*:refs/remotes/origin/*")
    self.git("app", "commit", "-q", "--allow-empty", "-m", "x")
    self.git("app", "update-ref", MAIN, "main")
    before = self.refs()[MAIN]
    got = self.fetch()
    self.assertFalse(got["ok"])
    self.assertRegex(got["remotes"][0]["error"], "rejected.*main.*non-fast-forward")
    self.assertEqual(self.refs()[MAIN], before)

  def test_a_password_is_never_asked_for(self):
    self.app()

    class Closed(http.server.BaseHTTPRequestHandler):
      def do_GET(self):
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="x"')
        self.send_header("Content-Length", "0")
        self.end_headers()

      def log_message(self, *args):
        pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Closed)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    self.addCleanup(server.server_close)
    self.addCleanup(server.shutdown)
    # a helper may answer from its store, but not open a window
    ran = os.path.join(self.top, "helped")
    helper = self.script("helper", "#!/bin/sh\ntouch '%s'\n[ \"$GCM_INTERACTIVE\" = never ] || echo window >> '%s'\n" % (ran, self.marks))
    self.git("app", "config", "credential.helper", helper)
    self.git("app", "config", "core.askPass", os.environ["GIT_ASKPASS"])
    self.git("app", "config", "remote.origin.url", "http://127.0.0.1:%d/a.git" % server.server_port)
    self.fails("wants a login")
    self.assertTrue(os.path.exists(ran))

  def test_git_does_not_start(self):
    self.app()
    r = self.scan()
    real = subprocess.Popen

    def start(args, **k):
      if "--refmap=" in args:
        raise OSError("no git")
      return real(args, **k)

    with mock.patch("lidless.act.subprocess.Popen", start):
      self.assertEqual(act.fetch(r, self.stop)["remotes"][0]["error"], "git did not start: no git")

  def test_git_s_words(self):
    lost = "fatal: Could not read from remote repository.\n\nPlease make sure you have the correct access rights\nand the repository exists.\n"
    for said, why in (("Warning: Permanently added x\r\ngit@example.com: Permission denied (publickey).\r\n" + lost, "git@example.com: Permission denied (publickey)."),
                      ("ERROR: Repository not found.\n" + lost, "Repository not found."), (lost, "Could not read from remote repository."),
                      ("remote: Not found.\nfatal: repository 'https://a:b@example.com/x/' not found\n", "repository 'https://example.com/x/' not found"),
                      ("\x1b[31mfatal:\x1b[m bad\x1b[K\n", "bad"), ("", "git failed and did not say why")):
      self.assertEqual(act._why(said), why)
    login = "the remote wants a login: run git fetch <remote> there once by hand"
    for said in ("fatal: could not read Username for 'https://example.com': terminal prompts disabled\n",
                 "fatal: could not read Password for 'https://me@example.com': terminal prompts disabled\n",
                 "fatal: unable to get username from user\n", "fatal: unable to get password from user\n",
                 "fatal: no store here\nfatal: unable to get password from user\n"):
      self.assertEqual(act._why(said), login, said)
    other = "fatal: could not read Username for 'https://example.com': No such device or address\n"
    self.assertEqual(act._why(other), "could not read Username for 'https://example.com': No such device or address")
    self.assertEqual(act._why("remote: unable to get password from user\nfatal: repository not found\n"), "repository not found")


class Ssh(Case):
  def app(self, name="app", host="example.com"):
    super().app(name)
    self.git(name, "config", "remote.origin.url", "git@%s:%s" % (host, self.up(name)))
    return name

  def said(self):
    with open(self.log) as f:
      return f.read()

  def test_the_users_command(self):
    self.app()
    os.environ["GIT_SSH_COMMAND"] = "ssh -i 'my key'"
    self.assertTrue(self.fetch()["ok"])
    said = self.said()
    self.assertEqual(said.count("args "), 2)  # the list and the fetch
    self.assertRegex(said, "args -i my key -o BatchMode=yes -o ConnectTimeout=20 .*git@example.com git-upload-pack")
    for line in ("GIT_TERMINAL_PROMPT=0", "GIT_ASKPASS=", "SSH_ASKPASS_REQUIRE=never", "GCM_INTERACTIVE=never", "GIT_ALLOW_PROTOCOL=file:git:http:https:ssh"):
      self.assertIn("\n%s\n" % line, said)
    self.assertNotIn("SSH_ASKPASS=", said)

  def test_one_that_refuses_is_asked_once(self):
    self.script("ssh", SSH.replace('eval "$last"', 'echo "Permission denied (publickey)." >&2; exit 255'))
    self.app()
    self.assertIn("Permission denied", self.fetch()["remotes"][0]["error"])
    self.assertEqual(self.said().count("args "), 1)

  def test_which_command(self):
    ours = " -o BatchMode=yes -o ConnectTimeout=20"
    conf = {"core.sshcommand": ["ssh -F x"]}
    for conf, env, want in (({}, {}, "ssh" + ours), (conf, {"GIT_SSH": "y"}, "ssh -F x" + ours), (conf, {"GIT_SSH_COMMAND": "/a/ssh -v"}, "/a/ssh -v" + ours),
                            ({}, {"GIT_SSH_COMMAND": "A=b ssh -v"}, "A=b ssh -v" + ours), ({}, {"GIT_SSH_COMMAND": "z -v"}, "z -v"), ({}, {"GIT_SSH": "/a/wrap"}, "/a/wrap"),
                            ({"ssh.variant": ["ssh"]}, {"GIT_SSH": "/a/wrap"}, "/a/wrap" + ours), ({"ssh.variant": ["auto"]}, {"GIT_SSH": "/a/wrap"}, "/a/wrap"),
                            ({}, {"GIT_SSH": "/my bin/ssh"}, "'/my bin/ssh'" + ours), ({}, {"GIT_SSH": "/a/plink"}, "/a/plink"),
                            ({}, {"GIT_SSH_COMMAND": "'C:/TortoisePlink.exe' -x"}, "'C:/TortoisePlink.exe' -x"),
                            ({"ssh.variant": ["simple"]}, {}, "ssh"), ({"ssh.variant": ["simple"]}, {"GIT_SSH_VARIANT": "ssh"}, "ssh" + ours),
                            ({}, {"GIT_SSH_COMMAND": "it's"}, "it's")):
      self.assertEqual(act._ssh(conf, env), want)

  def test_what_the_user_ruled_out(self):
    self.app()
    self.git("app", "config", "protocol.ssh.allow", "never")
    self.assertIn("not allowed", self.fetch()["remotes"][0]["error"])
    self.git("app", "config", "protocol.ssh.allow", "NEVER")
    self.assertIn("not allowed", self.fetch()["remotes"][0]["error"])
    self.assertEqual(act._env({"protocol.allow": ["Never"], "protocol.http.allow": [None], "protocol.git.allow": ["User"]}, "origin")["GIT_ALLOW_PROTOCOL"], "git")
    os.environ["GIT_ALLOW_PROTOCOL"] = "https"
    self.assertEqual(act._env({}, "origin")["GIT_ALLOW_PROTOCOL"], "https")

  def test_no_terminal_by_name(self):
    names = {"GPG_TTY": "/dev/ttys001", "SSH_TTY": "x", "MY_TERMINAL": "/dev/pts/3"}
    with mock.patch.dict(os.environ, names, TERM="xterm"):
      env = act._env({}, "origin")
    self.assertFalse(set(names) & set(env))
    self.assertEqual((env["TERM"], env["LC_ALL"]), ("xterm", "C"))

  def test_a_wrapper_that_knows_no_options(self):
    self.app()
    os.environ["GIT_SSH"] = self.script("wrap", '#!/bin/sh\n[ "$1" = -G ] && exit 1\nshift\neval "$*"\n')
    self.assertTrue(self.fetch()["ok"])

  def test_no_terminal(self):
    self.app()
    os.environ["GIT_SSH_COMMAND"] = "sh -c 'if (: < /dev/tty) 2>/dev/null; then echo tty >> \"%s\"; fi; exit 1' x" % self.marks
    code = "import json, sys, threading; from lidless import act; print(json.dumps(act.fetch(json.loads(sys.argv[1]), threading.Event())))"
    src = os.path.dirname(os.path.dirname(lidless.__file__))
    # under a terminal of its own, as the dashboard is
    pid, fd = pty.fork()
    if not pid:
      try:
        os.chdir(src)
        os.execv(sys.executable, [sys.executable, "-c", code, json.dumps(All.rs(self, "app")[0])])
      finally:
        os._exit(1)
    out = b""
    try:
      while True:
        got = os.read(fd, 4096)
        if not got:
          break
        out += got
    except OSError:
      pass
    os.close(fd)
    os.waitpid(pid, 0)
    self.assertIn(b'"ok": false', out)

  def ends(self, ready="", **limits):
    """The fetch hangs and is stopped, as soon as the file `ready` has something in it."""
    class Popen(subprocess.Popen):
      def wait(self, timeout=None):
        if not (ready and timeout and {"--refmap=", "ls-remote"} & set(self.args)):  # repos.git starts its own with the same class
          return super().wait(timeout)
        until = time.monotonic() + 20
        while time.monotonic() < until and self.poll() is None and not (os.path.exists(ready) and os.path.getsize(ready)):
          time.sleep(0.02)
        return super().wait(0.1)

    r = self.scan()
    with mock.patch.multiple(act, **dict({"LIMIT": 600}, **limits)), mock.patch("lidless.act.subprocess.Popen", Popen):
      start = time.monotonic()
      got = act.fetch(r, self.stop)
    self.assertLess(time.monotonic() - start, 30)
    self.assertIn("stopped", got["remotes"][0]["error"])
    self.assertEqual(self.locks(), [])

  def gone(self):
    with open(self.log + ".child") as f:
      pid = int(f.read().split()[0])
    until = time.monotonic() + 10
    while time.monotonic() < until:
      try:
        os.kill(pid, 0)
      except ProcessLookupError:
        return True
      time.sleep(0.02)
    os.kill(pid, signal.SIGKILL)
    return False

  def test_how_git_is_started(self):
    super().app()
    started, limits, real, run, r = [], [], subprocess.Popen, act._run, self.scan()

    def start(args, **k):
      started.append((k["stdin"], k.get("start_new_session")))
      return real(args, **k)

    def note(d, args, env, until, *rest):
      limits.append(until)
      with mock.patch("lidless.act.subprocess.Popen", start):
        return run(d, args, env, until, *rest)

    with mock.patch.object(act, "_run", note):
      self.assertTrue(act.fetch(r, self.stop)["ok"])
    self.assertEqual(started, [(subprocess.DEVNULL, True)] * 2)
    self.assertEqual(limits[0], limits[1])  # one limit for the list and the fetch

  def test_a_group_of_zombies(self):
    with mock.patch("lidless.act.os.killpg", side_effect=PermissionError):  # as macOS says it
      self.assertFalse(act._signal(1, 0))

  def test_the_limit(self):
    self.app(host="hang.example.com")
    self.ends(LIMIT=1)

  def test_a_hanging_one_goes_with_its_child(self):
    self.app(host="hang.example.com")
    self.ends(self.log + ".child")
    self.assertTrue(self.gone())

  def test_one_that_ignores_term(self):
    self.script("ssh", SSH.replace("case", "trap '' TERM\ncase", 1))
    self.app(host="hang.example.com")
    self.ends(self.log + ".child", GRACE=0.5)
    self.assertTrue(self.gone())

  def test_lidless_is_killed(self):
    self.script("ssh", '#!/bin/sh\n[ "$1" = -G ] && exit 0\necho $PPID > "$LOG.git"\nwhile [ ! -e "$LOG.go" ]; do sleep 0.05; done\nexit 1\n')
    self.app()
    head = os.path.join(self.at, "app", ".git", "FETCH_HEAD")
    open(head, "a").close()
    os.utime(head, (time.time() - 5000,) * 2)
    code = "import json, sys, threading; from lidless import act; act.fetch(json.loads(sys.argv[1]), threading.Event())"
    p = subprocess.Popen([sys.executable, "-c", code, json.dumps(All.rs(self, "app")[0])], cwd=os.path.dirname(os.path.dirname(lidless.__file__)))
    self.until(lambda: os.path.exists(self.log + ".git") and os.path.getsize(self.log + ".git"))
    p.kill()
    p.wait()
    open(self.log + ".go", "w").close()
    with open(self.log + ".git") as f:
      git = int(f.read())
    self.until(lambda: not act._signal(git, 0))
    self.assertGreater(time.time() - self.scan()["fetched"], 4000)

  def until(self, true):
    end = time.monotonic() + 20
    while not true():
      self.assertLess(time.monotonic(), end)
      time.sleep(0.02)

  def ending(self, *names):
    """(seconds `end` took, the answers), with these clones on hosts that hang and more waiting."""
    told = []
    t = threading.Thread(target=act.fetch_all, args=(All.rs(self, *names), told.append, self.stop), daemon=True)
    t.start()
    self.until(lambda: os.path.exists(self.log + ".child"))
    start = time.monotonic()
    act.end()
    took = time.monotonic() - start
    act.end()  # again, with nothing left to do
    t.join(5)
    self.assertFalse(t.is_alive())
    self.assertTrue(self.gone())
    self.assertEqual(self.locks(), [])
    return took, told

  def test_the_end(self):
    self.app("app", "hang.example.com"), self.app("lib", "hang.example.com")
    took, told = self.ending("app", "lib")
    self.assertLess(took, 1.5)
    self.assertEqual(sorted(t["remotes"][0]["error"] for t in told), ["stopped before it was asked", "stopped before it was fetched"])
    # and nothing starts after it
    with mock.patch("lidless.act.subprocess.Popen", side_effect=AssertionError("started")):
      self.assertEqual(act.fetch(All.rs(self, "app")[0], threading.Event())["remotes"][0]["error"], "stopped before it was asked")

  def test_the_end_of_one_that_ignores_term(self):
    self.script("ssh", SSH.replace("case", "trap '' TERM\ncase", 1))
    self.app(host="hang.example.com")
    took, told = self.ending("app")
    self.assertLess(took, 3)
    self.assertFalse(told[0]["ok"])

  def test_the_end_while_the_answer_is_read(self):
    self.app()
    real = act._branches

    def branches(p, seen=[]):
      seen.append(1)
      if len(seen) == 2:  # after the fetch
        act._over.set()
      return real(p)
    with mock.patch.object(act, "_branches", branches):
      self.assertEqual(self.fetch()["remotes"][0]["error"], "stopped before it was done")

  def test_the_end_between_the_question_and_the_fetch(self):
    self.app()
    real, r, asked = act._run, self.scan(), []

    def run(ends, d, args, env, until, job, url):
      asked.append(1)
      if len(asked) == 2:
        return "", "", act.LATE
      out = real(d, args, env, until, job, url)
      job.ended = ends
      return out

    for ends, times in ((True, 1), (False, 2)):
      del asked[:]
      with mock.patch.object(act, "_run", functools.partial(run, ends)):
        self.assertEqual((act.fetch(r, self.stop)["remotes"][0]["error"], len(asked)), ("stopped before it was fetched", times))

  def test_the_end_of_nothing(self):
    start = time.monotonic()
    act.end()
    self.assertLess(time.monotonic() - start, 0.5)

  def test_tell_breaks(self):
    """What runs is ended, nothing else starts, and a later fetch works."""
    self.app("app", "hang.example.com"), self.app("lib", "hang.example.com")
    rs = All.rs(self, "nowhere", "app", "lib")

    def tell(answer):
      raise ValueError("tell")

    real = act._safely

    def safely(r, fn, *args):  # the answer that breaks comes while app hangs
      if r["path"].endswith("nowhere") and fn is act._fetch:
        self.until(lambda: os.path.exists(self.log + ".child"))
        return {"path": r["path"]}
      if r["path"].endswith("nowhere"):
        return {"left_out": "", "skipped": [], "remotes": []}
      return real(r, fn, *args)

    with mock.patch.object(act, "_safely", safely), self.assertRaisesRegex(ValueError, "tell"):
      act.fetch_all(rs, tell, self.stop)
    self.assertTrue(self.stop.is_set())
    self.assertTrue(self.gone())
    self.assertEqual(self.said().count("args "), 1)
    self.git("lib", "config", "remote.origin.url", self.up("lib"))
    self.assertTrue(act.fetch(rs[2], threading.Event())["ok"])

  def test_one_that_stays_behind_holds_nothing_up(self):
    self.script("ssh", SSH.replace("eval", "sleep 8 &\neval", 1))  # as ControlPersist does
    self.app()
    start = time.monotonic()
    self.assertTrue(self.fetch()["ok"])
    self.assertLess(time.monotonic() - start, 7)

  def test_stopped_with_locks_held(self):
    super().app()
    hook = os.path.join(self.at, "app", ".git", "hooks", "reference-transaction")
    os.makedirs(os.path.dirname(hook), exist_ok=True)
    with open(hook, "w") as f:
      f.write("#!/bin/sh\n[ \"$1\" = prepared ] || exit 0\nfind '%s' -name '*.lock' >> '%s'\nsleep 60\n" % (os.path.join(self.at, "app", ".git"), self.log))
    os.chmod(hook, 0o755)
    self.ends(self.log)
    self.assertIn(".lock", self.said())


class All(Case):
  def rs(self, *names):
    return [{"path": os.path.join(self.at, n), "nested": False, "error": ""} for n in names]

  def run_all(self, urls, fetch):
    """fetch_all over repos with these addresses, with _remote replaced."""
    for n, url in enumerate(urls):
      self.git(".", "init", "-q", "r%d" % n)
      self.git("r%d" % n, "remote", "add", "origin", url)
    told = []
    with mock.patch.object(act, "_remote", fetch):
      act.fetch_all(self.rs(*["r%d" % n for n in range(len(urls))]), told.append, self.stop)
    return told

  def test_first_of_a_host_alone_then_four(self):
    lock, now, most, alone, full = threading.Lock(), [], {}, [], threading.Event()

    def fetch(p, what, todo, job):
      host = todo["host"]
      with lock:
        first = host not in most
        now.append(host)
        most[host] = max(most.get(host, 0), now.count(host))
        if now.count("one.example.com") == 4:
          full.set()
      if first:
        time.sleep(0.3)
        with lock:
          alone.append((host, most[host]))
      elif host == "one.example.com":
        full.wait(10)
        time.sleep(0.3)  # for a fifth to show itself
      with lock:
        now.remove(host)
      return dict(act._result(todo), ok=True)

    told = self.run_all(["a@one.example.com:x"] * 3 + ["https://two.example.com/x"] * 2 + ["b@one.example.com:y"] * 4, fetch)
    self.assertEqual(len(told), 9)
    self.assertTrue(all(t["ok"] for t in told))
    self.assertEqual(sorted(alone), [("one.example.com", 1), ("two.example.com", 1)])
    self.assertEqual(most["one.example.com"], 4)

  def test_a_host_that_hangs(self):
    """All of its own start after a while, and no other host waits for it."""
    asked, go = [], threading.Event()

    def fetch(p, what, todo, job):
      asked.append((todo["host"], time.monotonic()))
      if todo["host"] == "one.example.com":
        go.wait(20)
      return dict(act._result(todo), ok=True)

    def told(answer):
      if answer["remotes"][0]["host"] == "two.example.com":
        others.append(go.is_set())

    others = []
    urls = ["a@one.example.com:x"] * 4 + ["a@two.example.com:x"] * 6
    real = act._result
    with mock.patch.object(act, "ALONE", 0.6), mock.patch.object(act, "_result", lambda todo, *a: dict(real(todo, *a), host=todo.get("host"))):
      def watch():
        until = time.monotonic() + 15
        while time.monotonic() < until and len(asked) < 10:
          time.sleep(0.02)
        go.set()

      threading.Thread(target=watch, daemon=True).start()
      with mock.patch.object(act, "_remote", fetch):
        for n, url in enumerate(urls):
          self.git(".", "init", "-q", "r%d" % n)
          self.git("r%d" % n, "remote", "add", "origin", url)
        act.fetch_all(self.rs(*["r%d" % n for n in range(len(urls))]), told, self.stop)
    one = [t for host, t in asked if host == "one.example.com"]
    self.assertEqual((len(one), others), (4, [False] * 6))
    self.assertGreater(one[1] - one[0], 0.5)
    self.assertLess(one[3] - one[0], 3)
    self.assertLess(max(t for host, t in asked if host == "two.example.com") - one[0], 0.55)

  def test_stop_drops_what_is_queued(self):
    def fetch(p, what, todo, job):
      self.stop.set()
      return dict(act._result(todo), ok=True)

    told = self.run_all(["a@example.com:x"] * 4, fetch)
    self.assertEqual([t["ok"] for t in told].count(True), 1)
    self.assertEqual({t["remotes"][0]["error"] for t in told if not t["ok"]}, {"stopped before it was asked"})

  def test_stop_between_remotes(self):
    self.app()
    self.git("app", "config", "remote.next.url", self.up())
    self.git("app", "config", "remote.next.fetch", "+refs/heads/*:refs/remotes/next/*")
    real, r = act._remote, self.scan()

    def fetch(*args):
      self.stop.set()
      return real(*args)

    with mock.patch.object(act, "_remote", fetch):
      got = act.fetch(r, self.stop)
    self.assertEqual([(x["ok"], x["error"]) for x in got["remotes"]], [(True, ""), (False, "stopped before it was asked")])
    self.assertFalse(got["ok"])

  def test_stopped_before_the_first(self):
    self.app()
    self.stop.set()
    before = self.refs()
    got = self.fetch()
    self.assertEqual((got["ok"], [(x["name"], x["error"]) for x in got["remotes"]]), (False, [("origin", "stopped before it was asked")]))
    self.assertEqual(self.refs(), before)
    told = []
    with mock.patch.object(act, "plan", side_effect=AssertionError("read")):  # nor is it read
      act.fetch_all(self.rs("app"), told.append, self.stop)
    self.assertEqual([x["error"] for x in told[0]["remotes"]], ["stopped before it was asked"])

  def test_one_that_breaks(self):
    self.app()
    told = []
    act.fetch_all(self.rs("app", "nowhere") + [dict(self.rs("app")[0], nested=True)], told.append, self.stop)
    self.assertEqual(sorted((os.path.basename(t["path"]), t["ok"], bool(t["left_out"])) for t in told),
                     [("app", False, True), ("app", True, False), ("nowhere", False, False)])

    def fetch(p, what, todo, job):
      if p.endswith("r1"):
        raise ValueError("https://me:hunter2@example.com/ is odd")
      return dict(act._result(todo), ok=True)

    told = self.run_all(["/srv/x"] * 3, fetch)
    self.assertEqual({os.path.basename(t["path"]): t["remotes"][0]["error"] for t in told}, {"r0": "", "r1": "ValueError: https://example.com/ is odd", "r2": ""})


# git as the scan may call it: the command, and where one can write too, what has to come next
READS = {"status": (), "ls-files": (), "log": (), "rev-list": (), "rev-parse": (), "for-each-ref": (), "show-ref": (), "config": ("--type=bool", "--get-all", "--list"),
         "hash-object": ("--stdin-paths",), "remote": ("get-url", None), "symbolic-ref": ("--quiet",), "worktree": ("list",),
         "version": (), "merge-base": (), "ls-tree": (), "diff": ("--no-ext-diff",), "diff-tree": (), "cat-file": ("--batch", "--batch-check", "--batch-check=%(objectname)")}


class OnlyHere(Case):
  def calls(self, path):
    """(the words of a call to repos.git or maybe, or to the two that lead to them in act.py, None for what is no plain string)."""
    with open(path, encoding="utf-8") as f:
      tree = ast.parse(f.read())
    lists = {n.targets[0].id: [getattr(x, "value", "?") for x in n.value.elts] for n in tree.body
             if isinstance(n, ast.Assign) and isinstance(n.value, ast.Tuple) and isinstance(n.targets[0], ast.Name)}
    for node in ast.walk(tree):
      if isinstance(node, ast.Call) and (getattr(node.func, "id", "") or getattr(node.func, "attr", "")) in ("git", "maybe", "_git", "_maybe"):
        words = [lists.get(getattr(a.value, "id", ""), ["?"]) if isinstance(a, ast.Starred) else [a.value if isinstance(a, ast.Constant) else "?"]
                 for a in node.args[1:]]
        yield node.lineno, sum(words, [])

  def test_only_act_reaches_a_network_and_only_it_and_clean_write(self):
    found = 0
    folder = os.path.dirname(lidless.__file__)
    for path in glob.glob(os.path.join(folder, "*.py")):
      for line, words in self.calls(path):
        if words == ["?"]:  # maybe hands its arguments on
          continue
        found += 1
        at = "%s:%d %s" % (os.path.basename(path), line, words)
        self.assertIn(words[0], READS, at)
        self.assertTrue(not READS[words[0]] or (words + [None])[1] in READS[words[0]] or words[0] == "config" and words[-1] == "--list", at)
      # git started any other way: the runner in repos.py and cli.py's question for the version
      with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
      starts = [[getattr(x, "value", "?") for x in (n.elts if isinstance(n, (ast.Tuple, ast.List)) else n.args)[:2]] for n in ast.walk(tree)
                if isinstance(n, (ast.Tuple, ast.List, ast.Call))]
      starts = [s for s in starts if s[:1] == ["git"] and len(s) > 1 and str(s[1]).startswith("-")]
      self.assertEqual(starts, {"repos.py": [["git", "-C"]], "act.py": [["git", "-C"]], "landed.py": [["git", "-C"]], "clean.py": [["git", "-C"]], "cli.py": [["git", "--version"]]}.get(os.path.basename(path), []))
      if os.path.basename(path) != "act.py":
        words = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        writes = {"fetch", "ls-remote", "push", "clone", "update-ref", "gc"}  # clean.py moves refs, and nothing else here
        self.assertLessEqual(words & writes, {"update-ref"} if os.path.basename(path) == "clean.py" else set(), path)
    self.assertGreater(found, 30)
