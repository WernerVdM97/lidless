"""Counting with what the remotes said: tags they have, branches they no longer have."""
import json
import os
import threading
import time
import unittest
from unittest import mock

from lidless import act, app, cli, config, github, landed, remotes, repos, views

from .fake import NOW, branch, repo, state
from .world import World, sh

X = "refs/remotes/origin/feature/x"


class Case(World):
  def setUp(self):
    super().setUp()
    p = mock.patch.dict(os.environ, XDG_CACHE_HOME=os.path.join(self.top, "cache"))
    p.start()
    self.addCleanup(p.stop)
    landed._mem.clear()
    act._over.clear()
    self.clone(url=None)
    self.up = os.path.join(self.top, "remotes", "app.git")

  def pushed(self, name="feature/x"):
    """A branch of one commit that was pushed. Gives the commit."""
    self.git("app", "checkout", "-q", "-b", name, "main")
    oid = self.commit("app", name.replace("/", "-"))
    self.git("app", "checkout", "-q", "main")
    self.publish("app", name)
    self.git("app", "branch", "-q", "-u", "origin/" + name, name)
    return oid

  def gone(self, name="feature/x"):
    sh(self.up, "git", "update-ref", "-d", "refs/heads/" + name)

  def scan(self, days=14):
    path = os.path.join(self.at, "app")
    r = repos.scan(repos.Found(path), (), remotes.known(days).get(path))
    self.assertEqual(r["error"], "")
    return r

  def fetch(self):
    got = act.fetch(self.scan(), threading.Event())
    self.assertTrue(got["ok"], got)
    remotes.keep(got)
    return got

  def branch(self, r, name="feature/x"):
    return next(b for b in r["branches"] if b["name"] == name)

  def onto(self, name, parent=""):
    """Somebody else's commit on a branch of the remote, or in its place on another parent. Gives it."""
    who = {k % x: "sam@example.invalid" for k in ("GIT_%s_NAME", "GIT_%s_EMAIL") for x in ("AUTHOR", "COMMITTER")}
    oid = sh(self.up, "git", "commit-tree", "-p", parent or name, "-m", "theirs", name + "^{tree}", **who)
    sh(self.up, "git", "update-ref", "refs/heads/" + name, oid)
    return oid

  def between(self, do):
    """A fetch, with this happening at the remote after the first time git asks it something."""
    real, asked = act._run, []

    def run(*args):
      out = real(*args)
      asked.append(1)
      if len(asked) == 1:
        do()
      return out

    with mock.patch.object(act, "_run", run):
      return self.fetch()


