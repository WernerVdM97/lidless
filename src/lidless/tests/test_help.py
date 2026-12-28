"""The help screen: a row for all the app knows, nothing dropped at any width, scrolling."""
import string
import unittest
from unittest import mock

from lidless import glyphs, views
from lidless.canvas import Canvas
from lidless.glyphs import TIERS

from .fake import branch, repo, state, tree
from .test_app import Case

WIDTHS = (40, 50, 63, 80, 100, 148)
NAMED = ("enter", "space", "tab", "btab", "backspace", "esc", "up", "down", "left", "right", "home", "end", "pgup", "pgdn", "delete",
         "alt-x") + tuple("ctrl-" + x for x in string.ascii_lowercase)


def frames(w, h, tier="nerd"):
  """Every screenful of the help, top to bottom."""
  s = state([repo("a")], tier)
  s.view, s.help_top = "help", 0
  c = views.draw(s, w, h)
  yield s, c
  while s.help_top < s.help_max:
    s.help_top = min(s.help_max, s.help_top + h - 2)
    yield s, views.draw(s, w, h)


def whole(w, h, tier):
  """(the body's lines as if the screen were tall enough, the background colours)"""
  lines, colours = {}, set()
  for s, c in frames(w, h, tier):
    lines.update(enumerate(c.text()[2:], s.help_top))
    colours |= {cell[2] for row in c.rows[2:] for cell in row}
  return "\n".join(lines[i] for i in sorted(lines)), colours


class Rows(unittest.TestCase):
  def every(self):
    for tier in TIERS:
      for w, h in ((148, 39), (50, 39), (40, 14)):
        yield glyphs.Glyphs(tier), (tier, w), whole(w, h, tier)

  def test_every_colour_of_a_brick(self):
    base = {"kind": "branch", "commit": 0, "edit": 0, "new": 0, "merge": 0, "clear": False, "doing": "", "landed": None, "proving": False}
    tones = {views.tone(dict(base, **k)) or "surface_2" for k in ({"kind": "stash"}, {"commit": 1}, {"edit": 1}, {"clear": True}, {},
                                                                 {"commit": 1, "proving": True})}
    for _, at, (_, colours) in self.every():
      self.assertEqual(tones - colours, set(), at)

  def test_a_sample_has_the_colour_its_line_is_about(self):
    want = {"your commits on no remote": "red", "files or a merge": "yellow", "stashes": "purple", "merged into a trunk": "green", "nothing to do": "surface_2",
            "worktree without a branch": "surface_2", "merged, so it can be removed": "green", "your commits, on no branch": "red", "not yours, only here": "surface_2",
            "1 check failed": "surface_2", "your commits, being checked": "red_mute", "landed in main another way": "green",
            "landed in main here": "green"}
    for tier in TIERS:
      for w in (148, 50):
        c = views.draw(self.opened(tier), w, 200)
        for words, colour in want.items():
          y, x = next((y, line.index(" " * 4 + words)) for y, line in enumerate(c.text()) if " " * 4 + words in line)
          self.assertEqual(c.rows[y][x][2], colour, (tier, w, words))

  def opened(self, tier):
    s = state([repo("a")], tier)
    s.view, s.help_top = "help", 0
    return s

  def test_landed_work_and_the_loading_sign(self):
    for g, at, (said, _) in self.every():
      said = " ".join(" ".join(line[:-1] for line in said.split("\n")).split())
      self.assertIn("%s being checked" % g["proving"], said, at)
      self.assertIn("checking 7", said, at)
      self.assertIn(g["ok"], said, at)

  def test_every_icon_that_stands_without_a_word(self):
    for g, at, (said, _) in self.every():
      for name, word in (("commit", "commits"), ("edit", "edited"), ("new", "new"), ("down", "behind"), ("broom", "merged")):
        self.assertIn("%s %s" % (g[name], word), said, at)
      self.assertIn("%s 4" % g["stash"], said, at)
      self.assertIn("+4 ", said, at)

  def test_the_green_bar_says_what_it_does_not_cover(self):
    for _, at, (said, _) in self.every():
      for word in ("depth", "emails", "ignores", "tag", "reflog", "notes", "original", "prefetch", "replace", "jj", "disk", "fetch"):
        self.assertIn(word, said, at)
      for word in ("assume-unchanged", "skip-worktree"):  # both are checked
        self.assertNotIn(word, said, at)

  def test_a_tag_or_ref_is_named_as_a_brick(self):
    said = " ".join(" ".join(line[:49] for line in whole(50, 39, "plain")[0].split("\n")).split())
    self.assertIn("or a tag or ref that alone holds commits.", said)
    self.assertIn("tag names a remote may lack;", said)

  def test_ignored_files_are_looked_at_before_the_worktree_goes(self):
    said = whole(148, 39, "nerd")[0]
    self.assertEqual(said.count("look at ignored files first"), 2)  # a branch may have a worktree too

  def test_every_kind_check_and_state(self):
    for g, at, (said, _) in self.every():
      for word in views.KINDS.values():
        self.assertIn("%s %s" % (g[word], word), said, at)
      for word, glyph, _ in list(views.CHECKS.values()) + list(views.PULL.values()):
        self.assertIn("%s %s" % (g[glyph], word), said, at)

  def test_every_unfinished_state_and_its_mark(self):
    for g, at, (said, _) in self.every():
      self.assertIn(g["half"] + g["feature"], said, at)
      for word in views.HALF:
        self.assertIn(word, said, at)

  def test_every_key(self):
    for _, at, (said, _) in self.every():
      for names, words, _ in views.KEYMAP:
        for word in words.split() + [views.SHOWN.get(n, n) for n in names.split() if n != "a-z"]:
          self.assertIn(word, said, at)

  def test_a_new_entry_of_a_table_gets_a_row(self):
    with mock.patch.dict(glyphs._ALL, spike=("z", "z")), mock.patch.dict(views.KINDS, X="spike"), \
         mock.patch.dict(views.HALF, squash=("squash not finished", "")):
      for tier in TIERS:
        said = whole(148, 39, tier)[0]
        self.assertIn("z spike", said)
        self.assertIn("squash", said)

  def test_samples_are_drawn_as_bricks_on_the_wall(self):
    for tier in TIERS:
      s = state([repo("a", [branch("feature/x", commit=3)], [tree("w", other=16, by="Sam")], stashes=4)], tier)
      wall = "\n".join(views.draw(s, 148, 39).text())
      said = whole(148, 39, tier)[0]
      for name in ("feature", "worktree", "stash"):
        brick = next(line[line.index(s.g[name]):][:4] for line in wall.split("\n")[4:20] if s.g[name] in line)
        self.assertIn(brick, said, (tier, name))


