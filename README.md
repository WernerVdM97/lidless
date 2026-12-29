<div align="center">

<img src="docs/assets/eye.gif" alt="A pixel eye with a slit pupil, looking left and right" width="270">

<h1>lidless</h1>

**The eye that never sleeps on your git repos.**

Every repo on this machine, on one wall.<br>
See what was never pushed before you close the lid.

<img alt="Python 3.9 or later" src="https://img.shields.io/badge/python-3.9%2B-89b4fa?style=flat-square&labelColor=1e1e2e">
<img alt="No dependencies" src="https://img.shields.io/badge/dependencies-none-a6e3a1?style=flat-square&labelColor=1e1e2e">
<img alt="Asks before it removes" src="https://img.shields.io/badge/your%20repos-asks%20before%20it%20removes-a6e3a1?style=flat-square&labelColor=1e1e2e">
<img alt="Runs on macOS and Linux" src="https://img.shields.io/badge/runs%20on-macOS%20%C2%B7%20Linux-cba6f7?style=flat-square&labelColor=1e1e2e">
<a href="LICENSE"><img alt="MIT licence" src="https://img.shields.io/badge/licence-MIT-fab387?style=flat-square&labelColor=1e1e2e"></a>

[Install](#install) · [Use](#use) · [Works with](#works-with) · [Docs](#docs)

<img src="docs/assets/hero.png" alt="The lidless wall: a red bar says six repos keep work only on this machine, one tile per repo with a brick per branch, eleven clean repos below, and the selected repo in the footer with buttons to open it, copy its path and start lazygit" width="100%">

<sub>A tile per repo, a brick per branch. Red was never pushed, yellow is not committed, purple is stashed.</sub>

</div>

## Why

<table>
<tr>
<td width="33%" valign="top">

### 🚪 Safe to leave?

Commits, edits, new files and stashes that exist only here. One bar, red or green.

</td>
<td width="33%" valign="top">

### 🧱 One wall

The repos with work take the space. The clean ones fold into a corner.

</td>
<td width="33%" valign="top">

### 🔍 One key deeper

Press a letter or click a tile twice: branches, worktrees, stashes and the files behind them.

</td>
</tr>
<tr>
<td valign="top">

### 🧹 What can go

Squash-merged branches, and worktrees left over from a review, turn green once git finds all of their work on a trunk of the remote, or GitHub says the very commit you hold was merged into one. Tick the branches, stashes and worktrees among them, say yes, and they go, with a way back. What a worktree takes along for good is said first, small files such as a `.env` before large folders.

</td>
<td valign="top">

### 🚦 Your PRs

Open pull requests and their checks, on the branch they belong to. Every link clicks.

</td>
<td valign="top">

### 🙈 Hands off

It writes only when you tell it to. A fetch asks first, and so does removing branches, stashes and worktrees that have landed, each with a backup; putting one back only adds. It never touches a file you have not committed: a worktree with edits stays, and before you say yes you see what git ignores in one: files first and by name, what does not fit as a number with its size. If it cannot read a repo, it will not call you safe.

</td>
</tr>
</table>

## Install

```sh
curl -fsSL https://raw.githubusercontent.com/WernerVdM97/lidless/main/install.sh | bash
```

Then point it at the folder that holds your repos:

```sh
lidless ~/code
```

`lidless doctor` checks the lot. With [`gh`](https://cli.github.com) logged in you also get pull requests, checks and merged branches. No Nerd Font? `lidless --tier plain`.

Reading the script first, the dev channel, uninstalling: [docs/install.md](docs/install.md).

## Use

| | |
| --- | --- |
| `lidless [DIR...]` | the dashboard |
| `lidless ls` | the same as a list, or `--json` |
| `lidless check` | one line and an exit status, for scripts |

In the dashboard: <kbd>A</kbd> to <kbd>Z</kbd> open a repo, <kbd>↑</kbd> <kbd>↓</kbd> move, <kbd>Enter</kbd> the web page, <kbd>y</kbd> copy the path, <kbd>Ctrl</kbd> <kbd>r</kbd> look again, <kbd>Ctrl</kbd> <kbd>f</kbd> fetch all repos, <kbd>Ctrl</kbd> <kbd>x</kbd> clear what has landed, <kbd>Ctrl</kbd> <kbd>g</kbd> lazygit, <kbd>?</kbd> help, <kbd>q</kbd> quit. The mouse works everywhere: a click pins an item in the footer, a second one opens it, and the footer has buttons for a phone.

<table>
<tr>
<td width="50%"><img src="docs/assets/tree.png" alt="One repo opened: ten branches with commits, edits, pull requests and their checks, one of them new, two worktrees, one of them detached and merged, and the selected branch in the footer"></td>
<td width="50%"><img src="docs/assets/safe.png" alt="A green bar says it is safe to sign off, above a green eye and nine clean repos"></td>
</tr>
<tr>
<td align="center"><sub>One repo, every branch, worktree and stash</sub></td>
<td align="center"><sub>Nothing left behind</sub></td>
</tr>
</table>

<p align="center">
<img src="docs/assets/phone.png" alt="The wall and one repo on a narrow client, without a Nerd Font" width="80%">
<br>
<sub>From your phone over SSH. No Nerd Font needed.</sub>
</p>

> [!NOTE]
> "Pushed" means as of the last fetch, and lidless fetches only when you ask it to: <kbd>Ctrl</kbd> <kbd>f</kbd>, then yes. Files that git ignores are listed with their size, but never count as work. What it removes, what never, and the way back: [docs/cli.md](docs/cli.md#clear). More of what it can and cannot see: [docs/architecture.md](docs/architecture.md#what-counts).

## Works with

| | |
| --- | --- |
| 🎨 [hue-maxxing](https://github.com/WernerVdM97/hue-maxxing) | one theme for all of it; `huemax set nord` and lidless follows on its next frame |
| 🌿 [lazygit](https://github.com/jesseduffield/lazygit) | <kbd>Ctrl</kbd> <kbd>g</kbd> opens it on the selected repo |
| 🐝 [swarmdeck](https://github.com/WernerVdM97/swarmdeck) | the dashboard for your agents; one newer than 0.2.0 puts every repo's face before its name, bright while an agent works there and muted when none does |

## Docs

| | |
| --- | --- |
| [Install](docs/install.md) | options, dev channel, uninstall |
| [Command line](docs/cli.md) | every command, key and exit status |
| [Configuration](docs/configuration.md) | settings, palette, ticket links |
| [Troubleshooting](docs/troubleshooting.md) | when something looks off |
| [Architecture](docs/architecture.md) | what counts as work, and how it fits together |

## Credit

lidless grew out of a daily habit of running [multi-git-status](https://github.com/fboender/multi-git-status) by Ferry Boender. If you want a small shell script that prints one line per repo, use that. No code is shared.

## Licence

[MIT](LICENSE)
