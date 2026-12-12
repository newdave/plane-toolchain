# shellcheck shell=bash disable=SC2034,SC2154
# Installed by plane-toolchain scripts/install_project.py as .plane/lib/key.sh.
# Sourced by plane.sh; never run directly. Purpose: find PLANE_API_KEY. The environment wins.
# Otherwise sops decrypts the first candidate file that holds it: the project's, the main
# checkout's (in a linked worktree), then the user-level one shared across projects. The key
# stays in a shell variable; it is never printed, written to disk or passed as an argument.
#
# Inputs: root, main. Sets: candidates and tried (file lists for the failure message), and an
# exported PLANE_API_KEY when sops supplied it.

plane_find_key() {
  [[ -n "${PLANE_API_KEY:-}" ]] && return 0
  local cfg="${XDG_CONFIG_HOME:-$HOME/.config}"
  candidates=("$root/config/plane.enc.env" "$root/.plane/plane.enc.env")
  if [[ -n "$main" ]]; then
    candidates+=("$main/config/plane.enc.env" "$main/.plane/plane.enc.env")
  fi
  candidates+=("$cfg/plane-toolchain/plane.enc.env")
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
