"""Finds git repos and reads what they hold. Never writes, never fetches: `act.py` does, when asked to.

The verdict rests on this file, so two rules. Whatever cannot be read is an error on the repo,
never a clean repo. And the user's git config must not be able to hide work: status and log
get their options spelled out.

A repo is one clone: its branches, its stashes and every worktree, found once however many
worktrees lie about. The dict `scan` fills:

  path name key owner repo host web   where it is, here and on the web
  nested                              a submodule
  branches trees stashes              items, see `scan`
  tags                                items too, of kind tag or ref: commits that nothing else holds
  remotes remote                      how many are set up, and whether one was ever heard from
  origin home default                 {branch: tip} of origin (or the first remote), as of the last fetch, that remote's
                                      name and its default branch
  there                               what is on a remote, for rev-list after --not: the remote branches, and where the
                                      remotes have been asked, less what they lack and with their tags
  keepers                             the git folders whose refs may count, none when there are no such refs
  commit edit new merge n             what is only on this machine, merge counts the checkouts with a merge
                                      not committed; n adds those and the stashes that have not landed
  other                               commits on no remote by somebody else, or merges git made alone
  behind fetched                      as of the last fetch
  shallow                             history is cut off, so nothing is said of where a branch forked
  ignored                             [(bytes, path)], None until `sizes` has run
  ci prs mine fail                    from github.py
  scanned                             what `keep` saved, of the repo, each branch and each worktree
  wall                                from app.py: how many bricks its tile was laid out for, 0 for none, None before
  error                               why it could not be read, or ""
"""
import glob
import hashlib
import os
import queue
import re
import stat
import subprocess
import threading
from collections import Counter, namedtuple

from . import glyphs

TIMEOUT = 60
TAGS = 5000  # of a remote that add commits to its branches: with more none counts, as git gets each as an argument
MANY = .5  # the share of remote branches gone for each one left, from which the others are named instead
# git shrugs these off with exit status 0, but they mean that something was not read
_ALARMS = ("could not open directory", "ignoring broken ref", "ignoring ref with broken name", "unable to access")
# they would point every command at one repo when lidless runs from a git hook
_LOCAL = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
          "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_PREFIX", "GIT_CEILING_DIRECTORIES")
# status may not refresh the index, nothing may start a daemon, ask for a password or print signatures
_ALWAYS = ("-c", "core.fsmonitor=false", "-c", "log.showSignature=false", "-c", "log.mailmap=false")
_MADE = "branch: Created from "  # the reflog's words
# those of a move that makes no commit, the last for a move without a word
_MOVED = re.compile(r".*: fast-forward$|(pull|rebase)\b.*\(finish\): |rebase finished: |reset: moving to |branch: Reset to |$", re.I)
_COMMITTED = re.compile(r"commit\b|cherry-pick\b|revert\b|am\b|(merge|pull)\b.*: Merge made by ")
WORKED, UNSURE = "worked", "unsure"  # of _reflog, which gives them in a tuple of one
BY_LIDLESS = "lidless"  # what clean.py writes there
SKIP = {"node_modules", ".git", ".cache", ".Trash"}
TRUNK = {"main", "master", "develop", "dev", "trunk"}
_OID = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
# refs that hold no work to count here: branches, remotes and stashes are looked at for themselves, `unfinished`
# reads what bisect and rewritten hold, the rest are backups and data of git and other tools
APART = ("heads", "remotes", "stash", "bisect", "rewritten", "lidless", "notes", "original", "prefetch", "replace", "jj")
LETTER = {"feature": "F", "feat": "F", "hotfix": "H", "bugfix": "B", "fix": "B", "review": "R",
          "release": "L", "chore": "C"}


class GitError(Exception):
  silent = False


# nested: a submodule, which is only worth showing when it holds work
Found = namedtuple("Found", "path error name nested", defaults=("", "", False))


def git(d, *args, lax=False, input=None):
  env = {k: v for k, v in os.environ.items() if k not in _LOCAL}
  env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="none", LC_ALL="C")
  if _module(d):
    env["GIT_WORK_TREE"] = d  # its own one is gone, and git would refuse to start
  try:
    p = subprocess.run(("git", "-C", d) + _ALWAYS + args, input=input or b"", stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, env=env, timeout=TIMEOUT)
  except subprocess.TimeoutExpired:
    raise GitError("git %s took longer than %d s" % (args[0], TIMEOUT))
  except OSError as e:
    raise GitError("git did not start: %s" % e)
  said = os.fsdecode(p.stderr).strip().splitlines()
  if p.returncode:
    error = GitError(said[0] if said else "git %s failed" % args[0])
    error.silent = p.returncode == 1 and not said  # how merge-base says there is none
    raise error
  for line in () if lax else said:
    if any(a in line for a in _ALARMS):
      raise GitError(line)
  return os.fsdecode(p.stdout)


def maybe(d, *args):
  """git output, or "" where failing is an answer (no such ref, no such setting)."""
  try:
    return git(d, *args).strip()
  except GitError:
    return ""


# finding ---------------------------------------------------------------
def _read(path):
  try:
    with open(path, encoding="utf-8", errors="surrogateescape") as f:
      return f.read().strip()
  except OSError:
    return ""


def _bare(d):
  return os.path.isfile(os.path.join(d, "HEAD")) and all(os.path.isdir(os.path.join(d, n)) for n in ("objects", "refs"))


def _module(d):
  """Is d the git dir of a submodule: <git dir>/modules/<name>."""
  sep = os.sep + "modules" + os.sep
  return sep in d and os.path.isfile(os.path.join(d, "HEAD")) and os.path.isfile(os.path.join(d.rpartition(sep)[0], "HEAD"))


def _modules(common):
  """The checkout, or without one the git dir, of every submodule this git dir keeps. A branch without
  the submodule, or `submodule deinit`, takes the checkout away and leaves the commits."""
  out = []
  for top in [os.path.join(common, "modules")] + glob.glob(os.path.join(glob.escape(common), "worktrees", "*", "modules")):
    for d, dirs, _ in os.walk(top):
      if _bare(d):
        dirs[:] = []  # the ones inside it are its own
        at = re.search(r"^\s*worktree\s*=\s*(.+?)\s*$", _read(os.path.join(d, "config")), re.M)
        at = os.path.normpath(os.path.join(d, at[1].strip('"'))) if at else ""
        out.append((os.path.relpath(d, top), at if at and os.path.exists(os.path.join(at, ".git")) else d))
  return out


def locate(d):
  """(repo path, shared git dir, error) when d is a checkout or a bare repo, else None."""
  dot = os.path.join(d, ".git")
  if os.path.isdir(dot):
    if os.path.isfile(os.path.join(dot, "HEAD")):
      return d, os.path.realpath(dot), ""
    try:
      return (d, os.path.realpath(dot), "its .git folder has no HEAD") if os.listdir(dot) else None
    except OSError:
      return d, os.path.realpath(dot), "no permission to read its .git folder"
  if os.path.isfile(dot):
    text = _read(dot)
    own = os.path.realpath(os.path.join(d, text[len("gitdir:"):].strip())) if text.startswith("gitdir:") else ""
    if not own or not os.path.isdir(own):
      return d, os.path.realpath(dot), "its .git file points at nothing"
    common = _read(os.path.join(own, "commondir"))
    if not common:
      return d, own, ""  # a submodule, or a separate git dir
    common = os.path.realpath(os.path.join(own, common))
    return (os.path.dirname(common) if os.path.basename(common) == ".git" else common), common, ""
  return (d, os.path.realpath(d), "") if _bare(d) else None


def _submodules(d):
  """The submodule folders of a checkout that are filled in."""
  paths = re.findall(r"^\s*path\s*=\s*(.+?)\s*$", _read(os.path.join(d, ".gitmodules")), re.M)
  return [p for p in (os.path.normpath(os.path.join(d, p.strip('"'))) for p in paths) if p.startswith(d + os.sep) and os.path.exists(os.path.join(p, ".git"))]


