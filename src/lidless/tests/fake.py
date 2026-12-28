"""Repo dicts without git, and a stand-in for the gh command."""
import json
import os
import stat
import sys

from lidless import config, repos

NOW = 1_800_000_000


def branch(name, **k):
  return repos._item("branch", name, **dict({"letter": repos.letter(name), "oid": name, "ts": NOW - 3600, "subject": "about " + name, "up": True}, **k))


def tree(name, **k):
  return repos._item("tree", name, **dict({"letter": "W", "path": "/code/x/" + name, "oid": name, "ts": NOW - 7200}, **k))


def stash(i, subject="WIP"):
  return repos._item("stash", "stash@{%d}" % i, letter="S", ts=NOW - 86400 * i, subject=subject)


def repo(name, branches=None, trees=(), stashes=0, error="", **k):
  r = repos.new_repo("/code/" + name, error)
  r.update({"owner": "acme", "repo": name, "host": "github.com", "web": "https://github.com/acme/" + name, "remote": True, "remotes": 1,
            "fetched": NOW - 3600, "branches": [branch("main")] if branches is None else branches, "trees": list(trees),
            "stashes": [stash(i) for i in range(stashes)]})
  r["commit"] = sum(b["commit"] for b in r["branches"])
  repos.tally(r)
  r["edit"], r["new"], r["merge"] = (sum(b[n] for b in r["branches"]) or r[n] for n in ("edit", "new", "merge"))
  r["n"] = r["commit"] + r["edit"] + r["new"] + r["merge"] + len(r["stashes"])
  r.update(k)
  repos.keep(r)
  return r


def state(rs, tier="nerd", conf=None):
  from lidless.app import KEYS, State
  from lidless.glyphs import Glyphs
  s = State(config.Settings(conf), tier)
  s.repos, s.view, s.now, s.seen = repos.order(rs), "wall", NOW, NOW
  s.g = Glyphs(tier)
  for k, r in zip(KEYS, s.repos):
    r["key"] = k
  if s.repos:
    s.hot = ("repo", s.repos[0]["path"])
  return s


def gh(folder, answers, code=0):
  """A gh that logs each call and prints `answers`. Gives (command, log file)."""
  path, log, out = (os.path.join(folder, n) for n in ("gh", "gh.log", "gh.json"))
  with open(out, "w") as f:
    f.write(answers if isinstance(answers, str) else json.dumps(answers))
  with open(path, "w") as f:
    f.write("#!/bin/sh\ncat >>'%s.in'\necho call >>'%s'\ncat '%s'\nexit %d\n" % (log, log, out, code))
  os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
  return path, log


def swd(folder, said, code=0, then="", faces=None, faces_code=0, faces_then=""):
  """A swd that logs each call and prints `said`, then runs the shell line `then`. Gives (command, log file). `faces`
  is its answer to `faces --json`; without it the stub is an older swd, which knows no such thing."""
  path, log, out, own = (os.path.join(folder, n) for n in ("swd", "swd.log", "swd.json", "faces.json"))
  for file, text in ((out, said), (own, faces)):
    with open(file, "w") as f:
      f.write("" if text is None else text if isinstance(text, str) else json.dumps(text))
  old = faces is None and not faces_then
  second = "exit 2" if old else "cat '%s'\n%s\nexit %d" % (own, faces_then, faces_code)
  with open(path, "w") as f:
    f.write("#!/bin/sh\necho \"$*\" >>'%s'\nif [ \"$1\" = faces ]; then\n%s\nfi\ncat '%s'\n%s\nexit %d\n" % (log, second, out, then, code))
  os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
  return path, log


