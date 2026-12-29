"""clean.py: what goes comes back, also when something breaks half way. What must stay is in `test_clean`."""
import json
import os
import random
import resource
import shutil
import signal
import subprocess
import time
import unittest
from unittest import mock

from lidless import clean, github, glyphs, landed, repos

from .clone import Case, Clone, TreeCase


class Branches(Case):
  def test_there_and_back(self):
    c = self.c
    refs, config, held, tip, draft = c.refs(), c.config(), c.held(), c.rev("topic"), c.rev("topic@{1}")
    c.g("pack-refs", "--all")
    got = self.goes()
    self.assertNotIn("refs/heads/topic", c.refs())
    self.assertEqual(c.config(), [])
    entry, = clean.trash(c.d)
    self.assertEqual((entry["kind"], entry["name"], entry["oid"]), ("branch", "topic", tip))
    self.assertRegex(entry["refs"][0][0], r"^refs/lidless/trash/\d{8}-\d{6}/branch/topic$")
    self.assertEqual(entry["refs"][1:], [["refs/lidless/trash/%s/reflog/%s" % (entry["folder"], draft), draft]])
    self.assertLess(entry["age"], 60)
    self.assertLessEqual(held | {draft}, c.held())
    self.undo(got)
    self.assertEqual(c.refs("refs/heads", "refs/remotes", "refs/stash"), refs)
    self.assertEqual(c.config(), config)

  def test_restore(self):
    c = self.c
    refs, config = c.refs(), c.config()
    self.goes()
    entry, = clean.trash(c.d)
    self.assertEqual(clean.restore(c.d, entry), {"item": entry, "done": True, "why": "", "undo": ""})
    self.assertEqual((c.refs("refs/heads", "refs/remotes", "refs/stash"), c.config()), (refs, config))
    c.g("update-ref", "refs/heads/topic", "main")
    got = clean.restore(c.d, entry)
    self.assertEqual((got["done"], got["why"]), (False, "there is a branch topic again"))
    self.assertEqual(c.rev("topic"), c.rev("main"))
    self.assertEqual(len(clean.trash(c.d)), 1)

  def test_what_was_put_back_may_go_again(self):
    """main was moved up to it, so that only its reflog told of the work on it, and that went with the branch."""
    ways = {"restore": lambda c, got, e: clean.restore(c.d, e), "undo": lambda c, got, e: self.undo(got),
            "by hand": lambda c, got, e: c.g("branch", "quick", e["refs"][0][0])}
    for way, back in ways.items():
      with self.subTest(way):
        c = self.c = self.copy("q" + way[:2])
        c.g("checkout", "-qb", "quick", "main")
        tip = c.commit(15)
        c.g("checkout", "-q", "main")
        c.g("merge", "-q", "--ff-only", "quick")
        c.commit(16)
        c.fetch("main")
        for _ in range(2):
          back(c, self.goes(c.branch("quick")), clean.trash(c.d)[0])
          self.assertEqual(c.rev("quick"), tip)
          offered = clean.candidates([repos.scan(repos.Found(c.d))])
          self.assertEqual([i["why"] for i in offered if i["name"] == "quick"], ["merged into origin/main"])
        # one of that name that was made anew, and a copy, are not what was put back
        self.goes(c.branch("quick"))
        c.g("branch", "quick", tip)
        self.stays("may be new", c.branch("quick"))
        c.g("branch", "-D", "quick")
        back(c, {"undo": clean._undo(clean._open(c.d), "", "quick", tip)}, clean.trash(c.d)[0])
        c.g("branch", "-c", "quick", "copy")
        self.stays("may be new", c.branch("copy"))
        c.g("branch", "other", clean.trash(c.d)[0]["refs"][0][0])
        self.stays("may be new", c.branch("other"))
        c.g("update-ref", "refs/lidless/trash/20270101-000000/branch/fix/last", tip)
        c.g("branch", "last", "refs/lidless/trash/20270101-000000/branch/fix/last")
        self.stays("may be new", c.branch("last"))
        c.g("update-ref", "-m", "lidless is a word too", "refs/heads/worded", tip)
        self.stays("may be new", c.branch("worded"))

  def test_settings_that_are_there_stay(self):
    new = ["branch.topic.description=a plan for the next one"]
    for back in ("restore", "undo"):
      with self.subTest(back):
        c = self.c = self.copy("t" + back)
        got = self.goes()
        self.assertEqual(c.config(), [])
        c.g("config", "branch.topic.description", "a plan for the next one")
        if back == "undo":
          self.undo(got)
        else:
          entry = clean.trash(c.d)[0]
          got = clean.restore(c.d, entry)
          self.assertTrue(got["done"])
          self.assertIn("settings that are in the config now stay", got["why"])
          self.assertIn(entry["folder"] + ".json", got["why"])
        self.assertEqual(c.config(), new)
        self.assertEqual(c.rev("topic"), got["item"]["oid"])

  def test_the_settings_of_a_name_like_it_are_no_others(self):
    c, names = self.c, ("x.y", "x.y.z", "X.y")
    for name in names:  # on some disks X.y is the file of x.y
      c.g("config", "branch.%s.merge" % name, name)
    for name, other in (("x.y", "x.y.z"), ("a(b)+", "abb")):
      c.g("update-ref", "refs/heads/" + name, "topic")
      c.g("config", "branch.%s.merge" % name, name)
      c.g("config", "branch.%s.merge" % other, other)
      config = c.config()
      got = self.goes(c.branch(name))
      self.assertNotEqual(c.config(), config)
      self.undo(got)
      self.assertEqual(c.config(), config)
      c.g("update-ref", "-d", "refs/heads/" + name)
      self.undo(got)  # and its own ones are seen, whatever is in the name
      self.assertEqual(c.config(), config)

  def test_settings_that_are_there_already_are_no_others(self):
    c, config = self.c, self.c.config()
    self.goes()
    entry, = clean.trash(c.d)
    self.assertEqual(clean.restore(c.d, entry)["why"], "")
    c.g("update-ref", "-d", "refs/heads/topic")
    self.assertEqual(clean.restore(c.d, entry)["why"], "")
    self.assertEqual(c.config(), config)

  def test_settings_changed_during_the_removal(self):
    for back in ("restore", "undo"):
      with self.subTest(back):
        c = self.c = self.copy("s" + back)
        with self.during("_transact", lambda: c.g("config", "branch.topic.description", "new")):
          got, = self.remove(c.branch("topic"))
        self.assertTrue(got["done"])
        self.assertIn("its settings stay", got["why"])
        self.assertNotIn("config", got["undo"])
        config = c.config()
        self.assertIn("branch.topic.description=new", config)
        self.undo(got) if back == "undo" else clean.restore(c.d, clean.trash(c.d)[0])
        self.assertEqual(c.config(), config)

  def test_the_branch_is_made_again(self):
    c = self.c

    def act():
      c.g("branch", "topic", "main")
      c.g("config", "branch.topic.description", "of the new one")
    for step in ("_unset", "_act"):  # before the last look at the settings, and after it
      c = self.c = self.copy("a" + step)
      with self.subTest(step), self.during(step, act):
        got, = self.remove(c.branch("topic"))
        self.assertTrue(got["done"])
        self.assertIn("branch.topic.description=of the new one", c.config())
        self.assertIn("its settings stay", got["why"])
    c = self.c = self.copy("same")  # and with the settings as they were, which are its own by now
    config = c.config()
    with self.during("_unset", lambda: c.g("branch", "--no-track", "topic", "main")):
      got, = self.remove(c.branch("topic"))
    self.assertIn("its settings stay", got["why"])
    self.assertEqual(c.config(), config)
    c.g("config", "core.editor", "vi")  # git may write there as ever: no lock is left

  def test_a_file_that_is_a_link(self):
    """The config stays one, with its mode and what else it holds."""
    c, real = self.c, os.path.join(self.top, "config")
    path = os.path.join(c.d, ".git", "config")
    os.rename(path, real)
    os.symlink(real, path)
    os.chmod(real, 0o640)
    c.g("config", "core.editor", "vi")
    self.goes()
    self.assertTrue(os.path.islink(path))
    self.assertEqual((os.stat(path).st_mode & 0o777, c.g("config", "core.editor"), c.config()), (0o640, "vi", []))

  def test_not_known_is_not_done(self):
    """git says no, and then the repo cannot be read."""
    c, item = self.c, self.c.branch("topic")
    with self.during("_transact", lambda: os.rename(c.d, c.d + "-away")):
      got, = self.remove(item)
    os.rename(c.d + "-away", c.d)
    self.assertEqual((got["done"], got["undo"]), (False, ""))
    self.assertIn("not known", got["why"])
    self.assertIn("refs/heads/topic", c.refs())

  def test_the_file_of_another_entry(self):
    c = self.c
    self.goes()
    entry, = clean.trash(c.d)
    path = os.path.join(c.d, ".git", "lidless", "trash", entry["folder"] + ".json")
    with open(path) as f:
      note = json.load(f)
    with open(path, "w") as f:
      json.dump(dict(note, name="other"), f)
    self.assertIn("settings cannot be read", clean.restore(c.d, entry)["why"])
    self.assertEqual(c.config(), [])

  def test_a_commit_that_a_detached_worktree_stands_on(self):
    """It holds it for now, and may move on."""
    draft = self.c.rev("topic@{1}")
    self.tree("w", "--detach", draft)
    self.goes()
    self.assertEqual([oid for _, oid in clean.trash(self.c.d)[0]["refs"][1:]], [draft])

  def test_a_hook_that_leaves_something_running(self):
    self.c.hook("[ $1 = prepared ] || exit 0\nsleep 20 &\necho $! >'%s/pid'\necho no\nexit 1\n" % self.top)
    at = time.time()
    got = self.remove(self.c.branch("topic"))[0]
    took = time.time() - at
    with open(os.path.join(self.top, "pid")) as f:
      os.kill(int(f.read()), signal.SIGTERM)
    self.assertFalse(got["done"])
    self.assertIn("no", got["why"].split("; "))
    self.assertLess(took, 15)

  def test_something_left_running_that_talks_for_ever(self):
    at = time.time()
    code, said = clean._act(self.c.d, "-c", "alias.x=!echo first; yes &", "x")  # it ends once nobody listens
    self.assertEqual((code, said[:5]), (0, "first"))
    self.assertLess(time.time() - at, 15)

  def test_what_a_killed_one_left_of_the_config(self):
    """A copy may hold a password. One in use a moment ago stays, as another lidless may be at work."""
    home = os.path.join(self.c.d, ".git", "lidless")
    for name in ("config-old", "config-new"):
      os.makedirs(os.path.join(home, name))
      with open(os.path.join(home, name, "config"), "w"):
        pass
    os.utime(os.path.join(home, "config-old"), (time.time() - 4000,) * 2)
    self.goes()
    self.assertEqual(sorted(os.listdir(home)), ["config-new", "trash"])

  def test_a_stash_that_goes_before_its_backup(self):
    c, real = self.c, clean._stashes
    with mock.patch.object(clean, "_stashes", side_effect=[real(clean._open(c.d))] * 2 + [[]] * 9):
      got, = self.remove(c.stash(1))
    self.assertEqual((got["done"], got["why"]), (False, "it is gone already"))

  def test_the_config_is_held_for_a_moment_only(self):
    """Of git, only the question for one ref runs under the lock: another one that writes there fails."""
    c, lock, real, held = self.c, os.path.join(self.c.d, ".git", "config.lock"), subprocess.run, []

    def run(args, *more, **k):
      if os.path.exists(lock):
        held.append([a for a in args if a in ("for-each-ref", "config", "remote", "symbolic-ref")])
      return real(args, *more, **k)
    with mock.patch.object(repos.subprocess, "run", run):
      self.goes()
    self.assertEqual(held, [["for-each-ref"]])

  def test_made_again_with_the_very_settings(self):
    """Under the lock on the config, or a new branch loses its upstream."""
    c, real = self.c, clean._swap
    config = c.config()

    def swap(*args):
      c.g("branch", "--no-track", "topic", "main")
      return real(*args)
    with mock.patch.object(clean, "_swap", swap):
      got, = self.remove(c.branch("topic"))
    self.assertTrue(got["done"])
    self.assertIn("its settings stay", got["why"])
    self.assertEqual(c.config(), config)

  def test_git_runs_in_a_session_of_its_own(self):
    self.c.hook("echo group $(ps -o pgid= -p $PPID)\nexit 1\n")
    got, = self.remove(self.c.branch("topic"))
    self.assertRegex(got["why"], r"group \d+")
    self.assertNotIn("group %d;" % os.getpgrp(), got["why"] + ";")

  def test_restore_without_its_file(self):
    c = self.c
    self.goes()
    entry, = clean.trash(c.d)
    with open(os.path.join(c.d, ".git", "lidless", "trash", entry["folder"] + ".json"), "w") as f:
      f.write("{")
    got = clean.restore(c.d, entry)
    self.assertTrue(got["done"])
    self.assertIn("settings cannot be read", got["why"])
    self.assertEqual(c.rev("topic"), entry["oid"])

  def test_odd_names(self):
    c, tip = self.c, self.c.rev("topic")
    names = ["it's", 'a"b"', "$(touch${IFS}x)", "a&b;c|d", "x.y", "x.y.z", "ü/ñ", "#1", "a=b", "100%", "-dash", "feature/x", "`id`", "refs/heads/x", "a,b(c)!"]
    for name in names:
      c.g("update-ref", "refs/heads/" + name, tip)
      c.g("config", "branch.%s.merge" % name, "refs/heads/" + name)
    refs, config = c.refs(), c.config()
    got = self.remove(*map(c.branch, names))
    self.assertEqual([(i["done"], i["why"]) for i in got], [(True, "")] * len(names))
    self.assertEqual(c.refs("refs/heads"), {"refs/heads/main": c.rev("main"), "refs/heads/topic": tip})
    self.assertEqual([k for k in c.config() if not k.startswith(("branch.topic.", "and two"))], [])
    entries = clean.trash(c.d)
    self.assertEqual(sorted(e["name"] for e in entries), sorted(names))  # also: all within one second or two
    self.assertEqual(len({e["folder"] for e in entries}), len(names))
    for i in got[::2]:
      self.undo(i)
    for e in entries:
      if e["name"] in names[1::2]:
        self.assertEqual(clean.restore(c.d, e)["why"], "")
    self.assertEqual((c.refs("refs/heads", "refs/remotes", "refs/stash"), c.config()), (refs, config))
    self.assertEqual(sorted(os.listdir(self.top)), ["app"])

  def test_the_trash_is_taken_already(self):
    c, now, tip = self.c, time.time(), self.c.rev("topic")
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now))
    c.g("update-ref", "refs/lidless/trash/%s/branch/topic/below" % stamp, "main")
    c.g("update-ref", "refs/lidless/trash/%s-2/branch/topic" % stamp, "main")
    os.makedirs(os.path.join(c.d, ".git", "lidless", "trash"))
    open(os.path.join(c.d, ".git", "lidless", "trash", stamp + "-3.json"), "w").close()
    got, = clean.remove(c.d, [c.branch("topic")], now)
    self.assertTrue(got["done"])
    self.assertEqual(c.rev("refs/lidless/trash/%s-4/branch/topic" % stamp), tip)
    self.assertEqual(c.rev("refs/lidless/trash/%s-2/branch/topic" % stamp), c.rev("main"))

  def test_without_a_reflog(self):
    shutil.rmtree(os.path.join(self.c.d, ".git", "logs"))
    self.goes()
    self.assertEqual(len(clean.trash(self.c.d)[0]["refs"]), 1)

  def test_only_your_reflog_is_kept(self):
    c = self.c
    c.g("checkout", "-q", "topic")
    tip = c.rev("HEAD")
    c.commit(30, "theirs", "--author", "Other <other@example.invalid>")
    c.g("reset", "-q", "--hard", tip)
    mine = c.commit(31, "mine")
    c.g("commit", "-q", "--allow-empty", "-m", "on top")
    top = c.rev("HEAD")
    c.g("reset", "-q", "--hard", tip)
    c.g("checkout", "-q", "main")
    draft = next(line.split()[1] for line in clean._text(os.path.join(c.d, ".git/logs/refs/heads/topic")).splitlines() if "draft" in line)
    self.goes()
    self.assertEqual({oid for _, oid in clean.trash(c.d)[0]["refs"]}, {tip, top, draft})
    self.assertIn(mine, c.held())

  def test_an_older_backup_does_not_count_as_a_holder(self):
    c, draft = self.c, self.c.rev("topic@{1}")
    c.g("update-ref", "refs/lidless/trash/20200101-000000/branch/old", draft)
    self.goes()
    self.assertIn([draft], [[oid for _, oid in e["refs"][1:]] for e in clean.trash(c.d)])

  def test_a_bare_clone_and_a_linked_worktree(self):
    c = self.bare()
    for path in (c, Clone(os.path.join(c.d, "base"))):
      refs = c.refs("refs/heads")
      got = self.goes(c=path)
      self.assertNotIn("refs/heads/topic", c.refs())
      self.undo(got)
      self.assertEqual(c.refs("refs/heads"), refs)
    self.assertEqual(os.listdir(os.path.join(c.d, ".git", "lidless")), ["trash"])

  def test_a_hook_may_say_no(self):
    self.c.hook("[ $1 != prepared ] || { echo not on my watch; exit 1; }\n")
    before = self.c.refs()
    got = self.remove(self.c.branch("topic"), self.c.stash(1))
    for i in got:
      self.assertFalse(i["done"])
      self.assertIn("not on my watch", i["why"])
    self.assertEqual(self.c.refs(), before)
    self.assertEqual(os.listdir(os.path.join(self.c.d, ".git", "lidless", "trash")), [])

  def test_the_settings_cannot_go(self):
    open(os.path.join(self.c.d, ".git", "config.lock"), "w").close()
    got, = self.remove(self.c.branch("topic"))
    self.assertTrue(got["done"])
    self.assertIn("its settings stay", got["why"])
    os.remove(os.path.join(self.c.d, ".git", "config.lock"))
    config = self.c.config()
    self.undo(got)
    self.assertEqual(self.c.config(), config)

  def test_several_at_once_go_one_by_one(self):
    self.c.g("branch", "fresh", "main")
    got = self.remove(self.c.branch("fresh"), self.c.stash(1), self.c.branch("topic"), self.c.branch("topic"))
    self.assertEqual([i["done"] for i in got], [False, True, True, False])


