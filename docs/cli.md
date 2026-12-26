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
| 0 | everything is on a remote |
| 1 | work exists only on this machine |
| 2 | it could not tell: a repo that cannot be read, no repos at all, or a wrong option |

`check` and `ls` agree with the dashboard: a branch GitHub said was merged, at any time in the last week, stays safe while its tip is the one that was merged, also without `gh`. Once GitHub says the repo is gone, that proof goes too.

```sh
lidless check -q ~/code || echo "not yet"
```

## ls

One line per repo that needs attention; `--all` adds the clean ones. `--json` prints every repo:

```json
{
  "safe": false,
  "repos": [
    {
      "name": "po-tay-toes", "path": "/home/sam/code/po-tay-toes", "web": "https://github.com/fellowship/po-tay-toes",
      "commit": 3, "edit": 0, "new": 0, "stashes": 0, "other": 0, "behind": 0, "fetched": 1766430000, "error": "",
      "items": [
        {"kind": "branch", "name": "feature/stew", "commit": 3, "edit": 0, "new": 0, "other": 0, "behind": 0, "subject": "Boil them"}
      ]
    }
  ]
}
```

`commit` counts your commits on no remote, `other` those that are not yours, `edit` changed files, `new` untracked ones. `fetched` is a Unix time, or `null` for never. `items` lists the branches and detached worktrees that hold commits or files.

## Keys

| Key | On the wall | In a repo |
| --- | --- | --- |
| <kbd>A</kbd> to <kbd>Z</kbd> | open that repo | |
| arrows, wheel | next, previous repo | next, previous line; <kbd>j</kbd> <kbd>k</kbd> too |
| <kbd>PgUp</kbd> <kbd>PgDn</kbd> <kbd>g</kbd> <kbd>G</kbd> | | a page, the top, the end |
| <kbd>Enter</kbd> | open the selected repo | open its web page: the pull request, else the branch, else the repo |
| <kbd>Tab</kbd> | next repo | next repo with work |
| <kbd>y</kbd> | | copy the path |
| <kbd>Ctrl</kbd> <kbd>r</kbd> | look again | look again |
| <kbd>Ctrl</kbd> <kbd>g</kbd> | open lazygit for the selected repo or brick | open lazygit for the selected line |
| <kbd>Esc</kbd> | quit | back to the wall |
| <kbd>?</kbd> | help | help |
| <kbd>q</kbd> | quit | quit |

The letter that opens a repo follows its name, lowercase and dim. <kbd>Q</kbd> quits, so no repo gets that letter; from the 26th repo on, use the arrows or the mouse. Hover selects and a click opens. Over SSH a web page is copied to your clipboard instead of opened. The cross in the top right corner quits from every view.

## lazygit

With [lazygit](https://github.com/jesseduffield/lazygit) installed, <kbd>Ctrl</kbd> <kbd>g</kbd>, or the button at the top of a repo's page, opens it in the checkout of the selected item, else in the main checkout (in a bare repo the one named `base`, else the first). The dashboard looks again when it closes. lazygit is its own program: it can change the repo, and it fetches by itself unless its own setting `git.autoFetch` is off.

## Bricks

A brick is a branch, or a worktree without one. The letter is the kind, taken from the start of the name.

| | |
| --- | --- |
| `F` `H` `B` `R` `L` `C` | feature, hotfix, bugfix, review, release, chore |
| `M` `D` | main or master, develop |
| `W` | a worktree without a branch |
| `•` | any other name |

| Colour | Means |
| --- | --- |
| red | commits on no remote; the number counts them |
| yellow | files that are not committed |
| purple | stashes |
| green | merged on GitHub with nothing left to lose: can be deleted |
| grey | nothing to do; a mark shows the checks of its pull request |