class Layout(unittest.TestCase):
  def test_every_line_can_be_reached(self):
    for tier in TIERS:
      for w in (40, 148):
        s = state([repo("a")], tier)
        s.view, s.help_top = "help", 0
        tall = [line[:w - 1].rstrip() for line in views.draw(s, w, 200).text()[2:]]
        self.assertEqual([line[:w - 1].rstrip() for line in whole(w, 14, tier)[0].split("\n")], tall[:max(i for i, line in enumerate(tall) if line) + 1], (tier, w))

  def test_a_huge_terminal(self):
    s = state([repo("a")])
    s.view, s.help_top = "help", 0
    self.assertEqual(len(views.draw(s, 150, 500).text()), 500)

  def test_nothing_is_cut_or_over_other_text(self):
    put, clashes = Canvas.put, []

    def watched(c, y, x, s, *a, **k):
      for i, ch in enumerate(s if isinstance(s, str) else str(s), x):
        if 0 <= y < c.h and 0 <= i < c.w and ch != " " and c.rows[y][i][0] not in (" ", ch):
          clashes.append((y, i, s))
      return put(c, y, x, s, *a, **k)

    def uncut(text, n):
      self.assertLessEqual(glyphs.cells(text), n, text)
      return text

    with mock.patch.object(Canvas, "put", watched), mock.patch.object(views, "cut", uncut):
      for tier in TIERS:
        for w in WIDTHS:
          for s, c in frames(w, 39, tier):
            self.assertEqual((c.over, clashes), ([], []), (tier, w))

  def test_it_all_fits_on_a_wide_screen(self):
    for tier in TIERS:
      s, c = next(frames(148, 39, tier))
      self.assertEqual(s.help_max, 0, tier)
      self.assertTrue(any("COLOURS" in line and "BRICKS" in line for line in c.text()))

  def test_narrow_has_the_sections_below_each_other(self):
    said = whole(50, 39, "plain")[0]
    at = [said.index(x) for x in ("COLOURS", "BRICKS", "PULL REQUESTS AND CHECKS", "WHAT A GREEN BAR MEANS", "KEYS")]
    self.assertEqual(at, sorted(at))


