#!/usr/bin/env bash
# Commit changes under the given paths to main as github-actions[bot] and push.
#
# Usage: commit-and-push.sh "<commit message>" <path>...
#
# The ingest workflow pushes every 10 minutes, so a push can race it: on rejection the commit
# is rebased onto the new main and retried. Exits 0 without committing when nothing changed.
set -euo pipefail

message="$1"
shift

git config user.name "github-actions[bot]"
git config user.email "41898273+github-actions[bot]@users.noreply.github.com"
git add -A -- "$@"
if git diff --cached --quiet; then
  echo "Nothing to commit under: $*"
  exit 0
fi
git commit -q -m "$message"

for attempt in 1 2 3; do
  if git pull -q --rebase origin main && git push -q origin HEAD:main; then
    echo "Pushed on attempt ${attempt}."
    exit 0
  fi
  git rebase --abort 2>/dev/null || true
  sleep $((attempt * 5))
done
echo "::error::Could not push to main after 3 attempts."
exit 1
