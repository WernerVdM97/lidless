"""Finds git repos and reads what they hold. Never writes, never fetches.

The verdict rests on this file, so two rules. Whatever cannot be read is an error on the repo,
never a clean repo. And the user's git config must not be able to hide work: status and log
get their options spelled out.

A repo is one clone: its branches, its stashes and every worktree, found once however many
worktrees lie about. The dict `scan` fills:

  path name key owner repo host web   where it is, here and on the web
  nested                              a submodule
  branches trees stashes              items, see `scan`
  remotes remote                      how many are set up, and whether one was ever heard from
  origin                              {branch: tip} of origin (or the first remote), as of the last fetch
  commit edit new merge n             what is only on this machine, merge counts the checkouts with a merge
                                      not committed; n adds those and the stashes
  other                               commits on no remote by somebody else, or merges git made alone
  behind fetched                      as of the last fetch, which lidless never does itself
  ignored                             [(bytes, path)], None until `sizes` has run
  ci prs mine fail                    from github.py
  scanned                             what `keep` saved, of the repo, each branch and each worktree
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
# git shrugs these off with exit status 0, but they mean that something was not read
_ALARMS = ("could not open directory", "ignoring broken ref", "ignoring ref with broken name", "unable to access")
# they would point every command at one repo when lidless runs from a git hook
_LOCAL = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
          "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_PREFIX", "GIT_CEILING_DIRECTORIES")
# status may not refresh the index, nothing may start a daemon, ask for a password or print signatures
_ALWAYS = ("-c", "core.fsmonitor=false", "-c", "log.showSignature=false", "-c", "log.mailmap=false")
SKIP = {"node_modules", ".git", ".cache", ".Trash"}
TRUNK = {"main", "master", "develop", "dev", "trunk"}
_OID = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
LETTER = {"feature": "F", "feat": "F", "hotfix": "H", "bugfix": "B", "fix": "B", "review": "R",
          "release": "L", "chore": "C"}


class GitError(Exception):
  pass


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
    raise GitError(said[0] if said else "git %s failed" % args[0])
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


def unpushed(r, *revs):
  """(yours, other) commits on no remote. Without a remote every one is yours to lose."""
  if not revs:
    return 0, 0
  every = int(git(r["path"], "rev-list", "--count", *revs, "--not", "--remotes"))
  if not every or not r["remote"]:
    return every, 0
  if not r["me"]:
    return every, 0
  mine = ["--fixed-strings", "--regexp-ignore-case"] + ["--author=<%s>" % e for e in r["me"]] + list(revs) + ["--not", "--remotes"]
  own = int(git(r["path"], "rev-list", "--count", "--no-merges", *mine))
  if own < every:
    # a merge only holds work where it differs from every parent: a conflict solved by hand
    merges = git(r["path"], "log", "--merges", "--cc", "--no-ext-diff", "--no-textconv", "--no-color", "--format=%x00%H%x00", *mine)
    own += sum(bool(diff.strip()) for diff in merges.split("\0")[2::2])
  return own, every - own


def new_repo(path, error="", name="", nested=False):
  return {"path": path, "name": name or os.path.basename(path), "nested": nested, "key": "", "owner": "", "repo": "", "host": "", "web": "",
          "branches": [], "trees": [], "stashes": [], "bricks": [], "commit": 0, "edit": 0, "new": 0, "merge": 0, "n": 0, "other": 0,
          "behind": 0, "fetched": None, "remotes": 0, "remote": False, "me": [], "ignored": None, "origin": {}, "ci": {}, "prs": 0, "mine": [],
          "fail": 0, "error": error}


def _item(kind, name, **k):
  out = {"kind": kind, "name": name, "letter": "", "oid": "", "ts": 0, "subject": "", "commit": 0, "other": 0, "edit": 0, "new": 0,
         "files": [], "behind": 0, "up": False, "tree": "", "path": "", "branch": "", "clear": False, "pr": None, "merged": None,
         # not finished: the word, a merge to commit, what a rebase is about, and whether that bars it from going
         # came: the ids a rebase or bisect started from
         "doing": "", "merge": 0, "rebasing": "", "step": "", "held": False, "came": [],
         # a worktree: the ids its commits are counted from, the main checkout, `worktree lock`, and without a branch
         # the remote or local branch that holds its commit, who wrote what nothing holds, and that GitHub had no proof
         "tips": [], "main": False, "locked": False, "upon": "", "local": "", "by": "", "unproven": False}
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


def holders(p, oid, remotes, default):
  """(remote branch, local branch) that hold a commit, "" for none; of several the most telling one."""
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
    if symref or kind == "remotes" and branch == "HEAD":
      continue
    rank = tip != oid, branch != default and branch not in TRUNK, branch != default, name
    best[kind] = min(rank, best.get(kind, rank))
  return tuple(best[kind][-1] if kind in best else "" for kind in ("remotes", "heads"))


def author(p, oid):
  """Who wrote most of the commits on no remote."""
  names = Counter(git(p, "log", "--format=%an", oid, "--not", "--remotes", "--").rstrip("\n").split("\n")).most_common()
  more = len(names) - 1
  return glyphs.clean(names[0][0]) + (" and %s" % ("1 other" if more == 1 else "%d others" % more) if more else "")


def scan(found, emails=()):
  """Everything git knows about one clone. An error ends up in the dict, with what was read so far."""
  r = new_repo(*found)
  if not found.error:
    try:
      _scan(r, emails)
    except Exception as e:  # whatever it was, this repo has not been read
      r["error"] = str(e) if isinstance(e, GitError) else "%s: %s" % (type(e).__name__, e)
  keep(r)
  tally(r)
  return r


def _scan(r, emails):
  p = r["path"]
  git(p, "rev-parse", "--git-dir")  # says why when git refuses the repo altogether
  bare = maybe(p, "config", "--type=bool", "core.bare") == "true"
  remotes = git(p, "remote").split()
  r["remotes"] = len(remotes)
  origin = "origin" if "origin" in remotes or not remotes else remotes[0]
  if remotes:
    r["host"], r["owner"], r["repo"] = web(maybe(p, "remote", "get-url", origin))
    r["web"] = "https://%s/%s/%s" % (r["host"], r["owner"], r["repo"]) if r["host"] else ""
  refs = git(p, "for-each-ref", "refs/remotes", "--format=%(objectname) %(refname)").split("\n")
  r["remote"] = bool(refs[0])
  prefix = "refs/remotes/%s/" % origin
  r["origin"] = {ref[len(prefix):]: oid for oid, _, ref in (line.partition(" ") for line in refs) if ref.startswith(prefix)}
  default = maybe(p, "symbolic-ref", "--quiet", prefix + "HEAD")[len(prefix):]
  where = [p]
  if maybe(p, "config", "--type=bool", "extensions.worktreeConfig") == "true":  # each may have its own
    where += [w for w in re.findall(r"^worktree (.+)$", maybe(p, "worktree", "list", "--porcelain"), re.M)[1:] if os.path.isdir(w)]
  mine = [maybe(d, "config", "--get-all", k + ".email") for d in where for k in ("user", "author", "committer")]
  mine += [os.environ.get(k, "") for k in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL", "EMAIL")]
  r["me"] = sorted({e.lower() for e in " ".join(mine).split() + list(emails)})

  merged = set()
  for base in ("HEAD", "develop", "dev"):
    if maybe(p, "rev-parse", "--verify", "--quiet", "refs/remotes/origin/" + base):
      merged |= set(git(p, "for-each-ref", "refs/heads", "--merged", "refs/remotes/origin/" + base, "--format=%(refname)").split())
  fmt = "%00".join("%%(%s)" % f for f in ("refname", "objectname", "upstream", "upstream:track", "committerdate:unix", "worktreepath", "contents:subject"))
  for line in git(p, "for-each-ref", "refs/heads", "--format=" + fmt).split("\n"):
    if not line:
      continue
    ref, oid, up, track, ts, tree, subject = line.split("\0")
    name = ref[len("refs/heads/"):]
    up = up.startswith("refs/remotes/") and "gone" not in track  # a branch may also track a local one
    own, other = (0, 0) if up and "ahead" not in track else unpushed(r, oid)
    behind = re.search(r"behind (\d+)", track)
    r["branches"].append(_item("branch", name, letter=letter(name), oid=oid, up=up, ts=int(ts or 0), subject=subject,
                               behind=int(behind[1]) if behind else 0, commit=own, other=other,
                               tree="" if bare and tree == p else tree,  # a bare clone's HEAD is no checkout
                               # checked out means in use, or only just made
                               clear=ref in merged and name not in TRUNK and not own + other and (not tree or bare and tree == p)))

  held = set()  # branches a rebase or bisect will return to, while their checkout is detached
  names = {b["name"] for b in r["branches"]}
  for i, block in enumerate(git(p, "worktree", "list", "--porcelain").strip().split("\n\n")):
    kv = dict((line.split(" ", 1) + [""])[:2] for line in block.split("\n"))
    d = p if i == 0 else kv.get("worktree", "")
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
      # moved by hand, so its files are somewhere unseen; its commits are still here to count
      r["trees"].append(_item("tree", os.path.basename(d), letter="W", oid=kv.get("HEAD", "").strip("0") and kv["HEAD"], branch=kv.get("branch", "")[len("refs/heads/"):]))
      r["error"] = "worktree %s is gone or moved: git worktree repair, or prune" % os.path.basename(d)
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
              tips=loose + ([oid] if oid and not branch else []), locked="locked" in kv,
              main=os.path.basename(d) == "base" if bare else i == 0, **state)
    if detached(t) and not t["doing"]:
      t["upon"], t["local"] = holders(p, oid, remotes, default)
      if other and not t["upon"] and not t["local"]:
        t["by"] = author(p, oid)
    r["trees"].append(t)
    for b in r["branches"]:
      if b["name"] == branch:
        _join(b, t, state)
        break
    else:
      if branch:  # checked out but without a commit yet
        r["branches"].append(_item("branch", branch, letter=letter(branch), tree=d, files=files, edit=t["edit"], new=t["new"], **state))

  for b in r["branches"]:
    if b["name"] in held or b["held"]:
      b.update(held=True, clear=False)

  # `git stash list` wants a work tree and fails in a bare clone, the reflog does not
  if git(p, "for-each-ref", "refs/stash"):
    for line in git(p, "log", "-g", "--format=%gd%x00%ct%x00%gs", "refs/stash", "--").rstrip("\n").split("\n"):
      name, ts, subject = line.split("\0")
      r["stashes"].append(_item("stash", name.replace("refs/", ""), letter="S", ts=int(ts), subject=subject))
  common = os.path.join(p, git(p, "rev-parse", "--git-common-dir").rstrip("\n"))
  dirs = [common]
  if os.path.isdir(os.path.join(common, "worktrees")):
    dirs += [e.path for e in os.scandir(os.path.join(common, "worktrees"))]
  for d in dirs:  # a stopped rebase or merge keeps its autostash out of the stash list
    for f in ("rebase-merge/autostash", "rebase-apply/autostash", "MERGE_AUTOSTASH"):
      if os.path.exists(os.path.join(d, f)):
        r["stashes"].append(_item("stash", "autostash", letter="S", ts=int(os.path.getmtime(os.path.join(d, f))), subject="set aside by a rebase or merge that has stopped"))
  r["behind"] = max([b["behind"] for b in r["branches"]] or [0])
  r["fetched"] = _fetched(common, dirs)
  r["commit"], r["other"] = count(r)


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
  return (newest(os.path.join(d, "FETCH_HEAD") for d in dirs)
          or newest(os.path.join(common, f) for f in ("refs/remotes/origin/HEAD", "packed-refs")))


def count(r, safe=()):
  """Commits on no remote over the whole clone. One held by a branch and three worktrees is one commit."""
  items = r["branches"] + r["trees"]
  tips = {i["oid"] for i in items if i["oid"]}.union(*(i["came"] for i in items))
  return unpushed(r, *_revs(tips - set(safe)))


def keep(r):
  """Save what the scan found: every answer from GitHub starts from it, so a later one can take it back."""
  r["scanned"] = r["commit"], r["other"], {}  # the last: worktrees that count differently, see github.recount
  for b in r["branches"]:
    b["scanned"] = b["commit"], b["other"], b["clear"]
  for t in r["trees"]:
    t["scanned"] = t["commit"], t["other"]


def tally(r):
  """The sums and the order that follow from the items. Runs again when GitHub has answered."""
  r["edit"], r["new"], r["merge"] = (sum(t[k] for t in r["trees"]) for k in ("edit", "new", "merge"))
  r["n"] = r["commit"] + r["edit"] + r["new"] + r["merge"] + len(r["stashes"])
  # new lists: another thread may be reading these, and a list is empty while it is sorted in place
  r["branches"], r["trees"] = sorted(r["branches"], key=urgency), sorted(r["trees"], key=urgency)
  # a checkout with a branch holds commits of its own only when a detached start left them behind
  r["bricks"] = sorted(r["branches"] + [t for t in r["trees"] if not t["branch"] or t["commit"]], key=urgency)


def urgency(b):
  return -bool(b["commit"]), -bool(b["edit"] + b["new"] + b["merge"] or b["doing"]), -b["clear"], -b["ts"]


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


def load(roots, depth=4, emails=(), skip=()):
  return order([r for _, r in each(lambda f: scan(f, emails), discover(roots, depth, skip))])
