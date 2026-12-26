"""What GitHub knows: checks, pull requests, and which local branches are merged already.

Asked through the `gh` command, so lidless holds no token. Everything here is optional: without
`gh`, a login or a network the dashboard simply shows less. Answers are kept for ten minutes in
~/.cache/lidless/github.json (600: it holds titles of private pull requests). Until a new answer
is in, the last one is shown, for up to a week and with no checks on a branch that has moved since
GitHub was asked.

No name of GitHub's leaves this file. The answer for one repo is a dict in our own words:

  default checks prs        the default branch's name and checks, the number of open pull requests
  open                      the newest 50 of those: number title url branch mine fork state checks
  branches                  {name: [number title url state oid base fork checks]}, the newest 5 in any state

state is open, draft, closed or merged. checks is {group: count} of the groups in GROUPS that have any.
"""
import json
import os
import shutil
import subprocess
import time
from collections import Counter

from . import repos

KEEP_S = 600
SHOW_S = 7 * 86400
BATCH = 60
SHAPE = 2  # of a cached answer; a new number drops the old ones
NEWEST = 5  # pull requests asked of one branch
# checks by what they mean for you, worst first
GROUPS = (("failed", "FAILURE ERROR TIMED_OUT STARTUP_FAILURE CANCELLED"), ("needs", "ACTION_REQUIRED"), ("running", "IN_PROGRESS"),
          ("waiting", "QUEUED WAITING PENDING EXPECTED"), ("passed", "SUCCESS COMPLETED"), ("skipped", "SKIPPED NEUTRAL STALE"))