def discover(roots, depth=4, skip=()):
  """[Found], one per clone, sorted by name. Does not follow symlinks.

  It looks inside repos too, for clones that git ignores, and at the repo a root lies in.
  """
  found, best, skip = {}, {}, SKIP | set(skip)
  library = os.path.join(os.path.realpath(os.path.expanduser("~")), "Library")

  def note(d, outer=""):
    hit = locate(d)
    if hit:
      path, common, error = hit
      # its own .git file, and not one of a worktree
      nested = bool(outer) and path == d and not error and os.path.isfile(os.path.join(d, ".git"))
      name = os.path.relpath(d, os.path.dirname(outer)) if nested else os.path.basename(path)
      if common not in found or found[common].nested and not nested:
        found[common] = Found(path, error, name, nested)
    return hit

  for root in roots:
    top = os.path.realpath(os.path.expanduser(root))
    up = top
    while up != os.path.dirname(up):
      up = os.path.dirname(up)
      if note(up):
        break
    todo = [(top, 0, "")]
    while todo:
      d, level, outer = todo.pop()
      if best.get(d, level + 1) <= level:
        continue
      best[d] = level
      hit = note(d, outer)
      if hit:
        outer = hit[0]
        todo += [(p, level + 1, outer) for p in _submodules(d)]
        if d == hit[1]:
          continue  # inside a bare repo lies only what is git's own
      if level >= depth or d == library:
        continue
      try:
        with os.scandir(d) as it:
          todo += [(e.path, level + 1, outer) for e in it if e.name not in skip and e.is_dir(follow_symlinks=False)]
      except PermissionError:
        if not outer:  # inside a repo git says so itself, unless it is ignored
          found[d] = Found(d, "no permission to look inside", os.path.basename(d))
      except OSError:
        pass  # gone since it was listed
  todo = [(common, f) for common, f in found.items() if not f.error]
  while todo:
    common, f = todo.pop()
    for name, d in _modules(common):
      own = os.path.realpath(d) if _module(d) else locate(d)[1]
      if own not in found:
        found[own] = Found(d, "", os.path.join(f.name, name), True)
        todo.append((own, found[own]))
  return sorted(found.values(), key=lambda f: f.name.lower())


# reading ---------------------------------------------------------------
def trunk(r, name):
  """Is it a branch everything starts from: one of the usual names, or the remote's default branch."""
  return name in TRUNK or name != "" and name == r["default"]


def letter(branch):
  if branch in TRUNK:
    return "D" if branch.startswith("dev") else "M"
  return LETTER.get(branch.split("/")[0].lower(), "•") if "/" in branch else "•"


def web(url):
  """(host, owner, repo) of a remote URL, without any password in it. ("", "", "") for a path."""
  m = re.match(r"(?:\w+://)?(?:[^@/]+@)?((?:[\w-]+\.)+[\w-]+)(?::\d+(?=/))?[:/]+([\w./~-]+)/([\w.~-]+?)(?:\.git)?/?\Z", url, re.ASCII)
  return m.groups() if m else ("", "", "")


def changes(d):
  """[(kind, path)] of one checkout, kind is edit or new."""
  out = []
  fields = iter(git(d, "status", "--porcelain=v2", "-z", "--untracked-files=normal", "--ignore-submodules=none").split("\0"))
  for f in fields:
    if f[:2] == "? ":
      out.append(("new", f[2:]))
    elif f[:2] in ("1 ", "2 ", "u "):
      out.append(("edit", f.split(" ", {"1": 8, "2": 9, "u": 10}[f[0]])[-1]))
      if f[0] == "2":
        next(fields, None)  # the name it had
  seen = {path for _, path in out}
  return out + [("edit", path) for path in _marked(d) if path not in seen]


def _marked(d):
  """The files `status` does not look at, assume-unchanged or skip-worktree, that differ from the index."""
  # a lower case tag is assume-unchanged, S is skip-worktree, s is both
  tags = {f[2:]: f[0] for f in git(d, "ls-files", "-v", "-z").split("\0") if f[:1].islower() or f[:1] == "S"}
  if not tags:
    return []
  setting = lambda name: maybe(d, "config", "--type=bool", "core." + name)  # in d: a worktree may have its own
  sparse, modes, links = setting("sparseCheckout") == "true", setting("fileMode") != "false", setting("symlinks") != "false"
  known, out, unsure = _known(d), [], []
  for entry in git(d, "ls-files", "-s", "-z").split("\0"):
    info, _, path = entry.partition("\t")
    if path not in tags:
      continue
    mode, oid, stage = info.split()
    if mode == "160000" or stage != "0":  # a submodule is looked inside by itself, a conflict is in status
      continue
    try:
      differs = _differs(os.path.join(d, path), mode, oid, modes, links, known.get(path))
    except (FileNotFoundError, NotADirectoryError):
      differs = not (sparse and tags[path] in "Ss")  # not being there is what sparse means
    except OSError as e:
      raise GitError("cannot read %s: %s" % (path, e.strerror))
    if differs:
      out.append(path)
    elif differs is None:
      unsure.append((path, oid))
  if unsure:  # without -w it writes nothing; it applies line endings and filters by path
    ids = git(d, "hash-object", "--stdin-paths", input=b"".join(_quoted(path) for path, _ in unsure)).split()
    out += [path for (path, oid), now in zip(unsure, ids) if now != oid]
  return out


_DEBUG = re.compile(r"  ctime: (\d+):(\d+)\n  mtime: (\d+):(\d+)\n  dev: \d+\tino: \d+\n  uid: \d+\tgid: \d+\n  size: (\d+)\tflags: [0-9a-f]+\n")


def _known(d):
  """{path: (size, times, when the index was written)} as the index has them. Empty when git's words cannot be
  understood, and then every file is read."""
  try:
    written = os.stat(os.path.join(_gitdir(d), "index")).st_mtime_ns
    path, *rest = git(d, "ls-files", "--debug", "-z").split("\0")
  except (OSError, GitError):
    return {}
  out = {}
  for f in rest:  # what is known of one file, then the name of the next
    m = _DEBUG.match(f)
    if not m:
      return {}
    *times, size = map(int, m.groups())
    out[path], path = (size, times, written), f[m.end():]
  return {} if path else out


def _untouched(st, times, written):
  """Has a file the times the index has. One as new as the index itself may have changed within that tick, so it
  does not count as such, and neither do whole seconds, which some builds of git and some disks keep: too long a tick."""
  known = [seconds * 10 ** 9 + part for seconds, part in zip(times[::2], times[1::2]) if part]
  return known == [st.st_ctime_ns, st.st_mtime_ns] and known[1] < written


def _differs(path, mode, oid, modes, links, known=None):
  """Whether what is on disk is not what the index has. None: git has to say, its form of the file may match."""
  st = os.lstat(path)
  if stat.S_ISLNK(st.st_mode):
    text = os.fsencode(os.readlink(path))
    return mode != "120000" or _blob(oid, len(text), [text]) != oid
  # a folder or a pipe is never opened; with core.symlinks off a link is checked out as a file
  if not stat.S_ISREG(st.st_mode) or mode == "120000" and links:
    return True
  if modes and mode != "120000" and bool(st.st_mode & stat.S_IXUSR) != (mode == "100755"):
    return True
  if known and mode != "120000":  # as git does: most files need not be read, and no filter runs
    size, times, written = known
    # git keeps 32 bits, and never 0 for a file that is not empty; an older one does, and then 0 tells nothing
    if size and size != (st.st_size & 0xffffffff or bool(st.st_size) << 31):
      return True
    if size and _untouched(st, times, written):
      return False
  with open(path, "rb") as f:
    # the very bytes git stored are no edit, even where it would now convert them
    if _blob(oid, st.st_size, iter(lambda: f.read(1 << 20), b"")) == oid:
      return False
  return True if mode == "120000" else None


