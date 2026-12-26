# Architecture

lidless answers one question: does this machine hold git work that exists nowhere else? Everything else on screen is there because you are looking anyway.

## What counts

Counted as work, per clone:

- your commits that no remote-tracking branch contains, on any branch, detached worktree or bare clone;
- your commits that only a tag or another ref holds, such as `refs/keep/x` or a worktree's own `refs/worktree/x`, each counted once. Where a remote is set up only those by an address of yours count. When git knows no address, tags say nothing, since they come with a clone, but any other ref does, since it was made here;
- a merge only when it holds a resolution made by hand, since git can make the others again;
- edited and new files in every worktree, also files marked `assume-unchanged` or `skip-worktree` that differ from the index, which `status` says nothing about; what a sparse checkout left out is no edit;
- a merge that is not committed, one per checkout, on top of its files: solved so that nothing differs, it still exists nowhere else;
- stashes, and the autostash of a rebase that has stopped;
- the same inside submodules, also those without a checkout, and in clones that lie inside another repo.

Some refs are left out: `refs/notes`, `original`, `prefetch`, `replace` and `jj` are backups and data of git and other tools, which would be red for good. Commits only the reflog holds stay out on purpose too: every amend and rebase leaves some, so nothing would ever be safe.

Shown, never counted: commits by other people ("not yours"), files that git ignores, with their size, and a rebase, `am`, cherry-pick, revert or bisect that is not finished, whose commits and files are counted as any others, also the commits a rebase or bisect started from on a detached HEAD. A checkout with any of these, with a merge to commit, or with a ref of its own that holds commits counted above, is never green, nor is its branch, also the one a rebase or bisect will return to. This is read from the files git keeps in the checkout's git dir, so it costs no further git process.

Not seen, so mind these: tag names a remote may not have, commits only the reflog or one of the refs left out above holds, a committed merge whose conflict was solved by taking one side whole, clones in an ignored folder you may not read, and what somebody did to the remote since the last fetch. A remote is taken at its word, even when it is a folder on the same disk.

A branch whose tip is the head of a pull request that GitHub merged into a trunk (the default branch, or `main`, `master`, `develop`, `dev` or `trunk` while origin has that branch) is safe, whatever git thinks: after a squash merge the commits themselves are nowhere on the remote. The tip must match exactly. A merge into any other branch is shown and proves nothing, since that branch may be thrown away with them.

A detached worktree whose commit no remote branch holds is asked about by that commit. It is safe when such a pull request has it as its tip. When the commits are all other people's, being one of its commits (GitHub lists the last 100) is enough. GitHub's association of a commit with a pull request proves nothing by itself. A proof for a branch counts for a detached worktree on the same commit and the other way round.

What cannot be read is an error, and an error is never "safe". So are a worktree that git leaves out of its list, that was moved by hand or whose folder is gone, and a checkout marked `core.bare=true`: their files were not read. What git keeps about such a worktree in `.git/worktrees/` is read and counted: its detached HEAD, the commits a rebase or bisect started from and its own refs; a submodule's clone in there is a repo of its own.

## How it fits

```
repos.py   git, read only      -> one dict per clone
github.py  gh api graphql      -> pull requests, checks, merged commits; cached 10 minutes, shown for a week
views.py   dicts               -> a grid of cells, with what each cell does when clicked
app.py     threads and keys    -> cli.py runs it, or prints the same as text
tabname.py the tmux tab name   -> reads `lidless`, not `python`, while the dashboard runs
```

- Only `github.py` knows GitHub's names. Its answer is in lidless's own words (`open`, `draft`, `closed`, `merged` and six groups of checks), so that another git host can fill the same dict.
- Threads read git and GitHub and post messages. One thread applies them and draws, so no frame shows a half-read repo.
- The first frame after a scan already holds what GitHub said last time, up to a week old, so a slow or missing `gh` does not repaint the wall or grey it out. A branch that has moved since GitHub was asked keeps its open pull request but shows no checks, `main` and `dev` like any other, and the default branch shows none once its tip on origin has moved. A merged or closed pull request holds only while the branch's tip is its head. `check` and `ls` start from the same answers, so that they and the wall agree on what is safe when `gh` cannot be asked. Every answer starts again from what the scan found, so a later one can take a green back.
- lazygit is the one program that gets the terminal: lidless leaves it, waits, and looks at the repos again. What lazygit does to a repo is its own doing.
- git runs with `GIT_OPTIONAL_LOCKS=0`, so not even the index is refreshed, with no prompt and no network protocol allowed. `core.fsmonitor` is off. git still runs the clean filters a repo is configured with, as in any `git status`; a marked file whose size or times in the index already tell is not read.
- Names, subjects and paths are other people's text: control characters, bidi marks and odd links are removed before they reach the terminal.
- The palette is read again for every frame, which is why a theme change shows at once. Only changed rows are written, so it is light over SSH.
- The launcher is stdlib-only Python 3.9+ and resolves its own real path, so a symlink to `bin/lidless` finds `src/lidless/`.

## Files

| Path | Holds |
| --- | --- |
| `bin/lidless`, `src/lidless/` | launcher and package; `src/lidless/tests/` is `unittest`, stdlib only |
| `~/.config/lidless/lidless.conf` | settings, `KEY=value`, parsed and never sourced |
| `~/.cache/lidless/github.json` | the last answers from GitHub, `600` |

## Tests

```sh
python3 -m unittest discover -s src/lidless/tests -t src
python3 src/lidless/tests/run.py
```

The first is what CI runs. The second runs the same tests in a fraction of the time: one process per test file, several at once. Add names to run only the files, classes or tests that contain them. A check that compares the end of the suite with its start sees only its own file there; `discover` covers the whole run.

| Setting | Meaning | Default |
| --- | --- | --- |
| `-j N` or `TEST_JOBS` | test files at once, never more than there are slots | one per core, at most 6 |
| `TEST_SLOTS=N` or `auto` | share N slots with every other run of yours on the machine; `auto` is one per core, at most 6 | off |
| `TEST_SLOTS_DIR` | the folder with the slots | `/tmp/test-slots-<uid>` |

`TEST_SLOTS` helps when several test runs go on at once, in this project or in others: together they never run more test files than there are slots, and they take turns. Use the same number everywhere, as `auto` does: a run with fewer slots can hold up one with more. Any tool can join, the rules are at the top of `run.py`. That file is shared with other projects as it is, so do not change it here.

The tests make real repos in a temporary home, stub `gh`, and run the dashboard on a pseudo terminal. Nothing touches your own repos, settings or the network.
