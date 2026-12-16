#!/usr/bin/env bash
# Run alongside review.mjs from the trusted base revision, with the exact PR
# head checked out. Keep prior public comments out of workflow expressions.
set -euo pipefail

[[ "${PR:?}" =~ ^[0-9]+$ && "${HEAD_SHA:?}" == "$(git rev-parse HEAD)" ]]
mkdir .pr-review
gh api --paginate "repos/${GITHUB_REPOSITORY:?}/issues/$PR/comments" \
  --jq '.[] | select(.user.login == "github-actions[bot]") | {id, body}' |
  jq -s . >.pr-review/comments.json
node "$(dirname "$0")/review.mjs" prepare
