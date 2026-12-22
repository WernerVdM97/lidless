#!/usr/bin/env bash
# lidless installer. Usage:
#   curl -fsSL https://raw.githubusercontent.com/WernerVdM97/lidless/main/install.sh | bash
# or download it, read it, run it. Options: --ref REF, --uninstall, --help.
# No sudo: everything goes under ~/.local. Runs on macOS bash 3.2 and bash 5.
OWNER=WernerVdM97
REPO=lidless
# Overrides, for testing: LIDLESS_TARBALL=<local .tar.gz>, LIDLESS_URL_BASE, LIDLESS_API_BASE.

main() {
  set -eu

  local url_base="${LIDLESS_URL_BASE:-https://github.com/$OWNER/$REPO/archive}"
  local api_base="${LIDLESS_API_BASE:-https://api.github.com/repos/$OWNER/$REPO}"
  local data="$HOME/.local/share/lidless"
  case "${XDG_DATA_HOME:-}" in /*) data="$XDG_DATA_HOME/lidless" ;; esac  # a relative one is invalid
  local bin="$HOME/.local/bin"
  local ref="" uninstall=0

  while [ $# -gt 0 ]; do
    case "$1" in
      --ref) [ $# -ge 2 ] || die "--ref needs a branch or tag"; ref="$2"; shift 2 ;;
      --ref=*) ref="${1#--ref=}"; shift ;;
      --uninstall) uninstall=1; shift ;;
      -h|--help) usage; return 0 ;;
      *) usage >&2; die "unknown option: $1" ;;
    esac
  done

  if [ "$uninstall" = 1 ]; then
    do_uninstall "$data" "$bin"
    return $?
  fi

  check_prereqs
  if { [ -e "$bin/lidless" ] || [ -L "$bin/lidless" ]; } && ! ours "$data" "$bin/lidless"; then
    die "$bin/lidless exists and is not a link this installer made; move it away and re-run"
  fi
  if [ ! -f "$data/.installer" ] && [ -n "$(ls -A "$data" 2>/dev/null)" ]; then
    die "$data exists and this installer did not make it; move it away and re-run"
  fi
  local tmp stage="$data/.new.$$"
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/lidless-install.XXXXXX")"
  # shellcheck disable=SC2064
  trap "rm -rf '$tmp' '$stage'" EXIT

  local tarball
  if [ -n "${LIDLESS_TARBALL:-}" ]; then
    [ -f "$LIDLESS_TARBALL" ] || die "LIDLESS_TARBALL=$LIDLESS_TARBALL is not a file"
    tarball="$LIDLESS_TARBALL"
  else
    command -v curl >/dev/null 2>&1 || die "curl is required to download lidless"
    [ -n "$ref" ] || ref="$(latest_tag "$api_base")"
    say "downloading $OWNER/$REPO $ref"
    tarball="$tmp/src.tar.gz"
    curl -fsSL -o "$tarball" "$url_base/$ref.tar.gz" || die "could not download $url_base/$ref.tar.gz"
  fi

  mkdir -p "$tmp/x"
  tar -xzf "$tarball" -C "$tmp/x" --strip-components=1 || die "could not unpack $tarball"
  if [ ! -x "$tmp/x/bin/lidless" ] || [ ! -d "$tmp/x/src/lidless" ]; then
    die "$tarball does not look like a lidless release"
  fi

  local version="$ref"
  if [ -z "$version" ]; then
    version="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$tmp/x/src/lidless/__init__.py" 2>/dev/null | head -n 1)"
    [ -n "$version" ] || version=local
  fi
  version="$(printf '%s' "$version" | tr '/ ' '--')"
  case "$version" in current|.*|-*) die "cannot install a version called $version" ;; esac

  local made_bin=0
  if [ ! -d "$bin" ]; then made_bin=1; fi
  mkdir -p "$data" "$bin"
  if [ ! -f "$data/.installer" ]; then
    : >"$data/.installer"
    if [ "$made_bin" = 1 ]; then echo "created-bin-dir" >>"$data/.installer"; fi
  fi

  # Staged next to the live version, so that putting it in place is only renames: a run that fails
  # or is interrupted leaves the version that worked.
  mv "$tmp/x" "$stage" || die "could not write to $data"
  local old="$data/.old.$$"
  trap '' INT TERM HUP
  if [ -d "$data/$version" ]; then mv "$data/$version" "$old"; fi
  if ! mv "$stage" "$data/$version"; then
    if [ -d "$old" ]; then mv "$old" "$data/$version"; fi
    die "could not write to $data"
  fi
  ln -sfn "$version" "$data/current"
  grep -qx "version $version" "$data/.installer" || echo "version $version" >>"$data/.installer"
  trap - INT TERM HUP
  say "installed $data/$version"
  say "linked    $data/current -> $version"

  # the new one is live: drop what earlier runs installed
  drop_versions "$data" "$version"
  link "$data/current/bin/lidless" "$bin/lidless"

  case ":$PATH:" in
    *":$bin:"*) ;;
    *) warn "$bin is not on your PATH; add it to your shell profile:  export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
  esac
  command -v git >/dev/null 2>&1 || warn "git not found: lidless reads repos through it"
  command -v gh >/dev/null 2>&1 || say "optional: with gh (https://cli.github.com) it also shows pull requests, checks and merged branches"
  say "done. Check the setup with:  lidless doctor"
}

usage() {
  cat <<'USAGE'
usage: install.sh [--ref REF] [--uninstall]

  --ref REF     install a branch or tag (default: the latest release tag)
  --uninstall   remove everything this installer wrote; your settings stay

Installs under ~/.local/share/lidless and links lidless into ~/.local/bin.
USAGE
}

say() { printf 'lidless: %s\n' "$*"; }
warn() { printf 'lidless: warning: %s\n' "$*" >&2; }
die() { printf 'lidless: %s\n' "$*" >&2; exit 1; }

check_prereqs() {
  command -v tar >/dev/null 2>&1 || die "tar is required"
  if [ "$(uname -s)" = Darwin ] && ! xcode-select -p >/dev/null 2>&1; then
    # without the command line tools /usr/bin/python3 is a stub that opens an installer dialog
    case "$(command -v python3 2>/dev/null || true)" in
      ""|/usr/bin/python3) die "python3 needs the command line tools: run  xcode-select --install  and re-run this" ;;
    esac
  fi
  command -v python3 >/dev/null 2>&1 || die "python3 3.9 or newer is required (not found)"
  python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' \
    || die "python3 is $(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])') but 3.9 or newer is required"
}

latest_tag() {
  local api="$1" body tag
  body="$(curl -fsSL "$api/releases/latest" 2>/dev/null || true)"
  tag="$(printf '%s' "$body" | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p' | head -n 1)"
  if [ -z "$tag" ]; then
    body="$(curl -fsSL "$api/tags?per_page=1" 2>/dev/null || true)"
    tag="$(printf '%s' "$body" | sed -n 's/.*"name": *"\([^"]*\)".*/\1/p' | head -n 1)"
  fi
  [ -n "$tag" ] || die "no release found; pass --ref main (or another branch or tag)"
  printf '%s\n' "$tag"
}

