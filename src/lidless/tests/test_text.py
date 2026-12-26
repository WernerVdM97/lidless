import os
import unittest

from lidless import config, glyphs, palette
from lidless.canvas import Canvas

from .world import World


class Glyphs(unittest.TestCase):
  def test_every_glyph_is_one_cell_or_absent(self):
    for t in glyphs.TIERS:
      for name in glyphs._ALL:
        g = glyphs.Glyphs(t)[name]
        self.assertTrue(g == "PR" or glyphs.cells(g) == len(g) <= 1, (t, name))

  def test_plain_never_uses_the_private_area(self):
    self.assertFalse([n for n, (_, p) in glyphs._ALL.items() if any(ord(c) >= 0xE000 for c in p)])

  def test_the_tier_follows_the_width_unless_set(self):
    self.assertEqual([glyphs.tier("auto", 62), glyphs.tier("auto", 63), glyphs.tier("nerd", 40), glyphs.tier("plain", 200)], ["plain", "nerd", "nerd", "plain"])

  def test_cut_counts_cells(self):
    self.assertEqual(glyphs.cut("abcdef", 4), "abc\u2026")
    self.assertEqual(glyphs.cut("abcd", 4), "abcd")
    for n in range(8):
      self.assertLessEqual(glyphs.cells(glyphs.cut("\u6f22\u5b57\u6f22\u5b57", n)), n)

  def test_clean_leaves_nothing_that_moves_the_cursor(self):
    self.assertEqual([glyphs.cells(glyphs.clean(s)) for s in ("\u26a0\ufe0f", "\U0001f44d\U0001f3fd", "\u1112\u1161\u11ab")], [1, 2, 2])
    self.assertEqual(glyphs.clean("a\033[2Jb\rc\u202ed\u200be\x9bf\udcffg"), "a?[2Jb?cde?f?g")


class Drawing(unittest.TestCase):
  P = {n: h for n, h in palette.BUILTIN.items()}

  def test_wide_characters_keep_the_columns(self):
    c = Canvas(8, 1)
    self.assertEqual(c.put(0, 0, "\u6f22e\u0301x"), 4)
    c.put(0, 4, "|")
    self.assertEqual(c.text(), ["\u6f22e\u0301x|"])

  def test_a_mark_after_a_wide_character_stays(self):
    c = Canvas(4, 1)
    c.put(0, 0, "\u304b\u3099x")
    self.assertEqual(c.text(), ["\u304b\u3099x"])

  def test_a_link_cannot_carry_an_escape(self):
    c = Canvas(4, 1)
    for bad in ("https://x.example/\033\\\033[2J", "https://x.example/a b", "https://x.example/\u00e9", "javascript:x", "file:///etc"):
      c.put(0, 0, "ab", link=bad)
      self.assertIsNone(c.at(0, 0), bad)
    self.assertNotIn("\033]8", c.lines(self.P)[0])

  def test_a_wide_character_does_not_straddle_the_edge(self):
    c = Canvas(3, 1)
    c.put(0, 2, "\u6f22")
    self.assertEqual(c.text(), [""])
    self.assertEqual(len(c.over), 1)

  def test_what_is_drawn_later_is_clicked_first_and_areas_lie_under_it(self):
    c = Canvas(10, 2)
    c.put(0, 2, "abc", act=("a",))
    c.put(0, 3, "x", act=("x",))
    c.area(0, 0, 2, 10, ("area",))
    self.assertEqual([c.at(0, x)[0] for x in (0, 2, 3, 4, 5)], ["area", "a", "x", "a", "area"])
    self.assertIsNone(c.at(5, 5))

  def test_lines_close_what_they_open(self):
    c = Canvas(6, 1)
    c.put(0, 0, "ab", "red", bold=True, link="https://x.example/a")
    c.put(0, 4, "c")
    line = c.lines(self.P)[0]
    self.assertTrue(line.endswith("\033[0m"))
    self.assertEqual(line.count("\033]8;;https://x.example/a\033\\"), 1)
    self.assertEqual(line.count("\033]8;;\033\\"), 1)


