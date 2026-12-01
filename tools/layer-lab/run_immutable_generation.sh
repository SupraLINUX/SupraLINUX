#!/usr/bin/env bash
# Independent actual Arch direct-kernel fixture, private QEMU images only.
# Host selects roles explicitly; not autonomous firmware rollback.
set -euo pipefail
work=$(realpath "$1")
out=$(realpath "$2")
source="$work/layer/immutable"
lab="$source/generation"
mkdir "$lab"
sha256sum "$source/root.qcow2" "$source/state.raw" > "$out/rootfs-generation-source.sha256"
bash tools/guest-publication-lab/build.sh "$lab" runtime-only
install -m 0644 tools/config-lab/{configuration_merge,generation_contract,generation_migration,generation_publication}.py "$lab/stage/lab/"
install -m 0644 tools/layer-lab/arch_generation_guest.py "$lab/stage/lab/"
python3 tools/layer-lab/arch_generation_evidence.py identities "$out/rootfs-generation-source.sha256" "$out/rootfs-layer-base-before.txt" "$out/rootfs-layer-layer-installed.txt" "$lab/stage/lab/identities.json"
cp "$lab/stage/lab/identities.json" "$out/rootfs-generation-identities.json"
truncate -s 512M "$lab/runtime.raw"
mke2fs -q -F -t ext4 -L SUPRA_GENERATION_RT -d "$lab/stage" "$lab/runtime.raw"
sha256sum "$lab/runtime.raw" > "$out/rootfs-generation-runtime.sha256"
for mode in before after; do
    case_dir="$lab/$mode"
    mkdir "$case_dir"
    qemu-img create -q -f qcow2 -F qcow2 -b "$source/root.qcow2" "$case_dir/root.qcow2"
    cp --reflink=auto --sparse=always "$source/state.raw" "$case_dir/state.raw"
    prefix="$out/rootfs-arch-generation-$mode"
    args=(-accel kvm -machine q35 -cpu host -m 2048 -smp 2 -display none -monitor none -serial stdio -nic none -no-reboot
          -kernel "$work/target-kernel" -initrd "$work/target-initrd"
          -drive "file=$case_dir/root.qcow2,format=qcow2,if=virtio,index=0,cache=none"
          -drive "file=$case_dir/state.raw,format=raw,if=virtio,index=1,cache=none"
          -drive "file=$lab/runtime.raw,format=raw,if=virtio,index=2,readonly=on")
    cmdline() {
        printf '%s' "root=LABEL=SUPRA_BTRFS_ROOT rootfstype=btrfs rootflags=subvol=immutable/$1 ro console=ttyS0 systemd.unit=multi-user.target systemd.mask=serial-getty@ttyS0.service supra_immutable_boot=1 supra_immutable_generation=1 supra_generation_mode=$mode supra_immutable_phase=generation-$2"
    }
    bash tools/system-lab/rootfs_kvm_access.sh "$prefix-prepare-kvm.txt"
    python3 tools/layer-lab/arch_generation_evidence.py interrupt "$prefix" qemu-system-x86_64 "${args[@]}" -append "$(cmdline staged prepare)"
    phases=(recover)
    if [[ "$mode" = after ]]; then phases+=(trial return revisit); fi
    for phase in "${phases[@]}"; do
        role=staged
        if [[ "$phase" = trial || "$phase" = revisit ]]; then role=layer; fi
        bash tools/system-lab/rootfs_kvm_access.sh "$prefix-$phase-kvm.txt"
        timeout 240 qemu-system-x86_64 "${args[@]}" -append "$(cmdline "$role" "$phase")" 2>&1 | tee "$prefix-$phase-console.log"
    done
    qemu-img check "$case_dir/root.qcow2" | tee "$prefix-image-check.txt"
    sha256sum -c "$out/rootfs-generation-source.sha256"
    sha256sum -c "$out/rootfs-generation-runtime.sha256"
    python3 tools/layer-lab/arch_generation_evidence.py verify "$mode" "$prefix" "$out/rootfs-generation-identities.json"
    rm -- "$case_dir/root.qcow2" "$case_dir/state.raw"
done
