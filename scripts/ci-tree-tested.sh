#!/bin/sh
# Decide whether a push to main can skip the test jobs. The commit's tree must
# equal the tree of a merged PR's head commit whose pull_request run of
# $WORKFLOW succeeded, and that head must contain main's previous commit, so
# a stale PR base is never trusted. GitHub API only (no fetch, no stored
# credentials). Anything uncertain prints tested=false and the tests run.
#
# Needs GH_TOKEN, GITHUB_REPOSITORY, GITHUB_SHA, EVENT and WORKFLOW (the
# workflow file path, e.g. .github/workflows/ci.yml); writes tested=... to
# GITHUB_OUTPUT.
set -eu

emit() {
  echo "tested=$1" >>"${GITHUB_OUTPUT:-/dev/stdout}"
  echo "Tree already tested: $1 ($2)"
  exit 0
}

[ "${EVENT:-}" = push ] || emit false "not a push"

repo="repos/$GITHUB_REPOSITORY"
tree=$(gh api "$repo/commits/$GITHUB_SHA" --jq '.commit.tree.sha' 2>/dev/null) || emit false "no tree"
parent=$(gh api "$repo/commits/$GITHUB_SHA" --jq '.parents[0].sha' 2>/dev/null) || emit false "no parent"
heads=$(gh api "$repo/commits/$GITHUB_SHA/pulls" \
  --jq '.[] | select(.merged_at != null) | .head.sha' 2>/dev/null) || emit false "PR lookup failed"
[ -n "$heads" ] || emit false "no merged PR for this commit"

for head in $heads; do
  [ "$(gh api "$repo/commits/$head" --jq '.commit.tree.sha' 2>/dev/null)" = "$tree" ] || continue
  # identical or ahead: the head contains main's previous commit.
  case "$(gh api "$repo/compare/$parent...$head" --jq '.status' 2>/dev/null)" in
    identical | ahead) ;;
    *) continue ;;
  esac
  latest=$(gh api "$repo/actions/runs?head_sha=$head&event=pull_request&per_page=50" \
    --jq "[.workflow_runs[] | select(.path == \"$WORKFLOW\")] | sort_by(.run_started_at) | last | .conclusion" \
    2>/dev/null) || continue
  [ "$latest" = success ] && emit true "tree $tree passed $WORKFLOW on PR head $head"
done
emit false "no merged PR head with this tree and a green $WORKFLOW run"
