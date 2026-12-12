#!/usr/bin/env bash
# Installed by plane-toolchain scripts/install_project.py; revert it with the same script.
# Usage: .plane/plane.sh mcp|cli|session|status|prompt|enable|disable|doctor|skills
set +x
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$here/.." && pwd)"
# Exported PLANE_TOOLCHAIN wins; otherwise read the literal line from ignored config/local.env
# (or, until it is moved, .plane/local.env, read first so config/local.env overrides it).
toolchain="${PLANE_TOOLCHAIN:-}"
# The toolchain checkout runs this template in place as its own launcher. That checkout is then
# both the project and the toolchain. An installed copy always lives in .plane/, never here.
inplace=""
if [[ "$here" == */templates/project && -f "$here/../../src/plane_toolchain/session.py" ]]; then
  root="$(cd "$here/../.." && pwd)"
  toolchain="${toolchain:-$root}"
  inplace=1
fi
# A value read from a file the repository controls could run the repository's own code with
# the API key. Only a regular local.env that git does not track may name the toolchain.
# Only git exit status 1 means the file is not tracked. Any other failure (a missing git, or
# status 128 for "dubious ownership" or a damaged repository) counts as tracked, so the file is
# ignored. Outside a git checkout nothing can be committed, so the file is untracked there.
untracked() {
  [[ -f "$2" && ! -L "$2" ]] || return 1
  local status=0 dir
  git -C "$1" ls-files --error-unmatch -- "$2" >/dev/null 2>&1 || status=$?
  [[ "$status" -eq 1 ]] && return 0
  [[ "$status" -eq 0 ]] && return 1
  dir="$(cd -P "$(dirname "$2")" && pwd)"
  while :; do
    [[ -e "$dir/.git" ]] && return 1
    [[ "$dir" == / ]] && return 0
    dir="$(dirname "$dir")"
  done
}
export PLANE_CONFIG_ROOT="$root"
# In a linked worktree the main checkout's file is read first (in place, never copied);
# the worktree's own file overrides it. Symlinks and a non-".git" common dir get no fallback.
files=()
main=""
if dirs="$(git -C "$root" rev-parse --absolute-git-dir --path-format=absolute --git-common-dir 2>/dev/null)"; then
  gitdir="${dirs%%$'\n'*}"
  common="${dirs#*$'\n'}"
  [[ "$gitdir" != "$common" && "$(basename "$common")" == .git ]] && main="$(dirname "$common")"
fi
for rel in .plane/local.env config/local.env; do
  shared="$main/$rel"
  if [[ -n "$main" ]] && untracked "$main" "$shared"; then
    real="$(cd -P "$(dirname "$shared")" && pwd)"
    [[ "$real" == "$(cd -P "$main" && pwd)/$(dirname "$rel")" ]] && files+=("$shared")
  fi
  untracked "$root" "$root/$rel" && files+=("$root/$rel")
done
# A relative PLANE_TOOLCHAIN is relative to the checkout whose local.env holds it (both files
# sit two levels down), so a linked worktree resolves the main checkout's value from main.
base="$root"
source_file=""
if [[ -z "$toolchain" ]]; then
  for file in ${files[@]+"${files[@]}"}; do
    while IFS= read -r line || [[ -n "$line" ]]; do
      # An indented line and a leading "export " are accepted, as in the session reader.
      line="${line#"${line%%[![:space:]]*}"}"
      if [[ "$line" == export[[:space:]]* ]]; then
        line="${line#export}"
        line="${line#"${line%%[![:space:]]*}"}"
      fi
      if [[ "$line" == PLANE_TOOLCHAIN=* ]]; then
        toolchain="${line#PLANE_TOOLCHAIN=}"
        source_file="$file"
      fi
    done <"$file"
  done
