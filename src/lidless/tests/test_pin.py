"""Hover lights an item up, a click pins it, a second click opens it, and the buttons in the footer act on what it shows."""
import unittest
from unittest import mock

from lidless import repos, views
from lidless.glyphs import TIERS, cells

from .fake import branch, repo, state, stash, tree
from .test_app import Case, checkout

SIZES = ((160, 45), (148, 39), (100, 30), (80, 24), (63, 20), (50, 39), (40, 14))


def pull(number):
  return {"number": number, "url": "https://example.com/%d" % number, "title": "A change", "state": "open",
          "oid": "x", "base": "main", "fork": False, "checks": {}}


def kept(i, oid, subject="WIP"):
  return dict(stash(i, subject), oid=oid)


def stashed(*stashes):
  r = repo("a", stashes=len(stashes))
  r["stashes"] = list(stashes)
  return r


class Mouse(Case):
  def setUp(self):
    super().setUp()
    self.opened, self.copied, self.ran = [], [], []
    for name, to in (("browse", self.opened.append), ("copy", lambda text, message: self.copied.append(text)), ("start", lambda **k: None)):
      p = mock.patch.object(self.app, name, to)
      p.start()
      self.addCleanup(p.stop)
    self.s.lazygit = "/bin/lazygit"
    for p in (mock.patch("lidless.app.lazygit_command", return_value="/bin/lazygit"),
              mock.patch("lidless.app.run_lazygit", side_effect=lambda command, folder: self.ran.append(folder) or "")):
      p.start()
      self.addCleanup(p.stop)
    self.load(*self.some())

  def some(self):
    return (repo("a", [branch("x", commit=3, tree="/code/x/w"), branch("y", commit=2, up=False), branch("z", commit=1)],
                 [checkout("/code/a"), checkout("/code/x/w", new=1)], stashes=2, ignored=[(5 << 20, "old")]),
            repo("b", [branch("x", commit=1)]), repo("clean"))

  def hover(self, *act):
    self.app.handle(("hover",) + self.where(*act))

  def click(self, *act):
    self.app.handle(("click",) + self.where(*act))

  def foot(self, w=100, h=36):
    """The footer's box."""
    text = self.app.draw(w, h).text()
    return "\n".join(text[max(i for i, line in enumerate(text) if line.startswith("\u256d")):])


