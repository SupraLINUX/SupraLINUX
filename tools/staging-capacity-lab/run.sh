#!/usr/bin/env bash
# No host mount: scratch raw images only, networkless private KVM.
set -euo pipefail
out=$(realpath -m "$1")
mkdir -p "$out"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
bash tools/guest-publication-lab/build.sh "$work" staging-capacity
truncate -s 512M "$work/staging.raw"
mkfs.btrfs -q -L SUPRA_CAP_STAGE "$work/staging.raw"
sha256sum "$work/root.raw" > "$work/root.sha256"
cp "$work/kernel-version.txt" "$out/"
bash tools/system-lab/rootfs_kvm_access.sh "$out/kvm.txt"
timeout --kill-after=5 180 qemu-system-x86_64 -accel kvm -machine q35 -cpu host -m 1024 -smp 2 -display none -monitor none -serial stdio -nic none -no-reboot \
    -kernel "$work/vmlinuz" -initrd "$work/initrd.img" \
    -append 'root=/dev/vda rootfstype=ext4 ro console=ttyS0 init=/supra-init supra_staging_capacity=1' \
    -drive "file=$work/root.raw,format=raw,if=virtio,index=0,readonly=on" \
    -drive "file=$work/staging.raw,format=raw,if=virtio,index=1,cache=none" 2>&1 | tee "$out/console.log"
sha256sum -c "$work/root.sha256"
python3 tools/staging-capacity-lab/evidence.py "$out"
