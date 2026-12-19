#!/usr/bin/env bash
# Land a branch on main through a GitHub pull request, then clean up after it.
#
# The script checks the branch and the main checkout before it pushes anything, brings the
# branch up to date with origin/main by a normal merge (never a rebase or a force-push),
# optionally runs local gates, pushes, opens or reuses the pull request, waits for the ci
# workflow run on the pushed commit, and squash-merges the pull request pinned to that
# commit. After the merge it removes the branch's worktree and the local branch, deletes the
# remote branch if GitHub kept it, and fast-forwards the main checkout when that is safe. It
# keeps all three when either branch has gained a commit that was not merged.
#
# Usage: git-land-pr.sh [--gates '<task> ...' | --no-gates] [branch]
set -euo pipefail

usage="usage: mise run git:land-pr -- [--gates '<task> ...' | --no-gates] [branch]"
gates="${GIT_LAND_PR_GATES-}"
timeout="${GIT_LAND_PR_TIMEOUT:-900}"
poll="${GIT_LAND_PR_POLL:-10}"
workflow="${GIT_LAND_PR_WORKFLOW:-ci.yml}"
attempts="${GIT_LAND_PR_ATTEMPTS:-3}"

log() { printf 'git:land-pr: %s\n' "$*" >&2; }
die() {
    printf 'git:land-pr: %s\n' "$1" >&2
    exit "${2:-1}"
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --gates)
            [ "$#" -ge 2 ] && [ -n "$2" ] || die "--gates needs a value; ${usage}" 64
            gates="$2"
            shift 2
            ;;
        --no-gates)
            gates=""
            shift
            ;;
        -h | --help)
            printf '%s\n' "$usage"
            exit 0
            ;;
        -*) die "unknown flag $1; ${usage}" 64 ;;
        *) break ;;
    esac
done
[ "$#" -le 1 ] || die "too many arguments; ${usage}" 64

branch="${1:-$(git symbolic-ref -q --short HEAD || true)}"
[ -n "$branch" ] && [ "$branch" != main ] || die "name the branch to land (not main)" 64
git show-ref -q --verify "refs/heads/${branch}" || die "no local branch ${branch}"
command -v gh >/dev/null 2>&1 || die "missing required command: gh"

main_root="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")"
branch_wt="$(git worktree list --porcelain | awk -v b="branch refs/heads/${branch}" '/^worktree /{p=substr($0,10)} $0==b {print p}')"
if [ -n "$branch_wt" ] && [ -n "$(git -C "$branch_wt" status --porcelain)" ]; then
    die "${branch_wt} has uncommitted changes; commit or discard them first"
fi
cd "$main_root"
for op in MERGE_HEAD CHERRY_PICK_HEAD REVERT_HEAD rebase-merge rebase-apply; do
    [ ! -e "$(git rev-parse --git-path "$op")" ] || die "${op} in progress in ${main_root}"
done

git fetch -q origin
if git rev-parse -q --verify "refs/remotes/origin/${branch}" >/dev/null &&
    ! git merge-base --is-ancestor "origin/${branch}" "$branch"; then
    die "origin/${branch} has commits ${branch} lacks; merge origin/${branch} into it and retry"
fi
# The main branch rules require an up-to-date branch, so merge origin/main into it first.
catch_up() {
    git fetch -q origin
    git merge-base --is-ancestor origin/main "$branch" && return 0
    git merge-tree --write-tree origin/main "$branch" >/dev/null ||
        die "${branch} conflicts with origin/main; merge origin/main into it, resolve the conflicts and retry"
    [ -n "$branch_wt" ] || die "${branch} is behind origin/main and has no worktree to merge it in"
    log "merging origin/main into ${branch}"
    git -C "$branch_wt" merge -q --no-edit origin/main ||
        die "merging origin/main into ${branch} failed in ${branch_wt}"
}
catch_up

if [ -n "$gates" ]; then
    [ -n "$branch_wt" ] || die "--gates needs ${branch} checked out in a worktree"
    for gate in $gates; do
        log "running gate ${gate}"
        (cd "$branch_wt" && mise run "$gate") || die "gate ${gate} failed; nothing pushed"
    done
fi