GROUP = {state: group for group, states in GROUPS for state in states.split()}
STATES = ("open", "draft", "closed", "merged")  # of a pull request
ROLLUP = "statusCheckRollup { contexts { checkRunCountsByState { state count } statusContextCountsByState { state count } } }"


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

  def checks(d):
    return all(group in dict(GROUPS) and type(n) is int and n > 0 for group, n in d.items())

  def pull(p, states=STATES):
    return has(p, number=int, title=str, url=str, fork=bool, state=str, checks=dict) and p["state"] in states and checks(p["checks"])

  try:
    d = c["data"]
    return (has(c, at=(int, float), head=str) and has(d, prs=int, default=str, checks=dict, open=list, branches=dict) and checks(d["checks"])
            and all(pull(p, STATES[:2]) and has(p, branch=str, mine=bool) for p in d["open"])
            and all(isinstance(ps, list) and all(pull(p) and has(p, oid=str, base=str) for p in ps) for ps in d["branches"].values())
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
    per_branch = " ".join("b%d: pullRequests(headRefName: %s, first: %d, orderBy: {field: CREATED_AT, direction: DESC}) "
                          "{ nodes { number url title state isDraft headRefOid baseRefName isCrossRepository } }"
                          % (j, json.dumps(name), NEWEST) for j, (name, _) in enumerate(_branches(r)))
    parts.append("""r%d: repository(owner: %s, name: %s) {
      defaultBranchRef { name target { ... on Commit { %s } } }
      open: pullRequests(states: OPEN, first: 50, orderBy: {field: UPDATED_AT, direction: DESC}) { totalCount nodes {
        number title url headRefName isCrossRepository isDraft viewerDidAuthor commits(last: 1) { nodes { commit { %s } } } } }
      %s }""" % (i, json.dumps(r["owner"]), json.dumps(r["repo"]), ROLLUP, ROLLUP, per_branch))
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


def _nodes(got):
  """A list of GitHub's without its nulls, so that one of them does not cost the whole answer."""
  return [x for x in got or [] if x]


def _checks(commit):
  """{group: count} of a commit, worst first. A state that is new to us waits: it has not passed."""
  contexts = ((commit or {}).get("statusCheckRollup") or {}).get("contexts") or {}
  n = Counter()
  for c in _nodes(contexts.get("checkRunCountsByState")) + _nodes(contexts.get("statusContextCountsByState")):
    n[GROUP.get(c["state"], "waiting")] += c["count"]
  return {group: n[group] for group, _ in GROUPS if n[group] > 0}


def _pull(p, **more):
  state = "draft" if p["state"] == "OPEN" and p["isDraft"] else p["state"].lower()
  return dict({"number": p["number"], "title": p["title"], "url": p["url"], "fork": bool(p["isCrossRepository"]), "state": state, "checks": {}}, **more)


def _digest(r, raw):
  """The answer for one repo, down to what lidless shows."""
  prs, default = raw.get("open") or {}, raw.get("defaultBranchRef") or {}
  out = {"default": default.get("name") or "", "checks": _checks(default.get("target")), "prs": prs.get("totalCount", 0), "open": [], "branches": {}}
  for p in _nodes(prs.get("nodes")):
    last = (_nodes(p["commits"]["nodes"]) or [{}])[0].get("commit")
    out["open"].append(_pull(dict(p, state="OPEN"), branch=p["headRefName"], mine=bool(p["viewerDidAuthor"]), checks=_checks(last)))
  for j, (name, _) in enumerate(_branches(r)):
    nodes = [_pull(p, oid=p["headRefOid"], base=p["baseRefName"] or "") for p in _nodes((raw.get("b%d" % j) or {}).get("nodes"))]
    if nodes:
      out["branches"][name] = [p for p in nodes if p["state"] in STATES]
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


def _head(r, default):
  """Where origin's default branch stands here: once that has moved, its old checks say nothing."""
  return r["origin"].get(default, "")


def known(rs, max_age=SHOW_S):
  """{path: digest} to show: the branches may have moved, and then their checks are blank."""
  out = {}
  for r, c in _cached(rs, max_age):
    asked = c.get("tips", c["for"][2:])  # an older entry has no trunk names, which then count as moved
    moved = {name for name, oid in _tips(r) if [name, oid] not in asked}
    data = c["data"]
    out[r["path"]] = dict(data, open=[dict(p, checks={}) if p["branch"] in moved else p for p in data["open"]],
                          checks=data["checks"] if c["head"] == _head(r, data["default"]) else {})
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
    cache.update({r["path"]: {"at": now, "for": _signature(r), "tips": _tips(r), "head": _head(r, out[r["path"]]["default"]),
                              "data": out[r["path"]]} for r in ask if r["path"] in out})
    _save(cache)
  return out


def _proof(r, data, p):
  """Only a merge into a trunk puts the commits where they are safe. A trunk's name alone will do only
  while origin has that branch: somebody's throwaway `dev` may be gone."""
  base = p["base"]
  return p["state"] == "merged" and base != "" and (base == data["default"] or base in repos.TRUNK and base in r["origin"])


def _at_tip(b, data):
  """The pull requests of a branch whose head is exactly its tip."""
  return [p for p in data["branches"].get(b["name"], []) if p["oid"] == b["oid"]]


def _proofs(r, data):
  return {b["oid"]: p for b in r["branches"] for p in _at_tip(b, data) if _proof(r, data, p)}


def merged_oids(r, data):
  """Tips GitHub holds as the head of a pull request merged into a trunk: safe, though no remote branch has them."""
  return set(_proofs(r, data))


def recount(r, data):
  """(yours, other) without the merged tips. Runs git, so not on the thread that draws."""
  safe = merged_oids(r, data)
  return repos.count(r, safe) if safe else r["scanned"]


def apply(r, data, counts):
  """Put one answer on the repo, in place of any earlier one."""
  r["ci"], r["prs"] = data["checks"], data["prs"]
  r["mine"] = [p for p in data["open"] if p["mine"]]
  r["fail"] = sum("failed" in p["checks"] for p in r["mine"])
  r["commit"], r["other"] = counts
  # newest first, so the newest wins; somebody's fork may well have a branch of the same name
  heads, safe = {p["branch"]: p for p in reversed(data["open"]) if not p["fork"]}, _proofs(r, data)
  for b in r["branches"]:
    name, at = b["name"], _at_tip(b, data)
    opened = heads.get(name) or next((p for p in data["branches"].get(name, []) if p["state"] in STATES[:2] and not p["fork"]), None)
    # a proof before any other merged one, a merged before a closed one, else the newest
    done = sorted((p for p in at if p["state"] in STATES[2:]), key=lambda p: (not _proof(r, data, p), p["state"] != "merged"))
    b["pr"], b["merged"] = opened or (done[0] if done else None), None
    b["commit"], b["other"], b["clear"] = b["scanned"]
    if b["oid"] in safe:
      b["merged"] = next((p for p in at if _proof(r, data, p)), safe[b["oid"]])
      b["commit"] = b["other"] = 0
      b["clear"] = not b["files"] and not b["held"] and name not in repos.TRUNK
  repos.tally(r)