class Gone(Case):
  def test_a_branch_the_remote_lost_counts_again(self):
    self.pushed()
    self.gone()
    self.assertEqual(self.scan()["commit"], 0)
    self.fetch()
    r = self.scan()
    self.assertEqual((r["commit"], self.branch(r)["commit"], self.branch(r)["up"]), (1, 1, False))
    self.assertEqual(self.git("app", "rev-parse", X), self.git("app", "rev-parse", "feature/x"))  # it is left where it is
    self.assertNotIn("feature/x", r["origin"])
    self.assertEqual(self.branch(r)["astray"], "gone from origin")

  def test_a_branch_that_was_moved_back(self):
    old = self.git("app", "rev-parse", "main")
    self.pushed()
    got = self.fetch()
    x, = got["remotes"]
    # as when somebody moves it between the fetch and the question
    remotes.keep(dict(got, remotes=[dict(x, heads=dict(x["heads"], **{"feature/x": old}), off={X: [self.git("app", "rev-parse", X), old]})]))
    r = self.scan()
    self.assertEqual((r["commit"], self.branch(r)["commit"], self.branch(r)["up"]), (1, 1, True))
    self.assertEqual((r["origin"]["feature/x"], self.branch(r)["astray"]), (old, "moved on origin"))

  def test_a_push_after_it_counts(self):
    self.pushed()
    self.gone()
    self.fetch()
    self.git("app", "checkout", "-q", "feature/x")
    self.commit("app", "more")
    self.git("app", "checkout", "-q", "main")
    self.publish("app", "feature/x")
    r = self.scan()
    self.assertEqual((r["commit"], self.branch(r)["astray"]), (0, ""))

  def test_what_others_hold_stays_safe(self):
    self.pushed()
    self.publish("app", "feature/x:feature/y")
    self.gone()
    self.fetch()
    self.assertEqual(self.scan()["commit"], 0)

  def test_the_default_branch_through_its_symbolic_ref(self):
    self.git("app", "commit", "-q", "--allow-empty", "-m", "more")
    self.publish("app", "main")
    self.gone("main")
    self.fetch()
    r = self.scan()
    self.assertEqual((r["commit"], [n for n in ("main", "HEAD") if n in r["origin"]]), (1, []))
    self.assertEqual([b[0] for b in landed.bases(r)], ["origin/develop", "main"])

  def test_merged_only_into_what_is_gone(self):
    self.pushed()
    self.publish("app", "feature/x:develop")
    self.assertTrue(self.branch(self.scan())["clear"])
    self.gone("develop")
    self.fetch()
    r = self.scan()
    self.assertEqual((self.branch(r)["clear"], r["commit"]), (False, 0))  # origin/feature/x still has it

  def test_as_with_many_as_with_few(self):
    self.pushed()
    self.gone()
    for n in range(3):
      oid = self.git("app", "commit-tree", "-p", "main", "-m", str(n), "main^{tree}")
      self.git("app", "update-ref", "refs/remotes/origin/b%d" % n, oid)
      self.git("app", "branch", "b%d" % n, oid)
    self.fetch()
    with mock.patch.object(repos, "MANY", 100):
      few = self.scan()
    many = self.scan()
    self.assertEqual(("--remotes" in few["there"], "--remotes" in many["there"]), (True, False))
    for r in few, many:
      self.assertEqual((r["commit"], sorted(b["name"] for b in r["branches"] if b["commit"])), (4, ["b0", "b1", "b2", "feature/x"]))

  def test_a_detached_worktree_and_who_holds_it(self):
    oid = self.pushed()
    self.git("app", "worktree", "add", "-q", "--detach", "../tree", oid)
    self.git("app", "branch", "-D", "feature/x")
    t = next(t for t in self.scan()["trees"] if t["name"] == "tree")
    self.assertEqual((t["commit"], t["upon"]), (0, "origin/feature/x"))
    self.gone()
    self.fetch()
    t = next(t for t in self.scan()["trees"] if t["name"] == "tree")
    self.assertEqual((t["commit"], t["upon"]), (1, ""))

  def test_a_stash_on_it_is_asked_again(self):
    self.pushed()
    self.git("app", "checkout", "-q", "feature/x")
    self.write("app", "feature-x", "stashed\n")
    self.git("app", "stash", "-q")
    self.git("app", "checkout", "-q", "main")
    self.write("app", "feature-x", "stashed\n")
    self.git("app", "add", "-A")
    self.git("app", "commit", "-q", "-m", "squashed")
    self.publish("app", "main")
    self.gone()
    before = landed.look(self.scan())
    self.fetch()
    r = self.scan()
    after = landed.look(r)
    stash = r["stashes"][0]["oid"]
    self.assertIn(stash, before)
    self.assertNotIn(stash, after)  # its commit is on no remote any more, and in no trunk


