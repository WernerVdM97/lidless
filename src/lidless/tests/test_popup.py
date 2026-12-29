import unittest

from lidless import popup
from lidless.canvas import Canvas
from lidless.glyphs import SPIN, TIERS, cells

SIZES = ((148, 39), (100, 30), (63, 20), (50, 39), (40, 12))
NOW = 1_800_000_000
LINK = "https://example.com/pull/1"
LONG = "feature/" + "long-name-" * 12
WIDE = "\u6f22\u5b57" * 40
NOTES = ["app: 2 commits on no remote", LONG, WIDE, "web-shop: \033[31m\u202e" + "e\u0301" * 60]
MANY = ["repo-%02d has work" % i for i in range(60)]


def under(w, h, wide=False):
  """A dashboard to draw over: links, places to click and, when asked, wide characters everywhere."""
  c = Canvas(w, h)
  for y in range(h):
    c.put(y, 1 if wide and y % 2 else 0, ("\u6f22" if wide else "x") * ((w - 1) // (2 if wide else 1)), link=LINK, act=("repo", y))
  return c


def ask(notes=NOTES, question="Fetch all 24 repos?"):
  return popup.Ask("fetch", question, notes, "go")


def busy(done=12, **k):
  return popup.Busy("fetching", 24, done, **dict({"running": ["app", "web-shop", LONG, "api"], "failed": 2}, **k))


def text(c):
  return "\n".join(c.text())


def tile(a, name):
  x0, y0, x1, y1 = a.tiles[name]
  return [(x, y) for y in range(y0, y1) for x in range(x0, x1)]


def draws(tier):
  """Every state, as (name, function of a canvas)."""
  yield "ask", lambda c: popup.draw_ask(c, ask(), ("yes",))
  yield "short ask", lambda c: popup.draw_ask(c, ask([]), None)
  yield "long ask", lambda c: popup.draw_ask(c, ask(MANY, "Delete " + LONG + " and " + WIDE + "?"), ("no",))
  for done in (0, 12, 23, 24):
    yield "busy %d" % done, lambda c, done=done: popup.draw_busy(c, busy(done), NOW, tier)
  yield "stopping", lambda c: popup.draw_busy(c, busy(stopping=True), NOW, tier)
  yield "nothing runs", lambda c: popup.draw_busy(c, popup.Busy("fetching", 0), NOW, tier)
  yield "done", lambda c: popup.draw_done(c, "24 fetched", [], ("close",))
  yield "failures", lambda c: popup.draw_done(c, "22 fetched, 2 not", [LONG, WIDE])
  yield "many failures", lambda c: popup.draw_done(c, "0 fetched, 60 not", MANY)


class Every(unittest.TestCase):
  def test_nothing_runs_off_the_edge_or_splits_a_wide_character(self):
    for w, h in SIZES + ((24, 8), (12, 4)):
      for tier in TIERS:
        for name, draw in draws(tier):
          for wide in (False, True):
            c = under(w, h, wide)
            draw(c)
            if (w, h) in SIZES:
              self.assertEqual(c.over, [], (w, h, tier, name))
            for y, row in enumerate(c.rows):
              self.assertEqual(sum(cells(cell[0]) for cell in row), w, (w, h, tier, name, wide, y))

  def test_nothing_under_a_box_can_be_clicked(self):
    for w, h in SIZES:
      for name, draw in draws("nerd"):
        c = under(w, h)
        draw(c)
        self.assertEqual([cell for row in c.rows for cell in row if cell[5]], [], (w, h, name))
        self.assertEqual({a[0] for *_, a in c.hits} - {"yes", "no", "close", "stop"}, set(), (w, h, name))

  def test_the_same_moment_gives_the_same_picture(self):
    for w, h in SIZES:
      for tier in TIERS:
        for name, draw in draws(tier):
          a, b = under(w, h), under(w, h)
          draw(a)
          draw(b)
          self.assertEqual(a.rows, b.rows, (w, h, tier, name))


class Shorter(unittest.TestCase):
  """A question that has fewer names for a low window."""
  def words(self, h):
    ask = popup.Ask("clear", "Remove it?", ["loss " * 40, "also " * 10, "backups stay"], None, must=1, lost=2,
                    shorter=[(["loss " * 20, "also " * 10, "backups stay"], 1, 2, 2), (["loss", "also " * 10, "backups stay"], 1, 2, 2)])
    c = Canvas(60, h)
    popup.draw_ask(c, ask)
    said = "\n".join(c.text())
    return said.count("loss"), said.count("also"), "yes" in ask.tiles

  def test_fewer_names_before_a_note_is_left_out(self):
    self.assertEqual(self.words(40), (40, 10, True))
    seen = [self.words(h) for h in range(5, 41)]
    tall = [names for names, *_ in seen[popup.TALL - 5:]]
    self.assertEqual(tall, sorted(tall))
    self.assertEqual({names for names, *_ in seen}, {0, 1, 20, 40})
    for names, also, yes in seen:
      self.assertIn(also, (0, 10) if names == 1 else (0,) if not yes else (10,), names)


class Columns(unittest.TestCase):
  """Rows: what they are about on the left, the rest beside it."""
  GOOD, OLD = ("GOES FOR GOOD", "in no backup", "orange"), ("NO WAY BACK", "", "orange")

  def lines(self, notes, n, **k):
    """The text of each line, as wide as it is drawn."""
    out = []
    for parts in sum(popup._lay(notes, n, **k), []):
      line = ""
      for x, text, *_ in parts:
        self.assertGreaterEqual(x, cells(line) + 2 * bool(line), (n, parts))  # no part runs into the one before it
        line += " " * (x - cells(line)) + text
      self.assertLessEqual(cells(line), n, line)
      out.append(line)
    return out

  def test_two_columns_and_a_heading_for_each_group(self):
    notes = [popup.Row("one", "a.env 5 B, " * 8 + "b 1 B", head=self.GOOD), popup.Row("one", "a git repo", head=self.GOOD, again=True), popup.Row("two", "c 2 B", head=self.GOOD),
             popup.Row("ALSO GOES", "log")]
    self.assertEqual(self.lines(notes, 70, airy=True), [
      "GOES FOR GOOD   in no backup",
      "one             a.env 5 B, a.env 5 B, a.env 5 B, a.env 5 B, a.env 5 B,",
      "                a.env 5 B, a.env 5 B, a.env 5 B, b 1 B",
      "                a git repo",
      "two             c 2 B",
      "",
      "ALSO GOES       log"])
    self.assertEqual(self.lines(notes, 40), [
      "GOES FOR GOOD  in no backup",
      "one  a.env 5 B, a.env 5 B, a.env 5 B,",
      "  a.env 5 B, a.env 5 B, a.env 5 B,",
      "  a.env 5 B, a.env 5 B, b 1 B",
      "  a git repo",
      "two  c 2 B",
      "ALSO GOES  log"])

  def test_the_same_label_in_another_group_is_said_again(self):
    self.assertEqual(self.lines([popup.Row("x", "a", head=self.GOOD), popup.Row("x", "b", head=self.OLD)], 30), ["GOES FOR GOOD  in no backup", "x  a", "NO WAY BACK", "x  b"])

  def test_nothing_is_lost_or_too_long_at_any_width(self):
    labels, texts = ("x", "a-long/name-of-a-branch-" * 3, "\u6f22\u5b57" * 9), ("", "b", "word " * 30, "w" * 90, "\u6f22" * 50, "f%s 12 KB, " % ("n" * 60) * 3)
    squash = lambda text: "".join(text.split())
    for n in list(range(4, 60)) + [90, 104]:
      for label in labels:
        for text in texts:
          said = squash("".join(self.lines([popup.Row(label, text, head=self.OLD)], n)[1:]))
          self.assertEqual(said, squash(label + text), n)

  def test_a_name_and_its_size_stay_on_one_line(self):
    for n in range(40, 90):
      for line in self.lines([popup.Row("wt", "a.env 5 B, config/local.yml over 1.2 GB, 12 x vendor 900 KB and 3 more files, 4 KB")], n):
        self.assertNotRegex(line, r"(a\.env|local\.yml|over|12|x|vendor)$|^\s*(over|\d+ [KG]?B)")


class Question(unittest.TestCase):
  def drawn(self, w, h, a=None, pointed=None):
    a, c = a or ask(), under(w, h)
    popup.draw_ask(c, a, pointed)
    return a, c

  def test_the_tiles_are_where_answer_thinks_they_are(self):
    for w, h in SIZES:
      a, c = self.drawn(w, h)
      self.assertEqual({y for _, y in tile(a, "yes")}.__len__(), 3 if h >= popup.TALL else 1, (w, h))
      for y in range(h):
        for x in range(w):
          act = c.at(y, x)
          x0, y0, x1, y1 = a.box
          inside = x0 <= x < x1 and y0 <= y < y1
          want = True if act == ("yes",) else False if act == ("no",) or not inside else None
          self.assertIs(popup.answer(a, ("click", x, y)), want, (w, h, x, y))
      for name, label in (("yes", "(y)es"), ("no", "(n)o")):
        x0, y0, x1, y1 = a.tiles[name]
        self.assertIn(label, c.text()[y0 + (y1 - y0) // 2][x0:x1], (w, h))

  def test_only_y_is_yes(self):
    a, _ = self.drawn(100, 30)
    for key in ("y", "Y"):
      self.assertIs(popup.answer(a, ("key", key)), True)
    for key in ("n", "esc", "q", "enter"):
      self.assertIs(popup.answer(a, ("key", key)), False, key)
    for event in (("key", "space"), ("key", "ctrl-c"), ("key", "x"), ("key", "alt-y"), ("hover", 0, 0), ("wheel", 1), ("resize",)):
      self.assertIsNone(popup.answer(a, event), event)

  def test_no_yes_to_a_box_that_was_not_seen(self):
    a = ask()
    self.assertIsNone(popup.answer(a, ("key", "y")))
    self.assertIsNone(popup.answer(a, ("click", 0, 0)))
    for w, h, question in ((40, 4, "Fetch?"), (40, 12, "word " * 200), (8, 30, "Fetch?")):
      a, c = self.drawn(w, h, ask(MANY, question))
      self.assertNotIn("yes", a.tiles, (w, h))
      self.assertIsNone(popup.answer(a, ("key", "y")))
      self.assertNotIn(("yes",), [h[3] for h in c.hits])
      self.assertIs(popup.answer(a, ("key", "n")), False)

  def test_cut_notes_say_how_many_are_missing(self):
    for w, h in SIZES + ((40, 7),):
      a, c = self.drawn(w, h, ask(MANY))
      lines = [line.strip("\u2503 x") for line in c.text()]
      shown = sum(line.startswith("repo-") for line in lines)
      last = max(i for i, line in enumerate(lines) if "more not shown" in line)
      self.assertEqual(lines[last], "+%d more not shown" % (60 - shown), (w, h))
      self.assertFalse(any(line.startswith("repo-") for line in lines[last:]))
      self.assertIn("yes", a.tiles)

  def test_notes_that_fit_are_all_there(self):
    a, c = self.drawn(148, 39, ask(["one", "two"]))
    self.assertNotIn("more", text(c))
    for word in ("fetch", "Fetch all 24 repos?", "one", "two"):
      self.assertIn(word, text(c))

  def test_no_yes_before_it_is_known_what_to_ask(self):
    a = popup.Ask("fetch", "Fetch all repos?", [], None, ready=False)
    _, c = self.drawn(100, 30, a)
    self.assertNotIn(("yes",), [hit[3] for hit in c.hits])
    self.assertNotIn("yes", a.tiles)
    self.assertIsNone(popup.answer(a, ("key", "y")))
    self.assertIs(popup.answer(a, ("key", "n")), False)

  def test_no_yes_where_what_has_to_be_named_does_not_fit(self):
    say = "too small to name what goes for good"
    a, c = self.drawn(148, 39, popup.Ask("clear", "Remove?", MANY[:3] + ["other"], "go", must=3))
    self.assertIn("yes", a.tiles)
    self.assertNotIn(say, text(c))
    for w, h in ((40, 14), (100, 12), (148, 10)):
      with self.subTest(h=h):
        room = {14: 4, 12: 8, 10: 6}[h]
        a, c = self.drawn(w, h, popup.Ask("clear", "Remove?", MANY[:room + 1], "go", must=room + 1))
        said = " ".join(text(c).replace("\u2503", " ").replace("x", " ").split())
        self.assertIn(say, said)
        self.assertNotIn("yes", a.tiles)
        self.assertIsNone(popup.answer(a, ("key", "y")))
        self.assertIs(popup.answer(a, ("key", "n")), False)
        fits, _ = self.drawn(w, h, popup.Ask("clear", "Remove?", MANY[:room], "go", must=room))
        self.assertIn("yes", fits.tiles)
        cut, _ = self.drawn(w, h, popup.Ask("clear", "Remove?", MANY[:room + 1], "go", must=room))  # its place goes to `+2 more`
        self.assertNotIn("yes", cut.tiles)

  def test_a_word_about_a_y_that_is_held_moves_nothing(self):
    for w, h in SIZES:
      for mark, said in (("held", "let go of y first"), ("hasty", "too early: click again")):
        a, b = ask(), ask()
        setattr(b, mark, True)
        _, one = self.drawn(w, h, a)
        _, two = self.drawn(w, h, b)
        self.assertEqual((a.box, a.tiles), (b.box, b.tiles))
        self.assertIn(said, text(two))
        self.assertNotIn(said, text(one))

  def test_the_pointer_lights_a_tile(self):
    for name in ("yes", "no"):
      a, c = self.drawn(100, 30)
      _, lit = self.drawn(100, 30, pointed=(name,))
      x, y = tile(a, name)[0]
      self.assertNotEqual(c.rows[y][x][2], lit.rows[y][x][2], name)


def words(a):
  """A tile that may not be there yet: the cells it has or keeps."""
  return a.tiles.get("yes") or a.waiting


class Steady(unittest.TestCase):
  """A box that waits for its answer has everything in its place from the first frame."""

  SIZES = ((30, 10), (30, 30), (40, 14), (50, 39), (63, 20), (80, 24), (100, 13), (148, 39), (160, 45))

  def pair(self, w, h, tier, rows, notes, question="Remove 2 branches in 1 repo?", asked="Remove 12 branches and 3 stashes in 4 repos?", **k):
    """(the waiting box, what takes its place), both drawn."""
    one = popup.Ask("clear", asked, ["looking once more whether it may go"], None, ready=False, rows=rows)
    popup.draw_ask(under(w, h), one, None, NOW, tier)
    two = popup.Ask("clear", question, notes, "go", **k)
    two.after = one
    popup.draw_ask(under(w, h), two, None, NOW, tier)
    return one, two

  def test_nothing_moves_when_the_answer_comes(self):
    wraps = ["web-shop: feature/AB-123-login dropped files that no trunk ever had: a.txt, b.txt", LONG]
    for w, h in self.SIZES:
      for tier in TIERS:
        for rows in (0, 1, 4, 12, 200):
          for notes in ([], ["one"], wraps, MANY):
            one, two = self.pair(w, h, tier, rows, notes)
            at = (w, h, tier, rows, len(notes))
            self.assertEqual(one.box, two.box, at)
            self.assertEqual(one.tiles["no"], two.tiles["no"], at)
            self.assertEqual(one.waiting, two.tiles.get("yes"), at)
            self.assertIsNone(two.waiting, at)

  def test_a_question_that_gets_longer_moves_no_tile(self):
    for w, h in self.SIZES[3:]:
      for vague in (False, True):
        one = popup.Ask("clear", "Remove it?", ["looking"], None, ready=False, rows=6, vague=vague)
        popup.draw_ask(under(w, h), one, None, NOW, "nerd")
        two = popup.Ask("clear", "Remove 2 branches in " + "long-name " * 12 + "?", ["one"], "go", must=1)
        two.after = one
        popup.draw_ask(under(w, h), two, None, NOW, "nerd")
        self.assertEqual((two.tiles.get("no"), two.tiles.get("yes")), (one.tiles["no"], one.waiting), (w, h, vague))

  def test_a_question_that_gets_shorter_moves_no_tile(self):
    for w, h in self.SIZES[3:]:
      one = popup.Ask("clear", "Remove 2 branches in " + "long-name " * 12 + "?", ["looking"], None, ready=False, rows=3)
      popup.draw_ask(under(w, h), one, None, NOW, "nerd")
      x0, y0, x1, y1 = one.box
      for n in range(1, y1):
        two = popup.Ask("clear", "Remove it?", ["n%d" % i for i in range(n)], "go", must=n)
        two.after = one
        popup.draw_ask(under(w, h), two, None, NOW, "nerd")
        if two.box[1] > 0:  # there was room above
          self.assertEqual((two.tiles.get("no"), two.tiles.get("yes")), (one.tiles["no"], one.waiting), (w, h, n))
        if two.box[3] > y1:
          break
      self.assertGreaterEqual(n, one.tiles["no"][1] - 2 - 2 * (h >= popup.TALL), (w, h))  # each row above the tiles is used first

  def test_the_waiting_box_is_as_wide_and_as_high_as_asked(self):
    for w, h, wide in ((50, 39, 48), (80, 24, 72), (100, 30, 72), (148, 39, 98), (240, 60, popup.MAX_W)):
      one, _ = self.pair(w, h, "nerd", 5, ["one"])
      x0, y0, x1, y1 = one.box
      self.assertEqual((x1 - x0, x0), (wide, (w - wide) // 2))
      self.assertEqual(y0, (h - (y1 - y0)) // 2)
      other, _ = self.pair(w, h, "nerd", 8, ["one"])
      self.assertEqual(other.box[3] - other.box[1], y1 - y0 + 3, (w, h))

  def test_more_notes_than_kept_free_are_counted(self):
    _, two = self.pair(148, 39, "nerd", 4, MANY)
    c = under(148, 39)
    popup.draw_ask(c, two, None, NOW, "nerd")
    self.assertIn("+57 more not shown", text(c))

  def test_what_must_be_read_grows_upwards(self):
    one, two = self.pair(148, 39, "nerd", 2, MANY[:9], must=8)
    self.assertLess(two.box[1], one.box[1])
    self.assertEqual((two.box[0], two.box[2], two.box[3]), (one.box[0], one.box[2], one.box[3]))
    self.assertEqual((two.tiles["no"], two.tiles["yes"]), (one.tiles["no"], one.waiting))
    c = under(148, 39)
    popup.draw_ask(c, two, None, NOW, "nerd")
    for line in MANY[:8]:
      self.assertIn(line, text(c))

  def test_of_unknown_length_it_has_the_shape_of_the_screen(self):
    for w, h in self.SIZES:
      for tier in TIERS:
        for rows in (3, 12):
          one = popup.Ask("clear", "Remove 4 worktrees in app?", ["looking"], None, ready=False, rows=rows, vague=True)
          popup.draw_ask(under(w, h), one, None, NOW, tier)
          x0, y0, x1, y1 = one.box
          at = (w, h, tier, rows)
          self.assertGreaterEqual(y1 - y0, min(h, max(popup.LEAST_H, round(h * (x1 - x0) / w))), at)
          self.assertEqual(y0, (h - (y1 - y0)) // 2, at)

  def test_what_may_still_come_moves_no_tile(self):
    for w, h in self.SIZES:
      for tier in TIERS:
        for rows in (3, 12):
          for vague in (False, True):
            one = popup.Ask("clear", "Remove 4 worktrees in 1 repo?", ["looking"], None, ready=False, rows=rows, vague=vague)
            popup.draw_ask(under(w, h), one, None, NOW, tier)
            x0, y0, x1, y1 = one.box
            self.assertLessEqual(y1, h)
            for n in (1, rows, rows + y0 // 2, rows + y0):
              two = popup.Ask("clear", "Remove 4 worktrees in 1 repo?", MANY[:n], "go", must=n)
              two.after = one
              popup.draw_ask(under(w, h), two, None, NOW, tier)
              at = (w, h, tier, rows, vague, n)
              self.assertEqual((two.tiles["no"], two.box[3]), (one.tiles["no"], y1), at)
              if "yes" in two.tiles:
                self.assertEqual(two.tiles["yes"], one.waiting, at)
            c = under(w, h)
            popup.draw_done(c, "nothing can go", ["one"], None, after=one)
            self.assertEqual({y for y, *_, a in c.hits if a == ("close",)}, set(range(one.tiles["no"][1], one.tiles["no"][3])))

  def test_what_names_a_loss_grows_upwards_and_need_not_fit(self):
    one, two = self.pair(148, 39, "nerd", 2, MANY[:9], grow=8)
    self.assertLess(two.box[1], one.box[1])
    self.assertEqual((two.box[0], two.box[2], two.box[3]), (one.box[0], one.box[2], one.box[3]))
    self.assertEqual((two.tiles["no"], two.tiles["yes"]), (one.tiles["no"], one.waiting))
    c = under(148, 39)
    popup.draw_ask(c, two, None, NOW, "nerd")
    for line in MANY[:8]:
      self.assertIn(line, text(c))
    _, small = self.pair(100, 13, "nerd", 3, MANY, grow=50)
    self.assertIn("yes", small.tiles)

  def test_no_yes_where_what_must_be_read_has_no_room(self):
    one, two = self.pair(100, 13, "nerd", 3, MANY, must=50)
    self.assertNotIn("yes", two.tiles)
    self.assertIsNone(popup.answer(two, ("key", "y")))
    self.assertEqual(one.tiles["no"], two.tiles["no"])

  def test_a_blank_line_of_the_question_gives_way_to_what_must_be_read(self):
    for w, h in ((30, 10), (40, 14), (100, 13)):
      for n in range(1, 12):
        _, two = self.pair(w, h, "nerd", 3, ["n%d" % i for i in range(n)], "Remove?", "word " * 12, must=n)
        _, alone = self.pair(w, h, "nerd", 3, ["n%d" % i for i in range(n)], "Remove?", "Remove?", must=n)
        self.assertEqual("yes" in two.tiles, "yes" in alone.tiles, (w, h, n))
        self.assertIn("no", two.tiles, (w, h, n))

  def test_the_skeleton_is_deaf_and_turns(self):
    one = popup.Ask("clear", "Remove?", ["looking"], None, ready=False)
    a, b, lit = under(100, 30), under(100, 30), under(100, 30)
    popup.draw_ask(a, one, None, NOW, "nerd")
    popup.draw_ask(lit, one, ("yes",), NOW, "nerd")
    popup.draw_ask(b, one, None, NOW + .15, "nerd")
    x0, y0, x1, y1 = one.waiting
    self.assertNotIn("yes", one.tiles)
    self.assertEqual({a.at(y, x) for y in range(y0, y1) for x in range(x0, x1)}, {None})
    for y in range(y0, y1):
      for x in range(x0, x1):
        self.assertIsNone(popup.answer(one, ("click", x, y)))
        self.assertIn(a.rows[y][x][2], ("surface_1", "surface_2", "surface_3"))
    self.assertIn("(y)es", a.text()[y0 + (y1 - y0) // 2][x0:x1])
    self.assertEqual(a.rows, lit.rows)
    self.assertNotEqual(a.rows, b.rows)
    for c, now in ((a, NOW), (b, NOW + .15)):
      popup.draw_ask(c, one, None, now, "plain")
    self.assertEqual(a.text()[y0:y1], b.text()[y0:y1])

  def test_a_done_takes_the_frame(self):
    for w, h in self.SIZES:
      for lines in ([], ["app: x stays: it has moved since"], MANY):
        one, _ = self.pair(w, h, "nerd", 6, [])
        c = under(w, h)
        popup.draw_done(c, "nothing can go", lines, None, after=one)
        at = (w, h, len(lines))
        x0, y0, x1, y1 = one.box
        top = next(y for y, line in enumerate(c.text()) if "\u250f" in line)
        self.assertEqual((c.text()[top].index("\u250f"), c.text()[top].index("\u2513") + 1), (x0, x1), at)
        self.assertIn("\u2517", c.text()[y1 - 1], at)
        self.assertEqual({y for y, *_, a in c.hits if a == ("close",)}, set(range(one.tiles["no"][1], one.tiles["no"][3])), at)
        if len(lines) < 2:
          self.assertEqual(top, y0, at)


class Working(unittest.TestCase):
  def drawn(self, w, h, state=None, now=NOW, tier="nerd"):
    c = under(w, h)
    popup.draw_busy(c, state or busy(), now, tier)
    return c

  def test_it_says_how_far_and_how_to_stop(self):
    for w, h in SIZES:
      for tier in TIERS:
        said = text(self.drawn(w, h, tier=tier))
        for word in ("fetching", "12/24", "2 failed", "app", "+", "esc stops after the running ones"):
          self.assertIn(word, said, (w, h, tier))
        said = text(self.drawn(w, h, busy(stopping=True, failed=0), tier=tier))
        self.assertIn("stopping, esc ends them now", said)
        self.assertNotIn("esc stops", said)
        self.assertNotIn("failed", said)

  def test_a_tap_on_the_hint_stops(self):
    for w, h in SIZES:
      c = self.drawn(w, h)
      y = next(i for i, line in enumerate(c.text()) if "esc stops" in line)
      x = c.text()[y].index("esc stops")
      self.assertEqual((c.at(y, x), c.at(y, x + 10)), (("stop",), ("stop",)), (w, h))
      self.assertEqual({hit[3] for hit in self.drawn(w, h, busy(stopping=True)).hits}, {("stop",)})  # again, for a phone without Esc

  def test_a_narrow_or_low_screen_gets_a_bar_that_stands_still(self):
    for w, h, tier in ((50, 39, None), (40, 12, None), (100, 14, None), (148, 39, "plain")):
      a, b = (self.drawn(w, h, now=now, tier=tier) for now in (NOW, NOW + 7.3))
      still = lambda c: [[cell[1:] if cell[0] in SPIN else cell for cell in row] for row in c.rows]  # the sign may turn
      self.assertEqual(still(a), still(b), (w, h))
      bar = next(line for line in a.text() if "\u2591" in line)
      self.assertEqual(bar.count("\u2588"), bar.count("\u2591"), (w, h))

  def test_the_ring_turns_at_most_ten_times_a_second(self):
    for w, h in ((148, 39), (100, 30), (63, 20)):
      first = self.drawn(w, h, now=NOW).rows
      self.assertEqual(self.drawn(w, h, now=NOW + .09).rows, first, (w, h))
      self.assertNotEqual(self.drawn(w, h, now=NOW + .15).rows, first, (w, h))

  def test_the_ring_changes_little_from_one_frame_to_the_next(self):
    for w, h in ((148, 39), (63, 20)):
      frames = [self.drawn(w, h, now=NOW + i / 10 + .01).rows for i in range(30)]
      lit = sum(cell[0] in "\u2580\u2584" for row in frames[0] for cell in row)
      for a, b in zip(frames, frames[1:]):
        changed = sum(x != y for p, q in zip(a, b) for x, y in zip(p, q))
        self.assertLess(changed, lit / 3, (w, h))

  def test_the_done_part_burns_brighter(self):
    def bright(done):
      c = self.drawn(100, 30, busy(done))
      return sum(colour in ("yellow", "orange") for row in c.rows for cell in row if cell[0] in ("\u2580", "\u2584") for colour in cell[1:3])
    self.assertLess(bright(0), bright(12))
    self.assertLess(bright(12), bright(23))


class Results(unittest.TestCase):
  def test_cut_failures_are_counted(self):
    for w, h in SIZES:
      c = under(w, h)
      popup.draw_done(c, "0 fetched, 60 not", MANY)
      lines = [line.strip("\u2503 x") for line in c.text()]
      shown = sum(line.startswith("repo-") for line in lines)
      self.assertIn("+%d more not shown" % (60 - shown), lines, (w, h))
      self.assertIn("0 fetched, 60 not", lines)
      self.assertEqual({a[0] for *_, a in c.hits}, {"close"}, (w, h))

  def test_the_undo_stands_beside_the_title_or_below_it(self):
    for w, h in SIZES + ((24, 12), (20, 6), (12, 5), (3, 3)):
      for title in ("4 removed", "12 removed, 3 gone for good, 1 not, 7 not begun"):
        for lines in ([], ["app: x stays: it has moved since"], MANY):
          c = under(w, h)
          popup.draw_done(c, title, lines, hint="to undo", undo=True)
          self.assertEqual(c.over, [], (w, h))
          said, hits = c.text(), {(y, x0) for y, x0, _, a in c.hits if a == ("undo",)}
          at = [(y, line.index("u to undo")) for y, line in enumerate(said) if "u to undo" in line]
          self.assertEqual({y for y, _ in hits}, {y for y, _ in at} if at else {y for y, _ in hits}, (w, h))
          if w >= 50 and h >= 20:
            top = next(y for y, line in enumerate(said) if title.split(",")[0] in line)
            self.assertIn(at[0][0] - top, (0, 1), (w, h, title))
            self.assertIn(("undo",), {a for *_, a in c.hits})
    c = under(100, 36)
    popup.draw_done(c, "4 removed", [], hint="to undo", undo=True)
    row = next(row for row in c.rows if "4 removed   u to undo" in "".join(cell[0] for cell in row))
    x = "".join(cell[0] for cell in row).index("u to undo")
    self.assertEqual([row[x][1], row[x + 2][1]], ["fg", "fg_mute"])

  def test_a_hint_beside_the_title(self):
    c = under(100, 36)
    popup.draw_done(c, "1 put back", [], hint="ignored files do not come back")
    self.assertIn("1 put back   ignored files do not come back", "\n".join(c.text()))
    self.assertEqual({a[0] for *_, a in c.hits}, {"close"})

  def test_a_long_line_is_wrapped_and_not_cut(self):
    line = "app: origin/feature/AB-123-login is gone, its last commit was 1a2b3c4d5e"
    c = under(50, 39)
    popup.draw_done(c, "1 fetched", [line])
    self.assertIn(line, " ".join(" ".join(row.strip("\u2503 x") for row in c.text()).split()))

  def test_a_size_keeps_its_unit(self):
    for n in range(8, 30):
      lines = popup._wrap("goes for good: vendor 4.1 MB, log 12 KB and a 9 B", n)
      self.assertEqual([l for l in lines if l.split()[0].rstrip(",") in ("B", "KB", "MB")], [], (n, lines))

  def test_where_the_rest_is(self):
    c = under(148, 39)
    popup.draw_done(c, "1 fetched", MANY, more="in the log")
    self.assertRegex(text(c), r"\+\d+ more in the log")

  def test_red_only_for_what_went_wrong(self):
    for bad, want in ((None, "red"), (False, "green")):
      c = under(100, 30)
      popup.draw_done(c, "1 fetched", ["one"], bad=bad)
      self.assertIn(want, {cell[1] for row in c.rows for cell in row})

  def test_any_key_or_click_closes(self):
    for event, closes in ((("key", "x"), True), (("key", "esc"), True), (("click", 0, 0), True), (("hover", 0, 0), False), (("wheel", 1), False)):
      self.assertIs(popup.closes(event), closes, event)


if __name__ == "__main__":
  unittest.main()
