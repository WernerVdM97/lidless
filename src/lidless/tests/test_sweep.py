"""The page that clears: what clean.py tells it, what may be ticked, what is handed over and the way back. Git runs only in throwaway repos."""
import base64
import io
import itertools
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from lidless import app, canvas, clean, config, deck, github, landed, palette, popup, repos, sweep, views
from lidless.app import HELD, TWICE, UNREAD, App
from lidless.glyphs import SPIN, TIERS, spinner
from lidless.views import LOOKING, ago

from . import ROOT, clone, test_app
from .clone import Case, TreeCase
from .fake import NOW, branch, repo, stash, tree
from .test_app import Later


class Dropped(Case):
  """The files a branch added and dropped again."""

  def file(self, name, text, *rm):
    c = self.c
    with open(os.path.join(c.d, name), "w") as f:
      f.write(text)
    c.g("add", name)
    c.g("commit", "-qm", "add " + name)

  def drop(self, name):
    self.c.g("rm", "-q", name)
    self.c.g("commit", "-qm", "drop " + name)

  def ask(self, name="side"):
    return clean.dropped(self.c.d, self.c.branch(name))

  def test_only_what_no_trunk_ever_had(self):
    c = self.c
    c.g("checkout", "-qb", "side", "main")
    self.file("notes [1].txt", "mine\n")
    self.drop("notes [1].txt")
    self.file("shared", "both\n")
    self.drop("shared")
    self.file("old name", "moved\n")
    c.g("mv", "old name", "new name")
    c.g("commit", "-qm", "rename")
    self.file("same path", "of the branch\n")
    self.drop("same path")
    self.file("back", "again\n")
    self.drop("back")
    self.file("back", "again\n")
    c.g("checkout", "-q", "main")
    self.file("shared", "both\n")
    self.drop("shared")
    self.file("same path", "another one\n")
    c.g("checkout", "-q", "side", "--", "new name", "back")
    c.g("commit", "-qm", "squash")
    c.fetch("main")
    self.assertEqual(self.ask(), ["notes [1].txt", "same path"])
    self.assertEqual(self.ask("topic"), [])
    self.assertEqual(clean.dropped(c.d, c.stash(1)), [])

  def test_one_that_a_merge_dropped(self):
    c = self.c
    c.g("checkout", "-qb", "side", "main")
    self.file("try.py", "x\n")
    c.g("checkout", "-q", "main")
    self.file("other", "y\n")
    c.g("checkout", "-q", "side")
    c.g("merge", "-q", "--no-commit", "main")
    c.g("rm", "-qf", "try.py")
    c.g("commit", "-qm", "merge")
    c.fetch("main")
    self.assertEqual(self.ask(), ["try.py"])

  def test_the_settings_of_the_user_change_nothing(self):
    c = self.c
    c.g("checkout", "-qb", "side", "main")
    self.file("merged away", "x\n")
    c.g("checkout", "-q", "main")
    self.file("other", "y\n")
    c.g("checkout", "-q", "side")
    c.g("merge", "-q", "--no-commit", "main")
    c.g("rm", "-qf", "merged away")
    c.g("commit", "-qm", "merge")
    self.file("plain", "z\n")
    self.drop("plain")
    c.g("update-index", "--add", "--cacheinfo", "160000,%s,module" % c.rev("main"))
    c.g("commit", "-qm", "a module")
    c.g("rm", "-q", "--cached", "module")
    c.g("commit", "-qm", "without it")
    c.g("checkout", "-q", "--orphan", "lone")
    c.g("rm", "-rqf", ".")
    self.file("rooted", "r\n")
    c.g("rm", "-q", "rooted")
    c.g("commit", "-q", "--allow-empty", "-m", "drop")
    c.g("checkout", "-qb", "accent", "main")
    self.file("e\u0301t\u00e9", "both\n")
    self.drop("e\u0301t\u00e9")
    c.g("checkout", "-q", "main")
    self.file("between", "or they would be the very same commits\n")
    self.file("e\u0301t\u00e9", "both\n")
    self.drop("e\u0301t\u00e9")
    c.fetch("main")
    want = {"side": ["merged away", "module", "plain"], "lone": ["rooted"], "accent": []}
    for key, values in SETTINGS:
      for value in values:
        with self.subTest(key, value=value):
          c.g("config", key, value)
          try:
            self.assertEqual({name: self.ask(name) for name in want}, want)
          finally:
            c.g("config", "--unset", key)
    for name in ("LITERAL", "GLOB", "NOGLOB", "ICASE"):
      with self.subTest(name), mock.patch.dict(os.environ, {"GIT_%s_PATHSPECS" % name: "1"}):
        self.assertEqual({name: self.ask(name) for name in want}, want)

  def test_without_a_trunk_it_cannot_be_told(self):
    item = self.c.branch("topic")
    for ref in self.c.refs("refs/remotes"):
      self.c.g("update-ref", "--no-deref", "-d", ref)
    with self.assertRaisesRegex(repos.GitError, "no trunk"):
      clean.dropped(self.c.d, item)

  def test_what_cannot_be_read_is_an_error(self):
    item = self.c.branch("topic")
    with self.assertRaises(repos.GitError):
      clean.dropped("/nowhere", item)
    with self.assertRaises(repos.GitError):
      clean.dropped(self.c.d, dict(item, oid="1" * 40))


SETTINGS = (("log.showRoot", ("false",)), ("log.diffMerges", ("off", "first-parent", "combined", "dense-combined", "remerge")), ("log.follow", ("true",)),
            ("log.decorate", ("full",)), ("log.date", ("relative",)), ("log.abbrevCommit", ("true",)), ("diff.orderFile", ("/nowhere",)), ("diff.relative", ("true",)),
            ("diff.ignoreSubmodules", ("all",)), ("diff.renames", ("copies",)), ("diff.noprefix", ("true",)), ("core.abbrev", ("5",)), ("core.quotePath", ("true", "false")),
            ("core.precomposeUnicode", ("true", "false")), ("color.ui", ("always",)), ("format.pretty", ("oneline",)))


class Told(Case):
  """The rest that clean.py says to the page."""

  def test_a_repo_where_nothing_may_go(self):
    c, now = self.c, time.time()
    self.assertEqual(clean.barred(c.d, now), "")
    self.assertIn(clean.FETCH_FIRST, clean.barred(c.d, now + 2 * 86400))
    self.assertIn("no git repo", clean.barred("/nowhere", now))
    c.g("remote", "remove", "origin")
    self.assertIn("no remote", clean.barred(c.d, now))

  def test_a_stash_in_the_trash_has_its_message(self):
    self.goes(self.c.stash(1))
    self.assertEqual([e["message"] for e in clean.trash(self.c.d)], ["On main: landed"])

  def test_a_branch_that_was_reset_to_the_trunk(self):
    c = self.c
    c.g("checkout", "-qb", "side", "main")
    c.commit(90)
    c.g("reset", "-q", "--hard", "origin/main")
    c.g("checkout", "-q", "main")
    got = {i["name"]: i["why"] for i in clean.candidates([repos.scan(repos.Found(c.d))])}
    self.assertEqual(got.get("side"), "nothing of its own, stands on origin/main")

  def test_a_reset_is_told_by_where_the_branch_is(self):
    c = self.c
    c.g("checkout", "-qb", "side", "main")
    c.commit(90)
    c.g("reset", "-q", "--hard", "origin/main")
    r = repos.scan(repos.Found(c.d))
    self.assertTrue(clean._reset(r, {"name": "side", "oid": c.rev("side")}, "origin/main"))
    self.assertFalse(clean._reset(r, {"name": "side", "oid": c.rev("main~1")}, "origin/main"))  # moved without a word in the reflog

  def test_how_many_commits_only_the_reflog_held(self):
    c = self.c
    c.g("checkout", "-qb", "side", "main")
    for n in (90, 91, 92):
      c.commit(n)
    c.g("reset", "-q", "--hard", "origin/main")
    c.g("checkout", "-q", "main")
    self.goes(c.branch("topic"))
    self.goes(c.branch("side"))
    self.goes(c.stash(1))
    count = lambda: {e["name"]: e["loose"] for e in clean.trash(c.d) if e["kind"] == "branch"}
    self.assertEqual(count(), {"topic": 1, "side": 3})  # of side one ref holds all three
    entries, before = [e for e in clean.trash(c.d) if e["name"] == "side"], c.held()
    c.g("tag", "keep", entries[0]["refs"][1][1] + "~1")
    self.assertEqual(count()["side"], 1)
    c.g("tag", "-d", "keep")
    self.assertTrue(clean.empty(c.d, entries, time.time() + 40 * clone.DAY)[0]["done"])
    self.assertEqual(len(before - c.held()), 3)
    with mock.patch.object(landed, "_git", side_effect=repos.GitError("odd")):
      self.assertEqual(count(), {"topic": None})

  def test_when_the_rest_has_to_wait(self):
    say = lambda why, done=False: clean.halts({"item": {}, "done": done, "why": why, "undo": ""})
    self.assertTrue(say(clean._SWAPPED + "was put back on top"))
    self.assertTrue(say(clean._UNSURE + "odd"))
    self.assertFalse(say("it is gone already"))


A, B, C, D = ("%d" % n * 40 for n in range(1, 5))


def gone(name, oid=A, age=60, kind="branch", folder="20270115-080000", message="", loose=0):
  return {"loose": loose, "repo": "/code/a", "folder": folder, "kind": kind, "name": name, "oid": oid, "at": NOW - age, "age": age, "message": message,
          "refs": [["refs/lidless/trash/%s/%s/%s" % (folder, kind, name), oid]]}


NOTHING = {"why": "", "quiet": False, "goes": [], "alone": False, "dropped": [], "reflog": 0}


class Fake(test_app.Case):
  """The dashboard with the threads of the test and a clean.py that writes down what it was handed."""

  def setUp(self):
    super().setUp()
    self.later, self.scans, self.handed = Later(), [], []
    self.weak, self.weaker, self.barred, self.no, self.files, self.trash = set(), set(), {}, {}, {}, {}
    self.result, self.disk = {}, {}  # disk: {path of a worktree: what differs from one with nothing to say}
    self.sizes, self.inner = {}, []  # {ignored name: (bytes, whole)}, the repos below them
    look = lambda folder, names, seconds: ({n: self.sizes.get(n, (0, True)) for n in names}, list(self.inner))
    do = lambda what: lambda path, items, *now: self.do(what, path, items)
    for p in [mock.patch("lidless.app.threading", self.later), mock.patch("lidless.repos.each", lambda fn, items, n=1: [(i, fn(i)) for i in items])] + [
        mock.patch.object(clean, name, fn) for name, fn in (
          ("candidates", self.candidates), ("barred", lambda path, now: self.barred.get(path, "")), ("trash", lambda path: list(self.trash.get(path, []))),
          ("look", look), ("check", lambda path, item, now, near=(): (self.no.get(item["name"], ""), item["name"] not in self.weak | self.weaker)), ("dropped", lambda path, item: self.drop(item["name"])),
          ("worktree", lambda item, main, near=(): dict(NOTHING, **self.disk.get(item["path"], {}))),
          ("remove", do("remove")), ("empty", do("empty")), ("restore", lambda path, e: self.do("restore", path, [e])[0]))]:
      p.start()
      self.addCleanup(p.stop)
    self.app.start = lambda fresh=False: self.scans.append(fresh)

  def candidates(self, rs):
    return [clean._item(r, b, "merged into origin/main", b["name"] not in self.weak) for r in rs for b in r["branches"] + r["stashes"] if (b["clear"] or b["kind"] == "stash") and b["oid"] and not b["tree"]]

  def drop(self, name):
    if name in self.files and self.files[name] is None:
      raise repos.GitError("odd")
    return self.files.get(name, [])

  def do(self, what, path, items):
    self.handed += [(what, path, i["kind"], i["name"], i["oid"]) for i in items]
    return [dict({"item": i, "done": True, "why": "", "undo": "x" if what == "remove" else ""}, **self.result.get(i["name"], {})) for i in items]

  def run_it(self, name):
    self.later.waiting.pop(name)()
    self.app.pump()

  def open(self, *rs, via="ctrl-x"):
    self.load(*(rs or (repo("a", [branch(n, clear=True, oid=o) for n, o in (("x", A), ("y", B), ("z", C))]),)))
    self.key(via)
    return self.look()

  def look(self):
    self.app.draw(100, 36)
    if "_looking" in self.later.waiting:
      self.run_it("_looking")
    return self.said()

  def said(self, w=100, h=36):
    return " ".join("\n".join(self.app.draw(w, h).text()).replace("\u2503", " ").split())

  def click(self, *act):
    x, y = self.where(*act)
    self.app._turned = None
    return self.app.handle(("click", x, y))

  def ask(self):
    self.key("enter")
    self.run_it("_judge")
    return self.said()

  def yes(self):
    self.app.draw(100, 36)
    self.app._early = -HELD
    self.app.boxed -= UNREAD
    self.app.handle(("key", "y"))

  def clear(self):
    self.ask()
    self.yes()
    self.run_it("_cleaning")
    return self.said()

  def names(self):
    return sorted(k[2] for k in self.s.page.ticks)


class Opening(Fake):
  def test_the_wall_has_all_a_repo_its_own(self):
    rs = lambda: (repo("a", [branch("x", clear=True, oid=A)]), repo("b", [branch("y", clear=True, oid=B)]))
    said = self.open(*rs())
    self.assertIn("a [ ]", said)
    self.assertIn("b [ ]", said)
    self.key("esc")
    self.assertEqual((self.s.view, self.s.page), ("wall", None))
    self.key("b", "ctrl-x")
    said = self.look()
    self.assertIn("to clear in b", said)
    self.assertNotIn(" x ", said)
    self.key("esc")
    self.assertEqual((self.s.view, self.s.open), ("tree", "/code/b"))
    self.key("esc")
    self.click("clear")
    self.assertEqual((self.s.view, self.s.page.only), ("clean", ""))

  def test_the_help_lies_over_it(self):
    self.open()
    self.key("space", "?", "x")
    self.assertEqual((self.s.view, self.names()), ("clean", ["x"]))

  def test_no_git_on_the_thread_that_draws(self):
    with mock.patch("subprocess.Popen", side_effect=AssertionError), mock.patch("subprocess.run", side_effect=AssertionError):
      self.load(repo("a", [branch("x", clear=True, oid=A)]))
      self.key("ctrl-x")
      self.assertIn("looking at what can go", self.said())
      self.assertEqual(list(self.later.waiting), ["_looking"])

  def test_a_line_says_what_it_is(self):
    self.weak = {"y"}
    r = repo("a", [branch("x", clear=True, oid=A), branch("y", clear=True, oid=B)], stashes=1)
    r["stashes"][0].update(oid=C, subject="On main: half an idea")
    said = self.open(r)
    self.assertIn("On main: half an idea", said)
    self.assertIn("weaker: merged into origin/main", said)
    self.assertEqual(self.names(), [])
    c = self.app.draw(100, 36)
    hue = lambda words: next(row[line.index(words)][1] for line, row in zip(c.text(), c.rows) if words in line)
    self.assertNotEqual(hue("weaker: "), hue(" merged into origin/main") or hue("merged into origin/main"))

  def test_nothing_to_clear(self):
    self.assertIn("nothing here can go", self.open(repo("a", [branch("x", commit=1)])))
    self.key("space", "a", "u", "down")
    self.key("enter")
    self.assertIsNone(self.s.box)
    self.assertIn("nothing is ticked", self.said())


