"""Fetches, when asked to. The one file that reaches a git remote, and with `clean.py` the only one that writes to a repo, so its
rules are narrow.

A fetch changes remote branches (refs/remotes/), tags that follow them, FETCH_HEAD and the objects these need,
nothing else, whatever the repo's config says: a mirror clone's own refspec would overwrite local branches. It never
asks anything, since the dashboard has the terminal. And a fetch that failed says so and does not look fresh.
A remote is first asked what it has, then fetched from: what changes here meanwhile is newer than its answer. One that
does not answer is not fetched from.
The user's hooks run as in any fetch of theirs. Whoever uses this calls `end` before lidless quits.

The answer for one repo, see `fetch`:

  path ok        ok only when every remote that was asked has answered
  left_out       why nothing was asked, or ""
  skipped        [(remote, why)] of the remotes that were not asked, while others were
  remotes        [name url ok error gone moved lost heads tags at sign off], url without what may be a password in it
                 gone: [(ref, oid)] of the remote branches that prune took away
                 moved: [(ref, old oid)] of those whose old tip is not in the new one
                 lost: those of gone and moved with commits that no ref here holds any more
                 heads, tags: {name: oid} the remote had just before the fetch, tags peeled, None unless both went well
                 at, sign, off: see `remotes.py`, which keeps them. After a fetch that failed off holds only what is sure
"""
import os
import re
import shlex
import signal
import subprocess
import tempfile
import threading
import time
from urllib.parse import unquote

from . import glyphs, repos

