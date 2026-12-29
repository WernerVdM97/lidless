import os
import re
import tempfile
import unittest
from unittest import mock

from lidless import glyphs, repos, views
from lidless.canvas import Canvas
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


class Room(unittest.TestCase):
  """Names whole, no empty rows, and a footer that is as high whatever it says."""
  WALLS = ((160, 45), (148, 39), (120, 30), (100, 30), (80, 24), (63, 20), (50, 39), (40, 20))
  SHORT = ("app", "api", "infra", "ui-kit", "docs-site", "notes", "web", "dotfiles")
  LONGER = ("integration-gateway", "mobile-client-shared", "reporting-dashboards", "data-pipeline-runner", "app")

  def work(self, names, n, **k):
    """n repos of all sizes with work, and four clean ones."""
    rs = [repo("%s-%02d" % (names[i % len(names)], i), [branch("feature/%d" % j, commit=1) for j in range(1 + i * 7 % 11)],
               ci={"passed": 3} if i % 2 else {}, **k) for i in range(n)]
    return rs + [repo("tidy-%d" % i) for i in range(4)]

  def every(self):
    for w, h in self.WALLS:
      for tier in TIERS:
        for n in (1, 8, 15, 40):
          for names in (self.SHORT, self.LONGER):
            for seat in (0, 2):
              s = state(self.work(names, n), tier)
              s.seat = seat
              yield (w, h, tier, n, names[0], seat), s, views.draw(s, w, h)

  def foot(self, c):
    """The row the footer begins at."""
    return max(y for y, row in enumerate(c.rows) if row[0][0] == "\u256d")

  def test_no_name_is_cut_with_15_repos_on_a_wide_wall(self):
    for tier in TIERS:
      for names in (self.SHORT, self.LONGER):
        for seat in (0, 2):
          s = state(self.work(names, 15), tier)
          s.seat = seat
          wall = "\n".join(views.draw(s, 160, 45).text())
          self.assertEqual([r["name"] for r in s.repos if " %s %s " % (r["name"], r["key"].lower()) not in wall and r["n"]], [], (tier, seat))

  def test_tiles_never_overlap_nor_leave_their_room(self):
    # by share alone the first of these would be 15 columns wide, and the first two of the others share 5 rows
    for sizes, h, w in ((((20, 3, 6, 0), (40, 28, 6, 0)), 7, 40), (((1, 3, 6, 0), (1, 28, 6, 0), (2, 8, 6, 0), (8, 8, 6, 0), (40, 28, 6, 0)), 20, 40)):
      seen = [(j, i) for y, x, th, tw in views.fill(sizes, h, w) for j in range(y, y + th) for i in range(x, x + tw)]
      self.assertEqual(sorted(seen), [(j, i) for j in range(h) for i in range(w)])
      for _, _, th, tw in views.fill(sizes, h, w):
        self.assertTrue(th >= views.LOWEST and tw >= views.NARROWEST, (th, tw))

  def test_a_very_long_name_does_not_cost_the_others_theirs(self):
    for w, h in ((160, 45), (148, 39)):
      s = state([repo("x" * 60, [branch("a", commit=1)])] + self.work(self.SHORT, 14))
      wall = views.draw(s, w, h)
      self.assertEqual([r["name"] for r in s.repos[:15] if len(r["name"]) < 60 and r["name"] + " " not in "\n".join(wall.text())], [], (w, h))
      self.assertRegex("\n".join(wall.text()), "x{20,}\u2026 [a-z] ")

  def test_tiles_that_cannot_hold_their_names_are_still_tiles(self):
    c = views.draw(state(self.work(self.LONGER, 15)), 80, 24)
    self.assertEqual(len({a[1] for *_, a in c.hits if a[0] == "brick"}), 15)

  def test_names_give_way_before_big_repos_lose_their_bricks(self):
    sizes = (("long-name-of-a-repo-with-work", 1), ("design-system", 34), ("app", 17), ("integration-gateway-service", 3), ("web-shop", 3),
             ("reporting", 8), ("mobile-client", 3), ("api", 5), ("data-pipeline", 3), ("x", 1), ("notes", 1))
    s = state([repo(name, [branch("feature/%d" % i, commit=1) for i in range(n)]) for name, n in sizes])
    seen = {a for *_, a in views.draw(s, 80, 24).hits if a[0] == "brick"}
    self.assertGreaterEqual(len(seen), 79 - 25)

  def test_a_tile_keeps_its_place_when_the_checks_come(self):
    for w, h in self.WALLS:
      rs = self.work(self.LONGER, 15)
      s = state(rs)
      areas = lambda: [x for x in views.draw(s, w, h).hits if x[-1][0] == "repo"]
      for r in rs:
        r["ci"] = {}
      was = areas()
      for r in rs:
        r["ci"] = {"failed": 1}
      self.assertEqual(areas(), was, (w, h))

  def test_no_row_is_empty_between_the_tiles_and_the_footer(self):
    for case, s, c in self.every():
      self.assertEqual(c.over, [], case)
      if any(a[0] == "brick" for *_, a in c.hits):
        rows = c.text()
        first = next(y for y in range(3, c.h) if rows[y])
        self.assertLessEqual(first, 4, case)
        self.assertNotIn("", rows[first:], case)

  def test_the_footer_grows_with_the_screen_and_not_with_what_it_says(self):
    b = branch("feature/AB-1", commit=1, edit=1, files=[("edit", "a")] * 3, pr=opened(checks={"passed": 1}), up=True)
    s = state([repo("app", [b, branch("main")], stashes=9), repo("tidy")])
    for (w, h), want in (((160, 45), 8), ((148, 39), 8), ((120, 30), 7), ((80, 24), 5), ((40, 20), 5)):
      areas = set()
      for hot in (("repo", "/code/app"), ("brick", "/code/app", "branch", "feature/AB-1"), ("brick", "/code/app", "stash", ""), ("repo", "/code/tidy")):
        s.hot = hot
        c = views.draw(s, w, h)
        self.assertEqual(h - self.foot(c), want, (w, h, hot))
        areas.add(tuple(x for x in c.hits if x[-1][0] == "brick"))
        self.assertRegex(c.text()[h - 2], "^\u2502  open    copy path  ", (w, h, hot))
      self.assertEqual(len(areas), 1)

  def test_the_last_line_of_a_pages_footer_is_kept_too(self):
    b = branch("feature/AB-1", commit=1, edit=1, files=[("edit", "a")] * 3, pr=opened(checks={"passed": 1}), up=False)
    for w, h in self.WALLS + ((62, 23),):
      s = state([repo("app", [b])])
      s.zoom("/code/app")
      c = views.draw(s, w, h)
      self.assertRegex(c.text()[h - 2], "^\u2502  open    copy path  ", (w, h))
      self.assertIn("A change", "\n".join(c.text()), (w, h))
      if h >= 24:
        self.assertIn("no upstream", "\n".join(c.text()), (w, h))  # the last line of all

  def test_the_age_of_the_base_is_in_the_footer(self):
    b = branch("feature/x", commit=1, files=[("edit", "a")], pr=opened())
    for w, h in ((160, 45), (148, 39), (120, 30), (100, 30), (50, 39)):
      s = state([repo("app", [b])])
      s.hot = ("brick", "/code/app", "branch", "feature/x")
      with mock.patch.object(repos, "bases", return_value=["origin/main"]), mock.patch.object(s, "bases", {("/code/app", "feature/x"): ("main", 3, NOW - 86400)}):
        self.assertIn("3 behind main, forked 1 day ago", text(s, w, h), (w, h))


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
  def draw(self, w, tier, name="a", installed="/bin/lazygit", view="tree", ci=None):
    s = state([repo(name, [branch("x", commit=1)], prs=12, ci=ci or {})], tier)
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
    self.assertEqual(self.draw(40, "plain", LONG, ci={"passed": 1})[0], "lg")
    self.assertEqual(self.draw(40, "nerd", LONG, ci={"passed": 1})[0], "\U000F02A2")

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
        c = views.draw(state([repo("long" * 60 + "%02d" % i, [branch("x", commit=1)], ci={"passed": 1}) for i in range(n)]), w, h)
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


