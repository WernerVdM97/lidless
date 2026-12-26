"""What GitHub knows: checks, pull requests, and which local branches are merged already.

Asked through the `gh` command, so lidless holds no token. Everything here is optional: without
`gh`, a login or a network the dashboard simply shows less. Answers are kept for ten minutes in
~/.cache/lidless/github.json (600: it holds titles of private pull requests). Until a new answer
is in, the last one is shown, for up to a week and with no checks on a branch that has moved since
GitHub was asked.
"""
import json
import os
import shutil
import subprocess
import time

from . import repos

KEEP_S = 600
SHOW_S = 7 * 86400
BATCH = 60
SHAPE = 1  # of a cached answer; a new number drops the old ones
BAD = ("FAILURE", "ERROR")
STATES = ("SUCCESS", "PENDING", "EXPECTED") + BAD


def command():
  return os.environ.get("LIDLESS_GH") or shutil.which("gh")


def cache_path():
  base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
  return os.path.join(base, "lidless", "github.json")


def _load():
  try:
    with open(cache_path(), encoding="utf-8") as f:
      got = json.load(f)
    return {p: c for p, c in got["repos"].items() if _sound(c)} if got["shape"] == SHAPE else {}
  except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
    return {}


def _sound(c):
  """Is a cached entry all that apply and the screen take for granted."""
  def has(d, **kinds):
    return all(isinstance(d[k], kind) for k, kind in kinds.items())

  try:
    d = c["data"]
    return (has(c, at=(int, float)) and has(d, prs=int, open=list, merged=dict) and d["ci"] in ("",) + STATES
            and all(has(p, number=int, title=str, url=str, branch=str, mine=bool, fork=bool) and p["ci"] in ("",) + STATES for p in d["open"])
            and all(has(m, number=int, url=str, oid=str) for m in d["merged"].values())
            and all(isinstance(x, str) for x in c["for"][:2] + sum(c["for"][2:] + c.get("tips", []), [])))
  except (KeyError, TypeError, AttributeError):
    return False


def _save(data):
  path, tmp = cache_path(), "%s.%d" % (cache_path(), os.getpid())
  try:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
      json.dump({"shape": SHAPE, "repos": data}, f)
    os.replace(tmp, path)
  except OSError:
    pass


def _query(batch):
  parts = []
  for i, r in enumerate(batch):
    merged = " ".join("b%d: pullRequests(headRefName: %s, states: MERGED, last: 1) { nodes { number url headRefOid } }"
                      % (j, json.dumps(name)) for j, (name, _) in enumerate(_branches(r)))
    parts.append("""r%d: repository(owner: %s, name: %s) {
      defaultBranchRef { target { ... on Commit { statusCheckRollup { state } } } }
      open: pullRequests(states: OPEN, first: 50, orderBy: {field: UPDATED_AT, direction: DESC}) { totalCount nodes {
        number title url headRefName isCrossRepository viewerDidAuthor commits(last: 1) { nodes { commit { statusCheckRollup { state } } } } } }
      %s }""" % (i, json.dumps(r["owner"]), json.dumps(r["repo"]), merged))
  return "query { %s }" % "\n".join(parts)


def _branches(r):
  """[(name, tip)] worth asking about. A name that is not UTF-8 would spoil the whole question."""
  return sorted((b["name"], b["oid"]) for b in r["branches"] if b["name"] not in repos.TRUNK and b["name"].isprintable())


def _signature(r):
  """What an answer belongs to: another remote or a moved branch makes it worthless."""
  return [r["owner"], r["repo"]] + [list(b) for b in _branches(r)]


def _tips(r):
  """Every branch, trunk names too: what has moved since the answer."""
  return [[b["name"], b["oid"]] for b in r["branches"]]


def _batches(rs):
  """Groups of repos that ask for at most BATCH things each, or one repo that asks for more."""
  out, size = [], BATCH
  for r in rs:
    n = len(_branches(r)) + 5
    if size + n > BATCH:
      out.append([])
      size = 0
    out[-1].append(r)
    size += n
  return out


def _rollup(commit):
  state = ((commit or {}).get("statusCheckRollup") or {}).get("state", "")
  return state if state in STATES else ""


