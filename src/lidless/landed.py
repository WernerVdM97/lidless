"""Has the work of a branch or a stash reached a base in another form? Never writes, never fetches.

Someone deletes a branch on a yes, so whatever is in doubt or cannot be read is a no. Against one base:

  ancestor  the tip is in it
  patch     the whole diff from the fork, line numbers aside, is that of one commit on it since the fork
  content   every file version the tip changed was on it, at that path, after the fork

A remote base goes before a local one. See `prove` and `prove_stashes`, and `look`, which keeps the answers.
"""
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time

from . import github, repos

_TRUNKS = ("main", "master", "develop", "dev", "trunk")  # repos.TRUNK, in the order they are asked
# every setting that changes what a patch looks like is spelled out, here or in _DIFF
# the setting for replace refs wins from GIT_NO_REPLACE_OBJECTS
_CONFIG = ("-c", "diff.suppressBlankEmpty=false", "-c", "core.useReplaceRefs=false", "-c", "log.showRoot=true", "-c", "log.diffMerges=separate")
_DIFF = ("diff-tree", "-r", "-z", "--no-renames", "--full-index", "--no-color", "--no-ext-diff", "--no-textconv",
         "--ignore-submodules=none", "--submodule=short", "-O" + os.devnull)
_PATCH = ("-p", "-U3", "--inter-hunk-context=0", "--diff-algorithm=myers", "--no-indent-heuristic", "--src-prefix=a/", "--dst-prefix=b/")
_READING = threading.Lock()
_HEADER = re.compile(rb"(?m)^([0-9a-f]{40}(?:[0-9a-f]{24})?)\0")


def _git(d, *args, input=b""):
  """`repos.git` in bytes, and blind to replace refs and grafts, which can both fake a proof."""
  env = {k: v for k, v in os.environ.items() if k not in repos._LOCAL and k != "GIT_DIFF_OPTS" and not k.endswith("_PATHSPECS")}
  env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="none", LC_ALL="C",
             GIT_NO_REPLACE_OBJECTS="1", GIT_GRAFT_FILE="",
             GIT_INDEX_FILE="/nowhere/index")  # with one, diff-tree may read a file of the checkout in place of its blob
  if repos._module(d):
    env["GIT_WORK_TREE"] = d
  try:
    p = subprocess.run(("git", "-C", d) + repos._ALWAYS + _CONFIG + args, input=input, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, env=env, timeout=repos.TIMEOUT)
  except (subprocess.TimeoutExpired, OSError) as e:
    raise repos.GitError("git %s: %s" % (args[0], e))
  said = os.fsdecode(p.stderr)
  if p.returncode or any(a in said for a in ("error:", "fatal:") + repos._ALARMS):
    error = repos.GitError(said.strip() or "git %s failed" % args[0])
    error.silent = p.returncode == 1 and not said.strip()  # how merge-base says there is none
    raise error
  return p.stdout


def _or_none(fn):
  """One that cannot be read is not proven, and costs the others nothing."""
  def run(x):
    try:
      return fn(x)
    except Exception:
      return None
  return run


def _each(fn, items):
  return {k: v for k, v in repos.each(_or_none(fn), items) if v is not None}


def _unheld(path, tip, *without):
  """Does tip have a commit that `without` does not."""
  return bool(_git(path, "rev-list", "-n1", tip, "--not", *without))


def bases(r):
  """[(name, oid, local)] of a repo dict: the trunks of the remote, then local trunks that hold more."""
  return _bases(r)[0]


