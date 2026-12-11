#!/bin/bash
# fingeronit.sh: the one script to start from. Run it yourself, in Terminal.
#
#   ./fingeronit.sh                          set up what is missing, then the menu
#   ./fingeronit.sh desk [NAME]              set up what is missing, then the desk for agents
#   ./fingeronit.sh desk --lazy [HOURS]      the same, in lazy-trusted mode (Touch ID only, 1-24 hours)
#   ./fingeronit.sh "find my Hyatt number"   plain language, through a model on this Mac
#   ./fingeronit.sh setup [NAME]             build, sign in, check the local model
#   ./fingeronit.sh onboard                  set up Gmail step by step, in your browser
#   ./fingeronit.sh COMMAND ...              any fingeronit command (./fingeronit.sh help)
#
# Setting up means: build once (bin/build), and sign in once per instance.
# Agents never run this. They use bin/fingeronit ask and draft, through the desk.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd -P)"
fo="$here/bin/fingeronit"

if [[ ! -t 0 || ! -t 1 ]]; then
  case "${1:-}" in
    help|-h|--help|version|--version|status|doctor) exec "$fo" "$@" ;;
  esac
  printf 'fingeronit.sh is for you, in Terminal. Agents use: %s ask --help\n' "$fo" >&2
  exit 77
fi

case "${1:-}" in
  "")
    "$fo" setup --build
    exec "$fo"
    ;;
  desk)
    shift
    name=temp
    lazy=()
    while [[ "$#" -gt 0 ]]; do
      case "$1" in
        --lazy|lazy|LAZY)
          lazy=(--lazy)
          if [[ "${2:-}" =~ ^[0-9]+$ ]]; then lazy+=("$2"); shift; fi
          ;;
        --lazy=*) lazy=("$1") ;;
        *) name="$1" ;;
      esac
      shift
    done
    "$fo" setup --desk "$name"
    printf '\nAgents point at: %s ask --help\n' "$fo"
    exec "$fo" desk ${lazy[@]+"${lazy[@]}"} "$name"
    ;;
  setup)
    shift
    exec "$fo" setup "$@"
    ;;
  onboard)
    # A page in your browser that sets up Gmail step by step (lib/onboard.py).
    # macOS's python3 needs Apple's command line tools first.
    if ! /usr/bin/xcode-select -p > /dev/null 2>&1; then
      /usr/bin/xcode-select --install 2> /dev/null || true
      printf 'A window asks to install Apple'"'"'s command line tools. Click Install, wait until it is done,\n'
      printf 'then run this again: ./fingeronit.sh onboard\n'
      exit 0
    fi
    exec /usr/bin/python3 -I "$here/lib/onboard.py"
    ;;
  *)
    # A sentence is plain language: one quoted argument with spaces, or several
    # words with no flags that are not a fingeronit command ("find my hyatt number").
    words=0
    if [[ "$#" -gt 1 ]]; then
      words=1
      for a in "$@"; do [[ "$a" == -* ]] && words=0; done
      case "$1" in
        find) ;;
        help|status|clean-old|clean|login|ask|draft|sent|nl|desk|session|seal-live|doctor|version|export|run|destroy|menu|setup) words=0 ;;
      esac
    fi
    if [[ "$1" == *" "* || "$words" -eq 1 ]]; then
      "$fo" setup --build
      exec "$fo" nl "$*"
    fi
    exec "$fo" "$@"
    ;;
esac
