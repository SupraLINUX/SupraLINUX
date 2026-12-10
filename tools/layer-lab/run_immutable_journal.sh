#!/usr/bin/env bash
# Actual Arch kernel, frozen immutable root and native UEFI selection.
# The attached Python transport is readonly lab tooling, not installed.
set -euo pipefail
work=$(realpath "$1")
out=$(realpath "$2")
source="$work/layer/immutable"
lab="$source/arch-journal"
mkdir "$lab"
bash tools/guest-publication-lab/build.sh "$lab" runtime-only
install -m 0644 tools/layer-lab/arch_journal_guest.py "$lab/stage/lab/"
install -m 0644 tools/deploy-lab/{deployment_history,deployment_status,deployment_admission,deployment_transaction,boot_observation}.py "$lab/stage/lab/"
install -m 0644 tools/config-lab/{configuration_merge,generation_contract,generation_migration,generation_publication}.py "$lab/stage/lab/"
install -m 0644 tools/layer-lab/{arch_journal_generation,arch_journal_generation_fault,arch_journal_assessment}.py "$lab/stage/lab/"
for scenario in before after reject bless-crash rollback-crash generation-after generation-reject generation-before generation-bless-crash generation-rollback-crash generation-fault-missing generation-fault-identity generation-fault-database generation-fault-config generation-assess-healthy generation-assess-database generation-auto-healthy generation-auto-database generation-auto-bless-crash; do
    mode=$scenario
    generation_arg=
    fault=
    expected=
    rm -f -- "$lab/stage/lab/generation-fault"
    if [[ "$scenario" = generation-* ]]; then
        mode="${scenario#generation-}"
        generation_arg=' supra_journal_generation=1'
        if [[ "$scenario" = generation-assess-* || "$scenario" = generation-auto-* ]]; then
            mode=assess
            expected=after
            if [[ "$scenario" = generation-auto-bless-crash ]]; then expected=bless-crash; fi
            if [[ "$scenario" = generation-assess-database || "$scenario" = generation-auto-database ]]; then
                fault=database
                expected=reject
                generation_arg+=" supra_generation_fault=$fault"
                printf '%s\n' "$fault" > "$lab/stage/lab/generation-fault"
            fi
        elif [[ "$scenario" = generation-fault-* ]]; then
            mode=reject
            fault="${scenario#generation-fault-}"
            generation_arg+=" supra_generation_fault=$fault"
            printf '%s\n' "$fault" > "$lab/stage/lab/generation-fault"
        fi
        printf '1\n' > "$lab/stage/lab/generation-enabled"
        python3 - "$out" "$lab/stage/lab/generation-inventories.json" <<'PY'
import hashlib,json,sys
from pathlib import Path
out,target=map(Path,sys.argv[1:])
names={"staged":"rootfs-layer-base-before.txt","layer":"rootfs-layer-layer-installed.txt"}
target.write_text(json.dumps({role:hashlib.sha256((out/name).read_bytes()).hexdigest() for role,name in names.items()},sort_keys=True)+"\n")
PY
    fi
    expected=${expected:-$mode}
    case_dir="$lab/$scenario"
    mkdir "$case_dir"
    cp --reflink=auto --sparse=always "$source/uefi/disk.raw" "$case_dir/disk.raw"
    cp --reflink=auto --sparse=always "$source/uefi-state.raw" "$case_dir/state.raw"
    cp "$source/uefi/esp.fat" "$case_dir/esp.fat"
    for role in staged layer; do
        version=1
        phase=journal-previous
        name=previous
        if [[ "$role" = layer ]]; then version=2; phase=journal-trial; name=candidate; fi
        bless_flag=systemd.mask=systemd-bless-boot.service
        if [[ "$scenario" = generation-auto-* && "$role" = layer ]]; then
            bless_flag=supra_generation_auto=1
            if [[ "$scenario" = generation-auto-bless-crash ]]; then
                bless_flag+=" supra_generation_auto_interrupt=1"
            fi
        fi
        cat > "$lab/stage/lab/$name.conf" <<CONF
