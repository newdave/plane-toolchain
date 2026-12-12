# shellcheck shell=bash disable=SC2034,SC2154
# Installed by plane-toolchain scripts/install_project.py as .plane/lib/release.sh.
# Sourced by plane.sh; never run directly. Purpose: choose the newest extracted release archive.

# Succeeds when dotted version $1 is greater than $2 (non-digits in a part are ignored).
plane_newer() {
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

# Prints the newest extracted release archive, plane-mcp-<platform>-v<version>, in data
# directory $1, or nothing. Versions are compared within one platform only: the first of cloud,
# selfhosted and stdio that has an extracted release supplies the answer, so one platform's
# release never shadows another's.
plane_newest_release() {
  local flavour dir best="" version=""
  for flavour in cloud selfhosted stdio; do
    for dir in "$1"/plane-mcp-"$flavour"-v*; do
      [[ -f "$dir/src/plane_toolchain/session.py" ]] || continue
      if [[ -z "$best" ]] || plane_newer "${dir##*-v}" "$version"; then
        best="$dir"
        version="${dir##*-v}"
      fi
    done
    [[ -n "$best" ]] && break
  done
  printf '%s' "$best"
}
