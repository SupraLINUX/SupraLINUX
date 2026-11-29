#!/usr/bin/env bash
set -euo pipefail
out=$(realpath -m "$1")
mkdir -p "$out"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
bash tools/guest-publication-lab/build.sh "$work"
cp "$work/kernel-version.txt" "$out/"
sha256sum "$work/root.raw" "$work/esp.raw" > "$work/input.sha256"
# Read-only diagnostic of every observed entry. Retain bytes and exact
# listing on failure rather than a bare cmp EOF. No host mount or repair.
inspect() {
    local disk=$1 name=$2 expect_candidate=$3 dir="$out/$2"
    mkdir "$dir"
    mdir -a -i "$disk" ::/loader/entries > "$dir/entries.txt" 2>&1
    mtype -i "$disk" ::/loader/entries/supra-previous.conf > "$dir/previous.conf" 2>"$dir/previous.stderr"
    cmp "$dir/previous.conf" "$work/stage/lab/previous.conf"
    if [[ "$expect_candidate" = yes ]]; then
        mtype -i "$disk" ::/loader/entries/supra-candidate+2.conf > "$dir/candidate.conf" 2>"$dir/candidate.stderr"
        cmp "$dir/candidate.conf" "$work/stage/lab/candidate.conf"
    else
        if mtype -i "$disk" ::/loader/entries/supra-candidate+2.conf > "$dir/candidate.conf" 2>"$dir/candidate.stderr"; then
            echo "Unexpected visible candidate at $name" >&2
            return 1
        fi
    fi
    sha256sum "$dir/"*.conf > "$dir/hashes.txt"
}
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
    visible=no
    if [[ "$phase" = after ]]; then visible=yes; fi
    inspect "$lab/esp.raw" "$phase-offline" "$visible"
    bash tools/system-lab/rootfs_kvm_access.sh "$out/recover-$phase-kvm.txt"
    timeout 180 qemu-system-x86_64 "${args[@]}" -append "$cmd supra_phase=recover-$phase" 2>&1 | tee "$out/recover-$phase.log"
    inspect "$lab/esp.raw" "recover-$phase-offline" yes
done
sha256sum -c "$work/input.sha256"
python3 tools/guest-publication-lab/drive.py verify "$out" "$work/stage/lab"
