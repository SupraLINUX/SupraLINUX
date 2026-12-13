#!/usr/bin/env bash
# Disposable runner only: scoped ACL, with bounded retry for udev resets.
set -euo pipefail
out="$1"
{
    echo "Before:"
    id
    if [[ ! -c /dev/kvm ]]; then
        echo "SUPRA_KVM_ACCESS=BLOCKED device absent"
        exit 1
    fi
    stat -c '%A %U:%G %t:%T' /dev/kvm
    getfacl -p /dev/kvm
    # On GitHub-hosted runners, make the user-specific ownership durable
    # across udev events. Never grant world access, run QEMU as root, or
    # install a persistent rule on self-hosted machines.
    if [[ "${GITHUB_ACTIONS:-}" = true && "${RUNNER_ENVIRONMENT:-}" = github-hosted ]]; then
        uid=$(id -u)
        test "$uid" -gt 0
        rule=/run/udev/rules.d/99-supra-ci-kvm.rules
        wanted=$(printf 'KERNEL=="kvm", SUBSYSTEM=="misc", OWNER:="%s", GROUP:="kvm", MODE:="0660"' "$uid")
        (
            flock -x 9
            if [[ ! -f "$rule" ]] || [[ "$(cat "$rule")" != "$wanted" ]]; then
                sudo mkdir -p /run/udev/rules.d
                printf '%s\n' "$wanted" | sudo tee "$rule" >/dev/null
                sudo udevadm control --reload-rules
                sudo udevadm trigger --action=change --subsystem-match=misc --sysname-match=kvm
                sudo udevadm settle --timeout=10
            fi
        ) 9>"${RUNNER_TEMP:-/tmp}/supra-ci-kvm.lock"
    fi
    for attempt in 1 2 3 4 5; do
        echo "Attempt $attempt:"
        sudo udevadm settle --timeout=10
        sudo setfacl -m "u:$(id -un):rw" /dev/kvm
        stat -c '%A %U:%G %t:%T' /dev/kvm
        getfacl -p /dev/kvm
        if python3 - <<'PY'
import os
import fcntl
import sys
try:
    fd = os.open("/dev/kvm", os.O_RDWR | os.O_CLOEXEC)
except PermissionError as exc:
    print(f"Transient KVM access failure: {exc}", file=sys.stderr)
    sys.exit(75)
try:
    version = fcntl.ioctl(fd, 0xAE00, 0)  # KVM_GET_API_VERSION
    if version != 12:
        raise RuntimeError(f"Unexpected KVM API {version}")
    print(f"KVM API {version} available")
finally:
    os.close(fd)
PY
        then
            echo "SUPRA_KVM_ACCESS=PASS"
            exit 0
        else
            rc=$?
            if [[ "$rc" != 75 ]]; then
                echo "SUPRA_KVM_ACCESS=INFRA_INVALID ioctl/open"
                exit "$rc"
            fi
        fi
        sleep 1
    done
    echo "SUPRA_KVM_ACCESS=INFRA_INVALID permission retries exhausted"
    exit 1
} 2>&1 | tee "$out"
