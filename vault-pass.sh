#!/bin/sh
# Prints the Ansible Vault password stored in the macOS Keychain.
# Store it once with:  security add-generic-password -a "$USER" -s nassible-vault -w
exec security find-generic-password -a "$USER" -s nassible-vault -w