class Stashes(Case):
  def test_there_and_back(self):
    c, before = self.c, self.c.stashes()
    got = self.goes(c.stash(1))
    self.assertEqual(c.stashes(), before[:1])
    self.assertLessEqual({before[1]}, c.held())
    self.undo(got)
    self.assertEqual(c.stashes(), before[::-1])
    self.assertIn("stash@{0}: On main: landed", c.g("stash", "list"))
    entry, = clean.trash(c.d)
    self.assertEqual((entry["kind"], entry["name"]), ("stash", before[1]))
    self.assertIn("in the list", clean.restore(c.d, entry)["why"])
    c.g("stash", "drop", "-q")
    self.assertTrue(clean.restore(c.d, entry)["done"])
    self.assertIn("stash@{0}: On main: landed", c.g("stash", "list"))

  def more(self, c=None):
    """Two more that have landed, above and below one another, and the very last one."""
    c = c or self.c
    keep, done = c.stashes()
    c.g("stash", "store", "-m", "again", done)
    c.g("checkout", "-q", "main~2")
    c.edit(20)
    c.g("stash", "push", "-qm", "third")
    c.g("checkout", "-q", "main")
    return c.stashes()

  def test_several(self):
    c, before = self.c, self.more()
    self.assertEqual(before[1], before[3])  # one commit twice in the list
    got = self.remove(c.stash(0), c.stash(1), c.stash(3))
    self.assertEqual([i["why"] for i in got], ["", "", ""])
    self.assertEqual(c.stashes(), [before[2]])
    self.undo(got[0])
    self.undo(got[1])
    self.assertEqual(set(c.stashes()), set(before))

  def test_the_message_is_in_the_file(self):
    c = self.c
    c.g("stash", "store", "-m", "other words", c.stashes()[1])
    c.g("stash", "drop", "-q", "stash@{2}")
    self.goes(c.stash(0))
    self.assertTrue(clean.restore(c.d, clean.trash(c.d)[0])["done"])
    self.assertIn("stash@{0}: other words", c.g("stash", "list"))

  def test_one_commit_with_two_messages(self):
    """The one that was asked for goes, and it comes back."""
    for n, left in ((0, "stash@{1}: On main: landed"), (2, "stash@{0}: newer words")):
      with self.subTest(n):
        c = self.copy("m%d" % n)
        c.g("stash", "store", "-m", "newer words", c.stashes()[1])
        words = lambda: {line.partition(": ")[2] for line in c.g("stash", "list").split("\n")}
        before = words()
        got, = self.remove(dict(c.stash(n), name="stash@{%d}" % n), c=c)
        self.assertEqual((got["done"], got["why"]), (True, ""))
        self.assertIn(left, c.g("stash", "list"))
        self.assertEqual(len(c.stashes()), 2)
        entry, = clean.trash(c.d)
        with open(os.path.join(c.d, ".git", "lidless", "trash", entry["folder"] + ".json")) as f:
          self.assertEqual({json.load(f)["message"]}, before - words())
        self.undo(got)
        if not n:  # git writes nothing when the same commit is on top already
          self.assertEqual(words(), before)

  def test_the_entry_with_the_message_goes(self):
    """One commit twice, and another session's stash that moved the numbers."""
    c = self.c
    c.g("stash", "store", "-m", "newer words", c.stashes()[1])
    r = repos.scan(repos.Found(c.d))
    proofs = landed.look(r)
    github.apply(r, None, github.recount(r, None, proofs), proofs)
    item = next(i for i in clean.candidates([r]) if i["name"] == "stash@{0}")
    self.assertEqual(item["message"], "newer words")
    c.edit(50)
    c.g("stash", "push", "-qm", "another one")
    self.goes(item)
    self.assertEqual([line.partition(": ")[2] for line in c.g("stash", "list").split("\n")], ["On main: another one", "On main: keep", "On main: landed"])
    self.stays("has this message", item)
    self.assertEqual(len(clean.trash(c.d)), 1)

  def test_the_backup_of_one_that_stayed(self):
    c = self.c
    lock = os.path.join(c.d, ".git", "refs", "stash.lock")
    for n in (1, 0):  # several in the list, and the last one
      item = c.stash(n)
      open(lock, "w").close()
      got, = self.remove(item)
      os.remove(lock)
      self.assertFalse(got["done"])
      self.assertIn(item["oid"], c.stashes())
      self.assertEqual((clean.trash(c.d), os.listdir(os.path.join(c.d, ".git", "lidless", "trash"))), ([], []), got["why"])
      c.g("stash", "drop", "-q", "stash@{0}")

  def test_the_backup_stays_in_doubt(self):
    c, item = self.c, self.c.stash(1)
    with mock.patch.object(clean, "_drop", side_effect=lambda r, *a: (c.g("stash", "drop", "-q", "stash@{1}"), ("odd", ""))[1]):
      self.assertFalse(self.remove(item)[0]["done"])
    self.assertEqual([e["oid"] for e in clean.trash(c.d)], [item["oid"]])

  def test_the_backup_comes_again_when_the_stash_goes_meanwhile(self):
    c, item, real, looks = self.c, self.c.stash(1), clean._stashes, []

    def stashes(r):
      out = real(r)
      if looks:
        looks.pop()
        c.g("stash", "drop", "-q", "stash@{1}")
      return out
    with mock.patch.object(clean, "_drop", side_effect=lambda *a: (looks.append(1), ("odd", ""))[1]), mock.patch.object(clean, "_stashes", stashes):
      self.assertFalse(self.remove(item)[0]["done"])
    self.assertNotIn(item["oid"], c.stashes())
    entry, = clean.trash(c.d)
    self.assertEqual((entry["oid"], entry["message"]), (item["oid"], "On main: landed"))

  def test_a_command_with_what_a_line_cannot_show(self):
    """It is printed on one line without such characters, and has to do the same."""
    words = ("config", "a\u202eb", "it's\n\\ \"mine\"\x1b[0m", "\udcff", "\u200b1", "plain", "",
             "ends\n", "ends twice\n\n", "\n", "_\n_\n", "100% %s %d\n", "a\\nb\\\t", "!x !! \x07", "$HOME `id` $(id)\x07",
             "-n\x07", "--\n", "\x011", "5\" wide\n!!", "=ls", "=nosuch", "=\x07", "\u00e9\u200d9", ") # ' ( \"\x07", "a  b\tc\r")
    line = clean._shell(words, words[::-1], before="LC_ALL=C ")
    self.assertEqual(glyphs.clean(line), line)
    for w in words:
      if glyphs.clean(w) != w:  # inside double quotes an interactive shell still looks for these
        self.assertNotIn("!", clean._word(w))
        self.assertNotIn('"', clean._word(w)[1:-1])  # an odd one turns that on for the rest of the line
    want = b"".join(os.fsencode(w) + b"\0" for w in words + words[::-1])
    for shell in ("sh", "/bin/dash", "bash", "zsh"):
      with self.subTest(shell=shell):
        if not shutil.which(shell):
          self.skipTest("no %s here" % shell)
        p = subprocess.run([shell, "-c", "git() { printf '%s\\0' \"$@\"; }; " + line], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        self.assertEqual((p.stdout, p.stderr), (want, b""))

  def test_an_undo_keeps_a_setting_that_ends_in_a_new_line(self):
    """As git writes a description."""
    c = self.c
    c.g("config", "branch.topic.description", "what it is\n100% done!\n")
    whole = lambda: c.g("config", "--local", "-z", "--get", "branch.topic.description")
    before, said = c.config(), whole()
    got = self.goes()
    self.assertEqual(c.config(), [])
    self.undo(got)
    self.assertEqual((c.config(), whole()), (before, said))

  def test_the_note_of_an_undo_is_printed_as_it_is(self):
    """And git is asked for the settings byte by byte, whatever the language of the shell."""
    r = {"path": "/x", "common": "/a\\nb\\c\x07d"}
    line = clean._undo(r, "20270115-080000", "topic", "0" * 40, [("remote", "origin")])
    self.assertEqual(glyphs.clean(line), line)
    for shell in filter(shutil.which, ("sh", "/bin/dash", "bash", "zsh")):
      p = subprocess.run([shell, "-c", "git() { [ \"$3\" != config ] || printf %s \"$LC_ALL\" >&2; }; " + line], env=dict(os.environ, LC_ALL="C.UTF-8"),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
      self.assertTrue(p.stdout.endswith(os.fsencode(clean._note(r, "20270115-080000")) + b"\n"), (shell, p.stdout))
      self.assertEqual(p.stderr, b"C", shell)

  def test_not_known_is_not_done(self):
    c, before, real = self.c, self.c.stashes(), clean._act

    def act(*args):
      out = real(*args)
      os.rename(c.d, c.d + "-away")
      return out
    with mock.patch.object(clean, "_act", act):
      got, = self.remove(c.stash(1))
    os.rename(c.d + "-away", c.d)
    self.assertFalse(got["done"])
    self.assertIn("not known", got["why"])
    self.assertIn(before[1], c.held())

  def test_the_last_one(self):
    c = self.c
    c.g("stash", "drop", "-q")
    item = c.stash(0)
    got = self.goes(item)
    self.assertEqual(c.stashes(), [])
    self.assertNotIn("refs/stash", c.refs())
    self.undo(got)
    self.assertEqual(c.stashes(), [item["oid"]])

  def test_a_bare_clone(self):
    c = self.bare()
    before = c.stashes()
    self.undo(self.goes(c.stash(1), c))
    self.assertEqual(set(c.stashes()), set(before))
    c.g("worktree", "remove", "base")
    c.g("symbolic-ref", "HEAD", "refs/heads/main")
    n = c.stashes().index(before[1])
    self.stays("wants a checkout", c.stash(n), c)
    c.g("reflog", "delete", "--updateref", "--rewrite", "refs/stash@{%d}" % (1 - n))
    self.undo(self.goes(c.stash(0), c))
    self.assertEqual(c.stashes(), [before[1]])

  def test_one_on_a_commit_that_only_it_holds(self):
    c = self.c
    c.g("checkout", "-q", "--detach", "main~2")
    c.commit(33, "only here")
    c.edit(20)
    c.g("stash", "push", "-qm", "on top")
    c.g("checkout", "-q", "main")
    self.stays("nothing shows", c.stash(0))


class Broken(Case):
  """Whatever stops half way, the commits are held by a branch, a stash or the trash."""

  @unittest.skipIf(os.geteuid() == 0, "root may write anywhere")
  def test_a_folder_that_is_read_only(self):
    c, before = self.c, self.c.refs()
    for name in ("", "refs", "refs/heads"):
      with self.subTest(name):
        path = os.path.join(c.d, ".git", name)
        os.chmod(path, 0o500)
        try:
          got = self.remove(c.branch("topic"), c.stash(1))
        finally:
          os.chmod(path, 0o700)
        self.assertFalse(got[0]["done"])
        self.assertTrue(got[0]["why"])
        self.assertEqual(c.refs("refs/heads"), {k: v for k, v in before.items() if "heads" in k})
        self.assertIn(before["refs/stash"], c.stashes())
        for i in got[1:]:
          self.assertIn(i["item"]["oid"], c.held())

  def test_a_full_disk(self):
    limits = resource.getrlimit(resource.RLIMIT_FSIZE)
    c, before, real = self.c, self.c.refs(), clean._transact

    def full(fn):
      def run(*args, **k):
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, limits[1]))  # no file may grow
        try:
          return fn(*args, **k)
        finally:
          resource.setrlimit(resource.RLIMIT_FSIZE, limits)
      return run
    with mock.patch.object(clean, "_claim", full(clean._claim)):
      got, = self.remove(c.branch("topic"))
    self.assertIn("no backup", got["why"])
    with mock.patch.object(clean, "_transact", full(real)):
      got, = self.remove(c.branch("topic"))
    self.assertFalse(got["done"])
    self.assertEqual(c.refs(), before)

  def test_git_is_killed(self):
    """By a hook, in each state of each transaction: those of the last stash, or that of the branch."""
    for kind in ("stash", "branch"):
      for state in ("prepared", "committed"):
        for nth in (1, 2) if kind == "stash" else (1,):
          with self.subTest(kind, state=state, nth=nth):
            c = self.copy("%s-%s-%d" % (kind, state, nth))
            held, draft = c.held(), c.rev("topic@{1}")
            c.g("stash", "drop", "-q")
            c.g("pack-refs", "--all")
            c.hook("[ $1 = %s ] || exit 0\necho >> '%s/n'\n[ $(wc -l < '%s/n') -ne %d ] || kill -9 $PPID\n" % (state, c.d, c.d, nth))
            item = c.stash(0) if kind == "stash" else c.branch("topic")
            got, = self.remove(item, c=c)
            os.remove(os.path.join(c.d, ".git", "hooks", "reference-transaction"))
            self.assertLessEqual(held - self.dropped(held, c), c.held())
            self.assertIn(item["oid"], c.held())
            there = item["oid"] in c.stashes() if kind == "stash" else "refs/heads/topic" in c.refs()
            self.assertEqual((there, bool(got["undo"])), (not got["done"], got["done"]), got)
            if kind == "branch":
              self.assertEqual(there, state == "prepared")
              self.assertIn("killed", got["why"])
              self.assertEqual(len(clean.trash(c.d)), not there)
              if not there:
                self.assertIn(draft, c.held())

  def dropped(self, held, c):
    """The stash the test itself has dropped."""
    return held - set(c.g("rev-list", "--reflog", "--all").split())

  def test_lidless_is_killed(self):
    """Before every step that writes or looks again, until one run comes to its end."""
    for n in range(1, 40):
      c = self.copy("k%d" % n)
      held, draft = c.held(), c.rev("topic@{1}")
      items = [c.branch("topic"), c.stash(1)]
      pid = os.fork()
      if not pid:
        self.die(n, c, items)
      _, status = os.waitpid(pid, 0)
      self.assertLessEqual(held, c.held(), n)
      if "refs/heads/topic" not in c.refs():
        self.assertIn(draft, c.held())
      if not os.WIFSIGNALED(status):
        break
      for e in clean.trash(c.d):  # and what was half done can be taken back
        clean.restore(c.d, e)
      self.wait(c)
      self.assertEqual((c.rev("topic"), set(c.stashes())), (items[0]["oid"], set(self.c.stashes())))
      shutil.rmtree(c.d)
    self.assertEqual(os.WEXITSTATUS(status), 0)
    self.assertGreater(n, 8)

  def wait(self, c):
    """For a git that was left alone to undo what it had not finished."""
    end = time.time() + 10
    while time.time() < end and any(f.endswith(".lock") for _, _, files in os.walk(os.path.join(c.d, ".git")) for f in files):
      time.sleep(0.01)

  def die(self, n, c, items):
    calls = []

    def deadly(real):
      def run(*args, **k):
        calls.append(1)
        if len(calls) == n:
          os.kill(os.getpid(), signal.SIGKILL)
        return real(*args, **k)
      return run
    try:
      for name in ("_start", "_held", "_claim", "_unset", "_drop", "_stashes"):
        setattr(clean, name, deadly(getattr(clean, name)))
      done = all(i["done"] for i in clean.remove(c.d, items, time.time()))
      os._exit(0 if done else 3)
    except BaseException:
      os._exit(4)