class Ticks(Fake):
  def test_space_a_click_and_the_button(self):
    self.open()
    self.key("space", "down", "space")
    self.assertEqual(self.names(), ["x", "y"])
    self.click("item", "/code/a", "branch", "z")
    self.click("item", "/code/a", "branch", "x")
    self.assertEqual(self.names(), ["y", "z"])
    self.click("tick")
    self.assertEqual(self.names(), ["x", "y", "z"])

  def test_all_is_never_the_weaker_ones(self):
    self.weak = {"y"}
    self.open()
    self.key("a")
    self.assertEqual(self.names(), ["x", "z"])
    self.key("down", "space", "a")
    self.assertEqual(self.names(), [])
    self.click("tick-all")
    self.assertEqual(self.names(), ["x", "z"])

  def test_all_with_one_ticked_already(self):
    self.weak = {"y"}
    for first, all_ in (("x", lambda: self.key("a")), ("y", lambda: self.key("a")), ("z", lambda: self.click("tick-all"))):
      with self.subTest(first):
        self.open()
        self.click("item", "/code/a", "branch", first)
        all_()
        self.assertEqual(self.names(), sorted({"x", "z", first}))
        self.key("esc")

  def test_it_belongs_to_the_item(self):
    self.open()
    self.key("a")
    self.load(repo("a", [branch("new", clear=True, oid=D), branch("z", clear=True, oid=C), branch("y", clear=True, oid=D), branch("renamed", clear=True, oid=A)]))
    self.look()
    self.assertEqual(self.names(), ["z"])

  def test_a_stash_keeps_it_when_its_number_changes(self):
    def one(*each):
      r = repo("a")
      r["stashes"] = [dict(stash(i, m), oid=o) for i, (m, o) in enumerate(each)]
      return r
    self.open(one(("one", A), ("two", B)))
    self.click("item", "/code/a", "stash", "", B)
    self.load(one(("new", C), ("two", B)))
    self.look()
    self.assertEqual([line["item"]["name"] for line in self.s.page.chosen()], ["stash@{1}"])
    self.load(one(("two", B), ("one", A)))
    self.look()
    line, = self.s.page.chosen()
    self.assertEqual((line["item"]["name"], line["item"]["oid"]), ("stash@{0}", B))

  def test_a_stash_with_one_commit_and_another_message_is_another(self):
    def one(words):
      r = repo("a", stashes=1)
      r["stashes"][0].update(oid=A, subject=words)
      return r
    self.open(one("one"))
    self.key("space")
    self.load(one("one"))
    self.look()
    self.assertEqual(len(self.s.page.ticks), 1)
    self.load(one("two"))
    self.look()
    self.assertEqual(self.s.page.ticks, {})

  def test_a_commit_that_moved_is_no_longer_the_line(self):
    self.open()
    self.assertIn("merged into origin/main", self.said().partition("looking for files")[0][-60:])
    self.load(repo("a", [branch("x", clear=True, oid=D)]))  # the lines are still those from before
    self.key("space")
    self.assertEqual(self.names(), [])
    self.assertNotIn("looking for files", self.said())

  def test_a_proof_that_got_weaker_drops_it(self):
    self.open()
    self.key("a")
    self.weak = {"x"}
    self.load(repo("a", [branch("x", clear=True, oid=A), branch("y", clear=True, oid=B)]))
    self.look()
    self.assertEqual(self.names(), ["y"])

  def test_a_click_on_an_older_frame(self):
    self.open()
    x, y = self.where("item", "/code/a", "branch", "y")
    first = self.where("item", "/code/a", "branch", "x")
    self.load_quietly(repo("a", [branch("z", clear=True, oid=C), branch("x", clear=True, oid=D), branch("y", clear=True, oid=B)]))
    self.app.handle(("click", x, y))
    self.assertEqual([k[2:] for k in self.s.page.ticks], [("y", B)])
    self.app.handle(("click",) + first)  # that commit is gone
    self.assertEqual([k[2:] for k in self.s.page.ticks], [("y", B)])

  def load_quietly(self, r):
    """A scan and the look after it, with no frame in between."""
    self.send("found", [(r["path"], r["name"])])
    self.send("scanned", r)
    self.send("done")
    self.app._look()
    self.run_it("_looking")

  def test_a_click_meant_for_another_page(self):
    self.load(repo("a", [branch("x", clear=True, oid=A)]))
    self.key("a", "ctrl-x")
    self.look()
    x, y = self.where("item")
    for k in ("esc", "esc", "ctrl-x"):  # by way of the wall, all before the next frame
      self.app.handle(("key", k))
    self.assertEqual((self.s.view, self.s.open, self.s.page.only), ("clean", "/code/a", ""))
    self.app._look()
    self.run_it("_looking")
    self.app.handle(("click", x, y))
    self.assertEqual(self.names(), [])

  def test_a_repo_that_vanishes(self):
    self.open(repo("a", [branch("x", clear=True, oid=A)]), repo("b", [branch("y", clear=True, oid=B)]))
    self.key("a")
    self.load(repo("b", [branch("y", clear=True, oid=B)]))
    self.look()
    self.assertEqual(self.names(), ["y"])
    self.key("esc", "b", "ctrl-x", "?")
    self.load(repo("a", [branch("x", clear=True, oid=A)]))
    self.key("x")
    self.assertEqual((self.s.view, self.s.page), ("wall", None))

  def test_no_repo_is_left(self):
    self.open()
    self.send("found", [])
    self.send("done")
    self.assertEqual((self.s.view, self.s.page), ("wall", None))  # where the loop ends

  def test_a_look_that_is_out_of_date_drops_no_tick(self):
    self.open()
    self.key("a")
    self.s.page.due.add("/code/a")
    self.app.draw(100, 36)
    early = self.later.waiting.pop("_looking")
    self.load(repo("a", [branch("x", clear=True, oid=A)]))
    with mock.patch.object(clean, "candidates", lambda rs: []):
      early()
    self.app.pump()
    self.look()
    self.assertEqual(self.names(), ["x"])

  def test_the_help_asks_nothing_for_a_line_that_went(self):
    self.open()
    self.key("?")
    self.app.files.since -= 1
    self.s.page.found.clear()
    self.s.page.lay(self.s.repos)
    self.app.draw(100, 36)
    self.assertNotIn("_ask_files", self.later.waiting)

  def test_where_nothing_may_go(self):
    self.barred = {"/code/a": "no fetch of the last 24 hours saw it: fetch first (git fetch origin)"}
    said = self.open()
    self.assertIn("fetch first, ctrl-f", said)
    self.assertNotIn("[ ]", said)
    self.key("space", "a")
    self.assertEqual(self.names(), [])
    self.click("fetch-all")
    self.assertIn("Fetch all", self.said())

  def test_the_footer_names_what_it_dropped(self):
    self.files = {"x": ["notes.txt", "try.py"], "y": None}
    said = self.open()
    self.assertIn("looking for files it dropped", said)
    for key, words in (("home", "dropped notes.txt, try.py"), ("down", "dropped cannot be told"), ("down", "dropped nothing")):
      self.key(key)
      self.app.files.since -= 1
      self.app.draw(100, 36)
      self.run_it("_ask_files")
      self.assertIn(words, self.said())


  def test_files_are_looked_for_again_after_a_scan(self):
    self.files = {"x": ["notes.txt"]}
    self.open()
    self.app.files.since -= 1
    self.app.draw(100, 36)
    late = self.later.waiting.pop("_ask_files")
    self.load(repo("a", [branch("x", clear=True, oid=A)]))
    self.look()
    late()  # of the scan before
    self.app.pump()
    self.assertIn("looking for files it dropped", self.said())
    self.app.files.since -= 1
    self.app.draw(100, 36)
    self.run_it("_ask_files")
    self.assertIn("dropped notes.txt", self.said())
    self.load(repo("a", [branch("x", clear=True, oid=A)]))
    self.assertIn("looking for files it dropped", self.look())


