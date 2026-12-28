"""The page that clears: what clean.py tells it, what may be ticked, what is handed over and the way back. Git runs only in throwaway repos."""
import io
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from lidless import clean, github, landed, popup, repos, sweep
from lidless.app import HELD, TWICE, UNREAD
from lidless.glyphs import TIERS

from . import ROOT, clone, test_app
from .clone import Case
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


class Fake(test_app.Case):
  """The dashboard with the threads of the test and a clean.py that writes down what it was handed."""

  def setUp(self):
    super().setUp()
    self.later, self.scans, self.handed = Later(), [], []
    self.weak, self.weaker, self.barred, self.no, self.files, self.trash = set(), set(), {}, {}, {}, {}
    self.result = {}
    do = lambda what: lambda path, items, *now: self.do(what, path, items)
    for p in [mock.patch("lidless.app.threading", self.later), mock.patch("lidless.repos.each", lambda fn, items, n=1: [(i, fn(i)) for i in items])] + [
        mock.patch.object(clean, name, fn) for name, fn in (
          ("candidates", self.candidates), ("barred", lambda path, now: self.barred.get(path, "")), ("trash", lambda path: list(self.trash.get(path, []))),
          ("check", lambda path, item, now: (self.no.get(item["name"], ""), item["name"] not in self.weak | self.weaker)), ("dropped", lambda path, item: self.drop(item["name"])),
          ("remove", do("remove")), ("empty", do("empty")), ("restore", lambda path, e: self.do("restore", path, [e])[0]))]:
      p.start()
      self.addCleanup(p.stop)
    self.app.start = lambda fresh=False: self.scans.append(fresh)

  def candidates(self, rs):
    return [clean._item(r, b, "merged into origin/main", b["name"] not in self.weak) for r in rs for b in r["branches"] + r["stashes"] if (b["clear"] or b["kind"] == "stash") and b["oid"]]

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

  def test_worktrees_are_counted_and_not_listed(self):
    said = self.open(repo("a", [branch("x", clear=True, oid=A), branch("wt", clear=True, oid="", tree="/code/wt")], [tree("w%d" % n, clear=True) for n in range(2)]))
    self.assertIn("3 worktrees are not cleaned here yet", said)
    self.assertNotIn(" w0 ", said)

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
    for key, words in (("home", "no trunk ever had: notes.txt, try.py"), ("down", "cannot be told"), ("down", "no file dropped on the way")):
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
    self.assertIn("no trunk ever had: notes.txt", self.said())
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
    for words in ("Remove 3 branches and 1 stash in 2 repos?", "1 rests on the weaker proof: a: y", "a: x dropped files", "f7 and 2 more", "Backups stay until you remove them, u puts one back"):
      self.assertIn(words, said)
    self.assertEqual(self.handed, [])

  def test_the_kind_of_proof_the_check_found(self):
    self.weaker = {"x"}
    self.open()
    self.assertNotIn("weaker", self.said())
    self.key("a")
    self.assertIn("1 rests on the weaker proof: a: x", self.ask())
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
    self.assertIn("Remove 2 branches in 1 repo?", said)
    self.assertIn("a: x stays: it has moved since", said)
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
    self.app.handle(("key", "y"))
    self.assertEqual(list(self.later.waiting), ["_cleaning"])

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
    with mock.patch.object(clean, "remove", pressed):
      self.later.waiting.pop("_cleaning")()
    self.assertIn("stopping after this one", self.said())
    self.app.pump()
    said = self.said()
    self.assertEqual([h[3] for h in self.handed], ["x"])
    for words in ("1 removed, 2 not begun", "2 others were not begun", "u puts it back"):
      self.assertIn(words, said)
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
    self.assertEqual(err.getvalue().splitlines()[0], "lidless: waiting until a: x is done, ctrl-c ends the wait")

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

  def test_what_stayed_and_what_is_left_to_know(self):
    self.result = {"x": {"done": False, "why": "it has moved since"}, "y": {"why": "its settings stay in the config: odd"}}
    self.begin()
    self.run_it("_cleaning")
    said = self.said()
    want = ("2 removed, 1 not", "a: x stays: it has moved since", "a: y is removed, but its settings stay in the config: odd", "Select one below REMOVED, and u puts it back.", "a: z is removed")
    self.assertEqual([said.index(w) for w in want], sorted(said.index(w) for w in want))
    self.assertEqual(self.scans, [False])
    self.app.boxed -= UNREAD
    self.key("x")
    self.assertNotIn("[ ]", self.said())
    self.load(repo("a", [branch("x", clear=True, oid=A)]))
    self.assertIn("stays: it has moved since", self.look())  # still, after the scan that follows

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
    self.assertIn("Remove 1 old backup for good in 1 repo?", said)
    self.assertIn("with no way back: a: feature/old", said)
    self.assertNotIn("Backups stay", said)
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
    self.assertIn("with no way back: a: old, with 3 commits that only its reflog held a: plain (y)es", said)
    self.app.draw(40, 14)
    self.assertNotIn("yes", self.s.box.tiles)
    self.assertIn("too small to name what goes for good", self.said(40, 14))
    self.app.handle(("key", "y"))
    self.assertEqual(self.later.waiting, {})
    self.assertNotIn("let go of y", self.said(40, 14))
    self.yes()
    self.run_it("_cleaning")
    said = self.said()
    self.assertIn("a: old is gone for good, with 3 commits that only its reflog held", said)
    self.assertIn("a: plain is gone for good", said)

  def test_for_good_when_that_cannot_be_told(self):
    self.trash = {"/code/a": [gone("old", C, 31 * clone.DAY, folder="20261215-080000", loose=None)]}
    self.open(repo("a"))
    self.key("space")
    self.assertIn("a: old; whether commits go along that only its reflog held cannot be told", self.ask())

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
    self.seen(r"\(y\)es")
    self.assertIn("refs/heads/topic", c.refs())
    os.write(self.fd, b"y")
    self.seen("2 removed")
    self.assertNotIn("refs/heads/topic", c.refs())
    time.sleep(UNREAD + .1)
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
      time.sleep(UNREAD + .1)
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
    self.seen(r"\(y\)es")
    os.write(self.fd, b"y")
    until = time.time() + 20
    while time.time() < until and not os.path.exists(flag):
      time.sleep(.02)
    os.write(self.fd, b"\x03")
    self.assertEqual(self.status(), 0)
    return c, self.out.rpartition("\033[?1049l")[2]

  def test_quitting_while_a_hook_refuses(self):
    c, said = self.quits("sleep 1; echo 'not this one' >&2; exit 1")
    self.assertIn("refs/heads/topic", c.refs())
    self.assertIn("lidless: waiting until app: topic is done, ctrl-c ends the wait", said)
    self.assertRegex(said, "lidless: app: topic stays: .*not this one")

  def test_quitting_lets_it_finish(self):
    c, said = self.quits("sleep 1")
    self.assertEqual(said.count("lidless:"), 1, said)  # that it waits
    self.assertNotIn("refs/heads/topic", c.refs())
    self.assertEqual(c.config(), [])  # its settings too, which go last
    self.assertEqual(len(clean.trash(c.d)), 1)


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