class Wall(Mouse):
  X = "brick", "/code/a", "branch", "x"
  Y = "brick", "/code/a", "branch", "y"
  B = "repo", "/code/b"

  def test_hover_selects_nothing(self):
    was = self.s.hot
    self.hover(*self.Y)
    self.assertEqual((self.s.hot, self.s.pin), (was, None))

  def test_the_keys_act_on_what_the_footer_shows(self):
    self.hover(*self.X)
    self.key("ctrl-g")
    self.assertEqual(self.ran, ["/code/x/w"])
    self.key("enter")
    self.assertEqual((self.s.open, self.s.current()["name"]), ("/code/a", "x"))

  def test_a_key_that_moves_leaves_the_pointer_behind(self):
    self.hover(*self.X)
    self.key("down")
    self.assertNotIn("about x", self.foot())
    here = self.s.hot
    self.key("enter")
    self.assertEqual(self.s.open, here[1])

  def test_the_footer_follows_the_hover_until_something_is_pinned(self):
    self.hover(*self.Y)
    self.assertIn("about y", self.foot())
    self.app.handle(("hover", 50, 35))  # on its way to the buttons
    self.assertIn("about y", self.foot())
    self.click(*self.X)
    self.hover(*self.Y)
    self.assertIn("about x", self.foot())

  def test_a_key_takes_the_footer_back(self):
    self.hover(*self.Y)
    self.key("down")
    self.assertIn(" b ", self.foot().split("\n")[0])

  def test_a_click_pins_and_a_second_one_opens(self):
    for act in (self.X, self.B, ("repo", "/code/clean"), ("brick", "/code/a", "stash", "")):
      self.s.view = "wall"
      self.click(*act)
      self.assertEqual((self.s.view, self.s.pin, self.s.hot), ("wall", act, act))
      self.click(*act)
      self.assertEqual((self.s.view, self.s.open, self.s.pin), ("tree", act[1], None))
      self.key("esc")

  def test_another_item_is_no_second_click(self):
    self.click(*self.X)
    self.click(*self.Y)
    self.click("repo", "/code/a")
    self.assertEqual((self.s.view, self.s.pin), ("wall", ("repo", "/code/a")))

  def test_two_clicks_in_one_go_open_and_a_third_hits_nothing(self):
    x, y = self.where(*self.X)
    for _ in range(3):  # one frame for all
      self.app.handle(("click", x, y))
    self.assertEqual((self.s.view, self.s.open, self.s.current()["name"], self.s.pin), ("tree", "/code/a", "x", None))
    self.assertEqual(self.opened, [])

  def test_a_click_on_nothing_keeps_the_pin(self):
    self.click(*self.X)
    self.app.handle(("click", 99, 35))
    self.assertEqual(self.s.pin, self.X)

  def test_arrows_wheel_and_tab_move_and_drop_the_pin(self):
    for ev in (("key", "down"), ("key", "up"), ("key", "tab"), ("key", "btab"), ("wheel", 1)):
      self.click(*self.X)
      self.app._tap = None  # long ago
      self.app.handle(ev)
      self.assertEqual((self.s.view, self.s.pin, self.s.hot[0]), ("wall", None, "repo"), ev)

  def test_escape_drops_the_pin_first_and_then_quits(self):
    self.click(*self.X)
    self.assertTrue(self.key("esc"))
    self.assertEqual((self.s.pin, self.s.hot), (None, self.X))
    self.assertFalse(self.key("esc"))

  def test_enter_and_ctrl_g_follow_the_pin_and_not_the_hover(self):
    self.click(*self.X)
    self.hover(*self.B)
    self.key("ctrl-g")
    self.assertEqual((self.ran, self.s.pin), (["/code/x/w"], self.X))
    self.key("enter")
    self.assertEqual((self.s.open, self.s.current()["name"]), ("/code/a", "x"))

  def test_the_help_keeps_it(self):
    self.click(*self.X)
    self.key("?", "esc")
    self.assertEqual((self.s.view, self.s.pin), ("wall", self.X))


  def test_enter_opens_the_brick_under_the_pointer_in_another_repo(self):
    self.hover("brick", "/code/b", "branch", "x")
    self.assertEqual(self.s.hot[1], "/code/a")
    self.key("enter")
    self.assertEqual(self.s.open, "/code/b")


class DoubleTap(Mouse):
  """A phone sends a click and a Tab for two quick taps."""

  def tap(self, *act, later=.0):
    self.click(*act)
    if later:
      act, at = self.app._tap
      self.app._tap = act, at - later
    self.app.handle(("key", "tab"))

  def test_it_opens_on_the_wall(self):
    self.tap(*Wall.X)
    self.assertEqual((self.s.view, self.s.open, self.s.current()["name"]), ("tree", "/code/a", "x"))

  def test_it_opens_on_a_page(self):
    self.key("a")
    self.tap("row", "/code/a", "branch", "x")
    self.assertEqual((self.opened, self.s.open), (["https://github.com/acme/a/tree/x"], "/code/a"))

  def test_later_it_is_a_tab(self):
    self.tap(*Wall.X, later=.5)
    self.assertEqual((self.s.view, self.s.pin, self.s.hot), ("wall", None, ("repo", "/code/b")))

  def test_a_second_tab_is_a_tab(self):
    self.tap(*Wall.X)
    self.app.handle(("key", "tab"))
    self.assertEqual(self.s.open, "/code/b")

  def test_a_key_in_between_ends_it(self):
    self.click(*Wall.X)
    self.app.handle(("key", "down"))
    self.app.handle(("key", "tab"))
    self.assertEqual(self.s.view, "wall")

  def test_on_a_pinned_item_it_opens_once(self):
    self.click(*Wall.X)
    self.tap(*Wall.X)
    self.assertEqual((self.s.view, self.s.open), ("tree", "/code/a"))
    self.click("row", "/code/a", "branch", "x")
    self.tap("row", "/code/a", "branch", "x")
    self.assertEqual((self.opened, self.s.open), (["https://github.com/acme/a/tree/x"], "/code/a"))

  def test_on_a_button_it_presses_once(self):
    self.click(*Wall.X)
    self.tap("copy")
    self.assertEqual((self.copied, self.s.pin), (["/code/x/w"], Wall.X))