def _bases(r):
  """(bases, could all of it be read)"""
  p, out, whole = r["path"], [], True
  try:
    remotes = os.fsdecode(_git(p, "remote")).split()
  except repos.GitError:
    return [], False
  remote = "origin" if "origin" in remotes or not remotes else remotes[0]
  default = ""
  try:
    prefix = "refs/remotes/%s/" % remote
    default = os.fsdecode(_git(p, "symbolic-ref", "--quiet", prefix + "HEAD")).strip()[len(prefix):]
  except repos.GitError:
    pass
  names = [n for n in dict.fromkeys((default,) + _TRUNKS) if n]
  seen = set()
  for name in names + ["HEAD"]:  # HEAD by that name only when what it points at is not known
    oid = r["origin"].get(name)
    if oid and oid not in seen:
      seen.add(oid)
      out.append(("%s/%s" % (remote, name), oid, False))
  local = {b["name"]: b["oid"] for b in r["branches"]}
  ours = set()
  for name in names:
    oid = local.get(name)
    if oid and oid not in ours and oid not in seen:
      try:
        if _unheld(p, oid, *seen):
          ours.add(oid)
          out.append((name, oid, True))
      except repos.GitError:
        whole = False
  return out, whole


# what differs ----------------------------------------------------------
def _entry(info, name):
  """(old mode, new mode, new oid, path) of one file in `diff-tree --raw -z`: `:old new oldoid oid letter`."""
  old, new, _, oid, _ = info[1:].split(b" ")
  return old, new, oid, name


def _raw(path, old, new):
  t = _git(path, *_DIFF, "--raw", "--no-abbrev", old, new).split(b"\0")[:-1]
  return [_entry(info, name) for info, name in zip(t[::2], t[1::2])]


def _shape(entries):
  return frozenset((old, new, name) for old, new, _, name in entries)


def _versions(entries):
  """(mode, oid, path) after the change; a deletion has mode and oid of zeros."""
  return {(new, oid, name) for _, new, oid, name in entries}


def _patch(diff):
  """(the patch without line numbers, [(old blob, old lines of a hunk, number of the first)]) of one diff."""
  out, hunks = [], []
  for part in re.split(rb"(?m)^(?=diff --git )", diff):
    if not re.search(rb"(?m)^Binary files .* differ$", part):  # else the blob ids are all there is
      index = re.search(rb"(?m)^index ([0-9a-f]+)\.\.[0-9a-f]+(?: (\d+))?\n", part)
      if index:
        part = part[:index.start()] + part[index.end():]
        module = index[2] == b"160000" or b"\ndeleted file mode 160000\n" in part[:index.start() + 1]
        if index[1].strip(b"0") and not module:  # a new file has no old side, a submodule one line
          bits = re.split(rb"(?m)^@@ -(\d+).*\n", part)
          for at, body in zip(bits[1::2], bits[2::2]):
            hunks.append((index[1], [line[1:] for line in body.split(b"\n") if line[:1] in (b" ", b"-")], int(at)))
    out.append(re.sub(rb"(?m)^@@ .*$", b"@@", part))
  return b"".join(out), hunks


def _once(path, hunks):
  """Does the old side of every hunk stand exactly once in its file. If not, the same patch may be an
  edit of another place. None when a file is not there to look in."""
  if not hunks:
    return True
  wanted = sorted({oid for oid, _, _ in hunks})
  data = _git(path, "cat-file", "--batch", input=b"".join(o + b"\n" for o in wanted))
  text, at = {}, 0
  for oid in wanted:
    end = data.index(b"\n", at)
    head = data[at:end].split()
    if len(head) != 3:
      return None
    if head[1] != b"blob":
      return False
    size = int(head[2])
    lines = data[end + 1:end + 1 + size].split(b"\n")
    text[oid] = b"\n" + b"\n".join(lines[:-1] if lines[-1] == b"" else lines) + b"\n"
    at = end + size + 2
  for oid, lines, _ in hunks:
    if not lines:  # the file was empty
      continue
    block = b"\n" + b"\n".join(lines) + b"\n"
    first = text[oid].find(block)
    if first < 0 or text[oid].find(block, first + 1) >= 0:
      return False
  return True


def _same_place(path, hunks, theirs):
  """Is the old side of each hunk the same block to git, and not an equal one that took its place."""
  moves = {}
  for (old, lines, at), (new, _, there) in zip(hunks, theirs):
    if old != new and (old, new) not in moves:
      diff = _git(path, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "--text", "-O" + os.devnull, "--diff-algorithm=myers", "-U0",
                  "--inter-hunk-context=0", old.decode(), new.decode())
      moves[old, new] = [tuple(int(n or 1) for n in m) for m in re.findall(rb"(?m)^@@ -(\d+)(?:,(\d+))? \+\d+(?:,(\d+))? @@", diff)]
    shift = 0
    for start, gone, came in moves.get((old, new), ()):
      first = start if gone else start + 1
      if first + gone <= at:
        shift += came - gone
      elif first < at + len(lines):
        return False
    if there != at + shift:
      return False
  return True