fi
[[ -n "$source_file" ]] && base="$(cd "$(dirname "$source_file")/.." && pwd)"
# Same normalising as the session reader: drop a trailing " # comment", trim spaces, then one pair of quotes.
toolchain="${toolchain%% #*}"
toolchain="${toolchain#"${toolchain%%[![:space:]]*}"}"
toolchain="${toolchain%"${toolchain##*[![:space:]]}"}"
case "$toolchain" in
\"*\") toolchain="${toolchain#\"}" toolchain="${toolchain%\"}" ;;
\'*\') toolchain="${toolchain#\'}" toolchain="${toolchain%\'}" ;;
esac
[[ -n "$toolchain" && "$toolchain" != /* ]] && toolchain="$base/$toolchain"
# Without PLANE_TOOLCHAIN, the usual user-level deployment locations are searched in order.
data="${XDG_DATA_HOME:-$HOME/.local/share}"
# Succeeds when dotted version $1 is greater than $2 (non-digits in a part are ignored).
newer() {
  local a="$1" b="$2" x y
  while [[ -n "$a" || -n "$b" ]]; do
    x="${a%%.*}" y="${b%%.*}"
    if [[ "$a" == *.* ]]; then a="${a#*.}"; else a=""; fi
    if [[ "$b" == *.* ]]; then b="${b#*.}"; else b=""; fi
    x="${x//[!0-9]/}" y="${y//[!0-9]/}"
    if ((10#${x:-0} != 10#${y:-0})); then
      ((10#${x:-0} > 10#${y:-0}))
      return
    fi
  done
  return 1
}
# The newest extracted release archive, plane-mcp-<platform>-v<version>, in the data directory.
# Versions are compared within one platform only: the first of cloud, selfhosted and stdio that
# has an extracted release supplies the answer, so one platform's release never shadows another's.
newest_release() {
  local flavour dir best="" version=""
  for flavour in cloud selfhosted stdio; do
    for dir in "$data"/plane-mcp-"$flavour"-v*; do
      [[ -f "$dir/src/plane_toolchain/session.py" ]] || continue
      if [[ -z "$best" ]] || newer "${dir##*-v}" "$version"; then
        best="$dir"
        version="${dir##*-v}"
      fi
    done
    [[ -n "$best" ]] && break
  done
  printf '%s' "$best"
}
locations=("$data/plane-toolchain" "$(newest_release)" "$HOME/Projects/plane-toolchain" "$HOME/src/plane-toolchain")
if [[ -z "$toolchain" ]]; then
  for candidate in "${locations[@]}"; do
    if [[ -n "$candidate" && -f "$candidate/src/plane_toolchain/session.py" ]]; then
      toolchain="$candidate"
      break
    fi
  done
fi
missing="plane-toolchain not found; set PLANE_TOOLCHAIN in config/local.env, or deploy it at $data/plane-toolchain, $data/plane-mcp-*-v<version>, $HOME/Projects/plane-toolchain or $HOME/src/plane-toolchain"
# The toolchain is deployed outside every project. One that resolves inside this project or its
# main checkout is refused, except the toolchain checkout running its own launcher in place.
if [[ -n "$toolchain" && -z "$inplace" ]] && real="$(cd -P "$toolchain" 2>/dev/null && pwd)"; then
  for owner in "$root" ${main:+"$main"}; do
    owner="$(cd -P "$owner" && pwd)"
    if [[ "$real" == "$owner" || "$real" == "$owner"/* ]]; then
      missing="refusing PLANE_TOOLCHAIN inside the project ($real); deploy plane-toolchain outside it"
      toolchain=""
    fi
  done
fi
session="${toolchain:-/nonexistent}/src/plane_toolchain/session.py"
# Finds PLANE_API_KEY. The environment wins. Otherwise sops decrypts the first candidate file
# that holds it: the project's, the main checkout's (in a linked worktree), then the user-level
# one shared across projects. The key stays in a shell variable; it is never printed, written
# to disk or passed as an argument.
cfg="${XDG_CONFIG_HOME:-$HOME/.config}"
candidates=("$root/config/plane.enc.env" "$root/.plane/plane.enc.env")
[[ -n "$main" ]] && candidates+=("$main/config/plane.enc.env" "$main/.plane/plane.enc.env")
candidates+=("$cfg/plane-toolchain/plane.enc.env")
find_key() {
  [[ -n "${PLANE_API_KEY:-}" ]] && return 0
  tried=()
  local file out line age agefile="${SOPS_AGE_KEY_FILE:-}"
  # The default age key file is given to sops alone, never exported to the toolchain.
  if [[ -z "${SOPS_AGE_KEY:-}" && -z "$agefile" ]]; then
    for age in "$cfg/sops/age/keys.txt" "$HOME/Library/Application Support/sops/age/keys.txt"; do
      if [[ -f "$age" ]]; then
        agefile="$age"
        break
      fi
    done
  fi
  command -v sops >/dev/null 2>&1 || return 1
  for file in "${candidates[@]}"; do
    [[ -f "$file" ]] || continue
    tried+=("$file")
    if [[ -n "$agefile" ]]; then
      out="$(SOPS_AGE_KEY_FILE="$agefile" sops decrypt --input-type dotenv --output-type dotenv "$file" 2>/dev/null)" || continue
    else
      out="$(sops decrypt --input-type dotenv --output-type dotenv "$file" 2>/dev/null)" || continue
    fi
    while IFS= read -r line; do
      if [[ "$line" == PLANE_API_KEY=?* ]]; then
        PLANE_API_KEY="${line#PLANE_API_KEY=}"
        export PLANE_API_KEY
        return 0
      fi
    done < <(printf '%s\n' "$out")
  done
  return 1
}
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
  if [[ "$state" != disabled ]] && ! find_key; then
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