class Page(Mouse):
  def row(self, kind, name):
    return "row", "/code/a", kind, name

  def test_the_first_line_is_selected_and_not_pinned(self):
    self.key("a")
    self.assertEqual((self.s.current()["name"], self.s.pin), ("x", None))
    self.click(*self.row("branch", "x"))
    self.assertEqual((self.opened, self.s.pin), ([], self.row("branch", "x")))
    self.click(*self.row("branch", "x"))
    self.assertEqual(self.opened, ["https://github.com/acme/a/tree/x"])

  def test_hover_shows_and_selects_nothing(self):
    self.key("a")
    self.hover(*self.row("branch", "z"))
    self.assertIn("about z", self.foot())
    self.assertEqual(self.s.current()["name"], "x")
    self.key("y")
    self.key("up", "down", "y")  # the arrows go on from the selected line
    self.assertEqual(self.copied, ["/code/a", self.s.current()["tree"] or "/code/a"])
    self.click(*self.row("branch", "y"))
    self.hover(*self.row("branch", "z"))
    self.assertIn("about y", self.foot())

  def test_enter_and_o_open_the_line_under_the_pointer(self):
    self.key("a")
    for k in ("enter", "o"):
      self.hover(*self.row("branch", "z"))
      self.assertEqual(self.s.current()["name"], "x")
      self.key(k)
      self.assertEqual(self.opened.pop(), "https://github.com/acme/a/tree/z", k)

  def test_the_wall_forgets_what_was_under_the_pointer_or_pinned_on_a_page(self):
    for do in (self.hover, self.click):
      for back in (lambda: self.key("left"), lambda: self.click("back")):
        self.s.zoom("/code/a")
        self.s.hot = "repo", "/code/b"
        do(*self.row("branch", "z"))
        back()
        self.assertEqual((self.s.view, self.s.pin), ("wall", None))
        self.assertNotIn("about z", self.foot())
        self.key("enter")
        self.assertEqual((self.s.open, self.s.current()["name"]), ("/code/b", "x"))

  def test_a_click_never_scrolls(self):
    self.load(repo("a", [branch("b%02d" % i, commit=99 - i) for i in range(40)]))
    first = self.row("branch", "b00")
    for back, by in ((("key", "up"), 1), (("wheel", -1), 1), (("key", "home"), 5)):
      self.opened.clear()
      self.s.zoom("/code/a")
      self.app.draw(100, 36)
      while self.s.top < 1:
        self.key("down")
      x, y = self.where(*first)
      for _ in range(2):
        self.app.handle(("click", x, y))
        self.app.draw(100, 36)
        self.assertEqual(self.s.top, 1)
      self.assertEqual(self.opened, ["https://github.com/acme/a/tree/b00"])
      self.app.handle(back)
      self.app.draw(100, 36)
      self.assertEqual(self.s.top, 0, back)  # the heading is back

  def test_what_has_no_page_opens_none(self):
    self.key("a")
    for row in (self.row("branch", "y"), self.row("tree", "/code/x/w"), self.row("stash", "stash@{1}"), self.row("ignored", "old")):
      self.click(*row)
      self.click(*row)
      self.assertEqual((self.s.message, self.opened, self.s.pin), ("no web page", [], row))
    self.key("enter")
    self.assertEqual(self.opened, ["https://github.com/acme/a"])

  def test_a_link_stays_one_click(self):
    self.load(repo("a", [branch("x", commit=3), branch("y", commit=2, pr=pull(7))]))
    self.key("a")
    self.click("row", "/code/a", "branch", "x")
    self.click("url", "https://example.com/7")
    self.assertEqual((self.opened, self.s.pin), (["https://example.com/7"], self.row("branch", "x")))

  def test_moving_drops_the_pin_and_escape_too(self):
    self.key("a")
    for ev in (("key", "down"), ("key", "j"), ("key", "pgdn"), ("key", "home"), ("wheel", 1)):
      self.click(*self.row("branch", "y"))
      self.app.handle(ev)
      self.assertIsNone(self.s.pin, ev)
    self.click(*self.row("branch", "y"))
    self.key("esc")
    self.assertEqual((self.s.view, self.s.pin, self.s.current()["name"]), ("tree", None, "y"))
    self.key("esc")
    self.assertEqual(self.s.view, "wall")

  def test_two_clicks_against_one_frame_after_the_lines_moved(self):
    self.key("a")
    x, y = self.where(*self.row("branch", "z"))
    self.app.handle(("click", x, y))
    self.s.repos[0]["branches"].reverse()  # as an answer sorts them
    self.app._relist()
    self.app.handle(("click", x, y))  # the old frame still
    self.assertEqual(self.opened, ["https://github.com/acme/a/tree/z"])
    self.assertEqual(self.s.current()["name"], "z")

  def test_the_same_place_is_another_item_after_the_lines_moved(self):
    self.key("a")
    x, y = self.where(*self.row("branch", "x"))
    self.app.handle(("click", x, y))
    self.s.repos[0]["branches"].reverse()
    self.app._relist()
    self.app.draw(100, 36)
    self.app.handle(("click", x, y))
    self.assertEqual((self.opened, self.s.pin), ([], self.row("branch", "z")))


