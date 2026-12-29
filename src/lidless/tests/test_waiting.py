"""Whatever waits for an answer says so with a spinner, from the frame that waits to the one that has the answer."""
import io
import os
import sys
import threading
import unittest
from unittest import mock

from lidless import popup
from lidless.glyphs import SPIN, TIERS

from .fake import branch, repo, tree
from .test_sweep import A, B, C, Fake, trees

SIZES = ((148, 39), (50, 23))
SIGNS = {"nerd": SPIN, "plain": "~"}


class Case(Fake):
  def frames(self):
    """(tier, width, height, the lines of the frame), of both tiers and sizes."""
    for tier in TIERS:
      self.s.tier = tier
      for w, h in SIZES:
        yield tier, w, h, self.app.draw(w, h).text()

  def signed(self, lines, tier, where, words):
    part = {"top": lines[:1], "head": lines[:4], "foot": lines[-10:], "all": lines}[where]
    if words:
      return any(x + " " + words in line for line in part for x in SIGNS[tier])
    return any(x in line for line in part for x in SIGNS[tier])

  def settle(self):
    """Answer what the footer of the page that clears waits for, which has its own tests."""
    self.app.draw(100, 36)
    self.app.files.since -= 1
    self.app.draw(100, 36)
    if "_ask_files" in self.later.waiting:
      self.run_it("_ask_files")

  def held(self, where, words="", at=""):
    for tier, w, h, lines in self.frames():
      self.assertTrue(self.signed(lines, tier, where, words), (at, tier, w, h, "\n".join(lines)))
      if tier == "nerd":
        self.assertLessEqual(self.app.patience(), popup.FRAME_S, (at, w, h))
      else:
        self.assertGreater(self.app.patience(), popup.FRAME_S, (at, w, h))

  def answered(self, where, words="", at=""):
    for tier, w, h, lines in self.frames():
      self.assertFalse(self.signed(lines, tier, where, words), (at, tier, w, h, "\n".join(lines)))
      self.assertGreater(self.app.patience(), popup.FRAME_S, (at, tier, w, h))

  def views(self):
    """Each view that is no scan, gone to in turn."""
    self.load(repo("a", [branch("x", clear=True, oid=A)]))
    for view in ("wall", "tree", "clean", "help"):
      self.s.view, self.s.open, self.s.page = "wall", "", None
      if view == "tree":
        self.s.zoom("/code/a")
      elif view == "clean":
        self.key("ctrl-x")
        self.look()
        self.settle()
      elif view == "help":
        self.key("?")
      yield view


class Corner(Case):
  """What holds up no line of its own has the sign at the top of every view."""

  def test_a_scan_github_and_the_sizes(self):
    for view in self.views():
      self.s.busy = True
      self.held("top", at=("scan", view))
      self.s.busy = False
      self.s.asking = True
      self.held("top", at=("github", view))
      self.send("asked")
      self.answered("top", at=("github", view))
      self.send("sizing", ["/code/a"])
      self.held("top", at=("sizes", view))
      self.send("sized", "/code/a", [])
      self.answered("top", at=("sizes", view))

  def test_a_new_scan_forgets_the_sizes_of_the_old_one(self):
    self.load(repo("a"))
    self.send("sizing", ["/code/a"])
    with mock.patch("threading.Thread"):
      type(self.app).start(self.app)
    self.assertFalse(self.s.sizing)

  def test_the_first_answer_of_swarmdeck_and_no_later_one(self):
    deck, go = self.app.deck, threading.Event()
    ask = lambda got: lambda *a: go.wait(5) and got
    with mock.patch.dict(os.environ, LIDLESS_SWD=sys.executable), mock.patch.object(deck, "ask_now", ask([])), \
        mock.patch.object(deck, "faces_now", ask(None)):
      for view in self.views():
        deck.first = {"ls", "faces"}
        go.clear()
        deck.ask()
        self.held("top", at=("swd", view))
        go.set()
        self.until(lambda: not deck.busy)
        self.app.pump()
        self.answered("top", at=("swd", view))
        go.clear()
        deck.ask()
        self.answered("top", at=("swd again", view))
        go.set()
        self.until(lambda: not deck.busy)

  def until(self, so):
    for _ in range(500):
      if so():
        return
      threading.Event().wait(.01)
    self.fail("never")

  def test_the_scan_view(self):
    self.s.busy = True
    self.send("found", [("/code/a", "a")])
    for tier, w, h, lines in self.frames():
      self.assertTrue(self.signed(lines, tier, "top", "looking at 1 repo"), lines[0])


class Proofs(Case):
  def test_landed_or_not(self):
    rs = lambda proving: repo("a", [branch("x", commit=1, proving=proving)])
    for view in ("wall", "tree", "help"):
      self.s.view, self.s.open = "wall", ""
      self.load(rs(True))
      if view == "tree":
        self.s.zoom("/code/a")
      elif view == "help":
        self.key("?")
      self.held("top", at=view)
      if view == "tree":
        for tier, w, h, lines in self.frames():
          if h > 30:  # a low footer has no line for it
            self.assertTrue(self.signed(lines, tier, "foot", "checking whether"), "\n".join(lines))
      self.load(rs(False))
      self.answered("top" if view == "help" else "all", at=view)  # the help has a sample of being checked