def opened(number=7, state="open", checks=None, **k):
  return dict({"number": number, "url": "https://example.com/%d" % number, "title": "A change", "state": state, "checks": checks or {},
               "oid": "x", "base": "main", "fork": False}, **k)


def brick(s, name="feature/x", w=110):
  """(text, colour of the last glyph) of a branch's brick on the wall."""
  c = views.draw(s, w, 30)
  y, x = min(h[:2] for h in c.hits if h[-1][0] == "brick" and h[-1][3] == name)
  return c.text()[y][x:x + 5], c.rows[y][x + 3][1]


class Kinds(unittest.TestCase):
  NAMES = ("feature/x", "hotfix/x", "bugfix/x", "review/x", "release/x", "chore/x", "main", "develop", "spike")
  WORDS = ("feature", "hotfix", "bugfix", "review", "release", "chore", "main", "develop", "other")
  ICONS = "\U000F0674\U000F0238\U000F00E4\U000F0420\U000F14DE\U000F05B7\U000F02DC\U000F0169\U000F09DF"
  LETTERS = "FHBRLCMD\u2022"

  def work(self, tier):
    return state([repo("a", [branch(n, commit=1) for n in self.NAMES], [tree("w", new=1)])], tier)

  def test_an_icon_in_the_nerd_tier_and_the_letter_in_the_plain_one(self):
    for tier, marks, worktree in (("nerd", self.ICONS, "\U000F14CB"), ("plain", self.LETTERS, "W")):
      s = self.work(tier)
      for name, mark in zip(self.NAMES, marks):
        self.assertEqual(brick(s, name)[0][1], mark, (tier, name))
      self.assertEqual(brick(s, "/code/x/w")[0][1], worktree)
      s.zoom("/code/a")
      rows = views.draw(s, 110, 40).text()
      for name, mark in zip(("x", "develop", "w"), (marks[0], marks[-2], worktree)):
        self.assertTrue(any(line[3:6] == " %s " % mark and line[7:].startswith(name) for line in rows), (tier, name))
      s.view = "help"
      for word, mark in zip(self.WORDS + ("worktree",), marks + worktree):
        self.assertIn("%s %s" % (mark, word), text(s))


