#!/usr/bin/env bash
# Assemble a small private transport root from the runner's installed tools.
# No Arch package closure change, host mounts, or production image.
set -euo pipefail
work=$1
stage="$work/stage"
mkdir -p "$stage"/{dev,proc,sys,run,tmp,state,esp,lab}
kernel=$(find /boot -maxdepth 1 -name 'vmlinuz-*-generic' -type f | sort -V | tail -n 1)
test -n "$kernel"
version=${kernel##*/vmlinuz-}
sudo install -m 0644 "$kernel" "$work/vmlinuz"
sudo install -m 0644 "/boot/initrd.img-$version" "$work/initrd.img"
copy_file() { cp -L --parents "$1" "$stage"; }
copy_deps() {
    local deps
    deps=$(ldd "$1")
    if grep -q 'not found' <<<"$deps"; then echo "$deps" >&2; return 1; fi
    while IFS= read -r path; do
        test -z "$path" || copy_file "$path"
    done < <(awk '{for(i=1;i<=NF;i++) if($i ~ /^\//) {print $i;break}}' <<<"$deps")
}
for tool in python3 mount umount findmnt blkid modprobe; do
    path=$(command -v "$tool")
    copy_file "$path"
    copy_deps "$path"
done
stdlib=$(/usr/bin/python3 -c 'import sysconfig;print(sysconfig.get_path("stdlib"))')
mkdir -p "$stage$(dirname "$stdlib")"
cp -a "$stdlib" "$stage$(dirname "$stdlib")/"
while IFS= read -r -d '' module; do copy_deps "$module"; done < <(find "$stdlib/lib-dynload" -type f -name '*.so' -print0)
# The same self-contained interpreter can be attached as a readonly
# laboratory transport to the actual Arch guest. No Ubuntu modules there.
install -m 0644 tools/deploy-lab/{deployment_journal,entry_publication}.py "$stage/lab/"
install -m 0644 tools/guest-publication-lab/fat_barrier.py "$stage/lab/"
if [[ "${2:-}" = signed-history ]]; then
    path=$(command -v gpgv)
    copy_file "$path"
    copy_deps "$path"
    test -x "$stage/usr/bin/gpgv"
    touch "$stage/dev/null"
    exit 0
fi
if [[ "${2:-}" = runtime-only ]]; then
    test -x "$stage/usr/bin/python3"
    exit 0
fi
if [[ "${2:-}" = staging-capacity ]]; then
    for tool in bash stat btrfs; do
        path=$(command -v "$tool")
        copy_file "$path"
        copy_deps "$path"
    done
    install -m 0644 tools/layer-lab/staging_capacity.sh "$stage/lab/staging_capacity.sh"
    install -m 0644 distribution/images/experimental-layer.json "$stage/lab/staging-plan.json"
else
    test "$#" -eq 1
fi
for name in btrfs vfat nls_cp437 nls_iso8859-1; do
    deps=$(modprobe -S "$version" --show-depends "$name")
    while read -r kind path _; do
        if [[ "$kind" = insmod ]]; then copy_file "$path"; fi
    done <<<"$deps"
done
for path in /lib/modules/"$version"/modules.*; do
    if [[ -f "$path" ]]; then copy_file "$path"; fi
done
if [[ "${2:-}" = staging-capacity ]]; then
    install -m 0755 tools/staging-capacity-lab/guest.py "$stage/supra-init"
    truncate -s 512M "$work/root.raw"
    mke2fs -q -F -t ext4 -L SUPRA_CAP_ROOT -d "$stage" "$work/root.raw"
    printf '%s\n' "$version" > "$work/kernel-version.txt"
    exit 0
fi
install -m 0755 tools/guest-publication-lab/guest.py "$stage/supra-init"
for role in previous candidate; do
    printf 'title Supra publication %s\nlinux /vmlinuz\ninitrd /initrd.img\noptions ro\n' "$role" > "$stage/lab/$role.conf"
done
python3 - "$work" "$stage" <<'PY'
import hashlib,json,sys
from pathlib import Path
work,stage=map(Path,sys.argv[1:])
assets={}
for name in ("vmlinuz","initrd.img"):
    with (work/name).open("rb") as f: assets[name]=hashlib.file_digest(f,"sha256").hexdigest()
(stage/"lab/assets.json").write_text(json.dumps(assets,sort_keys=True)+"\n")
PY
# Check actual runtime contents before starting the guest. No host execution
# of guest scripts; only the installed interpreter was used above.
test -x "$stage/usr/bin/python3"
truncate -s 512M "$work/root.raw"
mke2fs -q -F -t ext4 -L SUPRA_PUB_ROOT -d "$stage" "$work/root.raw"
truncate -s 512M "$work/esp.raw"
mkfs.vfat -F 32 -n SUPRA_PUBEF "$work/esp.raw"
mmd -i "$work/esp.raw" ::/loader ::/loader/entries
mcopy -i "$work/esp.raw" "$stage/lab/previous.conf" ::/loader/entries/supra-previous.conf
mcopy -i "$work/esp.raw" "$work/vmlinuz" "$work/initrd.img" ::/
printf '%s\n' "$version" > "$work/kernel-version.txt"