class Values(Case):
  def footers(self, view):
    self.load(repo("a", [branch("feature/x", commit=1, oid=A, ts=1)], origin={"main": B}))
    if view == "tree":
      self.s.zoom("/code/a")
    else:
      self.s.hot = self.s.pin = ("brick", "/code/a", "branch", "feature/x")

  def test_behind_and_forked(self):
    for view in ("wall", "tree"):
      self.s.view, self.s.open, self.s.pin = "wall", "", None
      self.footers(view)
      self.app.draw(100, 36)
      self.later.waiting.pop("_ask_base", None)
      self.app._base(self.app.looks, ("none", "none"), None)
      self.s.bases.clear()
      self.answered("foot", at=("a wait shorter than the rest shows nothing", view))
      self.app.draw(100, 36)
      self.app.fork.since -= 1
      self.held("foot", at=view)
      before = [c.hits for c in (self.app.draw(100, 36),)]
      self.send("base", self.app.looks, self.s.want[0], ("main", 2, 1))
      self.assertEqual(before, [self.app.draw(100, 36).hits])
      self.answered("foot", at=view)
      self.later.waiting.clear()

  def test_behind_and_forked_that_git_cannot_tell(self):
    self.footers("tree")
    self.app.draw(100, 36)
    self.app.fork.since -= 1
    self.app.draw(100, 36)
    with mock.patch("lidless.repos.fork", side_effect=ValueError):
      with self.assertRaises(ValueError):
        self.later.waiting.pop("_ask_base")()
    self.app.pump()
    self.answered("foot")

  def test_patience_wakes_for_the_sign(self):
    self.footers("tree")
    self.app.draw(100, 36)
    self.later.waiting.pop("_ask_base", None)
    self.app.fork.busy = True
    self.assertLessEqual(self.app.patience(), .3)
    self.app.fork.since -= 1
    self.app.fork.busy = True
    self.s.tier = "plain"
    self.app.draw(100, 36)
    self.assertGreater(self.app.patience(), 1)

  def test_the_size_of_what_is_ignored(self):
    self.load(repo("a", [branch("main")], fetched=1))
    for view in ("wall", "tree"):
      self.s.view = "wall"
      self.s.repos[0]["ignored"] = None
      self.s.hot = ("repo", "/code/a")
      if view == "tree":
        self.s.zoom("/code/a")
      self.send("sizing", ["/code/a"])
      where = "foot" if view == "wall" else "top"  # the footer of a repo's page is about its rows
      self.held(where, at=view)
      self.send("sized", "/code/a", [(6 << 20, "a/node_modules")])
      self.answered("all", at=view)

  def test_the_files_a_branch_dropped(self):
    self.weak = {"y"}  # its proof takes two more lines, which a low footer has not
    self.open(repo("a", [branch("x", clear=True, oid=A), branch("y", clear=True, oid=B)]))
    for name in ("x", "y"):
      self.s.page.at = next(k for k in self.s.page.keys if k[2] == name)
      self.app.draw(100, 36)
      self.app.files.since -= 1
      self.app.draw(100, 36)
      self.held("foot", at=name)
      for tier, w, h, lines in self.frames():
        if h > 30:
          self.assertTrue(self.signed(lines, tier, "foot", "looking for files"), "\n".join(lines))
      self.run_it("_ask_files")
      self.answered("foot", at=name)

  def test_the_folder_of_a_worktree(self):
    self.open(trees())
    self.key("end")
    self.app.files.since -= 1
    self.app.draw(100, 36)
    self.held("foot", "looking at what")
    self.run_it("_ask_files")
    self.answered("foot")

  def test_y_while_the_folder_is_read(self):
    self.open(trees())
    self.key("end", "y")
    self.held("foot", "still looking")
    for tier, w, h, lines in self.frames():
      self.assertTrue(self.signed(lines[-1:], tier, "all", "still looking"), lines[-1])
    self.app.files.since -= 1
    self.app.draw(100, 36)
    self.run_it("_ask_files")
    self.answered("all")
    self.assertNotIn("still looking", self.said())

  def test_the_look_for_the_copy_also_after_another_key(self):
    self.open(trees())
    self.key("end")
    self.app.files.since -= 1
    self.app.draw(100, 36)
    self.run_it("_ask_files")
    self.key("y")
    self.held("foot", "looking at the folder once")
    self.key("x")  # which clears the message
    self.held("foot", "looking at the folder once")
    self.key("?")
    self.held("top", at="help")
    self.key("?")
    self.run_it("_ask_copy")
    self.answered("all")


  def test_no_sign_before_words_that_wait_for_nothing(self):
    self.open(trees(tree("other", main=False)))
    self.key("end")
    self.app.files.since -= 1
    self.app.draw(100, 36)
    self.run_it("_ask_files")
    self.key("y")
    self.s.message = "it is the main checkout"
    for tier, w, h, lines in self.frames():
      self.assertIn(" it is the main checkout ", lines[-1])
      self.assertFalse(self.signed(lines[-1:], tier, "all", ""), lines[-1])
    self.key("esc")  # off the page, where nobody waits for that look
    self.assertEqual(self.s.view, "wall")
    self.answered("foot")
    self.assertNotIn("looking at the folder", self.said())

  def test_a_scan_that_takes_the_page_away_ends_the_wait_on_it(self):
    self.load(trees(), repo("b", path="/code/b"))
    self.s.zoom("/code/a")
    self.key("ctrl-x")
    self.look()
    self.settle()
    self.s.page.at = next(k for k in self.s.page.keys if k[1] == "tree")
    self.settle()
    self.key("y")
    self.assertTrue(self.s.reading)
    self.load(repo("b", path="/code/b"))
    self.assertEqual((self.s.view, self.s.reading), ("wall", ""))