# the base --------------------------------------------------------------
class _History:
  """What happened on one base since the oldest of the forks, read in one go."""

  def __init__(self, path, base, forks, changes, patches):
    self.path, self.base, self.changes, self.patches = path, base, changes, patches
    old = forks
    if len(forks) > 1:
      try:
        old = _git(path, "merge-base", "--octopus", *forks).decode().split()
      except repos.GitError:
        old = []  # nothing in common: all of it
    revs = "".join([base + "\n"] + ["^%s\n" % o for o in old])
    lines = _git(path, "rev-list", "--topo-order", "--parents", "--stdin", input=revs.encode()).decode().split("\n")
    self.graph = {c: parents for c, *parents in (line.split() for line in lines if line)}  # newest first
    new = [c for c in self.graph if c not in changes and self.graph[c]]
    if new:
      read = self._diffs(new, "--raw", "--no-abbrev").split(b"\0")[:-1]
      found = {c: [] for c in new}  # git says nothing of a commit that changes nothing
      tokens = iter(read)
      for t in tokens:
        if t[:1] == b":":
          found[at].append(_entry(t, next(tokens)))
        else:
          at = t.decode()
      changes.update(found)

  def _diffs(self, commits, *how):
    """Each commit against its first parent."""
    pairs = "".join("%s %s\n" % (c, self.graph[c][0]) for c in commits)
    return _git(self.path, *_DIFF, "--stdin", *how, input=pairs.encode())

  def since(self, fork):
    """(commits since the fork, newest first; those of them on the first-parent line)"""
    reach, todo = set(), [fork]
    while todo:
      c = todo.pop()
      if c in self.graph and c not in reach:
        reach.add(c)
        todo += self.graph[c]
    line, c = [], self.base
    while c in self.graph and c not in reach:
      line.append(c)
      c = (self.graph[c] or [""])[0]
    return [c for c in self.graph if c not in reach], line

  def patch(self, part, commits):
    """The one commit that made this very change, "" for none, None when that cannot be told."""
    shape = _shape(part.entries)  # by paths first, which costs no patch
    like = [c for c in commits if shape and len(self.graph[c]) == 1 and _shape(self.changes[c]) == shape]
    if not like:
      return ""
    want, hunks = part.patch()
    want = hashlib.sha256(want).digest()
    none = ""
    for k in range(0, len(like), 16):
      some = like[k:k + 16]
      with _READING:  # tips are proven side by side, and most ask for the same patches
        new = [c for c in some if c not in self.patches]
        fields = _HEADER.split(self._diffs(new, *_PATCH)) if new else ()
        for c, diff in zip(fields[1::2], fields[2::2]):
          text, theirs = _patch(diff)
          self.patches[c.decode()] = hashlib.sha256(text).digest(), theirs
      for c in some:
        text, theirs = self.patches.get(c, (None, ()))
        once = text == want and _once(self.path, hunks + theirs)
        if once and _same_place(self.path, hunks, theirs):
          return c
        if once is None:
          none = None
    return none

  def content(self, versions, line):
    """(were all of them there, the one commit that brought them or "")"""
    seen, one = set(), ""
    for c in reversed(line):
      here = _versions(self.changes.get(c, ()))
      one = one or (c if versions <= here else "")
      seen |= versions & here
    return seen == versions, one

  def prove(self, parts, fork):
    """(kind, commit) when every part is on this base, False when not, None when that cannot be told."""
    commits, line = self.since(fork)
    found = []
    for part in parts:
      if not part.versions:  # nothing in it
        continue
      c = self.patch(part, commits)
      if c:
        found.append(("patch", c))
        continue
      there, one = self.content(part.versions, line)
      if not there:
        return None if c is None else False
      found.append(("content", one))
    if not found:  # an empty diff proves nothing
      return False
    kinds, at = {k for k, _ in found}, {c for _, c in found}
    return "patch" if kinds == {"patch"} else "content", at.pop() if len(at) == 1 else ""


