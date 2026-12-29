# Command line

```
lidless [DIR...]             the dashboard; a list when the output is not a terminal
lidless ls [--all] [--json] [DIR...]
lidless check [--quiet] [DIR...]
lidless doctor
```

Without `DIR` it takes the `roots` [setting](configuration.md), else the current folder. A folder inside a repo stands for that repo.

| Option | Does |
| --- | --- |
| `--depth N` | how many folders deep to look, 4 by default |
| `--no-github` | do not ask GitHub, nor use what it said before |
| `--tier nerd\|plain` | glyphs; by default plain under 63 columns |
| `--version`, `--help` | |

## check

Prints one line, or nothing with `--quiet` (`-q`).

| Exit status | Means |
| --- | --- |
| 0 | everything is on a remote, or has landed there in another form |
| 1 | work exists only on this machine, a merge that is not committed included |
| 2 | it could not tell: a repo that cannot be read, no repos at all, or a wrong option |

`check` and `ls` agree with the dashboard: what git can prove has landed on a trunk of the remote, squashed, rebased or cherry-picked, is safe, also without `gh` and with `--no-github`, and GitHub is asked only about repos that still hold commits. A branch or detached worktree GitHub said was merged into a trunk (the default branch, or a trunk name that origin has), at any time in the last week, stays safe while it stands on the commit that was asked about, also without `gh`. So does one merged into another branch that then reached a trunk, a stack. One that is only in the other branch so far counts again after ten minutes without `gh`. Once GitHub says the repo is gone, that proof goes too.

```sh
lidless check -q ~/code || echo "not yet"
```

## ls

One line per repo that needs attention; `--all` adds the clean ones. After the numbers a line says what was started and not finished: `merge not committed`, `rebase not finished`, `am not finished`, `cherry-pick not finished`, `revert not finished`, `bisect running`. `--json` prints every repo:

```json
{
  "safe": false,
  "repos": [
    {
      "name": "po-tay-toes", "path": "/home/sam/code/po-tay-toes", "web": "https://github.com/fellowship/po-tay-toes",
      "commit": 3, "edit": 0, "new": 0, "merge": 0, "stashes": 0, "other": 0, "behind": 0, "fetched": 1766430000, "error": "",
      "items": [
        {"kind": "branch", "name": "feature/stew", "commit": 3, "edit": 0, "new": 0, "doing": "", "other": 0, "behind": 0, "subject": "Boil them"}
      ]
    }
  ]
}
```

`commit` counts your commits on no remote that have not landed there in another form, `stashes` the stashes that have not, `other` those that are not yours, `edit` changed files, `new` untracked ones, `merge` checkouts with a merge that is not committed. `doing` is `""`, `merge`, `rebase`, `am`, `cherry-pick`, `revert` or `bisect`. `fetched` is a Unix time, or `null` for never. `items` lists the branches, detached worktrees, tags and other refs that hold commits or files, or have something unfinished; `kind` is `branch`, `tree`, `tag` or `ref`. A tag or ref is only there for commits of yours that no remote, branch or worktree holds, each counted on one of them, the newest.

## Keys

| Key | On the wall | In a repo |
| --- | --- | --- |
| <kbd>A</kbd> to <kbd>Z</kbd> | open that repo | |
| arrows, wheel | next, previous repo | <kbd>↓</kbd> <kbd>↑</kbd> next, previous line, <kbd>j</kbd> <kbd>k</kbd> too |
| <kbd>PgUp</kbd> <kbd>PgDn</kbd> | | a page |
| <kbd>Home</kbd> <kbd>End</kbd> <kbd>g</kbd> <kbd>G</kbd> | | the top, the end |
| click | pin the item, a second click opens its repo | pin the line, a second click opens its own web page |
| <kbd>Enter</kbd> | open the repo in the footer | open its web page: the pull request, else the branch, else the repo; <kbd>o</kbd> too |
| <kbd>Tab</kbd> <kbd>Shift</kbd> <kbd>Tab</kbd> | next, previous repo | next, previous repo with work |
| <kbd>y</kbd> | | copy the path |
| <kbd>Ctrl</kbd> <kbd>r</kbd> | look again and ask GitHub again; `⠋ 12/33` in the top right, the repos looked at, stays until both are done | the same |
| <kbd>Ctrl</kbd> <kbd>f</kbd> | fetch all repos, after a question | fetch all repos, after a question |
| <kbd>Ctrl</kbd> <kbd>x</kbd> | what can be cleared, of all repos | the same, of this repo |
| <kbd>Ctrl</kbd> <kbd>g</kbd> | open lazygit for the repo or brick in the footer | open lazygit for the line in the footer |
| <kbd>Esc</kbd> | drop the pin, without one quit | drop the pin, without one back to the wall; straight back: <kbd>←</kbd> <kbd>h</kbd> <kbd>Backspace</kbd> |
| <kbd>?</kbd> | help | help |
| <kbd>q</kbd> <kbd>Ctrl</kbd> <kbd>c</kbd> | quit | quit |