class Scrolling(Case):
  def setUp(self):
    super().setUp()
    self.load(repo("a", [branch("x", commit=1)]))
    self.app.handle(("key", "?"))

  def press(self, *keys, size=(50, 20)):
    c = self.app.draw(*size)
    for k in keys:
      self.app.handle(("key", k))
      c = self.app.draw(*size)
    return c

  def test_keys_move_and_stop_at_the_ends(self):
    top = self.press().text()
    end = self.s.help_max
    self.assertGreater(end, 17)
    for key, want in (("up", 0), ("down", 1), ("j", 2), ("k", 1), ("pgdn", 18), ("pgup", 1), ("end", end), ("down", end), ("home", 0)):
      self.press(key)
      self.assertEqual((self.s.view, self.s.help_top), ("help", want), key)
    self.assertEqual(self.app.draw(50, 20).text(), top)
    last = self.press("end").text()
    self.assertNotEqual(last, top)
    self.assertEqual(last[0], top[0])

  def test_the_wheel(self):
    self.press()
    for by, want in ((1, 3), (1, 6), (-1, 3), (-1, 0), (-1, 0)):
      self.app.handle(("wheel", by))
      self.assertEqual(self.s.help_top, want)

  def test_a_scroll_bar_where_it_does_not_fit(self):
    bar = lambda c: {line[c.w - 1:] for line in c.text()[2:]} - {""}
    self.assertEqual(bar(self.press()), {"\u2588", "\u2502"})
    self.assertEqual(bar(self.app.draw(148, 39)), set())

  def test_closing_and_opening_starts_at_the_top(self):
    for close in ("x", "?", "esc", "enter"):
      self.press("end", close)
      self.assertEqual(self.s.view, "wall", close)
      self.press("?")
      self.assertEqual((self.s.view, self.s.help_top), ("help", 0))
    self.assertFalse(self.app.handle(("key", "q")))

  def test_the_title_goes_back(self):
    self.press()
    self.app.handle(("click", 5, 0))
    self.assertEqual(self.s.view, "wall")

  def test_a_resize_while_scrolled(self):
    self.press("end")
    self.app.draw(50, 30)
    self.assertEqual(self.s.help_top, self.s.help_max)
    self.app.draw(148, 39)
    self.assertEqual(self.s.help_top, 0)

  def test_the_line_of_a_repos_page_stays(self):
    self.load(repo("a", [branch("x%d" % i, commit=1) for i in range(60)]))
    self.press("x")
    self.s.view = "wall"
    self.press("a", "end", size=(50, 20))
    was = self.s.top, self.s.row
    self.press("?", "end", "x")
    self.assertEqual((self.s.view, (self.s.top, self.s.row)), ("tree", was))


class Keymap(Case):
  """What the table says and what App does are the same."""

  def setUp(self):
    super().setUp()
    self.done = []
    for name in ("browse", "copy", "start", "open_lazygit", "ask_fetch", "ask_clean", "put_back"):
      p = mock.patch.object(self.app, name, lambda *a, _n=name, **k: self.done.append(_n))
      p.start()
      self.addCleanup(p.stop)
    self.load(*[repo("r%02d" % i, [branch("x%02d" % n, commit=1) for n in range(30)]) for i in range(26)])

  def does(self, view, event):
    """Whether an event does something there. In the help: something other than closing it."""
    s = self.s
    s.view = "wall"
    s.zoom("/code/r03")
    s.view, s.under, s.hot = "wall", "wall", ("repo", "/code/r03")
    self.app.draw(80, 20)
    if view == "repo":
      s.view, s.row = "tree", 15
    elif view == "help":
      s.view, s.help_top = "help", 9
    self.app.draw(80, 20)
    self.done.clear()
    if event == "click":  # on something that is not selected
      y, x = next(hit[:2] for hit in self.app.draw(80, 20).hits if hit[-1] in (("repo", "/code/r07"), ("row", "/code/r03", "branch", "x12")))
      event = ("click", x, y)
    state_ = lambda: (s.view, s.open, s.row, s.hot, s.pin, s.help_top)
    was = state_()
    on = self.app.handle(event)
    if view == "help":
      return on and s.view == "help" and state_() != was
    return not on or bool(self.done) or state_() != was

  def table(self, view):
    out = set()
    for names, _, where in views.KEYMAP:
      if where == view or not where and view != "help":
        for n in names.split():
          out |= set(string.ascii_lowercase) if n == "a-z" else {n}
    return out

  def test_the_page_that_clears(self):
    """The table has what is its own. Moving is as in a repo, and so is the way back."""
    for names, _, where in views.KEYMAP:
      for key in names.split() if where == "clean" else ():
        self.s.view = "wall"
        self.app.open_page()
        page = self.s.page
        page.found = {"/code/r03": {"items": {("/code/r03", "branch", "x", "x"): {
          "item": {"exact": True, "kind": "branch", "why": "merged"}, "key": ("/code/r03", "branch", "x", "x"), "name": "x", "letter": "F", "ts": 0, "at": "r03"}},
          "barred": "", "trash": [], "errors": [], "others": 0,
          "trees": {("/code/r03", "tree", "/code/wt", "x"): {"name": "wt"}} if key == "y" else {}}}
        page.due = set()
        page.lay(self.s.repos)
        if key == "y":  # only the line of a worktree has a command
          page.at, page.command = page.keys[-1], lambda line: "git"
          page.files[page.at] = {}
        with mock.patch.object(self.s, "find", lambda act: (self.s.repo_at("/code/r03"), None)), \
             mock.patch.object(self.app, "_ask_copy", lambda *a: None):  # the read before the copy
          self.done.clear()
          self.app.handle(("key", key))
          if self.app.copying:
            self.done.append("copy")
            self.app.copying = None
        self.assertTrue(self.done or page.ticks, key)

  def test_every_key_in_the_table_does_something_and_none_is_missing(self):
    for view in ("wall", "repo", "help"):
      tried = NAMED + tuple(string.ascii_lowercase + string.digits + string.punctuation) + (("G",) if view != "wall" else ())
      got = {k for k in tried if self.does(view, ("key", k))}
      if self.does(view, ("wheel", 1)):
        got.add("wheel")
      if view != "help" and self.does(view, "click"):
        got.add("click")
      self.assertEqual(got, self.table(view), view)


if __name__ == "__main__":
  unittest.main()