def _digest(r, raw):
  """The answer for one repo, down to what lidless shows."""
  prs = raw.get("open") or {}
  out = {"ci": _rollup((raw.get("defaultBranchRef") or {}).get("target")), "prs": prs.get("totalCount", 0), "open": [], "merged": {}}
  for p in prs.get("nodes") or []:
    last = (p["commits"]["nodes"] or [{}])[0].get("commit")
    out["open"].append({"number": p["number"], "title": p["title"], "url": p["url"], "branch": p["headRefName"],
                        "mine": bool(p["viewerDidAuthor"]), "fork": bool(p["isCrossRepository"]), "ci": _rollup(last)})
  for j, (name, _) in enumerate(_branches(r)):
    nodes = (raw.get("b%d" % j) or {}).get("nodes")
    if nodes:
      out["merged"][name] = {"number": nodes[0]["number"], "url": nodes[0]["url"], "oid": nodes[0]["headRefOid"]}
  return out


def _ask(batch):
  """{path: digest}. A repo GitHub does not find has an empty one, so that an older proof goes with
  it: this clone may be the last copy. One that is null for another reason is missing here."""
  try:
    # on stdin, because a repo with hundreds of branches is too long for an argument
    p = subprocess.run([command(), "api", "graphql", "--hostname", "github.com", "--input", "-"], timeout=30,
                       input=json.dumps({"query": _query(batch)}).encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    got = json.loads(p.stdout.decode("utf-8", "replace"))
    data = got.get("data") or {}
    gone = {e["path"][0] for e in got.get("errors") or [] if e.get("type") == "NOT_FOUND" and e.get("path")}
    return {r["path"]: _digest(r, data.get("r%d" % i) or {}) for i, r in enumerate(batch) if data.get("r%d" % i) or "r%d" % i in gone}
  except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
    return {}


def _hosted(rs):
  return [r for r in rs if r["host"] == "github.com" and not r["error"]]


def _cached(rs, max_age):
  """(repo, entry) where the cache has an answer about the same remote."""
  cache, now = _load(), time.time()
  for r in _hosted(rs):
    c = cache.get(r["path"])
    if c and 0 <= now - c["at"] < max_age and c["for"][:2] == [r["owner"], r["repo"]]:
      yield r, c


def known(rs, max_age=SHOW_S):
  """{path: digest} to show: the branches may have moved, and then their checks are blank."""
  out = {}
  for r, c in _cached(rs, max_age):
    asked = c.get("tips", c["for"][2:])  # an older entry has no trunk names, which then count as moved
    moved = {name for name, oid in _tips(r) if [name, oid] not in asked}
    out[r["path"]] = dict(c["data"], open=[dict(p, ci="") if p["branch"] in moved else p for p in c["data"]["open"]])
  return out


def fetch(rs, fresh=False):
  """{path: digest} for the repos on github.com. Asks for what the cache does not have, or has for too long."""
  if not command():
    return {}
  now = time.time()
  out = {} if fresh else {r["path"]: c["data"] for r, c in _cached(rs, KEEP_S) if c["for"] == _signature(r)}
  ask = [r for r in _hosted(rs) if r["path"] not in out]
  if ask:
    for _, got in repos.each(_ask, _batches(ask), 4):
      out.update(got)
    cache = {p: c for p, c in _load().items() if now - c["at"] < SHOW_S}
    cache.update({r["path"]: {"at": now, "for": _signature(r), "tips": _tips(r), "data": out[r["path"]]} for r in ask if r["path"] in out})
    _save(cache)
  return out


def merged_oids(r, data):
  """Tips GitHub holds as the head of a merged pull request: safe, though no remote branch has them."""
  return {b["oid"] for b in r["branches"] if data["merged"].get(b["name"], {}).get("oid") == b["oid"]}


def recount(r, data):
  """(yours, other) without the merged tips. Runs git, so not on the thread that draws."""
  safe = merged_oids(r, data)
  return repos.count(r, safe) if safe else r["scanned"]


def apply(r, data, counts):
  """Put one answer on the repo, in place of any earlier one."""
  r["ci"], r["prs"] = data["ci"], data["prs"]
  r["mine"] = [p for p in data["open"] if p["mine"]]
  r["fail"] = sum(p["ci"] in BAD for p in r["mine"])
  r["commit"], r["other"] = counts
  # newest first, so the newest wins; somebody's fork may well have a branch of the same name
  heads, safe = {p["branch"]: p for p in reversed(data["open"]) if not p["fork"]}, merged_oids(r, data)
  for b in r["branches"]:
    b["pr"], b["merged"] = heads.get(b["name"]), None
    b["commit"], b["other"], b["clear"] = b["scanned"]
    if b["oid"] in safe:
      b["merged"] = data["merged"].get(b["name"])
      b["commit"] = b["other"] = 0
      b["clear"] = not b["files"] and b["name"] not in repos.TRUNK
  repos.tally(r)
