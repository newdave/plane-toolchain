# shellcheck shell=bash
# Sourced by mise ([env] _.source) and scripts/plane-mcp.sh; not executable on its own.
# sops looks for the age key in its own config directory, which on macOS is
# ~/Library/Application Support/sops/age. Use ~/.config/sops/age/keys.txt on macOS and Linux
# alike when it exists and SOPS_AGE_KEY_FILE is unset. Never export an empty value: sops then
# reports a failed open of SOPS_AGE_KEY_FILE.
if [[ -z "${SOPS_AGE_KEY_FILE:-}" && -f "$HOME/.config/sops/age/keys.txt" ]]; then
  export SOPS_AGE_KEY_FILE="$HOME/.config/sops/age/keys.txt"
fi
