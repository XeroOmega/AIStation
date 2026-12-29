#!/usr/bin/env bash
# Publishes a new AIStation version from the developer's copy (the commander runs this):
#   setup/release.sh 0.13.0
# Refuses unless: this is a git repo whose "origin" is set, on branch main, with nothing uncommitted, the version is
# newer than the current one, its tag doesn't exist yet, UPDATE_REPO is there, and every test passes (the privacy
# test included). Then: sets __version__ in aistation/__init__.py, commits "AIStation X.Y.Z", tags vX.Y.Z and
# pushes main + the tag. The hub picks the release up within 6 hours (or now: aistationd.py --update on any machine),
# and every machine installs it when it has no job to do.
set -euo pipefail
die() { echo "not released: $*"; exit 1; }
v="${1:-}"
[[ "$v" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "usage: $0 X.Y.Z   (e.g. 0.13.0)"; exit 1; }
cd "$(dirname "${BASH_SOURCE[0]}")/.."

git rev-parse --git-dir >/dev/null 2>&1 || die "this folder isn't a git repo (README: Publishing on GitHub)"
git remote get-url origin >/dev/null 2>&1 || die "no git remote \"origin\""
[ "$(git branch --show-current)" = main ] || die "not on branch main"
[ -z "$(git status --porcelain)" ] || die "uncommitted changes (git status): commit them first"
git rev-parse -q --verify "refs/tags/v$v" >/dev/null && die "tag v$v already exists"
[ -s UPDATE_REPO ] || die "no UPDATE_REPO (gh repo view --json nameWithOwner -q .nameWithOwner > UPDATE_REPO)"
cur=$(python3 -c 'import aistation; print(aistation.__version__)')
python3 -c "import sys; t=lambda s: tuple(map(int, s.split('.'))); sys.exit(t('$v') <= t('$cur'))" \
  || die "$v isn't newer than the current $cur"

echo "Running the tests..."
python3 -W error::ResourceWarning -m unittest discover -s tests -t . >/dev/null 2>"${TMPDIR:-/tmp}/aistation-release-tests.log" \
  || die "the tests failed (${TMPDIR:-/tmp}/aistation-release-tests.log)"

sed -i "s/^__version__ = \".*\"/__version__ = \"$v\"/" aistation/__init__.py
git commit -q -am "AIStation $v"
git tag -a "v$v" -m "AIStation $v"
git push -q origin main "v$v"
echo "Released v$v ($cur -> $v) to $(cat UPDATE_REPO). The machines update through the hub when idle."