LIMIT = 600  # seconds for one remote
GRACE = 10  # seconds between TERM and KILL
QUIT = 2  # the same when lidless ends
ALONE = 30  # seconds the first one of a host has for itself
ATONCE = 4  # for each host
MOST = 50  # branches of one remote that are fetched by name, see `_strays`
OURS = "refs/remotes/"
PROTOCOLS = ("file", "git", "http", "https", "ssh")
SILENT = {"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "SSH_ASKPASS_REQUIRE": "never", "GCM_INTERACTIVE": "never",
          "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
# no housekeeping, and no bundle, which would leave refs of its own
CONFIG = ("gc.auto=0", "maintenance.auto=false", "fetch.writeCommitGraph=false", "fetch.bundleURI=", "transfer.bundleURI=false",
          "credential.interactive=false", "core.fsmonitor=false")
# these know no -o
PLAIN = {"plink", "putty", "tortoiseplink", "simple"}
MIRROR = "+refs/*:refs/*"
KINDS = ("submodule", "mirror", "no remote", "unreadable", "other")
LATE = "stopped before it was asked"
UNFETCHED = "stopped before it was fetched"  # nothing has changed here
STOPPED = "stopped before it was done"

_lock = threading.RLock()  # git is started under it, so that none slips past `end`
_running = {}  # {process: its _Job}
_over = threading.Event()


# reading ---------------------------------------------------------------
def _git(p, *args, **k):
  """repos.git, until `end`."""
  if _over.is_set():
    raise repos.GitError(LATE)
  return repos.git(p, *args, **k)


def _maybe(p, *args):
  return "" if _over.is_set() else repos.maybe(p, *args)


# what to ask -----------------------------------------------------------
def _config(p):
  """{key: [values]}, None for a key without a value, which git takes for true."""
  out = {}
  for entry in _git(p, "config", "--list", "-z").split("\0"):
    if entry:
      key, eq, value = entry.partition("\n")
      out.setdefault(key, []).append(value if eq else None)
  return out


def _last(conf, key, default=""):
  return (conf.get(key) or [default])[-1]


def _true(conf, key):
  value = _last(conf, key)
  return value is None or value.lower() in ("true", "yes", "on") or bool(re.fullmatch(r"[+-]?0*[1-9]\d*[kmg]?", value.lower()))


def bare_url(text):
  """Without the user, password and query of any URL in it."""
  return re.sub(r"([a-z][\w+.-]*://)(?:[^/\s]*@)?([^\s'\"?]*)(?:\?[^\s'\"]*)?", r"\1\2", text, flags=re.I)


def _shown(url):
  """An address for the screen. A password in it may hold a / or @, and then nobody can tell where it ends: in doubt
  this is the scheme, with the host only where that has a dot and nothing before it."""
  if url.lower().startswith("file:"):
    return url
  m = re.match(r"((?:[a-z][\w+.-]*::?)+/+|//)([^/]*)(.*)", url, re.I | re.S)
  if not m:  # host:path, or a folder
    return re.sub(r"\A([^:@]*:).*@.*", r"\1...", url, flags=re.S)
  scheme, head, rest = m.groups()
  if re.search("[^/]@", rest) or ("@" in rest and ":" in head and "@" not in head):
    name = re.split("[:?#]", head)[0]
    return scheme + (name if "." in name and "@" not in head else "...")
  return scheme + re.split("[?#]", head.rpartition("@")[2] + rest)[0]


def _hidden(said, url):
  """git's words without what `_shown` leaves out of this address, also where git repeats only a part of it."""
  shown = _shown(url)
  if shown == url:
    return said
  said = said.replace(url, shown)
  words, known = (set(re.split(r"[/:@?#&=\s'\"]+", x)) for x in (url, shown))
  for part in words - known - {"git"}:
    if len(part) > 2:
      said = re.sub(r"(?<!\w)%s(?!\w)" % re.escape(part), "...", said)
  return said


def _host(url):
  """The host a URL leads to, also a name from ssh's config; "" for a folder."""
  m = re.match(r"(?!file:)[a-z][\w+.-]*://(?:[^/]*@)?(\[[^\]]*\]|[^/:?#]+)", url, re.I) or re.match(r"(?:[^/:]*@)?(\[[^\]]*\]|[^/:]+):(?!//)", url)
  return m[1].lower() if m else ""


def _refspecs(specs):
  """Those that write remote branches, and the negative ones. None when there is none to pass on."""
  keep = [s for s in specs if s and s.partition(":")[2].startswith(OURS)]
  return keep + [s for s in specs if s and s.startswith("^")] if keep else None


def _refs(p):
  """[(ref, oid, what it points to)] of the remote branches, the last is "" for all but symbolic ones."""
  rows = _git(p, "for-each-ref", "--format=%(refname) %(objectname) %(symref)", OURS).split("\n")
  return [row.split(" ") for row in rows if row]


def _source(specs, ref):
  """The ref of the remote that these refspecs write to this remote branch, "" for none."""
  for spec in specs:
    src, _, dst = spec.lstrip("+").partition(":")
    head, star, tail = dst.partition("*")
    if not star and dst == ref:
      return src
    if star and len(ref) >= len(head + tail) and ref.startswith(head) and ref.endswith(tail):
      return src.replace("*", ref[len(head):len(ref) - len(tail)], 1)
  return ""


def _named(ref, todo, names):
  """The branch of the remote that this remote branch stands for, "" for none. One that no refspec writes any more is
  taken for the branch of its name."""
  source, prefix = _source(todo["refspecs"], ref), OURS + todo["name"] + "/"
  if not source and ref.startswith(prefix) and not any(len(n) > len(todo["name"]) and ref.startswith(OURS + n + "/") for n in names):
    return ref[len(prefix):]
  if source.startswith("refs/heads/"):
    return source[len("refs/heads/"):]
  return "" if source == "HEAD" or source.startswith("refs/") else source


def _off(refs, todo, names, heads):
  """{ref: [oid here, oid the remote has or ""]} of the remote branches of this remote that are not what it has. One that
  stands for no branch was not asked about."""
  out = {}
  for ref, oid in refs.items():
    name = _named(ref, todo, names)
    if name and heads.get(name, "") != oid:
      out[ref] = [oid, heads.get(name, "")]
  return out


def _strays(p, refs, todo, names, heads):
  """Refspecs for the branches that have moved on the remote while none of its refspecs writes them here. Without a right
  side they write no remote branch, but `repos._heard` can then tell whether the old commit is in the new one."""
  moved = {_named(ref, todo, names): has for ref, (_, has) in _off(refs, todo, names, heads).items() if has and not _source(todo["refspecs"], ref)}
  here = repos.here(p, moved.values(), _git) if moved else ()
  return ["refs/heads/" + name for name in sorted(moved) if moved[name] not in here][:MOST]


def _itself(p, common, url):
  """Does this address lead to the clone it stands in, or to a worktree of it? Then a fetch would make remote
  branches of the user's own, and work that is only here would look safe."""
  if _host(url) or "://" in url and not url.startswith("file://"):
    return False
  folder = os.path.join(p, os.path.expanduser(unquote(url[len("file://"):], errors="surrogateescape") if url.startswith("file://") else url))
  for d in (folder, folder + ".git"):  # git tries both
    there = _maybe(d, "rev-parse", "--git-common-dir") if os.path.isdir(d) else ""
    if there and os.path.realpath(os.path.join(d, there)) == os.path.realpath(common):
      return True
  return False


def _link(common):
  """A link under refs/remotes/ that leads out of it, or "". git would write remote branches where it leads."""
  top = os.path.join(common, "refs", "remotes")
  real = os.path.join(os.path.realpath(os.path.dirname(top)), "remotes")
  for path in [top] + [os.path.join(d, n) for d, dirs, files in os.walk(top) for n in dirs + files]:
    if os.path.islink(path) and not (os.path.realpath(path) + os.sep).startswith(real + os.sep):
      return os.path.relpath(path, common)
  return ""


def plan(r):
  """What `fetch` will ask: {left_out, kind, skipped, remotes: [{name url host refspecs raw}], conf, common, names}. raw is
  the address as git has it, not for the screen. kind: in a word why it is left out, one of KINDS."""
  out = {"left_out": "", "kind": "other", "skipped": [], "remotes": []}
  if r["error"] or r["nested"]:
    out["kind"] = "unreadable" if r["error"] else "submodule"
    out["left_out"] = "it could not be read: " + r["error"] if r["error"] else "it is a submodule"
    return out
  p = r["path"]
  conf = out["conf"] = _config(p)
  common = out["common"] = os.path.join(p, _git(p, "rev-parse", "--git-common-dir").rstrip("\n"))
  names = [k[len("remote."):-len(".url")] for k in conf if k.startswith("remote.") and k.endswith(".url") and len(k) > len("remote..url")]
  out["names"] = names
  link = names and _link(common)
  if link:
    out["left_out"] = glyphs.clean("%s is a link that leads out of %s" % (link, OURS))
    return out
  # git 2.39 leaves a symbolic ref alone, but one that leads out of refs/remotes/ is no place to write to
  astray = [ref for ref, _, to in _refs(p) if to and not to.startswith(OURS)]
  for name in names:
    key = "remote.%s." % name
    specs = conf.get(key + "fetch", [])
    keep = _refspecs(specs)
    if _true(conf, key + "skipfetchall") or _true(conf, key + "skipdefaultupdate"):
      why = "is set to be skipped (skipFetchAll)"
    elif astray:
      why = "was not asked, since %s points out of %s" % (astray[0], OURS)
    elif not any(specs):
      why = "has no refspec, so git does not know which branches to fetch"
    elif not keep:
      why = "has only refspecs that write outside %s, such as %s" % (OURS, next(s for s in specs if s))
    else:
      url = _maybe(p, "remote", "get-url", "--", name).split("\n")[0]
      if not url or not _itself(p, common, url):  # without one git says what is wrong
        out["remotes"].append({"name": name, "url": glyphs.clean(_shown(url)), "host": _host(url), "refspecs": keep, "raw": url})
        continue
      why = "leads to this clone itself"
    out["skipped"].append((name, glyphs.clean(why)))
  if not out["remotes"]:
    out["left_out"] = "; ".join("%s %s" % (glyphs.clean(n), why) for n, why in out["skipped"]) or "it has no remote"
    out["kind"] = "no remote" if not names else "mirror" if any(_true(conf, "remote.%s.mirror" % n) or MIRROR in conf.get("remote.%s.fetch" % n, []) for n in names) else "other"
    return out
  version = re.search(r"(\d+)\.(\d+)\S*", _git(p, "version"))
  if version and (int(version[1]), int(version[2])) < (2, 29):  # --no-write-fetch-head
    out["left_out"], out["remotes"] = "fetching needs git 2.29 or newer, this is " + version[0], []
  return out


# running git -----------------------------------------------------------
def _ssh(conf, env):
  """The user's own ssh command, told not to ask. The first value of an option counts, so theirs win. A program of
  another name may not know the options, and has no terminal to ask on either."""
  command = env.get("GIT_SSH_COMMAND") or _last(conf, "core.sshcommand") or shlex.quote(env.get("GIT_SSH") or "ssh")
  kind = (env.get("GIT_SSH_VARIANT") or _last(conf, "ssh.variant") or "auto").lower()
  if kind == "auto":
    try:
      words = shlex.split(command)
    except ValueError:
      words = []
    program = next((w for w in words if not re.match(r"\w+=", w)), "")
    knows = re.split(r"[/\\]", program)[-1].lower() in ("ssh", "ssh.exe")
  else:
    knows = kind not in PLAIN  # git takes any other word for ssh
  return command + " -o BatchMode=yes -o ConnectTimeout=20" if knows else command


def _terminal(key, value):
  """Does this variable name a terminal? A helper could open it by that name and ask there."""
  return key in ("GPG_TTY", "SSH_TTY") or bool(re.match(r"/dev/(tty|pts/|pty|console|fd/|std)", value))


def _env(conf, name):
  env = {k: v for k, v in os.environ.items() if k not in repos._LOCAL and k != "SSH_ASKPASS" and not _terminal(k, v)}
  # what the user has ruled out stays out
  mine = env.get("GIT_ALLOW_PROTOCOL")
  allowed = [p for p in PROTOCOLS if (p in mine.split(":") if mine is not None else
                                     str(_last(conf, "protocol.%s.allow" % p, _last(conf, "protocol.allow", "always"))).lower() in ("always", "user"))]
  env.update(SILENT, GIT_ALLOW_PROTOCOL=":".join(allowed) or "none", GIT_SSH_COMMAND=_ssh(conf, env))
  # not as -c: there a name with = in it would be cut short
  n = env.get("GIT_CONFIG_COUNT", "")
  n = int(n) if n.isdigit() else 0
  env.update({"GIT_CONFIG_COUNT": str(n + 1), "GIT_CONFIG_KEY_%d" % n: "remote.%s.followRemoteHEAD" % name, "GIT_CONFIG_VALUE_%d" % n: "never"})
  return env


def _options(conf):
  out = list(CONFIG)
  if "http.lowspeedlimit" not in conf and "http.lowspeedtime" not in conf:
    # a server that packs for long only sends a sign of life, 5 bytes every 5 seconds
    out += ["http.lowSpeedLimit=1", "http.lowSpeedTime=60"]
  return [a for c in out for a in ("-c", c)]


def _signal(group, sig):
  try:
    os.killpg(group, sig)
    return True
  except (ProcessLookupError, PermissionError):  # macOS says the latter of a group of zombies
    return False


def _stop(some, grace):
  """TERM, on which git takes its lock files away, then KILL for what is left of these process groups."""
  for sig, wait in ((signal.SIGTERM, grace), (signal.SIGKILL, 0.5)):
    for p in some:
      _signal(p.pid, sig)
    until = time.monotonic() + wait
    while some and time.monotonic() < until:
      time.sleep(0.02)
      # poll, or git stays in the group as a zombie
      some = [p for p in some if p.poll() is None or _signal(p.pid, 0)]


def over():
  return _over.is_set()


def end():
  """For when lidless quits: stops every fetch that runs, within 3 seconds, and lets nothing new start."""
  with _lock:
    _over.set()
    some = list(_running)
  _stop(some, QUIT)


class _Job:
  """One `fetch` or `fetch_all`: who may ask a host now. The first goes alone, so that one yes in an ssh agent can cover
  the others, then ATONCE. The hosts know nothing of each other, so one that hangs holds up only its own."""
  def __init__(self, stop):
    self.stop, self.ended = stop, False
    self.now = {}  # {path: how many of its remotes are being asked}, in the order they began
    self.change, self.opens, self.busy = threading.Condition(), {}, {}

  def dropped(self):
    return self.stop.is_set() or _over.is_set()

  def running(self):
    """The paths of the repos that are being asked."""
    with self.change:
      return list(self.now)

  def take(self, host, path=""):
    """Waits for a turn. False when it was stopped meanwhile."""
    with self.change:
      while not self.dropped():
        now = time.monotonic()
        first = host not in self.opens
        if first:
          self.opens[host] = now + ALONE if host else now  # a folder asks nobody for a yes
        if first or self.opens[host] <= now and self.busy[host] < ATONCE:
          self.busy[host] = self.busy.get(host, 0) + 1
          self.now[path] = self.now.get(path, 0) + 1
          return True
        self.change.wait(0.2)  # nobody tells of a stop
    return False

  def done(self, host, path=""):
    with self.change:
      self.now[path] -= 1
      if not self.now[path]:
        del self.now[path]
      self.busy[host] -= 1
      self.opens[host] = 0
      self.change.notify_all()

  def end(self):
    """Stops what this one runs, and only that."""
    self.stop.set()
    with _lock:
      self.ended = True
      some = [p for p, job in _running.items() if job is self]
    _stop(some, QUIT)


def _run(d, args, env, until, job, url):
  """(what git printed, what it said, what went wrong or ""), only the last fit for the screen. Into files: an ssh that stays behind to share its
  connection would hold a pipe open. In a session of its own there is no terminal to ask on."""
  with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
    with _lock:
      if _over.is_set() or job.ended:
        return "", "", LATE
      try:
        p = subprocess.Popen(["git", "-C", d] + args, stdin=subprocess.DEVNULL, stdout=out, stderr=err, env=env, start_new_session=True)
      except (OSError, ValueError) as e:
        return "", "", "git did not start: %s" % e
      _running[p] = job
    error = ""
    try:
      p.wait(max(0, until - time.monotonic()))
    except subprocess.TimeoutExpired:
      _stop([p], GRACE)
      error = "no answer within %d minutes, stopped" % (LIMIT // 60)
    except BaseException:
      _stop([p], GRACE)
      raise
    finally:
      with _lock:
        del _running[p]
    out.seek(0)
    err.seek(0)
    said = os.fsdecode(err.read())
    if p.returncode and not error:
      error = STOPPED if _over.is_set() or job.ended else _why(_hidden(said, url))
    return os.fsdecode(out.read()), said, error


_NOISE = re.compile(r"(warning|hint):|From |Please make sure|and the repository exists|[*+=t-] |\W*\Z", re.I)
# git 2.47 and later use the second wording where, as here, credential.interactive is false
_LOGIN = re.compile(r"fatal: (could not read (Username|Password) .*terminal prompts disabled|unable to get (username|password) from user)\Z")
_VAGUE = re.compile(r"fatal: (Could not read from remote repository|the remote end hung up|early EOF|protocol error)", re.I)


def _why(said):
  """The line of git's that tells most. Where it only knows that the other side is gone, ssh said why before it."""
  said = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)", "", said)
  lines = [" ".join(line.split()) for line in said.splitlines()]
  lines = [line for line in lines if not _NOISE.match(line)]
  own = [line for line in lines if re.match(r"fatal:|error:|! ", line)]
  line = own[0] if own else lines[-1] if lines else "git failed and did not say why"
  if any(map(_LOGIN.match, own)):  # a helper may have failed with words of its own before it
    return "the remote wants a login: run git fetch <remote> there once by hand"
  if _VAGUE.match(line):
    line = ([""] + lines[:lines.index(line)])[-1] or line
  return glyphs.cut(bare_url(re.sub(r"\A(?:fatal|error|remote): *", "", line, flags=re.I)), 200)


# fetching --------------------------------------------------------------
def _branches(p):
  """{ref: oid}, without the symbolic ones: origin/HEAD drops out of sight when its branch goes."""
  return {ref: oid for ref, oid, to in _refs(p) if not to}


def _answer(said):
  """(heads, tags) of what the remote lists."""
  heads, tags = {}, {}
  for line in said.split("\n"):
    oid, _, ref = line.partition("\t")
    if ref.startswith("refs/heads/"):
      heads[ref[len("refs/heads/"):]] = oid
    elif ref.startswith("refs/tags/"):  # the peeled one comes last
      tags[ref[len("refs/tags/"):-3 if ref.endswith("^{}") else None]] = oid
  return heads, tags


def _lost(p, common, tips):
  """Those of these (ref, oid) with commits that no ref holds, no worktree's HEAD and no stash. All of them when git
  cannot say, since this is the last chance to hear of them."""
  if not tips:
    return []
  try:
    # a tag object is listed by the commit it stands for
    oids = _git(p, "cat-file", "--batch-check=%(objectname)", input="".join(oid + "^{commit}\n" for _, oid in tips).encode()).split("\n")
    # --all has the last stash only, the others are in its log
    held = ["^" + oid for oid in re.findall(r"^\w+ (\w+) ", repos._read(os.path.join(common, "logs", "refs", "stash")), re.M)]
    asked = [oid for oid in oids if oid and " " not in oid] + held
    free = set(_git(p, "rev-list", "--ignore-missing", "--stdin", "--not", "--all", input="".join(a + "\n" for a in asked).encode()).split())
  except repos.GitError:
    return tips
  return [tip for tip, oid in zip(tips, oids) if oid in free]


def _remote(p, what, todo, job):
  out, conf = _result(todo), what["conf"]
  at, until = time.time(), time.monotonic() + LIMIT
  env, options, first = _env(conf, todo["name"]), _options(conf), _branches(p)
  listed, _, error = _run(p, options + ["ls-remote", "--heads", "--tags", "--", todo["name"]], env, until, job, todo["raw"])
  if error or job.ended or _over.is_set():
    out["error"] = UNFETCHED if error in ("", STOPPED) else error
    return out
  heads, tags = _answer(listed)
  before = _branches(p)  # what changes here from the question on, by a push of your own for one, is newer than the answer
  strays = _strays(p, before, todo, what["names"], heads)
  # the user's own settings decide about prune and about tags that follow, git prunes by the refspecs given here;
  # with these git 2.39 heeds no pruneTags anyway, --no-prune-tags says so to every version
  _, said, out["error"] = _run(p, options + ["-c", "core.abbrev=40", "fetch", "--refmap=", "--no-prune-tags", "--no-recurse-submodules", "--no-write-fetch-head",
                                             "--show-forced-updates", "--", todo["name"]] + todo["refspecs"] + strays, env, until, job, todo["raw"])
  if out["error"] == LATE:  # ended just now
    out["error"] = UNFETCHED
    return out
  if _over.is_set():  # what it has changed is not known, since no git may start to look
    out["error"] = out["error"] or STOPPED
    return out
  # git says 0 all the same when it refuses a branch of a shallow remote
  refused = re.search(r"^warning: (rejected .*)", said, re.M)
  if refused and not out["error"]:
    out["error"] = glyphs.cut(_hidden(refused[1], todo["raw"]), 200)
  out["ok"] = not out["error"]
  after = _branches(p)
  out["gone"] = sorted((ref, oid) for ref, oid in before.items() if ref not in after)
  # old..new is a branch that went forward, three dots stand for a forced one; what git did not tell of counts as moved
  forward = set(re.findall(r"^ +([0-9a-f]{40})\.\.([0-9a-f]{40}) ", said, re.M))
  out["moved"] = sorted((ref, oid) for ref, oid in before.items() if after.get(ref, oid) != oid and (oid[:40], after[ref][:40]) not in forward)
  out["lost"] = _lost(p, what["common"], sorted(out["gone"] + out["moved"]))
  off = _off({ref: oid for ref, oid in after.items() if first.get(ref) == before.get(ref) == oid}, todo, what["names"], heads)
  if out["ok"]:
    out.update(heads=heads, tags=tags)
  else:  # what is gone there is known all the same, and so is what was moved to a commit that did come
    came = repos.here(p, {has for _, has in off.values() if has}, _git)
    off = {ref: (was, has) for ref, (was, has) in off.items() if not has or has in came}
  out.update(at=at, sign=repos.sign(todo["raw"]), off=off)
  return out


def _result(todo, error=""):
  return {"name": todo["name"], "url": todo["url"], "ok": False, "error": error, "gone": [], "moved": [], "lost": [], "heads": None, "tags": None, "at": 0, "sign": "", "off": {}}


def _keep_age(common, heard):
  """The time of FETCH_HEAD is when the clone last heard from a remote. git is told to leave it alone, so that a fetch
  that fails or is killed changes nothing. Without the file the age is that of files a prune rewrites, so make it."""
  then = repos._fetched(common, [common] + repos._admin(common)) or 1  # never: 1970, since 0 counts as no time
  if not os.path.exists(heard):
    open(heard, "a").close()
    os.utime(heard, (then, then))


def _said(e):
  return glyphs.cut(bare_url(str(e) if isinstance(e, repos.GitError) else "%s: %s" % (type(e).__name__, e)), 200)


def _fetch(r, what, job):
  out = {"path": r["path"], "ok": False, "left_out": what["left_out"], "skipped": what["skipped"], "remotes": []}
  if out["left_out"]:
    return out
  heard = os.path.join(what["common"], "FETCH_HEAD")
  try:
    if not job.dropped():
      _keep_age(what["common"], heard)
  except OSError as e:
    out["remotes"] = [_result(todo, _said(e)) for todo in what["remotes"]]
    return out
  for todo in what["remotes"]:
    got = _result(todo, LATE)
    if job.take(todo["host"], r["path"]):
      try:
        got = _remote(r["path"], what, todo, job)
      except Exception as e:  # the other remotes have their own turn
        got = _result(todo, STOPPED if _over.is_set() else _said(e))
      finally:
        job.done(todo["host"], r["path"])
    out["remotes"].append(got)
  out["ok"] = all(x["ok"] for x in out["remotes"])  # one that is silent is enough: what it has is not known
  if out["ok"]:
    try:
      open(heard, "a").close()
      os.utime(heard)
    except OSError:  # not the user's own: the clone looks older than it is
      pass
  return out


def _safely(r, fn, *args):
  """An answer whatever happens, so that one repo costs the others nothing."""
  try:
    return fn(r, *args)
  except Exception as e:
    return {"path": r["path"], "ok": False, "left_out": "", "skipped": [], "remotes": [_result({"name": "", "url": ""}, _said(e))]}


def _planned(r, job):
  if job.dropped():
    raise repos.GitError(LATE)
  return plan(r)


def fetch(r, stop):
  """Asks every remote of a repo in turn. `stop` keeps the next one from being asked, a running one is left to end."""
  return _safely(r, lambda r: _fetch(r, plan(r), _Job(stop)))


def job():
  """For `fetch_all`: its `stop` is the event, `running` tells which repos are being asked and `end` stops them now."""
  return _Job(threading.Event())


def plans(rs):
  """[(repo, plan)] in the same order, also for one that could not be planned."""
  def one(i):
    try:
      return plan(rs[i])
    except Exception as e:
      return {"left_out": "it could not be read: " + _said(e), "kind": "unreadable", "skipped": [], "remotes": []}

  got = dict(repos.each(one, range(len(rs)), ATONCE))
  return [(r, got[i]) for i, r in enumerate(rs)]


def yours(r, tips):
  """Those of these (ref, oid) of `lost` that lead to a commit by an address of the user which no ref holds. In doubt
  they are all theirs, as where git knows no address."""
  if not tips or not r["me"]:
    return list(tips)
  try:
    said = _git(r["path"], "log", "--ignore-missing", "--format=%H%x00%P%x00%ae", *(oid for _, oid in tips), "--not", "--all", "--")
  except repos.GitError:
    return list(tips)
  rows = [line.split("\0") for line in said.split("\n") if line]
  graph, by = {oid: parents.split() for oid, parents, _ in rows}, {oid: who.lower() for oid, _, who in rows}
  return [(ref, oid) for ref, oid in tips if oid not in graph or any(by[x] in r["me"] for x in repos._reach(graph, oid))]


def fetch_all(rs, tell, stop):
  """`tell(answer)` for each repo, from this thread. They take turns by host, see _Job. When `tell` raises, all is stopped.
  stop: as with `fetch`, or the `job()` that tells what runs and can end it."""
  rs, job = list(rs), stop if isinstance(stop, _Job) else _Job(stop)
  try:
    plans = dict(repos.each(lambda i: _safely(rs[i], _planned, job), range(len(rs)), ATONCE))
    for i in range(len(rs)):
      if "path" in plans[i]:  # an answer already: it could not be planned
        tell(plans[i])
    # a thread for each, most of them wait: with fewer, those of one host could take them all
    todo = [i for i in range(len(rs)) if "path" not in plans[i]]
    for _, answer in repos.each(lambda i: _safely(rs[i], _fetch, plans[i], job), todo, len(todo)):
      tell(answer)
  except BaseException:
    job.end()
    raise
