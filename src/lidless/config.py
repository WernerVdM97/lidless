"""Settings: ~/.config/lidless/lidless.conf (LIDLESS_CONFIG replaces the path).

Plain KEY=value lines, `#` comment lines, parsed and never executed. LIDLESS_<KEY> in the
environment wins over the file. A bad value falls back to the default; nothing here raises.
docs/configuration.md describes each key.
"""
import os
import re

DEFAULTS = {
  "roots": "",
  "depth": "4",
  "skip": "",
  "emails": "",
  "stale_days": "14",
  "refresh": "0",
  "github": "1",
  "tier": "auto",
  "palette": "",
  "jira_url": "",
  "jira_projects": "",
  "clean_ignored": ".DS_Store,__pycache__,node_modules,log,tmp",
}
_FALSE = ("0", "false", "no", "off")


def path():
  if os.environ.get("LIDLESS_CONFIG"):
    return os.environ["LIDLESS_CONFIG"]
  base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
  return os.path.join(base, "lidless", "lidless.conf")


def parse(text):
  out = {}
  for line in text.lstrip("\ufeff").splitlines():
    key, eq, val = line.strip().partition("=")
    if not eq or key.startswith("#"):
      continue
    val = val.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
      val = val[1:-1]
    out[key.strip().lower()] = val
  return out


class Settings:
  def __init__(self, raw=None):
    self.raw = dict(raw or {})
    self.asked = {}  # from the command line, which wins

  def text(self, key):
    if key in self.asked:
      return self.asked[key]
    env = os.environ.get("LIDLESS_" + key.upper())
    return env if env is not None else self.raw.get(key, DEFAULTS[key])

  def flag(self, key):
    return self.text(key).strip().lower() not in _FALSE

  def number(self, key, low=0):
    for v in (self.text(key), DEFAULTS[key]):
      try:
        if int(v) >= low:
          return int(v)
      except ValueError:
        pass

  def items(self, key):
    return [v.strip() for v in self.text(key).split(",") if v.strip()]

  def unknown(self):
    return sorted(set(self.raw) - set(DEFAULTS))


def load():
  try:
    with open(path(), encoding="utf-8", errors="replace") as f:
      return Settings(parse(f.read()))
  except OSError:
    return Settings()


def jira(conf):
  """The address in front of a ticket's key, or None without a usable jira_url."""
  base = conf.text("jira_url").rstrip("/")
  if not base.startswith(("https://", "http://")):
    return None
  return base if base.endswith("/browse") else base + "/browse"


def ticket(name, conf):
  """(key, url) for the Jira ticket a branch name carries, or None. Nothing without jira_url."""
  base = jira(conf)
  if not base:
    return None
  projects = "|".join(re.escape(p) for p in conf.items("jira_projects"))
  # branches are often lower case, which only is safe to match when the projects are known
  m = re.search(r"(?<![A-Za-z0-9])(%s)-\d+" % (projects or "[A-Z][A-Z0-9]+"), name, re.I if projects else 0)
  if not m:
    return None
  key = m[0].upper()
  return key, "%s/%s" % (base, key)
