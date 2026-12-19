#!/usr/bin/env bash
# Run from the checked-out release revision. git archive reads committed blobs only.
set -euo pipefail

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1; then
  echo "build-release-archives.sh needs Python 3.11 or newer as python3 on the path." >&2
  exit 1
fi

output=${1:?usage: build-release-archives.sh OUTPUT_DIRECTORY}
revision=$(git rev-parse HEAD)
version=$(git show "$revision:pyproject.toml" | python3 -c 'import sys, tomllib; print(tomllib.loads(sys.stdin.read())["project"]["version"])')
[[ "$version" =~ ^[0-9]+([.][0-9A-Za-z]+)*([-+][0-9A-Za-z.-]+)?$ ]]
git cat-file -e "$revision:src/plane_toolchain/facade.py"
mkdir -p "$output"
staging=$(mktemp -d "$output/.mcp-archives.XXXXXX")
trap 'rm -rf -- "$staging"' EXIT

# The file set lives in scripts/release-files.txt, which the installer also reads to deploy the
# same files into the user data directory. A glob path becomes a git glob pathspec.
git cat-file -e "$revision:scripts/release-files.txt"
runtime=()
installer=()
while read -r kind path; do
  case "$kind" in '' | '#'*) continue ;; esac
  [[ "$path" == *'*'* ]] && path=":(glob)$path"
  case "$kind" in
    runtime) runtime+=("$path") ;;
    installer) installer+=("$path") ;;
    *)
      echo "scripts/release-files.txt: unknown set '$kind'" >&2
      exit 1
      ;;
  esac
done < <(git show "$revision:scripts/release-files.txt")

for platform in cloud selfhosted; do
  name="plane-mcp-$platform-v$version"
  install=$(cat <<INSTALL
# Installing the $platform integration

Extract the archive into a permanent directory. From that directory run:

    sh apply.sh /path/to/project

To bring an earlier install of this integration up to date in place, run:

    sh update.sh /path/to/project

Use Python 3.12 or newer and install uv for the local switch commands. The installed
session hook refers back to this directory. See docs/project-install.md for setup,
authentication and revert instructions.
INSTALL
)
  if [[ "$platform" == selfhosted ]]; then
    install+=$'\n\nBefore apply, configure matching owner-managed HTTPS MCP entries for Claude and Codex as described in docs/project-install.md.'
  fi
  # Keep relative target paths relative to the caller, not the extracted bundle.
  apply=$(cat <<APPLY
#!/bin/sh
set -eu
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1; then
  echo "apply.sh needs Python 3.11 or newer as python3 on the path." >&2
  exit 1
fi
exec python3 "\$(dirname "\$0")/scripts/install_project.py" apply "\$@" --platform $platform
APPLY
)
  update=$(cat <<UPDATE
#!/bin/sh
set -eu
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1; then
  echo "update.sh needs Python 3.11 or newer as python3 on the path." >&2
  exit 1
fi
exec python3 "\$(dirname "\$0")/scripts/install_project.py" update "\$@"
UPDATE
)
  git archive --format=zip --prefix="$name/" --add-virtual-file="$name/INSTALL.md:$install" \
    --add-virtual-file="$name/apply.sh:$apply" --add-virtual-file="$name/update.sh:$update" \
    -o "$staging/$name.zip" "$revision" "${runtime[@]}" "${installer[@]}"
done

name="plane-mcp-stdio-v$version"
install=$(cat <<'INSTALL'
# Running the local stdio MCP facade

Install mise, review mise.toml, then run these commands from the extracted directory:

    mise trust
    mise install
    mise run setup

Open Claude or Codex in that directory to use its project registration. To start the
same server directly:

    mise exec -- bash templates/project/plane.sh mcp

Set the checkout switch, workspace and hosted API-key endpoint as described in
docs/configuration.md. The launcher takes PLANE_API_KEY from the environment, or
decrypts it with sops from config/plane.enc.env.
See docs/facade.md for the verb reference and hosted contract check.
INSTALL
)
# The repository's own registrations and mise.toml also serve contributors, so this archive gets
# reduced copies of them.
reduced=()
for file in mise.toml .mcp.json .codex/config.toml; do
  content=$(git show "$revision:$file" | python3 scripts/stdio_archive_files.py "$file")
  reduced+=("--add-virtual-file=$name/$file:$content"$'\n')
done
git archive --format=zip --prefix="$name/" --add-virtual-file="$name/INSTALL.md:$install" \
  "${reduced[@]}" -o "$staging/$name.zip" "$revision" "${runtime[@]}" ':(exclude)mise.toml' \
  templates/project/plane.sh templates/project/lib

# Secrets must never ship: refuse any archive that lists an env or key file.
for archive in "$staging/"*.zip; do
  python3 -c 'import re, sys, zipfile
bad = [n for n in zipfile.ZipFile(sys.argv[1]).namelist() if re.search(r"(^|/)(local\.env|\.env|enable-backup\.json|[^/]*\.enc\.env)$", n)]
print(*bad, sep="\n")
sys.exit(1 if bad else 0)' "$archive" || {
    echo "$archive lists a secret-bearing path" >&2
    exit 1
  }
done
mv "$staging/"*.zip "$output/"
