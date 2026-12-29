"""The lidless command: the dashboard, the same as text, and a check for scripts."""
import contextlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback

from . import __version__, config, github, glyphs, landed, palette, remotes, repos, views

USAGE = """usage: lidless [DIR...]             the dashboard; a list when the output is not a terminal
       lidless ls [--all] [--json] [DIR...]
       lidless check [--quiet] [DIR...]
       lidless doctor

Shows which git repos under DIR hold work that exists only on this machine.
Without DIR: the `roots` setting, else the current folder. Never touches your files.
The dashboard fetches, and removes branches and stashes that have landed, when you
ask it to and say yes. ls and check never change anything.

  --depth N          how many folders deep to look (4)
  --no-github        do not ask GitHub
  --tier nerd|plain  glyphs; by default plain under 63 columns
  --version, --help

check exits 0 when it is safe, 1 when work exists only here, 2 when it could not tell.
"""
SAFE, WORK, UNSURE = 0, 1, 2
LATE = .3  # seconds until a wait is worth a line


class Usage(Exception):
  pass


def parse(args):
  """(command, options, dirs)"""
  o = {"all": False, "json": False, "quiet": False, "github": True, "tier": None, "depth": None}
  command, dirs, args = "", [], list(args)
  if args and args[0] in ("ls", "check", "doctor"):
    command = args.pop(0)
  allowed = {"ls": ("all", "json"), "check": ("quiet",)}.get(command, ())
  while args:
    a = args.pop(0)
    name, eq, value = a.partition("=")
    if a in ("--" + n for n in allowed) or a == "-q" and "quiet" in allowed:
      o["quiet" if a == "-q" else a[2:]] = True
    elif a == "--no-github":
      o["github"] = False
    elif name in ("--tier", "--depth"):
      if not eq:
        if not args:
          raise Usage("%s needs a value" % name)
        value = args.pop(0)
      if name == "--tier" and value not in glyphs.TIERS or name == "--depth" and not value.isdigit():
        raise Usage("%s cannot be %s" % (name, value))
      o[name[2:]] = value
    elif a == "--":
      dirs += args
      break
    elif a.startswith("-"):
      raise Usage("unknown option %s" % a)
    else:
      dirs.append(a)
  return command, o, dirs


def roots(dirs, conf):
  out = dirs or conf.items("roots") or ["."]
  for d in out:
    if not os.path.isdir(os.path.expanduser(d)):
      raise Usage("%s is not a folder" % d)
  return out


@contextlib.contextmanager
def waiting(words, tier, quiet=False):
  """A line with a spinner on a terminal behind stderr, wiped before anything else is said. For nobody else: a script or a
  pipe sees none of it."""
  try:
    shown = not quiet and sys.stderr.isatty() and os.environ.get("TERM", "dumb") != "dumb"
    width = shown and os.get_terminal_size(sys.stderr.fileno()).columns or 80
  except ValueError:
    shown = False
  except OSError:
    width = 80
  if not shown:
    yield
    return
  tier, over, drawn = glyphs.tier(tier, width), threading.Event(), []

  def write(text):
    try:
      sys.stderr.write(text)
      sys.stderr.flush()
    except (OSError, ValueError):  # the screen is gone, the work goes on
      over.set()

  def turn():
    pause = LATE
    while not over.wait(pause):
      write("\r" + glyphs.cut("%s %s" % (glyphs.spinner(time.time(), tier), words), width - 1))
      drawn.append(True)
      pause = .1 if tier == "nerd" else None

  thread = threading.Thread(target=turn, daemon=True)
  thread.start()
  try:
    yield
  finally:
    over.set()
    thread.join()
    if drawn:
      write("\r\033[K")


def prove(r):
  """Take off what has landed. Gives the proofs, none when anything goes wrong, and then the work stays."""
  try:
    got = landed.look(r)
    counts = github.recount(r, None, got)
  except Exception:
    return {}
  github.apply(r, None, counts, got)
  return got


