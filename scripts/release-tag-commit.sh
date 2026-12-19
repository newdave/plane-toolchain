#!/usr/bin/env bash
# Print the commit that a tag names: release-tag-commit.sh OWNER/REPO TAG
# release.yml calls this before and after it publishes, so both checks read a tag the same way.
set -euo pipefail
[ "$#" -eq 2 ] || { echo "usage: release-tag-commit.sh OWNER/REPO TAG" >&2; exit 64; }
repo=$1 tag=$2
ref=$(gh api "repos/$repo/git/ref/tags/$tag" --jq '[.object.type, .object.sha] | @tsv') ||
    { echo "::error::tag $tag does not exist or could not be read" >&2; exit 1; }
read -r type sha <<< "$ref"
# An annotated tag is an object that wraps the commit, or wraps another tag, so follow it.
for _ in 1 2 3 4 5; do
    [ "$type" = tag ] || break
    ref=$(gh api "repos/$repo/git/tags/$sha" --jq '[.object.type, .object.sha] | @tsv') ||
        { echo "::error::annotated tag $tag could not be read" >&2; exit 1; }
    read -r type sha <<< "$ref"
done
[ "$type" = commit ] || { echo "::error::tag $tag does not name a commit" >&2; exit 1; }
echo "$sha"
