# shellcheck shell=bash disable=SC2034,SC2154
# Installed by plane-toolchain scripts/install_project.py as .plane/lib/toolchain.sh.
# Sourced by plane.sh after localenv.sh and release.sh; never run directly. Purpose: decide
# which plane-toolchain checkout the launcher runs, and refuse one inside the project.
#
# Inputs: root, main, inplace, toolchain (already normalised by plane_read_toolchain).
# Sets: data (the user data directory), missing (the message for when nothing is found),
# toolchain (possibly cleared by the refusal) and session (path of its session.py).

plane_find_toolchain() {
  local candidate owner real
  data="${XDG_DATA_HOME:-$HOME/.local/share}"
  # Without PLANE_TOOLCHAIN, the usual user-level deployment locations are searched in order.
  local locations=("$data/plane-toolchain" "$(plane_newest_release "$data")" "$HOME/Projects/plane-toolchain" "$HOME/src/plane-toolchain")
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
}