# proving ---------------------------------------------------------------
def _fork(path, tip, base):
  """The one merge base, else "": with none, or several as after a criss-cross merge, there is no saying what is new."""
  try:
    forks = _git(path, "merge-base", "--all", base, tip).decode().split()
  except repos.GitError as e:
    if getattr(e, "silent", False):
      return ""
    raise
  return forks[0] if len(forks) == 1 else ""


class _Change:
  """What differs between two commits. No entries, and it has no patch: nothing to look for."""

  def __init__(self, path, old, new):
    self.path, self.old, self.new = path, old, new
    self.entries = _raw(path, old, new)
    self.versions = _versions(self.entries)

  def patch(self):
    return _patch(_git(self.path, *_DIFF, *_PATCH, self.old, self.new))


class _Files:
  """The untracked files of a stash, a commit without a parent: only their versions can be looked for."""
  entries = ()

  def __init__(self, path, commit):
    self.versions = set()
    for f in _git(path, "ls-tree", "-r", "-z", "--full-tree", commit).split(b"\0")[:-1]:
      info, _, name = f.partition(b"\t")
      mode, _, oid = info.split()
      self.versions.add((mode, oid, name))


def _stash_parts(path, oid, parents):
  """The work, what was staged, and the untracked files."""
  head = parents[0]
  return [_Change(path, head, oid), _Change(path, head, parents[1])] + [_Files(path, p) for p in parents[2:]]


def _prove(path, anchors, parts, bases, ancestry, nos):
  """{key: proof}. anchors: {key: commit whose fork with a base counts}, parts(key, fork): what to look for.
  nos gets a (key, base) for every no that was read to the end, which an error is not."""
  out = {}
  try:
    shallow = _git(path, "rev-parse", "--is-shallow-repository").strip() != b"false"
  except repos.GitError:
    return out
  changes, patches = {}, {}  # of the commits of the bases, which share most of them
  for local in (False, True):
    group = [b for b in bases if b[2] == local]
    pending = [k for k in anchors if k not in out]
    found = _each(lambda ab: _fork(path, *ab), list({(anchors[k], oid) for k in pending for _, oid, _ in group}))
    forks = {(k, oid): found[anchors[k], oid] for k in pending for _, oid, _ in group if (anchors[k], oid) in found}
    if ancestry:
      for name, oid, _ in group:
        for k in pending:
          if k not in out and forks.get((k, oid)) == k:
            out[k] = {"kind": "ancestor", "commit": k, "base": name, "local": local}
    if shallow:  # history that ends early makes old files look new
      nos.update((k, b) for b in group for k in pending if k not in out and (k, b[1]) in forks)
      continue
    for base in group:
      name, oid, _ = base
      nos.update((k, base) for k in pending if k not in out and forks.get((k, oid)) == "")
      todo = [k for k in pending if k not in out and forks.get((k, oid))]
      wanted = _each(lambda k: parts(k, forks[k, oid]), todo)
      if not wanted:
        continue
      every = sorted({forks[k, oid] for k in wanted})
      read = _or_none(lambda fs: _History(path, oid, fs, changes, patches))
      history = read(every)
      # what one fork cannot reach back to must not cost the others
      histories = {f: history or read([f]) for f in every}
      found = _each(lambda k: histories[forks[k, oid]].prove(wanted[k], forks[k, oid]), list(wanted))
      for k, proof in found.items():
        if proof:
          out[k] = {"kind": proof[0], "commit": proof[1], "base": name, "local": local}
        else:
          nos.add((k, base))
  return out


def prove(path, tips, bases, nos=None):
  """{tip: {"kind", "commit", "base", "local"}} for the tips that are proven to be on one of the bases."""
  return _prove(path, {t: t for t in tips}, lambda tip, fork: [_Change(path, fork, tip)], bases, True,
                set() if nos is None else nos)


