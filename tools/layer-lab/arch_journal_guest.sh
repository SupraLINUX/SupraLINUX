#!/usr/bin/env bash
# Runs only after the original Arch immutable root/EFI/inventory checks.
set -Eeuo pipefail
export LC_ALL=C
grep -qw supra_immutable_journal=1 /proc/cmdline
grep -qw supra_immutable_uefi=1 /proc/cmdline
action=${1:-manual}
role=$(cat /etc/supra-lab-deployment)
case "$action" in
    manual)
        test "$(systemctl show -p LoadState --value systemd-bless-boot.service)" = masked
        ;;
    health|observe)
        grep -qw supra_generation_auto=1 /proc/cmdline
        test "$role" = layer
        test "$(systemctl show -p LoadState --value systemd-bless-boot.service)" = loaded
        ;;
    *) exit 1 ;;
esac
if [[ "$action" = health ]]; then
    /usr/local/libexec/supra-immutable-boot
elif [[ "$action" = observe ]]; then
    health=supra-generation-health.service
    for ((i=0;i<120;i++)); do
        state=$(systemctl show -p ActiveState --value "$health")
        if [[ "$state" = active || "$state" = failed ]]; then break; fi
        sleep 1
    done
    test "$i" -lt 120
fi
test "$(blkid -s LABEL -o value /dev/vdc)" = SUPRA_JOURNAL_RT
test "$(blockdev --getro /dev/vdc)" = 1
test "$(blkid -s LABEL -o value /dev/vda1)" = SUPRA_ESP
test "$(blkid -s LABEL -o value /dev/vdb)" = SUPRA_LAB_STATE
auto_esp=/run/supra-auto-esp
if [[ "$action" = manual ]]; then
    rt=$(mktemp -d /run/supra-journal.XXXXXX)
else
    rt=/run/supra-auto-journal
    if [[ "$action" = health ]]; then mkdir "$rt"; fi
fi
cleanup() {
    if [[ "$action" != manual ]] && mountpoint -q "$auto_esp"; then
        umount "$auto_esp"
        rmdir "$auto_esp"
    fi
    for p in esp state ''; do
        if mountpoint -q "$rt${p:+/$p}"; then umount "$rt${p:+/$p}"; fi
    done
    rmdir "$rt"
}
trap cleanup EXIT
if [[ "$action" != observe ]]; then
    if findmnt -rn -S /dev/vda1 || findmnt -rn -S /dev/vdc; then exit 1; fi
    mount -t ext4 -o ro,nosuid,nodev /dev/vdc "$rt"
    mount -t btrfs -o subvolid=5,rw,nosuid,nodev,noexec /dev/vdb "$rt/state"
    mount -t vfat -o rw,nosuid,nodev,noexec /dev/vda1 "$rt/esp"
    if [[ "$action" = health ]]; then
        mkdir "$auto_esp"
        mount --bind "$rt/esp" "$auto_esp"
    fi
else
    test "$(findmnt -n -o SOURCE --mountpoint "$rt")" = /dev/vdc
    test "$(findmnt -n -o SOURCE --mountpoint "$auto_esp")" = /dev/vda1
fi
test "$(findmnt -n --nofsroot -o SOURCE --mountpoint "$rt/state")" = /dev/vdb
test "$(findmnt -n -o SOURCE --mountpoint "$rt/esp")" = /dev/vda1
cmp "$rt/esp/vmlinuz-linux-lts" /boot/vmlinuz-linux-lts
cmp "$rt/esp/initramfs-linux-lts.img" /boot/initramfs-linux-lts.img
mode=$(cat "$rt/lab/mode")
case "$mode" in before|after|reject|bless-crash|rollback-crash|assess) ;; *) exit 1 ;; esac
grep -qw "supra_journal_fault=$mode" /proc/cmdline
if grep -qw supra_journal_generation=1 /proc/cmdline; then
    test -f "$rt/lab/generation-enabled"
else
    test ! -e "$rt/lab/generation-enabled"
fi
if [[ -f "$rt/lab/generation-fault" ]]; then
    fault=$(cat "$rt/lab/generation-fault")
    case "$fault" in missing|identity|database|config) ;; *) exit 1 ;; esac
    [[ "$mode" = reject || "$mode" = assess ]]
    grep -qw "supra_generation_fault=$fault" /proc/cmdline
