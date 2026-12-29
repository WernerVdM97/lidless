"""Removes branches, stashes and worktrees that have landed, each with a backup and a way back. With `act.py`, which fetches, the only
one that writes to a repo, and only when told to on the page of `sweep.py`: a removal after a yes, while putting back, which
only adds, asks nothing.

The worst fault is to lose what is nowhere else, so in doubt an item stays, with a sentence that says why. `candidates`
picks from what a scan has shown; `remove` believes none of it and asks git again, item by item, right before the act.
It never pushes, fetches or runs gc, and the hooks of the repo run as they are: one that says no keeps the item.
`worktree` only reads what the page needs of a worktree: why it stays, and what would go with it, and `look` how much
that takes and which git repos are in there, with the work that goes with each.

An item is {"repo", "kind": "branch" | "stash", "name", "oid", "why": the proof in words, "exact": False when only every
file version was found on the base}, and of a stash its "message", since one commit may be in the list twice. One that was
exact and has only the weaker proof by the time it is to go stays. What was done comes back as {"item", "done", "why",
"undo"}: why it stayed, or what is left to know, and a command that puts it back.

Of a worktree it is {"repo", "kind": "tree", "name": its folder as a real path, "oid": its HEAD, "branch": "" when detached,
"main": the folder of the main checkout or "", "why", "exact", "goes": the ignored names the question has named,
"repos": {path: mark} of what `look` has named}. Nothing else that is ignored goes with it, no git repo that it has not
named, and none that is no longer as it was then. git removes the folder, never with --force, and the branch stays. While it does so
lidless holds the index.lock and HEAD.lock of that worktree, so that no git commits or checks out in there.

The trash is refs, which gc leaves alone, one folder for each item:

  refs/lidless/trash/<yyyymmdd-hhmmss>/<kind>/<name, or the id of a stash>    UTC, with -2 and so on when it is taken
  refs/lidless/trash/<yyyymmdd-hhmmss>/reflog/<id>                            what only the reflog of the branch held

A worktree is a <kind> "tree" with its HEAD, named after its folder; its reflog/<id> are what only the reflog of its HEAD held.

Beside it lies <git dir>/lidless/trash/<yyyymmdd-hhmmss>.json with the branch's settings, the stash's message, or the
folder, branch and ignored names of a worktree. That is a
file and not the reflog of the backup, since gc expires reflogs. Making it also claims the folder.

Settings that are in the config when a branch comes back are never overwritten. What is known to get lost all the same is
listed under "Known gaps" in docs/architecture.md.
"""
import calendar
import filecmp
import fnmatch
import hashlib
import itertools
import json
import os
import re
import select
import shlex
import shutil
import stat
import subprocess
import tempfile
import time
import urllib.parse
import unicodedata
from collections import Counter

from . import config, github, glyphs, landed, remotes, repos

FETCHED_S = 86400  # a proof is only as good as the last look at the remote
COPY_S = 600  # as long as a copy of a clone may take for all we know
KEEP_S = 30 * 86400
TRASH = "refs/lidless/trash/"
_FOLDER = re.compile(r"(\d{8}-\d{6})(?:-\d+)?")
_SEEN = re.compile(r"([0-9a-f]+)\t(not-for-merge)?\t(?:(?:([a-z-]+(?: [a-z]+)*) )?'([^ ]*)' of )?(.*)")  # id, mark, kind, name, URL
_DROPPED = re.compile(r"^Dropped .*\(([0-9a-f]{40,64})\)$", re.M)
_COPY = "config-"
_KILLED = "git was killed, and may have left a .lock file in the git folder"
_OTHERS = "another one's settings"  # of _edit: not a text to show
FETCH_FIRST = "fetch first"
_SWAPPED = "another session changed the stashes, so another one went instead of it and "
_UNSURE = "whether it is gone is not known, as the stashes cannot be read: "


def candidates(rs):
  """What may go, from repo dicts with the answers on them. `clear` is not enough: it does not look at checkouts. A brand
  new branch is none, whatever was merged at its commit. Runs git where a branch may be merged into one of several."""
  out = []
  for r in rs:
    if r["error"]:
      continue
    used, plain = {t["branch"] for t in r["trees"]}, []
    for b in r["branches"]:
      if b["oid"] and not (b["fresh"] or b["tree"] or b["name"] in used or b["held"] or b["files"] or repos.trunk(r, b["name"])):
        p = b["merged"]
        words = _pull_words(r, p) if p and p["oid"] == b["oid"] else ""
        if words:
          out.append(_item(r, b, words, True))
        elif repos.on_remote(b["landed"]):
          out.append(_item(r, b, _words(b["landed"]), b["landed"]["kind"] != "content"))
        elif b["clear"]:
          plain.append(b)
    out += [_item(r, b, ("nothing of its own, stands on " if _reset(r, b, base) else "merged into ") + base, True) for b, base in _merged(r, plain)]
    out += [dict(_item(r, s, _words(s["landed"]), s["landed"]["kind"] != "content"), message=s["subject"]) for s in r["stashes"] if s["oid"] and repos.on_remote(s["landed"])]
  return out


def _pull_words(r, p):
  """How a merged pull request reached a trunk, "" when that trunk is not here."""
  into, base, default = "merged in #%d" % p["number"], p["base"], r["default"]
  if base in r["origin"] and (base == default or base in repos.TRUNK):
    return into
  if not default:  # so the base may be the default branch as well as one of a stack
    return into if base in r["origin"] else ""
  return "" if base == default else "%s, with %s into %s" % (into, base, default)


def _merged(r, branches):
  """[(branch, "origin/main")] of those that a scan found merged, with the first trunk that has them."""
  bases = [(name, r["origin"][name]) for name in dict.fromkeys((r["default"], "develop", "dev")) if r["origin"].get(name)]
  out, left = [], branches
  for n, (name, oid) in enumerate(bases):
    if left:
      not_in = landed._outside(r["path"], oid, {b["oid"] for b in left}) if n < len(bases) - 1 or n else set()
      out += [(b, "%s/%s" % (r["home"], name)) for b in left if b["oid"] not in not_in]
      left = [b for b in left if b["oid"] in not_in]
  return out


def _reset(r, b, base):
  """Was the last thing that happened to a branch a reset to this trunk, which threw away what it had."""
  try:
    ids, _, said = _text(os.path.join(landed._common(r["path"]) or "", "logs", "refs", "heads", b["name"])).rstrip("\n").rpartition("\n")[2].partition("\t")
  except repos.GitError:
    return False
  return ids.split(" ")[1:2] == [b["oid"]] and said in {how + to for how in ("reset: moving to ", "branch: Reset to ") for to in (base, base.partition("/")[2])}


def why_gone(r, t):
  """(the words, is the proof exact) for a detached worktree that is clear."""
  words = _pull_words(r, t["merged"]) if t["merged"] else ""
  if words or not repos.on_remote(t["landed"]):
    return words or "merged in #%d" % t["merged"]["number"], True
  return _words(t["landed"]), t["landed"]["kind"] != "content"


def _item(r, i, why, exact):
  return {"repo": r["path"], "kind": i["kind"], "name": i["name"], "oid": i["oid"], "why": why, "exact": exact}


def _words(proof):
  if proof["kind"] == "content":
    return "every file reached %s" % proof["base"]
  if proof["kind"] == "ancestor":
    return "merged into %s" % proof["base"]
  return "squashed into %s" % proof["base"] + (" in %s" % proof["commit"][:7] if proof["commit"] else "")


# running git -----------------------------------------------------------
def _start(d, *args, **pipes):
  """A git that writes. No time limit, and in a session of its own, so that a terminal that closes does not take it along."""
  env = {k: v for k, v in os.environ.items() if k not in repos._LOCAL}
  env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", LC_ALL="C")
  if repos._module(d):
    env["GIT_WORK_TREE"] = d
  try:
    return subprocess.Popen(("git", "-C", d) + repos._ALWAYS + args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            env=env, start_new_session=True, **pipes)
  except OSError as e:
    raise repos.GitError("git did not start: %s" % e)


def _lines(p):
  """What a git says, line by line, until it ends: a hook may leave something running that keeps the pipe open."""
  rest, out, late = b"", p.stdout.fileno(), 1 << 20  # more than a pipe holds
  while late > 0:
    ended = p.poll() is not None  # asked first, so that all it said is in the pipe by then
    if select.select([out], [], [], 0 if ended else .05)[0]:
      got = os.read(out, 65536)
      *lines, rest = (rest + got).split(b"\n")
      yield from (os.fsdecode(line).strip() for line in lines)
      if got:
        late -= len(got) if ended else 0  # what was left running may talk for ever
        continue
    elif not ended:
      continue
    if rest:
      yield os.fsdecode(rest).strip()
    return


def _act(d, *args):
  """(exit status, below 0 when a signal killed it, all it said)"""
  p = _start(d, *args, stdin=subprocess.DEVNULL)
  try:
    said = "\n".join(_lines(p)).strip()
  finally:  # it goes on after a Ctrl-C, and whoever holds a lock for it has to wait
    for _ in _lines(p):
      pass
    p.wait()
    p.stdout.close()
  return p.returncode, said


def _transact(path, commands, between=lambda: ""):
  """Do all of [(verb, ref, id)] or nothing. between runs while git holds the locks, and stops it with a reason.
  Gives "" or why nothing was done."""
  p = _start(path, "update-ref", "-z", "-m", repos.BY_LIDLESS, "--stdin", stdin=subprocess.PIPE)
  said, lines = [], _lines(p)

  def tell(*words):
    try:
      p.stdin.write(b"".join(os.fsencode(w) + b"\0" for w in words))
      p.stdin.flush()
    except OSError:
      pass  # it has stopped, and what it said tells why

  def heard(answer):
    for line in lines:
      if line == answer:
        return True
      said.append(line)
    return False

  try:
    # without no-deref a symbolic ref would take its target along
    tell("start", *(w for verb, ref, oid in commands for w in ("option no-deref", "%s %s" % (verb, ref), oid)), "prepare")
    if heard("prepare: ok"):
      try:
        why = between()
      except repos.GitError as e:
        why = str(e)
      if why:
        tell("abort")
        heard("abort: ok")
        return why
      tell("commit")
      if heard("commit: ok"):
        return ""
  finally:  # without a commit the end of the input undoes it
    try:
      p.stdin.close()
    except OSError:
      pass
    p.wait()
    p.stdout.close()
  if p.returncode < 0:
    return _KILLED
  return "; ".join(s for s in said if s and not s.endswith(": ok")) or "git update-ref stopped"


# reading anew ----------------------------------------------------------
def _text(path):
  """All of a state file, "" when there is none."""
  try:
    with open(path, encoding="utf-8", errors="surrogateescape") as f:
      return f.read()
  except (FileNotFoundError, NotADirectoryError):
    return ""
  except OSError as e:
    raise repos.GitError("cannot read %s: %s" % (path, e.strerror))


def _same(name):
  """A name as a disk may take it: one that ignores upper and lower case, or how an accent is written."""
  return unicodedata.normalize("NFC", unicodedata.normalize("NFC", name).casefold())