class Asking(Fake):
  def test_the_question(self):
    self.weak, self.files = {"y"}, {"x": ["f%d" % n for n in range(10)]}
    r = repo("a", [branch("x", clear=True, oid=A), branch("y", clear=True, oid=B)], stashes=1)
    r["stashes"][0].update(oid=C)
    self.open(r, repo("b", [branch("z", clear=True, oid=D)]))
    self.key("a")
    self.click("item", "/code/a", "branch", "y")
    said = self.ask()
    for words in ("Remove 3 branches and 1 stash in 2 repos?", "WEAKER PROOF a: y", "DROPPED never in a trunk a: x f0, f1", "f7 and 2 more", "THE REST a: stash WIP; b: z"):
      self.assertIn(words, said)
    self.assertEqual(self.handed, [])

  def test_the_kind_of_proof_the_check_found(self):
    self.weaker = {"x"}
    self.open()
    self.assertNotIn("weaker", self.said())
    self.key("a")
    self.assertIn("WEAKER PROOF x", self.ask())
    with mock.patch.object(clean, "remove", side_effect=lambda path, items, now: self.do("remove", path, items)) as remove:
      self.yes()
      self.run_it("_cleaning")
    self.assertEqual([(c[0][1][0]["name"], c[0][1][0]["exact"]) for c in remove.call_args_list], [("x", False), ("y", True), ("z", True)])

  def test_a_y_that_is_swallowed_says_so(self):
    words, clock = "let go of y first", [100.0]
    with mock.patch("lidless.app.time.monotonic", lambda: clock[0]):
      self.open()
      for ask, ready in ((lambda: self.key("a", "enter"), lambda: self.run_it("_judge")),
                         (lambda: self.key("ctrl-f"), lambda: self.app._show(popup.Ask("fetch all", "Fetch?", [], lambda: None)))):
        clock[0] += 9
        ask()
        self.assertNotIn(words, self.said())
        self.app.handle(("key", "y"))
        self.assertIn(words, self.said())
        ready()
        self.assertIn(words, self.said())
        clock[0] += HELD - .1
        self.app.handle(("key", "y"))
        self.assertIn(words, self.said())
        self.assertLessEqual(self.app.patience(), HELD)  # it goes by itself
        clock[0] += HELD + .1
        self.assertNotIn(words, self.said())
        self.app.handle(("key", "n"))

  def test_the_box_stays_where_it_opened(self):
    self.files = {"x": ["f%d" % n for n in range(10)], "y": None}
    self.weaker = {"z"}
    for stay in ({}, {"y": "it has moved since"}, {n: "it has moved since" for n in "xyz"}):
      self.no = stay
      self.open()
      self.key("a", "enter")
      self.said()
      one = self.s.box
      self.run_it("_judge")
      self.said()
      two = self.s.box
      self.assertIsNot(two, one)
      self.assertIs(two.after, one)
      hits = {(y, x0, x1) for y, x0, x1, a in self.app.frame.hits if a in (("no",), ("close",))}
      self.assertTrue(hits, stay)
      if isinstance(two, popup.Ask):
        self.assertEqual((two.box, two.tiles["no"], two.tiles["yes"]), (one.box, one.tiles["no"], one.waiting), stay)
      else:
        self.assertEqual({y for y, *_ in hits}, set(range(one.tiles["no"][1], one.tiles["no"][3])), stay)
      self.key("n", "esc")

  def test_judged_for_the_page_it_was_asked_on(self):
    self.no = {"x": "it has moved since"}
    self.open()
    self.key("a", "enter")
    late = self.later.waiting.pop("_judge")
    self.key("n", "esc")
    late()
    self.app.pump()  # no page at all
    self.key("ctrl-x")
    self.look()
    late()
    self.app.pump()
    self.assertNotIn("stays", self.said())

  def test_only_a_yes_and_only_what_was_ticked(self):
    self.open()
    self.key("space")
    for event in (("key", "n"), ("key", "esc"), ("key", "enter"), ("key", "q"), ("click", 0, 0)):
      self.ask()
      self.app._turned = None
      self.assertTrue(self.app.handle(event))
      self.assertEqual((self.s.box, self.later.waiting, self.names()), (None, {}, ["x"]), event)
    self.clear()
    self.assertEqual(self.handed, [("remove", "/code/a", "branch", "x", A)])

  def test_a_scan_between_the_tick_and_the_yes(self):
    self.open()
    self.key("a")
    self.ask()
    self.load(repo("a", [branch("y", clear=True, oid=D), branch("other", clear=True, oid=A), branch("z", clear=True, oid=C)]))
    self.look()
    self.yes()
    self.run_it("_cleaning")
    self.assertEqual(self.handed, [("remove", "/code/a", "branch", n, o) for n, o in (("x", A), ("y", B), ("z", C))])

  def test_one_that_would_stay_is_not_named(self):
    self.no = {"x": "it has moved since"}
    self.open()
    self.key("a")
    said = self.ask()
    self.assertIn("Remove 2 branches in a?", said)
    self.assertIn("STAYS x it has moved since", said)
    self.key("n")
    self.assertEqual(self.names(), ["y", "z"])
    self.assertIn("stays: it has moved since", self.said())
    self.no = dict.fromkeys("yz", "no")
    self.assertIn("nothing can go", self.ask())
    self.assertEqual(self.names(), [])

  def test_a_look_that_breaks_removes_nothing(self):
    self.open()
    self.key("a")
    with mock.patch.object(sweep, "judge", side_effect=ValueError("odd")):
      self.assertIn("ValueError: odd", self.ask())
    self.app.handle(("key", "y"))
    self.assertEqual((self.handed, self.later.waiting), ([], {}))

  def test_y_held_down_while_the_box_opens(self):
    self.open()
    self.key("a", "enter")
    for _ in range(3):
      self.app.handle(("key", "y"))
      self.app.draw(100, 36)
    self.run_it("_judge")
    for _ in range(5):
      self.app.draw(100, 36)
      self.app.handle(("key", "y"))
    self.assertIsInstance(self.s.box, popup.Ask)
    self.assertEqual(self.later.waiting, {})
    self.app._early -= HELD
    self.app.boxed -= UNREAD
    self.app.handle(("key", "y"))
    self.assertEqual(list(self.later.waiting), ["_cleaning"])

  def test_no_yes_before_the_question_can_be_read(self):
    clock = [100.0]
    begun = lambda: "_cleaning" in self.later.waiting
    with mock.patch("lidless.app.time.monotonic", lambda: clock[0]):
      self.open()
      for means, words in (("key", "let go of y first"), ("click", "too early: click again")):
        self.key("a", "enter")
        self.app.draw(100, 36)
        x, y = self.s.box.waiting[:2]
        yes = lambda: self.app.handle(("key", "y") if means == "key" else ("click", x, y))
        self.run_it("_judge")
        self.assertNotIn(words, self.said())
        clock[0] += UNREAD - .1  # the first one, on a question that has just come up
        yes()
        self.assertFalse(begun(), means)
        self.assertIn(words, self.said())
        self.assertLessEqual(self.app.patience(), HELD)  # it goes by itself
        clock[0] += HELD - .1
        yes()
        self.assertFalse(begun(), means)
        clock[0] += HELD + .1
        self.assertNotIn(words, self.said())
        yes()
        self.assertTrue(begun(), means)
        self.later.waiting.clear()
        self.app._show(None)
        self.key("esc")
        self.open()

  def test_a_resize_has_to_be_read_as_well(self):
    clock, begun = [100.0], lambda: "_cleaning" in self.later.waiting
    with mock.patch("lidless.app.time.monotonic", lambda: clock[0]):
      self.open()
      self.key("a", "enter")
      self.run_it("_judge")
      for before in ((30, 6), (100, 30)):  # no room for a yes, and other rows
        self.app.draw(*before)
        clock[0] += 9
        self.app.draw(100, 36)
        self.app.handle(("key", "y"))
        self.assertFalse(begun(), before)
      clock[0] += HELD + UNREAD
      self.app.draw(100, 36)
      self.app.handle(("key", "y"))
      self.assertTrue(begun())

  def test_a_question_that_the_terminal_has_not_taken_yet(self):
    clock, events = [100.0], [[("key", "y")], [("key", "ctrl-c")]]

    class Slow:
      wake = aside = lambda *_: None
      __enter__, __exit__ = lambda t: t, lambda t, *_: None
      size = lambda t: (100, 36)
      wait = lambda t, seconds: events.pop(0)

      def write(self, out):
        clock[0] += 9 if "(y)es" in out else 0
    with mock.patch("lidless.app.time.monotonic", lambda: clock[0]), mock.patch("lidless.app.term.Terminal", Slow):
      self.open()
      self.key("a", "enter")
      self.run_it("_judge")
      app._loop(self.app)
    self.assertEqual(events, [])
    self.assertNotIn("_cleaning", self.later.waiting)

  def test_a_double_click_on_the_yes_to_come_is_none(self):
    self.open()
    self.key("a", "enter")
    self.app.draw(100, 36)
    x, y = self.s.box.waiting[:2]
    self.app.handle(("click", x, y))
    self.assertIn("too early: click again", self.said())
    self.run_it("_judge")
    self.said()
    self.assertEqual(self.s.box.tiles["yes"][:2], (x, y))
    self.app.boxed -= UNREAD  # read by now, but the same double click
    self.app.handle(("click", x, y))
    self.assertEqual(self.later.waiting, {})
    self.app.handle(("click",) + self.s.box.tiles["no"][:2])
    self.assertIsNone(self.s.box)

  def test_a_no_counts_at_once(self):
    self.open()
    self.key("a")
    for no in (("key", "n"), ("key", "esc"), None):
      self.key("enter")
      self.run_it("_judge")
      self.app.draw(100, 36)
      self.app.handle(no or ("click",) + self.s.box.tiles["no"][:2])
      self.assertIsNone(self.s.box, no)

  def test_it_names_what_goes(self):
    self.weaker = {"z"}
    self.trash = {"/code/a": [gone("was", age=40 * 86400)]}
    self.open(repo("a", [branch(n, clear=True, oid=o) for n, o in (("x", A), ("y", B), ("z", C))], [tree("det", clear=True, oid=B, landed=dict(PROOF))]),
              repo("b", [branch("old", clear=True, oid=D)]))
    self.key("a", "end", "space")
    said = self.ask()
    self.assertIn("WEAKER PROOF a: z", said)
    self.assertIn("THE REST a: x, y, worktree det; b: old", said)
    self.assertLess([note.label for note in self.s.box.notes].index("THE REST"), self.s.box.grow)
    self.assertNotIn("PUTS BACK", said)
    self.key("n")

  def test_a_single_one_needs_no_repo_and_no_kind(self):
    self.disk = {"/code/x/det": {"goes": [".env"]}}
    self.open(trees())
    names = lambda: [str(n) for n in self.s.box.notes]
    self.key("home", "space")
    self.ask()
    self.assertEqual(names(), ["det: .env 0 B"])
    self.key("n")
    self.disk = {}
    self.ask()
    self.assertEqual(names(), ["REMOVES: det"])

  def test_the_rest_has_its_repo_when_the_question_is_about_more(self):
    self.weak = {"w"}
    self.open(repo("app", [branch("w", clear=True, oid=A)]), repo("lib", [branch("old", clear=True, oid=B)]))
    self.key("home", "space", "end", "space")
    said = self.ask()
    self.assertIn("Remove 2 branches in 2 repos?", said)
    self.assertIn("WEAKER PROOF app: w", said)
    self.assertIn("THE REST lib: old", said)

  def test_one_that_stays_hides_none_that_goes(self):
    self.open()
    self.key("a")
    self.no = {"x": "it has moved since"}
    self.s.page.files = {key: [] for key in self.s.page.keys}  # read before, so no line is kept for them
    self.ask()
    for w, h in ((100, 36), (148, 39), (50, 39), (80, 24)):
      self.app.draw(w, h)
      self.assertIn("yes", self.s.box.tiles)
      self.assertIn("REMOVES y, z", self.said(w, h), (w, h))

  def test_the_rest_pushes_out_no_name_of_what_is_lost(self):
    self.disk = {"/code/x/a": {"goes": ["f0.env"]}, "/code/x/b": {"goes": ["f0.env", "f1.env", "f2.env"]}}
    self.open(repo("a", [branch(n, clear=True, oid=n * 40) for n in "xyz"], [tree(n, clear=True, oid=o, landed=dict(PROOF)) for n, o in (("a", A), ("b", B))]))
    self.key("a")
    self.no = {"x": "it has moved since"}
    self.ask()
    whole = 0
    for w in (50, 80, 120):
      for h in range(12, 40):
        self.app.draw(w, h)
        said = self.said(w, h)
        if "yes" not in self.s.box.tiles:
          continue
        if "THE REST" not in said and "REMOVES" not in said:
          self.assertRegex(said, r"\+\d more not shown", (w, h))
          whole += "worktree a f0.env 0 B worktree b f0.env 0 B, f1.env 0 B, f2.env 0 B" in said
    self.assertGreater(whole, 0)  # there are windows with room for these and not for the rest

  def test_the_names_take_two_lines(self):
    lines = lambda n, size=8: [{"key": ("/code/r%d" % (i // 9), "branch", "b", A), "at": "r%d" % (i // 9), "name": ("n%02d" % i).ljust(size, "x")} for i in range(n)]
    for room in (22, 46):
      for n in (1, 2, 5, 11, 12, 40, 5000):
        for size in (3, 8, 40, 300):
          said = sweep._names(lines(n, size), sweep._namer(lines(n, size)), room)
          at = (room, n, size, said)
          self.assertLessEqual(len(popup._wrap(said, room)), 2, at)
          self.assertIn("r0: n00" if n > 9 else "n00", said, at)
          more = re.search(r" and (\d+) more$", said)
          self.assertEqual(len(re.findall(r"\bn\d\d", said)) + int(more.group(1) if more else 0), n, at)
    self.assertEqual(sweep._names(lines(11, 3), sweep._namer(lines(11, 3)), 60), "r0: n00, n01, n02, n03, n04, n05, n06, n07, n08; r1: n09, n10")

  def test_the_box_keeps_its_tiles_for_worktrees_nobody_has_read(self):
    names = ["a-rather-long-name-of-a-file-%d.env" % n for n in range(6)]
    self.sizes = dict.fromkeys(names, (5, True))
    each = [tree("wt%d" % n, clear=True, oid=o, landed=dict(PROOF)) for n, o in enumerate((A, B, C, D))]
    self.disk = {t["path"]: {"goes": names} for t in each}
    for w, h in ((50, 39), (148, 39)):
      self.s.view, self.s.page = "wall", None
      self.open(repo("a", [], each))
      self.app.draw(w, h)
      self.app.handle(("key", "a"))
      self.app.handle(("key", "enter"))
      self.app.draw(w, h)
      one = self.s.box
      self.run_it("_judge")
      self.said(w, h)
      two = self.s.box
      self.assertIs(two.after, one)
      self.assertEqual((two.tiles["no"], two.tiles["yes"], two.box[3]), (one.tiles["no"], one.waiting, one.box[3]), (w, h))
      self.app.handle(("key", "n"))

  def test_what_is_lost_makes_the_box_higher_and_moves_no_tile(self):
    self.open()
    self.key("a", "enter")
    self.said()
    one = self.s.box
    self.files = {n: ["%s-a-long-name-of-a-file-that-was-dropped-%d" % (n, i) for i in range(5)] for n in "xyz"}
    self.run_it("_judge")
    said = self.said()
    for names in self.files.values():  # fewer of each, before one of them is not named at all
      self.assertIn(names[0], said)
    self.assertRegex(said, r"dropped-\d and \d more")
    self.assertNotIn("not shown", said)
    self.assertLess(self.s.box.box[1], one.box[1])
    self.assertEqual((self.s.box.tiles["yes"], self.s.box.box[3]), (one.waiting, one.box[3]))

  def test_a_no_ends_the_look_early(self):
    self.open()
    self.key("a", "enter")
    looked = []

    def judge(line, *k):
      looked.append(line["name"])
      if len(looked) == 1:
        self.app.handle(("key", "enter"))  # a no, and it starts no other
        self.assertEqual(self.later.waiting, {})
        self.key("enter")  # the next question has a look of its own, at once
      return "", [], True
    first = self.later.waiting.pop("_judge")
    with mock.patch.object(sweep, "judge", judge):
      first()
      box = self.s.box
      self.app.pump()
      self.assertEqual(looked, ["x"])
      self.assertIs(self.s.box, box)  # and takes nothing of the first
      self.assertFalse(box.ready)
      self.run_it("_judge")
    self.assertEqual(looked, ["x", "x", "y", "z"])
    self.assertTrue(self.s.box.ready)

  def test_an_swd_that_does_not_answer(self):
    asked = []
    with mock.patch("lidless.deck.Deck.who", lambda deck: asked.append(1)):
      self.open(trees())
      self.key("a")
      said = self.ask()
      self.assertIn("NOT KNOWN whether an agent is at work in one of these 2 worktrees: swd does not answer", said)
      self.assertGreater(self.s.box.must, 0)
      self.assertEqual(len(asked), 1)  # one answer for all of them
      self.yes()
      with mock.patch.object(sweep, "work") as work:
        self.run_it("_cleaning")
      used = work.call_args[0][4]
      self.assertEqual(used("/code/x/det"), "")  # it was said, so a yes will do
      self.app.agents = [("/code/x/det", {})]
      self.assertEqual(used("/code/x/det"), "an agent is at work in it")

  def test_an_swd_that_stops_to_answer_after_the_question(self):
    says = [[]]
    with mock.patch("lidless.deck.Deck.who", lambda deck: says[0]):
      self.open(trees())
      self.key("a")
      self.assertNotIn("swd", self.ask())
      says[0] = None
      self.yes()
      self.run_it("_cleaning")
      self.assertIn("worktree det stays: " + sweep.MUTE, self.said())
      self.assertEqual(self.handed, [])
      says[0] = [("/code/x/det", {})]
      self.assertEqual(self.app._used("/code/x/det", self.app._who()), "an agent is at work in it")

  def test_the_folders_of_the_scan_go_along_to_the_work(self):
    self.open(trees(), repo("b", [], path="/code/x/det/vendor"))
    self.key("home", "space")
    self.ask()
    self.yes()
    with mock.patch.object(clean, "remove", side_effect=lambda path, items, now, near=(): self.do("remove", path, items)) as remove:
      self.run_it("_cleaning")
    self.assertIn("/code/x/det/vendor", remove.call_args[0][3])

  def test_a_double_click_on_the_button_answers_nothing(self):
    self.open()
    self.key("a")
    x, y = self.where("ask-clean")
    self.app.handle(("click", x, y))
    self.app.draw(100, 36)
    self.app.handle(("click", x, y))
    self.assertIsInstance(self.s.box, popup.Ask)
    self.app._turned = self.app._turned[0], self.app._turned[1] - TWICE
    self.app.handle(("click", x, y))
    self.assertIsNone(self.s.box)

  def test_nothing_under_the_box_can_be_clicked(self):
    self.open()
    self.key("a")
    self.ask()
    was = self.names()
    c = self.app.draw(100, 36)
    self.assertEqual({a[0] for *_, a in c.hits}, {"yes", "no"})
    x0, y0, x1, y1 = self.s.box.box
    yes = self.s.box.tiles["yes"]
    for y in range(y0, y1):
      for x in range(x0, x1):
        if not (yes[0] <= x < yes[2] and yes[1] <= y < yes[3]) and c.at(y, x) != ("no",):
          self.app.handle(("click", x, y))
          self.assertIsInstance(self.s.box, popup.Ask)
    self.assertEqual((self.names(), self.handed), (was, []))


class Working(Fake):
  def begin(self):
    self.open()
    self.key("a")
    self.ask()
    self.yes()
    self.app.draw(100, 36)

  def test_escape_ends_it_after_the_one_that_runs(self):
    self.begin()
    self.assertIn("esc stops after this one", self.said())
    remove = clean.remove

    def pressed(path, items, now):
      self.app.handle(("key", "esc"))
      self.app.handle(("key", "esc"))
      return remove(path, items, now)
    self.trash = {"/code/a": [gone("x", A)]}
    with mock.patch.object(clean, "remove", pressed):
      self.later.waiting.pop("_cleaning")()
    self.assertIn("stopping after this one", self.said())
    self.app.pump()
    said = self.said()
    self.assertEqual([h[3] for h in self.handed], ["x"])
    for words in ("1 removed, 2 not begun", "u to undo"):
      self.assertIn(words, said)
    self.assertNotIn("others were", said)  # the title has it
    self.assertEqual(self.names(), ["y", "z"])

  def test_quitting_waits_for_it(self):
    self.begin()
    self.app.worker = mock.Mock()
    self.app.job.now = ["a: x"]
    self.assertFalse(self.app.handle(("key", "ctrl-c")))
    with mock.patch("sys.stderr", io.StringIO()) as err:
      self.app.finish()
    self.assertTrue(self.app.job.stop.is_set())
    self.assertEqual(self.app.worker.join.call_args, mock.call())  # without a limit
    self.assertRegex(err.getvalue().splitlines()[0], "^lidless: [%s] waiting until a: x is done, ctrl-c ends the wait$" % SPIN)

  def test_ctrl_c_while_quitting_waits(self):
    self.begin()
    self.app.worker = mock.Mock(**{"is_alive.side_effect": [True, False], "join.side_effect": [None, KeyboardInterrupt]})  # as in Python 3.12, see `finish`
    self.app.job.now = ["a: x"]
    with mock.patch("sys.stderr", io.StringIO()) as err, self.assertRaises(KeyboardInterrupt):
      self.app.finish()
    self.assertEqual(err.getvalue().splitlines()[1:], ["lidless: git may not be done with a: x: start lidless again to see"])
    self.app.job.ended, self.app.worker.join.side_effect = True, KeyboardInterrupt
    with mock.patch("sys.stderr", io.StringIO()) as err, self.assertRaises(KeyboardInterrupt):
      self.app.finish()
    self.assertEqual(err.getvalue(), "")

  def left(self):
    """What quitting says when the work has come to its end."""
    self.later.waiting.pop("_cleaning")()
    self.app.worker = mock.Mock(**{"is_alive.return_value": False})
    with mock.patch("sys.stderr", io.StringIO()) as err:
      self.app.finish()
    return err.getvalue().splitlines()

  def test_quitting_says_what_stayed(self):
    self.result = {"x": {"done": False, "undo": "", "why": clean._SWAPPED + "could not be put back: git stash store -m 'a  b' 123"},
                   "y": {"why": "checked out in w; and putting it back failed: odd\nhook", "undo": "git update-ref x"}}
    self.begin()
    self.assertEqual(self.left(), ["lidless: a: x stays: another session changed the stashes, so another one went instead of it and could not be put back: git stash store -m 'a  b' 123",
                                   "lidless: a: y is removed, but checked out in w; and putting it back failed: odd hook. To put it back: git update-ref x"])

  def test_quitting_says_nothing_when_all_went_well(self):
    self.begin()
    self.assertEqual(self.left(), [])

  def test_quitting_says_what_was_not_begun(self):
    self.begin()
    self.app.job.stop.set()
    self.assertEqual(self.left(), ["lidless: 3 others were not begun"])

  def test_quitting_after_an_error(self):
    self.begin()
    with mock.patch.object(sweep, "work", side_effect=ValueError("odd")):
      self.assertEqual(self.left(), ["lidless: ValueError: odd", "lidless: 3 others were not begun"])

  def test_the_page_is_gone_when_the_work_ends(self):
    self.load(repo("a", [branch("x", clear=True, oid=A)]), repo("b"))
    self.key("a", "ctrl-x")
    self.look()
    self.key("a")
    self.ask()
    self.yes()
    self.load(repo("b"))
    self.assertIsNone(self.s.page)
    self.run_it("_cleaning")
    self.assertIn("1 removed", self.said())

  def test_a_signal_lets_no_other_begin(self):
    self.begin()
    self.app.worker = mock.Mock()
    with mock.patch("lidless.act.end"):
      self.app.end()
    self.assertTrue(self.app.job.stop.is_set())
    self.app.worker.join.assert_called_once_with(1)

  def test_only_a_backup_of_the_very_thing_is_put_back(self):
    line = lambda kind, name, oid=A: {"key": ("/code/a", kind, name, oid), "item": {"kind": kind, "name": name, "oid": oid}}
    entry = lambda kind, name, oid=A, path="", n=0: {"key": n, "entry": dict(gone(name, oid, kind=kind), path=path)}
    lines = [entry("branch", "wt"), entry("tree", "wt", path="/code/y/wt"), entry("branch", "twin"), entry("branch", "x", B), entry("stash", A), entry("tree", "wt", path="/code/x/wt"),
             entry("branch", "x"), entry("branch", "x", n=1), entry("stash", A, n=1)]
    back = lambda *those: [lines.index(at) for at in sweep.undoing([("remove", one, {"done": True}) for one in those], {"/code/a": lines})]
    self.assertEqual(back(line("branch", "x")), [6])  # the newest
    self.assertEqual(back(line("tree", "/code/x/wt")), [5])
    self.assertEqual(back(line("stash", "stash@{0}")), [4])
    self.assertEqual(back(line("stash", "stash@{0}"), line("stash", "stash@{1}")), [4, 8])  # one commit under two messages
    self.assertEqual(back(line("branch", "x"), line("branch", "z")), [])
    self.assertEqual(sweep.undoing([("remove", line("branch", "x"), {"done": False}), ("empty", lines[6], {"done": True}), ("restore", lines[6], {"done": True})], {"/code/a": lines}), [])

  def test_no_undo_is_claimed_for_what_is_gone_for_good(self):
    self.trash = {"/code/a": [gone("old", D, 31 * clone.DAY, folder="20261215-080000")]}
    self.open(repo("a", [branch("x", clear=True, oid=A)]))
    self.key("a", "end", "space")
    self.ask()
    self.yes()
    self.trash = {"/code/a": [gone("x", A)]}
    self.run_it("_cleaning")
    self.assertIn("1 removed, 1 gone for good u puts back the 1 removed", self.said())

  def test_what_stayed_and_what_is_left_to_know(self):
    self.result = {"x": {"done": False, "why": "it has moved since"}, "y": {"why": "its settings stay in the config: odd"}}
    self.begin()
    self.trash = {"/code/a": [gone("z", C), gone("y", B)]}
    self.run_it("_cleaning")
    said = self.said()
    want = ("2 removed, 1 not", "u to undo", "a: x stays: it has moved since", "a: y is removed, but its settings stay in the config: odd")
    self.assertEqual([said.index(w) for w in want], sorted(said.index(w) for w in want))
    self.assertNotIn("a: z", said)  # it went as the question said
    self.assertEqual(self.scans, [False])
    self.app.boxed -= UNREAD
    self.key("x")
    self.assertNotIn("[ ]", self.said())
    self.load(repo("a", [branch("x", clear=True, oid=A)]))
    self.assertIn("stays: it has moved since", self.look())  # still, after the scan that follows

  def removed(self, *trash):
    """All three went, and this is in the trash by now."""
    self.begin()
    self.trash = {"/code/a": list(trash)}
    self.run_it("_cleaning")
    self.assertEqual([h[0] for h in self.handed], ["remove"] * 3)
    self.handed.clear()
    return self.said()

  def test_u_puts_back_what_was_just_removed(self):
    new, old = [gone(n, o) for n, o in (("z", C), ("y", B), ("x", A))], [gone("x", A, 90, folder="20270114-080000"), gone("w", D, 90, folder="20270114-080000")]
    at = lambda: next((x, y) for y, x, _, a in self.app.frame.hits if a == ("undo",))
    for press in (lambda: ("key", "u"), lambda: ("key", "U"), lambda: ("click",) + at()):
      self.assertIn("3 removed u to undo", self.removed(*new + old))
      self.assertEqual(self.s.box.lines, [])
      event = press()
      self.app.handle(event)  # nobody has read it yet
      self.assertNotIn("_cleaning", self.later.waiting)
      self.app.boxed -= UNREAD
      self.app.handle(event)
      with mock.patch.object(clean, "restore", side_effect=lambda path, e: self.handed.append(e) or self.do("restore", path, [e])[0]):
        self.run_it("_cleaning")
      self.assertEqual([e for e in self.handed if isinstance(e, dict)], new)  # the last one first, none from before
      self.assertEqual((self.s.box.title, self.s.box.undo), ("3 put back", None))
      self.assertNotIn("undo", self.said())
      self.app.boxed -= UNREAD
      self.key("u")
      self.assertEqual((self.s.box, "_cleaning" in self.later.waiting), (None, False))
      self.handed.clear()
      self.key("esc")

  def test_another_key_only_closes_it(self):
    for event in (("key", "enter"), ("click", 0, 0), ("key", "y")):
      self.removed(*[gone(n, o) for n, o in (("z", C), ("y", B), ("x", A))])
      self.app.boxed -= UNREAD
      self.app.handle(event)
      self.assertEqual((self.s.box, "_cleaning" in self.later.waiting), (None, False), event)
      self.handed.clear()
      self.key("esc")

  def test_no_undo_that_would_leave_one_out(self):
    self.assertNotIn("undo", self.removed(gone("z", C), gone("x", A), gone("y", D)))
    self.app.boxed -= UNREAD
    self.key("u")
    self.assertEqual((self.s.box, "_cleaning" in self.later.waiting), (None, False))

  def test_nothing_went_so_nothing_to_undo(self):
    self.result = {n: {"done": False, "why": "it has moved since", "undo": ""} for n in "xyz"}
    self.assertNotIn("undo", self.removed(gone("x", A)))

  def test_what_is_news_of_one_that_is_back(self):
    why = "it is on the branch topic; ignored files do not come back"
    for kind, says, line in (("tree", why, None), ("tree", why + "; git said: no hook", "a: worktree wt is back, but it is on the branch topic; git said: no hook"),
                             ("branch", "the file with its settings cannot be read", "a: wt is back, but the file with its settings cannot be read"), ("branch", "", None)):
      told = [("restore", {"entry": gone("wt", kind=kind), "at": "a", "name": "wt", "key": ("/code/a", "trash")}, {"done": True, "why": says, "undo": ""})]
      done = sweep.results(told, 1)
      self.assertEqual((done.title, done.lines, done.hint), ("1 put back", [line] * bool(line), "ignored files do not come back" if kind == "tree" else ""), says)

  def test_what_is_gone_is_not_offered_before_the_scan(self):
    self.begin()
    self.app.s.page.due.add("/code/a")
    self.run_it("_cleaning")
    self.app.draw(100, 36)
    self.assertNotIn("_looking", self.later.waiting)  # the repos in hand are from before
    self.assertEqual([k for k in self.s.page.keys if k[1] == "branch"], [])

  def test_a_look_from_before_is_dropped(self):
    self.open()
    self.key("a")
    self.app.s.page.due.add("/code/a")
    self.app.draw(100, 36)
    early = self.later.waiting.pop("_looking")
    self.clear()
    early()
    self.app.pump()
    self.assertEqual([k for k in self.s.page.keys if k[1] == "branch"], [])
    self.assertFalse(self.s.page.reading)

  def test_no_other_stash_after_one_that_was_swapped(self):
    r = repo("a", stashes=2)
    r["stashes"][0].update(oid=A)
    r["stashes"][1].update(oid=B)
    self.result = {"stash@{0}": {"done": False, "why": clean._SWAPPED + "was put back on top", "undo": ""}}
    self.open(r)
    self.key("a")
    said = self.clear()
    self.assertEqual(len(self.handed), 1)
    self.assertIn("it was not begun, as another session", said)

  def test_a_bug_ends_it_all_the_same(self):
    self.begin()
    with mock.patch.object(clean, "remove", side_effect=ValueError("odd")):
      self.run_it("_cleaning")
    self.assertIn("a: x stays: ValueError: odd", self.said())


class Trash(Fake):
  def test_back_and_for_good(self):
    self.trash = {"/code/a": [gone("feature/new", B), gone("feature/old", C, 31 * clone.DAY, folder="20261215-080000"),
                              gone("e" * 40, "e" * 40, kind="stash", folder="20270115-080001", message="On main: idea")]}
    said = self.open(repo("a", [branch("x", clear=True, oid=A)]))
    self.assertIn("On main: idea", said)
    self.assertIn("REMOVED MORE THAN 30 DAYS AGO", said)
    self.key("a")
    self.assertEqual(self.names(), ["x"])
    self.key("a")
    self.click("item", "/code/a", "trash", "20270115-080000")  # only selects
    self.assertEqual(self.names(), [])
    self.assertIn("by hand: git branch feature/new 2222222222", self.said())
    self.click("put-back")
    self.run_it("_cleaning")
    self.assertEqual(self.handed.pop(), ("restore", "/code/a", "branch", "feature/new", B))
    self.assertIn("1 put back", self.said())
    self.app.boxed -= UNREAD
    self.key("n")
    self.click("item", "/code/a", "trash", "20261215-080000")
    said = self.ask()
    self.assertIn("Remove 1 old backup for good in a?", said)
    self.assertIn("NO WAY BACK old backups feature/old", said)
    self.assertNotIn("PUTS BACK", said)
    self.yes()
    self.run_it("_cleaning")
    self.assertEqual(self.handed, [("empty", "/code/a", "branch", "feature/old", C)])

  def test_for_good_names_the_commits_of_the_reflog(self):
    old = lambda n: [gone("old", C, 31 * clone.DAY, folder="20261215-080000", loose=n), gone("plain", C, 31 * clone.DAY, folder="20261215-080001")]
    self.trash = {"/code/a": old(1)}
    self.open(repo("a"))
    self.key("down", "space", "up", "space")
    self.assertIn("1 commit that only its reflog held", self.said())
    self.trash = {"/code/a": old(3)}  # by now
    said = self.ask()
    self.assertIn("NO WAY BACK old backups old with 3 commits that only its reflog held plain (y)es", said)
    self.app.draw(40, 14)
    self.assertNotIn("yes", self.s.box.tiles)
    self.assertIn("too small to name what goes for good", self.said(40, 14))
    self.app.handle(("key", "y"))
    self.assertEqual(self.later.waiting, {})
    self.assertNotIn("let go of y", self.said(40, 14))
    self.yes()
    self.run_it("_cleaning")
    said = self.said()
    self.assertIn("2 gone for good", said)
    self.assertNotIn("u to undo", said)
    self.assertEqual(self.s.box.lines, [])

  def test_for_good_when_that_cannot_be_told(self):
    self.trash = {"/code/a": [gone("old", C, 31 * clone.DAY, folder="20261215-080000", loose=None)]}
    self.open(repo("a"))
    self.key("space")
    self.assertIn("old whether commits go along that only its reflog held cannot be told", self.ask())

  def test_by_hand(self):
    for name, room, words in (("x", 80, "git branch x 1111111111"), ("x" * 90, 80, "git branch <name> 1111111111"), ("a\u202eb", 80, "git branch <name> 1111111111"),
                              ("=ls", 80, "git branch '=ls' 1111111111")):
      self.assertEqual(sweep.by_hand(gone(name), room), "by hand: " + words)
    for message, words in (("On main: it's  \"mine\"", "git stash store -m 'On main: it'\"'\"'s  \"mine\"' 1111111111"), ("", "git stash store 1111111111"), ("=ls", "git stash store -m '=ls' 1111111111"),
                           ("a\tb", "its message cannot be shown here"), ("a\u202eb", "its message cannot be shown here"), ("long " * 30, "the command is too long here")):
      self.assertEqual(sweep.by_hand(gone(A, kind="stash", message=message), 80), "by hand: " + words)

  def test_the_footer_says_what_by_hand_leaves_out(self):
    self.trash = {"/code/a": [gone("x", A, kind="branch")]}
    said = self.open(repo("a"))
    self.assertIn("by hand: git branch x 1111111111", said)
    self.assertIn("by hand its settings do not come back", said)

  def test_u_elsewhere_does_nothing(self):
    self.open()
    self.key("u")
    self.assertEqual(self.later.waiting, {})
    self.assertIn("select one below REMOVED first", self.said())

  def test_what_is_there_again(self):
    self.trash = {"/code/a": [gone("x", A)]}
    self.assertIn("of a, is back", self.open(repo("a", [branch("x", oid=A)])))
    self.key("esc")
    self.assertNotIn("is back", self.open(repo("a", [branch("x", oid=B)])))  # another one of that name


def trees(*more, **k):
  """A repo with a detached worktree and one on a merged branch, both to go."""
  return repo("a", [branch("feature/done", clear=True, oid=A, tree="/code/x/wt", **k)],
              [tree("base", main=True, branch="main", path="/code/a"), tree("det", clear=True, oid=B, landed=dict(PROOF)),
               tree("wt", branch="feature/done", oid=A)] + list(more))


PROOF = {"kind": "patch", "commit": C, "base": "origin/main", "local": False}
REMOVE = "git -C /code/a worktree remove /code/x/"


class Worktrees(Fake):
  """The worktrees that can go: named, with the command, and never removed here."""

  def read(self, *keys):
    self.key(*keys)
    self.app.files.since -= 1
    self.app.draw(100, 36)
    self.run_it("_ask_files")
    return self.said()

  def test_they_are_listed_below_the_items(self):
    said = self.open(repo("a", [branch("x", clear=True, oid=A), branch("feature/done", clear=True, oid=B, tree="/code/x/wt")],
                          [tree("det", clear=True, oid=C, landed=dict(PROOF)), tree("wt", branch="feature/done", oid=B)]))
    self.assertNotIn("cleaned here", said)
    rows = [line["name"] for _, key, line in self.s.page.rows if key]
    self.assertEqual((rows[0], sorted(rows[1:])), ("x", ["det", "wt"]))
    self.assertIn("squashed into origin/main in 3333333", said)
    self.assertIn("merged into origin/main, on feature/done", said)
    text = self.app.draw(100, 36).text()
    det = next(line for line in text if " det " in line)
    self.assertIn("[ ]", det)
    self.assertIn(self.s.g["worktree"], det)
    self.assertTrue(det.rstrip().endswith(ago(NOW - 7200, self.s.now)))

  def test_one_that_merged_a_pull_request(self):
    pr = {"number": 12, "base": "main", "oid": B, "url": "https://example.com/12"}
    self.assertIn("merged in #12", self.open(repo("a", [], [tree("det", clear=True, oid=B, merged=pr)], default="main", origin={"main": D})))

  def test_nothing_else_to_clear_still_shows_them(self):
    said = self.open(trees())
    self.assertNotIn("nothing here can go", said)
    self.assertIn(" a ", said)

  def test_they_are_ticked_as_a_branch_is(self):
    self.open(trees())
    self.key("a")
    self.assertEqual(self.names(), ["/code/x/det", "/code/x/wt"])
    self.key("a", "home", "space")
    self.assertEqual(self.names(), ["/code/x/det"])
    self.click("item", "/code/a", "tree", "/code/x/det")
    self.assertEqual(self.names(), [])
    self.click("tick")
    self.assertEqual(self.names(), ["/code/x/det"])
    self.assertEqual(self.handed, [])

  def test_a_spinner_turns_while_the_folder_is_read(self):
    words = "looking at what is in the folder"
    r = trees()
    r["branches"].append(branch("x", clear=True, oid=C))
    self.open(r)
    self.key("end")
    now = [1000.0]
    with mock.patch("lidless.app.time.time", lambda: now[0]):
      def line():
        return next((l for l in self.app.draw(100, 36).text() if words in l), "")
      one = line()
      self.assertIn(spinner(now[0], "nerd") + " " + words, one)
      self.assertLessEqual(self.app.patience(), popup.FRAME_S)
      now[0] += .15
      self.assertNotEqual(line(), one)
      self.app.s.tier = "plain"
      one = line()
      self.assertIn("~ " + words, one)
      self.assertGreater(self.app.patience(), popup.FRAME_S)
      now[0] += .15
      self.assertEqual(line(), one)
      self.app.s.tier = "nerd"
      self.key("home")  # off the worktree, to a branch
      self.assertEqual(line(), "")
      self.app.files.since -= 1
      self.app.draw(100, 36)
      self.later.waiting.pop("_ask_files", lambda: None)()
      self.app.pump()
      self.app.draw(100, 36)  # the sign goes with the frame that has the answer
      self.assertGreater(self.app.patience(), popup.FRAME_S)
      self.key("end")
      before = self.app.draw(100, 36).text()
      self.read()
      after = self.app.draw(100, 36).text()
      self.assertEqual(line(), "")
      self.assertGreater(self.app.patience(), popup.FRAME_S)
      at = next(i for i, l in enumerate(before) if words in l)
      self.assertEqual(before[:at], after[:at])

  def test_a_spinner_turns_while_the_folder_is_read_for_the_copy(self):
    self.open(trees())
    self.key("home")
    self.read()
    now = [1000.0]
    with mock.patch("lidless.app.time.time", lambda: now[0]):
      self.key("y")
      said = lambda: self.app.draw(100, 36).text()[-1]
      one = said()
      self.assertIn(spinner(now[0], "nerd") + " " + LOOKING, one)
      self.assertLessEqual(self.app.patience(), popup.FRAME_S)
      now[0] += .15
      self.assertNotEqual(said(), one)
      self.run_it("_ask_copy")
      self.assertNotIn(LOOKING, said())
      self.assertIn("copied the command", said())
      self.assertGreater(self.app.patience(), popup.FRAME_S)

  def test_the_footer_has_the_command(self):
    self.disk, self.sizes = {"/code/x/det": {"goes": [".env", "log/"]}}, {".env": (1200, True), "log/": (3000, False)}
    self.open(trees())
    self.assertIn("looking at what is in the folder", self.said())
    self.assertNotIn("worktree remove", self.said())
    said = self.read("home")
    for words in (REMOVE + "det", "loses .env 1.2 KB", "also log over 3.0 KB", "copy command", "/code/x/det"):
      self.assertIn(words, said)
    self.assertNotIn("keeps", said)
    said = self.read("down")
    for words in (REMOVE + "wt", "loses nothing", "keeps the branch feature/done"):
      self.assertIn(words, said)
    self.assertEqual(self.handed, [])

  def test_copy_command_as_copy_path_goes(self):
    self.open(trees())
    self.key("y")
    self.assertEqual(self.app.raw, [])
    self.read("home")
    self.app.raw.clear()
    want = "\033]52;c;%s\a" % base64.b64encode((REMOVE + "det").encode()).decode()
    self.key("y")
    self.assertEqual(self.app.raw, [])  # not before the folder is read again
    self.run_it("_ask_copy")
    self.assertEqual(self.app.raw, [want])
    self.app.raw.clear()
    self.click("copy-command")
    self.run_it("_ask_copy")
    self.assertEqual(self.app.raw, [want])
    self.assertEqual(self.s.message, "copied the command")

  def test_no_command(self):
    for disk, words in (({"why": "it is locked: on a stick"}, "no command: it is locked: on a stick"),
                        ({"why": "it has submodules", "goes": None}, "no command: it has submodules")):
      self.disk = {"/code/x/det": disk}
      self.open(trees())
      said = self.read("home")
      self.assertIn(words, said)
      self.assertNotIn("worktree remove", said)
      self.assertNotIn("copy command", said)
      self.key("y", "space")
      self.assertIn(disk["why"], self.s.message)
      self.assertEqual(self.app.raw, [])
      self.key("esc")

  def test_where_nothing_may_go(self):
    self.barred = {"/code/a": "no fetch of the last 24 hours saw it: fetch first (git fetch origin)"}
    self.assertIn("fetch first, ctrl-f", self.open(trees()))
    said = self.read("home")
    self.assertIn("no command: no fetch of the last 24 hours", said)
    self.assertNotIn("worktree remove", said)

  def test_new_files_that_git_would_not_see(self):
    self.disk = {"/code/x/det": {"quiet": True}}
    self.open(trees())
    self.assertIn("git -C /code/a -c status.showUntrackedFiles=normal worktree remove /code/x/det", self.read("home"))

  def test_what_cannot_be_read_is_never_nothing(self):
    path = "/code/x/det"
    self.disk = {path: {"why": "what goes along for good cannot be read", "goes": None}}
    self.open(trees())
    said = self.read("home")
    self.assertIn("no command: what goes along for good cannot be read", said)
    self.assertNotIn("loses", said)
    self.assertNotIn("worktree remove", said)

  def test_many_names_and_narrow_windows(self):
    self.disk = {"/code/x/det": {"goes": ["ignored-%02d.log" % n for n in range(20)]}}
    self.open(trees())
    self.read("home")
    self.assertRegex(self.said(), r"loses ignored-00\.log 0 B, .* and \d+ more")
    for tier in TIERS:
      self.s.tier = tier
      for w, h in ((148, 39), (50, 39), (50, 20), (40, 14)):
        c = self.app.draw(w, h)
        self.assertEqual(c.over, [], (tier, w, h))
        said = self.said(w, h)
        self.assertIn("loses", said, (tier, w, h))
        # the command whole or not at all
        fits = len(REMOVE + "det") <= w - 4
        self.assertIn(REMOVE + "det" if fits else "too long to show here, y copies it", said, (tier, w, h))
        self.assertEqual("git -C" in said, fits, (tier, w, h))

  def test_a_name_that_needs_quoting(self):
    path = "/code/x/it's \"a\"\nb"
    r = repo("a", [], [tree("det", path=path, clear=True, oid=B, landed=dict(PROOF))])
    self.open(r)
    self.read("home")
    self.app.raw.clear()
    self.key("y")
    self.run_it("_ask_copy")
    self.assertEqual(base64.b64decode(self.app.raw[0].split(";")[2][:-1]).decode(), clean._shell(("-C", "/code/a", "worktree", "remove", path)))

  def test_gone_from_origin_is_still_told(self):
    for name in ("x", "a-long-name-" * 3):
      r = repo("a", [branch("x", clear=True, oid=A, up=False, astray="gone from origin"), branch("y", clear=True, oid=B, up=False, astray=name + " moved on origin")])
      self.open(r)
      self.key("home")
      self.assertIn("merged into origin/main gone from origin", self.said(100))
      self.key("down")
      said = self.said(62)
      self.assertEqual(said.count("moved on origin"), 1)
      self.assertEqual("merged into origin/main " + name in said, name == "x")  # else on a line of its own
      self.key("esc")

  def test_only_what_is_on_the_list(self):
    self.disk, self.sizes = {"/code/x/det": {"goes": ["log/"]}}, {"log/": (3000, True)}
    self.open(trees())
    said = self.read("home")
    self.assertIn("loses log 3.0 KB", said)
    self.assertNotIn("also", said)
    self.disk["/code/x/det"]["dropped"] = ["notes"]
    self.key("esc")
    self.open(trees())
    self.assertIn("also log 3.0 KB", self.read("home"))

  def test_a_commit_that_is_then_on_no_branch(self):
    said = ("leaves commit 2222222222 on no branch",)
    for k, told in ((dict(), True), (dict(local="topic"), False), (dict(tag="v1"), False), (dict(landed=dict(PROOF, kind="ancestor")), False)):
      self.open(repo("a", [], [tree("det", **dict({"clear": True, "oid": B, "landed": dict(PROOF)}, **k))]))
      self.assertEqual(said[0] in self.read("home"), told, k)
      self.key("esc")

  def test_a_low_window_still_says_what_is_lost(self):
    self.open(repo("a", [], [tree("det", clear=True, oid=B, landed=dict(PROOF))]))
    self.read("home")
    said = self.said(50, 20)
    for words in ("git -C /code/a", "loses nothing", "leaves commit 2222222222 on no branch"):
      self.assertIn(words, said)

  def test_a_read_that_fails_has_no_command(self):
    self.open(trees())
    with mock.patch.object(clean, "worktree", side_effect=repos.GitError("odd")):
      said = self.read("home")
    self.assertIn("no command: whether it can go cannot be told", said)
    self.key("y")
    self.assertEqual((self.app.raw, self.s.message), ([], "no command: whether it can go cannot be told"))

  def test_the_weaker_proof(self):
    self.open(repo("a", [], [tree("det", clear=True, oid=B, landed=dict(PROOF, kind="content"))]))
    said = self.read("home")
    self.assertIn("weaker: every file reached origin/main", said)


  def copied(self):
    return [base64.b64decode(x.split(";")[2][:-1]).decode() for x in self.app.raw]

  def pressed(self, **disk):
    """y on a footer that was read, with the folder changed before the second read ends."""
    self.disk = {}
    self.open(trees())
    self.read("home")
    self.app.raw.clear()
    self.key("y")
    self.disk = {"/code/x/det": disk}

  def test_y_copies_only_what_the_folder_allows_now(self):
    self.pressed(why="it has moved since the scan")
    self.run_it("_ask_copy")
    self.assertEqual((self.app.raw, self.s.message), ([], "no command: it has moved since the scan"))
    self.assertIn("no command: it has moved", self.said())

  def test_y_says_when_more_goes_than_was_shown(self):
    self.pressed(goes=[".env"])
    self.run_it("_ask_copy")
    self.assertEqual(self.copied(), [REMOVE + "det"])
    self.assertIn("has changed", self.s.message)
    self.assertIn("loses .env", self.said())

  def test_one_read_at_a_time(self):
    self.pressed()
    first = self.later.waiting["_ask_copy"]
    self.key("y")
    self.assertIs(self.later.waiting["_ask_copy"], first)
    self.run_it("_ask_copy")
    self.assertEqual(self.copied(), [REMOVE + "det"])

  def test_nothing_is_copied_after_moving_on(self):
    for way in (("down",), ("down", "up"), ("esc",), ("?",)):
      self.pressed()
      self.key(*way)
      self.app.draw(100, 36)
      self.run_it("_ask_copy")
      self.assertEqual(self.app.raw, [], way)
      self.assertIn("nothing was copied", self.s.message)
      if self.s.view == "help":
        self.key("esc")
      if self.s.view == "clean":
        self.key("esc")

  def test_nothing_is_copied_after_a_scan(self):
    self.pressed()
    self.load(trees())
    self.assertEqual(self.s.view, "clean")
    self.run_it("_ask_copy")
    self.assertEqual(self.app.raw, [])
    self.assertIn("nothing was copied", self.s.message)

  def test_the_footer_is_read_again_when_the_cursor_comes_back(self):
    self.open(trees())
    self.assertIn(REMOVE + "det", self.read("home"))
    self.key("down")
    self.disk = {"/code/x/det": {"why": "it is locked"}}
    self.key("up")
    said = self.said()
    self.assertIn("looking at what is in the folder", said)
    self.assertNotIn("worktree remove", said)
    self.assertIn("no command: it is locked", self.read())

  def test_a_new_scan_throws_the_answers_away(self):
    self.open(trees())
    self.read("home")
    self.load(trees())
    self.look()
    said = self.said()
    self.assertIn("looking at what is in the folder", said)
    self.assertNotIn("worktree remove", said)

  def test_the_folders_of_the_whole_scan_are_asked_about(self):
    asked = []
    with mock.patch.object(clean, "worktree", lambda item, main, near=(): asked.append(near) or dict(NOTHING)):
      self.open(trees(), repo("b", [], path="/code/x/det/vendor"))
      self.read("home")
    self.assertIn("/code/x/det/vendor", asked[-1])
    self.assertIn("/code/x/wt", asked[-1])

  def test_what_is_not_green_is_not_listed(self):
    for r in (repo("a", [], [tree("det", oid=B, landed=dict(PROOF))]),
              repo("a", [branch("topic", oid=B, tree="/code/x/wt")], [tree("wt", branch="topic", oid=B)]),
              repo("a", [], [tree("det", clear=True, oid=B, landed=dict(PROOF))], error="odd")):
      self.open(r)
      self.assertEqual([k for k in self.s.page.keys if k[1] == "tree"], [], r["trees"])
      self.key("esc")

  def test_the_weaker_proof_in_the_footer(self):
    self.open(repo("a", [], [tree("det", clear=True, oid=B, landed=dict(PROOF, kind="content"))]))
    self.assertIn("weaker proof: file by file", self.read("home"))

  def test_what_else_is_lost(self):
    self.disk = {"/code/x/det": {"alone": True, "dropped": ["notes", "try.py"], "reflog": 2}}
    self.open(repo("a", [], [tree("det", clear=True, oid=B, landed=dict(PROOF))]))
    said = self.read("home")
    for words in ("dropped notes, try.py", "loses 2 commits only in its reflog", "leaves commit 2222222222 on no branch", REMOVE + "det"):
      self.assertIn(words, said)
    for tier in TIERS:
      self.s.tier = tier
      for w, h in ((50, 20), (40, 14)):
        self.assertEqual(self.app.draw(w, h).over, [])
        said = self.said(w, h)
        self.assertIn("loses", said, (w, h))
        self.assertIn("and more: open a larger window", said, (w, h))
    self.assertIn("loses 2 commits only in its reflog", self.said(148, 20))

  def test_what_the_disk_says_is_held_by_nothing_now(self):
    self.disk = {"/code/x/det": {"alone": True}}
    self.open(repo("a", [], [tree("det", clear=True, oid=B, landed=dict(PROOF), local="topic")]))
    self.assertIn("on no branch", self.read("home"))

  def test_what_cannot_be_told_still_has_the_command(self):
    self.disk = {"/code/x/det": {"alone": True, "dropped": None, "reflog": None}}
    self.open(repo("a", [], [tree("det", clear=True, oid=B, landed=dict(PROOF))]))
    said = self.read("home")
    for words in ("dropped cannot be told", "cannot tell what its reflog holds", REMOVE + "det"):
      self.assertIn(words, said)

  def test_one_commit_of_the_reflog(self):
    self.disk = {"/code/x/det": {"reflog": 1}}
    self.open(trees())
    self.assertIn("loses 1 commit only in its reflog", self.read("home"))

  def test_thousands_of_names_are_quick(self):
    names = ["src/app/module%04d.js" % i for i in range(4000)]
    at = time.monotonic()
    said = sweep._named(names, 144, ("ignored name",))
    self.assertLess(time.monotonic() - at, .1)
    self.assertRegex(said, r"^src/app/module0000\.js, .* and \d+ more$")
    self.assertLessEqual(len(said), 144)
    self.assertEqual(sweep._named(["a", "b"], 40, ("ignored name",)), "a, b")
    self.assertEqual(sweep._named(["x" * 50, "b"], 40, ("ignored name",)), "2 ignored names")


class Sized(Fake):
  def test_files_by_depth_and_name_then_folders_by_size(self):
    names = ["src/a/b/x.o", "vendor/", "b.bin", "dist/", "src/z", ".env", "cache/", "src/y"]
    sizes = {n: (len(n), True) for n in names}
    sizes.update({"vendor/": (4000, True), "dist/": (9000, True), "cache/": (0, False), "b.bin": (10 ** 6, True)})
    self.assertEqual([n for _, n, _ in sweep._sized(names, sizes)], [".env", "b.bin", "src/y", "src/z", "src/a/b/x.o", "cache/", "dist/", "vendor/"])

  def test_a_name_that_cannot_be_seen_is_quoted(self):
    names = [" ", "\u200b", "a\u200bb", "e\u0301", "\t/", "a b"]
    said = [words for words, _, _ in sweep._sized(names, dict.fromkeys(names, (5, True)))]
    for words in ("' ' 5 B", "'\\u200b' 5 B", "'a\\u200bb' 5 B", "e\u0301 5 B", "'\\t' 5 B", "a b 5 B"):
      self.assertIn(words, said)
    self.disk, self.sizes = {"/code/x/det": {"goes": ["\u200b", " "]}}, {}
    self.open(trees())
    self.key("home", "space")
    self.assertIn("det ' ' 0 B, '\\u200b' 0 B", self.ask())

  def test_the_footer_has_the_files_first_and_the_list_apart(self):
    self.disk = {"/code/x/det": {"goes": [".env", "node_modules/", "vendor/bundle/"]}}
    self.sizes = {".env": (1200, True), "node_modules/": (512 * 10 ** 6, True), "vendor/bundle/": (412 * 10 ** 6, True)}
    self.inner = [{"path": "tmp/probe", "what": "2 commits on no remote", "read": True}]
    self.open(trees())
    self.key("home")
    self.app.files.since -= 1
    self.app.draw(100, 36)
    self.run_it("_ask_files")
    said = self.said()
    for words in ("loses .env 1.2 KB, vendor/bundle 412 MB", "a git repo in tmp/probe: 2 commits on no remote", "also node_modules 512 MB"):
      self.assertIn(words, said)

  def test_what_was_not_counted(self):
    self.assertEqual(sweep._sized(["a/", "b/"], {"a/": (10, True), "b/": (0, False)}), [("b not counted", "b/", 0), ("a 10 B", "a/", 10)])


class Hints(Fake):
  """The keys of the moment in the footer: a hint is there when its key does what it says, and only then."""

  def hints(self, w=160, h=36):
    """{key: its words}, from left to right, as the footer's button row shows them."""
    c = self.app.draw(w, h)
    spans = {}
    for y, x0, x1, act in c.hits:
      if act[0] == "key":
        self.assertEqual(y, h - 2)
        spans[act[1]] = (min(x0, spans.get(act[1], (x0, x1))[0]), max(x1, spans.get(act[1], (x0, x1))[1]))
    return {k: "".join(cell[0] for cell in c.rows[h - 2][x0:x1]) for k, (x0, x1) in sorted(spans.items(), key=lambda s: s[1])}

  def hit(self, key, w=160):
    x, y = next((x, y) for y, x, _, act in self.app.draw(w, 36).hits if act == ("key", key))
    self.app._turned = None
    self.assertTrue(self.app.handle(("click", x, y)))
    self.app.draw(w, 36)

  def test_on_the_wall_and_on_a_repo_s_page(self):
    self.app.s.lazygit = "lazygit"
    main = lambda name: [tree("base", main=True, branch="main", path="/code/" + name)]
    self.load(repo("a", [branch("x", clear=True, oid=A)], main("a")), repo("b", [branch("y", commit=1)], main("b")))
    want = {"ctrl-x": "^x clear", "ctrl-g": "^g lazygit", "ctrl-f": "^f fetch", "ctrl-r": "^r reload"}
    self.assertEqual(list(self.hints().items()), list(want.items()))
    self.assertIn("^x clear  ^g lazygit  ^f fetch  ^r reload \u2502", self.app.draw(160, 36).text()[-2])
    self.hit("ctrl-r")
    self.assertEqual(self.scans, [True])
    self.hit("ctrl-f")
    self.assertIsInstance(self.s.box, popup.Ask)
    self.assertEqual(self.hints(), {})  # the keys belong to the box
    self.key("n")
    with mock.patch.object(self.app, "open_lazygit") as opened:
      self.hit("ctrl-g")
    opened.assert_called_once_with()
    self.hit("ctrl-x")
    self.assertEqual(self.s.view, "clean")
    self.key("esc")
    self.s.zoom("/code/b")
    self.assertEqual((self.s.view, list(self.hints())), ("tree", ["ctrl-g", "ctrl-f", "ctrl-r"]))  # nothing of b to clear
    self.key("esc")
    self.s.zoom("/code/a")
    self.assertIn("ctrl-x", self.hints())
    self.app.s.lazygit = None
    self.assertNotIn("ctrl-g", self.hints())
    self.key("?")
    self.assertEqual(self.hints(), {})

  def test_something_in_the_trash_is_something_to_clear(self):
    self.load(repo("a", [branch("x", commit=1)], removed=2))
    self.assertIn("ctrl-x", self.hints())

  def test_a_key_under_the_pointer_lights_up(self):
    self.load(repo("a", []))
    c = self.app.draw(160, 36)
    x, y = next((x, y) for y, x, _, act in c.hits if act == ("key", "ctrl-f"))
    self.assertIsNone(c.rows[y][x][2])
    self.assertEqual((c.rows[y][x][1], c.rows[y][x][3], c.rows[y][x + 3][1], c.rows[y][x + 3][3]), ("fg", True, "fg_mute", False))
    self.app.handle(("hover", x, y))
    self.assertEqual(self.app.draw(160, 36).rows[y][x][2], "surface_3")

  def test_tick_all_and_remove(self):
    self.weak = {"z"}
    self.open()
    self.assertEqual(self.hints(), {"space": "space tick", "a": "a all", "ctrl-r": "^r reload"})
    self.hit("space")
    self.assertEqual(self.names(), ["x"])
    self.assertEqual(self.hints(), {"space": "space untick", "a": "a all", "enter": "enter remove 1", "ctrl-r": "^r reload"})
    self.hit("a")
    self.assertEqual(self.names(), ["x", "y"])
    self.assertEqual(self.hints()["a"], "a none")
    self.hit("a")
    self.assertEqual(self.names(), [])
    self.assertNotIn("enter", self.hints())
    self.hit("space")
    self.hit("enter")
    self.assertIsInstance(self.s.box, popup.Ask)
    self.assertEqual(self.hints(), {})
    self.key("n")
    self.hit("ctrl-r")
    self.assertEqual(self.scans, [True])

  def test_no_tick_where_none_can_be(self):
    self.barred = {"/code/a": "%s, then look again" % clean.FETCH_FIRST}
    self.open()
    self.assertEqual(self.hints(), {"ctrl-f": "^f fetch", "ctrl-r": "^r reload"})
    for k in ("space", "a", "u", "y", "enter"):
      self.key(k)
      self.assertEqual((self.names(), self.s.box, self.later.waiting, self.app.raw), ([], None, {}, []), k)
    self.hit("ctrl-f")
    self.assertIsInstance(self.s.box, popup.Ask)

  def test_no_reload_while_a_scan_runs(self):
    self.load(repo("a", [branch("x", clear=True, oid=A)]))
    for view in ("wall", "tree", "clean"):
      self.s.view = "wall"
      if view == "tree":
        self.s.zoom("/code/a")
      elif view == "clean":
        self.key("ctrl-x")
        self.look()
      places = lambda: {act[1]: x for _, x, _, act in reversed(self.app.draw(160, 36).hits) if act[0] == "key"}
      before = places()
      self.assertIn("ctrl-r", before)
      self.s.busy = True
      self.assertNotIn("^r", self.app.draw(160, 36).text()[-2])
      self.assertEqual(dict(places(), **{"ctrl-r": before["ctrl-r"]}), before, view)  # nothing else moves
      self.key("ctrl-r")
      self.assertEqual(self.scans, [])
      self.s.busy = False

  def test_no_put_back_for_what_is_back(self):
    self.trash = {"/code/a": [gone("x", A), gone("was", B)]}
    self.open(repo("a", [branch("x", clear=True, oid=A)]))
    for name, want in (("x", False), ("was", True)):
      self.s.page.at = next(k for k, line in self.s.page.lines.items() if "entry" in line and line["name"] == name)
      self.assertEqual("u" in self.hints(), want, name)

  @mock.patch.dict(os.environ, LIDLESS_LAZYGIT="/bin/lazygit")
  def test_no_lazygit_without_a_checkout(self):
    self.app.s.lazygit = "lazygit"
    self.load(repo("a", [branch("x", commit=1)]))
    for view in ("wall", "tree"):
      self.assertNotIn("ctrl-g", self.hints(), view)
      self.key("ctrl-g")
      self.assertEqual(self.s.message, "no checkout to open lazygit in")
      self.s.zoom("/code/a")

  def test_the_general_ones_go_first(self):
    self.disk = {}
    self.open(trees())
    self.key("home", "space")
    self.app.files.since -= 1
    self.app.draw(100, 36)
    self.run_it("_ask_files")
    moment = ["space", "a", "enter", "y"]
    for w in range(40, 161):
      got = list(self.hints(w))
      if "ctrl-r" in got:
        self.assertEqual(got[:4], moment, w)
      else:
        self.assertEqual(got, moment[:len(got)], w)
    self.assertIn("ctrl-r", self.hints(160))

  def test_no_copy_while_one_is_under_way(self):
    self.open(trees())
    self.key("home")
    self.app.files.since -= 1
    self.app.draw(100, 36)
    self.run_it("_ask_files")
    at = self.app.draw(160, 36).text()[-2].index("y copy command")
    self.hit("y")
    self.assertNotIn("y", self.hints())
    self.assertEqual(self.app.draw(160, 36).text()[-2].index("y copy command"), at)
    self.run_it("_ask_copy")
    self.assertIn("y", self.hints())

  def test_put_back_below_removed(self):
    self.trash = {"/code/a": [gone("was")]}
    self.open()
    self.assertNotIn("u", self.hints())
    self.key("end")
    self.assertEqual(self.hints(), {"a": "a all", "u": "u put back", "ctrl-r": "^r reload"})
    self.hit("u")
    self.run_it("_cleaning")
    self.assertEqual([c[:4] for c in self.handed], [("restore", "/code/a", "branch", "was")])

  def test_copy_command_where_there_is_one(self):
    self.open(trees())
    self.key("home")
    at = lambda: next((l.index("y copy command") for l in self.app.draw(160, 36).text() if "y copy command" in l), None)
    coming = at()
    self.assertNotIn("y", self.hints())  # its place, deaf while the folder is read
    button = next(l for l in self.app.draw(160, 36).text() if " copy path " in l)
    self.assertIn(" copy command ", button)
    self.assertNotIn(("copy-command",), [h[-1][:1] for h in self.app.draw(160, 36).hits])
    self.app.files.since -= 1
    self.app.draw(100, 36)
    self.run_it("_ask_files")
    self.assertEqual((self.hints()["y"], at()), ("y copy command", coming))
    self.assertEqual(next(l for l in self.app.draw(160, 36).text() if " copy path " in l), button)
    self.hit("y")
    self.run_it("_ask_copy")
    self.assertEqual(len(self.app.raw), 1)
    self.disk = {"/code/x/det": {"why": "it has edits"}}
    self.key("end", "home")
    self.app.files.since -= 1
    self.app.draw(100, 36)
    self.run_it("_ask_files")
    self.assertIsNone(at())
    self.assertNotIn("copy command", " ".join(self.app.draw(160, 36).text()[-2:]))

  def test_room(self):
    self.app.s.lazygit = "lazygit"
    deep = "/home/user/code/a-rather-long-folder-name/app"
    self.trash = {deep: [gone("was")]}
    r = repo("a", [branch("x", clear=True, oid=A), branch("y", clear=True, oid=B)], path=deep, removed=1)
    general = ["ctrl-x", "ctrl-f", "ctrl-r", "ctrl-g"]  # the last goes first
    for view in ("wall", "clean"):
      if view == "clean":
        self.open(r, via="ctrl-x")
        self.key("space")
      else:
        self.load(r)
      for w in range(40, 161):
        row = self.app.draw(w, 36).text()[-2]
        got = self.hints(w)
        for k, words in got.items():
          self.assertRegex(words, r"^\S+ \S.*[a-z0-9]$", (view, w))
        if got:
          self.assertTrue(row.endswith(list(got.values())[-1] + " \u2502"), (view, w, row))
        if "\u2026" in row:  # a path that had to be cut
          self.assertGreaterEqual(len(row[row.index("\u2026"):].split("  ")[0].rstrip(" \u2502")), 16, (view, w, row))
        if view == "wall":
          self.assertEqual(sorted(got, key=general.index), general[:len(got)], (w, row))
        if view == "clean" and w >= 100:
          self.assertEqual(list(got)[:3], ["space", "a", "enter"], (w, row))

  def test_the_general_ones_stand_still(self):
    self.trash = {"/code/a": [gone("was")]}
    self.open()
    places = lambda: {act[1]: x for _, x, _, act in reversed(self.app.draw(160, 36).hits) if act[0] == "key" and act[1].startswith("ctrl")}
    first = places()
    for k in ("space", "down", "down", "end"):
      self.key(k)
      self.assertEqual(places(), first, k)


class Sizes(Fake):
  def test_every_size(self):
    long = "feature/" + "long-name-" * 9
    self.weak, self.barred = {"y"}, {"/code/b": "the clone is shallow, so nothing can be shown " * 3}
    self.trash = {"/code/a": [gone(long, B), gone("old", C, 31 * clone.DAY, folder="20261215-080000")]}
    self.no = {"z": "nothing shows that it has landed in origin/main " * 4}
    wide = repo("a", [branch(n, clear=True, oid=o) for n, o in ((long, A), ("y", B), ("z", C), ("\u6f22\u5b57" * 20, D))])
    for tier in TIERS:
      self.s.tier = tier
      self.open(wide, repo("b" * 60, [branch("q", clear=True, oid=A)], path="/code/b"), via="ctrl-x")
      self.key("a")
      self.ask()
      self.key("n")
      for w, h in ((148, 39), (100, 30), (50, 39), (40, 14)):
        self.s.page.move(-99)
        for _ in self.s.page.keys:
          c = self.app.draw(w, h)
          self.assertEqual(c.over, [], (tier, w, h, self.s.page.at))
          self.assertIsNotNone(next((1 for *_, a in c.hits if a == ("item",) + self.s.page.at), None), (tier, w, h))
          for act in ("ask-clean", "tick-all", "back", "quit"):
            self.assertTrue(any(a == (act,) for *_, a in c.hits), (w, act))
          self.s.page.move(1)
      self.key("esc")

  def test_all_by_taps_on_a_phone(self):
    self.load(repo("a", [branch("x", clear=True, oid=A)]))

    def tap(*act):
      y, x, *_ = next(hit for hit in self.app.draw(50, 39).hits if hit[-1][:len(act)] == act)
      self.app._turned = None
      self.app.handle(("click", x, y))
      self.app.draw(50, 39)
    tap("clear")
    self.run_it("_looking")
    tap("item")
    tap("ask-clean")
    self.run_it("_judge")
    self.app.draw(50, 39)
    self.app.boxed -= UNREAD
    tap("yes")
    self.trash = {"/code/a": [gone("x", A)]}
    self.run_it("_cleaning")
    self.app.boxed = 1e-9 - 9
    tap("close")
    tap("item")
    tap("put-back")
    self.run_it("_cleaning")
    self.assertEqual([h[0] for h in self.handed], ["remove", "restore"])
    self.app.boxed = 1e-9 - 9
    tap("close")
    tap("back")
    self.assertEqual(self.s.view, "wall")


class Real(Case):
  """Real git in a throwaway clone, through the lines of the page."""

  def look(self):
    r = repos.scan(repos.Found(self.c.d))
    proofs = landed.look(r)
    github.apply(r, None, github.recount(r, None, proofs), proofs)
    page = sweep.Page("", "wall")
    page.scanned([r])
    page.due = set()
    page.take({r["path"]: sweep.look(r)}, page.turn, [r])
    return page, r

  def work(self, *todo):
    told = []
    sweep.work(todo, sweep.Job(), lambda *one: told.append(one))
    return told

  def test_away_and_back_after_a_restart(self):
    c, refs, config = self.c, self.c.refs(), self.c.config()
    page, r = self.look()
    page.tick_all()
    self.assertEqual([line["name"] for line in page.chosen()], ["topic", "On main: landed"])
    self.assertEqual([sweep.judge(line) for line in page.chosen()], [("", [], True), ("", [], True)])
    told = self.work(*[("remove", line) for line in page.chosen()])
    self.assertEqual([t[2]["done"] for t in told], [True, True])
    self.assertNotIn("refs/heads/topic", c.refs())
    page, _ = self.look()  # nothing of the one before is left
    lines = [line for line in page.lines.values() if "entry" in line]
    self.assertEqual({line["name"] for line in lines}, {"topic", "On main: landed"})
    self.assertTrue(all(t[2]["done"] for t in self.work(*[("restore", line) for line in lines])))
    self.assertEqual((c.refs("refs/heads", "refs/remotes"), c.config()), ({k: v for k, v in refs.items() if k != "refs/stash"}, config))
    self.assertEqual(len(c.stashes()), 2)

  def test_an_undo_keeps_the_order_of_the_stashes(self):
    c = self.c
    c.g("stash", "store", "-m", "On main: twin", c.stashes()[1])
    was = c.stashes()
    self.assertEqual((len(was), len(set(was))), (3, 2))  # one commit under two messages
    item = lambda i, oid: {"key": (c.d, "stash", oid, i), "at": "app", "name": oid, "item": {"kind": "stash", "oid": oid, "name": "stash@{%d}" % i}}
    told = []
    for i, oid in enumerate(was):
      item_ = item(i, oid)
      c.g("update-ref", "refs/lidless/trash/20270115-08000%d/stash/%s" % (i, oid), oid)
      told.append(("remove", item_, {"done": True}))
    back = sweep.undoing(told, {c.d: sweep.removed(c.d, "app")})
    self.assertEqual([line["entry"]["oid"] for line in back], was[::-1])
    self.assertEqual(len({line["key"] for line in back}), len(was))

  def test_the_command_of_the_footer(self):
    c, tip, idea = self.c, self.c.rev("topic"), self.c.stashes()[1]
    c.g("stash", "drop", "-q", "stash@{1}")
    words = "On main: it's \"mine\" $(touch odd) `touch odd` !! \\"
    c.g("stash", "store", "-m", words, idea)
    page, r = self.look()
    self.work(*[("remove", line) for line in page.lines.values()])
    for line in self.look()[0].lines.values():
      command = sweep.by_hand(line["entry"], 140)
      self.assertTrue(command.startswith("by hand: git "))
      clone.sh(c.d, "sh", "-c", command[len("by hand: "):])
    self.assertEqual((c.rev("topic"), c.stashes()[0]), (tip, idea))
    self.assertEqual(c.g("log", "-g", "-1", "--format=%gs", "refs/stash"), words)
    self.assertFalse(os.path.exists(os.path.join(c.d, "odd")))

  def test_one_commit_twice_is_the_first(self):
    c = self.c
    c.g("stash", "store", "-m", "second name", c.stashes()[1])
    page, r = self.look()
    line, = [line for line in page.lines.values() if line["item"]["kind"] == "stash"]
    self.assertEqual((line["name"], line["item"]["name"], line["item"]["message"]), ("second name", "stash@{0}", "second name"))
    c.edit(50)
    c.g("stash", "push", "-qm", "another one")
    self.assertTrue(self.work(("remove", line))[0][2]["done"])
    self.assertIn("On main: landed", c.g("stash", "list"))
    self.assertNotIn("second name", c.g("stash", "list"))

  def test_the_scan_counts_what_was_removed(self):
    page, r = self.look()
    self.assertEqual(r["removed"], 0)
    self.work(*[("remove", line) for line in page.lines.values()])
    self.assertEqual(self.look()[1]["removed"], 2)  # not the commit of the reflog

  def test_what_moved_or_went_meanwhile_stays(self):
    c = self.c
    page, _ = self.look()
    page.tick_all()
    lines = page.chosen()
    c.g("checkout", "-q", "topic")
    tip = c.commit(33, "only here")
    c.g("checkout", "-q", "main")
    got = self.work(("remove", lines[0]))
    self.assertEqual((got[0][2]["done"], got[0][2]["why"], c.rev("topic")), (False, "it has moved since", tip))
    os.rename(c.d, c.d + "-away")
    got = self.work(("remove", lines[1]))
    self.assertFalse(got[0][2]["done"])
    self.assertIn("no git repo", got[0][2]["why"])


def files(top):
  """Every file and link below top."""
  return {os.path.relpath(os.path.join(at, f), top) for at, dirs, names in os.walk(top) for f in names + [d for d in dirs if os.path.islink(os.path.join(at, d))]}


class RealWorktrees(Case):
  """Real git: what the disk says of a worktree, and the command followed as it is printed."""
  look = Real.look

  def add(self, name="wt", *args):
    path = os.path.join(os.path.realpath(self.top), name)
    self.c.g("worktree", "add", "-q", *(args or ("--detach",)), path, "topic")
    return path

  def write(self, path, name, text="x\n"):
    at = os.path.join(path, name)
    os.makedirs(os.path.dirname(at), exist_ok=True)
    with open(at, "w") as f:
      f.write(text)

  def ignore(self, *patterns):
    self.write(self.c.common(), "info/exclude", "".join(p + "\n" for p in patterns))

  def read(self, name="wt"):
    """(the page, the line of that worktree, what was read of it)"""
    page, r = self.look()
    line, = [line for line in page.lines.values() if "tree" in line and line["name"] == name]
    page.files[line["key"]] = sweep.dropped(line)
    return page, line, page.files[line["key"]]

  def test_detached_and_merged(self):
    path = self.add()
    page, line, got = self.read()
    self.assertEqual((line["why"], line["branch"], line["tree"]["path"]), ("squashed into origin/main in %s" % self.c.rev("main~1")[:7], "", path))
    self.assertEqual(got, NOTHING)
    self.assertEqual(page.command(line["key"]), "git -C %s worktree remove %s" % (os.path.realpath(self.c.d), path))

  def test_on_a_merged_branch(self):
    self.add("wt", "-f")
    page, line, got = self.read()
    self.assertEqual((line["branch"], got["why"]), ("topic", ""))
    self.assertIn("squashed into origin/main", line["why"])
    self.assertIn("worktree remove", page.command(line["key"]))

  def test_the_main_checkout_on_a_merged_branch(self):
    self.c.g("checkout", "-q", "topic")
    page, line, got = self.read("app")
    self.assertIn("switch it to another branch", got["why"])
    self.assertEqual(page.command(line["key"]), "")

  def test_locked_with_and_without_a_reason(self):
    path = self.add("wt", "-f")
    for args, words in ((("--reason", "on a stick"), "it is locked: on a stick"), ((), "it is locked")):
      self.c.g("worktree", "lock", *args, path)
      page, line, got = self.read()
      self.assertEqual((got["why"], page.command(line["key"])), (words, ""))
      self.c.g("worktree", "unlock", path)

  def test_submodules(self):
    path = self.add("wt", "-f")
    self.c.g("-C", path, "update-index", "--add", "--cacheinfo", "160000,%s,module" % self.c.rev("main"))
    self.c.g("-C", path, "commit", "-qm", "a module")
    self.c.fetch("main", "topic")
    self.write(path, "module/stray", "mine\n")
    read = lambda: clean.worktree(repos._item("tree", "wt", path=path, branch="topic", oid=self.c.rev("topic")), os.path.realpath(self.c.d))
    got = read()
    self.assertEqual((got["why"], got["goes"]), ("", ["module/"]))  # git removes it, and whatever lies in there
    self.c.g("worktree", "remove", path)
    path = self.add("wt", "-f")
    os.rmdir(os.path.join(path, "module"))
    self.c.g("clone", "-q", self.c.d, os.path.join(path, "module"))
    self.c.g("-C", os.path.join(path, "module"), "checkout", "-q", "--detach", self.c.rev("main"))
    self.assertIn("submodules", read()["why"])

  def test_new_files_that_git_would_not_see(self):
    path = self.add()
    self.c.g("config", "status.showUntrackedFiles", "no")
    page, line, got = self.read()
    self.assertTrue(got["quiet"])
    command = page.command(line["key"])
    self.assertIn("-c status.showUntrackedFiles=normal", command)
    self.write(path, "made since")
    done = subprocess.run(["sh", "-c", command], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    self.assertNotEqual(done.returncode, 0)
    self.assertTrue(os.path.exists(os.path.join(path, "made since")))

  def test_what_goes_along(self):
    path = self.add()
    main = os.path.realpath(self.c.d)
    self.ignore("*.env", "log/", "link", "*.cfg")
    for name, text in ((".env", "mine\n"), ("log/deep/one", "x\n"), ("same.env", "both\n"), ("other.env", "here\n"), ("linked.cfg", "points back\n")):
      self.write(path, name, text)
    self.write(main, "same.env", "both\n")
    self.write(main, "other.env", "there\n")
    os.symlink(os.path.join(path, "linked.cfg"), os.path.join(main, "linked.cfg"))  # no copy: it is this very file
    os.symlink("nowhere", os.path.join(path, "link"))
    self.assertEqual(sorted(self.read()[2]["goes"]), [".env", "linked.cfg", "log/", "other.env"])

  def test_in_a_bare_layout_the_copy_is_the_one_in_base(self):
    c = self.c
    layout = os.path.join(os.path.realpath(self.top), "layout")
    os.makedirs(layout)
    os.rename(os.path.join(c.d, ".git"), os.path.join(layout, ".git"))
    c.d = layout
    c.g("config", "core.bare", "true")
    base = os.path.join(layout, "base")
    c.g("worktree", "add", "-q", base, "main")
    path = self.add()
    self.ignore("*.env")
    for at, name in ((path, "same.env"), (base, "same.env"), (path, "own.env")):
      self.write(at, name)
    self.assertEqual(self.read()[2]["goes"], ["own.env"])

  def test_what_cannot_be_read(self):
    path = self.add()
    real = repos.git
    def git(d, *args, **k):
      if args[:1] == ("ls-files",) and "-o" in args:
        raise repos.GitError("warning: could not open directory")
      return real(d, *args, **k)
    page, r = self.look()
    line, = [line for line in page.lines.values() if "tree" in line]
    with mock.patch.object(repos, "git", git):
      self.assertEqual(sweep.dropped(line), dict(NOTHING, why="what goes along for good cannot be read: warning: could not open directory", goes=None))

  def test_what_changed_since_the_scan(self):
    path = self.add("wt", "-f")
    page, r = self.look()
    line, = [line for line in page.lines.values() if "tree" in line]
    with open(os.path.join(path, "f"), "a") as f:
      f.write("an edit\n")
    self.assertIn("edits or new files", sweep.dropped(line)["why"])
    self.c.g("-C", path, "checkout", "-q", "f")
    self.c.g("-C", path, "checkout", "-q", "--detach", "main")
    self.assertIn("has moved", sweep.dropped(line)["why"])
    self.c.g("worktree", "remove", path)
    self.assertIn("gone or moved", sweep.dropped(line)["why"])

  def on_topic(self):
    return self.add("wt", "-f")

  def ask(self, path, branch="topic", near=()):
    """What the disk says of a worktree that stands on topic, or on where it is now when detached."""
    head = self.c.g("-C", path, "rev-parse", "HEAD")
    item = repos._item("tree", "wt", path=path, branch=branch, oid=head)
    return clean.worktree(item, os.path.realpath(self.c.d), near)

  def commit(self, path, name, text="x\n", **env):
    self.write(path, name, text)
    self.c.g("-C", path, "add", name)
    with mock.patch.dict(os.environ, env):
      self.c.g("-C", path, "commit", "-qm", name)
    return self.c.g("-C", path, "rev-parse", "HEAD")

  def test_a_repo_in_a_folder_that_git_tracks(self):
    path = self.on_topic()
    self.commit(path, "lib/deep/code")
    self.c.g("init", "-q", os.path.join(path, "lib"))
    self.assertIn("lib/.git", self.ask(path)["why"])
    shutil.rmtree(os.path.join(path, "lib", ".git"))
    self.write(path, "lib/deep/.git", "gitdir: /nowhere\n")
    with mock.patch.object(repos, "changes", lambda d: []):
      self.assertIn("lib/deep/.git", self.ask(path)["why"])

  def test_a_repo_below_in_another_case(self):
    path = self.add("wt", "-f")
    other = os.path.join(os.path.dirname(path), "WT", "vendor", "x")
    os.makedirs(os.path.join(path, "vendor", "x"))
    if not os.path.exists(other):
      self.skipTest("this disk tells wt from WT")
    self.assertIn("vendor/x is a repo", self.ask(path, near=[other])["why"])

  def test_a_commit_while_it_is_read(self):
    path, real = self.add(), clean._reflog_only

    def late(*args):
      self.c.g("-C", path, "commit", "-q", "--allow-empty", "-m", "late")
      return real(*args)
    with mock.patch.object(clean, "_reflog_only", late):
      page, line, got = self.read()
    self.assertIn("it has moved", got["why"])
    self.assertEqual(page.command(line["key"]), "")

  def test_a_worktree_or_a_repo_below(self):
    path = self.on_topic()
    self.ignore(".claude/", "vendor/")
    inner = os.path.join(path, ".claude", "in")
    self.c.g("worktree", "add", "-q", "--detach", inner, "main")
    self.assertIn(".claude/in", self.ask(path)["why"])
    self.c.g("worktree", "remove", inner)
    self.assertEqual(self.ask(path)["why"], "")
    self.c.g("init", "-q", os.path.join(path, "vendor", "x"))
    self.assertEqual(self.ask(path, near=[path, os.path.join(path, "vendor", "x"), path + "-other"])["why"], "")  # it is warned of
    self.assertEqual(self.ask(path, near=[path, path + "-other", os.path.join(path, "gone")])["why"], "")

  def test_a_ref_of_its_own(self):
    path = self.add()
    blob = self.c.g("-C", path, "rev-parse", "HEAD:f")
    for ref, oid in (("refs/worktree/x", blob), ("refs/bisect/bad", self.c.rev("main")), ("refs/rewritten/onto", self.c.rev("main"))):
      self.c.g("-C", path, "update-ref", ref, oid)
      self.assertIn(ref, self.ask(path, "")["why"])
      self.c.g("-C", path, "update-ref", "-d", ref)

  def test_files_that_a_detached_commit_dropped(self):
    path = self.add()
    self.commit(path, "notes", "long notes\n")
    self.c.g("-C", path, "rm", "-q", "notes")
    self.c.g("-C", path, "commit", "-qm", "drop notes")
    got = self.ask(path, "")
    self.assertEqual((got["alone"], got["dropped"]), (True, ["notes"]))
    self.c.g("branch", "keep", self.c.g("-C", path, "rev-parse", "HEAD"))
    got = self.ask(path, "")
    self.assertEqual((got["alone"], got["dropped"]), (False, []))
    self.c.g("branch", "-qD", "keep")
    with mock.patch.object(clean, "dropped", side_effect=repos.GitError("odd")):
      got = self.ask(path, "")
    self.assertEqual((got["why"], got["dropped"]), ("", None))

  def left(self, path, **env):
    """A commit that a checkout leaves behind, so that only the reflog of HEAD has it."""
    was = self.c.g("-C", path, "rev-parse", "HEAD")
    self.c.g("-C", path, "checkout", "-q", "--detach")
    new = self.commit(path, "idea", **env)
    self.c.g("-C", path, "checkout", "-q", was)
    return new

  def test_commits_that_only_its_reflog_holds(self):
    path = self.add()
    self.assertEqual(self.ask(path, "")["reflog"], 0)
    idea = self.left(path)
    count = lambda: self.ask(path, "")["reflog"]
    self.assertEqual(count(), 1)
    self.c.g("tag", "keep", idea)
    self.assertEqual(count(), 0)
    self.c.g("tag", "-d", "keep")
    other = self.add("other")
    self.c.g("-C", other, "checkout", "-q", "--detach", idea)
    self.assertEqual(count(), 0)  # another HEAD holds it
    self.c.g("-C", other, "checkout", "-q", "--detach", "main")
    self.assertEqual(count(), 0)  # and then its reflog
    self.c.g("worktree", "remove", other)
    self.assertEqual(count(), 1)
    self.c.g("branch", "was", idea)
    self.c.g("branch", "-qf", "was", "main")
    self.assertEqual(count(), 0)  # the reflog of a branch holds it

  def test_what_packed_refs_hold_stays(self):
    path = self.add()
    self.c.g("tag", "keep", self.left(path))
    self.c.g("pack-refs", "--all")
    self.assertEqual(self.ask(path, "")["reflog"], 0)

  def test_a_branch_whose_worktree_is_not_green(self):
    path = self.add("wt", "-f")
    mine = self.c.g("-C", path, "commit-tree", "-p", "HEAD", "-m", "only here", "HEAD^{tree}")
    self.c.g("-C", path, "update-ref", "refs/worktree/x", mine)  # nothing to see on the branch itself
    page, _ = self.look()
    self.assertEqual([line for line in page.lines.values() if "tree" in line], [])

  def test_commits_of_others_in_its_reflog(self):
    path = self.add()
    self.left(path, GIT_AUTHOR_EMAIL="b@example.com", GIT_COMMITTER_EMAIL="b@example.com")
    self.assertEqual(self.ask(path, "")["reflog"], 0)

  def test_a_reflog_that_cannot_be_read(self):
    path = self.add()
    with mock.patch.object(clean, "_reflog_only", side_effect=repos.GitError("odd")):
      got = self.ask(path, "")
    self.assertEqual((got["why"], got["reflog"]), ("", None))

  def test_a_copy_that_was_edited_since(self):
    path = self.add()
    self.ignore("*.env")
    self.write(path, "a.env", "mine\n")
    self.write(os.path.realpath(self.c.d), "a.env", "mine\n")
    self.assertEqual(self.ask(path, "")["goes"], [])
    at = os.path.join(path, "a.env")
    was = os.stat(at)
    self.write(path, "a.env", "MINE\n")
    os.utime(at, ns=(was.st_atime_ns, was.st_mtime_ns))
    self.assertEqual(self.ask(path, "")["goes"], ["a.env"])

  def test_something_unfinished(self):
    path = self.on_topic()
    self.c.g("-C", path, "merge", "-q", "--no-commit", "--no-ff", "-s", "ours", "main")
    self.assertIn("not finished", self.ask(path)["why"])

  def test_the_folder_of_submodules(self):
    path = self.on_topic()
    os.makedirs(os.path.join(self.c.g("-C", path, "rev-parse", "--absolute-git-dir"), "modules"))
    self.assertIn("submodules", self.ask(path)["why"])

  def test_where_git_says_nothing(self):
    path = self.on_topic()
    with mock.patch.object(repos, "changes", side_effect=repos.GitError("odd")):
      self.assertEqual(self.ask(path)["why"], "whether it has changed cannot be told: odd")

  def test_only_the_commit_or_only_the_branch_has_moved(self):
    path = self.on_topic()
    was = repos._item("tree", "wt", path=path, branch="topic", oid=self.c.rev("topic"))
    why = lambda: clean.worktree(was, "")["why"]
    self.c.g("-C", path, "checkout", "-qb", "same")
    self.assertIn("has moved", why())
    self.c.g("-C", path, "checkout", "-q", "--ignore-other-worktrees", "topic")
    self.assertEqual(why(), "")
    self.commit(path, "more")
    self.assertIn("has moved", why())

  def test_a_folder_of_the_main_checkout_that_links_to_this_one(self):
    path = self.on_topic()
    self.commit(path, "cfg/keep")
    self.ignore("*.env")
    self.write(path, "cfg/a.env")
    os.symlink(os.path.join(path, "cfg"), os.path.join(os.path.realpath(self.c.d), "cfg"))
    self.assertEqual(self.ask(path)["goes"], ["cfg/a.env"])

  def follow(self, name):
    """Make a worktree with all that can lie in one, follow the command of its footer, and give what is gone."""
    path = self.add(name)
    main = os.path.realpath(self.c.d)
    self.ignore("*.env", "log/", "link")
    for n in (".env", "log/one", "copy.env"):
      self.write(path, n)
    self.write(main, "copy.env")
    os.symlink("nowhere", os.path.join(path, "link"))
    top = os.path.realpath(self.top)
    before, refs = files(top), self.c.refs()
    tracked = set(self.c.g("-C", path, "ls-files").split("\n"))
    item = repos._item("tree", name, path=path, oid=self.c.rev("topic"))
    got = clean.worktree(item, main)
    self.assertEqual((got["why"], sorted(got["goes"])), ("", [".env", "log/"]))
    page = sweep.Page("", "wall")
    key = (main, "tree", path, item["oid"])
    page.lines, page.files = {key: {"tree": item}}, {key: got}
    clone.sh(main, "sh", "-c", page.command(key))
    gone = before - files(top)
    self.assertFalse(os.path.exists(path))
    self.assertEqual(self.c.refs(), refs)
    admin = os.path.join("app", ".git", "worktrees") + os.sep
    mine = os.path.relpath(path, top) + os.sep
    self.assertTrue(all(f.startswith((mine, admin)) for f in gone), gone)
    lost = {f[len(mine):] for f in gone if f.startswith(mine)}
    self.assertEqual(lost - tracked - {".git", "copy.env", "link"}, {".env", "log/one"})

  def test_the_command_followed_in_sh(self):
    self.follow("wt")

  def test_the_command_for_a_folder_with_a_space_a_quote_and_a_newline(self):
    self.follow("my \"w t\" it's\nodd $(x)")


class Removal(TreeCase):
  """A worktree ticked, asked about, removed and put back: the page over real repos, only its threads in the test."""
  send, key, where, said, click, ask, yes, run_it = (test_app.Case.send, test_app.Case.key, test_app.Case.where, Fake.said,
                                                    Fake.click, Fake.ask, Fake.yes, Fake.run_it)

  def setUp(self):
    super().setUp()
    self.later = Later()
    patch = mock.patch("lidless.app.threading", self.later)
    patch.start()
    self.addCleanup(patch.stop)
    self.app = App(["/nowhere"], config.Settings(), "nerd", False)
    self.s, self.app.run_id = self.app.s, 1
    self.app.start = lambda fresh=False: None
    self.addCleanup(os.chdir, os.getcwd())
    self.ignore("*.env", "log/", "tmp/", "vendor/")

  def open(self):
    r = repos.scan(repos.Found(self.c.d))
    proofs = landed.look(r)
    github.apply(r, None, github.recount(r, None, proofs), proofs)
    self.s.busy, self.s.view, self.s.page, self.s.box = True, "wall", None, None
    self.send("found", [(r["path"], r["name"])])
    self.send("scanned", r)
    self.send("done")
    self.key("ctrl-x")
    self.run_it("_looking")
    return self.said()

  def rescan(self):
    """The scan after the work, on the page that is open."""
    r = repos.scan(repos.Found(self.c.d))
    proofs = landed.look(r)
    github.apply(r, None, github.recount(r, None, proofs), proofs)
    self.app.s.busy, self.s.box = True, None
    self.send("found", [(r["path"], r["name"])])
    self.send("scanned", r)
    self.send("done")
    self.app.draw(100, 36)
    self.run_it("_looking")

  def footer(self, name):
    """Stand on a line until its folder is read."""
    self.s.page.at = self.line(name)
    self.app.draw(100, 36)
    self.app.files.since -= 1
    self.app.draw(100, 36)
    self.run_it("_ask_files")

  def line(self, name):
    return next(k for k, line in self.s.page.lines.items() if line["name"] == name)

  def tick(self, *names):
    for name in names:
      self.s.page.at = self.line(name)
      self.key("space")

  def clear(self):
    self.yes()
    self.run_it("_cleaning")
    return self.s.box

  def notes(self):
    return " | ".join(map(str, self.s.box.notes))

  def must(self):
    return " | ".join(map(str, self.s.box.notes[:self.s.box.must]))

  def test_tick_question_yes_gone_and_back(self):
    for branch in ("", "topic"):
      with self.subTest(branch=branch):
        name = "wt" + branch
        t = self.add(name, branch)
        self.open()
        self.tick(name)
        self.assertEqual([k[1] for k in self.s.page.ticks], ["tree"])
        self.ask()
        self.assertEqual(self.s.box.question, "Remove 1 worktree in app?")
        self.assertEqual(self.notes(), "REMOVES: " + name)
        done = self.clear()
        self.assertEqual((done.title, done.lines), ("1 removed", []))
        self.assertFalse(os.path.exists(t.d))
        self.app.draw(100, 36)
        self.app.boxed -= UNREAD
        self.key("u")
        self.run_it("_cleaning")
        self.assertEqual((self.s.box.title, self.s.box.lines, self.s.box.hint), ("1 put back", [], "ignored files do not come back"))
        self.assertEqual((t.rev("HEAD"), t.g("branch", "--show-current")), (self.c.rev("topic"), branch))
        self.open()
        self.tick(name)
        self.ask()
        self.clear()
        self.assertNotIn("is back", self.said(160))  # the scan in hand is from before
        said = self.open()
        self.assertIn(("branch", "topic"), [k[1:3] for k in self.s.page.keys])  # its branch stays, and is free now
        self.assertIn("of app, " + ("on topic" if branch else "detached"), said)
        self.s.page.at = next(k for k, line in self.s.page.lines.items() if "entry" in line and line["name"] == name)
        self.assertIn("by hand", self.said(160))
        self.key("u")
        self.run_it("_cleaning")
        self.assertEqual((self.s.box.title, self.s.box.bad), ("1 put back", False), self.s.box.lines)
        self.assertEqual(t.rev("HEAD"), self.c.rev("topic"))
        self.assertIn("is back", self.open())

  def test_the_command_in_the_trash_followed_in_sh(self):
    for branch, room in (("", 10 ** 5), ("topic", 10 ** 5), ("topic", None)):  # however long the folder for temporary files is
      with self.subTest(branch=branch, room=room):
        self.c = self.copy("h%s%s" % (branch, room))
        self.ignore("*.env")
        t = self.add("wt%s%s" % (branch, room), branch)
        self.put(t.d, "a.env")
        head = t.rev("HEAD")
        self.assertEqual(clean.remove(self.c.d, [self.item(t, goes=["a.env"])], time.time())[0]["done"], True)
        line, = [x for x in sweep.removed(self.c.d, "app") if x["entry"]["kind"] == "tree"]
        # where the whole of it has no room, the part that leaves it detached
        command = sweep.by_hand(line["entry"], room or len(sweep.by_hand(line["entry"], 10 ** 5)) - 1)
        self.assertEqual(command.startswith("by hand, detached: "), room is None, command)
        clone.sh(self.top, "sh", "-c", command.partition(": ")[2])
        self.assertEqual(t.rev("HEAD"), head)
        self.assertEqual(self.c.g("-C", t.d, "rev-parse", "--abbrev-ref", "HEAD"), "HEAD" if room is None or not branch else branch)
        self.assertFalse(os.path.exists(os.path.join(t.d, "a.env")))  # as the footer says

  def test_a_name_off_the_list_is_warned_of_with_its_size(self):
    t = self.add()
    self.put(t.d, ".env", "x" * 1200)
    self.put(t.d, "vendor/big", "x" * 48000)
    self.put(t.d, "log/run", "x" * 3000)
    self.open()
    self.footer("wt")
    said = self.said()
    self.assertIn("loses .env 1.2 KB, vendor 48 KB", said)
    self.assertIn("log 3.0 KB", said)
    self.tick("wt")
    self.ask()
    self.assertEqual("wt: .env 1.2 KB, vendor 48 KB", self.must())
    self.assertNotIn("log", self.must())
    self.assertIn("ALSO: log, 3.0 KB", self.notes())
    c = self.app.draw(100, 36)
    hue = lambda words: next(row[line.index(words)][1] for line, row in zip(c.text(), c.rows) if words in line)
    self.assertEqual((hue(".env 1.2 KB"), hue("log, 3.0 KB")), ("orange", "fg_mute"))
    done = self.clear()
    self.assertEqual((done.title, done.lines), ("1 removed", []))

  def test_a_size_has_a_colour_of_its_own(self):
    t = self.add()
    for name, size in ((".env", 1200), ("b.env", 5), ("vendor/big", 48000), ("log/run", 3000)):
      self.put(t.d, name, "x" * size)
    self.open()
    self.footer("wt")
    def hues(w, h):
      """{colour: the words in it}, of the lines that have a size."""
      found = {}
      for row in self.app.draw(w, h).rows:
        if re.search(r"\d [KM]?B\b", "".join(cell[0] for cell in row)):
          for colour, run in itertools.groupby(row, key=lambda cell: cell[1]):
            found.setdefault(colour, []).append("".join(cell[0] for cell in run).strip(" ,"))
      return found
    for w, h in ((100, 36), (62, 23), (50, 39), (100, 16)):
      found = hues(w, h)
      self.assertIn("1.2 KB", found["fg_dim"], (w, h))
      self.assertFalse([x for colour in ("orange", "fg_mute") for x in found.get(colour, ()) if re.search(r"\d [KM]?B\b", x)], (w, h, found))
    self.assertIn(".env", hues(100, 36)["orange"])
    self.assertIn("loses", hues(100, 36)["fg_mute"])
    self.tick("wt")
    self.ask()
    self.assertEqual(len(self.app.draw(100, 36).lines(palette.BUILTIN)), 36)  # a colour that no palette has would stop lidless
    found = hues(100, 36)
    self.assertLessEqual({"1.2 KB", "5 B", "48 KB", "3.0 KB"}, set(found["fg_dim"]))
    self.assertIn("b.env", found["orange"])
    self.assertIn("log", found["fg_mute"])

  def test_a_folder_and_a_file_that_git_names_in_it_count_once(self):
    t = self.add()
    self.put(t.d, "config/local.env", "x" * 300)
    self.put(t.d, "config/other.env", "x" * 40)
    self.ignore("config/local.env", "config/other.env")
    self.open()
    self.tick("wt")
    self.ask()  # git names config/ as well as the two files in it
    self.assertIn("wt: config/local.env 300 B, config/other.env 40 B", self.must().split(" | "))

  def test_twelve_files_and_six_folders_and_the_rest_with_its_size(self):
    t = self.add()
    self.ignore("*.env", "build*/")
    for n in range(14):
      self.put(t.d, "%02d.env" % n, "x" * (900 - n))
    for n in range(8):
      self.put(t.d, "build%d/out" % n, "x" * (20000 - 1000 * n))
    self.open()
    self.tick("wt")
    self.ask()
    self.assertIn("11.env 889 B, build0 20 KB", self.must())
    self.assertTrue(self.must().endswith("build5 15 KB and 2 more files and 2 more folders, 29 KB"), self.must())
    self.assertIn("yes", self.s.box.tiles)  # a warning and no block

  def test_a_low_window_names_fewer_and_still_has_a_yes(self):
    self.ignore("*.env", "build*/")
    for name in ("one", "two", "three"):
      t = self.add(name)
      for n in range(12):
        self.put(t.d, "a-rather-long-name-%02d.env" % n, "x" * 900)
      for n in range(6):
        self.put(t.d, "build-with-a-long-name-%d/out" % n, "x" * 20000)
    self.open()
    self.tick("one", "two", "three")
    self.ask()
    seen = []
    for w, h in ((148, 90), (148, 39), (50, 39), (50, 24)):
      rows = self.app.draw(w, h).text()
      x0, y0, x1, y1 = self.s.box.box
      said = " ".join(" ".join(row[x0 + 1:x1 - 1] for row in rows[y0 + 1:y1 - 1]).split())
      with self.subTest((w, h)):
        self.assertIn("yes", self.s.box.tiles)
        for name in ("one", "two", "three"):
          self.assertIn("%s a-rather-long-name-00.env 900 B, " % name, said)
      seen.append(said.count(".env"))
    self.assertEqual((seen[0], seen[-1], sorted(seen, reverse=True)), (36, 3, seen))
    self.assertIn("and 11 more files and 5 more folders, 110 KB", said)
    said = self.said(50, 16)
    self.assertIn("yes", self.s.box.tiles)
    self.assertIn("LOSES 3 worktrees: 3 x a-rather-long-name-00.env 2.7 KB, 3 x build-with-a-long-name-0 60 KB and 33 more files and 15 more folders, 330 KB", said)

  def test_the_tiles_stay_for_many_names_of_one_that_was_not_read(self):
    t = self.add()
    self.ignore("*.env", "build*/", "log/")
    self.put(t.d, "log/run.txt", "x" * 3000)
    for n in range(12):
      self.put(t.d, "a-rather-long-name-of-a-file-%02d.env" % n, "x" * 900)
    self.open()
    self.tick("wt")
    for w, h in ((50, 39), (100, 30), (148, 39)):
      with self.subTest((w, h)):
        self.key("enter")
        self.app.draw(w, h)
        waiting = self.s.box.waiting
        self.run_it("_judge")
        self.assertIn("log, 3.0 KB", self.said(w, h))  # what is on the list is no longer folded
        self.assertEqual(self.s.box.tiles["yes"], waiting)
        self.app.handle(("key", "n"))
        self.s.page.files.clear()  # as if nobody had read it

  def test_a_small_file_is_named_before_what_is_large(self):
    t = self.add()
    self.ignore("*.env", "config/local.yml", *["build%d/" % n for n in range(7)])
    for n in range(7):
      self.put(t.d, "build%d/out" % n, "x" * 20000)
    self.put(t.d, "config/local.yml", "x" * 340)
    self.put(t.d, ".env", "x" * 90)
    self.open()
    self.footer("wt")
    for w, h in ((148, 39), (50, 39)):
      self.assertRegex(self.said(w, h), r"loses \.env 90 B(, config/local.yml 340 B, build0 20 KB)?( and \d more|, )")
    self.tick("wt")
    self.ask()
    self.assertIn("wt: .env 90 B, config/local.yml 340 B, build0 20 KB", self.must())
    self.assertIn(".env 90 B, config/local.yml 340 B", self.said(50, 39))

  def test_the_list_is_read_at_each_question(self):
    t = self.add()
    self.put(t.d, ".env")
    path = os.path.join(self.top, "lidless.conf")
    with mock.patch.dict(os.environ, LIDLESS_CONFIG=path):
      self.open()
      self.tick("wt")
      self.ask()
      self.assertIn(".env", self.must())
      self.key("n")
      with open(path, "w") as f:
        f.write("clean_ignored=*.env\n")
      self.ask()
      self.assertEqual(self.must(), "")
      self.assertIn("LOSES: .env, 5 B", self.notes())

  def test_a_new_ignored_file_keeps_the_worktree(self):
    t = self.add()
    self.open()
    self.tick("wt")
    self.ask()
    self.put(t.d, "late.env")
    done = self.clear()
    self.assertEqual(done.title, "1 not")
    self.assertIn("app: worktree wt stays: new since the question: late.env", done.lines)
    self.assertTrue(os.path.exists(os.path.join(t.d, "late.env")))

  def test_a_nested_repo_is_named_and_goes_after_a_yes(self):
    t = self.add()
    probe = os.path.join(t.d, "tmp", "probe")
    self.c.g("init", "-q", probe)
    for n in "ab":
      self.c.g("-C", probe, "commit", "-q", "--allow-empty", "-m", n)
    self.open()
    self.footer("wt")
    self.assertIn("a git repo in tmp/probe: 2 commits, no remote", self.said(148))
    self.tick("wt")
    self.ask()
    self.assertIn("wt: a git repo in tmp/probe: 2 commits, no remote", self.must())
    self.assertEqual(self.clear().title, "1 removed")
    self.assertFalse(os.path.exists(probe))

  def test_a_worktree_of_another_clone_in_there_stays_with_why(self):
    t = self.add()
    other = self.copy("other")
    other.g("worktree", "add", "-q", "--detach", os.path.join(t.d, "tmp", "wt"), "topic")
    self.open()
    self.tick("wt")  # before the footer has read it, which takes the box away
    self.assertIn("stays: the worktree tmp/wt is in it: look at that one first", self.ask())
    self.app.boxed -= UNREAD
    self.key("esc")
    self.footer("wt")
    self.assertIn("no command: the worktree tmp/wt is in it", self.said(148))

  def test_a_nested_repo_that_changes_after_the_question_keeps_it(self):
    t = self.add()
    probe = os.path.join(t.d, "tmp", "probe")
    self.c.g("clone", "-q", self.c.d, probe)
    self.open()
    self.tick("wt")
    self.ask()
    self.assertIn("a git repo in tmp/probe: all of it is on its remote", self.must())
    self.c.g("-C", probe, "commit", "-q", "--allow-empty", "-m", "late")
    done = self.clear()
    self.assertIn("a git repo has changed since the question: tmp/probe", " ".join(done.lines))
    self.assertTrue(os.path.isdir(probe))

  def test_what_the_time_did_not_reach_is_asked_again_without_a_limit(self):
    t = self.add()
    self.c.g("init", "-q", os.path.join(t.d, "tmp", "probe"))
    self.open()
    self.tick("wt")
    with mock.patch.object(sweep, "LOOK_S", 0):
      self.ask()
      self.assertIn("is not known: tmp, not all of it was looked through", self.must())
      done = self.clear()
      self.assertIn("a git repo has changed since the question: tmp/probe", " ".join(done.lines))
      self.rescan()
      self.rescan()  # the one after the work still says why it stayed, the next one is of the user
      self.tick("wt")
      self.ask()
      self.assertIn("a git repo in tmp/probe: no remote", self.must())
      self.assertEqual(self.clear().title, "1 removed")

  def test_a_branch_a_stash_and_a_worktree_in_one_go(self):
    t = self.add()
    self.open()
    self.key("a")
    self.assertEqual(sorted(k[1] for k in self.s.page.ticks), ["branch", "stash", "tree"])
    self.ask()
    self.assertEqual(self.s.box.question, "Remove 1 branch and 1 worktree and 1 stash in app?")
    self.assertEqual(self.clear().title, "3 removed")
    self.assertFalse(os.path.exists(t.d))
    self.assertNotIn("refs/heads/topic", self.c.refs())

  def boxed(self, *names, **k):
    """The question for worktrees of these names, each with this in its folder."""
    got = {**{"why": "", "goes": [], "rest": [], "listed": [], "sizes": {}, "repos": [], "dropped": [], "reflog": 0, "alone": False}, **k}
    lines = [{"key": ("/code/app", "tree", "/%d/%s" % (i, name), A), "at": "app", "name": name, "item": {"kind": "tree", "exact": i > 0}} for i, name in enumerate(names)]
    return sweep.question([(line, ("", got, i > 0)) for i, line in enumerate(lines)], [], None)

  def test_each_one_that_goes_is_named(self):
    probe = [{"path": "tmp/probe", "what": "2 commits, no remote", "read": True, "mark": 1}]
    names = lambda box: [str(note) for note in box.notes]
    both = {"sizes": {"log/": (5, True), ".env": (5, True)}}
    self.assertEqual(names(self.boxed("a", "b", listed=["log/"], **both)), ["WEAKER PROOF: a", "LOSES: log, 10 B", "THE REST: b"])
    self.assertEqual(names(self.boxed("a", "b", rest=[".env"], listed=["log/"], **both)), ["a: .env 5 B", "b: .env 5 B", "WEAKER PROOF: a", "ALSO: log, 10 B"])
    self.assertEqual(names(self.boxed("a", "b", repos=probe))[2:], ["WEAKER PROOF: a"])
    box = self.boxed("a", "b", rest=[".env"], **both)
    together = [[str(note) for note in notes] for notes, *_ in box.shorter if notes[0].label == "LOSES"]
    self.assertTrue(together)
    for notes in together:
      self.assertEqual(notes, ["LOSES: 2 worktrees: 2 x .env 10 B", "WEAKER PROOF: a", "REMOVES: a, b"])

  def test_one_that_comes_back_detached_is_told(self):
    t = self.add("wt", "topic")
    self.open()
    self.tick("wt")
    self.ask()
    self.clear()
    self.c.g("branch", "-f", "topic", "main")
    self.app.draw(100, 36)
    self.app.boxed -= UNREAD
    self.key("u")
    self.run_it("_cleaning")
    self.assertEqual((self.s.box.title, self.s.box.hint, self.s.box.bad), ("1 put back", "ignored files do not come back", True))
    said, = self.s.box.lines
    self.assertEqual(said, "app: worktree wt is back, but it is detached, not on topic: it has moved")
    self.assertTrue(os.path.isdir(t.d))

  def test_a_repo_alone_goes_for_good_in_so_many_words(self):
    box = self.boxed("a", "b", "c", listed=["tmp/"], sizes={"tmp/": (5, True)}, repos=[{"path": "tmp/probe", "what": "2 commits, no remote", "read": True, "mark": 1}])
    for w in range(30, 160, 10):
      for h in range(7, 40):
        c = canvas.Canvas(w, h)
        popup.draw_ask(c, box)
        if "yes" in box.tiles:
          self.assertIn("LOSES", "".join(c.text()), (w, h))

  def test_a_name_that_cannot_be_shown_is_no_name_of_the_one_above(self):
    for name in ("\u200b", "  "):
      self.assertEqual([note.label for note in self.boxed("export", name, rest=[".env"], sizes={".env": (5, True)}).notes[:2]], ["export", ascii(name)])

  def test_the_weaker_proof_comes_before_what_was_dropped(self):
    box = self.boxed(*"abcdefghij", dropped=["notes.txt"])
    popup.draw_ask(canvas.Canvas(80, 24), box)
    self.assertEqual(box.notes[0].label, "WEAKER PROOF")

  def test_what_is_on_the_list_is_in_no_backup_either(self):
    self.assertIn("LOSES: log, 5 B", map(str, self.boxed("a", listed=["log/"], sizes={"log/": (5, True)}).notes))

  def test_two_worktrees_of_one_name_have_a_line_each(self):
    box = self.boxed("wt", "wt", rest=[".env"], sizes={".env": (5, True)})
    self.assertEqual([[text for _, text, *_ in parts] for note in popup._lay(box.notes[:2], 66) for parts in note][1:], [["wt", ".env 5 B"]] * 2)

  def test_two_worktrees_of_one_repo(self):
    a, b = self.add("one"), self.add("two")
    self.put(a.d, "a.env")
    self.put(b.d, "b.env")
    self.open()
    self.tick("one", "two")
    self.ask()
    self.assertEqual(self.s.box.question, "Remove 2 worktrees in app?")
    for words in ("one: a.env 5 B", "two: b.env 5 B"):
      self.assertIn(words, self.must())
    self.assertEqual(self.clear().title, "2 removed")
    self.assertEqual(self.listed(), [os.path.realpath(self.c.d)])

  def test_an_agent_in_the_folder(self):
    t = self.add()
    self.open()
    self.tick("wt")
    os.makedirs(os.path.join(t.d, "log"))
    self.send("agents", [(os.path.join(t.d, "log"), {})])
    self.assertEqual(self.s.page.ticks, {})
    self.assertIn("stays: an agent is at work in it", self.said(148))
    self.key("space")
    self.assertEqual((self.s.page.ticks, self.s.message), ({}, "an agent is at work in it"))
    self.key("y")
    self.assertEqual(self.app.raw, [])

  def test_an_agent_that_comes_before_the_question(self):
    t = self.add()
    swd = self.put(self.top, "swd", "#!/bin/sh\necho '%s'\n" % json.dumps({"version": 1, "agents": [{"cwd": t.d}]}))
    os.chmod(swd, 0o755)
    self.open()
    self.tick("wt")
    with mock.patch.dict(os.environ, LIDLESS_SWD=swd), mock.patch.object(deck, "LIMIT_S", 30):
      said = self.ask()
    self.assertIn("nothing can go", said)
    self.assertIn("app: worktree wt stays: an agent is at work in it", self.s.box.lines)

  def test_an_agent_that_comes_after_the_question(self):
    t = self.add()
    swd = self.put(self.top, "swd", "#!/bin/sh\necho '%s'\n" % json.dumps({"version": 1, "agents": [{"cwd": t.d}]}))
    os.chmod(swd, 0o755)
    self.open()
    self.tick("wt")
    self.ask()
    with mock.patch.dict(os.environ, LIDLESS_SWD=swd):
      done = self.clear()
    self.assertIn("app: worktree wt stays: an agent is at work in it", done.lines)
    self.assertTrue(os.path.exists(t.d))

  def test_lidless_runs_in_the_folder(self):
    t = self.add()
    os.chdir(t.d)
    said = self.open()
    self.assertIn("stays: lidless runs in it", self.said(148))
    self.key("a")
    self.assertNotIn("tree", [k[1] for k in self.s.page.ticks])

  def test_what_the_footer_reads_as_refused_has_no_box(self):
    t = self.add()
    self.open()
    self.put(t.d, "new file")
    self.tick("wt")
    self.assertEqual(len(self.s.page.ticks), 1)
    self.footer("wt")
    self.assertEqual(self.s.page.ticks, {})
    self.assertFalse(self.s.page.may(self.line("wt")))
    self.assertIn("stays: it has edits or new files", self.said(148))

  def test_no_yes_without_room_for_what_goes(self):
    t = self.add()
    for n in range(6):
      self.put(t.d, "a-rather-long-name-of-a-file-%d.env" % n)
    self.open()
    self.tick("wt")
    self.ask()
    self.app.draw(40, 7)
    self.assertNotIn("yes", self.s.box.tiles)
    self.assertIn("too small to name what goes for good", self.said(40, 7))

  def test_the_box_keeps_still(self):
    t = self.add()
    for n in range(6):
      self.put(t.d, "a-rather-long-name-of-a-file-%d.env" % n)
    self.c.g("init", "-q", os.path.join(t.d, "tmp", "probe"))
    for read in (False, True):
      self.open()
      if read:
        self.footer("wt")
      self.key("a", "enter")
      self.said()
      one = self.s.box
      self.run_it("_judge")
      self.said()
      two = self.s.box
      self.assertIs(two.after, one)
      self.assertEqual((two.tiles["no"], two.tiles["yes"]), (one.tiles["no"], one.waiting), read)
      self.assertEqual((two.box[0], two.box[2], two.box[3]), (one.box[0], one.box[2], one.box[3]), read)
      if read:
        self.assertEqual(two.box, one.box)


class Live(test_app.Live):
  """The real command, over a throwaway clone."""

  def start(self):
    c = _clone_in(self.at)
    self.env = {k: os.path.join(self.top, d) for k, d in (("XDG_CACHE_HOME", "cache"), ("XDG_STATE_HOME", "state"))}
    self.spawn("--no-github", self.at, **self.env)
    self.read("only on this machine")
    return c

  def close(self):
    super().close()
    self.fd = None  # one test may start it twice

  def seen(self, words):
    self.out = ""
    self.read(words)

  def test_the_whole_way(self):
    c = self.start()
    tip = c.rev("topic")
    os.write(self.fd, b"\x18")
    self.seen("squashed into origin/main")
    os.write(self.fd, b"a")
    self.seen("remove 2")
    os.write(self.fd, b"\r")
    self.seen(r"REMOVES[\s\S]*\(y\)es")  # "(y)es" stands there before the question does
    self.assertIn("refs/heads/topic", c.refs())
    self.rest(UNREAD + .1)
    os.write(self.fd, b"y")
    self.seen("2 removed")
    self.assertNotIn("refs/heads/topic", c.refs())
    self.rest(UNREAD + .1)
    os.write(self.fd, b"x")
    time.sleep(.3)
    os.write(self.fd, b"q")
    self.assertEqual(self.status(), 0)
    self.assertNotIn("Traceback", self.out)
    self.close()
    self.spawn("--no-github", self.at, **self.env)  # as after a restart
    self.read("only on this machine")
    os.write(self.fd, b"\x18")
    self.seen("REMOVED")
    for _ in range(2):  # the stash and the branch, whichever comes first
      os.write(self.fd, b"u")
      self.seen("1 put back")
      self.rest(UNREAD + .1)
      os.write(self.fd, b"x")
      time.sleep(.3)
      os.write(self.fd, b"G")
    self.assertEqual((c.rev("topic"), len(c.stashes())), (tip, 2))
    os.write(self.fd, b"q")
    self.assertEqual(self.status(), 0)

  def quits(self, then):
    """Remove a branch with this in a hook, and ctrl-c while it runs. Gives the clone and what the normal screen says."""
    c, flag = self.start(), os.path.join(self.top, "busy")
    c.hook("[ \"$1\" = prepared ] && grep -q refs/heads/topic && { touch '%s'; %s; }\nexit 0\n" % (flag, then))
    os.write(self.fd, b"\x18")
    self.seen("squashed into origin/main")
    os.write(self.fd, b" ")
    self.seen("remove 1")
    os.write(self.fd, b"\r")
    self.seen(r"REMOVES[\s\S]*\(y\)es")  # "(y)es" stands there before the question does
    self.rest(UNREAD + .1)
    os.write(self.fd, b"y")
    until = time.time() + 20
    while time.time() < until and not os.path.exists(flag):
      time.sleep(.02)
    os.write(self.fd, b"\x03")
    self.assertEqual(self.status(), 0)
    return c, self.out.rpartition("\033[?1049l")[2]

  def test_ctrl_c_ends_the_wait_and_what_it_says_then_is_safe_to_do(self):
    c = _clone_in(self.at)
    with open(os.path.join(c.common(), "info", "exclude"), "a") as f:
      f.write("*.env\n")
    wt, bin_, going, go = (os.path.join(self.top, n) for n in ("wt", "bin", "going", "go"))
    c.g("worktree", "add", "-q", "--detach", wt, "topic")
    with open(os.path.join(wt, ".env"), "w") as f:
      f.write("mine\n")
    os.mkdir(bin_)
    with open(os.path.join(bin_, "git"), "w") as f:  # a git that takes its time and then refuses
      f.write("#!/bin/sh\ncase \"$*\" in *'worktree remove'*) touch '%s'; while [ ! -e '%s' ] && [ -e \"$0\" ]; do sleep .05; done; touch '%s.done'; exit 1;; esac\nexec '%s' \"$@\"\n"
              % (going, go, go, shutil.which("git")))
    os.chmod(os.path.join(bin_, "git"), 0o755)
    self.addCleanup(lambda: open(go, "w").close())
    self.env = {k: os.path.join(self.top, d) for k, d in (("XDG_CACHE_HOME", "cache"), ("XDG_STATE_HOME", "state"))}
    self.spawn("--no-github", self.at, PATH=bin_ + os.pathsep + os.environ["PATH"], **self.env)
    self.read("only on this machine")
    os.write(self.fd, b"\x18")
    self.seen("squashed into origin/main")
    os.write(self.fd, b"G")  # the worktree is the last line
    self.seen("loses")
    os.write(self.fd, b" ")
    self.seen("remove 1")
    os.write(self.fd, b"\r")
    self.seen(r"LOSES[\s\S]*\(y\)es")
    self.rest(UNREAD + .1)
    os.write(self.fd, b"y")
    _until(lambda: os.path.exists(going))
    os.write(self.fd, b"\x03")
    self.seen("waiting until")
    os.write(self.fd, b"\x03")
    self.assertEqual(self.status(), 130)
    said = self.out.rpartition("waiting until")[2].replace("\r", "")
    real = os.path.realpath(wt)
    self.assertIn("lidless: git may still be removing %s; its backup is in the trash (ctrl-x)" % real, said)
    open(go, "w").close()  # git stops before it is done
    _until(lambda: os.path.exists(go + ".done"))
    locks = shlex.split(re.search(r"no git can work in it: (.*)", said).group(1).replace(" and ", " "))
    self.assertEqual(sorted(map(os.path.basename, locks)), ["HEAD.lock", "index.lock"])
    commit = lambda: subprocess.run(["git", "-C", wt, "commit", "-q", "--allow-empty", "-m", "x"], stderr=subprocess.DEVNULL).returncode
    self.assertNotEqual(commit(), 0)
    for path in locks:
      os.remove(path)
    self.assertEqual(commit(), 0)
    self.assertEqual(files(wt) - {".git"}, set(c.g("ls-tree", "-r", "--name-only", "topic").splitlines()) | {".env"})
    self.assertEqual(len(clean.trash(c.d)), 1)
    c.g("gc", "-q")

  def test_quitting_while_a_hook_refuses(self):
    c, said = self.quits("sleep 1; echo 'not this one' >&2; exit 1")
    self.assertIn("refs/heads/topic", c.refs())
    self.assertRegex(said, "lidless: [%s] waiting until app: topic is done, ctrl-c ends the wait" % SPIN)
    self.assertRegex(said, "lidless: app: topic stays: .*not this one")

  def test_quitting_lets_it_finish(self):
    c, said = self.quits("sleep 1")
    self.assertEqual(said.count("lidless:"), 1, said)  # that it waits
    self.assertNotIn("refs/heads/topic", c.refs())
    self.assertEqual(c.config(), [])  # its settings too, which go last
    self.assertEqual(len(clean.trash(c.d)), 1)


def _until(so):
  until = time.time() + 20
  while not so():
    if time.time() > until:
      raise AssertionError("never happened")
    time.sleep(.02)


def _clone_in(folder):
  """The clone of clone.py below a folder."""
  if "app" not in clone._made:
    clone._made["app"] = clone._template(tempfile.mkdtemp(dir=ROOT))
  d = os.path.join(folder, "app")
  shutil.copytree(clone._made["app"], d, symlinks=True)
  os.utime(os.path.join(d, ".git", "FETCH_HEAD"))
  return clone.Clone(d)


# only its own, not those it is made from
for _name in [n for n in dir(test_app.Live) if n.startswith("test_") and n not in vars(Live)]:
  setattr(Live, _name, None)


if __name__ == "__main__":
  unittest.main()
