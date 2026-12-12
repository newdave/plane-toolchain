#!/usr/bin/env bash
# Installed by plane-toolchain scripts/install_project.py; revert it with the same script.
# Usage: .plane/plane.sh mcp|cli|session|status|prompt|enable|disable|doctor|skills
# shellcheck disable=SC2034,SC2154  # the helpers set the variables this file reads
# This file only dispatches. It prepares the environment, then starts Python: the facade, the
# CLI, the session reader or the installer. Toolchain discovery and the API-key lookup live in
# the helpers in lib/, which sit beside this file and are installed with it.
set +x
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$here/.." && pwd)"
# The helpers are found from this file's own location, never from the current directory. A
# missing one stops the launcher, so it never continues half configured.
for helper in localenv release toolchain key; do
  if [[ ! -f "$here/lib/$helper.sh" ]]; then
    echo "$here/lib/$helper.sh is missing; run the installer's update command to restore it (see docs/project-install.md)." >&2
    exit 1
  fi
  # shellcheck source=/dev/null
  . "$here/lib/$helper.sh"
done
# Exported PLANE_TOOLCHAIN wins; otherwise the literal line from ignored config/local.env (or,
# until it is moved, .plane/local.env, read first so config/local.env overrides it).
toolchain="${PLANE_TOOLCHAIN:-}"
# The toolchain checkout runs this template in place as its own launcher. That checkout is then
# both the project and the toolchain. An installed copy always lives in .plane/, never here.
inplace=""
if [[ "$here" == */templates/project && -f "$here/../../src/plane_toolchain/session.py" ]]; then
  root="$(cd "$here/../.." && pwd)"
  toolchain="${toolchain:-$root}"
  inplace=1
fi
export PLANE_CONFIG_ROOT="$root"
plane_find_local_env
plane_read_toolchain
plane_find_toolchain
# The session reader, the installer and the release scripts run under the python3 on the path.
# The installer reads TOML with tomllib, which needs Python 3.11, so an older or missing
# interpreter gets one plain line instead of a traceback.
pyneed="plane-toolchain needs Python 3.11 or newer as python3 on the path"
pyok() {
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1
}
# Starts a toolchain module with the key in the child's environment. A disabled switch needs no
# key: the facade and the CLI report it themselves. The age key variables, which unlock the
# encrypted key file, are only for sops and are removed before the toolchain starts.
run_toolchain() {
  local module="$1"
  shift
  local state
  pyok || {
    echo "$pyneed" >&2
    exit 1
  }
  state="$(python3 "$session" status)" || {
    echo "Plane status check failed; run .plane/plane.sh status to see the error." >&2
    exit 1
  }
  if [[ "$state" != disabled ]] && ! plane_find_key; then
    {
      echo "PLANE_API_KEY not found. Set it in the environment, or keep it in a sops-encrypted file with sops on the path and an age key (SOPS_AGE_KEY, SOPS_AGE_KEY_FILE or the default sops age keys file)."
      echo "Candidate files: ${candidates[*]}"
      echo "Existing files tried: ${tried[*]:-none}"
    } >&2
    exit 1
  fi
  cd "$toolchain"
  exec env -u VIRTUAL_ENV -u SOPS_AGE_KEY -u SOPS_AGE_KEY_FILE uv run --locked python -m "plane_toolchain.$module" "$@"
}
case "${1:-}" in
session)
  # Startup hooks report problems but never block the client.
  if [[ -f "$session" ]]; then
    pyok || {
      printf '{"systemMessage": "Plane: invalid (%s)."}\n' "$pyneed"
      exit 0
    }
    exec python3 "$session"
  fi
  printf '{"systemMessage": "Plane: invalid (%s)."}\n' "$missing"
  ;;
status)
  [[ -f "$session" ]] || {
    echo invalid
    exit 1
  }
  pyok || {
    echo "$pyneed" >&2
    exit 1
  }
  exec python3 "$session" status
  ;;
mcp | cli)
  [[ -f "$session" ]] || {
    echo "$missing" >&2
    exit 1
  }
  mode="$1"
  shift
  if [[ "$mode" == mcp ]]; then
    # The facade reads the project only from its environment, so export the local.env value
    # here. An exported value wins; an empty one does not hide the file value.
    pyok || {
      echo "$pyneed" >&2
      exit 1
    }
    project="$(env -u PLANE_PROJECT python3 "$session" project)" || {
      echo "Plane project lookup failed; check config/local.env." >&2
      exit 1
    }
    [[ -n "${PLANE_PROJECT:-}" ]] || PLANE_PROJECT="$project"
    if [[ -n "$PLANE_PROJECT" ]]; then
      export PLANE_PROJECT
    fi
    run_toolchain facade
  fi
  run_toolchain cli "$@"
  ;;
prompt)
  # Prints zsh code for `eval "$(.plane/plane.sh prompt)"` in a project shell hook. Words are
  # single-quoted (a ' becomes '\''), which zsh reads literally even with extendedglob set.
  # The pattern and replacement sit in variables because macOS bash 3.2 keeps the backslashes
  # of an inline "${word//\'/...}" replacement, which corrupts the quoting.
  [[ -f "$toolchain/scripts/plane-prompt.zsh" ]] || {
    echo "$missing" >&2
    exit 1
  }
  q="'"
  repl="'\\''"
  printf 'source'
  for word in "$toolchain/scripts/plane-prompt.zsh" "$root" "$toolchain"; do
    printf " '%s'" "${word//$q/$repl}"
  done
  printf '\n'
  ;;
enable | disable)
  [[ -f "$session" ]] || {
    echo "$missing" >&2
    exit 1
  }
  cd "$toolchain"
  exec env -u VIRTUAL_ENV uv run --locked python -m plane_toolchain.config "$1"
  ;;
doctor | skills)
  # The installer owns the receipt, so it diagnoses the installation and manages its skill.
  installer="$toolchain/scripts/install_project.py"
  [[ -f "$installer" ]] || {
    echo "$missing" >&2
    exit 1
  }
  pyok || {
    echo "$pyneed" >&2
    exit 1
  }
  case "$#:$*" in
  "1:doctor") exec python3 "$installer" doctor "$root" ;;
  "2:doctor --fix") exec python3 "$installer" doctor "$root" --fix ;;
  "2:skills install" | "2:skills uninstall" | "2:skills update")
    exec python3 "$installer" "skills-$2" "$root"
    ;;
  "3:skills install --force")
    exec python3 "$installer" skills-install "$root" --force
    ;;
  esac
  echo "Usage: .plane/plane.sh doctor [--fix] | skills install [--force]|uninstall|update" >&2
  exit 2
  ;;
*)
  echo "Usage: .plane/plane.sh mcp|cli|session|status|prompt|enable|disable|doctor|skills" >&2
  exit 2
  ;;
esac
