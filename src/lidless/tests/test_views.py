import os
import tempfile
import unittest
from unittest import mock

from lidless import views
from lidless.glyphs import TIERS

from .fake import NOW, branch, repo, state, tree

SIZES = ((40, 14), (62, 23), (62, 40), (80, 24), (100, 36), (110, 40), (200, 60))
LONG = "feature/" + "long-name-" * 12
NASTY = "feature/\u6f22\u5b57\u6f22\u5b57-\033[31m\u202e" + "e\u0301" * 40


def text(s, w=110, h=40):
  return "\n".join(views.draw(s, w, h).text())


def mixed(n=12):
  out = [repo("big", [branch("feature/%d" % i, commit=i % 3, edit=i % 2) for i in range(40)], [tree("t%d" % i) for i in range(20)], stashes=120),
         repo(NASTY, [branch(NASTY, commit=1200, files=[("new", NASTY)], subject=NASTY)]), repo("gone", [], error="fatal: " + LONG),
         repo(LONG, [branch(LONG, edit=1)])]
  return out + [repo("r%d" % i, [branch("main", new=i % 2)], behind=i) for i in range(n - len(out))]


class Verdict(unittest.TestCase):
  def test_only_a_clean_and_readable_machine_is_safe(self):
    for r, safe in ((repo("a"), True), (repo("a", [branch("x", commit=1)]), False), (repo("a", [branch("x", edit=1)]), False),
                    (repo("a", [branch("x", new=1)]), False), (repo("a", stashes=1), False), (repo("a", error="x"), False)):
      self.assertEqual(views.verdict([repo("b"), r])[1], safe)
      self.assertEqual("it is safe" in text(state([repo("b"), r])), safe)

  def test_an_old_look_shows_its_age(self):
    s = state([repo("a")])
    self.assertNotIn("seen", text(s))
    s.seen = NOW - 300
    self.assertIn("seen 5m ago", text(s))

  def test_scanning_says_what_does_not_fit(self):
    s = state([])
    s.view, s.found = "scan", [("/code/%d" % i, "repository-%d" % i) for i in range(100)]
    lines = views.draw(s, 40, 14).text()
    shown = sum(line.count("repository-") for line in lines)
    self.assertEqual(lines[-1].strip(), "+%d more" % (100 - shown))

  def test_scanning_promises_nothing(self):
    s = state([])
    s.view, s.total, s.found = "scan", 2, [("/code/a", "a"), ("/code/b", "b")]
    s.partial = {"/code/a": repo("a")}
    self.assertNotIn("safe", text(s))


class Layout(unittest.TestCase):
  def every(self, rs, tier):
    for w, h in SIZES:
      s = state(rs, tier)
      yield w, h, "wall", views.draw(s, w, h), s
      for r in s.repos[:6]:
        s.zoom(r["path"])
        for row in {s.row, len(s.rows) - 1}:
          s.row = max(0, row)
          yield w, h, "tree", views.draw(s, w, h), s
      s.view = "help"
      yield w, h, "help", views.draw(s, w, h), s

  def test_nothing_runs_off_the_edge(self):
    for tier in TIERS:
      for n in (4, 12, 40):
        for w, h, view, c, _ in self.every(mixed(n), tier):
          self.assertEqual(c.over, [], (w, h, view, tier, n))

  def test_no_repo_with_work_goes_missing(self):
    for tier in TIERS:
      for n in (1, 5, 9, 18, 30, 100):
        rs = [repo("repo%03d" % i, [branch("main", edit=1)]) for i in range(n)]
        for w, h in SIZES:
          c = views.draw(state(rs, tier), w, h)
          seen = {a[1] for *_, a in c.hits if a[0] in ("repo", "brick")}
          left = sum(int(line.strip().split()[0][1:]) for line in c.text() if line.strip().startswith("+") and line.endswith("more"))
          self.assertEqual(len(seen) + left, n, (n, w, h))

  def test_every_tile_shows_a_brick(self):
    for w, h in SIZES:
      rs = [repo("r%d" % i, [branch("main", edit=1)]) for i in range(6)]
      c = views.draw(state(rs), w, h)
      bricks = {a[1] for *_, a in c.hits if a[0] == "brick"}
      if bricks:
        self.assertEqual(len(bricks), 6, (w, h))

  def test_two_worktrees_of_the_same_name(self):
    twins = [tree("fix", path="/a/fix", new=1), tree("fix", path="/b/fix", new=1)]
    s = state([repo("a", trees=twins)])
    acts = {a for *_, a in views.draw(s, 80, 24).hits if a[0] == "brick" and a[2] == "tree"}
    self.assertEqual(len(acts), 2)
    for act in acts:
      s.zoom(act[1], act[2], act[3])
      self.assertEqual(s.current()["path"], act[3])

  def test_too_small_says_so(self):
    for w, h in ((1, 1), (39, 30), (80, 5)):
      views.draw(state(mixed()), w, h)
    self.assertIn("needs", text(state(mixed()), 30, 10))

  def test_the_selected_line_is_always_visible(self):
    s = state(mixed())
    s.zoom("/code/big")
    for step in [1] * 90 + [-7] * 20 + [1000, -1000]:
      s.move(step)
      views.draw(s, 80, 24)
      self.assertTrue(s.top <= s.row < s.top + s.height)
      self.assertIsNotNone(s.current())