def look(where, conf, use_github, others=False):
  """Every repo, once. What git can prove goes first, GitHub is asked only when it could still change the answer."""
  rs = repos.load(where, conf.number("depth"), conf.items("emails"), conf.items("skip"), remotes.known(conf.number("stale_days", 1)))
  proofs = {r["path"]: got for r, got in repos.each(prove, rs, 4)}
  landed.save()
  # others' commits on a detached worktree never change the verdict, only the count of them
  doubt = [r for r in rs if r["commit"] or others and r["other"] and github.asked(r)]
  if use_github and conf.flag("github") and doubt:
    said = github.known(doubt)  # as on the wall: an old answer proves a merge as well as a new one
    said.update(github.fetch(doubt))
    for path, data in said.items():
      r = next(r for r in doubt if r["path"] == path)
      try:
        github.apply(r, data, github.recount(r, data, proofs[path]), proofs[path])
      except repos.GitError as e:
        r["error"] = str(e)
  return repos.order(rs)


def status(rs):
  return WORK if any(r["n"] for r in rs) else UNSURE if any(r["error"] for r in rs) else SAFE


def cmd_ls(rs, o, conf):
  if o["json"]:
    keep = ("name", "path", "web", "commit", "edit", "new", "merge", "other", "behind", "fetched", "error")
    item = ("kind", "name", "commit", "edit", "new", "doing", "other", "behind", "subject")
    out = [dict({k: r[k] for k in keep}, stashes=len(repos.stashes(r)),
                items=[{k: b[k] for k in item} for b in r["bricks"] if b["commit"] + b["edit"] + b["new"] or b["doing"]])
           for r in rs]
    print(json.dumps({"safe": status(rs) == SAFE, "repos": out}, indent=2))
    return
  colours = palette.load(conf) if sys.stdout.isatty() and not os.environ.get("NO_COLOR") else {}

  def paint(s, name, bold=False):
    h = colours.get(name)
    return "\033[%s38;2;%d;%d;%dm%s\033[0m" % ("1;" * bold, int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16), s) if h else s

  shown = [r for r in rs if o["all"] or r["n"] or r["error"] or views.unfinished(r)]
  names = [glyphs.clean(r["name"]) for r in shown]
  wide = max([glyphs.cells(n) for n in names] + [4])
  if shown:
    print(paint("%s  commits  files  stashes" % (" " * wide), "fg_mute"))
  for r, name in zip(shown, names):
    line = paint(name + " " * (wide - glyphs.cells(name)), "fg", True)
    if r["error"]:
      print("%s  %s" % (line, paint(glyphs.clean(r["error"]), "red")))
      continue
    for n, size, colour in ((r["commit"], 9, "red"), (r["edit"] + r["new"], 7, "yellow"), (len(repos.stashes(r)), 9, "purple")):
      line += paint("%*s" % (size, n or ""), colour, True)
    half = views.unfinished(r)
    print(line + "  " + paint(", ".join(half), "orange") if half else line.rstrip())
  text, safe = views.verdict(rs)
  print(("\n" if shown else "") + paint(text, "green" if safe else "red", True))


def cmd_check(rs, o):
  """Prints the verdict. The exit status is worked out first, so that no reader who left can change it."""
  if not o["quiet"]:
    text, safe = views.verdict(rs)
    names = [glyphs.clean(r["name"]) for r in rs if (r["n"] if status(rs) == WORK else r["error"])]
    print(text + (": " + ", ".join(names) if names else ""))


def cmd_doctor(conf, tier=None):
  with waiting("looking at what is installed", tier or conf.text("tier")):
    rows = diagnose(conf)
  for name, state, text in rows:
    print("%-9s %-8s %s" % (name, state, glyphs.clean(text)))
  return 1 if any(state == "missing" for _, state, _ in rows) else 0