title SupraLINUX journal $role
sort-key supra
version $version
linux /vmlinuz-linux-lts
initrd /initramfs-linux-lts.img
options systemd.gpt_auto=0 root=LABEL=SUPRA_BTRFS_ROOT rootfstype=btrfs rootflags=subvol=immutable/$role ro console=ttyS0 systemd.unit=multi-user.target systemd.mask=serial-getty@ttyS0.service $bless_flag supra_immutable_boot=1 supra_immutable_uefi=1 supra_immutable_journal=1 supra_journal_fault=$mode supra_immutable_phase=$phase$generation_arg
CONF
    done
    cp "$lab/stage/lab/"{previous,candidate}.conf "$case_dir/"
    if [[ -n "$generation_arg" ]]; then cp "$lab/stage/lab/generation-inventories.json" "$case_dir/"; fi
    printf '%s\n' "$mode" > "$lab/stage/lab/mode"
    mcopy -o -i "$case_dir/esp.fat" "$case_dir/previous.conf" ::/loader/entries/supra-immutable-staged.conf
    printf 'default supra-immutable-*\ntimeout 0\neditor no\nauto-entries no\nauto-firmware no\n' > "$case_dir/loader.conf"
    mcopy -o -i "$case_dir/esp.fat" "$case_dir/loader.conf" ::/loader/loader.conf
    for name in vmlinuz-linux-lts initramfs-linux-lts.img; do
        mcopy -i "$case_dir/esp.fat" "::/$name" "$case_dir/$name"
    done
    python3 - "$case_dir" "$lab/stage/lab/assets.json" <<'PY'
import hashlib,json,sys
from pathlib import Path
d=Path(sys.argv[1])
assets={}
for name in ("vmlinuz-linux-lts","initramfs-linux-lts.img"):
    with (d/name).open("rb") as f: assets[name]=hashlib.file_digest(f,"sha256").hexdigest()
