"""What GitHub knows: checks, pull requests, and which local branches are merged already.

Asked through the `gh` command, so lidless holds no token. Everything here is optional: without
`gh`, a login or a network the dashboard simply shows less. Answers are kept for ten minutes in
~/.cache/lidless/github.json (600: it holds titles of private pull requests).
"""
import json
import os
import shutil
import subprocess
import time

from . import repos

KEEP_S = 600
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
    return got["repos"] if got["shape"] == SHAPE and all(isinstance(c["at"], (int, float)) and c["data"] for c in got["repos"].values()) else {}
  except (OSError, ValueError, KeyError, TypeError, AttributeError):
    return {}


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
  """{path: digest}. A repo you may not see is null in the answer and simply missing here."""
  try:
    # on stdin, because a repo with hundreds of branches is too long for an argument
    p = subprocess.run([command(), "api", "graphql", "--hostname", "github.com", "--input", "-"], timeout=30,
                       input=json.dumps({"query": _query(batch)}).encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    data = json.loads(p.stdout.decode("utf-8", "replace")).get("data") or {}
    return {r["path"]: _digest(r, data["r%d" % i]) for i, r in enumerate(batch) if data.get("r%d" % i)}
  except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
    return {}


def _hosted(rs):
  return [r for r in rs if r["host"] == "github.com" and not r["error"]]


def known(rs, max_age=7 * 86400):
  """{path: digest} from the cache, where the branches are still the same."""
  cache, now, out = _load(), time.time(), {}
  for r in _hosted(rs):
    c = cache.get(r["path"])
    if c and 0 <= now - c["at"] < max_age and c.get("for") == _signature(r):
      out[r["path"]] = c["data"]
  return out


def fetch(rs, fresh=False):
  """{path: digest} for the repos on github.com. Asks for what the cache does not have, or has for too long."""
  if not command():
    return {}
  now, out = time.time(), {} if fresh else known(rs, KEEP_S)
  ask = [r for r in _hosted(rs) if r["path"] not in out]
  if ask:
    for _, got in repos.each(_ask, _batches(ask), 4):
      out.update(got)
    cache = {p: c for p, c in _load().items() if now - c["at"] < 7 * 86400}
    cache.update({r["path"]: {"at": now, "for": _signature(r), "data": out[r["path"]]} for r in ask if r["path"] in out})
    _save(cache)
  return out


def merged_oids(r, data):
  """Tips GitHub holds as the head of a merged pull request: safe, though no remote branch has them."""
  return {b["oid"] for b in r["branches"] if data["merged"].get(b["name"], {}).get("oid") == b["oid"]}


def recount(r, data):
  """(yours, other) without the merged tips. Runs git, so not on the thread that draws."""
  safe = merged_oids(r, data)
  return repos.count(r, safe) if safe else (r["commit"], r["other"])


def apply(r, data, counts):
  """Put one answer on the repo."""
  r["ci"], r["prs"] = data["ci"], data["prs"]
  r["mine"] = [p for p in data["open"] if p["mine"]]
  r["fail"] = sum(p["ci"] in BAD for p in r["mine"])
  r["commit"], r["other"] = counts
  # newest first, so the newest wins; somebody's fork may well have a branch of the same name
  heads, safe = {p["branch"]: p for p in reversed(data["open"]) if not p["fork"]}, merged_oids(r, data)
  for b in r["branches"]:
    b["pr"] = heads.get(b["name"])
    if b["oid"] in safe:
      b["merged"] = data["merged"].get(b["name"])
      b["commit"] = b["other"] = 0
      b["clear"] = not b["files"] and b["name"] not in repos.TRUNK
  repos.tally(r)