def _blob(like, size, chunks):
  """The id git gives these bytes, of the same kind as `like`."""
  h = hashlib.new("sha1" if len(like) == 40 else "sha256", b"blob %d\0" % size)
  for chunk in chunks:
    h.update(chunk)
  return h.hexdigest()


def _quoted(path):
  """A line for --stdin-paths, which reads C quotes: a name may hold a newline."""
  raw = os.fsencode(path)
  for byte, escape in ((b"\\", b"\\\\"), (b'"', b'\\"'), (b"\n", b"\\n"), (b"\r", b"\\r")):
    raw = raw.replace(byte, escape)
  return b'"' + raw + b'"\n'


def _written(r, revs):
  """For rev-list: what of revs is on no remote and may be yours. Without a remote every one is yours to lose."""
  me = ["--fixed-strings", "--regexp-ignore-case"] + ["--author=<%s>" % e for e in r["me"]] if r["remote"] and r["me"] else []
  return me + list(revs) + ["--not"] + r["there"]


def _solved(r, revs):
  """The merges of yours that hold work: they differ from every parent, so a conflict was solved by hand."""
  merges = git(r["path"], "log", "--merges", "--cc", "--no-ext-diff", "--no-textconv", "--no-color", "--format=%x00%H%x00", *_written(r, revs))
  fields = merges.split("\0")
  return {oid for oid, diff in zip(fields[1::2], fields[2::2]) if diff.strip()}


def unpushed(r, *revs):
  """(yours, other) commits on no remote."""
  if not revs:
    return 0, 0
  every = int(git(r["path"], "rev-list", "--count", *revs, "--not", *r["there"]))
  if not every or not r["remote"] or not r["me"]:
    return every, 0
  own = int(git(r["path"], "rev-list", "--count", "--no-merges", *_written(r, revs)))
  if own < every:
    own += len(_solved(r, revs))
  return own, every - own


def _yours(r, revs):
  """The ids of what `unpushed` counts as yours."""
  if not r["remote"] or not r["me"]:
    return set(git(r["path"], "rev-list", *_written(r, revs)).split())
  return set(git(r["path"], "rev-list", "--no-merges", *_written(r, revs)).split()) | _solved(r, revs)


def sign(url):
  """A hash of an address, which may hold a password."""
  return hashlib.sha256(os.fsencode(url)).hexdigest()


def address(p, remote):
  return maybe(p, "remote", "get-url", "--", remote).split("\n")[0]


def _astray(ref, off, local):
  """local: what the branch is called here, which needs no saying."""
  if not ref:
    return ""
  remote, _, has = off[ref]
  name = ref[len("refs/remotes/"):]
  name = name[len(remote) + 1:] if name.startswith(remote + "/") else name
  return (name + " " if name != local else "") + ("moved on " if has else "gone from ") + remote


def here(p, oids, run=git):
  """Those of these ids that are in the clone."""
  said = run(p, "cat-file", "--batch-check=%(objectname)", input="".join(o + "\n" for o in sorted(set(oids))).encode())
  return {line for line in said.split("\n") if line and " " not in line}  # else "<id> missing"


def _heard(r, refs, links, said):
  """Count with what the remotes said, see `remotes.py`: leaves in r["there"] what is on a remote. Gives the remote
  branches here that are not as it has them, {ref: (remote, the commit it has now or "" where that is not here, the same
  also where it is not)}. One that has changed here since is newer than the answer, by a push for one, and counts as it is.
  What a remote has in its place counts as well, but only when it is here: else nobody can tell whether the old one is in it."""
  p, off, tagged = r["path"], {}, set()
  for name, e in said.items():
    tagged.update(e["tags"].values())
    off.update((ref, (name, has)) for ref, (was, has) in e["off"].items() if refs.get(ref) == was)
  off.update({ref: off[to] for ref, to in links.items() if to in off})
  tips = {has for _, has in off.values() if has}
  more = tagged | tips
  out, found = set(), set()
  kept = {oid for ref, oid in refs.items() if ref.startswith("refs/remotes/") and ref not in off}
  asked = more - kept | {refs[ref] for ref in off}
  if asked:
    try:  # what the tags add to the branches, and what the branches that are gone had to themselves
      out = set(git(p, "rev-list", "--ignore-missing", "--stdin", input="".join(o + "\n" for o in sorted(asked) + ["^" + o for o in sorted(kept)]).encode()).split())
      if tips:
        found = here(p, tips)
      if len(tagged & out) > TAGS:
        more = tips
    except GitError:  # then no tag counts, and no branch that is gone
      out, found, more = {refs[ref] for ref in off}, set(), set()
    without = sorted(ref for ref in off if refs[ref] in out)
    # git holds every remote branch against every name left out, so with many it gets the ids of the others
    there = sorted(kept) if len(without) > MANY * len(kept) else ["--exclude=" + ref[len("refs/remotes/"):] for ref in without] + ["--remotes"]
    r["there"] = there + sorted(more & out)
  return {ref: (name, has if has in found else "", has) for ref, (name, has) in off.items()}


def new_repo(path, error="", name="", nested=False):
  return {"path": path, "name": name or os.path.basename(path), "nested": nested, "key": "", "owner": "", "repo": "", "host": "", "web": "",
          "branches": [], "trees": [], "tags": [], "stashes": [], "bricks": [], "commit": 0, "edit": 0, "new": 0, "merge": 0, "n": 0, "other": 0,
          "behind": 0, "fetched": None, "shallow": False, "remotes": 0, "remote": False, "me": [], "ignored": None, "origin": {}, "ci": {}, "ci_on": "", "prs": 0, "mine": [],
          "home": "", "default": "", "there": ["--remotes"], "keepers": [], "removed": 0, "fail": 0, "wall": None, "face": None, "error": error}


def _item(kind, name, **k):
  out = {"kind": kind, "name": name, "letter": "", "oid": "", "ts": 0, "subject": "", "commit": 0, "other": 0, "edit": 0, "new": 0,
         "files": [], "behind": 0, "up": False, "fresh": False, "under": [], "tree": "", "path": "", "branch": "", "clear": False, "pr": None, "merged": None,
         # fresh: a branch that was just made and holds nothing yet, see `_fresh`. under: the local trunks that have its commits
         # not finished: the word, a merge to commit, what a rebase is about, and whether that bars it from going
         # came: the ids a rebase or bisect started from
         "doing": "", "merge": 0, "rebasing": "", "step": "", "held": False, "came": [],
         # landed: the proof that its commits reached the base in another form, None or {"kind": "ancestor" | "patch" |
         # "content", "commit": oid or "", "base": "origin/main", "local": only on the local base, then "main"}. proving: still
         # being worked out. parents: of a stash, which has an oid unless it is an autostash
         "landed": None, "proving": False, "parents": [],
         # a worktree and what lies in it: its folder in .git/worktrees, "" for the main one. keeps: commits its own refs hold,
         # keep: of one whose files are out of sight, the id to put on a branch next
         "folder": "", "keeps": 0, "keep": "",
         # astray: a remote that no longer has the branch, in words
         # a worktree: the ids its commits are counted from, the main checkout, `worktree lock`, and without a branch
         # the remote or local branch, else the tag, else the second worktree that holds its commit, who wrote what
         # nothing holds, and that GitHub had no proof
         "tips": [], "main": False, "astray": "", "locked": False, "upon": "", "local": "", "tag": "", "twin": "", "by": "", "unproven": False}
  out.update(k)
  return out


# not finished ----------------------------------------------------------
def _there(path):
  try:
    os.lstat(path)
    return True
  except (FileNotFoundError, NotADirectoryError):
    return False
  except OSError as e:
    raise GitError("cannot read %s: %s" % (path, e.strerror))


