#!/bin/sh
# Run inside a disposable Debian or Ubuntu guest with sudo and fresh APT indexes.
set -eu
if [ "$#" -ne 2 ]; then
    echo "Usage: sh tests/apt-converge.sh INVENTORY HOST" >&2
    exit 2
fi
log=$(mktemp)
trap 'rm -f "$log"' EXIT
run() {
    ANSIBLE_NOCOLOR=1 ansible-playbook -i "$1" playbooks/packages.yml --limit "$2" \
        -e apt_packages_profile=terminal -e apt_packages_apply=true >"$log" 2>&1 || {
        cat "$log"
        exit 1
    }
    cat "$log"
}
run "$1" "$2"
grep -Eq 'changed=1[[:space:]]+unreachable=0[[:space:]]+failed=0' "$log"
run "$1" "$2"
grep -Eq 'changed=0[[:space:]]+unreachable=0[[:space:]]+failed=0' "$log"