class Turned(Mouse):
  """The second half of a double click does not act on the view the first half opened."""

  def test_a_double_click_on_open_opens_one_thing(self):
    self.s.select(Wall.X)
    x, y = self.where("open")
    self.app.handle(("click", x, y))
    self.assertEqual(self.where("open"), (x, y))  # the button is in the same place there
    self.app.handle(("click", x, y))
    self.assertEqual((self.s.view, self.opened), ("tree", []))

  def again(self, later=0, dx=0, key=None):
    self.s.view, self.app._turned = "wall", None
    self.s.select(Wall.X)
    x, y = self.where("open")
    self.app.handle(("click", x, y))
    self.app.draw(100, 36)
    if key:
      self.key(key)
    if later:
      at, when = self.app._turned
      self.app._turned = at, when - later
    self.app.handle(("click", x + dx, y))
    return len(self.opened)

  def test_later_elsewhere_or_after_a_key_it_is_a_click(self):
    self.assertEqual([self.again(), self.again(later=.5), self.again(dx=1), self.again(key="y")], [0, 1, 2, 3])

  def test_a_click_that_changed_no_view_holds_up_nothing(self):
    self.key("a")
    self.click("copy")
    self.click("copy")
    self.assertEqual(self.copied, ["/code/x/w"] * 2)


class Kept(Mouse):
  """A pin holds by identity, and goes with its item."""

  def test_over_a_rescan(self):
    for view, act in (("wall", Wall.X), ("tree", ("row", "/code/a", "branch", "x"))):
      self.load(*self.some())
      self.s.view = "wall"
      if view == "tree":
        self.s.zoom("/code/a")
      self.click(*act)
      self.load(repo("a", [branch("new", commit=9), branch("x", commit=1)]), repo("b", [branch("x", commit=30)]))
      self.assertEqual((self.s.view, self.s.pin), (view, act))
      self.assertIn("about x", self.foot())
      self.load(repo("a", [branch("new", commit=9)]))
      self.assertIsNone(self.s.pin)
      self.assertNotIn("about x", self.foot())
      self.click("copy")
      self.assertEqual(self.copied.pop(), "/code/a")

  def test_a_repo_that_is_gone(self):
    self.click("repo", "/code/b")
    self.load(repo("a", [branch("x", commit=3)]))
    self.assertEqual((self.s.pin, self.s.hot), (None, ("repo", "/code/a")))

  def test_over_an_answer(self):
    self.click(*Wall.X)
    self.send("answer", "/code/a", None, (0, 0, [], {}), {"x": {"kind": "patch", "commit": "", "base": "origin/main", "local": False}})
    self.assertEqual(self.s.pin, Wall.X)

  def test_an_answer_that_takes_the_item_away(self):
    self.load(repo("a", [branch("y", commit=1)], tags=[repos._item("tag", "v1", letter="T", commit=1)]))
    self.s.zoom("/code/a")
    self.click("row", "/code/a", "tag", "v1")
    self.hover("row", "/code/a", "tag", "v1")
    self.send("answer", "/code/a", None, (1, 0, [], {}), {})
    self.assertEqual((self.s.repos[0]["tags"], self.s.pin, self.s.hover), ([], None, None))

  def test_what_was_hovered_goes_too(self):
    self.hover(*Wall.X)
    self.load(repo("a", [branch("y", commit=2)]))
    self.assertIsNone(self.s.hover)

  def test_a_stash_is_known_by_its_commit(self):
    self.load(stashed(kept(0, "aaa", "first"), kept(1, "bbb", "second")))
    self.s.zoom("/code/a")
    self.click("row", "/code/a", "stash", "bbb")
    self.load(stashed(kept(0, "bbb", "second")))
    self.assertEqual((self.s.pin, self.s.current()["name"]), (("row", "/code/a", "stash", "bbb"), "stash@{0}"))
    self.load(stashed(kept(0, "ccc", "third")))
    self.assertIsNone(self.s.pin)

  def test_over_lazygit(self):
    self.click(*Wall.X)
    self.click("lazygit")
    self.load(*self.some())
    self.assertEqual((self.ran, self.s.pin), (["/code/x/w"], Wall.X))


