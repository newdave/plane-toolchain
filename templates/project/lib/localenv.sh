# shellcheck shell=bash disable=SC2034,SC2154
# Installed by plane-toolchain scripts/install_project.py as .plane/lib/localenv.sh.
# Sourced by plane.sh; never run directly. Purpose: find the ignored local.env files that belong
# to this project and read the PLANE_TOOLCHAIN line from them. The files are parsed line by
# line, never sourced, because their content is not trusted to run code with the API key.
#
# Inputs: root (the project), toolchain (an exported PLANE_TOOLCHAIN, possibly empty).
# Sets: main (the main checkout of a linked worktree, else empty), files (local.env files in
# reading order), toolchain (normalised, made absolute), base (the checkout that names it).

# Succeeds when $2 is a regular file, not a symlink, that git (run in checkout $1) does not
# track. Its directory (config or .plane) must not be a symlink either: git would not track the
# file behind a committed link, so the repository could choose where the file is read from. A
# value read from a file the repository controls could run the repository's own code with the API
# key, so only such a file may name the toolchain.
# Only git exit status 1 means the file is not tracked. Any other failure (a missing git, or
# status 128 for "dubious ownership" or a damaged repository) counts as tracked, so the file is
# ignored. Outside a git checkout nothing can be committed, so the file is untracked there.
plane_untracked() {
  [[ -f "$2" && ! -L "$2" && ! -L "$(dirname "$2")" ]] || return 1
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

# Sets main and files. In a linked worktree the main checkout's file is read first (in place,
# never copied); the worktree's own file overrides it. Symlinks and a non-".git" common dir get
# no fallback.
plane_find_local_env() {
  local dirs gitdir common rel
  files=()
  main=""
  if dirs="$(git -C "$root" rev-parse --absolute-git-dir --path-format=absolute --git-common-dir 2>/dev/null)"; then
    gitdir="${dirs%%$'\n'*}"
    common="${dirs#*$'\n'}"
    if [[ "$gitdir" != "$common" && "$(basename "$common")" == .git ]]; then
      main="$(dirname "$common")"
    fi
  fi
  for rel in .plane/local.env config/local.env; do
    if [[ -n "$main" ]] && plane_untracked "$main" "$main/$rel"; then
      files+=("$main/$rel")
    fi
    if plane_untracked "$root" "$root/$rel"; then
      files+=("$root/$rel")
    fi
  done
  return 0
}

# Sets value to the raw value $1, normalised as the session reader does it: drop a trailing
# " # comment", trim spaces, then strip one pair of quotes. Fails when a quote is unpaired.
plane_normalise() {
  value="${1%% #*}"
  value="${value#"${value%%[![:space:]]*}"}"
  value="${value%"${value##*[![:space:]]}"}"
  case "$value" in
  \"*\") value="${value#\"}" value="${value%\"}" ;;
  \'*\') value="${value#\'}" value="${value%\'}" ;;
  \"* | \'*) return 1 ;;
  esac
}

# Sets toolchain from the last valid PLANE_TOOLCHAIN line of the files when none is exported, then
# normalises it. A relative value is relative to the checkout whose local.env holds it (both
# files sit two levels down), so a linked worktree resolves the main checkout's value from main.
plane_read_toolchain() {
  local file line value source_file=""
  base="$root"
  if [[ -n "$toolchain" ]]; then
    plane_normalise "$toolchain" || true
    toolchain="$value"
  else
    for file in ${files[@]+"${files[@]}"}; do
      while IFS= read -r line || [[ -n "$line" ]]; do
        # An indented line and a leading "export " are accepted, as in the session reader.
        line="${line#"${line%%[![:space:]]*}"}"
        if [[ "$line" == export[[:space:]]* ]]; then
          line="${line#export}"
          line="${line#"${line%%[![:space:]]*}"}"
        fi
        if [[ "$line" == PLANE_TOOLCHAIN=* ]] && plane_normalise "${line#PLANE_TOOLCHAIN=}"; then
          toolchain="$value"
          source_file="$file"
        fi
      done <"$file"
    done
  fi
  if [[ -n "$source_file" ]]; then
    base="$(cd "$(dirname "$source_file")/.." && pwd)"
  fi
  if [[ -n "$toolchain" && "$toolchain" != /* ]]; then
    toolchain="$base/$toolchain"
  fi
  return 0
}