class Moved(Case):
  """What happens at the remote while it is asked, and branches there that no refspec writes here."""

  def narrowed(self, *names):
    for name in names:
      self.pushed(name)
    self.git("app", "remote", "set-branches", "origin", "main")

  def test_a_push_to_the_trunk_meanwhile(self):
    self.commit("app", "mine")
    self.publish("app", "main")
    self.between(lambda: self.onto("main"))
    r = self.scan()
    self.assertEqual((r["commit"], self.branch(r, "main")["astray"]), (0, ""))
    self.assertEqual(r["origin"]["main"], sh(self.up, "git", "rev-parse", "main"))

  def test_one_that_no_refspec_writes_and_that_moved_on(self):
    self.narrowed("feature/x")
    now = {n: self.onto(n) for n in ("develop", "feature/x")}
    refs = self.git("app", "for-each-ref")
    self.fetch()
    r = self.scan()
    self.assertEqual((r["commit"], self.branch(r)["commit"], self.git("app", "for-each-ref")), (0, 0, refs))
    self.assertEqual({n: r["origin"][n] for n in now}, now)

  def test_one_that_was_written_anew(self):
    self.narrowed("feature/x")
    self.onto("feature/x", "main")
    self.fetch()
    r = self.scan()
    self.assertEqual((r["commit"], self.branch(r)["astray"]), (1, "moved on origin"))

  def test_a_prune_takes_no_more_for_it(self):
    self.narrowed("feature/x")
    self.git("app", "config", "fetch.prune", "true")
    self.onto("feature/x")
    x, = self.fetch()["remotes"]
    self.assertEqual((x["gone"], self.scan()["commit"]), ([], 0))
    self.git("app", "rev-parse", X)

  def test_a_commit_that_is_not_here_makes_nothing_safe(self):
    self.narrowed("feature/x")
    self.onto("feature/x")
    self.onto("develop")
    with mock.patch.object(act, "MOST", 0):
      self.fetch()
    r = self.scan()  # and it can be read
    self.assertEqual((r["commit"], "develop" in r["origin"], self.branch(r)["astray"]), (1, False, "moved on origin"))

  def test_so_many_at_a_time(self):
    names = "feature/a", "feature/b", "feature/c"
    self.narrowed(*names)
    for name in names:
      self.onto(name)
    left = []
    with mock.patch.object(act, "MOST", 2):
      for _ in range(2):
        self.fetch()
        left.append(self.scan()["commit"])
    self.assertEqual(left, [1, 0])

  def test_a_fetch_that_fails_after_the_question(self):
    self.fetch()
    with open(remotes.cache_path()) as f:
      was = f.read()
    real = act._run
    with mock.patch.object(act, "_run", lambda d, args, *rest: ("", "", "no") if "--refmap=" in args else real(d, args, *rest)):
      got = act.fetch(self.scan(), threading.Event())
    self.assertEqual((got["ok"], got["remotes"][0]["heads"], got["remotes"][0]["error"]), (False, None, "no"))
    remotes.keep(got)
    with open(remotes.cache_path()) as f:
      self.assertEqual(f.read(), was)

  def test_my_own_push_while_the_answer_comes(self):
    self.pushed()
    self.git("app", "checkout", "-q", "feature/x")
    self.commit("app", "more")
    self.git("app", "checkout", "-q", "-b", "feature/first")
    self.commit("app", "first")
    self.between(lambda: (self.publish("app", "feature/x"), self.publish("app", "feature/first")))
    r = self.scan()
    self.assertEqual((r["commit"], self.branch(r)["astray"], self.branch(r, "feature/first")["astray"]), (0, "", ""))

  def failed(self):
    real = act._run
    with mock.patch.object(act, "_run", lambda d, args, *rest: ("", "", "no") if "--refmap=" in args else real(d, args, *rest)):
      got = act.fetch(self.scan(), threading.Event())
    self.assertEqual((got["ok"], got["remotes"][0]["heads"]), (False, None))
    remotes.keep(got)

  def test_what_is_gone_counts_though_the_fetch_fails(self):
    self.pushed(), self.pushed("feature/y")
    self.fetch()
    before = remotes.seen(self.scan(), time.time())
    self.gone()
    self.onto("feature/y")  # nobody here knows that it only moved on
    self.failed()
    r = self.scan()
    self.assertEqual((r["commit"], self.branch(r)["astray"], self.branch(r, "feature/y")["astray"]), (1, "gone from origin", ""))
    self.assertEqual(remotes.seen(r, time.time()), before)
    os.remove(remotes.cache_path())  # and with no answer before it
    self.failed()
    r = self.scan()
    self.assertEqual((r["commit"], remotes.seen(r, time.time())), (1, {}))

  def test_one_forced_there_that_git_refuses_here(self):
    self.pushed()
    self.git("app", "config", "remote.origin.fetch", "refs/heads/*:refs/remotes/origin/*")
    self.onto("feature/x", "main")
    got = act.fetch(self.scan(), threading.Event())
    self.assertFalse(got["ok"])
    remotes.keep(got)
    r = self.scan()
    self.assertEqual((r["commit"], self.branch(r)["astray"]), (1, "moved on origin"))