def _open(path):
  """What git says about a clone right now, as much of the dict of a scan as is needed here."""
  at = repos.locate(os.path.realpath(path))
  if not at or at[2]:
    raise repos.GitError(at[2] if at else "no git repo in %s" % path)
  r = repos.new_repo(at[0])
  p, r["common"], r["asked"] = r["path"], at[1], path
  if repos._there(os.path.join(r["common"], "reftable")):
    raise repos.GitError("its refs are in a reftable, which lidless cannot clean yet")
  r["refs"], r["links"], r["ups"] = {}, {}, {}
  fmt = "--format=%(objectname)%00%(refname)%00%(symref)%00%(upstream)"
  for line in repos.git(p, "for-each-ref", fmt).split("\n"):
    if line:
      oid, ref, link, up = line.split("\0")
      r["refs"][ref] = oid
      if link:
        r["links"][ref] = link
      if up:
        r["ups"].setdefault(up, ref)
  r["branches"] = [{"name": ref[len("refs/heads/"):], "oid": oid} for ref, oid in r["refs"].items() if ref.startswith("refs/heads/")]
  remotes = repos.git(p, "remote").split("\n")[:-1]
  r["home"] = "origin" if "origin" in remotes or not remotes else remotes[0]
  r["remotes"], r["remote"] = len(remotes), bool(remotes)
  prefix = "refs/remotes/%s/" % r["home"]
  r["origin"] = {ref[len(prefix):]: oid for ref, oid in r["refs"].items() if ref.startswith(prefix)}
  r["url"] = repos.maybe(p, "remote", "get-url", r["home"])
  r["host"], r["owner"], r["repo"] = repos.web(r["url"])
  r["defaults"] = {}
  for remote in remotes:
    prefix = "refs/remotes/%s/" % remote
    r["defaults"][remote] = repos.maybe(p, "symbolic-ref", "--quiet", prefix + "HEAD")[len(prefix):]
  return r


def _config(path, *where):
  """[(key, value)] of git's settings. A key alone means true."""
  return [(f if "\n" in f else f + "\ntrue").partition("\n")[::2] for f in repos.git(path, "config", *where, "-z", "--list").split("\0") if f]


def _settings(r, name, *where):
  """[[variable, value]] of branch.<name>.* in the config of the clone, or in another file, in their order."""
  out = []
  for key, value in _config(r["path"], *(where or ("--local",))):
    section, _, variable = key.rpartition(".")
    if section == "branch." + name:
      out.append([variable, value])
  return out


def _folders(common):
  """The git folder of every checkout, also of one that git leaves out of its list."""
  top = os.path.join(common, "worktrees")
  try:
    return [common] + [os.path.join(top, name) for name in sorted(os.listdir(top))]
  except FileNotFoundError:
    return [common]
  except OSError as e:
    raise repos.GitError("cannot read %s: %s" % (top, e.strerror))


def _whose(r, folder):
  return "the clone itself" if folder == r["common"] else "worktree %s" % os.path.basename(folder)


def _busy(r):
  """Why no checkout can be relied on to stay as it is, or "". A `git checkout` writes HEAD last, after all the files."""
  for folder in _folders(r["common"]):
    if repos._there(os.path.join(folder, "index.lock")):
      return "another git is at work in %s, or was killed there: it has an index.lock" % _whose(r, folder)
  return ""


def _own_links(folder):
  """(ref, what it points at) of the symbolic refs that only one checkout sees."""
  def fail(e):
    if not isinstance(e, (FileNotFoundError, NotADirectoryError)):
      raise repos.GitError("cannot read %s: %s" % (e.filename, e.strerror))

  for at, _, files in os.walk(os.path.join(folder, "refs", "worktree"), onerror=fail):
    for f in files:
      text = _text(os.path.join(at, f))
      if text.startswith("ref:"):
        yield os.path.relpath(os.path.join(at, f), folder), text[len("ref:"):].strip()


def _held(r, name, oid):
  """Why a checkout still needs the branch, or ""."""
  names, like = {b["name"] for b in r["branches"]}, _same("refs/heads/" + name)
  for folder in _folders(r["common"]):
    at = lambda f: os.path.join(folder, f)
    where = _whose(r, folder)
    if _same(_text(at("HEAD")).rstrip("\n")) == "ref: " + like:
      return "checked out in %s" % where
    state, held, _ = repos.unfinished(folder, names)
    if like in {_same("refs/heads/" + h) for h in held}:
      return "the %s in %s will return to it" % (state["doing"], where)
    if like in _same(_text(at("rebase-merge/update-refs"))).split("\n"):
      return "the rebase in %s will move it" % where
    if oid in _text(at("MERGE_HEAD")).split():
      return "the merge of it in %s is not finished" % where
    for link, to in _own_links(folder):
      if _same(to) == like:
        return "the symbolic ref %s of %s points at it" % (link, where)
  if "branch " + like in _same(repos.git(r["path"], "worktree", "list", "--porcelain")).split("\n"):
    return "checked out in a worktree"
  return ""


def _free(r, name, oid, data):
  """Why a branch may not go, whatever has landed, or ""."""
  ref = "refs/heads/" + name
  if ref not in r["refs"]:
    return "it is gone already"
  if ref in r["links"]:
    return "it is a symbolic ref"
  if r["refs"][ref] != oid:
    return "it has moved since"
  if ref in r["links"].values():
    return "the symbolic ref %s points at it" % next(k for k, v in r["links"].items() if v == ref)
  if any(b["name"] != name and _same(b["name"]) == _same(name) for b in r["branches"]):
    return "another branch has this name but for upper and lower case or how an accent is written"  # one file for both on some disks
  if name.casefold() in repos.TRUNK or name in r["defaults"].values() or name == data["default"]:
    return "it is a trunk"
  if r["remote"] and not r["defaults"].get(r["home"]) and not data["default"]:
    return "the default branch of %s is not known: git remote set-head %s --auto" % (r["home"], r["home"])
  if ref in r["ups"]:
    return "%s tracks it as its upstream" % r["ups"][ref][len("refs/heads/"):]
  return _held(r, name, oid) or _busy(r)


def _stashes(r):
  """[(id, [parents], message)], the newest first, so the place is the number."""
  if not repos.git(r["path"], "for-each-ref", "refs/stash") or not _text(os.path.join(r["common"], "logs", "refs", "stash")):
    return []
  lines = repos.git(r["path"], "log", "-g", "--format=%H%x00%P%x00%gs", "refs/stash", "--").rstrip("\n").split("\n")
  return [(oid, parents.split(), said) for oid, parents, said in (line.split("\0") for line in lines)]


def _place(listed, oid, message=None, name=""):
  """Where a stash is in the list, None when it is not. One commit may be in there twice: then the one that has this name
  and else the oldest."""
  at = [n for n, (o, _, said) in enumerate(listed) if o == oid and message in (None, said)]
  return next((n for n in at if name == "stash@{%d}" % n), at[-1] if at else None)


def _desk(r):
  """A checkout to run `git stash` in, which it wants: the main one, or for a bare clone any that is there."""
  p = r["path"]
  if not repos._module(p) and repos.maybe(p, "rev-parse", "--is-inside-work-tree") == "true":
    return p
  for line in repos.git(p, "worktree", "list", "--porcelain").split("\n"):
    d = line[len("worktree "):]
    if line.startswith("worktree ") and repos.maybe(d, "rev-parse", "--is-inside-work-tree") == "true" and \
       repos.locate(d) and repos.locate(d)[1] == r["common"]:
      return d
  return ""


# the proof -------------------------------------------------------------
def _plain(url):
  """A URL as git writes it in FETCH_HEAD: without a user, a slash at the end or .git."""
  scheme, rest = re.match(r"(\w[\w+.-]*://)?(?:[^/@]*@)?(.*)", url, re.S).groups()
  rest = rest.rstrip("/")
  return (scheme or "") + (rest[:-len(".git")] if rest.endswith(".git") else rest)


def _copied(common, head):
  """May this FETCH_HEAD have its time from a copy of the clone, which makes every file at once: it is about as old as the
  whole git folder, and was not written again as far as the disk can tell."""
  try:
    if head.st_mtime - getattr(head, "st_birthtime", head.st_mtime) > 10:
      return False
    paths = [os.path.join(common, f) for f in os.listdir(common) if f != "FETCH_HEAD"] + [os.path.join(common, "info", "exclude")]
    return head.st_mtime - min(os.lstat(p).st_mtime for p in paths if os.path.lexists(p)) < COPY_S
  except OSError as e:
    raise repos.GitError("cannot read %s: %s" % (common, e.strerror))


def _heard(text, url):
  """{branch: id} of a FETCH_HEAD that one fetch of this remote wrote, or {}. git writes what is to be merged first and
  nothing twice, so another order, or another remote, tells of an --append."""
  out, seen, rest = {}, set(), False
  for line in text.splitlines():
    m = _SEEN.fullmatch(line)
    if not m or _plain(m[5]) != _plain(url) or rest and not m[2] or m.group(3, 4) in seen:
      return {}
    seen.add(m.group(3, 4))
    rest = bool(m[2])
    if m[3] == "branch":
      out[m[4]] = m[1]
  return out


def _denied(r):
  """{branch: id} of the remote, as they stand here, that it said it does not have."""
  cut = len("refs/remotes/%s/" % r["home"])
  return {ref[cut:]: was for ref, was in (remotes.denied(dict(r, path=r["asked"])) or remotes.denied(r)).items()}


def _seen(r, now):
  """The branches of the remote that a fetch of the last day has seen exactly where this clone has them. The time of
  FETCH_HEAD alone says little: one of another remote, of a single branch or that failed writes it too. What cannot be told:
  a `git fetch --append` of other branches of this remote looks like one fetch of all, and where a disk does not say when a
  file was made, or was copied with the times of the old ones, so does a copy that took longer than COPY_S. After `git fetch --all` with several remotes, or
  in a clone made a moment ago, it takes one more fetch.

  A fetch by lidless leaves no more in FETCH_HEAD than its time. What the remote said then is in remotes.json, and what it
  denied of the branches here does not count, whatever an older FETCH_HEAD or its own older heads say."""
  asked = dict(r, path=r["asked"])
  heads = remotes.seen(asked, now) or remotes.seen(r, now)
  denied = _denied(r)
  out = set()
  for folder in _folders(r["common"]):
    path = os.path.join(folder, "FETCH_HEAD")
    try:
      head = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
      continue
    except OSError as e:
      raise repos.GitError("cannot read %s: %s" % (path, e.strerror))
    if -60 <= now - head.st_mtime < FETCHED_S and not _copied(r["common"], head):  # the clocks of a disk and of the machine may differ a little
      out |= {name for name, oid in _heard(_text(path), r["url"]).items() if r["origin"].get(name) == oid != denied.get(name)}
  return out | {name for name, oid in heads.items() if r["origin"].get(name) == oid != denied.get(name)}