# ours DATA LINK: is it a link that this installer made
ours() {
  [ -L "$2" ] || return 1
  case "$(readlink "$2")" in
    "$1/current/bin/lidless"|*/share/lidless/current/bin/lidless) return 0 ;;
  esac
  return 1
}

link() {
  ln -sfn "$1" "$2"
  say "linked    $2 -> $1"
}

# drop_versions DATA KEEP: remove the versions this installer recorded, except KEEP
drop_versions() {
  local data="$1" keep="$2" v
  while read -r _ v; do
    if [ -n "$v" ] && [ "$v" != "$keep" ]; then rm -rf "${data:?}/${v:?}"; fi
  done <<VERSIONS
$(grep '^version ' "$data/.installer" || true)
VERSIONS
  rm -rf "${data:?}"/.new.* "${data:?}"/.old.*
  { grep -v '^version ' "$data/.installer" || true; if [ -n "$keep" ]; then echo "version $keep"; fi; } >"$data/.installer.new"
  mv "$data/.installer.new" "$data/.installer"
}

do_uninstall() {
  local data="$1" bin="$2" at="$2/lidless" found=0
  if ours "$data" "$at"; then rm -f "$at"; say "removed   $at"; found=1; fi
  if [ -f "$data/.installer" ]; then
    local made_bin=0 real
    real="$(cd "$data" && pwd -P)"
    if grep -q '^created-bin-dir$' "$data/.installer"; then made_bin=1; fi
    drop_versions "$data" ""
    rm -f "$data/current" "$data/.installer"
    if rmdir "$data" 2>/dev/null; then say "removed   $data"; else warn "left $data: it holds files this installer did not write"; fi
    found=1
    # macOS's python keeps bytecode under ~/Library/Caches, mirroring the source path
    if [ -d "$HOME/Library/Caches/com.apple.python$real" ]; then
      rm -rf "${HOME:?}/Library/Caches/com.apple.python${real:?}"
      say "removed   $HOME/Library/Caches/com.apple.python$real"
    fi
    if [ "$made_bin" = 1 ] && rmdir "$bin" 2>/dev/null; then say "removed   $bin (it was empty)"; fi
  elif [ -d "$data" ]; then
    warn "left $data: this installer did not make it"
  fi
  [ "$found" = 1 ] || say "nothing to remove"
  local conf="${XDG_CONFIG_HOME:-$HOME/.config}/lidless" cache="${XDG_CACHE_HOME:-$HOME/.cache}/lidless"
  if [ -f "$cache/github.json" ]; then
    rm -f "$cache/github.json"
    rmdir "$cache" 2>/dev/null || true
    say "removed   $cache/github.json"
  fi
  if [ -d "$conf" ]; then say "kept your settings in $conf"; fi
}

main "$@"