class Guards(Case):
  def test_a_branch_whose_upstream_is_gone_is_not_new(self):
    self.git("app", "branch", "feature/x", "main")
    self.publish("app", "feature/x")
    self.git("app", "branch", "-q", "-u", "origin/feature/x", "feature/x")
    self.gone()
    self.fetch()
    self.assertFalse(self.branch(self.scan())["fresh"])

  def test_two_worktrees_on_what_is_gone_name_each_other(self):
    oid = self.pushed()
    for name in "ab":
      self.git("app", "worktree", "add", "-q", "--detach", "../" + name, oid)
    self.git("app", "branch", "-D", "feature/x")
    self.gone()
    self.fetch()
    self.assertEqual({t["name"]: t["twin"] for t in self.scan()["trees"] if t["name"] != "app"}, {"a": "b", "b": "a"})

  def test_answers_kept_at_the_same_time(self):
    got, real = self.fetch(), remotes._load

    def load(*args):
      out = real(*args)
      time.sleep(.05)  # for the others to read the same
      return out

    with mock.patch.object(remotes, "_load", load):
      threads = [threading.Thread(target=remotes.keep, args=(dict(got, path="/code/%d" % n),)) for n in range(3)]
      for t in threads:
        t.start()
      for t in threads:
        t.join()
    self.assertEqual(len(remotes.known(14)), 4)


class Tags(Case):
  def tagged(self, *args):
    """Two commits on a branch that is not pushed, the tag on the second one is."""
    self.git("app", "checkout", "-q", "-b", "feature/x")
    self.commit("app", "one")
    self.commit("app", "two")
    self.git("app", "checkout", "-q", "main")
    self.git("app", "tag", *args, "v1", "feature/x")
    sh(self.up, "git", "fetch", "-q", os.path.join(self.at, "app"), "refs/tags/v1:refs/tags/v1")

  def test_a_tag_the_remote_has_makes_all_below_it_safe(self):
    for args in ((), ("-f", "-a", "-m", "v1")):
      with self.subTest(args=args):
        if args:
          self.git("app", "tag", "-f", *args[1:], "v1", "feature/x")
          sh(self.up, "git", "fetch", "-q", os.path.join(self.at, "app"), "+refs/tags/v1:refs/tags/v1")
        else:
          self.tagged()
          self.assertEqual(self.scan()["commit"], 2)
        self.fetch()
        r = self.scan()
        self.assertEqual((r["commit"], r["tags"], self.branch(r)["commit"]), (0, [], 0))

  def test_a_commit_on_top_still_counts(self):
    self.tagged()
    self.fetch()
    self.git("app", "checkout", "-q", "feature/x")
    self.commit("app", "three")
    self.assertEqual(self.scan()["commit"], 1)

  def test_a_tag_that_is_not_here_costs_nothing(self):
    self.tagged()
    self.git("app", "tag", "-d", "v1")
    other = sh(self.up, "git", "commit-tree", "-m", "theirs", "main^{tree}", **{"GIT_AUTHOR_NAME": "a", "GIT_COMMITTER_NAME": "a", "GIT_AUTHOR_EMAIL": "a", "GIT_COMMITTER_EMAIL": "a"})
    sh(self.up, "git", "update-ref", "refs/tags/loose", other)
    self.git("app", "config", "remote.origin.tagOpt", "--no-tags")
    self.fetch()
    self.assertEqual(self.scan()["commit"], 0)


  def test_too_many_of_them_count_for_nothing(self):
    self.tagged()
    self.git("app", "tag", "v0", "feature/x~1")
    sh(self.up, "git", "fetch", "-q", os.path.join(self.at, "app"), "refs/tags/v0:refs/tags/v0")
    self.fetch()
    for most, commits in ((2, 0), (1, 2)):
      with mock.patch.object(repos, "TAGS", most):
        self.assertEqual(self.scan()["commit"], commits)

  def test_they_expire(self):
    self.tagged()
    self.fetch()
    now = time.time()
    with mock.patch.object(remotes.time, "time", lambda: now + 3 * 86400):
      self.assertEqual((self.scan(14)["commit"], self.scan(2)["commit"]), (0, 2))