def prove_stashes(path, stashes, bases, nos=None, remote=None, there=("--remotes",)):
  """The same for stashes, [(oid, [parents])]: every part that is not empty must be on the one base. remote:
  all the remote bases there are, when `bases` is not all of them. there: as the repo has it."""
  def real(stash):
    oid, parents = stash
    if len(parents) not in (2, 3):
      return None
    # the parents must be the ones git has: a caller's log may have followed a replace ref
    if _git(path, "rev-list", "--no-walk", "--parents", oid).decode().split() != [oid] + list(parents):
      return None
    return list(parents)

  found = _each(real, [(oid, tuple(parents)) for oid, parents in stashes])
  unheld = _each(lambda head: _unheld(path, head, *there), list({p[0] for p in found.values()}))
  # commits on no remote may be held by the stash alone, so they have to be on a remote base themselves
  alone = [head for head, only in unheld.items() if only]
  remote = [b for b in bases if not b[2]] if remote is None else remote
  unsafe = set()
  safe = prove(path, alone, remote, unsafe) if alone else {}
  nos = set() if nos is None else nos
  parents = {}
  for (oid, _), p in found.items():
    head = p[0]
    if head in safe or unheld.get(head) is False:
      parents[oid] = p
    elif unheld.get(head) and all((head, b) in unsafe for b in remote):
      nos.update((oid, b) for b in bases)
  return _prove(path, {oid: p[0] for oid, p in parents.items()}, lambda oid, fork: _stash_parts(path, oid, parents[oid]), bases, False, nos)


# kept answers ----------------------------------------------------------
SHAPE = 1  # of the file and of the proofs: a new number whenever one of them changes, and old answers go
KEEP_S = 30 * 86400
_KINDS = ("", "ancestor", "patch", "content")  # "" is a no
_ID = re.compile(r"(?:[0-9a-f]{40}(?:[0-9a-f]{24})?)?\Z")
_lock = threading.Lock()
_mem = {}  # what this run has to add to the file, {path: {"depth", "bases", "answers"}}


def cache_path():
  return os.path.join(os.path.dirname(github.cache_path()), "landed.json")


def _seal(*what):
  """Over an entry and where it stands: one that was damaged, edited or moved is dropped."""
  return hashlib.sha256(json.dumps(what).encode()).hexdigest()


def _sound_answer(path, depth, key, e):
  """[commit of the base, kind, commit on it, last asked, remote refs (a stash), seal]"""
  try:
    base, kind, commit, at, refs, seal = e
    return (kind in _KINDS and bool(_ID.match(base) and _ID.match(commit)) and isinstance(at, (int, float))
            and seal == _seal(path, depth, key, base, kind, commit, refs))
  except (TypeError, ValueError):
    return False


def _sound_bases(path, depth, e):
  """[what of the scan they came from, [[name, oid, local]], last asked, seal]"""
  try:
    sig, found, at, seal = e
    return isinstance(at, (int, float)) and seal == _seal(path, depth, sig, found)
  except (TypeError, ValueError):
    return False


def _load():
  """The file without what is of the wrong shape or too old."""
  try:
    with open(cache_path(), encoding="ascii") as f:
      got = json.load(f)
    if got["shape"] != SHAPE:
      return {}
    stored = got["repos"].items()
  except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
    return {}
  now, out = time.time(), {}
  for path, c in stored:
    try:
      depth = c["depth"]
      answers = {k: e for k, e in c["answers"].items() if _sound_answer(path, depth, k, e) and now - e[3] < KEEP_S}
      found = c["bases"] if _sound_bases(path, depth, c["bases"]) and now - c["bases"][2] < KEEP_S else None
      if answers or found:
        out[path] = {"depth": depth, "bases": found, "answers": answers}
    except (KeyError, TypeError, AttributeError, RecursionError):
      pass
  return out


def _merge(old, new):
  """One repo from the file and what is to be added. Another depth makes the old worthless."""
  if not old or new and old["depth"] != new["depth"]:
    return new
  if not new:
    return old
  return {"depth": new["depth"], "bases": new["bases"] or old["bases"], "answers": dict(old["answers"], **new["answers"])}


