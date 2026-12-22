# Install

lidless is Python 3.9 standard library only: no dependencies, no daemon. It needs Python 3.9 or newer and git. `gh` is optional.

## Installer

```sh
curl -fsSL https://raw.githubusercontent.com/WernerVdM97/lidless/main/install.sh | bash
```

To read it first, download it, read it, then run it:

```sh
curl -fsSLO https://raw.githubusercontent.com/WernerVdM97/lidless/main/install.sh
less install.sh
bash install.sh
```

The installer needs no sudo. It downloads the latest release tag to `~/.local/share/lidless/<version>` (under `$XDG_DATA_HOME` when set), points a `current` symlink at it and links `lidless` into `~/.local/bin`. It prints every path it writes. Running it again upgrades in place and drops the old version; a run that fails leaves the old one working. It never touches a `lidless` it did not install.

| Option | Does |
| --- | --- |
| `--ref REF` | install a branch or tag instead of the latest release (`--ref dev` for the development version) |
| `--uninstall` | remove everything the installer wrote |
| `--help` | usage |

It checks that `python3` is 3.9 or newer and says what is missing. On macOS without the command line tools it tells you to run `xcode-select --install`. It warns when `~/.local/bin` is not on your `PATH`.

## Stable and dev

`main` is stable, and the installer's default is the latest release made from it. `dev` is the cutting edge and may break. To follow it:

```sh
curl -fsSL https://raw.githubusercontent.com/WernerVdM97/lidless/dev/install.sh | bash -s -- --ref dev
```

Run that again to pick up new commits; run the plain installer to go back to stable.

## From a clone, or pip

`bin/lidless` runs from a checkout as it is, also through a symlink. `pip install .` works too. The installer is the route this project tests most.

## Check

```sh
lidless doctor
```

prints one line per part (git, GitHub, settings, roots, palette, terminal) with the fix next to anything missing.

## GitHub

Install [`gh`](https://cli.github.com) and run `gh auth login`. lidless asks it for the open pull requests, their checks and the merged branches of your clones on github.com. It sends the owner, repo and branch names, reads, and never writes. Turn it off with `--no-github` or `github=0`.

## Uninstall

```sh
curl -fsSL https://raw.githubusercontent.com/WernerVdM97/lidless/main/install.sh | bash -s -- --uninstall
```

removes the link, the data folder and the GitHub cache. Your settings (`~/.config/lidless`) are kept; delete them yourself if you want them gone.