class Kept(Case):
  """When an answer counts."""

  def setUp(self):
    super().setUp()
    self.pushed()
    self.gone()
    self.fetch()
    self.assertEqual(self.scan()["commit"], 1)

  def file(self):
    with open(remotes.cache_path()) as f:
      return json.load(f)

  def put(self, got):
    with open(remotes.cache_path(), "w") as f:
      f.write(got if isinstance(got, str) else json.dumps(got))

  def aged(self, seconds):
    """As if the answer had been given so long ago."""
    got = self.file()
    path, by = next(iter(got["repos"].items()))
    e = dict(by["origin"], at=time.time() - seconds)
    del e["seal"]
    got["repos"][path]["origin"] = dict(e, seal=remotes._seal(path, "origin", e))
    self.put(got)

  def test_what_is_gone_stays_gone(self):
    for days in (3, 400):
      self.aged(days * 86400)
      self.assertEqual((self.scan(14)["commit"], self.scan(2)["commit"]), (1, 1), days)
    # also when another repo is fetched, and then without what no longer counts
    e, path = self.file()["repos"], os.path.join(self.at, "app")
    remotes.keep({"path": "/code/b", "remotes": [dict(e[path]["origin"], name="origin", at=time.time())]})
    self.assertEqual((self.scan()["commit"], self.file()["repos"][path]["origin"]["heads"]), (1, {}))
    self.git("app", "update-ref", "-d", X)  # the ref here has moved
    self.git("app", "update-ref", X, "main")
    self.assertEqual(self.branch(self.scan())["astray"], "")

  def test_not_from_the_future(self):
    self.aged(-3600)
    self.assertEqual(self.scan()["commit"], 0)

  def test_not_for_another_address(self):
    self.git("app", "config", "remote.origin.url", self.up + "/")
    self.assertEqual(self.scan()["commit"], 0)

  def test_only_you_may_read_it(self):
    self.assertEqual(os.stat(remotes.cache_path()).st_mode & 0o777, 0o600)
    self.assertNotIn(self.up, json.dumps(self.file()))

  def test_damaged_entries_are_dropped(self):
    whole = self.file()
    path, = whole["repos"]
    for change in ({"at": 0}, {"tags": {"v1": self.git("app", "rev-parse", "feature/x")}}, {"off": {}}, {"off": 3}, {"heads": None}, {"sign": 1}):
      got = json.loads(json.dumps(whole))
      got["repos"][path]["origin"].update(change)
      self.put(got)
      self.assertEqual(remotes.known(14), {}, change)
    for text in ("", "[]", '{"shape": 1}', '{"shape": 1, "repos": {"/x": 3}}', "[" * 100000):
      self.put(text)
      self.assertEqual((remotes.known(14), self.scan()["commit"]), ({}, 0), text[:20])

  def test_without_one_every_count_is_as_it_was(self):
    os.remove(remotes.cache_path())
    self.assertEqual(self.scan()["there"], ["--remotes"])

  def test_a_failed_fetch_keeps_the_answer_before(self):
    was = self.file()
    os.rename(self.up, self.up + ".away")
    got = act.fetch(self.scan(), threading.Event())
    self.assertFalse(got["ok"])
    remotes.keep(got)
    self.assertEqual(self.file(), was)

  def test_the_wall_and_check_agree(self):
    conf = config.Settings()
    self.assertEqual([r["commit"] for r in cli.look([self.at], conf, False)], [1])
    a = app.App([self.at], conf, "nerd", False)
    a.run_id = 1
    with mock.patch.object(app.App, "_prove"):
      a._work(1, False)
    a.pump()
    self.assertEqual([r["commit"] for r in a.s.repos], [1])

  def test_when_git_cannot_say_nothing_is_safe_by_it(self):
    real = repos.git

    def git(d, *args, **k):
      if "--ignore-missing" in args:
        raise repos.GitError("no")
      return real(d, *args, **k)

    with mock.patch.object(repos, "git", git):
      self.assertEqual(self.scan()["commit"], 1)

  def test_seen(self):
    r, now = self.scan(), time.time()
    self.assertEqual(remotes.seen(r, now), {n: self.git("app", "rev-parse", "main") for n in ("main", "develop")})
    self.assertEqual((remotes.seen(r, now + 90000), remotes.seen(r, now - 3600)), ({}, {}))
    self.git("app", "config", "remote.origin.url", "/nowhere")
    self.assertEqual(remotes.seen(r, now), {})