def _swept(r):
  """Does a remote write to where the trash is: a fetch that prunes would empty it."""
  for key, value in _config(r["path"]):
    if key.startswith("remote.") and key.endswith(".fetch") and not value.startswith("^"):
      to, star, _ = value.partition(":")[2].partition("*")
      if star and TRASH.startswith(to) or to.startswith("refs/lidless/"):  # *:* may write anywhere
        return True
  return False


def _unborn(r, oid, bases):
  """Does the tip stand on the very line of a base, as a new branch does. A merge puts it beside that line."""
  for _, base, _ in bases:
    if base == oid:
      return True
    last = landed._git(r["path"], "rev-list", "--first-parent", "--parents", base, "^" + oid).decode().rstrip("\n").rpartition("\n")[2]
    if last.split()[1:2] == [oid]:
      return True
  return False


def _new(r, name, oid, bases):
  """May a branch that a base contains be one that was only just made. Its reflog tells, and else where it stands."""
  if not _text(os.path.join(r["common"], "logs", "refs", "heads", name)):
    how = None
  else:
    how = repos._reflog(r["common"], name, oid)
  if how == (repos.WORKED,):  # so it was merged, if only by moving the base up to it
    return False
  how = how if isinstance(how, str) else ""  # else its place tells
  from_remote = how and any(how in ("%s/%s" % (m, name), "refs/remotes/%s/%s" % (m, name)) for m in r["defaults"])
  return bool(how) and not from_remote or _unborn(r, oid, bases)


def _reached(r, data, p, base):
  """Is a merged pull request in this base as fetched: by its merge commit, or in a stack by that of the last one."""
  holds = lambda q: bool(q.get("merge")) and not landed._outside(r["path"], base, {q["merge"]})
  proof = lambda q: github._proof(r, data, q)
  if proof(p) or p["fork"] or not p["base"] or not p.get("merge"):
    return p["state"] == "merged" and proof(p) and holds(p)
  if holds(p):
    return True
  bases = {name: dict(b, pulls=[u for u in b["pulls"] if not proof(u) or holds(u)]) for name, b in data.get("bases", {}).items()}
  return github._climb(r, dict(data, bases=bases), p)[0]


def _pulled(r, item, data, bases, own):
  """(why no merged pull request of this tip shows it, "" when none is known, the base that has one). own: only
  one of the branch itself, as another says nothing about a new branch on the same commit."""
  home, why = r["home"], ""
  pulls = list(data["branches"].get(item["name"], []))
  # as on the page: one that only holds a detached commit counts too, when nothing on it is yours
  holding = [] if item["name"] else data["commits"].get(item["oid"], [])
  if holding and repos._yours(dict(r, me=_me(r)), [item["oid"]]):
    holding = []
  if not own:
    pulls += [p for name, ps in data["branches"].items() if name != item["name"] for p in ps] + data["commits"].get(item["oid"], [])
  for p in pulls:
    if (p["oid"] == item["oid"] or p in holding) and p["state"] == "merged":
      for name, oid, _ in bases:
        if _reached(r, data, p, oid):
          return "", ("refs/remotes/" + name, oid)
      proof = github._proof(r, data, p)
      if not why and (proof or not p["fork"] and p["base"] and p.get("merge") and github._climb(r, data, p)[0]):
        why = "it was merged in #%d%s, but %s/%s does not have it: fetch, or look why" % (
          p["number"], "" if proof else ", with " + p["base"], home, p["base"] if proof else data["default"] or r["defaults"].get(home) or "HEAD")
  return why, None


def _trunks(r, now):
  """(why nothing in this clone can be shown to have landed or "", the trunks of the remote that the last fetch saw)"""
  if not r["remote"]:
    return "the clone has no remote, so it is nowhere else", []
  if repos.git(r["path"], "rev-parse", "--is-shallow-repository").strip() != "false":
    return "the clone is shallow, so nothing can be shown", []
  if _swept(r):
    return "a remote of this clone fetches into refs/lidless, where the backup would be", []
  seen, prefix = _seen(r, now), r["home"] + "/"
  bases = [b for b in _bases(r) if b[0][len(prefix):] in seen]
  if not bases:
    return "no fetch of the last 24 hours saw the trunk of %s as it is here: %s (git fetch %s)" % (r["home"], FETCH_FIRST, r["home"]), []
  return "", bases


def _bases(r):
  """The trunks of the remote, not those that are only here."""
  return [b for b in landed.bases(dict(r, branches=[])) if not b[2]]


def _landed(r, item, data, now):
  """(why it has not landed or "", (ref, id) of the base that has it, is the proof exact). Never from what lidless
  kept of its own proofs. What GitHub merged stays merged, so there the last answer will do, while the base as fetched still has it."""
  why, bases = _trunks(r, now)
  if why:
    return why, None, False
  oid = item["oid"]
  if item["kind"] == "stash":
    parents = next((p for o, p, _ in _stashes(r) if o == oid), None)
    if parents is None:
      return "it is gone already", None, False
    prove = lambda bases: landed.prove_stashes(r["path"], [(oid, parents)], bases).get(oid)
    proof, new = prove(bases), False
  else:
    prove = lambda bases: landed.prove(r["path"], [oid], bases).get(oid)
    proof = prove(bases)
    new = bool(proof and item["name"]) and proof["kind"] == "ancestor" and _new(r, item["name"], oid, bases)  # "": detached
    if not proof or new:
      why, base = _pulled(r, item, data, bases, new)
      if why or base:
        return why, base, True
  if new:
    return "nothing shows that it was merged: it may be new", None, False
  if not proof:
    unseen = [b for b in _bases(r) if b not in bases]  # by a fetch, as after a push of your own
    late = unseen and prove(unseen)
    if late:
      gone = any(name == late["base"] and _denied(r).get(name[len(r["home"]) + 1:]) == at for name, at, _ in unseen)
      return "%s has it, but %s" % (late["base"], "the remote does not have that as it is here" if gone else
                                    "no fetch of the last 24 hours saw that as it is here: " + FETCH_FIRST), None, False
    return "nothing shows that it has landed in %s" % " or ".join(b[0] for b in bases), None, False
  return "", next(("refs/remotes/" + name, at) for name, at, _ in bases if name == proof["base"]), proof["kind"] != "content"


_NO_DESK = "git stash wants a checkout, and none of this clone can be used"


def _tree_free(r, d, item, near, ours=False):
  """(why a worktree may not go, whatever has landed, or "", its submodules), for `check` and for `worktree` alike.
  ours: lidless holds its locks."""
  if os.path.realpath(d) != d or not os.path.exists(os.path.join(d, ".git")):
    return "its folder is gone or moved", []
  gitdir = repos._gitdir(d)
  admin = os.path.realpath(gitdir)
  if os.path.isdir(os.path.join(d, ".git")) or admin == r["common"]:
    return "it is the main checkout: switch it to another branch", []
  back = _text(os.path.join(gitdir, "gitdir")).rstrip("\n")
  if os.path.dirname(admin) != os.path.join(r["common"], "worktrees") or os.path.realpath(os.path.join(gitdir, back)) != os.path.join(d, ".git"):
    return "it is no worktree of this clone, or was moved by hand", []
  if any(_same(os.path.realpath(p) + os.sep).startswith(_same(d + os.sep)) for p in (r["path"], r["common"])):
    return "the repo itself lies in its folder", []
  branch = item["branch"]
  if branch and (branch.casefold() in repos.TRUNK or branch in r["defaults"].values() or branch == r["data"]["default"]):
    return "it is on a trunk, %s" % branch, []
  for name in () if ours else ("index.lock", "HEAD.lock"):
    if repos._there(os.path.join(gitdir, name)):
      return "another git is at work in it, or was killed there: it has an %s" % name, []
  why, links = _keeps(d, gitdir, item, near)
  return why or _own(r, d, gitdir), links


_SPARSE = ("core.sparsecheckout", "core.sparsecheckoutcone", "index.sparse")


def _own(r, d, gitdir):
  """Why a worktree that is made again would not be as this one, or "": settings that `git worktree add` does not copy."""
  read = lambda path: _config(r["path"], "--file", path) if repos._there(path) else []
  new = []
  if repos.maybe(r["path"], "config", "--type=bool", "extensions.worktreeConfig") == "true":
    new = [(k, v) for k, v in read(os.path.join(r["common"], "config.worktree"))
           if k != "core.worktree" and not (k == "core.bare" and v.lower() in ("true", "yes", "on", "1"))]
  mine = read(os.path.join(gitdir, "config.worktree"))
  sparse = _text(os.path.join(gitdir, "info", "sparse-checkout"))
  if repos.maybe(d, "config", "--type=bool", "core.sparseCheckout") != "true":  # what `sparse-checkout disable` leaves
    mine = [(k, v) for k, v in mine if not (k in _SPARSE and v == "false")]
    sparse = ""
  if Counter(mine) - Counter(new) or sparse not in ("", _text(os.path.join(r["common"], "info", "sparse-checkout"))):
    return "it has settings of its own"
  return ""


def _judge(path, item, now, near=(), ours=False):
  """(why it stays or "", the repo, the base that has it, is the proof exact)"""
  r = _open(path)
  data = r["data"] = github._NOTHING
  if item["kind"] == "branch":
    data = r["data"] = github.known([r]).get(r["path"]) or data
    why = _free(r, item["name"], item["oid"], data)
  elif item["kind"] == "stash":
    listed = _stashes(r)
    why = "" if item["oid"] in [s[0] for s in listed] else "it is gone already"
    if not why and _place(listed, item["oid"], item.get("message")) is None:
      why = "no stash of this commit has this message any more"
    if "refs/stash" in r["links"]:
      why = "refs/stash is a symbolic ref"
    elif not why and len(listed) > 1 and not _desk(r):
      why = _NO_DESK
    why = why or _busy(r)
  elif item["kind"] == "tree":
    data = r["data"] = github.known([r]).get(r["path"]) or data
    try:
      why = _tree_free(r, item["name"], item, near, ours)[0]
    except (repos.GitError, OSError) as e:
      why = "whether it has changed cannot be told: %s" % e
  else:
    why = "only branches, stashes and worktrees can go"
  base, exact = None, False
  if not why:  # of a worktree what its HEAD holds is judged, as for its branch
    why, base, exact = _landed(r, dict(item, kind="branch", name=item["branch"]) if item["kind"] == "tree" else item, data, now)
  return why, r, base, exact


def check(r_path, item, now, near=()):
  """("" when it may go or why it stays, does it rest on an exact proof). The "exact" of the item is not looked at, nor the
  "goes" of a worktree. near: the folders of all repos and worktrees of the scan, which a worktree may have below it."""
  try:
    why, _, _, exact = _judge(r_path, item, now, near)
    return why, exact
  except Exception as e:  # not read is not safe
    return _said(e), False


def _weaker(item, exact):
  """Why an item that was called exact may not go on the proof found now, or ""."""
  return "its proof is weaker by now: every version of its files was there, not the change as one" if item.get("exact") and not exact else ""


def barred(r_path, now):
  """Why nothing at all may go in this clone, or "". Told before anything is picked."""
  try:
    return _trunks(_open(r_path), now)[0]
  except Exception as e:
    return _said(e)