class Checks(unittest.TestCase):
  def work(self, checks, tier="nerd", state_="open", ci=None):
    return state([repo("a", [branch("feature/x", pr=opened(state=state_, checks=checks))], ci=ci or {}, mine=[1])], tier)

  def test_a_brick_has_the_worst_group_and_its_count(self):
    for tier, failed, needs, running, waiting, passed, skipped in (
        ("plain", "\u2717", "?", "\u25b8", "\u2026", "\u2713", "-"),
        ("nerd", "\U000F0156", "\U000F0026", "\U000F040A", "\U000F0150", "\U000F012C", "\U000F0374")):
      for checks, want in (({"passed": 4, "failed": 1}, failed + "1"), ({"needs": 2, "running": 1}, needs + "2"), ({"running": 3}, running + "3"),
                           ({"waiting": 9, "passed": 1}, waiting + "9"), ({"passed": 10}, passed + "+"), ({"skipped": 1}, skipped + "1")):
        self.assertEqual(brick(self.work(checks, tier))[0][2:4], want, (tier, checks))

  def test_the_footer_shows_every_group(self):
    s = self.work({"failed": 1, "passed": 4}, "plain")
    s.hot = ("brick", "/code/a", "branch", "feature/x")
    self.assertIn("PR #7  \u27171 \u27134  A change", text(s))

  def test_the_page_of_a_repo_shows_every_group_where_there_is_room(self):
    s = self.work({"failed": 1, "running": 2, "passed": 14}, "plain")
    s.zoom("/code/a")
    self.assertIn("\u27171 \u25b82 \u271314 7", text(s))
    c = views.draw(s, 50, 30)
    self.assertIn("\u27171 7", c.text()[3])
    self.assertEqual(c.over, [])

  def test_beside_a_name_the_count_where_there_is_room(self):
    rs = lambda n, name: state([repo(name % i, [branch("x", commit=1)], ci={"failed": 12, "passed": 1}) for i in range(n)], "plain")
    self.assertIn("app00 a \u271712 ", text(rs(1, "app%02d")))
    tight = text(rs(1, "long" * 60 + "%02d"), 40, 30)
    self.assertIn("\u2026 a \u2717 ", tight)
    self.assertIn("app00 a \u271712", "\n".join(views.draw(rs(20, "app%02d"), 50, 20).text()))
    s = rs(1, "app%02d")
    self.assertIn("\u271712 checks", text(s))
    s.zoom("/code/app00")
    self.assertIn("\u271712", views.draw(s, 100, 30).text()[0])