Where the help screen does not fit, arrows, <kbd>j</kbd> <kbd>k</kbd>, <kbd>PgUp</kbd> <kbd>PgDn</kbd>, <kbd>Home</kbd>, <kbd>End</kbd>, <kbd>g</kbd> <kbd>G</kbd> and the wheel (a swipe on a phone) scroll it. Any other key closes it, and <kbd>q</kbd> quits.

The letter that opens a repo follows its name, lowercase and dim. <kbd>Q</kbd> quits, so no repo gets that letter; from the 26th repo on, use the arrows or the mouse. Over SSH a web page is copied to your clipboard instead of opened. The cross in the top right corner quits from every view.

## Mouse and phone

Hovering only tints an item, and the footer shows it as long as nothing is pinned. A click selects an item and pins it: the footer stays on it, with a brighter frame, until you click another one, press <kbd>Esc</kbd> or move with the arrows, <kbd>Tab</kbd> or the wheel. A second click on the pinned item opens it, however long after. The keys and the buttons act on the item in the footer. A pin stays with its item when the dashboard looks again and the lines move, and goes when the item is gone; a stash is known by its commit, not by its number.

On a repo's page a second click opens the pull request, else the branch. A stash, a worktree without a pull request, an ignored folder and a branch that was never pushed have no web page, and the footer says so. Links open with one click.

The last line of the footer has buttons for the item it shows: `open` does what a second click does, `copy path` copies the path beside it, and `lazygit` is there when it is installed. An item without a folder of its own, such as a branch that is not checked out, has that of its repo, after the word `repo`.

At the right end of that line are the keys that do something on this screen at the moment, such as `^f fetch`; <kbd>?</kbd> lists all keys. A click on one does what the key does. On the wall and a repo's page: `^x clear` when there is something to clear or in the trash, `^g lazygit` when it is installed and the repo has a checkout, `^f fetch` and `^r reload`. On [the page that clears](#clear): `space tick` or `untick`, `a all` or `none`, `enter remove 3`, `u put back` for what is not back yet, `y copy command`, `^f fetch` when a repo there needs a fetch first, and `^r reload`. While a scan runs the place of `^r reload` is blank. Where the line has no room for all of them, the buttons come first, then the keys of the moment, then the path, which shows at least 16 characters or goes, and last the others, `^g` the first to go; none of these is there when a key of the moment had no room. There are none while a box is open.

Some phone clients send a <kbd>Tab</kbd> for a quick double tap. Within 0.4 seconds of a click it counts as the second click. When a click has opened another view, a second one at the same place within that time does nothing, so a double click on `open` opens one thing.

In an old terminal that reports the mouse without SGR coordinates (mode 1006), clicks and the wheel work up to column and row 223, and hovering does nothing.

## Waiting

Whatever still waits for an answer has a spinner in front of it, and it is gone in the frame that has the answer, or the error. A line that says what it looks at has it from the first frame. Where a value comes later, as how far a branch is behind, or the size of what git ignores, a spinner stands where the value will be; behind and forked wait 0.3 s for it, so that moving through the lines flashes nothing. A footer too low for that line has the spinner at the right of its title. A scan, GitHub, the sizes, the proofs of what has landed, the look of the page that clears and the first answer of `swd` have it beside the `×`. With a Nerd Font it turns, in the plain set it is a `~` that stands still.