def _changes(path, *what):
  """(letter, id before, id after, name) of every file that commits changed, the newest first, a merge against each parent."""
  # no setting of the user may change this: the rest of them is in `landed._git`
  parts = iter(os.fsdecode(landed._git(path, "log", "-m", "--no-renames", "--ignore-submodules=none", "-O" + os.devnull, "--raw", "-z", "--no-abbrev",
                                       "--format=", *what)).split("\0"))
  for head in parts:
    if head.lstrip("\n").startswith(":"):
      _, _, old, new, letter = head.split()
      yield letter, old, new, next(parts)


def dropped(r_path, item):
  """The names of the files that a branch added and dropped again, in a version that no trunk of the remote ever had: they
  go with it, and no proof tells of them. Reads only. A GitError when it cannot be told."""
  if item["kind"] != "branch":
    return []
  r = _open(r_path)
  path, trunks = r["path"], [oid for _, oid, _ in _bases(r)]
  if not trunks:
    raise repos.GitError("no trunk of the remote is here")
  added, last = set(), {}
  for letter, old, _, name in _changes(path, "--diff-filter=AD", item["oid"], "--not", *trunks, "--"):
    if letter == "A":
      added.add(name)
    else:
      last.setdefault(name, old)
  if not added & set(last):
    return []
  trees = [dict(line.split("\t", 1)[::-1] for line in os.fsdecode(landed._git(path, "ls-tree", "-r", "-z", oid, "--")).split("\0") if line)
           for oid in [item["oid"]] + trunks]
  names = sorted((added & set(last)) - set(trees[0]))
  had = {what.split()[2] for tree in trees for what in tree.values()}  # also one that only has another name
  for n in range(0, len(names), 500):  # as many as a command line takes
    had |= {oid for _, old, new, _ in _changes(path, *trunks, "--", *(":(literal)" + name for name in names[n:n + 500])) for oid in (old, new)}
  return [name for name in names if last[name] not in had]


# worktrees --------------------------------------------------------------
def worktree(item, main, near=()):
  """What the disk says now of a worktree of a scan: "why" its folder is not to be removed by git, or ""; "quiet", that
  git would overlook new files there; "goes", what it would delete without a word, None with a "why";
  "alone", that no branch or tag holds the commit of a detached one, "dropped", the files such a commit added and dropped
  again; "reflog", how many commits of yours only its own reflog holds. None in the last two: cannot be told.
  main: the folder of the main checkout, or "". near: the folders of all repos and worktrees of the scan. Reads only."""
  got, d = {"why": "", "quiet": False, "goes": None, "alone": False, "dropped": [], "reflog": 0}, item["path"]
  if item["main"]:
    return dict(got, why="it is the main checkout: switch it to another branch")
  try:
    if not os.path.exists(os.path.join(d, ".git")):
      return dict(got, why="its folder is gone or moved")
    r = _open(d)
    r["data"] = github.known([r]).get(r["path"]) or github._NOTHING
    gitdir = repos._gitdir(d)
    why, links = _tree_free(r, d, item, near)
    if why:
      return dict(got, why=why)
    got["alone"] = not item["branch"] and not repos.git(
      d, "for-each-ref", "--count=1", "--format=x", "--contains", item["oid"], "refs/heads", "refs/tags", "refs/remotes")
    said = repos.maybe(d, "config", "--get-all", "status.showUntrackedFiles").split()  # the last one holds
    got["quiet"] = said[-1:] != [] and said[-1].lower() in ("no", "false", "off", "0")
  except (repos.GitError, OSError) as e:
    return dict(got, why="whether it has changed cannot be told: %s" % e)
  try:
    got["goes"] = _goes(d, main, links)
  except (repos.GitError, OSError) as e:
    return dict(got, why="what goes along for good cannot be read: %s" % e)
  try:
    got["dropped"] = dropped(d, {"kind": "branch", "oid": item["oid"]}) if got["alone"] else []
  except Exception:  # as of a branch, this is no reason to keep the command back
    got["dropped"] = None
  try:
    got["reflog"] = _reflog_only(d, gitdir, item["oid"])
  except Exception:
    got["reflog"] = None
  # all of this may take seconds, and a commit since would be named nowhere
  return dict(got, why=_MOVED) if _moved(d, item) else got


_MOVED = "it has moved since the scan: ctrl-r looks again"


def _links(d):
  """The submodules in the index."""
  return [e.split("\t", 1)[1] for e in repos.git(d, "ls-files", "-s", "-z").split("\0") if e.startswith("160000 ")]


def _keeps(d, gitdir, item, near):
  """(why git is not to remove the folder of a worktree, or "", its submodules)"""
  lock = os.path.join(gitdir, "locked")
  if repos._there(lock):
    said = _text(lock).strip()
    return "it is locked" + (": " + said if said else ""), []
  if _moved(d, item):
    return _MOVED, []
  if repos.unfinished(gitdir, set())[0]["doing"]:
    return "something is not finished in it: ctrl-r looks again", []
  if repos.changes(d):
    return "it has edits or new files: ctrl-r looks again", []
  links = _links(d)
  # as git decides it, which then wants --force
  if os.path.isdir(os.path.join(gitdir, "modules")) or any(os.path.exists(os.path.join(d, n, ".git")) for n in links):
    return "it has submodules, which git does not remove with it", links
  return _inside(d, near), links


def _moved(d, item):
  head = repos.maybe(d, "symbolic-ref", "--quiet", "HEAD"), repos.maybe(d, "rev-parse", "--verify", "--quiet", "HEAD")
  return head != ("refs/heads/" + item["branch"] if item["branch"] else "", item["oid"])


def _inside(d, near):
  """Why what lies in the folder of a worktree keeps it, or "": refs of its own, and checkouts that git's remove takes
  along without a word. A repo below an ignored name does not: `look` finds and names it. Of the worktrees down there only
  those that the clone or the scan know are seen here, `look` finds the rest."""
  refs = repos.git(d, "for-each-ref", "--format=%(refname)", "refs/worktree", "refs/bisect", "refs/rewritten").split("\n")
  if refs[0]:
    return "it has a ref of its own, %s, which goes with it" % refs[0]
  folders = set()
  for name in repos.git(d, "ls-files", "-z").split("\0"):
    while "/" in name:
      name = name.rpartition("/")[0]
      if name in folders:
        break
      folders.add(name)
  for name in sorted(folders):  # status and ls-files both pass over a .git
    if os.path.lexists(os.path.join(d, name, ".git")):
      return "%s/.git is a repo of its own, which would go with the folder" % name
  top = os.path.realpath(d) + os.sep
  others = [os.path.dirname(os.path.join(f, _text(os.path.join(f, "gitdir")).rstrip("\n"))) for f in _folders(repos.locate(d)[1])[1:]]
  ignored = None
  for path in others + list(near):
    at = os.path.realpath(path)
    if _same(at).startswith(_same(top)) and os.path.exists(at):
      name = at[len(top):]
      if path in others or _linked(at):
        return _WORKTREE % name
      if ignored is None:
        ignored = [_same(n) for n in _goes(d, "", []) if n.endswith("/")]
      if not (repos.locate(at) and any(_same(name + os.sep).startswith(n) for n in ignored)):
        return "%s is a repo or worktree of its own, which would go with the folder" % name
  return ""


_WORKTREE = "the worktree %s is in it: look at that one first"


def _linked(d):
  """Is d a worktree of some clone: its .git is a file, and what that names is not all of the repo."""
  at = os.path.isfile(os.path.join(d, ".git")) and repos.locate(d)
  return bool(at) and not at[2] and os.path.realpath(repos._gitdir(d)) != at[1]


def _logged(text):
  """The ids in a reflog, a ref or a HEAD."""
  return {w for line in text.split("\n") for w in re.split("[ \t]", line, 2)[:2] if repos._OID.fullmatch(w) and w.strip("0")}


def _commits(d, ids):
  """{id: the commit it leads to} of those that are here."""
  asked = sorted(ids)
  if not asked:
    return {}
  said = landed._git(d, "cat-file", "--batch-check", input="".join(i + "^{commit}\n" for i in asked).encode()).decode()
  return {i: line.split()[0] for i, line in zip(asked, said.splitlines()) if line.split()[1] == "commit"}


def _behind(d, gitdir, tip, trash=True):
  """(the commits in the reflog of the HEAD of a worktree, {id: parents} of those and theirs that go with it, the newest
  first): what no ref, no other checkout and no other reflog holds, but for what its HEAD now does. trash: does the trash
  hold anything. Without it also what the other refs of its own name, as ORIG_HEAD or FETCH_HEAD, which go too."""
  common = repos.locate(d)[1]
  if repos._there(os.path.join(common, "reftable")):
    raise repos.GitError("its reflogs are in a reftable")
  ids = _logged(_text(os.path.join(gitdir, "logs", "HEAD")))
  if not trash:
    for name in os.listdir(gitdir):
      if re.fullmatch("[A-Z_]+", name) and os.path.isfile(os.path.join(gitdir, name)):
        ids |= _logged(_text(os.path.join(gitdir, name)))
  mine = set(_commits(d, ids).values())
  if not mine:
    return mine, {}

  def fail(e):
    if not isinstance(e, FileNotFoundError):
      raise repos.GitError("cannot read %s: %s" % (e.filename, e.strerror))

  refs = [line.split(" ", 1) for line in repos.git(d, "for-each-ref", "--format=%(objectname) %(refname)").split("\n") if line]
  held = {oid for oid, ref in refs if trash or not ref.startswith("refs/lidless/")}
  for folder in _folders(common):
    if os.path.realpath(folder) == os.path.realpath(gitdir):
      continue
    held |= _logged(_text(os.path.join(folder, "HEAD")))
    for sub in ("logs", "refs"):
      for at, dirs, files in os.walk(os.path.join(folder, sub), onerror=fail):
        if not trash and os.path.basename(at) == "refs":
          dirs[:] = [n for n in dirs if n != "lidless"]
        for f in files:
          held |= _logged(_text(os.path.join(at, f)))
  said = landed._git(d, "rev-list", "--topo-order", "--parents", "--stdin", input="".join(
    "%s\n" % i for i in sorted(mine) + ["^" + c for c in sorted(set(_commits(d, held | {tip}).values()))]).encode()).decode()
  return mine, {oid: parents for oid, *parents in (line.split() for line in said.split("\n") if line)}


def _reflog_only(d, gitdir, tip):
  """How many commits of yours go with the reflog of the HEAD of a worktree."""
  graph = _behind(d, gitdir, tip)[1]
  if not graph:
    return 0
  r = _open(d)
  return len(set(graph) & repos._yours(dict(r, me=_me(r)), list(graph)))


def _left(d, gitdir, tip):
  """The ids to keep of what only the reflog of the HEAD of a worktree holds, whoever wrote it."""
  return _tips(*_behind(d, gitdir, tip, trash=False))


