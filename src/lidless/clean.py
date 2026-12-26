"""Removes branches and stashes that have landed, each with a backup and a way back. The one file that writes to a repo.

The worst fault is to lose what is nowhere else, so in doubt an item stays, with a sentence that says why. `candidates`
picks from what a scan has shown; `remove` believes none of it and asks git again, item by item, right before the act.
It never pushes, fetches or runs gc, and the hooks of the repo run as they are: one that says no keeps the item.

An item is {"repo", "kind": "branch" | "stash", "name", "oid", "why": the proof in words, "exact": False when only every
file version was found on the base}. What was done comes back as {"item", "done", "why", "undo"}: why it stayed, or what
is left to know, and a command that puts it back.

The trash is refs, which gc leaves alone, one folder for each item:

  refs/lidless/trash/<yyyymmdd-hhmmss>/<kind>/<name, or the id of a stash>    UTC, with -2 and so on when it is taken
  refs/lidless/trash/<yyyymmdd-hhmmss>/reflog/<id>                            what only the reflog of the branch held

Beside it lies <git dir>/lidless/trash/<yyyymmdd-hhmmss>.json with the branch's settings or the stash's message. That is a
file and not the reflog of the backup, since gc expires reflogs. Making it also claims the folder.
"""
import calendar
import itertools
import json
import os
import re
import shlex
import subprocess
import time
from collections import Counter

from . import config, github, landed, repos

FETCHED_S = 86400  # a proof is only as good as the last look at the remote
KEEP_S = 30 * 86400
TRASH = "refs/lidless/trash/"
_FOLDER = re.compile(r"(\d{8}-\d{6})(?:-\d+)?")
_SEEN = re.compile(r"([0-9a-f]+)\t(?:not-for-merge)?\tbranch '(.*)' of (.*)")
_DROPPED = re.compile(r"^Dropped .*\(([0-9a-f]{40,64})\)$", re.M)


def candidates(rs):
  """What may go, from repo dicts with the answers on them. `clear` is not enough: a new branch has it too."""
  out = []
  for r in rs:
    if r["error"]:
      continue
    used = {t["branch"] for t in r["trees"]}
    for b in r["branches"]:
      if b["oid"] and not (b["tree"] or b["name"] in used or b["held"] or b["files"] or repos.trunk(r, b["name"])):
        p = b["merged"]
        if p and p["oid"] == b["oid"] and p["base"] in r["origin"]:
          out.append(_item(r, b, "merged in #%d" % p["number"], True))
        elif repos.on_remote(b["landed"]):
          out.append(_item(r, b, _words(b["landed"]), b["landed"]["kind"] != "content"))
    out += [_item(r, s, _words(s["landed"]), s["landed"]["kind"] != "content") for s in r["stashes"] if s["oid"] and repos.on_remote(s["landed"])]
  return out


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


def _act(d, *args):
  """(did it work, all it said)"""
  p = _start(d, *args, stdin=subprocess.DEVNULL)
  said = os.fsdecode(p.communicate()[0]).strip()
  return p.returncode == 0, said


def _transact(path, commands, between=lambda: ""):
  """Do all of [(verb, ref, id)] or nothing. between runs while git holds the locks, and stops it with a reason.
  Gives "" or why nothing was done."""
  p = _start(path, "update-ref", "-z", "-m", "lidless", "--stdin", stdin=subprocess.PIPE)
  said = []

  def tell(*words):
    try:
      p.stdin.write(b"".join(os.fsencode(w) + b"\0" for w in words))
      p.stdin.flush()
    except OSError:
      pass  # it has stopped, and what it said tells why

  def heard(answer):
    for line in p.stdout:
      line = os.fsdecode(line).strip()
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


def _open(path):
  """What git says about a clone right now, as much of the dict of a scan as is needed here."""
  at = repos.locate(os.path.realpath(path))
  if not at or at[2]:
    raise repos.GitError(at[2] if at else "no git repo in %s" % path)
  r = repos.new_repo(at[0])
  p, r["common"] = r["path"], at[1]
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


