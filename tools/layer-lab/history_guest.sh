#!/usr/bin/env bash
# Disposable guest only. Check actual root and firmware before journal operations.
set -Eeuo pipefail
export LC_ALL=C
rt=$1
grep -qw supra_history_lab=1 /proc/cmdline
grep -qw systemd.gpt_auto=0 /proc/cmdline
test "$(lsblk -dn -o PTTYPE /dev/vda)" = gpt
test "$(lsblk -dn -o PARTTYPE /dev/vda1)" = c12a7328-f81f-11d2-ba4b-00a0c93ec93b
role=$(cat /etc/supra-lab-deployment)
case "$role" in staged|layer|layer-next) ;; *) exit 1 ;; esac
test "$(findmnt -n -o FSROOT /)" = "/immutable/$role"
test "$(findmnt -n -o FSTYPE /)" = btrfs
test "$(findmnt -n --nofsroot -o SOURCE /)" = /dev/vda2
test "$(btrfs property get -ts / ro)" = ro=true
test "$(blkid -s LABEL -o value /dev/vda1)" = SUPRA_ESP
test "$(blkid -s LABEL -o value /dev/vdb)" = SUPRA_LAB_STATE
test "$(cat /sys/firmware/efi/fw_platform_size)" = 64
test "$(systemctl show -p LoadState --value systemd-bless-boot.service)" = masked
test "$(systemctl show -p NFailedUnits --value)" = 0
pacman -Q | sha256sum -c /etc/supra-lab-inventory.sha256
inventory=$(cut -d' ' -f1 /etc/supra-lab-inventory.sha256)
for path in /usr /etc /boot /var/lib/pacman; do
    if err=$(touch "$path/.supra-history-ro" 2>&1); then exit 1; fi
    grep -Fq 'Read-only file system' <<< "$err"
done
for domain in home logs cache systemd tmp; do
    case "$domain" in home) path=/home;; logs) path=/var/log;; cache) path=/var/cache;; systemd) path=/var/lib/systemd;; tmp) path=/var/tmp;; esac
    test "$(findmnt -n -o FSROOT --mountpoint "$path")" = "/$domain"
    test "$(findmnt -n --nofsroot -o SOURCE --mountpoint "$path")" = /dev/vdb
    findmnt -n -o VFS-OPTIONS --mountpoint "$path" | tr ',' '\n' | grep -Fx rw
done
if findmnt -rn -S /dev/vda1; then exit 1; fi
mount -t btrfs -o subvolid=5,rw,nosuid,nodev,noexec /dev/vdb "$rt/state"
mount -t vfat -o rw,nosuid,nodev,noexec /dev/vda1 "$rt/esp"
cleanup() {
    if mountpoint -q "$rt/dev/null"; then umount "$rt/dev/null"; fi
    if mountpoint -q "$rt/tmp"; then umount "$rt/tmp"; fi
    umount "$rt/esp"
    umount "$rt/state"
}
trap cleanup EXIT
# gpgv's private temporary working directory is not on the read-only
# runtime or persistent state. Expose only the null device it needs.
mount -t tmpfs -o rw,nosuid,nodev,noexec,mode=1777 tmpfs "$rt/tmp"
mount --bind /dev/null "$rt/dev/null"
test "$(findmnt -n --nofsroot -o SOURCE --mountpoint "$rt/state")" = /dev/vdb
test "$(findmnt -n -o SOURCE --mountpoint "$rt/esp")" = /dev/vda1
cmp "$rt/esp/vmlinuz-linux-lts" /boot/vmlinuz-linux-lts
cmp "$rt/esp/initramfs-linux-lts.img" /boot/initramfs-linux-lts.img
efi=/sys/firmware/efi/efivars
guid=4a67b082-0a4c-41cf-b6c7-440b29bb8c4f
decode() { tail -c +5 "$1" | iconv -f UTF-16LE -t UTF-8 | tr -d '\000' | tr '\\' '/'; }
selected=$(decode "$efi/LoaderEntrySelected-$guid")
count=none
if [[ -e "$efi/LoaderBootCountPath-$guid" ]]; then count=$(decode "$efi/LoaderBootCountPath-$guid"); fi
export SYSTEMD_ESP_PATH="$rt/esp"
bless=/usr/lib/systemd/systemd-bless-boot
status=$("$bless" status)
journal() { chroot "$rt" /usr/bin/python3 -B /lab/history_guest.py "$role" "$selected" "$count" "$1" "$inventory" "$2" 3>/dev/ttyS0 4<"$efi"; }
journal "$status" observe
if [[ "$role:$count:$status" = layer:/loader/entries/supra-history-b+1-1.conf:indeterminate ]]; then
    "$bless" good
    test "$("$bless" status)" = good
    printf '%s\n' SUPRA_HISTORY_NATIVE_GOOD > /dev/ttyS0
    journal good confirm
fi
sync
printf '%s\n' SUPRA_HISTORY_READY > /dev/ttyS0