def _goes(d, main, links):
  """The ignored files of a worktree, but symlinks and what the main checkout has the same of, and the submodules that
  are not filled in yet hold something. A folder ends in / and is not walked into."""
  names = [n for n in repos.git(d, "ls-files", "-z", "-o", "-i", "--exclude-standard", "--directory").split("\0") if n]
  # some gits name a folder and what is in it as well: the outer name goes, so that nothing is counted twice
  outer = {name[:at + 1] for name in names for at in range(len(name) - 1) if name[at] == "/"}
  out = [n + "/" for n in links if os.path.isdir(os.path.join(d, n)) and os.listdir(os.path.join(d, n))]
  for name in (n for n in names if n not in outer):
    at = os.path.join(d, name.rstrip("/"))
    if not (os.path.islink(at) or main and not name.endswith("/") and _copy(at, os.path.join(main, name), d)):
      out.append(name)
  return out


def _copy(path, other, d):
  """Is other a file with the same content, which stays when the folder d goes."""
  try:
    if not (os.path.isfile(path) and os.path.isfile(other)):
      return False
    inside = os.path.realpath(other).startswith(os.path.realpath(d) + os.sep)  # through a link to a folder
    filecmp.clear_cache()  # an answer is kept by size and time, which an edit need not change
    return not inside and filecmp.cmp(path, other, shallow=False)
  except OSError:
    return False


# what goes with a worktree --------------------------------------------
def weigh(folder, names, seconds, found=None):
  """{name: (bytes, whole)} of what each ignored name in a folder takes, a folder with all below it, never through a
  symlink, a file with several links once. whole: all of it was counted, in the time there was.
  What is on another disk is not gone into.
  found: a list that gets (folder, "") for every checkout and git folder, and (path, words) for what was not seen."""
  end, seen, out, stores = time.monotonic() + seconds, set(), {}, []
  disk = _dev(folder) if names else None
  for name in names:
    total, whole, todo = 0, True, [os.path.join(folder, name.rstrip("/"))]
    while todo:
      if time.monotonic() >= end:
        whole = False
        if found is not None:
          found.append((os.path.join(folder, name), "not all of it was looked through"))
        break
      path = todo.pop()
      try:
        info = os.lstat(path)
        if stat.S_ISDIR(info.st_mode):
          if _dev(path, info) != disk:
            whole = False
            if found is not None:
              found.append((path, _DISK))
            continue
          inside = os.listdir(path)
          if found is not None:
            if ".git" in inside:
              found.append((path, ""))
            elif "HEAD" in inside and _store_at(folder, path, stores):
              stores.append(path)
              found.append((path, ""))
          todo += [os.path.join(path, n) for n in inside]
        elif info.st_nlink < 2 or (info.st_dev, info.st_ino) not in seen:
          seen.add((info.st_dev, info.st_ino))
          total += info.st_size
      except FileNotFoundError:
        pass
      except OSError:
        whole = False
        if found is not None:
          found.append((path, _UNREAD))
    out[name] = total, whole
  return out


_UNREAD = "cannot be read"
_DISK = "another disk is mounted there"


def _dev(path, info=None):
  """The disk that a path is on."""
  return (info or os.lstat(path)).st_dev


def _bundled(path):
  """Is it below the cache in which bundler keeps a copy of the repo of each of its gems."""
  return "/cache/bundler/git/" in path.replace(os.sep, "/")


def _store_at(top, path, stores):
  """Is path a git folder that no checkout in it would name, bare or not."""
  inner = os.path.relpath(path, top).split(os.sep)
  if ".git" in inner or _bundled(path) or any(path.startswith(os.path.join(s, "modules") + os.sep) for s in stores):
    return False
  return repos._bare(path)


def look(folder, names, seconds):
  """(what `weigh` gives, [{"path", "what", "read", "mark"}] of the git repos below the ignored names), in one walk.
  path: from the top of the folder, what: the work of it that goes with the folder and is nowhere else, in a few words, and
  of a repo that has none that all of it is on its remote. mark: another one once anything that counts there has changed,
  "" when no time was left to tell. "read" is False where "what" is not known, and then the path may be a folder that was
  not looked through. "keeps" is there when it is no matter for a yes: why the worktree stays. What bundler caches, and a
  gem of it without work, are left out."""
  end, seen, out, commons = time.monotonic() + seconds, [], [], set()
  sizes = weigh(folder, names, seconds, seen)
  for at in {name[:i] for name in names for i in range(1, len(name) - 1) if name[i] == "/"}:  # the outer names, which `_goes` drops
    path = os.path.join(folder, at)
    if os.path.lexists(os.path.join(path, ".git")) or _store_at(folder, path, []):
      seen.append((path, ""))
  # checkouts first, so that the git folder of one is not named a second time
  for path, what in sorted(set(seen), key=lambda x: (not os.path.lexists(os.path.join(x[0], ".git")), x)):
    at, read, mark, keeps = os.path.relpath(path, folder), not what, "", ""
    if what == _DISK:
      keeps = "another disk is mounted at %s" % at
    elif read and time.monotonic() >= end:
      what, read = "not looked into", False
    elif what == _UNREAD:
      mark = _outline(path)
    elif read:
      if os.path.realpath(path) in commons:
        continue
      try:
        if _linked(path):
          what, keeps = "a worktree", _WORKTREE % at
        else:
          what, mark, common = _work(folder, path)
          commons.add(common)
      except (repos.GitError, OSError):
        what, read, mark = _UNREAD, False, _outline(path)
    if what:
      out.append(dict({"path": at, "what": what, "read": read, "mark": mark}, **({"keeps": keeps} if keeps else {})))
  return sizes, sorted(out, key=lambda p: p["path"])


def _digest(parts):
  return hashlib.sha1(repr(parts).encode("utf-8", "backslashreplace")).hexdigest()


def _file(path):
  """What tells that a file has changed."""
  try:
    info = os.lstat(path)
  except FileNotFoundError:
    return None
  return info.st_mode, info.st_size, info.st_mtime_ns


def _outline(top):
  """The mark of what cannot be read: all that can be seen of it."""
  out, todo = [], [top]
  while todo:
    path = todo.pop()
    try:
      info = os.lstat(path)
    except OSError:
      out.append((path,))
      continue
    out.append((path, info.st_mode, info.st_size, info.st_mtime_ns))
    if stat.S_ISDIR(info.st_mode) and info.st_dev == os.lstat(top).st_dev:
      try:
        todo += [os.path.join(path, n) for n in os.listdir(path)]
      except OSError:
        out.append((path, info.st_ctime_ns))
  return _digest(sorted(out))


def _within(url, at, top):
  """Is the address of a remote a path in the folder top, or one that is not there. Bundler's cache is a copy of a remote elsewhere."""
  if url.startswith("file://"):
    url = urllib.parse.unquote(url[len("file://"):])
    url = url[url.find("/"):] if "/" in url else url  # without a host
  elif "://" in url or ":" in url.split("/")[0]:
    return False
  path = os.path.realpath(os.path.join(at, os.path.expanduser(url)))
  return not _bundled(path) and (_same(path + os.sep).startswith(_same(os.path.realpath(top) + os.sep))
                                 or not any(os.path.lexists(path + end) for end in ("", ".git", ".bundle")))


def _work(top, d):
  """(what a repo in the folder top has that goes with that folder and is nowhere else, its mark, its git folder). d: its
  checkout, or a git folder that has none here."""
  bare = not os.path.lexists(os.path.join(d, ".git"))
  at = repos.locate(d)
  if not at:
    return "", "", ""  # an empty .git folder is no repo
  if at[2]:
    raise repos.GitError(at[2])
  gitdir, common = os.path.realpath(repos._gitdir(d)), at[1]
  conf = ["--git-dir=" + gitdir] + ([] if bare else ["--work-tree=" + d])  # none of the commands below runs a hook, as none writes
  git = lambda at, *args: repos.git(at, *(conf + list(args)))  # hands on the command, with the options as they are by then
  # a filter is a program that `status` would run, and this config is nobody's we know
  for name in git(d, "config", "--name-only", "-z", "--list").split("\0"):
    if name.startswith("filter."):
      driver = name[len("filter."):].rpartition(".")[0]
      if "=" in driver:
        raise repos.GitError("a filter that cannot be switched off")
      for key, value in (("clean", ""), ("smudge", ""), ("process", ""), ("required", "false")):
        conf += ["-c", "filter.%s.%s=%s" % (driver, key, value)]
  try:
    head = [git(d, "rev-parse", "--verify", "-q", "HEAD").strip()]
  except repos.GitError as e:
    if not e.silent:
      raise
    head = []  # no commit yet
  # of a checkout whose repo lies elsewhere only what it alone holds goes
  goes = _same(common + os.sep).startswith(_same(os.path.realpath(top) + os.sep))
  out, inside, outside, mirror = [], [], [], False
  for name in git(d, "remote").split("\n") if goes else []:
    if name:
      try:
        urls = git(d, "remote", "get-url", "--all", name).split("\n")
      except repos.GitError:
        urls = []  # the settings name it without an address, so it is none
      (inside if all(_within(u, d, top) for u in urls if u) else outside).append(name)
  if bare:
    mirror = any("+refs/*:refs/*" in repos.maybe(d, "config", "--get-all", "remote.%s.fetch" % n).split() for n in outside)
  remote = not goes or bool(outside)
  if goes:
    revs = ["--exclude=refs/" + n for n in ("stash", "notes/*", "prefetch/*", "original/*", "replace/*")] + ["--all"] + head
    revs += ["--not"] + ["--exclude=%s/*" % n for n in inside] + ["--remotes"]
  else:
    revs = head + ["--not", "--branches", "--tags", "--remotes"]
  n = 0 if mirror or not (head or goes) else int(git(d, "rev-list", "--count", *revs, "--"))
  if n:
    commits = "%d commit%s" % (n, "" if n == 1 else "s")
    out.append(commits + (", no remote" if not remote else " that its remote may not have" if bare else
                          " on no remote" if goes else " on no branch or remote"))
  elif not remote:
    out.append("no remote")
  counted = [head, repos.maybe(d, "symbolic-ref", "--quiet", "HEAD")]
  if goes:
    refs = git(d, "for-each-ref", "--format=%(objectname) %(refname)")
    stashes = git(d, "log", "-g", "--format=%H", "refs/stash", "--").split() if " refs/stash\n" in refs else []
    if stashes:
      out.append("%d stashes" % len(stashes) if len(stashes) > 1 else "a stash")
    counted += [refs, stashes]
  gem = os.path.basename(os.path.dirname(d)) == "gems" and os.path.basename(os.path.dirname(os.path.dirname(d))) == "bundler"
  if not bare:
    said = iter(git(d, "status", "--porcelain", "-z", "--untracked-files=all", "--ignore-submodules=dirty").split("\0"))
    changed = []
    for f in filter(None, said):
      changed.append(f)
      if f[0] in "RC":
        next(said, None)  # the name it had
    marked = [f for f in git(d, "ls-files", "-v", "-z").split("\0") if f and (f[0].islower() or f[0] == "S" and os.path.lexists(os.path.join(d, f[2:])))]
    # bundler writes the gemspec of a gem it checked out anew
    if changed and not (gem and all(f.startswith(" M ") and f.endswith(".gemspec") for f in changed)):
      out.append("edits in %d file%s" % (len(changed), "" if len(changed) == 1 else "s"))
    elif marked:
      out.append("files that status does not look at")  # comparing them would take the filters
    counted += [git(d, "ls-files", "-s", "-z"), [(f, _file(os.path.join(d, f[3:]))) for f in changed],
                [(f, _file(os.path.join(d, f[2:]))) for f in marked]]
  what = ", ".join(out) or ("all of it is on its remote" if goes and not gem else "")
  return what, _digest([what] + counted), common


