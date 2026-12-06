#!/usr/bin/env bash
# Shared commit guard. Usage: guard.sh staged | guard.sh range <base> <head>
# staged: checks the index (pre-commit). range: checks every commit in base..head, merges included (CI).
# Rules (extensions match in any letter case): build folders, secret file types, new .xcconfig files,
# more than 200 files in a commit, any file over 1 MB, and (staged only) terms from the git-ignored
# .personal-terms file in the staged file names and diff, binary files included.
set -u
shopt -s nocasematch
mode="${1:-staged}"
cd "$(git rev-parse --show-toplevel)" || exit 1
fail=0
bad() { echo "guard: refused, $1" >&2; fail=1; }

check_files() { # $1 = commit (empty for the index), $2 = its base commit, NUL-separated names on stdin
  local ref="$1" base="$2" n=0 f size
  while IFS= read -r -d '' f; do
    n=$((n + 1))
    case "$f" in
      ios/build*/*|*/DerivedData/*|DerivedData/*) bad "build folder: $f" ;;
    esac
    case "$f" in
      *.mobileprovision|*.p12|*.cer) bad "forbidden file type: $f" ;;
      # an .xcconfig is fine only when the base already tracks it (Shared.xcconfig); Local.xcconfig never
      */Local.xcconfig|Local.xcconfig) bad "forbidden file type: $f" ;;
      *.xcconfig) git cat-file -e "$base:$f" 2>/dev/null || bad "forbidden file type (new .xcconfig): $f" ;;
    esac
    size="$(git cat-file -s "$ref:$f" 2>/dev/null)" || { bad "cannot read $f"; size=0; }
    [ "$size" -le 1048576 ] || bad "file over 1 MB: $f ($size bytes)"
  done
  [ "$n" -le 200 ] || bad "$n files in one commit (limit 200)"
}

if [ "$mode" = staged ]; then
  check_files "" HEAD < <(git diff --cached -z --name-only --diff-filter=ACMR)
  if [ -f .personal-terms ]; then
    terms="$(grep -v -e '^[[:space:]]*$' -e '^#' .personal-terms || true)"
    if [ -n "$terms" ]; then
      {
        git -c core.quotePath=false diff --cached --name-only --diff-filter=ACMR
        git diff --cached -a -U0 --diff-filter=ACMR | grep -a '^+' | grep -a -v '^+++'
      } | grep -a -q -i -F -f <(printf '%s\n' "$terms") && bad "personal term from .personal-terms in the staged names or diff"
    fi
  fi
else
  base="${2:-}"; head="${3:-HEAD}"
  if ! git rev-parse --verify -q "$base^{commit}" >/dev/null; then
    # e.g. the old tip after a force-push: fall back to where the branch left develop
    echo "guard: base $base not found, using the merge-base with origin/develop" >&2
    base="$(git merge-base origin/develop "$head")" || { echo "guard: refused, cannot resolve a range base" >&2; exit 1; }
  fi
  commits="$(git rev-list "$base..$head")" || { echo "guard: refused, bad range $base..$head" >&2; exit 1; }
  for c in $commits; do
    # -c: for a merge, only files that differ from every parent (what the merge itself added)
    check_files "$c" "$c^" < <(git diff-tree -r -c -z --root --no-commit-id --name-only --diff-filter=ACMR "$c")
  done
fi

if [ "$fail" -ne 0 ]; then
  echo "guard: for a reviewed exception, commit with: git commit --no-verify" >&2
  exit 1
fi
