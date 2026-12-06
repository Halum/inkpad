#!/usr/bin/env bash
# Shared commit guard. Usage: guard.sh staged | guard.sh range <base> <head>
# staged: checks the index (pre-commit). range: checks every non-merge commit in base..head (CI).
# Rules: build folders, secret file types, more than 200 files in a commit, any file over 1 MB,
# and (staged only) terms from the git-ignored .personal-terms file in the staged diff.
set -u
mode="${1:-staged}"
top="$(git rev-parse --show-toplevel)"
cd "$top"
fail=0
bad() { echo "guard: refused, $1" >&2; fail=1; }

check_files() { # $1 = commit (empty for the index), names on stdin
  local ref="$1" n=0 f size
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    n=$((n + 1))
    case "$f" in
      ios/build*/*|*/DerivedData/*|DerivedData/*) bad "build folder: $f" ;;
    esac
    case "$f" in
      *.mobileprovision|*.p12|*.cer|*.xcconfig) bad "forbidden file type: $f" ;;
    esac
    size="$(git cat-file -s "$ref:$f" 2>/dev/null || echo 0)"
    [ "$size" -le 1048576 ] || bad "file over 1 MB: $f ($size bytes)"
  done
  [ "$n" -le 200 ] || bad "$n files staged in one commit (limit 200)"
}

if [ "$mode" = staged ]; then
  check_files "" < <(git diff --cached --name-only --diff-filter=ACMR)
  if [ -f .personal-terms ]; then
    terms="$(grep -v -e '^[[:space:]]*$' -e '^#' .personal-terms || true)"
    if [ -n "$terms" ]; then
      hit="$(git diff --cached -U0 --diff-filter=ACMR | grep '^+' | grep -v '^+++' | grep -i -F -f <(printf '%s\n' "$terms") | head -1 || true)"
      [ -z "$hit" ] || bad "personal term from .personal-terms in the staged diff"
    fi
  fi
else
  for c in $(git rev-list --no-merges "$2..$3"); do
    check_files "$c" < <(git diff-tree -r --no-commit-id --name-only --diff-filter=ACMR "$c")
  done
fi

if [ "$fail" -ne 0 ]; then
  echo "guard: for a reviewed exception, commit with: git commit --no-verify" >&2
  exit 1
fi