class Page(Case):
  def test_the_page_while_it_fills(self):
    rs = [repo("a", [branch("x", clear=True, oid=A)]), repo("b", [branch("y", clear=True, oid=C)], path="/code/b")]
    self.load(*rs)
    self.key("ctrl-x")
    self.held("head", "looking at what can go", at="empty")
    self.run_it("_looking")
    self.settle()
    self.answered("all", at="empty")
    self.send("answer", "/code/a", None, (0, 0, [], {}), {})
    self.app.draw(100, 36)
    self.held("head", "looking at what can", at="half")
    self.key("?")
    self.held("top", at="help over it")
    self.key("?")
    self.run_it("_looking")
    self.settle()
    self.answered("all", at="half")

  def test_nothing_is_not_said_while_the_search_goes_on(self):
    self.load(repo("a", [branch("x", commit=1, proving=True)]))
    self.app.open_page()
    self.look()
    self.held("head", "looking at what can go")
    self.assertNotIn("nothing here can go", self.said())

  def test_a_page_that_is_still_checked(self):
    self.load(repo("a", [branch("w", commit=1, proving=True), branch("x", clear=True, oid=A)]))
    self.key("ctrl-x")
    self.look()
    self.held("head", "still checking")
    self.load(repo("a", [branch("w", commit=1), branch("x", clear=True, oid=A)]))
    self.look()
    self.settle()
    self.answered("all")


class Boxes(Case):
  def test_the_question_to_fetch(self):
    self.load(repo("a", [branch("main")], remotes=1))
    with mock.patch("lidless.act.plans", return_value=[]):
      self.key("ctrl-f")
      self.held("all", "looking at what")
      with mock.patch("lidless.report.question", return_value=popup.Ask("fetch", "Fetch?", [], None)):
        self.run_it("_plan")
    self.answered("all", "looking at what")

  def test_the_question_to_remove(self):
    self.open()
    self.key("space", "enter")
    self.held("all", "looking once")
    self.run_it("_judge")
    self.answered("all")

  def test_the_work(self):
    self.open()
    self.key("space")
    self.ask()
    self.yes()
    self.held("all", "0/1")
    self.run_it("_cleaning")
    self.settle()
    self.answered("all")


class Tty(io.StringIO):
  def isatty(self):
    return True


class After(Case):
  """On the normal screen, once the dashboard is gone."""

  def quit_while_removing(self, err, turns):
    self.open()
    self.key("space")
    self.ask()
    self.yes()
    self.app.worker = mock.Mock(**{"is_alive.side_effect": [True] * turns + [False] * 9})
    with mock.patch("sys.stderr", err):
      self.app.finish()
    return err.getvalue()

  def test_a_sign_stands_before_the_wait(self):
    self.assertRegex(self.quit_while_removing(io.StringIO(), 1), "lidless: [%s] waiting until" % SPIN)

  def test_the_plain_sign_stands_still(self):
    self.s.tier = "plain"
    self.open()
    self.assertEqual(self.s.g.tier, "plain")
    self.key("space")
    self.ask()
    self.yes()
    self.app.worker = mock.Mock(**{"is_alive.side_effect": [True] + [False] * 9})
    with mock.patch("sys.stderr", Tty()) as err:
      self.app.finish()
    self.assertIn("lidless: ~ waiting until", err.getvalue())
    self.assertNotIn("\r", err.getvalue())

  def test_on_a_terminal_it_turns(self):
    now = iter(range(1000))
    with mock.patch("lidless.app.time.time", lambda: next(now) / 10):
      said = self.quit_while_removing(Tty(), 4)
    self.assertGreater(len({x for x in said if x in SPIN}), 1, repr(said))
    self.assertTrue(said.endswith("\n"), repr(said))

  def test_ending_what_runs_says_so(self):
    said = []
    self.app.job = mock.Mock(**{"running.return_value": ["/code/a"]})
    with mock.patch("lidless.app.say", said.append), mock.patch("lidless.act.end", lambda: said.append("ended")):
      self.app.end()
    self.assertEqual(said, ["~ stopping what runs", "ended"])


if __name__ == "__main__":
  unittest.main()