`lidless ls`, `check` and `doctor` have such a line as well when they take longer than 0.3 seconds. It is on stderr, only when that is a terminal, not with `--quiet`, and it is wiped before the answer: a script or a pipe sees none of it.

## Fetch all

<kbd>Ctrl</kbd> <kbd>f</kbd> on the wall, on a repo's page and in the help, or the button `fetch all` beside the totals of the wall (above them on a narrow screen), asks whether to fetch every repo that is listed. The question says how many that are and what is left out: submodules, mirrors, repos without a remote and those that could not be read. Only <kbd>y</kbd> or a click on `(y)es` fetches. While lidless still looks at what to ask, a muted `(y)es` with a spinner stands in its place and does nothing; the box has its place from the start, so that no button moves when the question is there. In the first half second of the question there is no yes either, since nobody can have read it, but a no counts at once. The question before [clearing](#clear) is the same. lidless never fetches by itself, there is no setting for it, and `ls` and `check` never do.

- What it changes: the remote branches in the repo (`origin/main`) follow the remote, and new tags come along. Your own branches and your files stay as they are. Where you have set `fetch.prune`, remote branches that are gone from the remote go here too. After a fetch, `git push --force-with-lease` without a value no longer protects commits of others that you have not looked at.
- While it works, <kbd>Esc</kbd>, <kbd>q</kbd> or a click on the hint drops what still waits, and what runs ends by itself. The same again ends that too, within 3 seconds. <kbd>Ctrl</kbd> <kbd>c</kbd> quits, and takes the fetches with it.
- Each remote is first asked which branches and tags it has. One that does not answer that is not fetched from, and only what was both asked and fetched is called fetched.
- The results name each remote that did not answer, and before those what was lost: the remote branches that went or were moved back while nothing else here held their commits, each with its last commit. Yours come one by one, those of others as a number. `git branch <name> <commit>` in that repo brings one back, as long as git has not cleaned up. All of it is in `~/.local/state/lidless/fetch.log`, the last 200 KB. Any key closes the results, once they have been there for half a second.

When it is done lidless looks again and asks GitHub again, so that the checks and pull requests are new too.

What the remotes said then counts from there on, also for `ls` and `check` and without a network. A tag that the remote has makes its commits safe, and so all that lie below it, for `stale_days`, since it may be deleted there; where a remote has more than 5,000 tags beside its branches, none of them does. A branch that is still listed here but is gone from the remote does not make anything safe any more, and the footer says `origin no longer has feature/x`; for one that was moved, only what the remote has now counts. That holds until the remote branch changes here or lidless fetches again, however long ago it was. A remote branch that changed here after that fetch, by a push of yours for one, counts as it is. Without such an answer every remote branch counts as git has it.

## Clear

<kbd>Ctrl</kbd> <kbd>x</kbd> on the wall, or a click on `to clear` in its totals, or on `3 removed` when nothing is left to clear, opens a page with the branches and stashes that have landed on a trunk of the remote, by repo, and below them the worktrees that can go; on a repo's page the key opens the same for that repo. You tick what may go, lidless asks, removes it with a backup, and lists what went.

| Key | On this page |
| --- | --- |
| <kbd>Space</kbd>, click | tick a line, or take the tick back; on a backup younger than 30 days a click only selects |
| <kbd>a</kbd>, `all` | tick all with an exact proof; with all of these ticked, none |
| <kbd>Enter</kbd>, `remove` | ask about what is ticked |
| <kbd>u</kbd>, `put back` | put back the removed branch, stash or worktree in the footer |
| <kbd>y</kbd>, `copy command` | copy the command that removes the worktree in the footer |
| <kbd>↓</kbd> <kbd>↑</kbd> <kbd>j</kbd> <kbd>k</kbd> wheel, <kbd>PgUp</kbd> <kbd>PgDn</kbd>, <kbd>Home</kbd> <kbd>End</kbd> <kbd>g</kbd> <kbd>G</kbd> | move |
| <kbd>Esc</kbd> <kbd>←</kbd> <kbd>h</kbd> <kbd>Backspace</kbd> | back, which drops the ticks |