def save():
  """Write what `look` has found, once all repos are done. Without a place to write, it is only not kept."""
  with _lock:
    if not _mem:
      return
    data = _load()
    for path, c in _mem.items():
      data[path] = _merge(data.get(path), c)
    tmp = None
    try:
      os.makedirs(os.path.dirname(cache_path()), mode=0o700, exist_ok=True)
      fd, tmp = tempfile.mkstemp(prefix="landed.", dir=os.path.dirname(cache_path()))  # 600, a name of its own
      try:
        f = os.fdopen(fd, "w", encoding="ascii")
      except OSError:
        os.close(fd)
        raise
      with f:
        json.dump({"shape": SHAPE, "repos": data}, f)
      os.replace(tmp, cache_path())
      _mem.clear()
    except OSError:
      if tmp:
        try:
          os.remove(tmp)
        except OSError:
          pass


def _common(path):
  """The git folder that all worktrees share, found without asking git, or None."""
  try:
    d = os.path.join(path, ".git")
    if os.path.isfile(d):
      with open(d, "rb") as f:
        d = os.path.join(path, os.fsdecode(f.read().rstrip(b"\r\n"))[len("gitdir: "):])
    elif not os.path.isdir(d):
      d = path  # bare, or a submodule without a checkout
    if os.path.isfile(os.path.join(d, "commondir")):
      with open(os.path.join(d, "commondir"), "rb") as f:
        d = os.path.join(d, os.fsdecode(f.read().rstrip(b"\r\n")))
    return d if os.path.isfile(os.path.join(d, "HEAD")) else None
  except (OSError, ValueError):
    return None


def _read(path):
  """A file's bytes, b"" when there is none."""
  try:
    with open(path, "rb") as f:
      return f.read()
  except FileNotFoundError:
    return b""


def _depth(common):
  """What the history of a shallow clone ends at. None when that cannot be told: then nothing is kept."""
  try:
    return common and hashlib.sha256(_read(os.path.join(common, "shallow"))).hexdigest()
  except OSError:
    return None


def _refs(common):
  """All remote refs, which decide whether a stash stands on something that is held. None when they are not files."""
  if not common or os.path.exists(os.path.join(common, "reftable")):
    return None
  try:
    h = hashlib.sha256(_read(os.path.join(common, "packed-refs")))
    for top, dirs, files in os.walk(os.path.join(common, "refs", "remotes")):
      dirs.sort()
      for name in sorted(files):
        at = os.path.join(top, name)
        h.update(os.fsencode(at) + b"\0" + _read(at) + b"\0")
    return h.hexdigest()
  except OSError:
    return None


def _stash_ids(common):
  """The stashes from the reflog, [] for none, None when it is not there to read."""
  try:
    log = _read(os.path.join(common, "logs", "refs", "stash"))
    found = [line.split(b" ")[1].decode() for line in log.splitlines()]
    return found if found and all(map(_ID.match, found)) else None
  except (OSError, TypeError, IndexError, ValueError):
    return None


def _asked(r):
  """({tips with commits on no remote: may a local base be asked}, is there a stash)"""
  ids = lambda i: {i["oid"], *i["came"]} - {""}
  asked, unpushed = repos.asked(r), {}
  for i in asked:
    if i["kind"] != "stash":
      trunk = repos.trunk(r, i["name"] if i["kind"] == "branch" else i["branch"])  # it would be landed on itself
      unpushed.update((t, not trunk or unpushed.get(t, False)) for t in ids(i))
  return unpushed, any(i["kind"] == "stash" for i in asked)


def _key(what, oid, base):
  return "%s %s %s %s" % (what, oid, "l" if base[2] else "r", base[0])