def _settings(r, name):
  """[[variable, value]] of branch.<name>.* in the config of the clone, in their order."""
  out = []
  for key, value in _config(r["path"], "--local"):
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


def _held(r, name, oid):
  """Why a checkout still needs the branch, or "". A disk that ignores case lets one be checked out as another."""
  names, like = {b["name"] for b in r["branches"]}, ("refs/heads/" + name).casefold()
  for folder in _folders(r["common"]):
    at = lambda f: os.path.join(folder, f)
    where = "the clone itself" if folder == r["common"] else "worktree %s" % os.path.basename(folder)
    if _text(at("HEAD")).rstrip("\n").casefold() == "ref: " + like:
      return "checked out in %s" % where
    state, held, _ = repos.unfinished(folder, names)
    if like in {("refs/heads/" + h).casefold() for h in held}:
      return "the %s in %s will return to it" % (state["doing"], where)
    if like in _text(at("rebase-merge/update-refs")).casefold().split("\n"):
      return "the rebase in %s will move it" % where
    if oid in _text(at("MERGE_HEAD")).split():
      return "the merge of it in %s is not finished" % where
  if "branch " + like in repos.git(r["path"], "worktree", "list", "--porcelain").casefold().split("\n"):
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
  if any(b["name"] != name and b["name"].casefold() == name.casefold() for b in r["branches"]):
    return "another branch has this name but for upper and lower case"  # one file for both on some disks
  if name.casefold() in repos.TRUNK or name in r["defaults"].values() or name == data["default"]:
    return "it is a trunk"
  if not r["defaults"].get(r["home"]) and not data["default"]:
    return "the default branch of %s is not known: git remote set-head %s --auto" % (r["home"], r["home"])
  if ref in r["ups"]:
    return "%s tracks it as its upstream" % r["ups"][ref][len("refs/heads/"):]
  return _held(r, name, oid)


def _stashes(r):
  """[(id, [parents], message)], the newest first, so the place is the number."""
  if not repos.git(r["path"], "for-each-ref", "refs/stash") or not _text(os.path.join(r["common"], "logs", "refs", "stash")):
    return []
  lines = repos.git(r["path"], "log", "-g", "--format=%H%x00%P%x00%gs", "refs/stash", "--").rstrip("\n").split("\n")
  return [(oid, parents.split(), said) for oid, parents, said in (line.split("\0") for line in lines)]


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


def _seen(r, now):
  """The branches of the remote that a fetch of the last day has seen exactly where this clone has them. The time of
  FETCH_HEAD alone says little: one of another remote, of a single branch or that failed writes it too."""
  out = set()
  for folder in _folders(r["common"]):
    path = os.path.join(folder, "FETCH_HEAD")
    try:
      age = now - os.path.getmtime(path)
    except (FileNotFoundError, NotADirectoryError):
      continue
    except OSError as e:
      raise repos.GitError("cannot read %s: %s" % (path, e.strerror))
    if -60 <= age < FETCHED_S:  # the clocks of a disk and of the machine may differ a little
      for m in filter(None, map(_SEEN.fullmatch, _text(path).split("\n"))):
        if r["origin"].get(m[2]) == m[1] and _plain(m[3]) == _plain(r["url"]):
          out.add(m[2])
  return out


def _swept(r):
  """Does a remote write to where the trash is: a fetch that prunes would empty it."""
  for key, value in _config(r["path"]):
    if key.startswith("remote.") and key.endswith(".fetch") and not value.startswith("^"):
      to, star, _ = value.partition(":")[2].partition("*")
      if to and (TRASH.startswith(to) if star else to.startswith(TRASH)) or to.startswith("refs/lidless/"):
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


