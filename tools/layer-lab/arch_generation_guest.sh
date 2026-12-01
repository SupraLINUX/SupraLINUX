#!/usr/bin/env bash
# Private direct-boot Arch fixture only; invoked after all immutable checks.
set -Eeuo pipefail
export LC_ALL=C
grep -qw supra_immutable_generation=1 /proc/cmdline
if grep -qw supra_immutable_uefi=1 /proc/cmdline; then exit 1; fi
test "$(blkid -s LABEL -o value /dev/vdc)" = SUPRA_GENERATION_RT
test "$(blockdev --getro /dev/vdc)" = 1
test "$(blkid -s LABEL -o value /dev/vdb)" = SUPRA_LAB_STATE
if findmnt -rn -S /dev/vdc; then exit 1; fi
role=$(cat /etc/supra-lab-deployment)
phase=
mode=
for arg in $(cat /proc/cmdline); do
    case "$arg" in
        supra_immutable_phase=generation-*) test -z "$phase"; phase="${arg#supra_immutable_phase=generation-}" ;;
        supra_generation_mode=*) test -z "$mode"; mode="${arg#supra_generation_mode=}" ;;
    esac
done
case "$mode" in before|after) ;; *) exit 1 ;; esac
case "$phase:$role" in prepare:staged|recover:staged|trial:layer|return:staged|revisit:layer) ;; *) exit 1 ;; esac
inventory=$(cut -d' ' -f1 /etc/supra-lab-inventory.sha256)
[[ "$inventory" =~ ^[a-f0-9]{64}$ ]]
rt=$(mktemp -d /run/supra-generation.XXXXXX)
cleanup() {
    if mountpoint -q "$rt/state"; then umount "$rt/state"; fi
    if mountpoint -q "$rt"; then umount "$rt"; fi
    rmdir "$rt"
}
trap cleanup EXIT
mount -t ext4 -o ro,nosuid,nodev /dev/vdc "$rt"
mount -t btrfs -o subvolid=5,rw,nosuid,nodev,noexec /dev/vdb "$rt/state"
test "$(findmnt -n --nofsroot -o SOURCE --mountpoint "$rt/state")" = /dev/vdb
test "$(findmnt -n -o FSTYPE --mountpoint "$rt/state")" = btrfs
chroot "$rt" /usr/bin/python3 -B /lab/arch_generation_guest.py "$mode" "$phase" "$role" "$inventory" 3>/dev/ttyS0
cleanup
trap - EXIT
printf '%s\n' SUPRA_ARCH_GENERATION_READY > /dev/ttyS0