Path(sys.argv[2]).write_text(json.dumps(assets,sort_keys=True)+"\n")
PY
    cp "$lab/stage/lab/assets.json" "$case_dir/"
    truncate -s 512M "$case_dir/runtime.raw"
    mke2fs -q -F -t ext4 -L SUPRA_JOURNAL_RT -d "$lab/stage" "$case_dir/runtime.raw"
    sha256sum "$case_dir/runtime.raw" > "$case_dir/runtime.sha256"
    # Only initial ESP installation from host. No further host writes.
    dd if="$case_dir/esp.fat" of="$case_dir/disk.raw" bs=1M seek=1 conv=notrunc status=none
    cp /usr/share/OVMF/OVMF_VARS_4M.fd "$case_dir/vars.fd"
    prefix="$out/rootfs-arch-journal-$scenario"
    args=(-accel kvm -machine q35 -cpu host -m 2048 -smp 2 -display none -monitor none -serial stdio -nic none -no-reboot
        -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd
        -drive "if=pflash,format=raw,file=$case_dir/vars.fd"
        -drive "if=none,id=target,format=raw,file=$case_dir/disk.raw,cache=none"
        -device virtio-blk-pci,drive=target,addr=0x5,bootindex=1
        -drive "if=none,id=state,format=raw,file=$case_dir/state.raw,cache=none"
        -device virtio-blk-pci,drive=state,addr=0x6
        -drive "if=none,id=runtime,format=raw,file=$case_dir/runtime.raw,readonly=on"
        -device virtio-blk-pci,drive=runtime,addr=0x7)
    inspect() {
        local phase=$1 candidate=$2 img="$case_dir/disk.raw@@1048576"
        mdir -a -i "$img" ::/loader/entries/ | tee "$prefix-$phase-entries.txt"
        mtype -i "$img" ::/loader/loader.conf | cmp - "$case_dir/loader.conf"
        mtype -i "$img" ::/loader/entries/supra-immutable-staged.conf | cmp - "$case_dir/previous.conf"
        if [[ "$candidate" = none ]]; then
            if mtype -i "$img" ::/loader/entries/supra-immutable-layer+2.conf >/dev/null 2>&1; then exit 1; fi
        else
            mtype -i "$img" "::/loader/entries/$candidate" | cmp - "$case_dir/candidate.conf"
        fi
    }
    inspect initial none
    bash tools/system-lab/rootfs_kvm_access.sh "$prefix-interrupt-kvm.txt"
    python3 tools/layer-lab/arch_journal_evidence.py interrupt "$mode" "$prefix" qemu-system-x86_64 "${args[@]}"
    if [[ "$mode" = before ]]; then
        inspect interrupted none
        bash tools/system-lab/rootfs_kvm_access.sh "$prefix-recover-kvm.txt"
        timeout 240 qemu-system-x86_64 "${args[@]}" 2>&1 | tee "$prefix-recover-console.log"
        inspect recovered supra-immutable-layer+2.conf
    else
        inspect interrupted supra-immutable-layer+2.conf
    fi
    if [[ "$expected" = reject || "$expected" = rollback-crash ]]; then
        phases=(trial exhausted fallback persist)
        if [[ "$mode" = rollback-crash ]]; then phases=(trial exhausted rollback-interrupted fallback persist); fi
    else
        phases=(trial persist)
        if [[ "$expected" = bless-crash ]]; then phases=(bless-interrupted recover-confirm persist); fi
    fi
    for phase in "${phases[@]}"; do
        bash tools/system-lab/rootfs_kvm_access.sh "$prefix-$phase-kvm.txt"
        if [[ "$phase" = bless-interrupted ]]; then
            python3 tools/layer-lab/arch_journal_evidence.py interrupt-bless "$expected" "$prefix" qemu-system-x86_64 "${args[@]}"
        elif [[ "$phase" = rollback-interrupted ]]; then
            python3 tools/layer-lab/arch_journal_evidence.py interrupt-rollback "$mode" "$prefix" qemu-system-x86_64 "${args[@]}"
        else
            timeout 240 qemu-system-x86_64 "${args[@]}" 2>&1 | tee "$prefix-$phase-console.log"
        fi
        candidate=supra-immutable-layer.conf
        if [[ "$expected" = reject || "$expected" = rollback-crash ]]; then
            candidate=supra-immutable-layer+0-2.conf
            if [[ "$phase" = trial ]]; then candidate=supra-immutable-layer+1-1.conf; fi
        fi
        inspect "$phase" "$candidate"
    done
    sha256sum -c "$case_dir/runtime.sha256"
    sgdisk --verify "$case_dir/disk.raw" | tee "$prefix-gpt.txt"
    python3 tools/layer-lab/arch_journal_evidence.py verify "$expected" "$prefix" "$case_dir" "$mode"
    if [[ -n "$generation_arg" ]]; then
        if [[ "$mode" = assess ]]; then
            automatic=0
            if [[ "$scenario" = generation-auto-* ]]; then automatic=1; fi
            python3 tools/layer-lab/arch_journal_assessment_evidence.py "$expected" "$prefix" "$case_dir" "$automatic"
        elif [[ -n "$fault" ]]; then
            python3 tools/layer-lab/arch_journal_generation_fault_evidence.py "$fault" "$prefix" "$case_dir"
        else
            python3 tools/layer-lab/arch_journal_generation_evidence.py "$mode" "$prefix" "$case_dir"
        fi
        # Only the new, private case copies; all evidence retained.
        rm -- "$case_dir/disk.raw" "$case_dir/state.raw" "$case_dir/runtime.raw"
    fi
done
sha256sum -c "$out/rootfs-layer-checkpoint.sha256"