def _found(d, goes, item):
  """Why a repo below an ignored name keeps a worktree: one that the question has not named, or that has changed since, or
  that no yes can let go. No time limit here."""
  found = look(d, goes, float("inf"))[1]
  keeps = [p["keeps"] for p in found if "keeps" in p]
  if keeps:
    return keeps[0]
  said = item.get("repos") or {}
  new = [p for p in found if not p["mark"] or said.get(p["path"]) != p["mark"]]
  if not new:
    return ""
  words = "a git repo has changed since the question: " if new[0]["read"] or new[0]["path"] in said else \
          "whether a git repo with work of its own is there cannot be told: "
  return words + ", ".join(p["path"] for p in new[:5]) + (" and %d more" % (len(new) - 5) if len(new) > 5 else "")


def say_size(n, whole=True):
  """"512 B", "48 KB", "7.3 MB", and "over 1.2 GB" when not all of it was counted."""
  units = ["B", "KB", "MB", "GB", "TB"]
  while round(n) >= 1000 and len(units) > 1:
    n /= 1000
    del units[0]
  words = ("%.1f %s" if units[0] != "B" and n < 9.95 else "%.0f %s") % (n, units[0])
  return words if whole else "over " + words


def expected(names, patterns):
  """(those of the ignored names that are on the list of `clean_ignored`, the rest), each in their order. A pattern without
  a slash is the name of a file or folder at any depth, one with a slash a path from the top; * and ? stop at a slash."""
  def on(name):
    parts = name.rstrip("/").split("/")
    for pattern in patterns:
      pattern = pattern.rstrip("/").replace("[", "[[]")  # only * and ? are more than they look
      if "/" in pattern:
        want = pattern.lstrip("/").split("/")
        if len(want) <= len(parts) and all(map(fnmatch.fnmatchcase, parts, want)):
          return True
      elif any(fnmatch.fnmatchcase(part, pattern) for part in parts):
        return True
    return False

  out = [], []
  for name in names:
    out[not on(name)].append(name)
  return out


def _said(e):
  return str(e) if isinstance(e, repos.GitError) else "%s: %s" % (type(e).__name__, e)


# the backup ------------------------------------------------------------
def _me(r):
  """Every address that is yours here, as a scan has them."""
  p = r["path"]
  where = [p] + [w for w in re.findall(r"^worktree (.+)$", repos.git(p, "worktree", "list", "--porcelain"), re.M) if os.path.isdir(w)]
  mine = [repos.maybe(d, "config", "--get-all", k + ".email") for d in where for k in ("user", "author", "committer")]
  mine += [os.environ.get(k, "") for k in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL", "EMAIL")]
  return sorted({e.lower() for e in " ".join(mine).split() + config.load().items("emails")})


def _tips(ids, graph):
  """Those of the ids that hold all of a graph, which is in the order of `rev-list --topo-order`."""
  out, taken = [], set()
  for oid in graph:
    if oid in ids and oid not in taken:
      taken |= repos._reach(graph, oid)
      out.append(oid)
  return out


def _loose(r, name):
  """The ids to keep of what only the reflog of the branch holds, when any of it is yours."""
  ids = _logged(_text(os.path.join(r["common"], "logs", "refs", "heads", name)))
  if not ids:
    return []
  there = landed._git(r["path"], "cat-file", "--batch-check", input="".join(i + "\n" for i in sorted(ids)).encode()).decode()
  ids = {line.split()[0] for line in there.splitlines() if line.split()[1] == "commit"}
  if not ids:
    return []
  # what an older backup holds goes with that one
  graph = {oid: parents for oid, *parents in _outside_trash(r, sorted(ids))}
  if not graph:
    return []
  yours = repos._yours(dict(r, me=_me(r)), sorted(ids & set(graph)))
  out, taken = [], set()
  for oid in graph:
    if oid in ids and oid not in taken:
      new = repos._reach(graph, oid) - taken
      taken |= new
      if new & yours:
        out.append(oid)
  return out


def _note(r, folder):
  return os.path.join(r["common"], "lidless", "trash", folder + ".json")


def _claim(r, now, note):
  """A folder in the trash that nobody else has, with its file written."""
  used = {ref[len(TRASH):].split("/")[0] for ref in repos.git(r["path"], "for-each-ref", "--format=%(refname)", TRASH).split("\n")}
  stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now))
  try:
    os.makedirs(os.path.dirname(_note(r, "")), mode=0o700, exist_ok=True)
    for n in itertools.count(1):
      folder = stamp + ("-%d" % n if n > 1 else "")
      if folder in used:
        continue
      try:
        fd = os.open(_note(r, folder), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
      except FileExistsError:
        continue
      try:
        with os.fdopen(fd, "w", encoding="ascii") as f:
          json.dump(note, f)
          f.flush()
          os.fsync(f.fileno())
      except OSError:
        _forget(r, folder)
        raise
      return folder
  except OSError as e:
    raise repos.GitError("no backup, as %s cannot be written: %s" % (_note(r, "*"), e.strerror))


def _forget(r, folder):
  """Take away the file of a backup that is not there."""
  try:
    os.remove(_note(r, folder))
  except OSError:
    pass


def _shell(*commands, before=""):
  """One line for sh, dash, bash or zsh. `before` stands in front of each git, to set its environment."""
  out = []
  for command in commands:
    held, words = [], []
    for w in command:
      if w.endswith("\n"):  # $(...) drops the new lines at the end, so a byte follows them, which comes off again
        held.append("v%d=%s && " % (len(held), _word(w + "_")))
        words.append('"${v%d%%_}"' % (len(held) - 1))
      else:
        words.append(_word(w))
    out.append("".join(held) + before + " ".join(["git"] + words))
  return " && ".join(out)


def quoted(w):
  """shlex.quote, and for zsh, to which a bare =ls is the path of ls."""
  return "'%s'" % w if w.startswith("=") and shlex.quote(w) == w else shlex.quote(w)


def _word(w):
  """Quoted for sh, dash, bash and zsh. What a line on a terminal loses or changes is left to their printf to write."""
  if glyphs.clean(w) == w:
    return quoted(w)
  # not as they are: ' ends the quotes, \ and % mean something to printf, a first - is an option, and to a shell one types
  # in ! is its history, also further on in the line after an odd "
  out = "".join(c if " " <= c <= "~" and c not in "'\"\\%!" and (n or c != "-") else "".join("\\%03o" % b for b in os.fsencode(c))
                for n, c in enumerate(w))
  return "\"$(printf '%s')\"" % out


def _adders(path, where, name, settings):
  """The git commands that write them to a config where the branch has none. --add, so nothing that is there can go."""
  return [("-C", path, "config") + where + ("--add", "branch.%s.%s" % (name, variable), value) for variable, value in settings]


def _undo(r, folder, name, oid, settings=()):
  """What a person can paste: the branch, and its settings only where there are none, since others may be nowhere else."""
  path = r["path"]
  out = _shell(("-C", path, "update-ref", "-m", repos.BY_LIDLESS, "refs/heads/" + name, oid, ""))
  if not settings:
    return out
  any_ = r"^branch\.%s\.[^.]*$" % re.sub(r"([][\\.*+?^$(){}|])", r"\\\1", name)
  return "%s && if %s >/dev/null; then printf '%%s\\n' %s; else %s; fi" % (
    out, _shell(("-C", path, "config", "--local", "--get-regexp", any_), before="LC_ALL=C "),
    _word("The branch is back. Its settings that are in the config now stay, those from before are in %s" % _note(r, folder)),
    _shell(*_adders(path, ("--local",), name, settings)))


def _edit(r, name, was, new, still=lambda: True):
  """Put the settings `new` in place of `was`. Gives "", or why nothing was changed: _OTHERS when others are there. The change
  is made on a copy, which goes in place under git's own lock on the config when nobody has written there meanwhile and
  still() holds."""
  path = os.path.realpath(os.path.join(r["common"], "config"))
  try:
    home = os.path.join(r["common"], "lidless")
    os.makedirs(home, mode=0o700, exist_ok=True)
    for f in os.listdir(home):  # what a killed one left
      if f.startswith(_COPY) and time.time() - os.lstat(os.path.join(home, f)).st_mtime > 3600:
        shutil.rmtree(os.path.join(home, f), ignore_errors=True)
    with tempfile.TemporaryDirectory(prefix=_COPY, dir=home) as top:  # not in /tmp: a config may hold a password
      copy = os.path.join(top, "config")
      for _ in range(9):
        with open(path, "rb") as f:
          text = f.read()
        with open(copy, "wb") as f:
          f.write(text)
        if _settings(r, name, "--file", copy) != was:
          return _OTHERS
        commands = [("-C", r["path"], "config", "--file", copy, "--remove-section", "branch." + name)] if was else []
        for command in commands + _adders(r["path"], ("--file", copy), name, new):
          code, said = _act(command[1], *command[2:])
          if code:
            return said or "git config failed"
        done = _swap(path, text, copy, still)
        if done is not None:
          return "" if done else _OTHERS
    return "somebody else keeps writing to %s" % path
  except OSError as e:
    return "cannot write %s: %s" % (e.filename or path, e.strerror)


def _swap(path, text, copy, still):
  """Put a copy in place of a config that still holds this text, as git does it. None when it does not, False when
  still() does not hold, asked under the lock."""
  with open(copy, "rb") as f:
    new = f.read()
  lock, mode = path + ".lock", stat.S_IMODE(os.stat(path).st_mode)
  fd, held = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), True
  try:
    with os.fdopen(fd, "wb") as f, open(path, "rb") as now:
      if now.read() != text:
        return None
      if not still():
        return False
      os.fchmod(f.fileno(), mode)
      f.write(new)
      f.flush()
      os.fsync(f.fileno())
    os.replace(lock, path)
    held = False
    return True
  finally:
    if held:
      os.remove(lock)


def _store(r, oid, message):
  """What puts a stash on top of the list. `git stash store` is this update-ref, but wants a checkout."""
  desk, message = _desk(r), message or "stash"
  if desk:
    return "-C", desk, "stash", "store", "-m", message, oid
  return "-C", r["path"], "update-ref", "--create-reflog", "-m", message, "refs/stash", oid


# removing --------------------------------------------------------------
def _result(item, why="", undo=""):
  """Without an undo nothing was done."""
  return {"item": item, "done": bool(undo), "why": why, "undo": undo}


def halts(result):
  """Is it a result after which no other stash of that repo may go: somebody else is at work in the list."""
  return not result["done"] and result["why"].startswith((_SWAPPED, _UNSURE))


