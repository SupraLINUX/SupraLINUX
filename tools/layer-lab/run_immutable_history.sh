#!/usr/bin/env bash
# Clone once; all later ESP publications/renames are guest/native operations.
set -euo pipefail
work=$(realpath "$1")
out=$(realpath "$2")
source="$work/layer/immutable"
mode=${3:-normal}
case "$mode" in
    normal) suffix=; phases=(publish-b trial-b publish-c trial-c exhausted-c rollback-c persist-b);;
    recovery) suffix=-recovery; phases=(publish-b trial-b persist-b);;
    *) exit 1;;
esac
lab="$source/history$suffix"
prefix="$out/rootfs-history$suffix"
mkdir "$lab"
bash tools/guest-publication-lab/build.sh "$lab" signed-history
if [[ "$mode" = recovery ]]; then printf '1\n' > "$lab/stage/lab/signed-recovery"; fi
install -m 0644 tools/deploy-lab/{deployment_history,deployment_status,deployment_admission,boot_observation,deployment_transaction,native_identity,release_identity,publication_capacity}.py "$lab/stage/lab/"
install -m 0644 tools/layer-lab/{history_guest.sh,history_guest.py,history_negative.py,history_capacity.py} "$lab/stage/lab/"
cp --reflink=auto --sparse=always "$source/uefi/disk.raw" "$lab/disk.raw"
cp --reflink=auto --sparse=always "$source/uefi-state.raw" "$lab/state.raw"
cp "$source/uefi/esp.fat" "$lab/esp.fat"
for spec in 'staged:a:1' 'layer:b:2' 'layer-next:c:3'; do
    IFS=: read -r role name version <<< "$spec"
    cat > "$lab/stage/lab/$role.conf" <<CONF
title SupraLINUX history $name
sort-key supra-history
version $version
linux /vmlinuz-linux-lts
initrd /initramfs-linux-lts.img
options systemd.gpt_auto=0 root=LABEL=SUPRA_BTRFS_ROOT rootfstype=btrfs rootflags=subvol=immutable/$role ro console=ttyS0 systemd.unit=multi-user.target systemd.mask=serial-getty@ttyS0.service systemd.mask=systemd-bless-boot.service supra_history_lab=1
CONF
    cp "$lab/stage/lab/$role.conf" "$lab/"
done
python3 - "$out" "$lab" <<'PY'
import hashlib,json,sys
from pathlib import Path
out,lab=map(Path,sys.argv[1:])
names={"staged":"rootfs-layer-base-before.txt","layer":"rootfs-layer-layer-installed.txt","layer-next":"rootfs-layer-layer-installed.txt"}
data={k:hashlib.sha256((out/v).read_bytes()).hexdigest() for k,v in names.items()}
(lab/"inventories.json").write_text(json.dumps(data,sort_keys=True)+"\n")
PY
cp "$lab/inventories.json" "$lab/stage/lab/"
# Sign exact bytes from this isolated ESP and the frozen package inventories.
# No private signing material is placed in the guest or evidence.
mcopy -i "$lab/esp.fat" ::/vmlinuz-linux-lts "$lab/kernel"
mcopy -i "$lab/esp.fat" ::/initramfs-linux-lts.img "$lab/initrd"
python3 tools/layer-lab/prepare_history_releases.py "$out" "$lab" "rootfs-history$suffix"
mdel -i "$lab/esp.fat" ::/loader/entries/supra-immutable-staged.conf
mcopy -i "$lab/esp.fat" "$lab/staged.conf" ::/loader/entries/supra-history-a.conf
printf 'default supra-history-*\ntimeout 0\neditor no\nauto-entries no\nauto-firmware no\n' > "$lab/loader.conf"
mcopy -o -i "$lab/esp.fat" "$lab/loader.conf" ::/loader/loader.conf
dd if="$lab/esp.fat" of="$lab/disk.raw" bs=1M seek=1 conv=notrunc status=none
truncate -s 512M "$lab/runtime.raw"
mke2fs -q -F -t ext4 -L SUPRA_HIST_RT -d "$lab/stage" "$lab/runtime.raw"
sha256sum "$lab/runtime.raw" > "$lab/runtime.sha256"
cp /usr/share/OVMF/OVMF_VARS_4M.fd "$lab/vars.fd"
for phase in "${phases[@]}"; do
    bash tools/system-lab/rootfs_kvm_access.sh "$prefix-$phase-kvm.txt"
    timeout 240 qemu-system-x86_64 -accel kvm -machine q35 -cpu host -m 2048 -smp 2 -display none -monitor none -serial stdio -nic none -no-reboot \
        -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd \
        -drive "if=pflash,format=raw,file=$lab/vars.fd" \
        -drive "if=none,id=target,format=raw,file=$lab/disk.raw,cache=none" \
        -device virtio-blk-pci,drive=target,addr=0x5,bootindex=1 \
        -drive "if=none,id=state,format=raw,file=$lab/state.raw,cache=none" \
        -device virtio-blk-pci,drive=state,addr=0x6 \
        -drive "if=none,id=runtime,format=raw,file=$lab/runtime.raw,readonly=on" \
        -device virtio-blk-pci,drive=runtime,addr=0x7 2>&1 | tee "$prefix-$phase-console.log"
    img="$lab/disk.raw@@1048576"
    mdir -b -i "$img" ::/loader/entries/ | tee "$prefix-$phase-entries.txt"
    mtype -i "$img" ::/loader/loader.conf | cmp - "$lab/loader.conf"
    mtype -i "$img" ::/vmlinuz-linux-lts | cmp - "$lab/kernel"
    mtype -i "$img" ::/initramfs-linux-lts.img | cmp - "$lab/initrd"
    mtype -i "$img" ::/loader/entries/supra-history-a.conf | cmp - "$lab/staged.conf"
    case "$phase" in publish-b) b=supra-history-b+2.conf;; *) b=supra-history-b.conf;; esac
    mtype -i "$img" "::/loader/entries/$b" | cmp - "$lab/layer.conf"
    case "$phase" in
        publish-c) c=supra-history-c+2.conf;;
        trial-c) c=supra-history-c+1-1.conf;;
        exhausted-c|rollback-c|persist-b) c=supra-history-c+0-2.conf;;
        *) c=;;
    esac
    if [[ "$mode" = normal && -n "$c" ]]; then mtype -i "$img" "::/loader/entries/$c" | cmp - "$lab/layer-next.conf"; fi
done
sha256sum -c "$lab/runtime.sha256"
sgdisk --verify "$lab/disk.raw" | tee "$prefix-gpt.txt"
if [[ "$mode" = recovery ]]; then
    python3 tools/layer-lab/history_evidence.py "$prefix" "$lab" recovery
else
    python3 tools/layer-lab/history_evidence.py "$prefix" "$lab"
fi
sha256sum -c "$out/rootfs-layer-checkpoint.sha256"
rm -- "$lab/disk.raw" "$lab/state.raw" "$lab/runtime.raw"
