#!/usr/bin/env bash
# Lab-only conservative arithmetic, not a Btrfs allocation guarantee.
stage_required_bytes() {
    local installed=$1 compressed=$2 unit=$3 n
    for n in "$installed" "$compressed" "$unit"; do
        [[ "$n" =~ ^[1-9][0-9]{0,9}$ ]] || return 2
    done
    (( installed <= 1073741824 && compressed <= 1073741824 && unit <= 1048576 )) || return 2
    local payload=$((installed+compressed))
    printf '%s\n' "$((((payload+unit-1)/unit)*unit+134217728))"
}
stage_capacity() {
    local directory=$1 installed=$2 compressed=$3 available_blocks unit required available
    read -r available_blocks unit < <(stat -f -c '%a %S' -- "$directory") || return 2
    [[ "$available_blocks" =~ ^(0|[1-9][0-9]{0,9})$ ]] || return 2
    required=$(stage_required_bytes "$installed" "$compressed" "$unit") || return 2
    available=$((available_blocks*unit))
    printf '%s %s %s\n' "$available" "$required" "$unit"
    (( available >= required ))
}