def _landed(r, item, data, now):
  """(why it has not landed or "", (ref, id) of the base that has it). Never from what lidless kept of its own proofs;
  that GitHub merged this very commit stays true, so there the last answer will do."""
  if repos.git(r["path"], "rev-parse", "--is-shallow-repository").strip() != "false":
    return "the clone is shallow, so nothing can be shown", None
  if _swept(r):
    return "a remote of this clone fetches into refs/lidless, where the backup would be", None
  seen, oid, prefix = _seen(r, now), item["oid"], r["home"] + "/"
  bases = [b for b in landed.bases(dict(r, branches=[])) if not b[2] and b[0][len(prefix):] in seen]
  if not bases:
    return "no fetch of the last 24 hours saw the trunk of %s as it is here: fetch first" % r["home"], None
  if item["kind"] == "stash":
    parents = next(p for o, p, _ in _stashes(r) if o == oid)
    proof, new = landed.prove_stashes(r["path"], [(oid, parents)], bases).get(oid), False
  else:
    proof = landed.prove(r["path"], [oid], bases).get(oid)
    new = bool(proof) and proof["kind"] == "ancestor" and _unborn(r, oid, bases)
    if not proof or new:
      for p in data["branches"].get(item["name"], []) + data["commits"].get(oid, []):
        if p["oid"] == oid and p["base"] in seen and github._proof(r, data, p):
          return "", ("refs/remotes/" + prefix + p["base"], r["origin"][p["base"]])
  if new:
    return "nothing shows that it was merged: it may be new", None
  if not proof:
    return "nothing shows that it has landed in %s" % " or ".join(b[0] for b in bases), None
  return "", next(("refs/remotes/" + name, at) for name, at, _ in bases if name == proof["base"])


def _judge(path, item, now):
  """(why it stays or "", the repo, the base that has it)"""
  r = _open(path)
  data = github._NOTHING
  if item["kind"] == "branch":
    data = github.known([r]).get(r["path"]) or data
    why = _free(r, item["name"], item["oid"], data)
  elif item["kind"] == "stash":
    listed = _stashes(r)
    why = "" if item["oid"] in [s[0] for s in listed] else "it is gone already"
    if "refs/stash" in r["links"]:
      why = "refs/stash is a symbolic ref"
    elif not why and len(listed) > 1 and not _desk(r):
      why = "git stash wants a checkout, and this bare clone has none"
  else:
    why = "only branches and stashes can go"
  base = None
  if not why:
    why, base = _landed(r, item, data, now)
  return why, r, base


def check(r_path, item, now):
  """"" when it may go, or why it stays. Of the item only its kind, name and id are used."""
  try:
    return _judge(r_path, item, now)[0]
  except Exception as e:  # not read is not safe
    return _said(e)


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


def _loose(r, name):
  """The ids to keep of what only the reflog of the branch holds, when any of it is yours."""
  ids = set()
  for line in _text(os.path.join(r["common"], "logs", "refs", "heads", name)).split("\n"):
    ids |= {oid for oid in line.split(" ", 2)[:2] if repos._OID.fullmatch(oid) and oid.strip("0")}
  if not ids:
    return []
  there = landed._git(r["path"], "cat-file", "--batch-check", input="".join(i + "\n" for i in sorted(ids)).encode()).decode()
  ids = {line.split()[0] for line in there.splitlines() if line.split()[1] == "commit"}
  if not ids:
    return []
  # what an older backup holds goes with that one
  lines = landed._git(r["path"], "rev-list", "--topo-order", "--parents", "--stdin", "--not", "--exclude=refs/lidless/*", "--all",
                      input="".join(i + "\n" for i in sorted(ids)).encode()).decode().split("\n")
  graph = {oid: parents for oid, *parents in (line.split() for line in lines if line)}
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


def _shell(*commands):
  return " && ".join(" ".join(map(shlex.quote, ("git",) + c)) for c in commands)


def _setters(path, name, settings):
  """The git commands that write them back. The first of each replaces what is there, so doing it twice is fine."""
  out, seen = [], set()
  for variable, value in settings:
    out.append(("-C", path, "config", "--local", "--add" if variable in seen else "--replace-all", "branch.%s.%s" % (name, variable), value))
    seen.add(variable)
  return out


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


