# Configuration

Settings live in `~/.config/lidless/lidless.conf` (`$XDG_CONFIG_HOME/lidless/lidless.conf`; override the whole path with `LIDLESS_CONFIG`). One `KEY=value` per line, `#` comment lines, parsed and never sourced. `lidless doctor` names unknown keys. Booleans take `1/0`, `on/off`, `yes/no` or `true/false`. A bad value falls back to the default.

```sh
roots=~/code,~/dotfiles
jira_url=https://jira.example.com
```

| Key | Default | Meaning |
| --- | --- | --- |
| `roots` | empty | folders to look in, comma separated; empty takes the current folder |
| `depth` | `4` | how many folders deep |
| `skip` | empty | folder names never to look in, on top of `node_modules`, `.cache` and `.Trash` |
| `emails` | empty | other addresses you commit with; the `user.email` git uses in each repo is always yours |
| `stale_days` | `14` | after how many days without a fetch a repo counts as stale, and for how many days the tags a remote had at a [fetch](cli.md#fetch-all) make commits safe |
| `refresh` | `0` | seconds between automatic looks; `0` waits for <kbd>Ctrl</kbd> <kbd>r</kbd> |
| `github` | `1` | ask GitHub through `gh` |
| `tier` | `auto` | `nerd`, `plain`, or `auto`: plain under 63 columns |
| `palette` | empty | path to a palette file; empty uses the current huemax theme, else the built-in Catppuccin Mocha |
| `jira_url` | empty | your Jira site; a key such as `AB-123` in a branch name then links to its ticket. `lidless doctor` shows the address in use |
| `jira_projects` | empty | project keys that count (`AB,CD`); empty takes any `KEY-123` in capitals |
| `clean_ignored` | `.DS_Store,__pycache__,node_modules,log,tmp` | ignored files and folders that may [go with a worktree](#what-may-go-with-a-worktree) without a warning |

## What may go with a worktree

A removed worktree takes its ignored files along, and no backup holds them. `clean_ignored` names those you would not miss. [The page that clears](cli.md#worktrees) warns of all that is not on it, by name and size, and gives the rest one muted line; it reads the setting at every question. What you set takes the place of the default, so repeat what you want to keep of it:

```sh
clean_ignored=.DS_Store,__pycache__,node_modules,log,tmp,*.log,web/dist
```

An entry without `/` is the name of a file or folder at any depth, one with `/` inside or in front is a path from the top of the worktree, and either takes all that lies below a folder it names. `*` and `?` stand for characters of one name, never for a `/`; every other character, `[` too, stands for itself. A `/` at the end changes nothing.

To find what to put there, list what git ignores in a worktree:

```sh
git ls-files --others --ignored --exclude-standard --directory
```

The list only changes what is warned about. What is not on it does not keep a worktree, and what is on it gets no backup.

A git repo below an ignored folder is another matter: the page names it before the worktree goes, with what it has that is nowhere else, whether the folder is on the list or not. Bundler's cache and its gems without work of their own are left out. [What may go unnamed](architecture.md#known-gaps).

## Environment

`LIDLESS_<KEY>` (`LIDLESS_ROOTS`, `LIDLESS_DEPTH`) wins over the file, and a command line option wins over both.

| Variable | Meaning |
| --- | --- |
| `LIDLESS_CONFIG` | settings file, replacing `~/.config/lidless/lidless.conf` |
| `LIDLESS_GH` | the command to use for `gh` |
| `LIDLESS_LAZYGIT` | the command to use for `lazygit` |
| `LIDLESS_SWD` | the command to use for `swd`, swarmdeck's, which gives [the face before a repo's name](architecture.md#how-it-fits); lidless hands out none, a repo gets one from its first agent or in swarmdeck's picker (`swd faces`) |
| `LIDLESS_DEBUG` | `1` prints a traceback when something breaks |
| `NO_COLOR` | `lidless ls` without colours |

## Palette

lidless draws with the colour names swarmdeck, tmux-onebar and nocap share. Without a `palette` key it reads the current [huemax](https://github.com/WernerVdM97/hue-maxxing) theme, `${XDG_STATE_HOME:-~/.local/state}/huemax/current/palette.env`, so `huemax set <name>` recolours it on its next frame. Without huemax it uses Catppuccin Mocha. A palette file is `name=#rrggbb` lines, never sourced; names it lacks keep their built-in colour, and `lidless doctor` lists any it does not know. The muted reds of work still being checked are worked out from `red`, `fg`, `fg_mute` and `on_accent`, so no palette has to name them.

Palettes with other names, such as Catppuccin's (`mauve`, `surface0`), Omarchy's or base16, are [huemax's to translate](https://github.com/WernerVdM97/hue-maxxing/blob/main/docs/themes.md#palettes-from-elsewhere). lidless leaves a file with Catppuccin's `base` and `text` alone and uses its own colours, and `lidless doctor` says so. For such a palette: save the file as `~/.config/huemax/themes/<name>/colors.toml` (`base16.yaml` for a base16 scheme), run `huemax set <name>` and remove `palette`.