class Off(unittest.TestCase):
  def off(self, refs, heads, specs=("+refs/heads/*:refs/remotes/origin/*",), names=("origin",)):
    return act._off(refs, {"name": "origin", "refspecs": list(specs)}, names, heads)

  def test_only_what_differs(self):
    refs = {"refs/remotes/origin/a": "1", "refs/remotes/origin/b": "2", "refs/remotes/origin/c": "3", "refs/remotes/else/d": "4"}
    self.assertEqual(self.off(refs, {"a": "1", "b": "9"}), {"refs/remotes/origin/b": ["2", "9"], "refs/remotes/origin/c": ["3", ""]})

  def test_what_is_no_branch_there_was_not_asked_about(self):
    refs = {"refs/remotes/origin/pr/7": "1"}
    self.assertEqual(self.off(refs, {}, ("+refs/heads/*:refs/remotes/origin/*", "+refs/pull/*/head:refs/remotes/origin/pr/*")[::-1]), {})

  def test_renamed_by_the_refspec(self):
    refs = {"refs/remotes/up/x-a": "1"}
    self.assertEqual(self.off(refs, {"x/a": "1"}, ("+refs/heads/x/*:refs/remotes/up/x-*",)), {})

  def test_its_head_is_no_branch(self):
    self.assertEqual(self.off({"refs/remotes/origin/tip": "1"}, {}, ("+HEAD:refs/remotes/origin/tip",)), {})

  def test_a_remote_whose_name_starts_with_this_one(self):
    self.assertEqual(self.off({"refs/remotes/origin/two/a": "1"}, {}, ("+refs/heads/main:refs/remotes/origin/main",), ("origin", "origin/two")), {})


class Words(unittest.TestCase):
  def test_the_footer_says_it(self):
    for w in (148, 50):
      s = state([repo("a", [branch("feature/x", commit=1, up=False, astray="gone from origin")])])
      s.select(("brick", "/code/a", "branch", "feature/x"))
      said = "\n".join(views.draw(s, w, 39).text())
      self.assertIn("gone from origin", said)
      self.assertNotIn("no upstream", said)

  def test_another_name_there_is_said(self):
    off = {"refs/remotes/origin/feature/x": ("origin", "", False), "refs/remotes/up/feature/x": ("up", "", True)}
    for ref, local, words in (("refs/remotes/origin/feature/x", "feature/x", "gone from origin"), ("refs/remotes/origin/feature/x", "mine", "feature/x gone from origin"),
                              ("refs/remotes/up/feature/x", "feature/x", "moved on up"), ("", "x", "")):
      self.assertEqual(repos._astray(ref, off, local), words)

  def test_only_what_to_do_has_a_loud_colour(self):
    s = state([repo("a", [branch("feature/x", commit=1, up=False, astray="gone from origin")])])
    s.select(("brick", "/code/a", "branch", "feature/x"))
    rows = views.draw(s, 148, 39).rows
    top = next(y for y, row in enumerate(rows) if "\u256d\u2500 feature/x " in "".join(cell[0] for cell in row))
    text = "".join(cell[0] for cell in rows[top + 1])
    self.assertIn("1 on no remote  gone from origin", text)
    colours = lambda y: {cell[1] for cell in rows[y] if cell[0].strip()}
    self.assertEqual((rows[top][4][1], rows[top + 1][text.index("1 on")][1], rows[top + 1][text.index("gone")][1]), ("fg", "red", "fg_mute"))
    self.assertFalse(any("orange" in colours(y) for y in range(top, len(rows))))

  def test_never_for_a_first_try_that_failed(self):
    s = state([repo("a", fetched=None)])
    self.assertIn("fetched never", "\n".join(views.draw(s, 148, 39).text()))


class First(Case):
  def test_a_failed_first_try_is_never(self):
    self.git(".", "init", "-q", "new")
    self.git("new", "remote", "add", "origin", self.up + ".nowhere")
    found = repos.Found(os.path.join(self.at, "new"))
    self.assertFalse(act.fetch(repos.scan(found), threading.Event())["ok"])
    self.assertIsNone(repos.scan(found)["fetched"])


if __name__ == "__main__":
  unittest.main()
