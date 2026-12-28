"""What the remotes said when they were last fetched, kept in ~/.cache/lidless/remotes.json (600).

git's own remote branches do not tell which tags a remote has, nor that a branch is gone from it unless `fetch.prune` is
set. `act.py` asks a remote for both before every fetch, and `repos.scan` counts with the answer. One for a repo and remote:

  at sign       when it was asked, and a hash of the address it was asked at
  heads tags    {name: oid} it had then, tags peeled; the tags count for `stale_days`
  off           {ref: [oid here, oid it has or ""]} of the remote branches here that are not what the remote has.
                This counts for as long as the ref here stays at that oid. A fetch that failed after the question adds
                those that are gone, and those moved to a commit that is here

Nothing here runs git but `seen` and `denied`.
"""
import hashlib
import json
import os
import re
import tempfile
import threading
import time

from . import github, repos

SHAPE = 1  # of the file: a new number drops the old answers
KEEP_S = 30 * 86400
DAY = 86400
_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")
_lock = threading.Lock()


def cache_path():
  return os.path.join(os.path.dirname(github.cache_path()), "remotes.json")


def _seal(*what):
  """Over an answer and where it belongs: one that was damaged, edited or moved is dropped."""
  return hashlib.sha256(json.dumps(what, sort_keys=True).encode()).hexdigest()


def _names(d):
  return isinstance(d, dict) and all(isinstance(oid, str) and _ID.match(oid) for oid in d.values())


def _sound(path, name, e):
  try:
    return (type(e["at"]) in (int, float) and isinstance(e["sign"], str) and _names(e["heads"]) and _names(e["tags"])
            and all(ref.startswith("refs/remotes/") and _ID.match(was) and (has == "" or _ID.match(has)) for ref, (was, has) in e["off"].items())
            and e["seal"] == _seal(path, name, {k: v for k, v in e.items() if k != "seal"}))
  except (KeyError, TypeError, ValueError, AttributeError):
    return False


def _load():
  """{path: {remote: answer}} of the sound ones that are not from later than now."""
  try:
    with open(cache_path(), encoding="ascii") as f:
      got = json.load(f)
    stored = got["repos"].items() if got["shape"] == SHAPE else ()
  except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
    return {}
  now, out = time.time(), {}
  for path, by in stored:
    for name, e in by.items() if isinstance(by, dict) else ():
      if _sound(path, name, e) and e["at"] <= now:
        out.setdefault(path, {})[name] = e
  return out


def known(days):
  """What `repos.scan` counts with. The tags are those of the last so many days, since one may be deleted there. A branch
  that was gone or moved does not come back by itself, however old the answer."""
  now = time.time()
  return {path: {name: e if now - e["at"] < days * DAY else dict(e, tags={}) for name, e in by.items()} for path, by in _load().items()}


def _worn(data, now):
  """Without what no longer counts in the answers older than KEEP_S."""
  for path, by in data.items():
    for name, e in list(by.items()):
      if now - e["at"] >= KEEP_S:
        del by[name], e["seal"]
        if e["off"]:
          e = dict(e, heads={}, tags={})
          by[name] = dict(e, seal=_seal(path, name, e))
  return {path: by for path, by in data.items() if by}


def keep(answer):
  """Add what `act.fetch` got from the remotes of one repo. Of one that failed that is only what is off, on top of the
  answer before it. Without a place to write, it is only not kept."""
  new = {x["name"]: {k: x[k] for k in ("at", "sign", "heads", "tags", "off")} for x in answer["remotes"] if x["heads"] is not None or x["off"]}
  if not new:
    return
  path, tmp = answer["path"], None
  with _lock:
    data = _worn(_load(), time.time())
    by = data.setdefault(path, {})
    for name, e in new.items():
      if e["heads"] is None:
        was = by.get(name)
        was = was if was and was["sign"] == e["sign"] else dict(e, heads={}, tags={}, off={})
        e = {k: was[k] for k in ("at", "sign", "heads", "tags")}
        e["off"] = dict(was["off"], **new[name]["off"])
      by[name] = dict(e, seal=_seal(path, name, e))
    try:
      os.makedirs(os.path.dirname(cache_path()), mode=0o700, exist_ok=True)
      fd, tmp = tempfile.mkstemp(prefix="remotes.", dir=os.path.dirname(cache_path()))  # 600, a name of its own
      with os.fdopen(fd, "w", encoding="ascii") as f:
        json.dump({"shape": SHAPE, "repos": data}, f)
      os.replace(tmp, cache_path())
    except OSError:
      try:
        os.remove(tmp or "")
      except OSError:
        pass


def _home(r):
  """The answer of the home remote of a repo at the address it has now, {} when there is none."""
  e = _load().get(r["path"], {}).get(r["home"])
  return e if e and repos.sign(repos.address(r["path"], r["home"])) == e["sign"] else {}


def seen(r, now):
  """{branch: oid} that the home remote had when it was asked in the last 24 hours. {} when nobody knows."""
  e = _home(r)
  return e["heads"] if e and 0 <= now - e["at"] < DAY else {}


def denied(r):
  """{ref: oid} of the remote branches here that the home remote does not have as they stand here, however old its answer."""
  return {ref: was for ref, (was, _) in _home(r).get("off", {}).items()}