class _Kept:
  """What the cache holds about one repo, and what there is to ask of it."""

  def __init__(self, r, data):
    self.r, self.path = r, r["path"]
    self.tips, stashed = _asked(r)
    self.empty = not self.tips and not stashed
    if self.empty:
      return
    self.common = _common(self.path)
    self.depth = _depth(self.common)
    with _lock:
      c = _merge(data.get(self.path), _mem.get(self.path))
    self.c = c if c and self.depth is not None and c["depth"] == self.depth else {"bases": None, "answers": {}}
    self.refs = _refs(self.common) if stashed else None
    if self.refs and r["there"] != ["--remotes"]:
      self.refs = _seal(self.refs, r["there"])
    self.stashes = _stash_ids(self.common) if stashed else []
    local = sorted([b["name"], b["oid"]] for b in r["branches"]
                   if b["name"] in _TRUNKS or r["origin"].get(b["name"], 0) == r["origin"].get("HEAD"))  # or the default
    self.sig = _seal(r["home"], r["remotes"], sorted(r["origin"].items()), local)

  def asked(self):
    """[("t" for a tip, "s" for a stash, id, may a local base be asked)]. A branch on a stash's commit gets the
    stash's answer, which asks for more."""
    stashes = dict.fromkeys(self.stashes)
    return [("t", t, ok) for t, ok in self.tips.items() if t not in stashes] + [("s", s, True) for s in stashes]

  def bases(self):
    """The kept ones, while what they came from is as it was."""
    kept = self.c["bases"]
    return [tuple(b) for b in kept[1]] if kept and kept[0] == self.sig else None

  def keep(self, bases=None, key=None, base="", kind="", commit="", refs=""):
    if self.depth is None:
      return
    now = time.time()
    with _lock:
      new = _mem.get(self.path)
      if not new or new["depth"] != self.depth:
        new = _mem[self.path] = {"depth": self.depth, "bases": None, "answers": {}}
      if bases is not None:
        new["bases"] = [self.sig, bases, now, _seal(self.path, self.depth, self.sig, bases)]
      if key:
        new["answers"][key] = [base, kind, commit, now, refs, _seal(self.path, self.depth, key, base, kind, commit, refs)]

  def entry(self, what, oid, base):
    e = self.c["answers"].get(_key(what, oid, base))
    if e and what == "s" and (self.refs is None or e[4] != self.refs):
      return None
    return e

  def have(self, what, oid, base):
    """The answer at exactly this commit of the base: (kind, commit), or None."""
    e = self.entry(what, oid, base)
    return (e[1], e[2]) if e and e[0] == base[1] else None


def _resolve(oid, bases, have):
  """(proof or None, bases still to ask). have: {(oid, base): (kind, commit)}, "" for a no."""
  for local in (False, True):
    group = [b for b in bases if b[2] == local]
    yes = [(b, have[oid, b]) for b in group if have.get((oid, b), ("",))[0]]
    if yes:
      base, (kind, commit) = min(yes, key=lambda y: y[1][0] != "ancestor")
      return {"kind": kind, "commit": commit, "base": base[0], "local": local}, []
    if any((oid, b) not in have for b in group):
      rest = [b for b in bases if b[2] >= local]
      if any(have.get((oid, b), ("",))[0] for b in rest):
        rest = group
      return None, [b for b in rest if (oid, b) not in have]
  return None, []


def _outside(path, base, ids):
  """Those of ids that are not in base, or cannot be shown to be."""
  try:
    text = "".join(i + "\n" for i in sorted(ids)) + "^%s\n" % base
    return ids & set(_git(path, "rev-list", "--stdin", input=text.encode()).decode().split())
  except repos.GitError:
    if len(ids) == 1:
      return ids
    return set().union(*(_outside(path, base, {i}) for i in ids))  # one that is gone fails them all


def _verified(kept, asked, bases):
  """{(oid, base): answer} of the cache. A yes must still hold: the commit it names is in the base, and so
  is the commit of the base it was found on, one call per base."""
  have = {}
  for base in bases:
    yes, need = [], {}
    for what, oid, local_ok in asked:
      e = kept.entry(what, oid, base) if local_ok or not base[2] else None
      if not e:
        continue
      if not e[1]:
        if e[0] == base[1]:
          have[oid, base] = "", ""
          _touch(kept, what, oid, base, e)
      elif e[1] != "ancestor" or e[2] == oid:
        need[oid] = {e[2], e[0] if e[0] != base[1] else ""} - {""}
        yes.append((what, oid, e))
    ids = set().union(*need.values()) if need else set()
    outside = _outside(kept.path, base[1], ids) if ids else set()
    for what, oid, e in yes:
      if not need[oid] & outside:
        have[oid, base] = e[1], e[2]
        _touch(kept, what, oid, base, e)
  return have