class PullRequests(unittest.TestCase):
  STATES = (("open", "#", "\U000F04C2", "blue"), ("draft", "\u25e6", "\uf4dd", "fg_mute"), ("closed", "\u2298", "\uf4dc", "red"),
            ("merged", "\u2713", "\U000F062D", "purple"))

  def work(self, pr, tier="plain", **k):
    s = state([repo("a", [branch("feature/x", pr=pr, **k)], mine=[1])], tier)
    s.hot = ("brick", "/code/a", "branch", "feature/x")
    return s

  def test_the_icon_on_a_brick(self):
    for name, plain, nerd, colour in self.STATES:
      for tier, icon in (("plain", plain), ("nerd", nerd)):
        s = self.work(opened(state=name), tier)
        s.hot = None
        self.assertEqual(brick(s), (" %s %s " % (s.g["feature"], icon), colour), (name, tier))

  def test_on_a_green_brick_it_has_the_text_colour(self):
    s = self.work(opened(state="merged"), merged=opened(state="merged"), clear=True)
    s.hot = None
    self.assertEqual(brick(s), (" F \u2713 ", "on_accent"))

  def test_work_wins_over_the_icon(self):
    self.assertEqual(brick(self.work(opened(state="closed"), commit=3))[0], " F 3 ")

  def test_checks_of_an_open_one_win_over_its_icon(self):
    self.assertEqual(brick(self.work(opened(state="draft", checks={"passed": 2})))[0], " F\u27132 ")

  def test_the_footer_says_the_state_unless_it_is_open(self):
    self.assertIn("PR #7  A change", text(self.work(opened())))
    for name in ("draft", "closed", "merged"):
      self.assertIn("PR #7  %s  A change" % name, text(self.work(opened(state=name))))

  def test_merged_elsewhere_says_where(self):
    s = self.work(opened(state="merged", base="feature/base"), commit=2)
    self.assertIn("merged into feature/base in #7", text(s))
    self.assertNotIn("merged in #7", text(s))

  def test_a_held_branch_says_merged_without_the_green(self):
    for held, colour in ((False, "green"), (True, "fg_mute")):
      s = self.work(opened(state="merged"), merged=opened(state="merged"), held=held, doing="bisect" if held else "")
      c = views.draw(s, 110, 40)
      y, line = next((y, line) for y, line in enumerate(c.text()) if "merged in #7" in line)
      self.assertEqual(c.rows[y][line.index("merged in #7")][1], colour)

  def test_the_page_of_a_narrow_screen_keeps_names_and_headings(self):
    every = [opened(number=n, state=name, checks=checks) for n in (1234, 12345) for name, checks in
             (("draft", {"passed": 12}), ("open", {"failed": 1, "passed": 12}), ("open", None), ("closed", None))]
    for p in every:
      for tier in TIERS:
        for w in (40, 45, 50):
          s = state([repo("a", [branch("feature/login%02d" % i, pr=p, commit=1) for i in range(12)], [tree("t%d" % i) for i in range(12)])], tier)
          s.zoom("/code/a")
          rows = views.draw(s, w, 40).text()
          case = (p["number"], p["state"], tier, w)
          self.assertEqual(sum("lo" in line[7:] for line in rows[2:16]), 12, case)
          for word in ("BRANCHES", "WORKTREES"):
            line = next(line for line in rows if word in line)
            self.assertIn(word + "  12", line, case)
            self.assertIn(line.split(word + "  12")[1][:1], ("", " "), case)

  def test_the_page_keeps_of_a_pull_request_what_leaves_the_names_room(self):
    s = self.work(opened(number=1234, state="draft", checks={"passed": 12}))
    s.zoom("/code/a")
    for w, want, gone in ((50, "\u25e6 \u271312 1234", None), (45, "\u25e6 1234", "\u271312")):
      row = views.draw(s, w, 40).text()[3]
      self.assertIn(want, row, w)
      if gone:
        self.assertNotIn(gone, row, w)

  def test_the_page_keeps_the_worst_checks_where_they_cost_the_names_nothing(self):
    s = self.work(opened(number=42, checks={"failed": 1, "passed": 4}))
    s.zoom("/code/a")
    self.assertIn("\u27171 42", views.draw(s, 40, 40).text()[3])

  def test_a_line_keeps_the_worst_checks_though_another_has_no_room_for_them(self):
    s = state([repo("a", [branch("feature/x", pr=opened(number=12, checks={"failed": 1})),
                          branch("feature/y", pr=opened(number=13, state="draft", checks={"running": 3}))])], "plain")
    s.zoom("/code/a")
    page = views.draw(s, 40, 40).text()
    self.assertIn("\u27171 12", next(line for line in page if "x" in line[6:12]))
    self.assertIn("\u25e6 13", next(line for line in page if "y" in line[6:12]))

  def test_the_page_of_a_repo(self):
    for name, plain, _, _ in self.STATES[1:]:
      s = self.work(opened(state=name))
      s.zoom("/code/a")
      self.assertIn("%s 7" % plain, text(s), name)
    s = self.work(opened())
    s.zoom("/code/a")
    self.assertIn("#7", text(s))