pr=""
# until_true <what> <command...>: retry every $poll seconds, giving up after $timeout seconds.
until_true() {
    local what="$1" deadline=$((SECONDS + timeout))
    shift
    until "$@"; do
        [ "$SECONDS" -lt "$deadline" ] ||
            die "no ${what} after ${timeout}s; pull request #${pr}, ${branch} and its worktree are kept"
        sleep "$poll"
    done
}
pr_head_is_sha() { [ "$(gh pr view "$pr" --json headRefOid --jq .headRefOid)" = "$sha" ]; }
run_id=""
ci_run_found() {
    run_id="$(gh run list --workflow "$workflow" --event pull_request --commit "$sha" --limit 1 \
        --json databaseId --jq '.[0].databaseId // empty')"
    [ -n "$run_id" ]
}
# Watch the run. The watch command can also fail by itself, for example when a request to GitHub
# does, so the recorded conclusion decides whether CI failed. A run still going is watched again.
ci_run_passed() {
    gh run watch "$run_id" --exit-status --compact --interval "$poll" >&2 && return 0
    local state
    state="$(gh run view "$run_id" --json status,conclusion --jq '.status + " " + .conclusion')" ||
        return 1
    case "$state" in
        "completed success") return 0 ;;
        completed*) die "${workflow} run ${run_id} failed; pull request #${pr}, ${branch} and its worktree are kept" ;;
        *) return 1 ;;
    esac
}

# When main moves while CI runs, GitHub refuses the merge because the branch is no longer up to
# date. Merge origin/main again and repeat, up to $attempts times.
attempt=1
while :; do
    sha="$(git rev-parse "$branch")"
    git push -q origin "${branch}:refs/heads/${branch}"
    if [ -z "$pr" ]; then
        pr="$(gh pr list --head "$branch" --base main --state open --json number --jq '.[0].number // empty')"
        if [ -z "$pr" ]; then
            url="$(gh pr create --base main --head "$branch" --fill)"
            pr="${url##*/}"
            log "opened pull request #${pr} ${url}"
        else
            log "reusing open pull request #${pr}"
        fi
    fi
    until_true "pull request head at ${sha}" pr_head_is_sha
    until_true "${workflow} run for ${sha}" ci_run_found
    log "watching ${workflow} run ${run_id} for ${sha}"
    until_true "result of ${workflow} run ${run_id}" ci_run_passed
    if gh pr merge "$pr" --squash --match-head-commit "$sha"; then
        break
    fi
    git fetch -q origin
    if [ "$attempt" -ge "$attempts" ] || git merge-base --is-ancestor origin/main "$sha"; then
        die "GitHub refused to merge pull request #${pr}; ${branch} and its worktree are kept"
    fi
    attempt=$((attempt + 1))
    log "main moved while ${workflow} ran; bringing ${branch} up to date (attempt ${attempt} of ${attempts})"
    catch_up
done
[ "$(gh pr view "$pr" --json state --jq .state)" = MERGED ] ||
    die "pull request #${pr} is not merged; ${branch} and its worktree are kept"
log "pull request #${pr} merged at ${sha}"

# Clean up. The squash commit on main holds the branch's changes up to $sha and nothing later, so
# the branch can go only while both copies still point there. Each deletion below names $sha as
# the expected old value, so a commit that arrives after this check is kept as well.
kept=""
local_sha="$(git rev-parse -q --verify "refs/heads/${branch}" || true)"
if [ -n "$local_sha" ] && [ "$local_sha" != "$sha" ]; then
    kept="the local branch ${branch} has moved to ${local_sha} since the merge of ${sha}"
fi
if remote_line="$(git ls-remote -q --heads origin "refs/heads/${branch}")"; then
    remote_sha="${remote_line%%[[:space:]]*}"
    if [ -n "$remote_sha" ] && [ "$remote_sha" != "$sha" ]; then
        kept="${kept:+${kept}, and }origin/${branch} has moved to ${remote_sha} since the merge of ${sha}"
    fi
else
    kept="${kept:+${kept}, and }origin/${branch} could not be checked"
fi

if [ -n "$kept" ]; then
    log "${kept}; ${branch}, origin/${branch} and the worktree are kept"
else
    removed=1
    if [ -n "$branch_wt" ] && [ "$branch_wt" != "$main_root" ]; then
        git worktree remove "$branch_wt" || {
            removed=""
            log "could not remove ${branch_wt}; it and the local branch ${branch} are kept"
        }
    fi
    if [ -n "$removed" ] && [ "$(git symbolic-ref -q --short HEAD || true)" != "$branch" ]; then
        if git update-ref -d "refs/heads/${branch}" "$sha"; then
            git config --remove-section "branch.${branch}" 2>/dev/null || true
        else
            log "the local branch ${branch} no longer points at ${sha}; it is kept"
        fi
    fi
    if [ -n "$remote_sha" ]; then
        # GitHub can delete the branch itself on merge, between the check above and this push.
        git push -q --force-with-lease="refs/heads/${branch}:${sha}" origin ":refs/heads/${branch}" ||
            [ -z "$(git ls-remote --heads origin "refs/heads/${branch}" || echo unknown)" ] ||
            log "could not delete origin/${branch} at ${sha}; it is kept"
    fi
fi
git fetch -q --prune origin
if [ "$(git symbolic-ref -q --short HEAD || true)" = main ]; then
    git merge -q --ff-only origin/main ||
        log "the main checkout could not fast-forward (local changes?); it was left unchanged"
else
    log "${main_root} is not on main; it was left unchanged"
fi
log "done"