def remove(r_path, items, now, near=()):
  """[{"item", "done", "why", "undo"}] in the order of the items. Stashes go first, as they are backed up together, and
  worktrees before branches. near: as of `check`."""
  items, out = list(items), {}
  stashes = [n for n, i in enumerate(items) if i["kind"] == "stash"]
  out.update(zip(stashes, _remove_stashes(r_path, [items[n] for n in stashes], now)))
  for n, i in sorted(enumerate(items), key=lambda x: x[1]["kind"] != "tree"):
    if n not in out:
      try:
        out[n] = _remove_tree(r_path, i, now, near) if i["kind"] == "tree" else _remove_branch(r_path, i, now)
      except Exception as e:  # nothing was removed yet: from then on those functions catch their own
        out[n] = _result(i, _said(e))
  return [out[n] for n in range(len(items))]


def _ignored(r, item):
  """The ignored names that would go with a worktree now, as `worktree` names them."""
  d, main = item["name"], item["main"]
  if main and os.path.realpath(repos._gitdir(main)) != r["common"]:
    main = ""  # a copy counts only in the main checkout, which stays
  return _goes(d, main, _links(d))


def _unnamed(names, item):
  new = sorted(set(names) - set(item.get("goes") or ()))
  more = " and %d more" % (len(new) - 5) if len(new) > 5 else ""
  return "new since the question: %s%s" % (", ".join(new[:5]), more) if new else ""


def _slug(d):
  """A folder as a part of a ref."""
  return re.sub(r"[^A-Za-z0-9]+", "-", os.path.basename(d))[:60].strip("-") or "tree"


def _hold(gitdir):
  """The locks without which no git commits, checks out or moves HEAD in a worktree: [(path, what tells it is ours)]"""
  held = []
  try:
    for name in ("index.lock", "HEAD.lock"):
      path = os.path.join(gitdir, name)
      fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
      held.append((path, _ours(os.fstat(fd))))
      os.close(fd)
  except OSError as e:
    _release(held)
    raise repos.GitError("another git is at work in it: %s: %s" % (os.path.basename(path), e.strerror))
  return held


def _ours(info):
  return info.st_dev, info.st_ino, info.st_mtime_ns  # a number that was freed is given out again at once on Linux


def _release(held):
  """Take away the locks that are still ours. git takes them along with the folder it has removed."""
  for path, ours in held:
    try:
      if _ours(os.lstat(path)) == ours:
        os.remove(path)
    except OSError:
      pass


_KEPT = "; a backup is in the trash"


def _unmake(r, folder, refs, same):
  """Take away the backup of a worktree that was not touched, if same() says it still holds all that the backup does.
  Gives what is to be said."""
  try:
    if same() and not _transact(r["path"], [("delete", ref, oid) for ref, oid in refs]):
      _forget(r, folder)
      return ""
  except Exception:
    pass
  return _KEPT


def _undo_tree(path, d, branch, oid):
  """The command that makes it again: on its branch where that is still on the commit and free, else detached."""
  add = ("-C", path, "worktree", "add")
  alone = _shell(add + ("--detach", "--", d, oid))
  if not branch:
    return alone
  # no " around $(...): in there the bash of macOS reads a ! in quotes as its history
  return 'if [ x$(%s) = x%s ]; then { %s; } || { %s; }; else %s; fi' % (
    _shell(("-C", path, "rev-parse", "--verify", "-q", "refs/heads/" + branch)), oid, _shell(add + ("--", d, branch)), alone, alone)


def _remove_tree(r_path, item, now, near):
  why, r, base, exact = _judge(r_path, item, now, near)
  why = why or _weaker(item, exact)
  if why:
    return _result(item, why)
  path, d, oid, branch = r["path"], item["name"], item["oid"], item["branch"]
  gitdir = repos._gitdir(d)
  goes = _ignored(r, item)
  why = _unnamed(goes, item) or _found(d, goes, item)
  if why:
    return _result(item, why)
  loose, slug = _left(d, gitdir, oid), _slug(d)
  folder = _claim(r, now, {"kind": "tree", "name": slug, "oid": oid, "path": d, "branch": branch, "goes": goes})
  top = TRASH + folder
  backup = "%s/tree/%s" % (top, slug)
  refs = [(backup, oid)] + [("%s/reflog/%s" % (top, i), i) for i in loose]
  same = lambda: not _moved(d, item) and _left(d, gitdir, oid) == loose
  on = [("verify", "refs/heads/" + branch, oid)] if branch else []
  why = _transact(path, [("create",) + ref for ref in refs] + [("verify",) + base] + on, lambda: "" if same() else "it has moved since")
  if why:
    if backup not in _open(path)["refs"]:
      _forget(r, folder)
      return _result(item, why)
    return _result(item, why + _KEPT)
  held = []
  try:
    try:  # everything once more, now that no git can commit or check out in there
      held = _hold(gitdir)
      why, _, _, exact = _judge(r_path, item, now, near, ours=True)
      why = why or _weaker(item, exact) or ("" if same() else "it has moved since")
      if not why:  # the repos in there last: nothing holds them back
        goes = _ignored(r, item)
        why = _unnamed(goes, item) or _found(d, goes, item) or _unnamed(_ignored(r, item), item)  # that look may take seconds
    except Exception as e:
      why = _said(e)
    if why:
      return _result(item, why + _unmake(r, folder, refs, same))
    undo = _undo_tree(path, d, branch, oid)
    code, said = _act(path, "-c", "status.showUntrackedFiles=normal", "worktree", "remove", "--", d)
    if not code:  # they are gone with its folder, and what has their names now is another's
      held = []
    return _removed(item, d, gitdir, code, said, undo)
  finally:
    _release(held)


def _removed(item, d, gitdir, code, said, undo):
  """What is so after git was asked to remove a worktree, whatever it says."""
  listed = os.path.isdir(gitdir)
  if code and listed:
    now = repos._read(os.path.join(gitdir, "gitdir"))
    now = now and os.path.realpath(os.path.join(gitdir, os.path.dirname(now)))  # may be relative, from git 2.48 on
    if now and now != d and os.path.exists(now):
      return _result(item, "it was moved to %s, so nothing was removed%s" % (now, _KEPT))
  if not os.path.lexists(d):
    return _result(item, "git still lists it: git worktree remove takes it off the list" if listed else "", undo)
  if not code:
    return _result(item, "there is something in its folder again", undo)
  if code < 0:
    why = "git was killed: part of it may be gone, look in %s" % d
  elif listed and os.path.isfile(os.path.join(d, ".git")):
    why = said or "git did not remove it"
  else:  # git takes it off its list even when it cannot delete all
    why = "git stopped half way: part of it is left in %s, and git no longer knows it as a worktree; %s" % (d, said)
  return _result(item, why + _KEPT)


def _remove_branch(r_path, item, now):
  why, r, base, exact = _judge(r_path, item, now)
  why = why or _weaker(item, exact)
  if why:
    return _result(item, why)
  path, name, oid = r["path"], item["name"], item["oid"]
  ref, loose, settings = "refs/heads/" + name, _loose(r, name), _settings(r, name)
  folder = _claim(r, now, {"kind": "branch", "name": name, "oid": oid, "settings": settings})
  top = TRASH + folder
  backup = "%s/branch/%s" % (top, name)

  def between():  # nobody can move the branch now, but a checkout or an upstream asks for no lock
    return _free(_open(path), name, oid, r["data"]) or ("" if _loose(r, name) == loose else "it has moved since")

  why = _transact(path, [("create", backup, oid)] + [("create", "%s/reflog/%s" % (top, i), i) for i in loose]
                  + [("verify",) + base, ("delete", ref, oid)], between)
  if why:  # a git that was killed may have come to the end all the same
    try:
      refs = _open(path)["refs"]
    except Exception as e:
      return _result(item, "%s; whether it is gone is not known, as the repo cannot be read: %s" % (why, _said(e)))
    if ref in refs or backup not in refs:
      if backup not in refs:
        _forget(r, folder)
      return _result(item, why)
  undo = _undo(r, folder, name, oid, settings)
  try:
    held = _held(r, name, oid)
    if held:  # checked out in the moment between the last look and the end
      back = _transact(path, [("create", ref, oid)])
      if back:
        return _result(item, held + "; and putting it back failed: " + back, undo)
      return _result(item, held + "; it was put back, with a new reflog: a backup%s is in the trash" % (" with your commits of the old one" if loose else ""))
    left = _unset(r, name, settings)
    return _result(item, "; ".join(filter(None, (why, left))), _undo(r, folder, name, oid) if left else undo)
  except Exception as e:
    return _result(item, "; ".join(filter(None, (why, _said(e)))), undo)


def _unset(r, name, settings):
  """Take away the settings of a branch that is gone. Gives what is left to know, or ""."""
  if not settings:
    return ""
  # git makes a branch first and its settings after, so one that is not there now writes them after this. One quick question
  # only, since a git that wants to write there meanwhile gives up
  ref = "refs/heads/" + name
  why = _edit(r, name, settings, [], lambda: ref not in repos.git(r["path"], "for-each-ref", "--format=%(refname)", ref).split("\n"))
  if why == _OTHERS:
    return "its settings stay in the config, as somebody has changed them or made the branch again"
  return "its settings stay in the config: " + why if why else ""


def _remove_stashes(r_path, items, now):
  out, ready = [None] * len(items), []
  for n, item in enumerate(items):
    try:
      why, r, base, exact = _judge(r_path, item, now)
      why = why or _weaker(item, exact)
      if not why:
        listed = _stashes(r)
        place = _place(listed, item["oid"], item.get("message"), item["name"])
        if place is None:
          raise repos.GitError("it is gone already")
        message = listed[place][2]
        folder = _claim(r, now, {"kind": "stash", "name": item["oid"], "oid": item["oid"], "message": message})
        ref = "%s%s/stash/%s" % (TRASH, folder, item["oid"])
        why = _transact(r["path"], [("create", ref, item["oid"]), ("verify",) + base], lambda: _busy(r))
        if why and ref not in _open(r["path"])["refs"]:
          _forget(r, folder)
      if why:
        out[n] = _result(item, why)
      else:
        ready.append((n, item, r, message, (folder, ref)))
    except Exception as e:
      out[n] = _result(item, _said(e))
  if not ready:
    return out
  stop = ""
  try:  # the highest number first, so that the others keep theirs
    listed = _stashes(ready[0][2])
    ready.sort(key=lambda x: -1 if _place(listed, x[1]["oid"], x[3]) is None else _place(listed, x[1]["oid"], x[3]), reverse=True)
  except Exception as e:
    stop = _said(e)
  for n, item, r, message, backup in ready:
    why, undo = stop, ""
    if not stop:
      try:
        undo = _shell(_store(r, item["oid"], message))
        why, stop = _drop(r, item["oid"], message)
      except Exception as e:
        why = stop = _said(e)
    if why:
      _take_back(r, item["oid"], message, *backup)
    out[n] = _result(item, why, "" if why else undo)
  return out


