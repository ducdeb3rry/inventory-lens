#!/usr/bin/env bash
# Walks a maintainer through the human steps of the first (and every) Inventory Lens release.
#
# The release workflow (.github/workflows/release.yml) does the building and publishing. The
# steps below are the ones only a person can do: PyPI's side of Trusted Publishing, the `pypi`
# GitHub environment, and pushing the tag. The wizard checks what it can and never asks for a
# password, token or any other secret: it asks you to press Enter or type y or n.
#
#   scripts/release-wizard.sh           walk through every step
#   scripts/release-wizard.sh --check   only report the automatic checks; ask nothing
set -u

CHECK_ONLY=0
case "${1:-}" in
  "") ;;
  --check) CHECK_ONLY=1 ;;
  -h | --help) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  *) echo "Unknown option: $1 (try --help)" >&2; exit 2 ;;
esac

cd "$(dirname "$0")/.." || exit 1

PACKAGE="inventory-lens"
WORKFLOW="release.yml"
ENVIRONMENT="pypi"

bold() { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok() { printf '  \033[32m✔\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
bad() { printf '  \033[31m✘\033[0m %s\n' "$*"; }
info() { printf '    %s\n' "$*"; }

# Waits for Enter. Reads from the terminal, never from a pipe, so nothing secret can be piped in.
pause() {
  [ "$CHECK_ONLY" = 1 ] && return 0
  printf '\n  Press Enter when done (Ctrl-C to stop; run the wizard again any time): '
  read -r _ </dev/tty || exit 1
}

# Asks a yes/no question; defaults to no. In --check mode the answer is always no.
confirm() {
  [ "$CHECK_ONLY" = 1 ] && return 1
  local answer
  printf '  %s [y/N] ' "$1"
  read -r answer </dev/tty || exit 1
  [ "$answer" = y ] || [ "$answer" = Y ]
}

if [ "$CHECK_ONLY" = 0 ] && [ ! -r /dev/tty ]; then
  echo "The wizard asks questions, so it needs a terminal. Use --check for a report." >&2
  exit 1
fi

FAILED=0
note_failure() { FAILED=1; bad "$@"; }

# ---------------------------------------------------------------------------------------------
bold "Inventory Lens release wizard"

VERSION=$(python3 scripts/check_release_version.py 2>/tmp/release-wizard-version.$$) || {
  bad "The version is not the same everywhere:"
  sed 's/^/    /' /tmp/release-wizard-version.$$
  rm -f /tmp/release-wizard-version.$$
  info "Fix it (pyproject.toml, uv.lock, .claude-plugin/plugin.json, and the pin in plugin.json) and run again."
  exit 1
}
rm -f /tmp/release-wizard-version.$$
TAG="v$VERSION"
ok "Version $VERSION is the same in pyproject.toml, uv.lock and the plugin; the tag will be $TAG."

REMOTE_URL=$(git remote get-url origin 2>/dev/null || true)
SLUG=$(printf '%s' "$REMOTE_URL" | sed -E 's#^(https://([^/@]+@)?github\.com/|git@github\.com:)##; s#\.git$##; s#^.*/git/##')
case "$SLUG" in
  */*) OWNER=${SLUG%%/*}; REPO=${SLUG#*/}; ok "Repository: $OWNER/$REPO" ;;
  *)
    if [ "$CHECK_ONLY" = 1 ]; then
      note_failure "Cannot tell the GitHub repository from the 'origin' remote."
      exit 1
    fi
    printf '  GitHub repository as owner/name: '
    read -r SLUG </dev/tty || exit 1
    OWNER=${SLUG%%/*}; REPO=${SLUG#*/}
    ;;
esac

HAVE_GH=0
if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
  HAVE_GH=1
  ok "The GitHub CLI (gh) is installed and signed in."
else
  warn "The GitHub CLI (gh) is missing or not signed in, so GitHub checks are skipped and you check them by hand."
  info "To use it: install gh (https://cli.github.com) and run 'gh auth login'."
fi

pypi_status() { # prints the HTTP status of the PyPI JSON API for the package
  curl -s -o /dev/null -w '%{http_code}' --max-time 20 "https://pypi.org/pypi/$PACKAGE/json" || true
}

# ---------------------------------------------------------------------------------------------
bold "Step 1 of 5. A PyPI account"
STATUS=$(pypi_status)
case "$STATUS" in
  404) ok "The name '$PACKAGE' is free on PyPI. Nobody has published it yet." ;;
  200)
    if curl -s --max-time 20 "https://pypi.org/pypi/$PACKAGE/json" |
       python3 -c "import json,sys; sys.exit(0 if '$VERSION' in json.load(sys.stdin)['releases'] else 1)"; then
      note_failure "$PACKAGE $VERSION is already on PyPI. A version can only be published once: bump the version."
    else
      ok "$PACKAGE exists on PyPI, and $VERSION is not published yet."
      info "Check that the account that owns it is yours, then skip to step 3."
    fi
    ;;
  *) warn "Could not reach the PyPI JSON API (status '$STATUS'); check https://pypi.org/project/$PACKAGE/ yourself." ;;
