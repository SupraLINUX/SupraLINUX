#!/usr/bin/env bash
set -euo pipefail
out=$(realpath -m "$1")
mkdir -p "$out"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
bash tools/guest-publication-lab/build.sh "$work"
cp "$work/kernel-version.txt" "$out/"
sha256sum "$work/root.raw" "$work/esp.raw" > "$work/input.sha256"
for phase in before after; do
    lab="$work/$phase"
    mkdir "$lab"
    cp --reflink=auto --sparse=always "$work/esp.raw" "$lab/esp.raw"
    truncate -s 256M "$lab/state.raw"
    mkfs.btrfs -q -L SUPRA_PUB_STATE "$lab/state.raw"
    args=(-accel kvm -machine q35 -cpu host -m 1024 -smp 2 -display none -monitor none -serial stdio -nic none -no-reboot
        -kernel "$work/vmlinuz" -initrd "$work/initrd.img"
        -drive "file=$work/root.raw,format=raw,if=virtio,index=0,readonly=on"
        -drive "file=$lab/state.raw,format=raw,if=virtio,index=1,cache=none"
        -drive "file=$lab/esp.raw,format=raw,if=virtio,index=2,cache=none")
    cmd='root=/dev/vda rootfstype=ext4 ro console=ttyS0 init=/supra-init supra_guest_publication=1'
    bash tools/system-lab/rootfs_kvm_access.sh "$out/$phase-kvm.txt"
    python3 tools/guest-publication-lab/drive.py "$phase" "$out" qemu-system-x86_64 "${args[@]}" -append "$cmd supra_phase=$phase"
    mtype -i "$lab/esp.raw" ::/loader/entries/supra-previous.conf | cmp - "$work/stage/lab/previous.conf"
    if [[ "$phase" = before ]]; then
        if mtype -i "$lab/esp.raw" ::/loader/entries/supra-candidate+2.conf > /dev/null 2>&1; then exit 1; fi
    else
        mtype -i "$lab/esp.raw" ::/loader/entries/supra-candidate+2.conf | cmp - "$work/stage/lab/candidate.conf"
    fi
    bash tools/system-lab/rootfs_kvm_access.sh "$out/recover-$phase-kvm.txt"
    timeout 180 qemu-system-x86_64 "${args[@]}" -append "$cmd supra_phase=recover-$phase" 2>&1 | tee "$out/recover-$phase.log"
    mtype -i "$lab/esp.raw" ::/loader/entries/supra-previous.conf | cmp - "$work/stage/lab/previous.conf"
    mtype -i "$lab/esp.raw" ::/loader/entries/supra-candidate+2.conf | cmp - "$work/stage/lab/candidate.conf"
done
sha256sum -c "$work/input.sha256"
python3 tools/guest-publication-lab/drive.py verify "$out" "$work/stage/lab"
