"""The suite never touches the real home, the real git config or the network."""
import atexit
import os
import shutil
import tempfile

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="lidless-test"))
atexit.register(shutil.rmtree, ROOT, True)
for _k in [k for k in os.environ if k.startswith(("LIDLESS_", "GIT_", "SSH_", "TMUX"))]:
  del os.environ[_k]
os.environ["HOME"] = os.path.join(ROOT, "home")
os.makedirs(os.environ["HOME"])
for _k, _d in (("XDG_CONFIG_HOME", ".config"), ("XDG_STATE_HOME", ".local/state"), ("XDG_CACHE_HOME", ".cache")):
  os.environ[_k] = os.path.join(os.environ["HOME"], _d)
GITCONFIG = os.path.join(ROOT, "gitconfig")
with open(GITCONFIG, "w") as _f:  # no housekeeping behind a test's back: git 2.47 and later start it after a commit
  _f.write("[user]\n  name = Me\n  email = me@example.invalid\n[init]\n  defaultBranch = main\n[protocol \"file\"]\n  allow = always\n[gc]\n  autoDetach = false\n")
os.environ.update(GIT_CONFIG_GLOBAL=GITCONFIG, GIT_CONFIG_NOSYSTEM="1", LIDLESS_GH=os.path.join(ROOT, "no-gh"),
                  LIDLESS_SWD=os.path.join(ROOT, "no-swd"))