- What a line says: the name (of a stash its message), the proof and the age. `merged in #12`, `merged into origin/main` and `squashed into origin/main in 1a2b3c4` are exact. `weaker: every file reached origin/main` means that every version of its files was on the trunk at some time, but not the change as one: look at it first, <kbd>a</kbd> never ticks it. `nothing of its own, stands on origin/main` is a branch that was reset to the trunk.
- Nothing is ticked beforehand. A tick belongs to the commit: when a branch moves, the tick goes.
- `dropped` in the footer names the files that the branch added and dropped again and that no trunk ever had. No proof tells of those, and they go with the branch. The question names them again, and what rests on the weaker proof by the look right before it, whatever the line said. The box keeps its place while each item is looked at once more, and what it has to say comes into the rows kept for it. What goes makes the box higher where it has to, upwards. In a window too low for all of it what goes for good comes first, and more than fits is counted as `+2 more not shown`. What no other row names stands under `THE REST`, `app: topic, fix-login, worktree wt; lib: worktree old`, as many as fit in two lines, or under `REMOVES` when that is all. Only <kbd>y</kbd> or a click on `(y)es` removes, and neither counts when it comes before the question can be read, nor again within a second of that: the box says `let go of y first`, or `too early: click again`.
- Each item is checked again right before it goes. One that has moved, is checked out or is needed by a rebase, a worktree or another branch stays, as does one whose proof has become weaker than the question said, and its line says why. In a repo where no fetch of the last 24 hours saw the trunk as it is here, nothing can go: its title says `fetch first`, and <kbd>Ctrl</kbd> <kbd>f</kbd> does that. After a push of your own the trunk you pushed needs a new fetch as well: what is only in there stays until then, and its line says so.
- Never removed: worktrees that git would want `--force` for (see below), branches with a checkout, trunks, new branches, anything with work that is not on the remote's trunk, and anything on the remote. Files that you have not committed stay as they are, but for what git ignores in a worktree that you remove, which the question names.
- While it works, <kbd>Esc</kbd> stops after the item it is at. Quitting waits for that item too: when that takes a moment, a line on the normal screen says so, behind the same spinner, and <kbd>Ctrl</kbd> <kbd>c</kbd> ends the wait. After it lidless prints what stayed and why, and any command that is left to you. When you end the wait, git goes on alone: lidless then says what it was at, and for a worktree which two lock files to delete should git stop before it is done and leave the folder.
- It works without `gh` and with `--no-github`, by what git can prove. `ls` and `check` never remove anything.

### Worktrees

Below the branches and stashes of a repo stands each worktree that can go: a detached one that is green, and one whose branch is. It is ticked like the others, and <kbd>a</kbd> takes it when its proof is exact. It has no box, and says why, when the footer has read that it may not go, when it is the main checkout (switch it to another branch), and while somebody is in its folder or below it: lidless itself (`lidless runs in it`) or a running agent of swarmdeck (`an agent is at work in it`). Both are asked again before the question and right before it goes, and when `swd` is installed but does not answer, the question says that it cannot be told, in the warning colour. A worktree of which the question did not say so stays when `swd` gives no answer right before it goes. Nothing is removed with `--force`, so it stays where there are edits or new files, where it is locked, has submodules, a ref of its own (below `refs/worktree/`, `refs/bisect/` or `refs/rewritten/`), settings of its own, a worktree or another disk in its folder, a repo of its own there that lidless knows and that is not in an ignored folder (also the `.git` of one in a folder that git tracks), where no fresh fetch lets anything go, or where the folder has changed since the scan. A repo in an ignored folder does not keep it: it is named, see below.

