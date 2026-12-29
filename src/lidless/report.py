"""The words around `act.py`: what is asked before a fetch, what came of it, and the log of that.

A fetch can take the last name off a commit, so what was lost comes first on the screen, and all of it goes to
~/.local/state/lidless/fetch.log (600, the last 200 KB).
"""
import os
import threading
import time

from . import act, popup
from .glyphs import clean
from .views import home, many

ROOM = 200 << 10
SHORT = 10  # characters of a commit on the screen
_lock = threading.Lock()


def log_path():
  base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
  return os.path.join(base, "lidless", "fetch.log")


def log(lines):
  """Add these to the log. False when there is no place for it."""
  path, now = log_path(), time.strftime("%Y-%m-%d %H:%M:%S %z")
  text = "".join("%s %s\n" % (now, clean(line)) for line in lines).encode("utf-8", "replace")
  with _lock:
    try:
      os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
      with os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600), "r+b") as f:
        os.fchmod(f.fileno(), 0o600)
        size = f.seek(0, os.SEEK_END)
        if size + len(text) <= ROOM:
          f.write(text)
          return True
        f.seek(max(0, size + len(text) - ROOM))
        kept = (f.read() + text)[-ROOM:]
      tmp = "%s.%d" % (path, os.getpid())
      with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(kept[kept.index(b"\n") + 1:])  # not from the middle of a line
      os.replace(tmp, path)
      return True
    except (OSError, ValueError):
      return False


# before ----------------------------------------------------------------
_KIND = {"submodule": ("submodule", None), "mirror": ("mirror", None), "no remote": ("without a remote", "without a remote"),
         "unreadable": ("unreadable", "unreadable"), "other": ("for another reason", "for other reasons")}


_ALWAYS = ["Remote branches here will follow the remotes. Your branches and files stay as they are.",
           "After it, git push --force-with-lease no longer protects what you have not looked at."]


def rows(room):
  """The lines of notes the question may need: what is always said, and two each for what is left out and what is not asked."""
  return sum(len(popup._wrap(note, room)) for note in _ALWAYS) + 4


def question(plans, action):
  """The box for what `act.plans` gave: a question, or why there is none to ask."""
  out = [(r, what) for r, what in plans if what["left_out"]]
  if len(out) == len(plans):
    return popup.Done("nothing to fetch", ["%s: %s" % (r["name"], what["left_out"]) for r, what in out], bad=False)
  notes = []
  if out:
    kinds = [what["kind"] for _, what in out]
    notes.append("%d left out: %s" % (len(out), ", ".join(many(kinds.count(k), *_KIND[k]) for k in act.KINDS if k in kinds)))
  skipped = ["%s of %s %s" % (name, r["name"], why) for r, what in plans if not what["left_out"] for name, why in what["skipped"]]
  if skipped:
    notes.append("Not asked: " + skipped[0] + ("; and %d more" % (len(skipped) - 1) if len(skipped) > 1 else ""))
  notes += _ALWAYS
  n = len(plans) - len(out)
  return popup.Ask("fetch all", "Fetch all %d repos?" % n if n > 1 else "Fetch 1 repo?", notes, action)


# after -----------------------------------------------------------------
class Told:
  """What came of one repo. Made off the drawing thread, since it runs git."""

  def __init__(self, r, answer):
    self.name, self.ok, self.left_out = r["name"], answer["ok"], answer["left_out"]
    self.mine, self.others, self.failed, self.late = [], [], [], False
    lines = ["%s was left out, %s" % (self.name, self.left_out)] if self.left_out else []
    for x in answer["remotes"]:
      at = "%s: %s" % (self.name, x["name"]) if x["name"] else self.name
      if x["ok"]:
        lines.append(at + " fetched")
      elif x["error"] == act.LATE:
        self.late = True
        lines.append("%s %s" % (at, act.LATE))
      else:
        self.failed.append("%s: %s" % (at, x["error"]))
        lines.append(self.failed[-1])
        if x["error"] == act.STOPPED and act.over():
          lines.append("%s: which commits lost their last branch by it is not known, git fsck --lost-found lists them" % at)
      mine, gone = act.yours(r, x["lost"]), {ref for ref, _ in x["gone"]}
      for ref, oid in x["lost"]:
        said = "%s: %s %s was " % (self.name, ref[len(act.OURS):], "is gone, its last commit" if ref in gone else "has moved, its old commit")
        yours = (ref, oid) in mine
        (self.mine if yours else self.others).append(said + oid[:SHORT])
        lines.append(said + oid + ("" if yours else " (not yours)"))
    for name, why in answer["skipped"]:
      lines.append("%s: %s %s" % (self.name, name, why))
    self.logged = log(lines)


def results(told, error=""):
  """The box for a list of `Told`: what was lost first, then what failed."""
  told = sorted(told, key=lambda t: t.name.lower())
  done, mine, others = sum(t.ok for t in told), sum((t.mine for t in told), []), sum(len(t.others) for t in told)
  failed = sum((t.failed or ["%s: %s" % (t.name, t.left_out)] * bool(t.left_out) for t in told), [])
  lines = mine + ["%s%s of others" % ("and " if mine else "gone or moved: ", many(others, "branch", "branches"))] * bool(others) + failed
  late = sum(t.late and not t.failed for t in told)
  if late:
    lines.append("%s stopped before %s asked" % (many(late, "repo"), "it was" if late == 1 else "they were"))
  if error:
    lines.insert(0, error)
  where = home(log_path())
  if not all(t.logged for t in told):
    where = "not shown"
    lines.insert(0, "%s could not be written" % home(log_path()))
  elif others:
    lines.insert(len(mine) + 1 + bool(error), "all of them: " + where)
  title = "%d fetched" % done + (", %d not" % (len(told) - done) if done < len(told) else "")
  return popup.Done(title, lines, where if where == "not shown" else "in " + where, bool(mine or failed or late or error))
