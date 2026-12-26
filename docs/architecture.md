# Architecture

lidless answers one question: does this machine hold git work that exists nowhere else? Everything else on screen is there because you are looking anyway.

## What counts

Counted as work, per clone:

- your commits that no remote-tracking branch contains, on any branch, detached worktree or bare clone;
- your commits that only a tag or another ref holds, such as `refs/keep/x` or a worktree's own `refs/worktree/x`, each counted once. Where a remote is set up only those by an address of yours count. When git knows no address, tags say nothing, since they come with a clone, but for what a landed branch held until then. Any other ref does, since it was made here;
- a merge only when it holds a resolution made by hand, since git can make the others again;
- edited and new files in every worktree, also files marked `assume-unchanged` or `skip-worktree` that differ from the index, which `status` says nothing about; what a sparse checkout left out is no edit;
- a merge that is not committed, one per checkout, on top of its files: solved so that nothing differs, it still exists nowhere else;
- stashes that have not landed, and the autostash of a rebase that has stopped;
- the same inside submodules, also those without a checkout, and in clones that lie inside another repo.

Some refs are left out: `refs/notes`, `original`, `prefetch`, `replace` and `jj` are backups and data of git and other tools, which would be red for good. Commits only the reflog holds stay out on purpose too: every amend and rebase leaves some, so nothing would ever be safe.

Shown, never counted: commits by other people ("not yours"), files that git ignores, with their size, and a rebase, `am`, cherry-pick, revert or bisect that is not finished, whose commits and files are counted as any others, also the commits a rebase or bisect started from on a detached HEAD. A checkout with any of these, with a merge to commit, or with a ref of its own that holds commits counted above, is never green, nor is its branch, also the one a rebase or bisect will return to. This is read from the files git keeps in the checkout's git dir, so it costs no further git process.

Not seen, so mind these: tag names a remote may not have, commits only the reflog or one of the refs left out above holds, a committed merge whose conflict was solved by taking one side whole, clones in an ignored folder you may not read, and what somebody did to the remote since the last fetch. A remote is taken at its word, even when it is a folder on the same disk.

A branch whose tip is the head of a pull request that GitHub merged into a trunk (the default branch, or `main`, `master`, `develop`, `dev` or `trunk` while origin has that branch) is safe, whatever git thinks: after a squash merge the commits themselves are nowhere on the remote. The tip must match exactly. A merge into any other branch proves nothing by itself, since that branch may be thrown away with them.

With stacked pull requests that other branch may reach a trunk later, and then the branch merged into it is as safe. Both have to be in the same repo, not in a fork, and one of two proofs has to hold. GitHub's: a merged pull request of that other branch lists the merge commit of the lower one among its commits, and so on up, at most 8 branches, until one was merged into a trunk. One merged before the lower one came in does not list it, nor does one whose branch was force-pushed without it, and GitHub lists the last 100 commits only, so these stay red. Or git's: the merge commit is in a trunk of the remote, as of the last fetch. An upper branch that took the work back before it was merged counts as well, as with work a trunk reverted later. Until there is a proof the branch is grey and out of the count, and never green, while its merge commit is in the other branch on the remote: `origin/<branch>` here has to hold it and stand exactly where GitHub has that branch now. In doubt it stays red. A branch without a pull request of its own at its tip gets nothing from this: the middle of a stack that was not pulled after something was merged into it stays red until `landed.py` finds its work.

A detached worktree whose commit no remote branch holds is asked about by that commit. It is safe when such a pull request has it as its tip. When the commits are all other people's, being one of its commits (GitHub lists the last 100) is enough. GitHub's association of a commit with a pull request proves nothing by itself. A proof for a branch counts for a detached worktree on the same commit and the other way round.

`landed.py` proves from git alone that a branch, a detached worktree or a stash has reached a trunk in another form, squashed, rebased or cherry-picked. On a trunk of the remote that is as good as a merged pull request: the commits leave the count, and the branch or worktree is green under the same conditions. A stash then counts no more. On a local trunk only it changes the look and no count. Asked are the tips with commits on no remote and the stashes, never a local trunk against a local one, and nothing in a repo with an error. A landed tip is only no longer counted from: a branch, tag or other ref below it counts what it holds, since that may be what the tip dropped again, and one on top of it counts the commits below too. A tag on the landed tip itself has landed with it. An error in a proof is no proof. A base is a trunk of the remote, or a local one that holds more. The proofs: the tip is in the base; or the whole diff since the fork, line numbers aside, is that of one commit on the base since then, where every hunk's old side stands only once in its file and is the same block to git, not an equal one that took its place; or every file version the tip changed was on the base, at that path, since the fork. Work the base reverted later counts, an empty diff does not. A stash needs this for all it holds, and for the commit it was made on if no remote has that one. A shallow clone, more than one merge base, or anything that cannot be read is no proof. The answers are kept in `landed.json` in the cache folder, by tip or stash, base and commit of the base. A yes holds for later commits of that base, checked with one git call per base; a no only for the very commit. A stash is asked again when any remote ref changes, everything when a shallow clone's depth does. Errors are not kept, damaged entries are dropped, and what nobody asked for in 30 days goes. The first frame shows the kept answers, read without git; the proofs' thread then checks them against the base, and its answer wins.