esac
cat <<EOF

  You need a PyPI account with two-factor authentication turned on.
    1. Open https://pypi.org/account/register/ (or sign in at https://pypi.org/account/login/).
    2. Verify your email address.
    3. Turn on two-factor authentication at https://pypi.org/manage/account/ (PyPI requires it
       to publish).
  You do not create an API token: Trusted Publishing (next step) replaces it.
EOF
pause

# ---------------------------------------------------------------------------------------------
bold "Step 2 of 5. A pending Trusted Publisher on PyPI"
cat <<EOF

  This tells PyPI to accept uploads from this repository's release workflow, and from nothing
  else. Because '$PACKAGE' does not exist on PyPI yet, you add it as a *pending* publisher; the
  first release then creates the project.

    1. Open https://pypi.org/manage/account/publishing/
    2. Under "Add a new pending publisher", choose the GitHub tab and fill in exactly:

         PyPI Project Name : $PACKAGE
         Owner             : $OWNER
         Repository name   : $REPO
         Workflow name     : $WORKFLOW
         Environment name  : $ENVIRONMENT

    3. Click "Add".

  The wizard cannot check this step: PyPI has no public API for it. If a release later fails
  at "Publish to PyPI" with an "invalid-publisher" message, one of these five values differs.
  (A pending publisher that has not been used expires after a while; add it close to releasing.)
EOF
pause

# ---------------------------------------------------------------------------------------------
bold "Step 3 of 5. The '$ENVIRONMENT' environment on GitHub"
ENV_OK=0
if [ "$HAVE_GH" = 1 ]; then
  if gh api "repos/$OWNER/$REPO/environments/$ENVIRONMENT" >/dev/null 2>&1; then
    ENV_OK=1
    ok "The '$ENVIRONMENT' environment exists."
    REVIEWERS=$(gh api "repos/$OWNER/$REPO/environments/$ENVIRONMENT" \
      --jq '[.protection_rules[]? | select(.type=="required_reviewers")] | length' 2>/dev/null || echo "?")
    if [ "$REVIEWERS" = 0 ]; then
      warn "It has no required reviewers, so pushing a tag publishes without a second look."
      info "Optional: add yourself as a required reviewer in the environment's settings."
    elif [ "$REVIEWERS" != "?" ]; then
      ok "It requires approval before a release publishes: approve the run on GitHub when asked."
    fi
  else
    warn "No '$ENVIRONMENT' environment found (or this GitHub login cannot see it)."
  fi
fi
if [ "$ENV_OK" = 0 ]; then
  cat <<EOF

  Create it by hand:
    1. Open https://github.com/$OWNER/$REPO/settings/environments/new
    2. Name it exactly: $ENVIRONMENT
    3. Click "Configure environment". Recommended: tick "Required reviewers" and add yourself,
       so that a release waits for your approval before publishing. Save.
  No secret is stored in it: Trusted Publishing needs none.
EOF
  pause
  if [ "$HAVE_GH" = 1 ] && [ "$CHECK_ONLY" = 0 ]; then
    if gh api "repos/$OWNER/$REPO/environments/$ENVIRONMENT" >/dev/null 2>&1; then
      ok "The '$ENVIRONMENT' environment exists now."
    else
      note_failure "Still no '$ENVIRONMENT' environment. The publish job needs it."
    fi
  fi
fi

# ---------------------------------------------------------------------------------------------
bold "Step 4 of 5. Is the code ready to tag?"
BRANCH=$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo "?")
DEFAULT_BRANCH=main
if [ "$BRANCH" = "$DEFAULT_BRANCH" ]; then
  ok "On $DEFAULT_BRANCH."
else
  note_failure "On branch '$BRANCH'. Tag the merged $DEFAULT_BRANCH: git switch $DEFAULT_BRANCH && git pull"
fi
if [ -z "$(git status --porcelain)" ]; then
  ok "No uncommitted changes."
else
  note_failure "There are uncommitted changes. Commit or stash them first."
fi
if git fetch --quiet origin "$DEFAULT_BRANCH" 2>/dev/null; then
  if [ "$(git rev-parse HEAD)" = "$(git rev-parse "origin/$DEFAULT_BRANCH")" ]; then
    ok "Up to date with origin/$DEFAULT_BRANCH."
  else
    note_failure "Not the same commit as origin/$DEFAULT_BRANCH. Pull (or push) first."
  fi