class Bricks(unittest.TestCase):
  def test_the_stash_comes_after_every_brick_that_holds_work(self):
    s = state([repo("a", [branch("idle"), branch("solved", merge=1, doing="merge")], stashes=1)], "plain")
    c = views.draw(s, 110, 30)
    self.assertEqual([h[-1][3] for h in sorted(c.hits) if h[-1][0] == "brick" and h[0] == min(x[0] for x in c.hits if x[-1][0] == "brick")],
                     ["solved", "", "idle"])

  def test_the_number_of_others_commits_is_whole_beside_a_pull_request(self):
    for tier in TIERS:
      for w in (50, 148):
        for n, state_ in ((16, "open"), (3, "merged")):
          s = state([repo("a", [branch("x", commit=1)], [tree("t", other=n, pr=opened(state=state_))])], tier)
          self.assertEqual(brick(s, "/code/x/t", w)[0][2:], "%2d " % n, (tier, w, state_))

  def test_a_hundred_stashes_and_a_selected_brick(self):
    s = state([repo("a", [branch("x", pr=opened(state="closed"))], stashes=100)], "plain")
    s.hot = ("brick", "/code/a", "branch", "x")
    self.assertEqual(brick(s, "")[0], " \u2261++ ")
    self.assertEqual(brick(s, "x")[1], "on_accent")  # its own colour cannot be read on the light one

  def test_a_submodule_with_only_something_unfinished_stays(self):
    r = repo("app/sub", [], [tree("t", doing="bisect")], nested=True)
    self.assertEqual(views.unfinished(r), ["bisect running"])
    self.assertEqual(repos.order([r, repo("app/idle", [], nested=True)]), [r])


class Unreadable(unittest.TestCase):
  """What was read of a repo with an error is below it, or counted."""

  def rs(self, others):
    return [repo("bad", [branch("feature/%d" % i, commit=1) for i in range(5)], stashes=1, error="a worktree is gone")] + [
      repo("r%d" % i, [branch("x", commit=1)]) for i in range(others)]

  def test_every_brick_is_shown_or_counted(self):
    hidden = set()
    for w, h in SIZES + ((148, 39), (50, 39)):
      for others in (0, 3, 9, 14):
        for tier in TIERS:
          s = state(self.rs(others), tier)
          for r in s.repos:
            r["wall"] = views.weight(r)
          c = views.draw(s, w, h)
          seen = {a for *_, a in c.hits if a[0] == "brick" and a[1] == "/code/bad"}
          y, x, tw = next((y, x, end - x) for y, x, end, a in sorted(c.hits) if a == ("repo", "/code/bad"))
          rows = [row[x:x + tw] for row in c.rows]
          if rows[y][0][0] != "\u256d":
            continue  # a line each
          self.assertIn("a worktree", "".join(cell[0] for cell in rows[y + 1]))
          low = next(i for i in range(y + 1, h) if rows[i][0][0] == "\u2570")
          more = re.search(r"\+(\d+)", "".join(cell[0] for cell in rows[low]))
          hidden.add(int(more.group(1)) if more else 0)
          self.assertEqual(len(seen) + (int(more.group(1)) if more else 0), 6, (w, h, others, tier))
    self.assertIn(0, hidden)
    self.assertGreater(max(hidden), 0)

  def test_the_lowest_tile_counts_them_all(self):
    r = self.rs(0)[0]
    s, c = state([r]), Canvas(30, 3)
    views.tile(s, c, r, 0, 0, 3, 30)
    self.assertIn("a worktree is gone", c.text()[1])
    self.assertIn(" +6 ", c.text()[2])

  def test_one_without_any_counts_none(self):
    r = repo("bad", [], error="a worktree is gone")
    s, c = state([r]), Canvas(30, 3)
    views.tile(s, c, r, 0, 0, 3, 30)
    self.assertNotIn("+", c.text()[2])