def _touch(kept, what, oid, base, e):
  """Note that it was asked, once a day at most, and on which commit of the base it now holds."""
  if e[0] != base[1] or time.time() - e[3] > 86400:
    kept.keep(key=_key(what, oid, base), base=base[1], kind=e[1], commit=e[2], refs=e[4])


def _log(path):
  """[(oid, [parents])] of the stashes, none when they cannot be read."""
  try:
    lines = _git(path, "log", "-g", "--format=%H %P", "refs/stash", "--").decode().split("\n")
  except repos.GitError:
    return []
  return [(oid, parents) for oid, *parents in (line.split() for line in lines if line)]


def _look(r):
  kept = _Kept(r, _load())
  if kept.empty:
    return {}
  found = kept.bases()
  if found is None:
    found, whole = _bases(r)
    if whole:
      kept.keep(bases=[list(b) for b in found])
  elif time.time() - kept.c["bases"][2] > 86400:
    kept.keep(bases=kept.c["bases"][1])
  log = None
  if kept.stashes is None:
    log = _log(kept.path)
    kept.stashes = [oid for oid, _ in log]
  asked = kept.asked()
  have = _verified(kept, asked, found)

  todo = {}  # {(what, bases to ask): ids}, so that what asks the same is proven together
  for what, oid, local_ok in asked:
    _, ask = _resolve(oid, [b for b in found if local_ok or not b[2]], have)
    if ask:
      todo.setdefault((what, tuple(ask)), []).append(oid)
  for (what, ask), ids in todo.items():
    nos = set()
    if what == "t":
      proven = prove(kept.path, ids, ask, nos)
    else:
      log = _log(kept.path) if log is None else log
      proven = prove_stashes(kept.path, [s for s in log if s[0] in ids], ask, nos, [b for b in found if not b[2]], r["there"])
    said = {(oid, b): ("", "") for oid, b in nos}
    said.update({(oid, b): (p["kind"], p["commit"]) for oid, p in proven.items() for b in ask if (b[0], b[2]) == (p["base"], p["local"])})
    have.update(said)
    if what == "t" or kept.refs is not None:
      for (oid, base), (kind, commit) in said.items():
        kept.keep(key=_key(what, oid, base), base=base[1], kind=kind, commit=commit, refs=kept.refs if what == "s" else "")

  out = {}
  for what, oid, local_ok in asked:
    proof, _ = _resolve(oid, [b for b in found if local_ok or not b[2]], have)
    if proof:
      out[oid] = proof
  return out


def look(r):
  """{oid: proof} for what is proven of a repo dict of `repos.scan`: its tips with commits on no remote, on a
  remote base or else a local one (never a trunk's tip on a local one), and its stashes. Kept answers are used
  and new ones noted for `save`. Never raises."""
  try:
    return _look(r)
  except Exception:
    return {}


def known(rs):
  """{path: {oid: proof or None}} from the cache alone, without git, of the repos where it answers all that
  `look` would ask at the present commits of the bases. A yes is taken at the file's word here, as checking the
  commit it names takes git: ask `look` straight after and let its answer win, so a first frame may show as
  landed what a damaged or forged file claims, until then. Never raises."""
  data, out = _load(), {}
  for r in rs:
    try:
      kept = _Kept(r, data)
      if kept.empty:
        out[r["path"]] = {}
        continue
      found = kept.bases()
      if found is None or kept.stashes is None:
        continue
      got = {}
      for what, oid, local_ok in kept.asked():
        mine = [b for b in found if local_ok or not b[2]]
        have = {(oid, b): a for b in mine for a in (kept.have(what, oid, b),) if a}
        got[oid], ask = _resolve(oid, mine, have)
        if ask:
          break
      else:
        out[r["path"]] = got
    except Exception:
      pass
  return out