class Buttons(Mouse):
  def chips(self, c):
    """[(name, y, first column, column after it)] in the footer."""
    return sorted(((a[0], y, x, end) for y, x, end, a in c.hits if a[0] in ("open", "copy", "lazygit") and len(a) > 1), key=lambda b: b[2])

  def test_one_row_in_the_same_place_whatever_is_shown(self):
    r = self.s.repos[0]
    for tier in TIERS:
      for w, h in SIZES:
        self.s.tier, places = tier, set()
        for view, acts in (("wall", [("repo", "/code/clean"), ("repo", "/code/a"), Wall.X, Wall.Y, ("brick", "/code/a", "stash", "")]),
                           ("tree", [("row", "/code/a") + views.ident(b) for b in views.rows(r) if isinstance(b, dict)])):
          self.s.view = "wall"
          if view == "tree":
            self.s.zoom("/code/a")
          for act in acts:
            self.s.select(act)
            c = self.app.draw(w, h)
            self.assertEqual(c.over, [], (w, h, act))
            places.add(tuple(self.chips(c)))
        self.assertEqual(len(places), 1, (w, h, tier))
        got = places.pop()
        self.assertEqual([(name, y) for name, y, *_ in got], [(name, h - 2) for name in ("open", "copy", "lazygit")], (w, h))
        self.assertTrue(all(end - x >= 6 for _, _, x, end in got))
        self.assertTrue(all(b[2] - a[3] >= 2 for a, b in zip(got, got[1:])))

  def test_the_words(self):
    c = self.app.draw(100, 36)
    for words in (" open ", " copy path ", " lazygit "):
      self.assertIn(words, c.text()[-2])
    self.s.lazygit = None
    self.assertEqual([b[0] for b in self.chips(self.app.draw(100, 36))], ["open", "copy"])

  def test_they_act_on_what_the_footer_shows(self):
    self.hover(*Wall.X)
    self.click("copy")
    self.click("lazygit")
    self.assertEqual((self.copied, self.ran), (["/code/x/w"], ["/code/x/w"]))
    self.click("open")
    self.assertEqual((self.s.view, self.s.current()["name"]), ("tree", "x"))
    self.app._turned = None  # long ago
    self.click("open")
    self.assertEqual(self.opened, ["https://github.com/acme/a/tree/x"])
    self.click("row", "/code/a", "stash")
    self.click("open")
    self.assertEqual((self.s.message, len(self.opened)), ("no web page", 1))

  def test_the_one_at_the_top_of_a_page_too(self):
    self.key("a", "down")  # y, which has no checkout
    self.hover("row", "/code/a", "branch", "x")
    x, y = next((x, y) for y, x, _, a in self.app.draw(100, 36).hits if a == ("lazygit",))
    self.app.handle(("click", x, y))
    self.assertEqual(self.ran, ["/code/x/w"])

  def test_copy_path_shows_what_it_copies(self):
    for act, path in ((Wall.X, "/code/x/w"), (Wall.Y, "/code/a"), (("repo", "/code/b"), "/code/b"), (("brick", "/code/a", "stash", ""), "/code/a")):
      self.s.select(act)
      self.assertIn(path, self.app.draw(100, 36).text()[-2])
      self.click("copy")
      self.assertEqual(self.copied.pop(), path)
    self.key("a", "end")
    self.assertIn("/code/old", self.app.draw(100, 36).text()[-2])
    self.click("copy")
    self.assertEqual(self.copied.pop(), "/code/old")

  def test_the_path_of_the_repo_has_the_word_repo_before_it(self):
    for act, own in ((Wall.X, True), (Wall.Y, False), (("brick", "/code/a", "stash", ""), False)):
      self.s.select(act)
      self.assertEqual("repo /code/a" not in self.app.draw(100, 36).text()[-2], own, act)
    self.s.select(("repo", "/code/a"))  # its path is its own
    self.assertNotIn("repo /code/a", self.app.draw(100, 36).text()[-2])

  def test_a_long_path_keeps_its_end(self):
    long = "/code/" + "deep/" * 30 + "end"
    self.load(repo("a", [branch("x", commit=1, tree=long)], [checkout(long)]))
    self.s.select(Wall.X)
    for w in (100, 60):
      line = self.app.draw(w, 36).text()[-2]
      self.assertIn("deep/end ", line)
      self.assertEqual(cells(line), w)
    line = self.app.draw(50, 36).text()[-2]  # fewer than 16 cells are left, so it goes and the keys have them
    self.assertNotIn("deep", line)
    self.assertIn("^f fetch", line)

  def test_a_repo_without_lines_opens_its_own_page(self):
    self.load(repo("e", [], error="cannot be read"))
    self.s.zoom("/code/e")
    self.click("open")
    self.assertEqual(self.opened, ["https://github.com/acme/e"])

  def test_they_light_up_and_stay_dark_for_the_one_at_the_top(self):
    self.key("a")
    for name in ("open", "copy", "lazygit"):
      _, y, x, _ = next(b for b in self.chips(self.app.draw(100, 36)) if b[0] == name)
      dark = self.app.frame.rows[y][x][2]
      self.app.handle(("hover", x, y))
      c = self.app.draw(100, 36)
      self.assertNotEqual(c.rows[y][x][2], dark, name)
      self.assertEqual([b[0] for b in self.chips(c) if c.rows[b[1]][b[2]][2] != dark], [name])
    self.app.handle(("hover",) + self.where("lazygit"))
    c = self.app.draw(100, 36)
    self.assertEqual({c.rows[b[1]][b[2]][2] for b in self.chips(c)}, {dark})

  def test_a_low_screen_keeps_what_ends_a_rebase(self):
    b = tree("t", doing="rebase", held=True, rebasing="feature/x", step="3 of 5", subject="work", commit=2)
    s = state([repo("a", [], [b])], "plain")
    s.hot = ("brick", "/code/a") + views.ident(b)
    text = "\n".join(views.draw(s, 148, 24).text())
    for words in ("2 on no remote", "stopped at 3 of 5", "git rebase --continue or --abort"):
      self.assertIn(words, text)