class Everything(Case):
  seeds = range(3)

  def build(self, rnd, c):
    """Branches off old commits of main, some landed one way or another, with worktrees and stashes in between."""
    lines, pulls = list(range(0, 240, 6)), {}
    rnd.shuffle(lines)
    c.g("stash", "clear")
    c.g("branch", "-qD", "topic")
    for n in range(rnd.randint(4, 6)):
      name = rnd.choice(("feature/%d", "it's-%d", "x.%d")) % n
      c.g("checkout", "-qb", name, "main~%d" % rnd.randint(0, 2))
      mine = [lines.pop() for _ in range(rnd.randint(1, 3))]
      for i in mine:
        c.commit(i, "by %d" % n)
      if rnd.random() < 0.4:
        c.commit(mine[-1], "again by %d" % n, "--amend")
      c.g("config", "branch.%s.remote" % name, "origin")
      c.g("checkout", "-q", "main")
      how = rnd.choice(("squash", "merge", "pick", "github", "half", "none"))
      if how == "squash":
        c.g("merge", "-q", "--squash", name)
        c.g("commit", "-qm", "squashed")
      elif how == "merge":
        c.g("merge", "-q", "--no-ff", "-m", "merged", name)
      elif how == "pick":
        c.g("cherry-pick", *c.g("rev-list", "--reverse", "main.." + name).split())
      elif how == "half" and len(mine) > 1:
        c.g("cherry-pick", c.g("rev-list", "--reverse", "main.." + name).split()[0])
      elif how == "github":
        c.g("merge", "-q", "--squash", name)
        c.edit(lines.pop(), "in review")
        c.g("commit", "-qam", "squashed with more")
        pulls[name] = c.rev(name), c.rev("main")
      if rnd.random() < 0.3:
        c.g("worktree", "add", "-q", c.d + "-w%d" % n, name)
      if rnd.random() < 0.6:
        i = lines.pop()
        c.edit(i, "stashed")
        c.g("stash", "push", "-qm", "stash %d" % n)
        if rnd.random() < 0.6:
          c.commit(i, "stashed")
    c.fetch("main")
    return pulls

  def test_all_that_may_go_goes_and_comes_back(self):
    gone = 0
    for seed in self.seeds:
      with self.subTest(seed=seed):
        c, rnd = self.copy("r%d" % seed), random.Random(seed)
        pulls = self.build(rnd, c)
        data = None
        if pulls:
          for name, (oid, merge) in pulls.items():
            data = data or self.merged(c, name=name, merge=merge)
            data["branches"].setdefault(name, [dict(next(iter(data["branches"].values()))[0], oid=oid, merge=merge)])
          cache = github._load()
          next(iter(cache.values()))["data"] = data
          github._save(cache)
          c.fetch("main", url="https://github.com/acme/app")
        r = repos.scan(repos.Found(c.d))
        proofs = landed.look(r)
        github.apply(r, data, github.recount(r, data, proofs), proofs)
        items = clean.candidates([r])
        refs, stashes, config, held = c.refs(), c.stashes(), c.config(), c.held()
        every = set(c.g("rev-list", "--reflog", "--all", "--author=me@example.invalid").split())
        got = clean.remove(c.d, items, time.time())
        self.assertEqual([(i["item"]["name"], i["why"]) for i in got if i["why"]], [])
        self.assertLessEqual(held, c.held())
        self.assertLessEqual(every, set(c.g("rev-list", "--reflog", "--all").split()) | c.held())
        main = c.g("show", "origin/main:f").split("\n")
        for i in items:  # by another way than the proofs: its lines are on the remote
          tip = i["oid"]
          diff = c.g("diff", "-U0", c.g("merge-base", "origin/main", tip), tip)
          for line in (x[1:] for x in diff.split("\n") if x[:1] == "+" and x[:3] != "+++"):
            self.assertIn(line, main)
        self.assertEqual(c.g("status", "--porcelain"), "")
        for i in got[::-1]:
          self.undo(i)
        drop = lambda x: {k: v for k, v in x.items() if not k.startswith("refs/lidless/") and k != "refs/stash"}
        self.assertEqual((drop(c.refs()), sorted(c.stashes()), c.config()), (drop(refs), sorted(stashes), config))
        gone += len(items)
    self.assertGreater(gone, 2 * len(self.seeds))