def diagnose(conf):
  """[(name, state, words)]"""
  rows = []

  def ran(*cmd):
    try:
      p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20)
      return p.returncode == 0, p.stdout.decode("utf-8", "replace").strip().split("\n")[0]
    except (OSError, subprocess.SubprocessError):
      return False, ""
  ok, said = ran("git", "--version")
  rows.append(("git", "ok" if ok else "missing", said or "git is not on PATH"))
  if not conf.flag("github"):
    rows.append(("github", "off", "github=0 in the settings"))
  elif not github.command():
    rows.append(("github", "off", "install gh for pull requests and checks: https://cli.github.com"))
  else:
    ok, _ = ran(github.command(), "auth", "status", "--hostname", "github.com")
    rows.append(("github", "ok" if ok else "warn", "gh is logged in" if ok else "run: gh auth login"))
  from .app import lazygit_command
  if shutil.which(lazygit_command() or ""):
    rows.append(("lazygit", "ok", "ctrl-g opens it"))
  elif lazygit_command():  # only the setting can be wrong
    rows.append(("lazygit", "warn", "LIDLESS_LAZYGIT is no command: " + lazygit_command()))
  else:
    rows.append(("lazygit", "off", "install lazygit to open it with ctrl-g: https://github.com/jesseduffield/lazygit"))
  p = config.path()
  site = conf.text("jira_url")
  if site:
    rows.append(("jira", "ok" if config.jira(conf) else "warn", config.jira(conf) or "jira_url is no web address: " + site))
  else:
    rows.append(("jira", "off", "tickets are no links, add jira_url=https://<your-site>.atlassian.net to %s" % views.home(p)))
  bad = conf.unknown()
  rows.append(("settings", "warn" if bad else "ok", "unknown in %s: %s" % (views.home(p), ", ".join(bad)) if bad else
               views.home(p) if os.path.isfile(p) else "defaults, no %s" % views.home(p)))
  missing = [d for d in conf.items("roots") if not os.path.isdir(os.path.expanduser(d))]
  rows.append(("roots", "warn" if missing else "ok", "no such folder: " + ", ".join(missing) if missing else
               ", ".join(conf.items("roots")) or "the current folder"))
  wanted, used = conf.text("palette"), palette.path(conf)
  if wanted and not used:
    rows.append(("palette", "warn", "cannot read %s" % wanted))
  elif palette.is_catppuccin(conf):
    rows.append(("palette", "warn", "not used: %s has Catppuccin's colour names, which huemax reads: %s" % (views.home(used), palette.HUEMAX_DOCS)))
  elif palette.unknown(conf):
    rows.append(("palette", "warn", "unknown in %s: %s" % (views.home(used), ", ".join(palette.unknown(conf)))))
  else:
    rows.append(("palette", "ok", views.home(used) if used else "built-in Catppuccin Mocha"))
  rows.append(("terminal", "ok", "%d columns, %s glyphs" % (shutil.get_terminal_size().columns, glyphs.tier(conf.text("tier"), shutil.get_terminal_size().columns))))
  return rows


def complain(text):
  """A line on stderr. Nobody there to read it must not change the exit status."""
  try:
    print("lidless: %s" % text, file=sys.stderr, flush=True)
  except OSError:
    os.dup2(os.open(os.devnull, os.O_WRONLY), 2)


def main(args=None):
  args = sys.argv[1:] if args is None else args
  for name in ("stdout", "stderr"):
    if getattr(sys, name) is None:  # started with it closed
      setattr(sys, name, open(os.devnull, "w"))
  if "--" not in args and any(a in ("-h", "--help") for a in args):
    print(USAGE, end="")
    return 0
  if args and args[0] in ("-V", "--version"):
    print("lidless " + __version__)
    return 0
  done = UNSURE  # what to say when it ends early
  try:
    command, o, dirs = parse(args)
    conf = config.load()
    if o["depth"]:
      conf.asked["depth"] = o["depth"]
    if command == "doctor":
      return cmd_doctor(conf, o["tier"])
    where = roots(dirs, conf)
    if not command and sys.stdin.isatty() and sys.stdout.isatty():
      from . import app, tabname
      with tabname.named():
        got = app.run(app.App(where, conf, o["tier"] or conf.text("tier"), o["github"]))
      if got is not None:
        return got
      rs = []
    else:
      with waiting("looking at the repos", o["tier"] or conf.text("tier"), o["quiet"]):
        rs = look(where, conf, o["github"], others=o["json"])
    if not rs:
      raise Usage("no git repos in %s" % ", ".join(where))
    if command == "check":
      done = status(rs)
      cmd_check(rs, o)
    else:
      done = 0
      cmd_ls(rs, o, conf)
    sys.stdout.flush()
    return done
  except Usage as e:
    complain(e)
    return UNSURE
  except BrokenPipeError:
    os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return done
  except KeyboardInterrupt:
    return 130
  except Exception as e:  # never exit 1 by accident, that means something here
    debug = os.environ.get("LIDLESS_DEBUG")
    complain(traceback.format_exc() if debug else "%s: %s (LIDLESS_DEBUG=1 shows where)" % (type(e).__name__, e))
    return UNSURE