class Looks(Mouse):
  """Hover is quiet, the selection is loud."""

  def cell(self, *act):
    x, y = self.where(*act)
    return self.app.frame.rows[y][x][1:4]

  def test_a_brick_a_tile_a_clean_repo_and_a_line(self):
    for act in (Wall.X, ("repo", "/code/b"), ("repo", "/code/clean"), ("row", "/code/a", "branch", "z"), ("row", "/code/a", "stash")):
      self.s.view = "wall"
      if act[0] == "row":
        self.s.zoom("/code/a")
      self.app.handle(("hover", 0, 3))
      plain = self.cell(*act)
      self.hover(*act)
      over = self.cell(*act)
      self.click(*act)
      loud = self.cell(*act)
      self.assertEqual(len({plain, over, loud}), 3, (act, plain, over, loud))

  def test_in_the_ledger(self):
    self.load(*[repo("r%02d" % i, [branch("x", edit=1)]) for i in range(60)])
    act = "repo", "/code/r03"
    seen = []
    for do in (lambda: None, lambda: self.hover(*act), lambda: self.click(*act)):
      do()
      seen.append(self.cell(*act))
    self.assertEqual(len(set(seen)), 3, seen)

  def test_the_pin_shows(self):
    self.key("a")  # the first line is selected
    was = self.app.draw(100, 36).rows[-1][0]
    self.click("row", "/code/a", "branch", "x")
    self.assertNotEqual(self.app.draw(100, 36).rows[-1][0], was)


if __name__ == "__main__":
  unittest.main()
