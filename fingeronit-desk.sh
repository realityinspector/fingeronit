#!/bin/bash
# One step to let agents ask for mail: build if needed, sign in if needed,
# then open the desk. Run it yourself, in Terminal:
#
#   ./fingeronit-desk.sh            the instance "temp"
#   ./fingeronit-desk.sh work       another instance
#
# Leave the window open while agents work. q closes the desk.
set -euo pipefail
cd "$(dirname "$0")"
here="$(pwd -P)"
name="${1:-temp}"

[[ -t 0 && -t 1 ]] || { printf 'Run this yourself, in Terminal.\n' >&2; exit 77; }
[[ "$name" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$ ]] || { printf 'Instance names are letters, numbers, dot, dash, underscore.\n' >&2; exit 2; }

step() { printf '\n\033[1m%s\033[0m\n' "$1"; }

# 1. Build, once. finger-touch is never rebuilt here: the keychain trusts that exact binary.
if [[ ! -x bin/finger-touch ]]; then
  step "Building fingeronit (once)"
  bin/build
elif [[ ! -x libexec/hey && ! -f "var/instances/$name/provider" ]]; then
  step "Fetching the HEY CLI"
  printf 'libexec/hey is missing. Gmail still works. For HEY, run: bin/build --force\n'
  printf '(only if you have never signed in with this copy: --force rebuilds finger-touch).\n'
fi

# 2. Sign in, once per instance.
if [[ ! -f "var/instances/$name/sealed.box" ]]; then
  step "Sign in once (instance $name)"
  provider=""
  while [[ "$provider" != hey && "$provider" != gmail ]]; do
    read -r -p "Which mail? [1 HEY, 2 Gmail] " provider
    case "$provider" in 1|hey|HEY|"") provider=hey ;; 2|gmail|Gmail) provider=gmail ;; esac
  done
  if [[ "$provider" == gmail ]]; then
    printf 'Gmail needs your own Google OAuth client file. How to make one: %s/docs/gmail.md\n' "$here"
    "$here/bin/fingeronit" login --provider gmail "$name"
  else
    "$here/bin/fingeronit" login --provider hey "$name"
  fi
  [[ -f "var/instances/$name/sealed.box" ]] || { printf '\nNot signed in. Run ./fingeronit-desk.sh again when ready.\n' >&2; exit 1; }
fi

# 3. The desk.
step "Opening the desk"
printf 'Agents point at: %s/bin/fingeronit ask --help\n' "$here"
exec "$here/bin/fingeronit" desk "$name"