else
  warn "Could not fetch origin/$DEFAULT_BRANCH to compare."
fi
if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null ||
   git ls-remote --exit-code --tags origin "refs/tags/$TAG" >/dev/null 2>&1; then
  note_failure "The tag $TAG already exists. Bump the version for a new release."
else
  ok "The tag $TAG does not exist yet."
fi
if [ "$HAVE_GH" = 1 ]; then
  CONCLUSION=$(gh api "repos/$OWNER/$REPO/commits/$(git rev-parse HEAD)/check-runs" \
    --jq '[.check_runs[] | .conclusion] | if length==0 then "none" elif all(.=="success") then "success" else "other" end' 2>/dev/null || echo "?")
  case "$CONCLUSION" in
    success) ok "CI passed on this commit." ;;
    none) warn "No CI results on this commit yet." ;;
    other) note_failure "CI has not passed on this commit. The release runs the same gate and would fail." ;;
    *) warn "Could not read CI results for this commit." ;;
  esac
fi
if python3 scripts/check_eval_ledger.py >/tmp/release-wizard-ledger.$$ 2>&1; then
  ok "$(cat /tmp/release-wizard-ledger.$$)"
else
  note_failure "The headless eval has not passed on this code:"
  sed 's/^/    /' /tmp/release-wizard-ledger.$$
fi
rm -f /tmp/release-wizard-ledger.$$
cat <<EOF

  The plugin pins the engine to $PACKAGE==$VERSION, which PyPI only has after the release
  publishes. Until then, installing the plugin from the default branch cannot start the
  engine. So tag straight after merging the release commit.
EOF

if [ "$CHECK_ONLY" = 1 ]; then
  [ "$FAILED" = 0 ] && ok "All automatic checks passed." || bad "Some checks failed (above)."
  exit "$FAILED"
fi
if [ "$FAILED" != 0 ]; then
  echo
  bad "Fix the failed checks above, then run the wizard again."
  exit 1
fi

# ---------------------------------------------------------------------------------------------
bold "Step 5 of 5. Push the tag $TAG, right after merging the release commit"
cat <<EOF

  Do this straight after the version bump is merged: until the release publishes, the plugin on
  the default branch pins $PACKAGE==$VERSION, which PyPI does not have yet. For every later
  release: bump the version in a pull request, merge it, tag immediately.

  Pushing the tag starts the release: the workflow checks the version, runs the gate, builds
  the package, publishes it to PyPI and creates the GitHub Release. It cannot be undone: PyPI
  never lets a version be re-uploaded. The commands are:

    git tag -a $TAG -m "Inventory Lens $VERSION"
    git push origin $TAG
EOF
if confirm "Run these two commands now?"; then
  git tag -a "$TAG" -m "Inventory Lens $VERSION" && git push origin "$TAG" || {
    bad "The tag was not pushed. Nothing was released."
    exit 1
  }
  ok "Pushed $TAG."
  info "Watch it: https://github.com/$OWNER/$REPO/actions/workflows/$WORKFLOW"
  info "If the environment requires reviewers, approve the 'Publish to PyPI' job there."
  info "If the run fails BEFORE PyPI has $VERSION: fix main, then delete the tag and tag again:"
  info "  git push --delete origin $TAG && git tag -d $TAG"
  info "If PyPI already has $VERSION, it cannot be uploaded again: bump the version instead."
else
  info "Not run. Run the two commands yourself when you are ready."
  exit 0
fi

# ---------------------------------------------------------------------------------------------
bold "Afterwards: check the release"
if confirm "Wait here until PyPI shows $PACKAGE $VERSION (up to 15 minutes)?"; then
  for _ in $(seq 1 90); do
    if curl -s --max-time 20 "https://pypi.org/pypi/$PACKAGE/$VERSION/json" -o /dev/null -w '%{http_code}' | grep -q 200; then
      ok "$PACKAGE $VERSION is on PyPI."
      if command -v uvx >/dev/null 2>&1; then
        if uvx --from "$PACKAGE==$VERSION" python -c "import inventory_lens" >/dev/null 2>&1; then
          ok "uvx starts the published engine: uvx --from $PACKAGE==$VERSION inventory-lens-mcp"
        else
          warn "uvx could not start it yet (PyPI's CDN can lag a minute). Try again shortly."
        fi
      fi
      info "GitHub Release: https://github.com/$OWNER/$REPO/releases/tag/$TAG"
      exit 0
    fi
    sleep 10
  done
  warn "Not on PyPI yet. Look at the workflow run for the reason."
else
  info "Check https://pypi.org/project/$PACKAGE/$VERSION/ once the workflow finishes."
fi