def remove(r_path, items, now):
  """[{"item", "done", "why", "undo"}] in the order of the items. Stashes go first, as they are backed up together."""
  items, out = list(items), {}
  stashes = [n for n, i in enumerate(items) if i["kind"] == "stash"]
  out.update(zip(stashes, _remove_stashes(r_path, [items[n] for n in stashes], now)))
  for n, i in enumerate(items):
    if n not in out:
      try:
        out[n] = _remove_branch(r_path, i, now)
      except Exception as e:  # nothing was removed yet: from then on that function catches its own
        out[n] = _result(i, _said(e))
  return [out[n] for n in range(len(items))]


def _remove_branch(r_path, item, now):
  why, r, base = _judge(r_path, item, now)
  if why:
    return _result(item, why)
  path, name, oid = r["path"], item["name"], item["oid"]
  ref, loose, settings = "refs/heads/" + name, _loose(r, name), _settings(r, name)
  folder = _claim(r, now, {"kind": "branch", "name": name, "oid": oid, "settings": settings})
  top = TRASH + folder

  def between():  # nobody can move the branch now, but a checkout asks for no lock
    return _held(r, name, oid) or ("" if _loose(r, name) == loose else "it has moved since")

  why = _transact(path, [("create", "%s/branch/%s" % (top, name), oid)] + [("create", "%s/reflog/%s" % (top, i), i) for i in loose]
                  + [("verify",) + base, ("delete", ref, oid)], between)
  undo = _shell(("-C", path, "update-ref", ref, oid, ""), *_setters(path, name, settings))
  try:
    if why:  # a git that was killed may have come to the end all the same
      refs = _open(path)["refs"]
      if ref in refs or "%s/branch/%s" % (top, name) not in refs:
        if "%s/branch/%s" % (top, name) not in refs:
          _forget(r, folder)
        return _result(item, why)
    why = _held(r, name, oid)
    if why:  # checked out in the moment between the last look and the end
      back = _transact(path, [("create", ref, oid)])
      return _result(item, why + "; and putting it back failed: " + back, undo) if back else _result(item, why)
    return _result(item, _unset(r, name, settings), undo)
  except Exception as e:
    return _result(item, _said(e), undo)


def _unset(r, name, settings):
  """Take away the settings of a branch that is gone. Gives what is left to know, or ""."""
  if not settings:
    return ""
  if "refs/heads/" + name in _open(r["path"])["refs"] or _settings(r, name) != settings:
    return "its settings stay in the config, as somebody has changed them or made the branch again"
  ok, said = _act(r["path"], "config", "--local", "--remove-section", "branch." + name)
  return "" if ok else "its settings stay in the config: " + said


def _remove_stashes(r_path, items, now):
  out, ready = [None] * len(items), []
  for n, item in enumerate(items):
    try:
      why, r, base = _judge(r_path, item, now)
      if not why:
        message = next(said for oid, _, said in _stashes(r) if oid == item["oid"])
        folder = _claim(r, now, {"kind": "stash", "name": item["oid"], "oid": item["oid"], "message": message})
        ref = "%s%s/stash/%s" % (TRASH, folder, item["oid"])
        why = _transact(r["path"], [("create", ref, item["oid"]), ("verify",) + base])
        if why and ref not in _open(r["path"])["refs"]:
          _forget(r, folder)
      if why:
        out[n] = _result(item, why)
      else:
        ready.append((n, item, r, message))
    except Exception as e:
      out[n] = _result(item, _said(e))
  if not ready:
    return out
  stop = ""
  try:  # the highest number first, so that the others keep theirs
    places = [oid for oid, _, _ in _stashes(ready[0][2])]
    ready.sort(key=lambda x: places.index(x[1]["oid"]) if x[1]["oid"] in places else -1, reverse=True)
  except Exception as e:
    stop = _said(e)
  for n, item, r, message in ready:
    why, undo = stop, ""
    if not stop:
      try:
        undo = _shell(_store(r, item["oid"], message))
        why, stop = _drop(r, item["oid"])
      except Exception as e:
        why = stop = _said(e)
    out[n] = _result(item, why, "" if why else undo)
  return out