What cannot be read is an error, and an error is never "safe". So are a worktree that git leaves out of its list, that was moved by hand or whose folder is gone, and a checkout marked `core.bare=true`: their files were not read. What git keeps about such a worktree in `.git/worktrees/` is read and counted: its detached HEAD, the commits a rebase or bisect started from and its own refs; a submodule's clone in there is a repo of its own.

## How it fits

```
repos.py   git, read only      -> one dict per clone
act.py     git fetch           -> remote branches brought up to date, one answer per clone; not used by the dashboard yet
github.py  gh api graphql      -> pull requests, checks, merged commits; cached 10 minutes, shown for a week
landed.py  git, read only      -> what has reached a trunk in another form; kept in a cache, checked after every scan
deck.py    swd ls --json       -> the agents swarmdeck watches and their faces; asked again every 30 seconds
views.py   dicts               -> a grid of cells, with what each cell does when clicked
popup.py   a grid of cells     -> the same under a box: a question, work going on or what came of it
app.py     threads and keys    -> cli.py runs it, or prints the same as text
tabname.py the tmux tab name   -> reads `lidless`, not `python`, while the dashboard runs
```

- Only `github.py` knows GitHub's names. Its answer is in lidless's own words (`open`, `draft`, `closed`, `merged` and six groups of checks), so that another git host can fill the same dict.
- Threads read git, GitHub and swarmdeck and post messages. One thread applies them and draws, so no frame shows a half-read repo.
- The proofs run after the first frame, repos side by side, on copies of the dicts. They and GitHub come in any order: `Answers` in `app.py` keeps both and counts under a lock per repo, so the last message about a repo holds both. Every repo asked about gets an answer, also after an error, so no brick is shown as being checked for good. When the answers come the tiles stay where they are and keep their size; the next scan lays the wall out again. `check` and `ls` take the proofs first and ask GitHub only about repos that still hold commits.
- The first frame after a scan already holds what GitHub said last time, up to a week old, so a slow or missing `gh` does not repaint the wall or grey it out. A branch that has moved since GitHub was asked keeps its open pull request but shows no checks, `main` and `dev` like any other, and the default branch shows none once its tip on origin has moved. A merged or closed pull request holds only while the branch's tip is its head. What GitHub said about where the upper branches of a stack stand holds for ten minutes, so an older answer shows no grey for them; what it said was merged holds as for any other. A wall that stays open keeps its grey until the next look, as it does all else. The upper branches are asked about in a second question, one more for each level, and only when a branch was merged into one that is no trunk. An answer that lacks them is not kept as one, nor is it after a fetch that moved one of them. `check` and `ls` start from the same answers, so that they and the wall agree on what is safe when `gh` cannot be asked. Every answer starts again from what the scan found, so a later one can take a green back.
- The tiles take all rows between the totals and the clean repos. A tile is as wide as the repo's name, letter, checks and face need, where a name asks for 28 cells at most: a longer one is cut unless its tile is wider anyway, or it would take the room of the others. Where not everything fits, the wall takes the layout that hides the fewest bricks and letters, and a cut name keeps its repo's letter. The footer's height goes by that of the terminal alone, 8 rows from 32 on, 7 from 28 on, else 5, and on a repo's page 9 from 24 on, else 6: if it followed what is selected, the tiles would move. Its last inner row stays empty.
- With `swd` installed, the face of an agent stands before the name of the repo it works in: on its tile, in the list of clean repos, in the list the wall becomes when there are more repos than tiles fit, and on its page. On the wall every name has two columns for it, kept from one scan to the next whether an agent is there or not, so that no name moves as agents come and go; when `swd` was not there at the scan there are none, and the wall shows no faces until the next one. The agent's folder decides which, never a name: the deepest checkout it lies in, links resolved; of several agents the first in the list that has a face. `swd` is run off the drawing thread, on start, on `ctrl-r` and every 30 seconds while the dashboard is open, with 2 seconds to answer and one call at a time. Its answer is not trusted: a face is one printable character of one cell, and anything else wrong means no face and no message. `check` and `ls` do not ask.
- lazygit is the one program that gets the terminal: lidless leaves it, waits, and looks at the repos again. What lazygit does to a repo is its own doing.
- `repos.py` runs git with `GIT_OPTIONAL_LOCKS=0`, so not even the index is refreshed, with no prompt and no network protocol allowed. `core.fsmonitor` is off. git still runs the clean filters a repo is configured with, as in any `git status`; a marked file whose size or times in the index already tell is not read.
- `act.py` is the only file that writes to a repo or reaches a git remote. A fetch changes `refs/remotes/`, new tags as `tagOpt` has it, the time of `FETCH_HEAD` and the objects these need, whatever the config says: it names the refspecs itself and passes on only those that write under `refs/remotes/`, so a mirror clone is left out and says why. So are a remote that leads to the clone itself or a worktree of it, and a repo where a link under `refs/remotes/` leads out of it. `fetch.prune` and `tagOpt` hold as you set them, tags are never pruned, submodules, gc and the commit-graph are left alone, and your hooks run as in any fetch. Fetching needs git 2.29, the rest of lidless does not.
- A fetch has no terminal to ask on, not even by name (`GPG_TTY`), no askpass, and ssh runs in batch mode. An ssh or gpg agent, or a password prompt with a window of its own, may still show a dialog. A server that refuses a login makes git forget the stored password, as with any `git fetch`.
- The first fetch of a host goes alone for at most 30 seconds, so that one yes in an ssh agent can cover the others, then four at once per host. A remote gets 10 minutes. When lidless ends, `act.end` stops what runs within 3 seconds. A fetch that is ended may leave a `tmp_pack_*` in `objects/pack/`, which `git gc` takes away once it is old enough.
- A clone looks fresh only when every remote that was asked has answered: git is told not to write `FETCH_HEAD`, and `act.py` sets its time after that. Where there is none it is made first, with the age the clone had, since a prune rewrites the files that tell it otherwise. The answer names the remote branches that a fetch took away or moved to a commit that does not hold the old one, and which of those held commits that no ref here holds any more. Ended in the middle, when lidless quits, it cannot: the commits are then in the clone until gc, and `git fsck --lost-found` lists them.
- Names, subjects and paths are other people's text: control characters, bidi marks and odd links are removed before they reach the terminal.
- A branch is new, grey with a sprout, when its reflog holds its creation and nothing that moved it since, and its tip is on a base: a trunk of the remote or a local one. Without a reflog, as in a bare clone or for the checkout of a fresh clone, the tip has to be on the first-parent line of a base, so that a branch merged with a merge commit is not taken for new; one that was fast-forwarded into it then is. The same holds for one made from a bare id or `FETCH_HEAD`, which may put an old branch back. Not new: a trunk, a branch made from what a remote has under its name, one whose remote branch of that name is further or gone, and any in a repo with reftables. It is not one to clear, also when what it stands on was merged. On an unpushed trunk the trunk shows its commits and the new branch none, but only while that trunk counts them itself: once it has landed, a new branch below its tip may hold what the trunk dropped again, and has its own number. The reflogs are read from their files, and git is asked at most twice per repo about them, and once for each unpushed trunk with a new branch on it.
- What is hovered over, selected and pinned are three things in `State`. All name the item, never its place: the lines move when an answer comes, several events may be handled against one frame, and `stash@{0}` is another stash after a drop. So does the action of each button in the footer, which acts on what that footer showed. A click against a frame of another view than the open one does nothing.
- How far the branch or detached worktree in the footer is behind its base, and when it forked, is asked off the drawing thread once the footer has rested on it for 150 ms, one at a time, and kept until the next scan. The base is the trunk of the remote, or without one a local trunk, with the fewest commits on the branch's side since, the default branch on a tie. A shallow clone, no merge base or a failing git leave the line empty.
- The palette is read again for every frame, which is why a theme change shows at once. Only changed rows are written, so it is light over SSH.
- While bricks are being checked for having landed, the wall redraws ten times a second, as the scan view does, for the loading sign alone. The plain sign stands still, so nothing redraws for it.
- The launcher is stdlib-only Python 3.9+ and resolves its own real path, so a symlink to `bin/lidless` finds `src/lidless/`.

## Files

| Path | Holds |
| --- | --- |
| `bin/lidless`, `src/lidless/` | launcher and package; `src/lidless/tests/` is `unittest`, stdlib only |
| `~/.config/lidless/lidless.conf` | settings, `KEY=value`, parsed and never sourced |
| `~/.cache/lidless/github.json` | the last answers from GitHub, `600` |
| `~/.cache/lidless/landed.json` | what `landed.py` has proven or not, `600` |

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

The tests make real repos in a temporary home, stub `gh` and `swd`, and run the dashboard on a pseudo terminal. Nothing touches your own repos, settings or the network.