class BrickOrder(unittest.TestCase):
  """The tile: checked out, main, develop, then urgency."""

  def drawn(self, r, per, h=3):
    """The names on a tile with `per` bricks to a row."""
    s, c = state([r]), Canvas(3 + 6 * per, h)
    views.tile(s, c, r, 0, 0, h, c.w)
    at = {}
    for y, x, *_, act in c.hits:
      if act[0] == "brick":
        at.setdefault(act, (y, x))
    return [os.path.basename(a[3]) if a[2] == "tree" else a[3] or a[2] for a in sorted(at, key=at.get)]

  def demo(self, **k):
    return repo("a", [branch("feature/work", commit=1), branch("main"), branch("develop"), branch("feature/here"), branch("feature/old", ts=1)],
                [tree("base", branch="feature/here", main=True)], **k)

  def test_pinned_where_there_is_room(self):
    self.assertEqual(self.drawn(self.demo(), 6), ["feature/here", "main", "develop", "feature/work", "feature/old"])

  def test_not_when_work_would_be_hidden(self):
    self.assertEqual(self.drawn(self.demo(), 3)[0], "feature/work")
    self.assertEqual(self.drawn(self.demo(), 4), ["feature/here", "main", "develop", "feature/work"])

  def test_exactly_full(self):
    self.assertEqual(self.drawn(self.demo(), 5), ["feature/here", "main", "develop", "feature/work", "feature/old"])

  def test_the_stash_keeps_its_place_and_counts_as_work(self):
    self.assertEqual(self.drawn(self.demo(stashes=1), 6), ["feature/here", "main", "develop", "feature/work", "stash", "feature/old"])
    self.assertEqual(self.drawn(self.demo(stashes=1), 4)[:2], ["feature/work", "stash"])

  def test_something_unfinished_is_work(self):
    r = repo("a", [branch("main", ts=2), branch("x", doing="merge", ts=NOW), branch("y", ts=1)])
    self.assertEqual(self.drawn(r, 1), ["x"])
    self.assertEqual(self.drawn(r, 2), ["main", "x"])

  def test_urgency_alone_does_not_hide_it_either(self):
    r = repo("a", [branch("main"), branch("develop"), branch("x", doing="bisect", ts=1)], stashes=1)
    self.assertEqual(self.drawn(r, 2), ["x", "stash"])

  def test_a_detached_main_checkout_is_the_pinned_one(self):
    r = repo("a", [branch("main"), branch("x", commit=1)], [tree("base", main=True)])
    self.assertEqual(self.drawn(r, 4), ["base", "main", "x"])

  def test_one_brick_only(self):
    self.assertEqual(self.drawn(repo("a"), 1), ["main"])

  def test_the_page_keeps_urgency(self):
    s = state([self.demo()])
    s.zoom("/code/a")
    self.assertEqual(next(b for b in s.rows if isinstance(b, dict))["name"], "feature/work")


def landed(commit="3b8f21a9c4d5e6f7", local=False, kind="content"):
  return {"kind": kind, "commit": commit, "base": "main", "local": local}


