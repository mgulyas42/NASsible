#!/bin/sh
# Prints the Ansible Vault password (ansible.cfg: vault_password_file).
#
# macOS: read from the Keychain. Store it once with:
#   security add-generic-password -a "$USER" -s nassible-vault -w
#
# Linux: read from the kernel keyring (package keyutils), which lives only in
# memory. Enter it once after each reboot, in your own terminal:
#   ./vault-pass.sh unlock [hours]    # prompts; optionally forgets after [hours]
#   ./vault-pass.sh lock              # forgets it now
# While unlocked, any process running as your user can read it.

set -eu
key=nassible-vault

if [ "$(uname -s)" = "Darwin" ]; then
  exec security find-generic-password -a "$USER" -s "$key" -w
fi

if ! command -v keyctl >/dev/null 2>&1; then
  echo "vault-pass.sh: keyctl not found, install the keyutils package" >&2
  exit 1
fi

case "${1:-}" in
  unlock)
    hours=${2:-}
    case "$hours" in
      *[!0-9]* | 0*) echo "vault-pass.sh: hours must be a positive whole number" >&2; exit 2 ;;
    esac
    if [ -t 0 ]; then
      trap 'stty echo' EXIT
      trap 'exit 130' INT TERM
      stty -echo
      printf 'Vault password: ' >&2
    fi
    IFS= read -r pass || [ -n "$pass" ]
    if [ -t 0 ]; then echo >&2; fi
    if [ -z "$pass" ]; then
      echo "vault-pass.sh: empty password, nothing stored" >&2
      exit 1
    fi
    id=$(printf '%s' "$pass" | keyctl padd user "$key" @u)
    # Let every session of this user read the key, not only the one that added it
    keyctl setperm "$id" 0x3f0b0000
    if [ -n "$hours" ]; then keyctl timeout "$id" $((hours * 3600)); fi
    echo "vault-pass.sh: unlocked" >&2
    ;;
  lock)
    if id=$(keyctl search @u user "$key" 2>/dev/null); then
      keyctl unlink "$id" @u
    fi
    echo "vault-pass.sh: locked" >&2
    ;;
  "")
    if ! id=$(keyctl search @u user "$key" 2>/dev/null); then
      echo "vault-pass.sh: vault is locked, run: ./vault-pass.sh unlock" >&2
      exit 1
    fi
    keyctl pipe "$id"
    ;;
  *)
    echo "usage: vault-pass.sh [unlock [hours] | lock]" >&2
    exit 2
    ;;
esac