class Files(World):
  def conf(self, text):
    return config.Settings(config.parse(text))

  def test_settings(self):
    c = self.conf("\ufeff# note\nDepth = 2\njira_url='https://j.example'\nstale_days=x\nbroken\nwhat=1\n")
    self.assertEqual((c.number("depth"), c.text("jira_url"), c.number("stale_days"), c.unknown()), (2, "https://j.example", 14, ["what"]))
    self.assertEqual([self.conf("github=%s" % v).flag("github") for v in ("1", "off", "No")], [True, False, False])

  def test_the_environment_wins(self):
    os.environ["LIDLESS_DEPTH"] = "7"
    self.addCleanup(os.environ.pop, "LIDLESS_DEPTH")
    self.assertEqual(self.conf("depth=2").number("depth"), 7)

  def test_tickets(self):
    c = self.conf("jira_url=https://j.example/")
    self.assertEqual(config.ticket("feature/AB-12-x", c), ("AB-12", "https://j.example/browse/AB-12"))
    self.assertIsNone(config.ticket("fix/utf-8", c))
    self.assertIsNone(config.ticket("feature/AB-12", self.conf("")))
    self.assertIsNone(config.ticket("feature/AB-12", self.conf("jira_url=javascript:x")))
    c = self.conf("jira_url=https://j.example/browse\njira_projects=AB, CD")
    self.assertEqual(config.ticket("review/cd-7", c), ("CD-7", "https://j.example/browse/CD-7"))
    self.assertIsNone(config.ticket("feature/XY-1", c))

  def test_palettes(self):
    path = self.write(".", "p.env", "# c\nred=#010203\norange=#040506\nsky = \"#0a0b0c\"\nfg=nonsense\nnord8=#070809\n")
    got = palette.load(self.conf("palette=" + path))
    self.assertEqual((got["red"], got["orange"], got["sky"], got["fg"]), ("#010203", "#040506", "#0a0b0c", palette.BUILTIN["fg"]))
    self.assertEqual(set(got), set(palette.BUILTIN))
    self.assertEqual(palette.load(self.conf("palette=/nowhere")), palette.BUILTIN)
    self.assertEqual(palette.load(self.conf("")), palette.BUILTIN)

  def test_the_muted_red_is_neither_red_nor_grey_and_takes_the_text_colour(self):
    light = "red=#d20f39\nfg=#4c4f69\non_accent=#dce0e8\nsurface_2=#bcc0cc\nfg_mute=#8c8fa1\n"
    dark = "red=#fb4934\nfg=#ebdbb2\non_accent=#1d2021\nsurface_2=#504945\nfg_mute=#928374\n"

    def lum(h):
      v = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
      return sum(k * (c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4) for k, c in zip((.2126, .7152, .0722), v))

    for theme in ("", light, dark):
      got = palette.load(self.conf("palette=" + self.write(".", "t.env", theme + "red_mute=#000000\n")))
      a, b = sorted((lum(got["fg"]), lum(got["red_mute"])), reverse=True)
      self.assertGreaterEqual((a + .05) / (b + .05), 4.5, theme)
      self.assertNotIn(got["red_mute"], (got["red"], got["surface_2"], "#000000"), theme)
      self.assertNotIn(got["red_soft"], (got["red"], got["fg_mute"]), theme)
    self.assertEqual(palette.unknown(self.conf("palette=" + self.write(".", "t.env", "red_mute=#000000\n"))), ["red_mute"])

  def test_a_catppuccin_palette_is_left_alone(self):
    conf = self.conf("palette=" + self.write(".", "c.env", "base=#010203\ntext=#010203\nmauve=#010203\nred=#040506\nsky=#070809\n"))
    self.assertTrue(palette.is_catppuccin(conf))
    self.assertEqual(palette.load(conf), palette.BUILTIN)
    ours = self.conf("palette=" + self.write(".", "o.env", "bg=#000000\nfg=#ffffff\nsky=#070809\nbase=#010203\ntext=#010203\n"))
    self.assertFalse(palette.is_catppuccin(ours))
    self.assertEqual((palette.load(ours)["fg"], palette.load(ours)["sky"]), ("#ffffff", "#070809"))

  def test_catppuccin_names_without_base_and_text_leave_the_rest_working(self):
    want = dict(palette.BUILTIN, red="#040506", sky="#070809")
    want.update(zip(palette.DERIVED, palette.muted(want)))
    for names in (["text"], ["base"], ["mauve", "peach"]):
      conf = self.conf("palette=" + self.write(".", "c.env", "red=#040506\nsky=#070809\nbg=#000000\npink=#000000\n" + "".join("%s=#010203\n" % n for n in names)))
      self.assertFalse(palette.is_catppuccin(conf), names)
      self.assertEqual((palette.load(conf), palette.unknown(conf)), (want, names))


if __name__ == "__main__":
  unittest.main()