class Landed(unittest.TestCase):
  """Work that reached main in another form, and work still being looked at."""
  BOTH = ((148, 39), (50, 39))

  def draw(self, items, w, h, tier, hot="", view="wall", trees=()):
    s = state([repo("app", items, trees)], tier)
    if view == "tree":
      s.zoom("/code/app", "branch", hot)
    elif hot:
      s.hot = ("brick", "/code/app", "branch", hot)
    return s, views.draw(s, w, h)

  def every(self, items, **k):
    for tier in TIERS:
      for w, h in self.BOTH:
        yield (tier, w), self.draw(items, w, h, tier, **k)

  def brick(self, s, name, w, h):
    """(its five characters, their backgrounds, those of the row below), of a brick that is not selected"""
    was, s.hot = s.hot, ("repo", "/code/app")
    c, s.hot = views.draw(s, w, h), was
    y, x = next((y, x) for y, x, _, a in c.hits if a[0] == "brick" and a[3] == name)
    return "".join(cell[0] for cell in c.rows[y][x:x + 5]), [cell[2] for cell in c.rows[y][x:x + 5]], [cell[1] for cell in c.rows[y + 1][x:x + 5]]

  def fg(self, c, words):
    """The colour of the last place that says so: the footer comes after the totals."""
    y, x = [(y, line.index(words)) for y, line in enumerate(c.text()) if words in line][-1]
    return c.rows[y][x][1]

  def test_landed_is_green_with_a_mark_and_the_footer_names_the_proof(self):
    for proof, words in ((landed(), "landed in main as 3b8f21a"), (landed("", kind="patch"), "landed in main, in several commits")):
      for at, (s, c) in self.every([branch("feature/x", clear=True, landed=proof)], hot="feature/x"):
        text, backs, below = self.brick(s, "feature/x", at[1], 39)
        self.assertEqual((backs, below), (["green"] * 5, ["green"] * 5), at)
        self.assertIn(s.g["broom"], text, at)
        self.assertIn(words, "\n".join(c.text()), at)
        self.assertNotIn("nothing on it that is not merged", "\n".join(c.text()), at)
        self.assertIn("1 to clear", c.text()[2], at)

  def test_the_way_back_when_nothing_is_left_to_clear(self):
    full = [branch("main", commit=12, edit=3, new=4), branch("x", other=20)]
    for tier in ("nerd", "plain"):
      for w, h in ((148, 39), (50, 39), (40, 14)):
        for items in ([branch("main")], full):
          at, stashes = (tier, w, len(items)), 3 if items is full else 0
          c, was = (views.draw(state([repo("app", items, stashes=stashes, removed=n)], tier), w, h) for n in (12, 0))
          self.assertEqual(c.over, [], at)
          self.assertIn(("clear",), [a for *_, a in c.hits], at)
          self.assertIn("12 removed", "\n".join(c.text()), at)
          self.assertEqual(self.fg(c, " removed"), "fg_mute", at)
          self.assertNotIn(("clear",), [a for *_, a in was.hits], at)
          for y in (1, 2):  # nothing else gave way
            self.assertTrue(c.text()[y].startswith(was.text()[y][:w - 14].rstrip()), at)
    c = views.draw(state([repo("app", [branch("x", clear=True)], removed=12)]), 148, 39)
    self.assertNotIn("removed", "\n".join(c.text()))

  def test_a_merged_pull_request_keeps_its_words(self):
    p = {"number": 12, "url": "https://example.com/12", "state": "merged", "base": "main", "title": "t", "checks": {}}
    for at, (s, c) in self.every([branch("x", clear=True, landed=landed(), pr=p, merged=p)], hot="x"):
      said = "\n".join(c.text())
      self.assertIn("merged in #12", said, at)
      self.assertNotIn("landed in", said, at)

  def test_landed_only_here_is_half_green_and_still_work(self):
    items = [branch("main"), branch("feature/x", commit=3, landed=landed(local=True))]
    for at, (s, c) in self.every(items, hot="feature/x"):
      text, backs, below = self.brick(s, "feature/x", at[1], 39)
      self.assertEqual(backs, ["surface_2"] * 3 + ["green"] * 2, at)
      self.assertEqual(below, backs, at)
      self.assertEqual(text[1], s.g["feature"], at)
      self.assertEqual(text[3], s.g["ok"], at)
      said = "\n".join(c.text())
      self.assertIn("landed in main here, main is not pushed", said, at)
      self.assertIn("3 on no remote", said, at)
      self.assertIn("1 landed here", c.text()[2], at)
      self.assertNotIn("to clear", said, at)
      self.assertNotIn("CLEAN", said, at)
      self.assertNotIn(s.g["broom"] if s.g.tier == "nerd" else "to clear", said, at)
      self.assertFalse(views.verdict(s.repos)[1], at)

  def test_landed_only_here_on_the_repos_page(self):
    for at, (s, c) in self.every([branch("feature/x", commit=3, landed=landed(local=True))], view="tree", hot="feature/x"):
      y = next(y for y, line in enumerate(c.text()) if " x" in line and s.g["feature"] in line)
      self.assertEqual([cell[2] for cell in c.rows[y][3:6]], ["surface_2", "surface_2", "green"], at)
      self.assertEqual(c.rows[y][5][0], s.g["ok"], at)

  def test_a_selected_half_brick_is_selected_and_keeps_its_mark(self):
    s = state([repo("app", [branch("x", commit=3, landed=landed(local=True))])])
    s.hot = ("brick", "/code/app", "branch", "x")
    c = views.draw(s, 100, 36)
    y, x = next((y, x) for y, x, _, a in c.hits if a[0] == "brick")
    text, backs, below = "".join(cell[0] for cell in c.rows[y][x:x + 5]), [cell[2] for cell in c.rows[y][x:x + 5]], [cell[1] for cell in c.rows[y + 1][x:x + 5]]
    self.assertEqual((backs, below, text[3]), (["fg"] * 5, ["fg"] * 5, s.g["ok"]))

  def test_being_looked_at_is_muted_red_with_a_mark_and_words(self):
    for at, (s, c) in self.every([branch("feature/x", commit=3, proving=True)], hot="feature/x"):
      text, backs, below = self.brick(s, "feature/x", at[1], 39)
      self.assertEqual((backs, below), (["red_mute"] * 5, ["red_mute"] * 5), at)
      self.assertEqual((text[0], text[3]), ("~" if s.g.tier == "plain" else " ", "3"), at)
      said = "\n".join(c.text())
      self.assertIn("checking whether it has landed", said, at)
      self.assertEqual(self.fg(c, "%s 3 on no remote" % s.g["commit"]), "red_soft", at)
      self.assertIn("1 repo keeps work only on this machine"[:30], c.text()[0], at)
      self.assertEqual(c.rows[0][0][2], "red", at)
      self.assertIn("3 commits", c.text()[2], at)

  def test_its_row_on_the_repos_page(self):
    for at, (s, c) in self.every([branch("feature/x", commit=3, proving=True)], view="tree", hot="feature/x"):
      y = next(y for y, line in enumerate(c.text()) if " x" in line and s.g["feature"] in line)
      self.assertEqual([cell[2] for cell in c.rows[y][3:6]], ["red_mute"] * 3, at)
      self.assertEqual(c.rows[y][3][0], "~" if s.g.tier == "plain" else " ", at)
      self.assertEqual(self.fg(c, "3   "), "red_soft", at)

  def test_a_repos_red_is_muted_only_when_all_of_it_is_being_looked_at(self):
    looked, red = branch("x", commit=3, proving=True), branch("y", commit=2)
    for items, want in (([looked], "red_soft"), ([looked, red], "red"), ([looked, branch("y", commit=2, edit=1, proving=True)], "red")):
      s = state([repo("app", items)])
      c = views.draw(s, 100, 36)
      self.assertEqual(self.fg(c, "%d commits" % s.repos[0]["commit"]), want)
      self.assertEqual("3 commits, being checked" in "\n".join(c.text()), want == "red_soft")
      s = state([repo("r%02d" % i, items) for i in range(30)])  # more than there are tiles for
      c = views.draw(s, 50, 20)
      y = next(y for y, line in enumerate(c.text()) if line.startswith(" r00"))
      self.assertEqual({cell[1] for cell in c.rows[y][30:37] if cell[0].strip()}, {want})  # the column of commits
      self.assertEqual(s.g["proving"] in c.text()[y], want == "red_soft")

  def test_edits_and_unfinished_work_win(self):
    proofs = dict(proving=True, landed=landed(local=True))
    for k in (dict(edit=1), dict(new=1), dict(merge=1), dict(doing="rebase")):
      for extra in (proofs, dict(proving=True), dict(landed=landed())):
        base = dict(k, commit=0 if extra.get("landed") == landed() else 2)
        was, now = (views.draw(state([repo("app", [b])]), 100, 36) for b in (branch("x", **base), branch("x", **dict(base, **extra))))
        self.assertEqual(now.rows[1:], was.rows[1:], (k, extra))

  def test_the_bar_says_how_many_are_left(self):
    items = [branch("x%d" % i, commit=1, proving=True) for i in range(7)]
    for tier in TIERS:
      for w in (148, 80, 50, 40):
        s = state([repo("app", items)], tier)
        bar = views.draw(s, w, 39).text()[0]
        sign = glyphs.spinner(s.now, tier)
        self.assertTrue("%s checking 7" % sign in bar or "%s7" % sign in bar, (tier, w, bar))
        self.assertEqual("checking 7" in bar, w >= 80, (tier, w, bar))
      self.assertNotIn("checking", views.draw(state([repo("app", [branch("x", commit=1)])], tier), 148, 39).text()[0])

  def test_nothing_moves_as_the_sign_turns_or_goes(self):
    for at, (s, c) in self.every([branch("x", commit=1, proving=True), branch("main")]):
      s.now += .1
      turned = views.draw(s, at[1], 39)
      still = lambda c: [[cell[1:] if cell[0] in glyphs.SPIN else cell for cell in row] for row in c.rows[1:]]  # signs turn
      self.assertEqual((still(turned), turned.hits), (still(c), c.hits), at)
      self.assertEqual(turned.text()[0] != c.text()[0], at[0] == "nerd", at)
      done = views.draw(state([repo("app", [branch("x", commit=1), branch("main")])], at[0]), at[1], 39)
      self.assertEqual(done.hits, c.hits, at)

  def test_nothing_is_safe_while_something_is_being_looked_at(self):
    rs = [repo("app", [branch("x", proving=True)])]
    self.assertFalse(views.verdict(rs)[1])
    self.assertNotIn("it is safe", text(state(rs)))

  def test_nothing_runs_off_the_edge(self):
    items = [branch(LONG, commit=1200, proving=True), branch("b", commit=120, landed=landed(local=True)), branch("c", clear=True, landed=landed(""))]
    for tier in TIERS:
      for w, h in SIZES:
        for name in (LONG, "b", "c"):
          for view in ("wall", "tree"):
            _, c = self.draw(items, w, h, tier, hot=name, view=view)
            self.assertEqual(c.over, [], (tier, w, view, name))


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