def _state(path):
  """The start of one of git's state files, "" when there is none."""
  try:
    with open(path, encoding="utf-8", errors="surrogateescape") as f:
      return f.read(4096).strip()
  except (FileNotFoundError, NotADirectoryError):
    return ""
  except OSError as e:
    raise GitError("cannot read %s: %s" % (path, e.strerror))


def _gitdir(d):
  """The git dir of a checkout; d itself when it is one."""
  dot = os.path.join(d, ".git")
  if os.path.isdir(dot):
    return dot
  text = _state(dot)
  return os.path.join(d, text[len("gitdir:"):].strip()) if text.startswith("gitdir:") else d


def _oid(path, text):
  """An id as git writes it in a state file. Anything else may hide commits, so it is an error."""
  if not _OID.fullmatch(text):
    raise GitError("cannot make sense of %s" % path)
  return text


def _revs(oids):
  """For rev-list, which would count nothing for an id that is not of a commit, and say nothing."""
  return sorted({o + "^{commit}" for o in oids})


def unfinished(gitdir, branches):
  """(fields of the item, branches it holds, ids started from without a branch) for what was started
  in this checkout and not finished. Of two at once the outer one gives the word, but a merge to
  commit is counted all the same."""
  at = lambda name: os.path.join(gitdir, name)
  has = lambda name: _there(at(name))
  doing, rebasing, step, held, came, loose = "", "", "", set(), [], []
  merge = int(has("MERGE_HEAD"))
  for folder, now, end in (("rebase-merge", "msgnum", "end"), ("rebase-apply", "next", "last")):
    if has(folder):
      doing = "am" if has(folder + "/applying") else "rebase"
      name = _state(at(folder + "/head-name"))
      rebasing = name[len("refs/heads/"):] if name.startswith("refs/heads/") else ""
      n, of = _state(at(folder + "/" + now)), _state(at(folder + "/" + end))
      step = "%s of %s" % (n, of) if n.isdigit() and of.isdigit() else ""
      held.add(rebasing)
      orig = _state(at(folder + "/orig-head"))
      if orig or doing == "rebase" and not rebasing:  # am writes none
        came.append(_oid(at(folder + "/orig-head"), orig))
        loose += [] if rebasing else came
      break
  if has("BISECT_LOG"):
    doing = doing or "bisect"
    start = _state(at("BISECT_START"))
    if start in branches:
      held.add(start)
    else:  # started from a detached HEAD, which only this file may still name
      loose.append(_oid(at("BISECT_START"), start))
      came.append(loose[-1])
  if not doing:
    doing = "merge" if merge else "cherry-pick" if has("CHERRY_PICK_HEAD") else "revert" if has("REVERT_HEAD") else ""
  if not doing:  # between two picks of a series only this is left
    todo = _state(at("sequencer/todo")).split()
    doing = ("revert" if todo[0] == "revert" else "cherry-pick") if todo else ""
  return {"doing": doing, "merge": merge, "rebasing": rebasing, "step": step, "held": bool(doing), "came": came}, held - {""}, loose


# what git does not show ------------------------------------------------
def _checked_out(p):
  """Do the files the index names lie in p. One or two may be strays beside the checkouts of a bare
  clone, and a folder with a .git of its own is another checkout."""
  if not os.path.exists(os.path.join(_gitdir(p), "index")):
    return False
  # S: left out on purpose by a sparse checkout
  tops = {f[2:].split("/")[0] for f in git(p, "ls-files", "-t", "-z").split("\0") if f and f[0] != "S"}
  tops = {name for name in tops if not os.path.lexists(os.path.join(p, name, ".git"))}
  here = tops.intersection(os.listdir(p))
  return bool(here) and 2 * len(here) >= len(tops)


def _admin(common):
  """The folders git keeps about linked worktrees."""
  try:
    return [e.path for e in os.scandir(os.path.join(common, "worktrees")) if e.is_dir()]
  except OSError:
    return []  # none, or the search for autostashes says why


def _lies(folder):
  """Where the worktree of such a folder lies, as written and without links, as git may list either. Empty when
  the folder does not say."""
  at = _state(os.path.join(folder, "gitdir"))
  at = at[:-len("/.git")] if at.endswith("/.git") else at
  return {at, os.path.realpath(os.path.join(folder, at))} if at else set()


def beside(r, t):
  """The ids whose commits a worktree does not show, since another brick does. One whose files are out of sight
  shows only what no branch holds, so that it is done with once all of it is on one."""
  if not t["path"] and t["folder"]:
    return {b["oid"] for b in r["branches"] if b["oid"]}
  return {t["oid"]} if t["branch"] and t["oid"] else set()


def left(r, t, safe=()):
  """(yours, other) that a worktree shows, once the commits are no longer counted from the safe ids."""
  tips = set(t["tips"]) - set(safe)
  return unpushed(r, *_revs(tips) + sorted("^" + oid for oid in beside(r, t) - set(safe))) if tips else (0, 0)


def _unseen(r, name, oid, branch, folder, names):
  """(item, branches it holds) of a worktree whose files are out of sight, from what git keeps about it."""
  state, hold, loose = {"doing": "", "merge": 0, "rebasing": "", "step": "", "held": False, "came": []}, set(), []
  if folder:
    try:
      state, hold, loose = unfinished(folder, names)
    except GitError as e:  # its HEAD still counts
      _cannot(r, e)
  ids = ([oid] if oid and not branch else []) + loose
  t = _item("tree", name, letter="W", oid=oid, branch=branch, tips=ids, folder=folder, **state)
  if ids:
    t["commit"], t["other"] = left(r, t)
    t["keep"] = next((o for o in ids if t["commit"] and left(r, dict(t, tips=[o]))[0]), "")
  r["trees"].append(t)
  for b in r["branches"]:
    if b["name"] == branch:
      b["clear"] = False
      _join(b, t, state)
  return t, hold


def _cannot(r, e):
  said = str(e)
  r["error"] = r["error"] or said + (": give yourself access to it" if "Permission denied" in said else "")


def _advice(r, lost):
  """What to do about the worktrees that are out of sight, [(item, what is wrong, may it be pruned)]. A prune
  drops what git keeps about all of them, so it is named only when none holds anything, and commits come first."""
  def holds(t):
    stashed = t["folder"] and any(x["folder"] == t["folder"] for x in r["stashes"])
    module = t["folder"] and _there(os.path.join(t["folder"], "modules"))  # a clone of its own, in there
    return [word for word, true in (("commits", t["commit"] or t["keeps"]), ("a submodule", module), ("an autostash", stashed), ("a merge", t["merge"])) if true]

  first, wrong, _ = lost[0]
  full = sorted(((t, words) for t, words in ((t, holds(t)) for t, _, _ in lost) if words), key=lambda x: x[1][0] != "commits")
  if full:
    names = ["it" if len(full) == 1 and t is first else t["name"] for t, _ in full]
    return "%s: %s, so git worktree repair <its folder>%s" % (
      wrong, "; ".join("%s holds %s" % (name, " and ".join(words)) for name, (_, words) in zip(names, full)),
      ", or keep the commits on a branch first" if full[0][1][0] == "commits" else "")
  return wrong + (": git worktree repair, or prune" if all(may for _, _, may in lost) else ": git worktree repair <its folder>, before any prune")


def _join(b, t, state):
  """A branch takes what its checkouts hold: `worktree add --force` can give it two."""
  for k in ("files", "edit", "new"):
    b[k] = b[k] + t[k]
  b["merge"] += state["merge"]
  if not b["doing"]:
    b.update((k, state[k]) for k in ("doing", "rebasing", "step"))
  b["held"], b["came"] = b["held"] or state["held"], b["came"] + state["came"]
  b["clear"] = b["clear"] and not t["files"]