else
    if grep -q 'supra_generation_fault=' /proc/cmdline; then exit 1; fi
fi
inventory=$(cut -d' ' -f1 /etc/supra-lab-inventory.sha256)
[[ "$inventory" =~ ^[a-f0-9]{64}$ ]]
# An inherited serial fd bypasses journald's kernel prefix; the interrupt
# driver requires an exact whole line and must not match a substring.
run_journal() { chroot "$rt" /usr/bin/python3 -B /lab/arch_journal_guest.py "$mode" "$1" "$role" "$inventory" "${@:2}" 3>/dev/ttyS0; }
export SYSTEMD_ESP_PATH="$rt/esp"
bless=/usr/lib/systemd/systemd-bless-boot
count=/sys/firmware/efi/efivars/LoaderBootCountPath-4a67b082-0a4c-41cf-b6c7-440b29bb8c4f
if [[ "$action" != manual ]]; then
    test "$mode" = assess
    test -f "$rt/lab/generation-enabled"
    native=systemd-bless-boot.service
    interrupt=0
    if grep -qw supra_generation_auto_interrupt=1 /proc/cmdline; then interrupt=1; fi
    if [[ "$action" = health ]]; then
        if [[ -e "$count" ]]; then
            count_path=$(tail -c +5 "$count" | iconv -f UTF-16LE -t UTF-8 | tr -d '\000' | tr '\\' '/')
            case "$count_path" in
                /loader/entries/supra-immutable-layer+1-1.conf)
                    test "$("$bless" status)" = indeterminate
                    step=trial ;;
                /loader/entries/supra-immutable-layer+0-2.conf)
                    test "$("$bless" status)" = dirty
                    step=exhausted ;;
                *) exit 1 ;;
            esac
        else
            test "$("$bless" status)" = clean
            step=persist
            if [[ "$interrupt" = 1 ]]; then step=recover_confirm; fi
        fi
        result=0
        run_journal "$step" || result=$?
        case "$result:$step" in
            0:trial)
                printf '%s\n' SUPRA_ARCH_ASSESSMENT_ACCEPTED > /dev/ttyS0 ;;
            0:persist|0:recover_confirm) ;;
            42:trial|42:exhausted)
                printf '%s\n' SUPRA_ARCH_ASSESSMENT_REJECTED SUPRA_ARCH_JOURNAL_HEALTH_REJECTED > /dev/ttyS0 ;;
            *) exit 1 ;;
        esac
        printf '%s\n' "$step" > /run/supra-auto-journal-step
        # Observer owns cleanup after the native transaction settles.
        trap - EXIT
        exit "$result"
    fi
    step=$(cat /run/supra-auto-journal-step)
    # A service may become active before its dependent jobs finish.
    for ((i=0;i<40;i++)); do
        if ! systemctl list-jobs --no-legend --plain --no-pager | grep -E 'boot-complete.target|systemd-bless-boot.service'; then break; fi
        sleep 1
    done
    test "$i" -lt 40
    start=$(systemctl show -p ExecMainStartTimestampMonotonic --value "$native")
    rc=$(systemctl show -p ExecMainStatus --value "$health")
    status=$("$bless" status)
    case "$state:$step" in
        active:trial)
            test "$rc" = 0
            systemctl is-active --quiet boot-complete.target
            test "$start" -gt 0
            test "$(systemctl show -p Result --value "$native")" = success
            test "$(systemctl show -p ExecMainStatus --value "$native")" = 0
            test "$status" = good
            if [[ "$interrupt" = 1 ]]; then printf 'SUPRA_ARCH_AUTO_BEFORE_BARRIER=%s\n' "$start" > /dev/ttyS0; fi
            printf '%s\n' SUPRA_ARCH_JOURNAL_NATIVE_GOOD > /dev/ttyS0
            if [[ "$interrupt" = 1 ]]; then
                # Existing Python barrier verifies exact BLS content and
                # durably syncs FAT, then waits for mandatory host SIGKILL.
                run_journal bless_barrier
                exit 1
            fi
            run_journal confirm
            ;;
        failed:trial|failed:exhausted)
            test "$rc" = 42
            test "$start" = 0
            if systemctl is-active --quiet boot-complete.target; then exit 1; fi
            if [[ "$step" = trial ]]; then test "$status" = indeterminate; else test "$status" = dirty; fi
            ;;
        active:persist|active:recover_confirm)
            test "$rc" = 0
            test "$start" = 0
            test "$status" = clean
            ;;
        *) exit 1 ;;
    esac
    printf 'SUPRA_ARCH_AUTO_ASSESS=%s:%s:%s:%s:%s\n' "$step" "$state" "$rc" "$start" "$status" > /dev/ttyS0
    cleanup
    trap - EXIT
    printf '%s\n' SUPRA_ARCH_JOURNAL_READY > /dev/ttyS0
    exit 0