class Exit(unittest.TestCase):
  def views_of(self, tier, w, h):
    for view in ("scan", "wall", "tree", "help"):
      s = state([repo("a", [branch("x", commit=1)])], tier)
      if view == "tree":
        s.zoom("/code/a")
      s.view = view
      yield view, s, views.draw(s, w, h)

  def test_every_view_has_a_cross_in_the_corner(self):
    for tier, cross in (("nerd", "\u00d7"), ("plain", "\u00d7")):
      for w, h in ((148, 39), (50, 30), (40, 14)):
        for view, _, c in self.views_of(tier, w, h):
          self.assertEqual([c.at(0, x) for x in (w - 3, w - 2, w - 1)], [("quit",)] * 3, (view, w))
          self.assertNotEqual(c.at(0, w - 4), ("quit",))
          self.assertEqual(c.text()[0][w - 3:], " " + cross, (view, w))

  def test_the_verdict_stays_readable_beside_it(self):
    s = state([repo("r%d" % i, [branch("x", commit=1)], fetched=None) for i in range(12)] + [repo("e", error="x")], "plain")
    s.busy = True
    for w in (50, 148):
      self.assertIn("12 repos keep work only on this machine", views.draw(s, w, 30).text()[0])

  def test_it_lights_up_under_the_pointer(self):
    for view, s, c in self.views_of("nerd", 80, 24):
      s.pointed = ("quit",)
      self.assertNotEqual(views.draw(s, 80, 24).rows[0][78][1:3], c.rows[0][78][1:3], view)


class LazygitButton(unittest.TestCase):
  def draw(self, w, tier, name="a", installed="/bin/lazygit", view="tree", ci=""):
    s = state([repo(name, [branch("x", commit=1)], prs=12, ci=ci)], tier)
    s.lazygit = installed
    if view == "tree":
      s.zoom(s.repos[0]["path"])
    c = views.draw(s, w, 30)
    return "".join(ch for x, ch in enumerate(c.text()[0]) if c.at(0, x) == ("lazygit",)).strip(), c

  def test_only_on_a_repos_page_and_only_when_installed(self):
    self.assertEqual(self.draw(100, "nerd", view="wall")[0], "")
    self.assertEqual(self.draw(100, "nerd", installed=None)[0], "")

  def test_the_word_where_there_is_room(self):
    self.assertEqual(self.draw(100, "nerd")[0], "\U000F02A2 lazygit")
    self.assertEqual(self.draw(100, "plain")[0], "lazygit")
    self.assertEqual(self.draw(50, "plain")[0], "lazygit")
    self.assertEqual(self.draw(40, "plain", LONG, ci="SUCCESS")[0], "lg")
    self.assertEqual(self.draw(40, "nerd", LONG, ci="SUCCESS")[0], "\U000F02A2")

  def test_nothing_runs_over_it(self):
    for tier in TIERS:
      for w in (40, 50, 63, 148):
        _, c = self.draw(w, tier, LONG)
        self.assertEqual(c.over, [])
        line = c.text()[0]
        self.assertIn("12", line, (tier, w))
        self.assertEqual([c.at(0, x) for x in (w - 3, w - 1)], [("quit",)] * 2)