def detached(t):
  """A worktree without a branch."""
  return t["kind"] == "tree" and bool(t["path"] and t["oid"]) and not t["branch"]


def holders(p, oid, remotes, default, off=()):
  """(remote branch, local branch) that hold a commit, "" for none; of several the most telling one. off: the remote
  branches that are not what the remote has."""
  best = {}
  fmt = "%(objectname)%00%(refname)%00%(symref)"
  for line in git(p, "for-each-ref", "--contains", oid, "--format=" + fmt, "refs/heads", "refs/remotes").split("\n"):
    if not line:
      continue
    tip, ref, symref = line.split("\0")
    kind, name = ref.split("/", 2)[1:]
    branch = name
    if kind == "remotes":
      remote = max((x for x in remotes if name.startswith(x + "/")), key=len, default=name.partition("/")[0])
      branch = name[len(remote) + 1:]
    if symref or ref in off or kind == "remotes" and branch == "HEAD":
      continue
    rank = tip != oid, branch != default and branch not in TRUNK, branch != default, name
    best[kind] = min(rank, best.get(kind, rank))
  return tuple(best[kind][-1] if kind in best else "" for kind in ("remotes", "heads"))


def tag_on(p, oid):
  """A tag that holds a commit, best one on the commit itself, then the oldest; "" for none."""
  out = git(p, "for-each-ref", "--contains", oid, "--sort=creatordate", "--format=%(refname)%00%(objectname)%00%(*objectname)", "refs/tags")
  tags = [line.split("\0") for line in out.split("\n") if line]
  return min(tags, key=lambda t: oid not in t[1:])[0][len("refs/tags/"):] if tags else ""


def _reach(graph, start):
  """The ids of a {id: parents} that start leads to, itself included."""
  seen, todo = set(), [start]
  while todo:
    oid = todo.pop()
    if oid in graph and oid not in seen:
      seen.add(oid)
      todo += graph[oid]
  return seen


def _twins(r):
  """Name a second worktree on the commit or above it, for those whose commit nothing else holds. One with
  something unfinished will not stay where it is, so it is none."""
  p, trees = r["path"], [t for t in r["trees"] if detached(t) and not t["doing"]]
  alone = [t for t in trees if not (t["upon"] or t["local"] or t["tag"])]
  if not alone or len(trees) < 2:
    return
  lines = git(p, "log", "--format=%H %P", *_revs(t["oid"] for t in trees), "--not", "--branches", *r["there"], "--").split("\n")
  graph = {oid: parents for oid, *parents in map(str.split, filter(None, lines))}
  below = {t["path"]: _reach(graph, t["oid"]) for t in trees}
  for t in alone:
    found = [(o["oid"] != t["oid"], o["name"]) for o in trees if o is not t and t["oid"] in below[o["path"]]]
    t["twin"] = min(found)[1] if found else ""


def _put_back(line, name):
  """Is this first line of a reflog of a branch that lidless had removed. It had landed by then, and was not new."""
  ids, _, said = line.rstrip("\n").partition("\t")
  by_hand = said.startswith(_MADE + "refs/lidless/trash/") and said.split("/", 4)[4:] == ["branch/" + name]
  return not ids.split(" ")[0].strip("0") and (said == BY_LIDLESS or by_hand)


def _reflog(common, name, oid):
  """What the reflog of a branch at oid tells of a branch that never held work of its own: what it was made from, or None
  when only its place can tell, as it has no reflog, has moved along with others, or may well be an old one put back.
  Else (WORKED,) when a commit was made on it or it was put back from the trash, and (UNSURE,) when nothing can be told."""
  moved = unsure = worked = copied = False
  try:
    with open(os.path.join(common, "logs", "refs", "heads", name), encoding="utf-8", errors="surrogateescape") as f:
      first = last = f.readline()
      worked = _put_back(first, name)
      for last in f:
        ids, _, said = last.rstrip("\n").partition("\t")
        old, new = ids.split(" ", 2)[:2]
        if said.startswith("Branch: copied "):  # what stands before it is of the other branch
          moved, unsure, worked, copied = True, False, False, True
        elif old != new and _MOVED.match(said):  # a rename writes a line too, and moves nothing
          moved = True
        elif old != new:
          moved = True
          worked, unsure = (True, unsure) if _COMMITTED.match(said) else (worked, True)
  except (FileNotFoundError, NotADirectoryError):
    return None
  except (OSError, ValueError):
    return UNSURE,
  if worked:
    return WORKED,
  if not first:
    return None
  ids, _, said = first.rstrip("\n").partition("\t")
  if unsure or ids.split(" ")[0].strip("0") or last.split(" ")[1:2] != [oid]:  # its creation has expired, or it moved without a word
    return UNSURE,
  if copied or said.startswith("clone:"):
    return None
  if not said.startswith(_MADE):
    return UNSURE,
  start = said[len(_MADE):]
  if moved and not start.endswith("/" + name):  # that may be what a remote has under its name
    return None
  return None if start == "FETCH_HEAD" or re.fullmatch(r"[0-9a-f]{4,64}([~^@].*)?", start, re.I) else start


def _fresh(r, common, remotes, had):
  """Mark the branches that were made and hold nothing yet: no commit made on them, and on a base. Without a reflog, or
  once moved, only on the first-parent line of one, since what was merged is off it. had: names whose upstream of the same name
  is gone or further. When in doubt a branch is not new."""
  if _there(os.path.join(common, "reftable")):  # the reflogs are in there, not in files
    return
  bases = {oid for name, oid in r["origin"].items() if trunk(r, name)}
  bases |= {b["oid"] for b in r["branches"] if trunk(r, b["name"]) and b["oid"]}
  made, unsaid = [], []
  for b in r["branches"] if bases else []:
    name = b["name"]
    if not b["oid"] or trunk(r, name) or name in had or r["origin"].get(name, b["oid"]) != b["oid"]:
      continue
    start = _reflog(common, name, b["oid"])
    if start is None:
      unsaid.append(b)
    # made from what a remote has under this name, so it is not new here
    elif isinstance(start, str) and not any(start in (m + "/" + name, "refs/remotes/%s/%s" % (m, name)) for m in remotes):
      made.append(b)
  tips = {b["oid"] for b in made + unsaid} - bases
  off = set(git(r["path"], "rev-list", *tips, "--not", *bases).split()) if tips else set()
  unsaid = [b for b in unsaid if b["oid"] not in off]
  if unsaid:  # no older than the oldest of them, or a long history is walked to its end
    since = "--max-age=%d" % min(b["ts"] for b in unsaid)
    line = set(git(r["path"], "rev-list", "--first-parent", since, *bases).split())
    unsaid = [b for b in unsaid if b["oid"] in line]
  new = unsaid + [b for b in made if b["oid"] not in off]
  for b in new:
    b.update(fresh=True, clear=False)
  new = [b for b in new if b["commit"] + b["other"]]
  for t in r["branches"] if new else []:
    if trunk(r, t["name"]) and t["commit"] + t["other"]:
      off = set(git(r["path"], "rev-list", *{b["oid"] for b in new}, "--not", t["oid"]).split())
      for b in new:
        b["under"] += [t["name"]] if b["oid"] not in off else []


def author(r, oid):
  """Who wrote most of the commits on no remote."""
  names = Counter(git(r["path"], "log", "--format=%an", oid, "--not", *r["there"], "--").rstrip("\n").split("\n")).most_common()
  more = len(names) - 1
  return glyphs.clean(names[0][0]) + (" and %s" % ("1 other" if more == 1 else "%d others" % more) if more else "")


def scan(found, emails=(), said=None):
  """Everything git knows about one clone. An error ends up in the dict, with what was read so far. said: what its
  remotes answered, {remote: answer} from `remotes.known`."""
  r = new_repo(*found)
  if not found.error:
    try:
      _scan(r, emails, said or {})
    except Exception as e:  # whatever it was, this repo has not been read
      r["error"] = r["error"] or (str(e) if isinstance(e, GitError) else "%s: %s" % (type(e).__name__, e))
  keep(r)
  tally(r)
  return r