class Trees(TreeCase):
  """A worktree that went comes back: with `restore`, or with the command pasted into a shell."""

  def gone(self, item, c=None):
    got, = clean.remove((c or self.c).d, [item], time.time())
    self.assertEqual((got["done"], got["why"]), (True, ""))
    self.assertFalse(os.path.exists(item["name"]))
    return got

  def entry(self, c=None, name=None):
    found = [e for e in clean.trash((c or self.c).d) if e["kind"] == "tree" and name in (None, e["path"])]
    return found[0]

  def there(self, t, item):
    self.assertEqual((self.item(t)["oid"], self.item(t)["branch"], t.g("status", "--porcelain")), (item["oid"], item["branch"], ""))

  def test_there_and_back(self):
    for c, t, item in self.layouts():
      self.gone(item, c)
      entry = self.entry(c)
      self.assertEqual((entry["path"], entry["branch"], entry["oid"], entry["message"]), (item["name"], item["branch"], item["oid"], ""))
      self.assertRegex(entry["refs"][0][0], r"^refs/lidless/trash/\d{8}-\d{6}/tree/wt\d\d$")
      got = clean.restore(c.d, entry)
      how = "it is on the branch topic" if item["branch"] else "it is detached"
      self.assertEqual(got, {"item": entry, "done": True, "why": how + "; ignored files do not come back", "undo": ""})
      self.there(t, item)
      self.assertEqual(len(clean.trash(c.d)), 1)

  def test_the_command(self):
    for c, t, item in self.layouts():
      self.undo(self.gone(item, c))
      self.there(t, item)

  def test_odd_folders(self):
    for n, name in enumerate(("w t", "it's \"here\"", "-wt", "odd\n$(x) ;é", "=ls", "...")):
      for branch in ("", "topic"):
        with self.subTest(name, branch=branch):
          t = self.add(name, branch)
          item = self.item(t)
          self.undo(self.gone(item))
          self.there(t, item)
          self.gone(item)
          self.assertTrue(clean.restore(self.c.d, self.entry(name=item["name"]))["done"])
          self.there(t, item)
          self.c.g("worktree", "remove", "--", t.d)

  def test_the_branch_is_not_there_to_go_on(self):
    for n, (change, why) in enumerate(((lambda c: c.g("branch", "-qD", "topic"), "it is gone"),
                                       (lambda c: c.g("update-ref", "refs/heads/topic", "main"), "it has moved"),
                                       (lambda c: self.add("other%d" % n, "topic", c), "checked out in worktree other2"))):
      for back in ("restore", "undo"):
        with self.subTest(why, back=back):
          self.c = self.copy("b%d%s" % (n, back))
          t = self.add("wt%d%s" % (n, back), "topic")
          item = self.item(t)
          got = self.gone(item)
          if back == "undo" and n == 2:
            change = lambda c: self.add("other2u", "topic", c)
          change(self.c)
          if back == "undo":
            self.undo(got)
          else:
            said = clean.restore(self.c.d, self.entry())
            self.assertTrue(said["done"], said)
            self.assertIn("it is detached, not on topic: " + why, said["why"])
          self.assertEqual((self.item(t)["oid"], self.item(t)["branch"]), (item["oid"], ""))

  def test_the_folder_is_not_free(self):
    t = self.add()
    item = self.item(t)
    got = self.gone(item)
    self.put(t.d, "new")
    said = clean.restore(self.c.d, self.entry())
    self.assertEqual((said["done"], said["why"]), (False, "its folder is not free: " + item["name"]))
    with self.assertRaises(AssertionError):
      self.undo(got)
    self.assertEqual(os.listdir(t.d), ["new"])
    os.remove(os.path.join(t.d, "new"))  # an empty folder is free
    self.assertTrue(clean.restore(self.c.d, self.entry())["done"])
    self.there(t, item)

  def test_the_hook_after_a_checkout_runs(self):
    t = self.add()
    item = self.item(t)
    self.gone(item)
    path = self.put(self.c.common(), "hooks/post-checkout", "#!/bin/sh\necho setup failed >&2\nexit 1\n")
    os.chmod(path, 0o755)
    said = clean.restore(self.c.d, self.entry())
    self.assertTrue(said["done"], said)
    self.assertRegex(said["why"], r"(?s)git said: .*setup failed")
    self.there(t, item)

  def test_the_note_is_gone(self):
    item = self.item(self.add())
    self.gone(item)
    shutil.rmtree(os.path.join(self.c.common(), "lidless", "trash"))
    entry, = clean.trash(self.c.d)
    said = clean.restore(self.c.d, entry)
    self.assertEqual((said["done"], entry["path"]), (False, ""))
    self.assertIn("git worktree add --detach <folder> " + item["oid"], said["why"])

  def test_commits_that_nothing_else_holds(self):
    for back in ("restore", "undo"):
      with self.subTest(back):
        self.c = self.copy("h" + back)
        t = self.add("wt" + back)
        head, draft = self.c.rev("topic"), self.c.rev("topic~1")
        self.c.g("branch", "-qD", "topic")
        idea = t.g("commit-tree", "-p", "HEAD", "-m", "an idea", "HEAD^{tree}")
        t.g("update-ref", "-m", "there", "HEAD", idea)
        t.g("update-ref", "-m", "and back", "HEAD", head)
        item = self.item(t)
        got = self.gone(item)
        entry = self.entry()
        self.assertIn(["refs/lidless/trash/%s/reflog/%s" % (entry["folder"], idea), idea], entry["refs"])
        self.assertEqual(entry["loose"], 1)
        self.c.g("reflog", "expire", "--expire=now", "--all")
        self.c.g("gc", "-q", "--prune=now")
        self.undo(got) if back == "undo" else self.assertTrue(clean.restore(self.c.d, entry)["done"])
        self.there(t, item)
        for oid in (head, draft, idea):
          self.assertEqual(self.c.g("cat-file", "-t", oid), "commit")

  def test_what_an_older_backup_holds_is_backed_up_again(self):
    t = self.add()
    idea = t.g("commit-tree", "-p", "HEAD", "-m", "an idea", "HEAD^{tree}")
    t.g("update-ref", "-m", "there", "HEAD", idea)
    t.g("update-ref", "-m", "and back", "HEAD", "topic")
    self.c.g("update-ref", "refs/lidless/trash/20200101-000000/branch/old", idea)
    self.gone(self.item(t))
    self.assertIn(idea, [oid for _, oid in self.entry()["refs"]])

  def test_two_on_one_commit_in_one_second(self):
    items = [self.item(self.add(name)) for name in ("a/wt", "b/wt")]
    got = clean.remove(self.c.d, items, time.time())
    self.assertEqual([(i["done"], i["why"]) for i in got], [(True, "")] * 2)
    entries = clean.trash(self.c.d)
    self.assertEqual((len(entries), len({e["folder"] for e in entries}), {e["path"] for e in entries}), (2, 2, {i["name"] for i in items}))
    for entry in entries:
      self.assertTrue(clean.restore(self.c.d, entry)["done"])
    self.assertLessEqual({i["name"] for i in items}, set(self.listed()))

  def test_the_newest_first_of_one_second(self):
    now, names = time.time(), ["wt%d" % n for n in range(11)]
    for name in names:
      self.assertTrue(clean.remove(self.c.d, [self.item(self.add(name))], now)[0]["done"])
    self.assertEqual([os.path.basename(e["path"]) for e in clean.trash(self.c.d)], names[::-1])

  def test_the_worktree_goes_before_the_branch_stays(self):
    t = self.add("wt", "topic")
    got = clean.remove(self.c.d, [self.c.branch("topic"), self.item(t), self.c.stash(1)], time.time())
    self.assertEqual([i["done"] for i in got], [True] * 3)

  def test_emptied(self):
    self.gone(self.item(self.add()))
    entry = self.entry()
    self.assertFalse(clean.empty(self.c.d, [entry], time.time())[0]["done"])
    self.assertTrue(clean.empty(self.c.d, [entry], time.time() + 31 * 86400)[0]["done"])
    self.assertEqual((clean.trash(self.c.d), os.listdir(os.path.join(self.c.common(), "lidless", "trash"))), ([], []))

  def test_an_entry_of_an_older_lidless_has_no_folder(self):
    self.assertTrue(self.remove(self.c.branch("topic"))[0]["done"])
    entry, = clean.trash(self.c.d)
    self.assertEqual((entry["path"], entry["branch"]), ("", ""))


class Never(unittest.TestCase):
  def test_no_push_fetch_or_gc(self):
    with open(clean.__file__) as f:
      text = f.read()
    for word in ('"push"', '"fetch"', '"gc"', '"prune"', "--no-verify", "hooksPath", "timeout"):
      self.assertNotIn(word, text)


if __name__ == "__main__":
  unittest.main()