def _drop(r, oid):
  """Drop one stash by its id, though git takes only a number. (why it stays or "", why to stop there or "")"""
  before = _stashes(r)
  ids = [s[0] for s in before]
  if oid not in ids:
    return "it is gone already", ""
  if len(ids) == 1:  # the last one is a ref like any other, so git can check the id itself
    return _transact(r["path"], [("delete", "refs/stash", oid)]), ""
  desk = _desk(r)
  if not desk:
    return "git stash wants a checkout, and this bare clone has none", ""
  _, said = _act(desk, "stash", "drop", "stash@{%d}" % (len(ids) - 1 - ids[::-1].index(oid)))
  dropped = _DROPPED.search(said)
  dropped = dropped[1] if dropped else ""
  after = [s[0] for s in _stashes(r)]
  if after.count(oid) < ids.count(oid) and dropped in ("", oid):
    return "", ""
  # another session has moved the list: what went instead comes back
  wrong = [dropped] if dropped not in ("", oid) else [i for i in Counter(ids) - Counter(after) if i != oid]
  if not wrong:
    return said or "git stash drop did nothing", ""
  messages, failed = {i: said for i, _, said in before}, []
  for i in wrong:
    if i not in after:
      command = _store(r, i, messages.get(i) or repos.maybe(r["path"], "log", "-1", "--format=%s", i, "--"))
      if not _act(command[1], *command[2:])[0] or i not in [s[0] for s in _stashes(r)]:
        failed.append(_shell(command))
  why = "another session changed the stashes, so another one went instead of it and "
  why += "could not be put back: " + "; ".join(failed) if failed else "was put back on top"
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
  return sorted(out, key=lambda e: (-(e["at"] or 0), e["folder"], e["kind"], e["name"]))


def trash(r_path):
  """[{"repo", "folder", "kind", "name", "oid", "at", "age": seconds, "refs": [[ref, id]]}], the newest first. The first ref
  is the thing itself, the rest is from its reflog. at and age are None when the folder was not named by lidless."""
  now = time.time()
  return [dict(e, age=None if e["at"] is None else max(0, now - e["at"])) for e in _trash(_open(r_path))]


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
      elif e["at"] is None or now - e["at"] <= KEEP_S:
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
      isinstance(k, str) and isinstance(v, str) for k, v in note.get("settings", [])) and isinstance(note.get("message", ""), str)
    return note if ok else {}
  except (repos.GitError, ValueError, KeyError, TypeError):
    return {}


def restore(r_path, entry):
  """Put an entry of `trash` back, {"item", "done", "why", "undo": ""}. It stays in the trash too. A stash comes back on
  top of the list, the only place git has for it."""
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
    ok, said = _act(command[1], *command[2:])
    ok = ok and oid in [s[0] for s in _stashes(r)]
    return (lost, True) if ok else (said or "git did not take it", False)
  if e["kind"] != "branch":
    return "it is a commit of a reflog: git branch <name> %s" % oid, False
  ref = "refs/heads/" + name
  if ref in r["refs"]:
    return "there is a branch %s again" % name, False

  def between():  # nobody can make the branch now; killed here, a second time does it all
    if note and _settings(r, name):
      ok, said = _act(path, "config", "--local", "--remove-section", "branch." + name)
      if not ok:
        return said
    for command in _setters(path, name, note.get("settings", [])):
      ok, said = _act(path, *command[2:])
      if not ok:
        return said or "its settings could not be written"
    return ""

  why = _transact(path, [("verify", e["refs"][0][0], oid), ("create", ref, oid)], between)
  return (why, False) if why else (lost, True)