def _scan(r, emails, said):
  p = r["path"]
  git(p, "rev-parse", "--git-dir")  # says why when git refuses the repo altogether
  bare = maybe(p, "config", "--type=bool", "core.bare") == "true"
  remotes = git(p, "remote").split()
  r["remotes"] = len(remotes)
  origin = r["home"] = "origin" if "origin" in remotes or not remotes else remotes[0]
  if remotes:
    at = address(p, origin)
    r["host"], r["owner"], r["repo"] = web(at)
    r["web"] = "https://%s/%s/%s" % (r["host"], r["owner"], r["repo"]) if r["host"] else ""
  rows = [line.split(" ") for line in git(p, "for-each-ref", "--format=%(objectname) %(refname) %(symref)").split("\n") if line]
  refs = {ref: oid for oid, ref, _ in rows}
  r["remote"] = any(ref.startswith("refs/remotes/") for ref in refs)
  r["removed"] = sum(ref.startswith("refs/lidless/trash/") and ref.split("/")[4:5] != ["reflog"] for ref in refs)  # see clean.py
  prefix = "refs/remotes/%s/" % origin
  r["origin"] = {ref[len(prefix):]: oid for ref, oid in refs.items() if ref.startswith(prefix)}
  default = r["default"] = maybe(p, "symbolic-ref", "--quiet", prefix + "HEAD")[len(prefix):]
  said = {name: e for name, e in said.items() if name in remotes and sign(at if name == origin else address(p, name)) == e["sign"]}
  off = _heard(r, refs, {ref: to for _, ref, to in rows if to}, said) if said else {}
  for ref in off:
    if ref.startswith(prefix):
      if off[ref][1]:
        r["origin"][ref[len(prefix):]] = off[ref][1]
      else:
        del r["origin"][ref[len(prefix):]]
  where = [p]
  if maybe(p, "config", "--type=bool", "extensions.worktreeConfig") == "true":  # each may have its own
    where += [w for w in re.findall(r"^worktree (.+)$", maybe(p, "worktree", "list", "--porcelain"), re.M)[1:] if os.path.isdir(w)]
  mine = [maybe(d, "config", "--get-all", k + ".email") for d in where for k in ("user", "author", "committer")]
  mine += [os.environ.get(k, "") for k in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL", "EMAIL")]
  r["me"] = sorted({e.lower() for e in " ".join(mine).split() + list(emails)})

  merged = set()
  for base in ("HEAD", "develop", "dev"):
    at = off.get("refs/remotes/origin/" + base, ("", "refs/remotes/origin/" + base))[1]
    if at and maybe(p, "rev-parse", "--verify", "--quiet", at):
      merged |= set(git(p, "for-each-ref", "refs/heads", "--merged", at, "--format=%(refname)").split())
  fmt = "%00".join("%%(%s)" % f for f in ("refname", "objectname", "upstream", "upstream:track", "committerdate:unix", "worktreepath", "contents:subject"))
  had = set()  # branches whose remote has, or had, more than they do
  for line in git(p, "for-each-ref", "refs/heads", "--format=" + fmt).split("\n"):
    if not line:
      continue
    ref, oid, up, track, ts, tree, subject = line.split("\0")
    name = ref[len("refs/heads/"):]
    if up in ("refs/remotes/%s/%s" % (m, name) for m in remotes) and ("gone" in track or "behind" in track or up in off):
      had.add(name)
    away = next((x for x in [up] + ["refs/remotes/%s/%s" % (m, name) for m in remotes] if x in off), "")
    level = "ahead" not in track and up not in off
    if up in off and not off[up][2]:
      track = "gone"
    up = up.startswith("refs/remotes/") and "gone" not in track  # a branch may also track a local one
    own, other = (0, 0) if up and level else unpushed(r, oid)
    behind = re.search(r"behind (\d+)", track)
    r["branches"].append(_item("branch", name, letter=letter(name), oid=oid, up=up, ts=int(ts or 0), subject=subject,
                               behind=int(behind[1]) if behind else 0, commit=own, other=other, astray=_astray(away, off, name),
                               tree="" if bare and tree == p else tree,  # a bare clone's HEAD is no checkout
                               # checked out means in use, or only just made
                               clear=ref in merged and not trunk(r, name) and not own + other and (not tree or bare and tree == p)))

  held = set()  # branches a rebase or bisect will return to, while their checkout is detached
  names = {b["name"] for b in r["branches"]}
  common = os.path.join(p, git(p, "rev-parse", "--git-common-dir").rstrip("\n"))
  admin = _admin(common)  # before the list, so that a worktree added meanwhile is not missed in it
  homes, listed, lost = {}, set(), []
  for folder in admin:
    try:
      if _there(os.path.join(folder, "HEAD")):  # without one it holds nothing
        homes[folder] = _lies(folder)
    except GitError as e:
      _cannot(r, e)
  for i, block in enumerate(git(p, "worktree", "list", "--porcelain").strip().split("\n\n")):
    kv = dict((line.split(" ", 1) + [""])[:2] for line in block.split("\n"))
    d = p if i == 0 else kv.get("worktree", "")
    folder = ""
    if i:
      listed |= {d, os.path.realpath(d)}
      folder = next((f for f, at in homes.items() if at & {d, os.path.realpath(d)}), "")
    # a bare clone or the layout with checkouts inside has a .git or files of the index here, not both
    if "bare" in kv and os.path.exists(os.path.join(p, ".git")) and _checked_out(p):
      r["error"] = "marked core.bare=true, so the files here were not read: git config core.bare false"
    if "bare" in kv or i == 0 and _module(p):  # no checkout, but its HEAD may stand on a commit of its own
      ref = maybe(p, "symbolic-ref", "--quiet", "HEAD")
      oid = "" if ref else maybe(p, "rev-parse", "--verify", "--quiet", "HEAD")
      # a submodule keeps what it had started when its checkout goes
      state, hold, loose = unfinished(p, names) if "bare" not in kv else ({}, set(), [])
      held |= hold
      if oid or state.get("doing"):
        own, other = unpushed(r, *_revs(loose + ([oid] if oid else [])))
        branch = ref[len("refs/heads/"):]
        r["trees"].append(_item("tree", "HEAD", letter="W", oid=oid, branch=branch, commit=own, other=other,
                                tips=loose + ([oid] if oid else []), **state))
        for b in r["branches"]:
          if b["name"] == branch:
            b.update(state)
      continue
    if i and not os.path.exists(os.path.join(d, ".git")):
      # deleted, or moved by hand; what git keeps about it is still here to count
      t, hold = _unseen(r, os.path.basename(d), kv.get("HEAD", "").strip("0") and kv["HEAD"], kv.get("branch", "")[len("refs/heads/"):], folder, names)
      held |= hold
      lost.append((t, "worktree %s is gone or moved" % t["name"], bool(folder)))
      homes.pop(folder, None)  # a second one in the same place has a folder of its own
      continue
    files, branch = changes(d), kv.get("branch", "")[len("refs/heads/"):]
    oid = kv.get("HEAD", "").strip("0") and kv["HEAD"]
    state, hold, loose = unfinished(_gitdir(d), names)
    held |= hold
    ts, _, subject = maybe(d, "log", "-1", "--format=%ct%x00%s").partition("\0")
    revs = _revs(loose + ([oid] if oid and not branch else []))
    if branch and loose and oid:  # what the branch holds is on its own brick
      revs.append("^" + oid)
    own, other = unpushed(r, *revs)
    t = _item("tree", os.path.basename(d), letter="W", path=d, branch=branch, oid=oid, ts=int(ts or 0), subject=subject, files=files,
              edit=sum(k == "edit" for k, _ in files), new=sum(k == "new" for k, _ in files), commit=own, other=other,
              tips=loose + ([oid] if oid and not branch else []), locked="locked" in kv, folder=folder,
              main=os.path.basename(d) == "base" if bare else i == 0, **state)
    if detached(t) and not t["doing"]:
      t["upon"], t["local"] = holders(p, oid, remotes, default, off)
      if not t["upon"] and not t["local"]:
        t["tag"] = tag_on(p, oid)
      if other and not (t["upon"] or t["local"] or t["tag"]):
        t["by"] = author(r, oid)
    r["trees"].append(t)
    for b in r["branches"]:
      if b["name"] == branch:
        _join(b, t, state)
        break
    else:
      if branch:  # checked out but without a commit yet
        r["branches"].append(_item("branch", branch, letter=letter(branch), tree=d, files=files, edit=t["edit"], new=t["new"], **state))

  for folder, at in homes.items():
    if at & listed:
      continue
    try:
      head = _state(os.path.join(folder, "HEAD"))
      branch = head[len("ref: refs/heads/"):] if head.startswith("ref: refs/heads/") else ""
      oid = next((b["oid"] for b in r["branches"] if b["name"] == branch), "") if head.startswith("ref: ") else _oid(os.path.join(folder, "HEAD"), head)
      t, hold = _unseen(r, os.path.basename(folder), oid.strip("0") and oid, branch, folder, names)
      held |= hold
      lost.append((t, "git leaves out worktree %s" % t["name"], False))
    except GitError as e:
      _cannot(r, e)

  _twins(r)
  r["shallow"] = _there(os.path.join(common, "shallow"))
  _fresh(r, common, remotes, had)
  for b in r["branches"]:
    if b["name"] in held or b["held"]:
      b.update(held=True, clear=False)

  # `git stash list` wants a work tree and fails in a bare clone, the reflog does not
  if git(p, "for-each-ref", "refs/stash"):
    for line in git(p, "log", "-g", "--format=%gd%x00%ct%x00%gs%x00%H%x00%P", "refs/stash", "--").rstrip("\n").split("\n"):
      name, ts, subject, oid, parents = line.split("\0")
      r["stashes"].append(_item("stash", name.replace("refs/", ""), letter="S", ts=int(ts), subject=subject, oid=oid, parents=parents.split()))
  dirs = [common]
  if os.path.isdir(os.path.join(common, "worktrees")):
    dirs += [e.path for e in os.scandir(os.path.join(common, "worktrees"))]
  for d in dirs:  # a stopped rebase or merge keeps its autostash out of the stash list
    for f in ("rebase-merge/autostash", "rebase-apply/autostash", "MERGE_AUTOSTASH"):
      if os.path.exists(os.path.join(d, f)):
        r["stashes"].append(_item("stash", "autostash", letter="S", folder=d if d != common else "", ts=int(os.path.getmtime(os.path.join(d, f))), subject="set aside by a rebase or merge that has stopped"))
  r["behind"] = max([b["behind"] for b in r["branches"]] or [0])
  r["fetched"] = _fetched(common, dirs)
  r["commit"], r["other"] = count(r)  # first, so that it stays when a ref cannot be read
  own = _keepers(common, dirs)
  r["keepers"] = [common] + own if own or any(map(_counted, refs)) else []
  r["tags"] = tagged(r)
  r["commit"] += sum(t["commit"] for t in r["tags"])
  keeps(r)
  if lost:
    r["error"] = r["error"] or _advice(r, lost)


# tags and other refs ---------------------------------------------------
def _counted(ref, apart=APART):
  return ref.startswith("refs/") and ref.split("/")[1] not in apart


def _keepers(common, dirs):
  """The folders of the worktrees that have refs of their own (refs/worktree/*), which git lists only there, also
  when the worktree is gone. git says nothing about a folder of refs it may not read, so that is found out here."""
  def fail(e):
    if not isinstance(e, (FileNotFoundError, NotADirectoryError)):
      raise GitError("cannot read %s: %s" % (e.filename, e.strerror))

  out = []
  for d in dirs:
    top, has = os.path.join(d, "refs"), _there(os.path.join(d, "reftable"))
    for at, _, files in os.walk(top, onerror=fail):
      has = has or bool(files) and os.path.relpath(at, top).split(os.sep)[0] not in APART
    if has and d != common:
      # a damaged one is no git dir, and git would answer for the repo around it
      if os.path.realpath(os.path.join(d, git(d, "rev-parse", "--git-dir").rstrip("\n"))) != os.path.realpath(d):
        raise GitError("cannot read the refs of worktree %s" % os.path.basename(d))
      out.append(d)
  return out


def _stand(d):
  """{ref: the ids it stands on}, the last one the commit, however deep a tag of a tag goes."""
  out = {}
  for line in git(d, "show-ref", "--dereference").rstrip("\n").split("\n"):
    oid, _, ref = line.partition(" ")
    out.setdefault(ref[:-len("^{}")] if ref.endswith("^{}") else ref, []).append(oid)
  return out


def tagged(r, safe=()):
  """An item for every tag or other ref with commits of yours that no remote, branch or worktree holds, but for one
  that has landed. Each commit is on one of them, the newest. Tags come with a clone, so without an address of yours
  they say nothing while there is a remote; any other ref was made here. safe: the ids that have landed. A ref on one
  of them has landed with it, one below or above may hold what it dropped, without an address too."""
  p, private = r["path"], {}
  for d in r["keepers"][1:]:
    private[d] = git(d, "for-each-ref", "--format=%(objectname)", "refs/worktree").split()
  if not r["keepers"]:
    return []
  whose, apart = dict(r, remote=bool(r["remotes"])), APART + (("tags",) if r["remotes"] and not r["me"] else ())
  rest = sorted(set().union(*private.values())) + ["^" + rev for rev in _revs(tips(r) - set(safe))]
  refs = lambda apart: [x for name in apart for x in ("--exclude=refs/" + name, "--exclude=refs/%s/*" % name)] + ["--glob=refs/*"] + rest
  revs = refs(apart)
  # most often it holds none, however many tags there are
  yours = _yours(whose, revs) if git(p, "rev-list", "--count", *_written(whose, revs)).strip() != "0" else set()
  if safe and apart != APART:  # what counted on the branch counts on a tag
    yours |= set(git(p, "rev-list", *_revs(safe), *rest, "--not", *r["there"]).split())
    revs, apart = refs(APART), APART
  if not yours:
    return []
  lines = git(p, "log", "--date-order", "--format=%H%x00%P%x00%ct%x00%s", *revs, "--not", *r["there"]).rstrip("\n").split("\n")
  log = {oid: rest for oid, *rest in (line.split("\0") for line in lines)}
  graph = {oid: parents.split() for oid, (parents, _, _) in log.items()}
  age = {ref: n for n, ref in enumerate(git(p, "for-each-ref", "--sort=creatordate", "--format=%(refname)").split())}
  on = {}  # id: the refs on it
  for d in [""] + [d for d, own in private.items() if own]:
    for ref, ids in _stand(d or p).items():
      if ids[-1] not in safe and (ref.startswith("refs/worktree/") if d else _counted(ref, apart)):
        for oid in ids:
          on.setdefault(oid, []).append((ref.startswith("refs/tags/"), age.get(ref, 0), ref, d))
  out, taken, paths = [], set(), {t["folder"]: t["path"] for t in r["trees"] if t["folder"]}
  for oid, (_, ts, subject) in log.items():
    if oid in on and oid not in taken:
      new = _reach(graph, oid) - taken
      taken |= new
      if new & yours:
        tag, _, ref, d = max(on[oid])
        out.append(_item("tag" if tag else "ref", ref.split("/", 2 if tag else 1)[-1], letter="T", oid=oid, ts=int(ts), subject=subject,
                         commit=len(new & yours), folder=d, tree=paths.get(d, "")))
  return out


def _fetched(common, dirs):
  """When this clone last heard from a remote. FETCH_HEAD is per worktree, so the newest counts."""
  def newest(paths):
    times = []
    for f in paths:
      try:
        times.append(os.path.getmtime(f))
      except OSError:
        pass
    return max(times) if times else None

  # a fresh clone has heard from its remote too, but writes no FETCH_HEAD
  heard = newest(os.path.join(d, "FETCH_HEAD") for d in dirs)
  if heard is not None and heard <= 1:  # act.py made it for a first try that failed
    return None
  return heard or newest(os.path.join(common, f) for f in ("refs/remotes/origin/HEAD", "packed-refs"))


def tips(r):
  """The ids that branches and worktrees hold their commits by."""
  items = r["branches"] + r["trees"]
  return {i["oid"] for i in items if i["oid"]}.union(*(i["came"] for i in items))


def count(r, safe=()):
  """(yours, other) on no remote, held by branches and worktrees over the whole clone. One held by a branch and three
  worktrees is one commit. safe: ids that are no longer counted from; `tagged` says what else holds commits then."""
  return unpushed(r, *_revs(tips(r) - set(safe)))


def keeps(r):
  """What the own refs of a worktree hold, on it and on its branch: it goes with the worktree."""
  for t in r["trees"]:
    t["keeps"] = sum(x["commit"] for x in r["tags"] if t["folder"] and x["folder"] == t["folder"])
  for b in r["branches"]:
    b["keeps"] = sum(t["keeps"] for t in r["trees"] if t["branch"] == b["name"])


def keep(r):
  """Save what the scan found: every answer, from GitHub or a proof, starts from it, so a later one can take it back."""
  r["scanned"] = r["commit"], r["other"], r["tags"], {}  # the last: worktrees that count differently, see github.recount
  for b in r["branches"]:
    b["scanned"] = b["commit"], b["other"], b["clear"]
  for t in r["trees"]:
    t["scanned"] = t["commit"], t["other"]


def snapshot(r):
  """A copy for the threads that ask, since the one that draws changes the items when an answer comes."""
  return dict(r, **{k: [dict(i) for i in r[k]] for k in ("branches", "trees", "tags", "stashes")})


# landed ----------------------------------------------------------------
def asked(r):
  """The items to look for in the bases: branches and worktrees with commits on no remote, and stashes. None in a repo
  that could not be read, as with GitHub."""
  if r["error"]:
    return []
  return [i for i in r["branches"] + r["trees"] if sum(i["scanned"][:2])] + [b for b in r["stashes"] if b["oid"]]


def on_remote(proof):
  """Is it a proof that nothing is lost here. One on a local base only is a matter of looks."""
  return bool(proof) and not proof["local"]


def stashes(r):
  """Those that have not landed, which are the ones that count."""
  return [b for b in r["stashes"] if not on_remote(b["landed"])]


def tally(r):
  """The sums and the order that follow from the items. Runs again with every answer."""
  # a new branch has nothing of its own, as long as the trunk it was made from still counts what is on it
  counting = {b["name"] for b in r["branches"] if b["commit"] + b["other"] and trunk(r, b["name"])}
  for b in r["branches"]:
    if counting.intersection(b["under"]):
      b["commit"] = b["other"] = 0
  r["edit"], r["new"], r["merge"] = (sum(t[k] for t in r["trees"]) for k in ("edit", "new", "merge"))
  r["n"] = r["commit"] + r["edit"] + r["new"] + r["merge"] + len(stashes(r))
  # new lists: another thread may be reading these, and a list is empty while it is sorted in place
  r["branches"], r["trees"] = sorted(r["branches"], key=urgency), sorted(r["trees"], key=urgency)
  r["tags"] = sorted(r["tags"], key=urgency)
  # a checkout with a branch holds commits of its own only when a detached start left them behind
  r["bricks"] = sorted(r["branches"] + r["tags"] + [t for t in r["trees"] if not t["branch"] or t["commit"]], key=urgency)


def urgency(b):
  return -bool(b["commit"]), -bool(b["edit"] + b["new"] + b["merge"] or b["doing"]), -b["clear"], -b["ts"]


# the base of a branch --------------------------------------------------
def bases(r, b):
  """[(name, tip)] that a branch or detached worktree may have forked from, the default branch first: the trunks of
  the remote, or without one the local ones. None for a trunk, and none in a shallow clone."""
  if r["shallow"] or not b["oid"] or not (b["kind"] == "branch" and not trunk(r, b["name"]) or detached(b)):
    return []
  have = r["origin"].items() if r["remotes"] else [(x["name"], x["oid"]) for x in r["branches"]]
  return sorted(((name, oid) for name, oid in have if oid and trunk(r, name)), key=lambda x: (x[0] != r["default"], x[0]))


def fork(path, oid, ts, bases):
  """(base, commits on it that oid does not have, date of the fork) for the base with the fewest commits on oid's
  side since, the first one on a tie. ts: the date of oid. None when none has history in common, or git fails."""
  name, tip = bases[0]
  if tip == oid:  # the scan knows all of it
    return name, 0, ts
  best = None
  try:
    for name, tip in bases:
      try:
        start = git(path, "merge-base", tip, oid).strip()
      except GitError as e:
        if not e.silent:
          return None
        continue
      behind, ahead = map(int, git(path, "rev-list", "--left-right", "--count", tip + "..." + oid).split())
      if best is None or ahead < best[0]:
        best = ahead, name, behind, start
    if best is None:
      return None
    _, name, behind, start = best
    return name, behind, int(git(path, "log", "-1", "--format=%ct", start, "--"))
  except (GitError, ValueError):
    return None


# ignored files ---------------------------------------------------------
def _size(path):
  try:
    st = os.lstat(path)
  except OSError:
    return 0
  total = st.st_blocks * 512
  if os.path.isdir(path) and not os.path.islink(path):
    for d, dirs, files in os.walk(path):
      for f in files:
        try:
          total += os.lstat(os.path.join(d, f)).st_blocks * 512
        except OSError:
          pass
  return total


def sizes(r):
  """[(bytes, path)] of what git ignores in every checkout, biggest first. Slow: it walks node_modules."""
  out = []
  for t in (t for t in r["trees"] if t["path"]):
    try:
      names = git(t["path"], "ls-files", "-oi", "--exclude-standard", "--directory", "-z", lax=True).split("\0")
    except GitError:
      continue
    out += [(_size(os.path.join(t["path"], n)), os.path.relpath(os.path.join(t["path"], n), os.path.dirname(r["path"]))) for n in names if n]
  return sorted(out, reverse=True)


# many at once ----------------------------------------------------------
def each(fn, items, workers=12):
  """Yields (item, result) as they finish. Daemon threads, so quitting never waits for a slow one."""
  todo, done = queue.Queue(), queue.Queue()
  items = list(items)
  for i in items:
    todo.put(i)

  def work():
    while True:
      try:
        i = todo.get_nowait()
      except queue.Empty:
        return
      try:
        done.put((i, fn(i), None))
      except Exception as e:  # handed to the caller
        done.put((i, None, e))

  for _ in range(min(workers, len(items))):
    threading.Thread(target=work, daemon=True).start()
  for _ in items:
    i, result, err = done.get()
    if err:
      raise err
    yield i, result


def order(rs):
  """Work first. A submodule only counts when there is something to see."""
  return sorted((r for r in rs if r["n"] or r["error"] or not r["nested"] or any(t["doing"] for t in r["trees"])),
                key=lambda r: (-bool(r["error"]), -r["n"], r["name"].lower()))


def load(roots, depth=4, emails=(), skip=(), said=None):
  return order([r for _, r in each(lambda f: scan(f, emails, (said or {}).get(f.path)), discover(roots, depth, skip))])
