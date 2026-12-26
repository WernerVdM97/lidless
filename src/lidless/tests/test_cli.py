import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

import lidless
from lidless import cli, github, repos

from .fake import answer, gh, node
from .world import World

TOP = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
BIN = os.path.join(TOP, "bin", "lidless")


class Case(World):
  def run_cli(self, *args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
      code = cli.main(list(args))
    return code, out.getvalue(), err.getvalue()


class Check(Case):
  def test_the_three_answers(self):
    self.clone("app")
    self.assertEqual(self.run_cli("check", self.at)[:2], (0, "it is safe, sign off\n"))
    self.clone("broken")
    with open(os.path.join(self.at, "broken", ".git", "HEAD"), "w") as f:
      f.write("nonsense")
    code, out, _ = self.run_cli("check", self.at)
    self.assertEqual((code, "broken" in out, "safe" in out), (2, True, False))
    self.write("app", "new")
    code, out, _ = self.run_cli("check", self.at)
    self.assertEqual((code, "app" in out), (1, True))
    self.assertEqual(self.run_cli("check", "-q", self.at), (1, "", ""))

  def test_a_folder_inside_a_dirty_checkout_beside_a_clean_one(self):
    self.clone("app")
    self.clone("clean")
    self.write("app", "sub/new")
    self.assertEqual(self.run_cli("check", os.path.join(self.at, "app", "sub"), os.path.join(self.at, "clean"))[0], 1)

  def test_it_never_says_safe_by_accident(self):
    for args in (["check", "/nowhere"], ["check", self.at], ["check", "--what"], ["check", "--depth"], ["check", "--depth", "x"], ["check", "--tier=ascii"]):
      self.assertEqual(self.run_cli(*args)[0], 2, args)
    self.clone("app")
    with mock.patch.object(repos, "load", side_effect=RuntimeError("bug")):
      code, _, err = self.run_cli("check", self.at)
    self.assertEqual((code, "bug" in err), (2, True))

  def test_a_reader_that_left(self):
    self.clone("app")
    self.write("app", "new")
    r, w = os.pipe()
    os.close(r)
    p = subprocess.run([sys.executable, BIN, "check", self.at], stdout=w, stderr=subprocess.PIPE, timeout=60, env=dict(os.environ, PYTHONUNBUFFERED="1"))
    os.close(w)
    self.assertEqual((p.returncode, p.stderr), (1, b""))

  def test_nobody_reads_the_error(self):
    for redirect in ("2>&-", ">&- 2>&-", ""):
      for debug in ("", "1"):
        r, w = os.pipe()
        os.close(r)
        p = subprocess.run(["/bin/sh", "-c", '"$0" check /nowhere ' + redirect, BIN], stdout=w, stderr=w, timeout=60, env=dict(os.environ, PYTHONUNBUFFERED="1", LIDLESS_DEBUG=debug))
        os.close(w)
        self.assertEqual(p.returncode, 2, (redirect, debug))

  def test_a_damaged_install(self):
    os.makedirs(os.path.join(self.top, "bad", "bin"))
    shutil.copy(BIN, os.path.join(self.top, "bad", "bin"))
    p = subprocess.run([os.path.join(self.top, "bad", "bin", "lidless"), "check", self.at], stderr=subprocess.PIPE, timeout=60)
    self.assertEqual((p.returncode, b"lidless: " in p.stderr), (2, True))

  def test_a_merged_branch_is_safe_with_github_only(self):
    self.clone("app")
    self.git("app", "checkout", "-q", "-b", "done")
    oid = self.commit("app")
    command, log = gh(self.top, {"data": {"r0": answer(merged={0: (7, oid)})}})
    with mock.patch.dict(os.environ, LIDLESS_GH=command, XDG_CACHE_HOME=os.path.join(self.top, "cache")):
      self.assertEqual(self.run_cli("check", "--no-github", self.at)[0], 1)
      self.assertFalse(os.path.exists(log))
      self.assertEqual(self.run_cli("check", self.at)[0], 0)

  def test_a_merge_into_another_branch_is_not_safe(self):
    self.clone()
    self.git("app", "checkout", "-q", "-b", "feature/x")
    oid = self.commit("app")
    self.git("app", "checkout", "-q", "main")
    for base, code in (("feature/base", 1), ("develop", 0)):
      command, _ = gh(self.top, {"data": {"r0": answer(branches={0: [node(7, oid, base=base)]})}})
      with mock.patch.dict(os.environ, LIDLESS_GH=command, XDG_CACHE_HOME=os.path.join(self.top, base)):
        self.assertEqual(self.run_cli("check", self.at)[0], code, base)

  def test_an_old_answer_proves_a_merge_without_gh(self):
    self.clone("app")
    self.git("app", "checkout", "-q", "-b", "done")
    oid = self.commit("app")
    command, _ = gh(self.top, {"data": {"r0": answer(merged={0: (7, oid)})}})
    with mock.patch.dict(os.environ, LIDLESS_GH=command, XDG_CACHE_HOME=os.path.join(self.top, "cache")):
      self.run_cli("check", self.at)
      with open(github.cache_path()) as f:
        cache = json.load(f)
      for c in cache["repos"].values():
        c["at"] -= 3600
      with open(github.cache_path(), "w") as f:
        json.dump(cache, f)
      os.environ["LIDLESS_GH"] = "/nowhere/gh"
      self.assertEqual(self.run_cli("check", self.at)[0], 0)
      self.assertTrue(json.loads(self.run_cli("ls", "--json", self.at)[1])["safe"])
      self.assertEqual(self.run_cli("check", "--no-github", self.at)[0], 1)
      self.commit("app", "b")
      self.assertEqual(self.run_cli("check", self.at)[0], 1)


class List(Case):
  def test_only_what_needs_attention_unless_asked(self):
    self.clone("app")
    self.clone("clean")
    self.write("app", "new")
    code, out, _ = self.run_cli("ls", self.at)
    self.assertEqual((code, "app" in out, "clean" in out), (0, True, False))
    self.assertIn("clean", self.run_cli("ls", "--all", self.at)[1])
    self.assertEqual(self.run_cli(self.at)[1], out)  # not on a terminal

  def test_json(self):
    self.clone("app")
    self.write("app", "new")
    got = json.loads(self.run_cli("ls", "--json", self.at)[1])
    self.assertEqual((got["safe"], got["repos"][0]["new"], got["repos"][0]["items"][0]["name"]), (False, 1, "main"))

  def test_the_roots_setting_and_the_depth(self):
    self.clone("app")
    conf = self.write(".", "l.conf", "roots=%s\ndepth=3\n" % self.at)
    with mock.patch.dict(os.environ, LIDLESS_CONFIG=conf):
      self.assertEqual(self.run_cli("check")[0], 0)
      self.assertEqual(self.run_cli("check", "--depth", "0")[0], 2)


class Rest(Case):
  def test_help_version_and_doctor(self):
    self.assertIn("usage: lidless", self.run_cli("--help")[1])
    self.assertEqual(self.run_cli("--version")[1], "lidless %s\n" % lidless.__version__)
    code, out, _ = self.run_cli("doctor")
    self.assertEqual(code, 0)
    self.assertRegex(out, r"(?m)^git +ok")

  def test_doctor_says_whether_tickets_link(self):
    for text, line in (("", r"jira +off +tickets are no links, add jira_url=https://<your-site>\.atlassian\.net to .*l\.conf"),
                       ("jira_url=https://j.example/\n", r"jira +ok +https://j\.example/browse"),
                       ("jira_url=j.example\n", r"jira +warn +jira_url is no web address: j\.example")):
      with mock.patch.dict(os.environ, LIDLESS_CONFIG=self.write(".", "l.conf", text)):
        code, out, _ = self.run_cli("doctor")
      self.assertEqual(code, 0)
      self.assertRegex(out, "(?m)^%s$" % line)

  def test_doctor_says_whether_lazygit_is_found(self):
    for command, line in (("/bin/sh", r"lazygit +ok +ctrl-g opens it"),
                          ("/nowhere/lazygit", r"lazygit +warn +LIDLESS_LAZYGIT is no command: /nowhere/lazygit"),
                          ("", r"lazygit +off +install lazygit to open it with ctrl-g: https://github\.com/jesseduffield/lazygit")):
      with mock.patch.dict(os.environ, LIDLESS_LAZYGIT=command), mock.patch("lidless.app.shutil.which", lambda c, w=shutil.which: w(c) if c != "lazygit" else None):
        code, out, _ = self.run_cli("doctor")
      self.assertEqual(code, 0)
      self.assertRegex(out, "(?m)^%s$" % line)

  def test_doctor_names_what_is_wrong(self):
    conf = self.write(".", "l.conf", "roots=/nowhere\npalette=/nope\ncolour=1\n")
    with mock.patch.dict(os.environ, LIDLESS_CONFIG=conf):
      out = self.run_cli("doctor")[1]
    for text in ("no such folder: /nowhere", "cannot read /nope", "colour"):
      self.assertIn(text, out)

  def test_doctor_points_a_catppuccin_palette_to_huemax(self):
    pal = self.write(".", "p.env", "base=#1e1e2e\ntext=#cdd6f4\nmauve=#cba6f7\n")
    conf = self.write(".", "l.conf", "roots=%s\npalette=%s\n" % (self.at, pal))
    with mock.patch.dict(os.environ, LIDLESS_CONFIG=conf):
      code, out, _ = self.run_cli("doctor")
    self.assertEqual(code, 0)
    self.assertRegex(out, r"(?m)^palette +warn +not used: .*p\.env has Catppuccin's colour names, which huemax reads: https://")

  def test_doctor_lists_palette_names_it_does_not_know(self):
    pal = self.write(".", "p.env", "red=#010203\npink=#010203\ntext=#010203\nnord8=#010203\n")
    conf = self.write(".", "l.conf", "roots=%s\npalette=%s\n" % (self.at, pal))
    with mock.patch.dict(os.environ, LIDLESS_CONFIG=conf):
      code, out, _ = self.run_cli("doctor")
    self.assertEqual(code, 0)
    self.assertRegex(out, r"(?m)^palette +warn +unknown in .*p\.env: text, nord8$")

  def test_pyproject_reads_the_one_version(self):
    with open(os.path.join(TOP, "pyproject.toml"), encoding="utf-8") as f:
      text = f.read()
    self.assertNotRegex(text, r'(?m)^version\s*=\s*"')
    self.assertIn('version = { attr = "lidless.__version__" }', text)

  def test_nothing_is_written_to_a_repo(self):
    self.clone("app")
    self.write("app", "new")

    def snapshot():
      return {p: os.lstat(p).st_mtime_ns for d, dirs, files in os.walk(self.at) for p in [os.path.join(d, n) for n in dirs + files]}
    os.utime(os.path.join(self.at, "app", "a"))  # makes git want to refresh its index
    before = snapshot()
    for args in (["ls", self.at], ["check", self.at], ["ls", "--json", self.at]):
      self.run_cli(*args)
    self.assertEqual(snapshot(), before)


if __name__ == "__main__":
  unittest.main()
