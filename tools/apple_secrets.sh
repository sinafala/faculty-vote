# shellcheck shell=bash
# Store the Apple signing and notary secrets for GitHub Actions in one repository (REPO=owner/repository), after
# checking each set, so the secrets hold exactly what works.  Sam runs it himself in Terminal (Claude never sees the values):
#
#     REPO=owner/repository bash tools/apple_secrets.sh                  # both parts
#     bash tools/apple_secrets.sh --notary         # only the notary login
#     bash tools/apple_secrets.sh --certificate    # only the signing certificate
#
# 1. The notary login (APPLE_ID, APPLE_APP_PASSWORD, APPLE_TEAM_ID): checked with Apple's notary service
#    (`xcrun notarytool history`) before anything is stored.  The team ID defaults to the one in this Mac's
#    "Developer ID Application" certificate.  Optionally also stores the local keychain profile the Mac build uses
#    (PROFILE; by default the repository's name followed by "-notary", as in `popsims-notary`).
# 2. The signing certificate (APPLE_CERTIFICATE_P12_BASE64, APPLE_CERTIFICATE_PASSWORD): the Developer ID Application
#    certificate with its private key, exported from Keychain Access as a .p12.  Checked by importing it into a
#    temporary keychain, as the CI runner will, and finding the Developer ID identity of the team there; the temporary
#    keychain is deleted, and the .p12 too if you say so.
#
# Nothing is shown, logged or written to disk, apart from that temporary keychain.  Secrets are per repository
# (sinafala is a user account): REPO=sinafala/<other> bash tools/apple_secrets.sh for another one.  The practice and
# its reasons: the skill's references/guide.md ("One-time setup for a new project").
set -euo pipefail
REPO="${REPO:-sinafala/faculty-vote}"
PROFILE="${PROFILE:-faculty-vote-notary}"

do_notary=1; do_cert=1
case "${1:-}" in
  --notary) do_cert=0 ;;
  --certificate) do_notary=0 ;;
  "") ;;
  *) echo "usage: bash tools/apple_secrets.sh [--notary | --certificate]" >&2; exit 2 ;;
esac

gh repo view "$REPO" --json name > /dev/null || { echo "gh cannot reach $REPO (gh auth status?)" >&2; exit 1; }

team_default="$(security find-identity -v -p codesigning 2>/dev/null |
  sed -nE 's/.*"Developer ID Application: .*\(([A-Z0-9]{10})\)".*/\1/p' | head -1)"

# ── 1. The notary login ─────────────────────────────────────────────────────────────────────────────────────────
if [ "$do_notary" = 1 ]; then
  echo "== The notary login (for $REPO)"
  read -r -p "Apple ID (the e-mail address you sign in to developer.apple.com with): " apple_id
  read -r -s -p "App-specific password (xxxx-xxxx-xxxx-xxxx, from account.apple.com): " password
  echo
  read -r -p "Team ID [${team_default:-none found}]: " team
  team="${team:-$team_default}"
  # no spaces or line ends belong in any of the three
  apple_id="$(printf '%s' "$apple_id" | tr -d '[:space:]')"
  password="$(printf '%s' "$password" | tr -d '[:space:]')"
  team="$(printf '%s' "$team" | tr -d '[:space:]')"

  echo "Checking with Apple's notary service..."
  if ! xcrun notarytool history --apple-id "$apple_id" --password "$password" --team-id "$team" > /dev/null; then
    echo "Apple refused these credentials (above).  No secret was changed." >&2
    exit 1
  fi
  echo "Apple accepted them.  Storing APPLE_ID, APPLE_APP_PASSWORD and APPLE_TEAM_ID in $REPO..."
  printf '%s' "$apple_id" | gh secret set APPLE_ID -R "$REPO"
  printf '%s' "$password" | gh secret set APPLE_APP_PASSWORD -R "$REPO"
  printf '%s' "$team" | gh secret set APPLE_TEAM_ID -R "$REPO"

  read -r -p "Also store them as this Mac's keychain profile '$PROFILE' (the local signed build uses it)? [y/N] " yn
  if [ "${yn:-N}" = y ] || [ "${yn:-N}" = Y ]; then
    xcrun notarytool store-credentials "$PROFILE" --apple-id "$apple_id" --password "$password" --team-id "$team"
  fi
  unset password
fi

# ── 2. The signing certificate ──────────────────────────────────────────────────────────────────────────────────
if [ "$do_cert" = 1 ]; then
  echo "== The signing certificate (for $REPO)"
  echo "Export it first: Keychain Access > login > My Certificates > 'Developer ID Application: …' > right-click >"
  echo "Export… > format Personal Information Exchange (.p12) > save, with a password of your choosing."
  read -r -p ".p12 file [~/Desktop/devid.p12]: " p12
  p12="${p12:-$HOME/Desktop/devid.p12}"
  p12="${p12/#\~/$HOME}"
  [ -f "$p12" ] || { echo "no file at $p12" >&2; exit 1; }
  read -r -s -p "The .p12's password: " p12_password
  echo

  # Check it as the runner will use it: import into a temporary keychain and find the team's Developer ID identity.
  tmp="$(mktemp -d)"
  kc="$tmp/check.keychain-db"
  kc_password="$(uuidgen)"
  cleanup() { security delete-keychain "$kc" 2> /dev/null || true; rm -rf "$tmp"; }
  trap cleanup EXIT
  security create-keychain -p "$kc_password" "$kc"
  security unlock-keychain -p "$kc_password" "$kc"
  if ! security import "$p12" -k "$kc" -P "$p12_password" -T /usr/bin/codesign > /dev/null; then
    echo "The .p12 did not import with that password.  No secret was changed." >&2
    exit 1
  fi
  identity="$(security find-identity -v -p codesigning "$kc" | sed -nE 's/.*"(Developer ID Application: .*)".*/\1/p' | head -1)"
  if [ -z "$identity" ]; then
    echo "The .p12 holds no Developer ID Application identity with its private key.  No secret was changed." >&2
    exit 1
  fi
  if [ -n "$team_default" ] && [[ "$identity" != *"($team_default)"* ]]; then
    echo "The .p12's identity is '$identity', not of team $team_default.  No secret was changed." >&2
    exit 1
  fi
  echo "The .p12 holds '$identity'.  Storing APPLE_CERTIFICATE_P12_BASE64 and APPLE_CERTIFICATE_PASSWORD in $REPO..."
  base64 -i "$p12" | tr -d '\n' | gh secret set APPLE_CERTIFICATE_P12_BASE64 -R "$REPO"
  printf '%s' "$p12_password" | gh secret set APPLE_CERTIFICATE_PASSWORD -R "$REPO"
  unset p12_password

  read -r -p "Delete $p12 now (it holds the private key; the certificate stays in your keychain)? [Y/n] " yn
  if [ "${yn:-Y}" != n ] && [ "${yn:-Y}" != N ]; then
    rm -f "$p12" && echo "Deleted $p12."
  fi
fi

echo "Done.  The secrets of $REPO now:"
gh secret list -R "$REPO" | grep -E '^APPLE_' || true