The footer says what goes with it for good. git deletes ignored files without a word, and no backup holds them. Those that are not on [`clean_ignored`](configuration.md#what-may-go-with-a-worktree) come first, behind `loses`, each with its size: files before folders, since a small `.env` is what nothing makes again, those at the top first, then the folders, the largest first. As many as fit are named, then `and 7 more`; those on the list follow in one muted line, `also  node_modules, log, tmp  512 MB`. An ignored folder is named as one, `vendor`. A name that a screen cannot show is in quotes, `'\u200b'`. Symlinks and files that the main checkout (in a bare layout `base`) has with the same content are left out. A git repo below an ignored folder is named with what it holds, as `2 commits on no remote` or `edits in 3 files`, or `all of it is on its remote`. The sizes and repos are read for at most 2 seconds: `over 1.2 GB` is a size that was cut off, `not counted` one that was not begun, and `not all of it was looked through` means that there may be a repo in there. Where the names cannot be read the worktree stays.

It also gives the command, `git -C <repo> worktree remove <folder>`, which <kbd>y</kbd> or `copy command` copies, also over SSH, for those who would rather do it by hand. That command makes no backup. What the footer says of the folder is read when the cursor comes to rest on the line, behind a spinner, and <kbd>y</kbd> and `copy command` read it once more and copy only what that answer allows; when you have moved on by then, nothing is copied. What happens between the copy and your paste lidless does not see, so paste it soon. In a window too narrow for all of it the command is not shown, only copied, and one too low says `and more: open a larger window` when it has to leave out something that goes. Where `status.showUntrackedFiles=no` would let git delete new files without asking, the command sets it back to `normal`.

The question says `Remove 2 branches and 3 worktrees in 2 repos?`, or `in app?` when it is one. Before there is a yes each worktree is read once more, with 10 seconds for the sizes and repos of all of them together, and `clean_ignored` as it is in the settings at that moment. It is a table, with what a line is about on the left:

```
Remove 2 worktrees in app?

LOSES          in no backup
export         .env 1.2 KB, vendor/bundle 412 MB
               a git repo in tmp/probe: 2 commits on no remote
review-pr      .env 1.2 KB

WEAKER PROOF   review-pr

DROPPED        never in a trunk
export         notes.txt

ALSO           log, tmp, 427 KB
```

What stands under a heading in the warning colour has to be there, all of it, before <kbd>y</kbd> counts: under `LOSES` what each worktree takes along that is not on the list, in the order of the footer, and each git repo in there, on the list or not; under `NO WAY BACK` each old backup. `ALSO` is what is on the list. At most 12 files and 6 folders are named, then `and 30 more files and 2 more folders, 1.5 MB`. In a window that is too low for that it names fewer and counts the rest, and with many worktrees it has one line for all of them, `10 worktrees: 10 x .env 12 KB, 3 x vendor 1.2 GB`. In a window too small for that there is no yes. A narrow window has one column, with the text after its label. What the question knew of is what may go: an ignored file or a git repo that turns up after the question, or a repo that has changed since, keeps the worktree, and the results say so. One that stayed after a yes is looked through without a time limit the next time it is asked about.

The results say how many went, and of the rest only what is news: what stayed and why, and what is left to do. <kbd>u</kbd> there, or a click on `u to undo`, puts back all that was just removed (not old backups, which are gone for good); any other key closes the box. What the question listed under `LOSES` or `ALSO` does not come back with it. The branch of a removed worktree stays, `keeps` in the footer names it. It is free then, so the look that follows lists it, to be ticked in turn. A detached worktree may hold the last name of its commit: `leaves commit 1a2b3c4d5e on no branch` says so, though its work is on the trunk, and `dropped` names the files that its commits added and dropped again, as for a branch. A removal by lidless keeps that commit in its backup, and those that only the reflog of its `HEAD` holds; by hand they go, and the footer says how many of yours there are.

Below `REMOVED` a worktree has a mark of its own, and its line says on which branch it was or that it was detached. <kbd>u</kbd> or `put back` makes it again in its folder, which has to be absent or empty: on its branch where that is still on the commit and free, else detached. Ignored files do not come back, and `git worktree add` runs the `post-checkout` hook of the repo. The footer gives the command for that where there is room, else the one that leaves it detached.

The backup of each is a ref below `refs/lidless/trash/` in the repo itself, so the commits stay, also those that only the reflog of the branch held. Below `REMOVED` the page lists them, also after a restart. They stay until you remove them: those older than 30 days get a tick box of their own, and going from there is for good. The question names each of these, with the number of commits that only the reflog held; where the window has no room for that, it has no yes. By hand, in the repo:

```sh
git for-each-ref refs/lidless/trash                                       # what is there
git branch feature/x refs/lidless/trash/20270115-080000/branch/feature/x  # a branch back
git stash store -m 'my message' <the commit of the stash>                 # a stash back, on top of the list
```

A branch that <kbd>u</kbd> puts back has its settings again (its upstream, for one). By hand it has not: they are in `lidless/trash/20270115-080000.json` in the git folder, as is the message of a stash, for when the footer has no room for the command with it. The commands that lidless prints for you to paste are for `sh`, `dash`, `bash` and `zsh`, not for `fish`. A clone that you delete takes its backups along, and `git push --mirror` would publish them.

## lazygit

With [lazygit](https://github.com/jesseduffield/lazygit) installed, <kbd>Ctrl</kbd> <kbd>g</kbd>, or a button in the footer or at the top of a repo's page, opens it in the checkout of the item in the footer, else in the main checkout (in a bare repo the one named `base`, else the first). The dashboard looks again when it closes. lazygit is its own program: it can change the repo, and it fetches by itself unless its own setting `git.autoFetch` is off. `lidless doctor` says whether it is found.

## Bricks

A brick is a branch, a worktree without one, or a tag or other ref that alone holds commits of yours. Its first mark is the kind, taken from the start of the name: an icon with a Nerd Font, else a letter. The help screen shows the one in use.

| Letter | Kind |
| --- | --- |
| `F` `H` `B` `R` `L` `C` | feature, hotfix, bugfix, review, release, chore |
| `M` `D` | main, master or trunk; develop or dev |
| `W` | a worktree; on the wall one without a branch, or one whose detached rebase or bisect left commits behind |
| `T` | a tag, or another ref such as `refs/keep/x` or a worktree's own `refs/worktree/x`, with commits that no remote, branch or worktree holds, but for a branch or worktree that has landed |
| `•` | any other name |

Its second mark is the number of commits or files that are only here. Without any it is about the pull request: the checks of an open one, as the worst group and its count (`+` from ten on), else the state. A landed brick without a pull request has the mark of a merged one to clear (`✓`).

The mark after a repo's name is that of the checks on its default branch, whatever branch you are on: the footer says `4 checks on main`. GitHub counts a cancelled one as failed, and so does lidless. A commit that was pushed to two branches has the checks of both.

| Colour | Means |
| --- | --- |
| red | commits on no remote; the number counts them. For a tag or ref, and for a worktree that is gone, the footer has the command that puts them on a branch, to be pushed as any other. Pushing the tag alone saves them too, but git does not record which tags a remote has: the brick stays until lidless has fetched |
| muted red, marked `~` without a Nerd Font | commits still being checked for having landed. They count as red until then |
| yellow | files or a merge that are not committed |
| purple | stashes; the number counts those that have not landed. When all have, the brick is green with the mark of one to clear. On the repo's page each landed stash is green, and its footer names the proof. To drop several, start with the highest number: dropping one renumbers those above it |
| green | merged into a trunk, itself or with the branch it was merged into, or landed there in another form, with nothing left to lose: can be deleted, by hand or on [the page that clears](#clear). Its worktree, if it has one, goes first: that page removes it and names the ignored files it takes along. The footer names the proof of a landed one: `landed in origin/main as 3b8f21a`, or `landed in origin/main, in several commits` |
| half grey, half green with `✓` | landed on your local main only. It is still work: it counts as commits on no remote until main is pushed, and the footer says `landed in main here, main is not pushed`. The totals count these as `landed here` |
| grey | nothing to do. With the mark of a merged pull request it is usually in another branch and not in main yet |
| grey with a green sprout (`*` without a Nerd Font) | a branch that was just made and holds nothing yet. The footer says `new, nothing committed yet`. It is not one of the totals' `to clear`. Made from a trunk that is not pushed yet, the trunk is red and the new branch is not |

Files, a merge and anything unfinished come first: such a brick looks as it would without the above. While anything is being checked, the wall's bar has a loading sign and how many bricks are left, `checking 7` (on a narrow screen the sign and the number), and it never says it is safe. The tiles stay where they are when the answers come, until the next look. The sign turns with a Nerd Font and stands still in the plain set. A repo whose red is all being checked has its count muted too, in the list of repos and in the footer.

On the wall a repo's bricks come in this order: the checked-out branch (in a bare repo that of the worktree `base`; a detached checkout's own brick), `main`, `develop`, then by urgency: commits, files or anything unfinished, merged and ready to go, newest. The stashes come after the bricks with any of the first two. When that order would push a brick with work (commits, files, a merge, stashes, anything unfinished) into `+N`, urgency alone decides. A repo's page always goes by urgency.

| Pull request | Plain | Means |
| --- | --- | --- |
| open | `#` | |
| draft | `◦` | open, not ready for review |
| closed | `⊘` | closed without a merge, and the branch still stands where it was |
| merged | `✓` | merged, and the branch still stands where it was. Into a branch that is no trunk, or a trunk name that is neither the default branch nor on origin, it proves nothing until that branch is in a trunk itself. While the remote has the work in that branch, as of your last fetch and by GitHub's word, the commits do not count, the brick is grey, and the footer says `in <branch> (#12), not in main yet`, with the number of that branch's open pull request. Otherwise they still count, and it says `merged into <branch>` |

| Checks, worst first | Plain | Colour |
| --- | --- | --- |
| failed, or cancelled | `✗` | red |
| needs you | `?` | orange |
| running | `▸` | yellow |
| waiting | `…` | yellow |
| passed | `✓` | green |
| skipped | `-` | grey |

An item's footer and its line on a repo's page show every group, such as `✗1 ✓4`; where there is no room, and beside a repo's name, only the worst. On a very narrow page a line drops that too when it would push out the branch names; the footer still has it.

A branch is new while no commit was made on it, by its reflog, and its tip is on a trunk, of the remote or a local one. Pulling the trunk into it changes nothing. One that was fast-forwarded into a trunk has commits in its reflog, so it is merged. Once it has been pulled, and without a reflog, as in a bare clone, the tip has to be on the first-parent line of a trunk, and then a branch that was fast-forwarded looks new too. When in doubt it is not new: a branch made from what the remote has under the same name, or one in a repo with reftables.

The footer of a branch that is no trunk, and of a detached worktree, says where it stands against its base: `142 behind dev, forked 3 weeks ago`, or `up to date with dev`. The base is the trunk of the remote (without a remote a local one) that the branch has the fewest commits of its own against, the default branch on a tie. The age is that of the commit where they parted. git is asked once the selection rests, so the line comes a moment later, and stays empty in a shallow clone, without history in common or when git fails. Where the terminal is under 28 rows high the wall's footer has no room for it.

## Detached worktrees

The footer of a worktree without a branch says where its commit stands. The first line that fits wins; with something unfinished in it there is none, only what ends that.

| Line | Means | Colour |
| --- | --- | --- |
| `on origin/<branch>` | a remote branch holds the commit | grey, yellow with files |
| `from <branch>, merged in #12, nothing of yours here` | GitHub merged it into a trunk; the last part is left out for your own commits, when there are files and when its own refs hold commits | green, yellow with files; grey in the main checkout, when locked or when its own refs hold commits |
| `also on the branch <name>` | a local branch holds it | as its counts say |
| `yours, on no branch: git switch -c <name> keeps them` | no branch holds your commits; where there is room it also names the tag or second worktree that does | red |
| `also in the tag <name>` | a tag holds others' commits | grey, yellow with files |
| `also in the worktree <name>` | a second detached worktree stands on the commit or above it, with nothing unfinished in it | grey, yellow with files |
| `16 commits only in this folder, by <author>, in no merged pull request` | others' commits that no branch, tag or other worktree holds; the brick has their number in italics, and the last part waits for GitHub's answer | grey, yellow with files |

When the commit belongs to a pull request that is open, closed, or merged into a branch that is no trunk, the footer and the row on the repo's page show that one.

A green one counts as "to clear", and [the page that clears](#clear) removes it with a backup after a yes, or gives the command; either takes its ignored files along. On a narrow screen words are left out and branch names cut, never the command.

A `!` before the letter says that a merge, rebase, cherry-pick, revert or bisect is not finished in its checkout. The footer names it and what ends it.