HUB = r'''#!%s
import json, re, sys
query = json.load(sys.stdin)["query"]
with open(%r) as f:
  prs, live, default = json.load(f)
with open(%r, "a") as f:
  f.write(query.replace("\n", " ") + "\n")
out = {"defaultBranchRef": {"name": default}} if "defaultBranchRef" in query else {}
for alias, name in re.findall(r'(\w+): pullRequests\(headRefName: ("(?:[^"\\]|\\.)*")', query):
  out[alias] = {"nodes": [p for p in prs if p["headRefName"] == json.loads(name)]}
for alias, name in re.findall(r'(\w+): ref\(qualifiedName: ("(?:[^"\\]|\\.)*")', query):
  oid = live.get(json.loads(name)[len("refs/heads/"):])
  out[alias] = {"target": {"oid": oid}} if oid else None
print(json.dumps({"data": {"r0": out}}))
'''


def hub(folder, prs, live, default="main"):
  """A gh that answers for one repo by what is asked, for as many calls as it takes. prs: [stacked, ...], newest first,
  live: {branch: commit} on GitHub. Gives (command, log file), a line per call with the query."""
  path, log, known = (os.path.join(folder, n) for n in ("hub", "hub.log", "hub.json"))
  with open(known, "w") as f:
    json.dump([prs, live, default], f)
  with open(path, "w") as f:
    f.write(HUB % (sys.executable, known, log))
  os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
  return path, log


def agent(cwd, nerd="X", plain="\u03b1", pid=None):
  return {"id": "a", "cwd": cwd, "pid": os.getpid() if pid is None else pid, "state": "running",
          "glyph": {"nerd": nerd, "plain": plain}, "subagents": []}


def agents(*each, **k):
  return dict({"version": 1, "agents": list(each), "headless": [], "rollup": {}}, **k)


def url(number):
  return "https://github.com/acme/app/pull/%d" % number


def rollup(checks):
  """checks: one state, or {state: count}; nothing is a commit without checks."""
  if not checks:
    return None
  counts = {checks: 1} if isinstance(checks, str) else checks
  return {"contexts": {"checkRunCountsByState": [{"state": s, "count": n} for s, n in counts.items()], "statusContextCountsByState": []}}


def pr(number, head, mine=True, state="SUCCESS", title="A change", fork=False, draft=False):
  """An open pull request of the list; state is that of its checks."""
  return {"number": number, "title": title, "url": url(number), "headRefName": head, "viewerDidAuthor": mine, "isCrossRepository": fork,
          "isDraft": draft, "commits": {"nodes": [{"commit": {"statusCheckRollup": rollup(state)}}]}}


def node(number, oid, state="MERGED", base="main", draft=False, fork=False, title="A change"):
  """A pull request as asked per branch."""
  return {"number": number, "url": url(number), "title": title, "state": state, "isDraft": draft, "headRefOid": oid,
          "baseRefName": base, "isCrossRepository": fork}


def held(number, tip, oids=(), head="feature/x", **k):
  """A pull request as asked per commit; oids: its commits."""
  return dict(node(number, tip, **k), headRefName=head, commits={"nodes": [{"commit": {"oid": o}} for o in oids or [tip]]})


def stacked(number, head, base, tip, merge="", oids=(), **k):
  """A pull request as asked per base branch. merge: the commit GitHub made of it."""
  return dict(held(number, tip, oids, head, base=base, **k), mergeCommit={"oid": merge} if merge else None)


def answer(prs=(), merged=None, ci="SUCCESS", branches=None, default="main", commits=None):
  """One repository in GitHub's shape. merged: {index of the branch in name order: (number, oid)},
  branches: {index: [node, ...]}, newest first, commits: {index of the detached commit in id order: [held, ...] or None}."""
  out = {"defaultBranchRef": {"name": default, "target": {"statusCheckRollup": rollup(ci)}},
         "open": {"totalCount": len(prs), "nodes": list(prs)}}
  for i, (number, oid) in (merged or {}).items():
    out["b%d" % i] = {"nodes": [node(number, oid)]}
  for i, nodes in (branches or {}).items():
    out["b%d" % i] = {"nodes": list(nodes)}
  for i, nodes in (commits or {}).items():
    out["c%d" % i] = None if nodes is None else {"associatedPullRequests": {"nodes": list(nodes)}}
  return out
