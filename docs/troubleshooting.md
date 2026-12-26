# Troubleshooting

Start with `lidless doctor`.

- A repo is missing: it lies deeper than `depth`, or in a folder that is always skipped. Name its folder on the command line to be sure. Symlinks are not followed.
- `unsafe repository` or `dubious ownership`: git refuses folders that belong to somebody else. Run the `git config --global --add safe.directory` line it suggests, if you trust the folder.
- "worktree is gone or moved": you moved a worktree by hand. `git worktree repair <new path>` in the repo reconnects it; if it is really gone, `git worktree prune`.
- "cannot make sense of .../orig-head" or ".../BISECT_START": a rebase or bisect was cut short, and lidless cannot tell which commits it started from. Try `git rebase --abort` or `git bisect reset <branch>` in that checkout first. If the abort fails because git's own notes are gone, `git rebase --quit` clears what is left; it does not bring commits back, so look at `git reflog` before.
- Pushed work still shows red: the clone does not know yet. `git fetch`, then <kbd>Ctrl</kbd> <kbd>r</kbd>.
- A merged branch still shows red: its tip is not the commit that was merged, so something on it was not. Or it was merged into a branch that is no trunk, or that origin does not have, which the footer says. Or five newer pull requests from the same branch name hide the merged one. Without `gh`, and with no answer from GitHub in the last week, every squash-merged branch whose remote is gone looks like this; check `lidless doctor`.
- Somebody else's commits show as mine, or mine as "not yours": set `emails` to the other addresses you commit with.
- Boxes or question marks instead of icons: no Nerd Font in this terminal. `--tier plain`, or `tier=plain` in the settings.
- Links do not click: the terminal must support OSC 8. Inside tmux 3.4 or later add `set -as terminal-features ",*:hyperlinks"` to `tmux.conf`. <kbd>Enter</kbd> works everywhere.
- <kbd>y</kbd> copies nothing: the terminal must allow OSC 52. Inside tmux, `set -s set-clipboard on`.
- In tmux the tab reads `lidless` while the dashboard runs, where tmux would have shown `python`. That takes a window tmux names itself, after the command in it: a window you named keeps its name, and a format of yours that shows something else, such as the folder, stays as it was. If a killed lidless left options behind, the next one that starts removes them.
- It is slow: the time goes to `git status` in the largest checkouts. `lidless` on fewer folders, or `skip`, helps; so does `git config core.untrackedCache true` in the large ones.