class Letter(unittest.TestCase):
  def after(self, c, name):
    """The letter behind a name on screen: (text, colour)."""
    for y, line in enumerate(c.text()):
      x = line.find(name)
      if x >= 0 and y:
        at = x + len(name)
        return line[at:at + 2], c.rows[y][at + 1][1]

  def work(self, *names):
    return [repo(n, [branch("x", commit=1)]) for n in names]

  def test_it_follows_the_name_dim_on_a_tile_a_clean_repo_and_a_line(self):
    for tier in TIERS:
      tiles = views.draw(state(self.work("app") + [repo("tidy")], tier), 80, 30)
      self.assertEqual(self.after(tiles, "app"), (" a", "fg_mute"))
      self.assertEqual(self.after(tiles, "tidy"), (" b", "surface_3"))  # the clean name is fg_mute itself
      self.assertNotIn(" A ", "\n".join(tiles.text()))
      lines = views.draw(state(self.work(*["app%02d" % i for i in range(20)]), tier), 50, 20)
      self.assertEqual(self.after(lines, "app00"), (" a", "fg_mute"))

  def test_a_cut_name_still_shows_it(self):
    for w, h in SIZES:
      for n in (1, 20):
        c = views.draw(state([repo("long" * 60 + "%02d" % i, [branch("x", commit=1)], ci="SUCCESS") for i in range(n)]), w, h)
        self.assertIn("\u2026 a", "\n".join(c.text()), (w, h, n))
        self.assertEqual(c.over, [])
      c = views.draw(state([repo("long" * 60)]), w, h)
      self.assertIn("\u2026 a", "\n".join(c.text()), (w, h, "clean"))

  def test_a_repo_without_one_shows_none(self):
    for rs in (self.work("app"), [repo("app")], self.work(*["app%02d" % i for i in range(20)])):
      s = state(rs)
      for r in s.repos:
        r["key"] = ""
      text = "\n".join(views.draw(s, 50, 20).text())
      self.assertIn("app", text)
      self.assertNotRegex(text, "app(\\d\\d)? [a-z]\\b")


class Words(unittest.TestCase):
  def test_numbers_and_ages(self):
    self.assertEqual([views.human(n) for n in (0, 999, 1500, 5 << 20, 3 << 30, 40 << 30)], ["0B", "999B", "1K", "5M", "3.0G", "40G"])
    self.assertEqual([views.ago(NOW - s, NOW) for s in (5, 120, 7200, 86400, 86400 * 20)], ["now", "2m", "2h", "1d", "2w"])
    self.assertEqual(views.ago(None), "never")

  def test_home_is_a_tilde_even_through_a_link(self):
    with tempfile.TemporaryDirectory() as top:
      os.makedirs(os.path.join(top, "real", "code"))
      os.symlink("real", os.path.join(top, "me"))
      with mock.patch.dict(os.environ, HOME=os.path.join(top, "me")):
        self.assertEqual([views.home(os.path.join(top, "me", "code")), views.home(os.path.realpath(os.path.join(top, "me", "code"))), views.home(top + "/meet")],
                         ["~/code", "~/code", top + "/meet"])

  def test_a_tile_says_what_is_wrong(self):
    self.assertIn("unsafe repository", text(state([repo("a", [], error="fatal: unsafe repository")])))

  def test_colours(self):
    self.assertEqual([views.tone(branch("x", **k)) for k in ({"commit": 1, "edit": 1}, {"new": 1, "clear": True}, {"clear": True}, {})], ["red", "yellow", "green", None])

  def test_a_branch_link_is_escaped(self):
    self.assertEqual(views.branch_url(repo("a"), branch("me/a b#\u00e9")), "https://github.com/acme/a/tree/me/a%20b%23%C3%A9")


if __name__ == "__main__":
  unittest.main()