fi
case "$role" in
    staged)
        test ! -e "$count"
        if [[ ( "$mode" = reject || "$mode" = rollback-crash || "$mode" = assess ) && -d "$rt/state/supra-journal" ]]; then
            run_journal rollback
        else
            run_journal previous
        fi
        ;;
    layer)
        if [[ -e "$count" ]]; then
            count_path=$(tail -c +5 "$count" | iconv -f UTF-16LE -t UTF-8 | tr -d '\000' | tr '\\' '/')
            if [[ "$mode" = assess ]]; then
                case "$count_path" in
                    /loader/entries/supra-immutable-layer+1-1.conf)
                        test "$("$bless" status)" = indeterminate
                        assessment_step=trial ;;
                    /loader/entries/supra-immutable-layer+0-2.conf)
                        test "$("$bless" status)" = dirty
                        assessment_step=exhausted ;;
                    *) exit 1 ;;
                esac
                result=0
                run_journal "$assessment_step" || result=$?
                case "$result" in
                    0)
                        test "$assessment_step" = trial
                        printf '%s\n' SUPRA_ARCH_ASSESSMENT_ACCEPTED > /dev/ttyS0
                        "$bless" good
                        test "$("$bless" status)" = good
                        printf '%s\n' SUPRA_ARCH_JOURNAL_NATIVE_GOOD > /dev/ttyS0
                        run_journal confirm ;;
                    42)
                        printf '%s\n' SUPRA_ARCH_ASSESSMENT_REJECTED SUPRA_ARCH_JOURNAL_HEALTH_REJECTED > /dev/ttyS0 ;;
                    *) exit "$result" ;;
                esac
            elif [[ ( "$mode" = reject || "$mode" = rollback-crash ) ]]; then
                # Deterministic laboratory health rejection; let firmware own
                # the decrement. Never invoke good/bad or change boot choice.
                case "$count_path" in
                    /loader/entries/supra-immutable-layer+1-1.conf)
                        test "$("$bless" status)" = indeterminate
                        run_journal trial
                        ;;
                    /loader/entries/supra-immutable-layer+0-2.conf)
                        test "$("$bless" status)" = dirty
                        run_journal exhausted
                        ;;
                    *) exit 1 ;;
                esac
                printf '%s\n' SUPRA_ARCH_JOURNAL_HEALTH_REJECTED > /dev/ttyS0
            else
                test "$count_path" = /loader/entries/supra-immutable-layer+1-1.conf
                test "$("$bless" status)" = indeterminate
                if [[ "$mode" = after ]]; then
                    selected=$(tail -c +5 /sys/firmware/efi/efivars/LoaderEntrySelected-4a67b082-0a4c-41cf-b6c7-440b29bb8c4f | iconv -f UTF-16LE -t UTF-8 | tr -d '\000')
                    test "$selected" = supra-immutable-layer.conf
                    run_journal trial "$selected" "$count_path" "$("$bless" status)"
                else
                    run_journal trial
                fi
                "$bless" good
                test "$("$bless" status)" = good
                printf '%s\n' SUPRA_ARCH_JOURNAL_NATIVE_GOOD > /dev/ttyS0
                if [[ "$mode" = bless-crash ]]; then
                    run_journal bless_barrier
                    exit 1 # interruption is mandatory
                fi
                run_journal confirm
            fi
        else
            test "$mode" != reject && test "$mode" != rollback-crash
            test "$("$bless" status)" = clean
            if [[ "$mode" = bless-crash ]]; then
                run_journal recover_confirm
            else
                run_journal persist
            fi
        fi
        ;;
    *) exit 1 ;;
esac
cleanup
trap - EXIT
printf '%s\n' SUPRA_ARCH_JOURNAL_READY > /dev/ttyS0
