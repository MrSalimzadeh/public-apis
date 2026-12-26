#!/usr/bin/env bash
#
# Validate the links in the additions of a pull request.
#
# Usage: $0 <github-repo> <pull-number> <filename>
#
# Reads the diff for the given pull request via the GitHub patch-diff endpoint,
# extracts the added lines, runs the link validator against them, and exits
# 0 on success / 1 on any failure.
set -euo pipefail

# Argument validation
if [ "$#" -ne 3 ]; then
    echo "Usage: $0 <github-repo> <pull-number> <filename>" >&2
    exit 1
fi

GITHUB_REPOSITORY="$1"
GITHUB_PULL_REQUEST="$2"
FILENAME="$3"

if [ -z "$GITHUB_REPOSITORY" ] || [ -z "$GITHUB_PULL_REQUEST" ]; then
    echo "No pull request and/or repository is provided" >&2
    exit 1
fi

# Pull number must be a positive integer — it is interpolated into the URL,
# so reject anything else rather than let it flow into the network request.
if ! [[ "$GITHUB_PULL_REQUEST" =~ ^[0-9]+$ ]]; then
    echo "Pull request number must be a positive integer" >&2
    exit 1
fi

if [ -z "${GITHUB_WORKSPACE:-}" ]; then
    echo "GITHUB_WORKSPACE is not set" >&2
    exit 1
fi

# Move to root of project
cd "$GITHUB_WORKSPACE"

echo "running on Pull Request #$GITHUB_PULL_REQUEST"

# Scratch files live in a temp dir that is cleaned up on exit — never in the
# repository root.
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
DIFF_FILE="$WORK_DIR/diff.txt"
ADDITIONS_FILE="$WORK_DIR/additions.txt"

# Fetch the diff.  --fail turns a 4xx/5xx into a non-zero exit instead of a
# body that looks like a diff; --max-time/--retry bound the request.
DIFF_URL="https://patch-diff.githubusercontent.com/raw/$GITHUB_REPOSITORY/pull/$GITHUB_PULL_REQUEST.diff"
if ! curl --fail --location --max-time 30 --retry 3 --retry-delay 2 --show-error \
        "$DIFF_URL" -o "$DIFF_FILE"; then
    echo "failed to fetch the pull request diff ($DIFF_URL)" >&2
    exit 1
fi

if [ ! -s "$DIFF_FILE" ]; then
    echo "pull request diff is empty — nothing to validate" >&2
    exit 1
fi

echo "------- BEGIN DIFF -------"
cat "$DIFF_FILE"
echo "-------- END DIFF --------"

# Extract only added lines (+ line), excluding the +++ file header.
grep -E '^\+[^+]' "$DIFF_FILE" > "$ADDITIONS_FILE" || true

echo "------ BEGIN ADDITIONS -----"
cat "$ADDITIONS_FILE"
echo "------- END ADDITIONS ------"

# Validate links
echo "Running link validation on additions..."
if python scripts/validate/links.py "$ADDITIONS_FILE"; then
    echo "link validation passed on additions!"
else
    echo "link validation failed on additions!" >&2
    exit 1
fi