def _take_back(r, oid, message, folder, ref):
  """Remove the backup of a stash that is still in the list. In doubt it stays, and it comes again when another session
  drops the stash meanwhile."""
  there = lambda: _place(_stashes(r), oid, message) is not None
  try:
    if _transact(r["path"], [("delete", ref, oid)], lambda: "" if there() else "it is gone"):
      return
    try:
      stays = there()
    except Exception:
      stays = False
    if stays:
      _forget(r, folder)
    else:
      _transact(r["path"], [("create", ref, oid)])
  except Exception:
    pass


def _drop(r, oid, message):
  """Drop one stash by its id and message, though git takes only a number. (why it stays or "", why to stop there or "")"""
  before = _stashes(r)
  ids, place = [s[0] for s in before], _place(before, oid, message)
  if place is None:
    return "it is gone already", ""
  why = _busy(r)  # a `git stash pop` names a number too
  if why:
    return why, ""
  if len(ids) == 1:  # the last one is a ref like any other, so git can check the id itself
    why = _transact(r["path"], [("delete", "refs/stash", oid)])
    return "" if why == _KILLED and oid not in [s[0] for s in _stashes(r)] else why, ""
  desk = _desk(r)
  if not desk:
    return _NO_DESK, ""
  code, said = _act(desk, "stash", "drop", "stash@{%d}" % place)
  dropped = _DROPPED.search(said)
  dropped = dropped[1] if dropped else ""
  try:
    after = [s[0] for s in _stashes(r)]
  except Exception as e:
    why = _UNSURE + _said(e)
    return why, why
  if dropped == oid or code <= 0 and not dropped and after.count(oid) < ids.count(oid):
    return "", ""
  # another session has moved the list, and what went instead comes back: by git's word, or if it was killed before
  # it said one, by what is missing. Else that was somebody else's doing
  wrong = [dropped] if dropped else [i for i in Counter(ids) - Counter(after) if i != oid] if code < 0 else []
  if not wrong:
    if oid not in after:
      return "it is gone already", ""
    said = said or (_KILLED if code < 0 else "git stash drop did nothing")
    return said if after == ids else "another session changed the stashes at this moment: " + said, ""
  messages, failed = {i: said for i, _, said in before}, []
  for i in wrong:
    if i not in after:
      command = _store(r, i, messages.get(i) or repos.maybe(r["path"], "log", "-1", "--format=%s", i, "--"))
      if _act(command[1], *command[2:])[0] or i not in [s[0] for s in _stashes(r)]:
        failed.append(_shell(command))
  why = _SWAPPED + ("could not be put back: " + "; ".join(failed) if failed else "was put back on top")
  return why, why


# the trash -------------------------------------------------------------
def _when(folder):
  """When a folder was made, None when its name does not say."""
  m = _FOLDER.fullmatch(folder)
  try:
    return calendar.timegm(time.strptime(m[1], "%Y%m%d-%H%M%S")) if m else None
  except ValueError:
    return None


def _trash(r):
  folders = {}
  for ref, oid in r["refs"].items():
    if ref.startswith(TRASH):
      folder, kind, name = (ref[len(TRASH):].split("/", 2) + ["", ""])[:3]
      folders.setdefault(folder, []).append((kind == "reflog", kind, name, oid, ref))
  out = []
  for folder, found in folders.items():
    found.sort()
    loose = [f for f in found if f[0]]
    for n, (_, kind, name, oid, ref) in enumerate([f for f in found if not f[0]] or loose):
      with_it = [] if kind == "reflog" else loose if not n else []
      out.append({"repo": r["path"], "folder": folder, "kind": kind, "name": name, "oid": oid, "at": _when(folder),
                  "refs": [[ref, oid]] + [[f[4], f[3]] for f in with_it]})
  # of one second the last one has the highest number
  return sorted(out, key=lambda e: (-(e["at"] or 0), -int(e["folder"][16:] or 1) if e["at"] else 0, e["folder"], e["kind"], e["name"]))


def trash(r_path):
  """[{"repo", "folder", "kind", "name", "oid", "at", "age": seconds, "message": of a stash, "path" and "branch": of a
  worktree, "refs": [[ref, id]]}], the newest first. The first ref is the thing itself, the rest is from its reflog, and "loose" the number of commits that no other ref but
  those of the trash holds, None when it cannot be told. at and age are None when the folder was not named by lidless."""
  if not repos.git(r_path, "for-each-ref", "--count=1", TRASH):
    return []  # most repos have none, and the rest takes more than one git
  now, r = time.time(), _open(r_path)
  found = _trash(r)
  loose = _only_there(r, found)
  out = []
  for e, n in zip(found, loose):
    note = _kept(r, e) if e["kind"] in ("stash", "tree") else {}
    out.append(dict(e, age=None if e["at"] is None else max(0, now - e["at"]), message=note.get("message", ""),
                    path=note.get("path", ""), branch=note.get("branch", ""), loose=n))
  return out


def _only_there(r, entries):
  """For each entry how many commits of its reflog are on no ref outside the trash, those of the branch itself aside."""
  tips = [[oid for ref, oid in e["refs"] if ref.split("/")[4:5] == ["reflog"]] for e in entries]
  if not any(tips):
    return [0] * len(entries)
  ids = sorted({oid for e, found in zip(entries, tips) if found for _, oid in e["refs"]})
  try:
    lines = _outside_trash(r, ids)
  except repos.GitError:
    return [None if found else 0 for found in tips]
  graph = {oid: parents for oid, *parents in lines}
  own = lambda e: set() if e["kind"] == "reflog" else repos._reach(graph, e["oid"])
  return [len(set().union(*(repos._reach(graph, oid) for oid in found)) - own(e)) for e, found in zip(entries, tips)]


def _outside_trash(r, ids):
  """[[id, *parents]] of the commits below these that only the trash holds, if any ref. A detached HEAD may move on."""
  said = landed._git(r["path"], "rev-list", "--topo-order", "--parents", "--stdin", "--not", "--exclude=refs/lidless/*", "--glob=refs/*",
                     input="".join(i + "\n" for i in ids).encode()).decode()
  return [line.split() for line in said.split("\n") if line]


def _find(r, entry):
  """An entry as it is now, or None."""
  same = lambda e: all(e[k] == entry[k] for k in ("folder", "kind", "name", "oid"))
  return next(filter(same, _trash(r)), None)


def empty(r_path, entries, now):
  """Remove these entries of `trash` for good, but none of the last 30 days. Results as of `remove`, without an undo."""
  out = []
  for entry in entries:
    try:
      r = _open(r_path)
      e = _find(r, entry)
      if not e:
        why = "it is not in the trash"
      elif e["at"] is None:
        why = "its age is not known, as lidless did not make its folder"
      elif now - e["at"] <= KEEP_S:
        why = "it is not older than 30 days"
      else:
        why = _transact(r["path"], [("delete", ref, oid) for ref, oid in e["refs"]])
        if not why and not any(x["folder"] == e["folder"] for x in _trash(_open(r_path))):
          _forget(r, e["folder"])
    except Exception as err:
      why = _said(err)
    out.append({"item": entry, "done": not why, "why": why, "undo": ""})
  return out


def _kept(r, e):
  """What the file of an entry says: {} when it cannot be read or is of something else."""
  try:
    note = json.loads(_text(_note(r, e["folder"])))
    ok = all(note[k] == e[k] for k in ("kind", "name", "oid")) and all(
      isinstance(k, str) and isinstance(v, str) for k, v in note.get("settings", [])) and all(
      isinstance(note.get(k, ""), str) for k in ("message", "path", "branch"))
    return note if ok else {}
  except (repos.GitError, ValueError, KeyError, TypeError):
    return {}


def restore(r_path, entry):
  """Put an entry of `trash` back, {"item", "done", "why", "undo": ""}. It stays in the trash too. A stash comes back on
  top of the list, the only place git has for it. Settings that are in the config by now stay as they are. A worktree is
  made again in its folder, on its branch where that is still on the commit and free, else detached; its post-checkout
  hook runs, and ignored files do not come back."""
  try:
    r = _open(r_path)
    e = _find(r, entry)
    why, done = _restore(r, e) if e else ("it is not in the trash", False)
  except Exception as err:
    why, done = _said(err), False
  return {"item": entry, "done": done, "why": why, "undo": ""}


def _restore(r, e):
  """(why not, or what is left to know, was it done)"""
  path, name, oid, note = r["path"], e["name"], e["oid"], _kept(r, e)
  lost = "" if note else "but the file with its %s cannot be read" % ("message" if e["kind"] == "stash" else "settings")
  if e["kind"] == "stash":
    if oid in [s[0] for s in _stashes(r)]:
      return "it is in the list of stashes", False
    command = _store(r, oid, note.get("message") or repos.maybe(path, "log", "-1", "--format=%s", oid, "--"))
    code, said = _act(command[1], *command[2:])
    ok = not code and oid in [s[0] for s in _stashes(r)]
    return (lost, True) if ok else (said or "git did not take it", False)
  if e["kind"] == "tree":
    return _restore_tree(r, e, note)
  if e["kind"] != "branch":
    return "it is a commit of a reflog: git branch <name> %s" % oid, False
  ref = "refs/heads/" + name
  if ref in r["refs"]:
    return "there is a branch %s again" % name, False

  file, others = note.get("settings", []), []

  def between():  # nobody can make the branch now; killed here, a second time does the rest
    if note and _settings(r, name) != file:
      why = _edit(r, name, [], file)
      if why != _OTHERS:
        return why
      others.append("its settings that are in the config now stay, those from before are in %s" % _note(r, e["folder"]))
    return ""

  why = _transact(path, [("verify", e["refs"][0][0], oid), ("create", ref, oid)], between)
  return (why, False) if why else ("; ".join([lost] * bool(lost) + others), True)


def _restore_tree(r, e, note):
  oid, d, branch = e["oid"], note.get("path", ""), note.get("branch", "")
  if not os.path.isabs(d):
    return "the file with its folder cannot be read: git worktree add --detach <folder> %s" % oid, False
  if os.path.lexists(d) and (os.path.islink(d) or not os.path.isdir(d) or os.listdir(d)):
    return "its folder is not free: %s" % d, False
  ref, off = "refs/heads/" + branch, ""
  if branch:
    off = "it is gone" if ref not in r["refs"] else "it has moved" if r["refs"][ref] != oid else _held(r, branch, oid)
  on = branch if not off else ""
  def add(on):
    code, said = _act(r["path"], "worktree", "add", *(("--", d, on) if on else ("--detach", "--", d, oid)))
    at = repos.locate(d)
    return code, said, bool(at) and at[1] == r["common"] and not _moved(d, {"branch": on, "oid": oid})

  code, said, made = add(on)
  if on and not made and not os.path.lexists(os.path.join(d, ".git")):
    on, off = "", "git would not check it out there"
    code, said, made = add(on)
  if not made:
    return said or "git did not make it", False
  where = "it is on the branch " + on if on else "it is detached" + (", not on %s: %s" % (branch, off) if branch else "")
  return "; ".join([where, "ignored files do not come back"] + ["git said: " + said] * bool(code)), True
