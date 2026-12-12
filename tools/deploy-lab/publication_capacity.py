"""Bounded lab preflight for the FAT entry publication, not a disk reservation.

A signed, already prepared candidate uses existing kernel/initrd assets.
Only its new BLS file and conservative extra directory allocation are
budgeted here. No inference about Btrfs root staging, concurrent writers,
or the durability of subsequent writes. The caller must still handle ENOSPC.
"""
from dataclasses import dataclass
import os
from deployment_journal import InvalidJournal

@dataclass(frozen=True)
class Capacity:
    available:int
    required:int
    allocation_unit:int

def estimate(entry_bytes:int,allocation_unit:int,available_blocks:int)->Capacity:
    if (type(entry_bytes) is not int or not 0<entry_bytes<=64*1024 or
        type(allocation_unit) is not int or not 0<allocation_unit<=1024*1024 or
        type(available_blocks) is not int or available_blocks<0):
        raise InvalidJournal("invalid publication capacity observation")
    # Rounded payload + two clusters of conservative directory overhead.
    required=((entry_bytes+allocation_unit-1)//allocation_unit+2)*allocation_unit
    return Capacity(available_blocks*allocation_unit,required,allocation_unit)

def require_capacity(directory,entry_bytes:int)->Capacity:
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC|os.O_NOFOLLOW)
    try:
        stats=os.fstatvfs(fd)
        result=estimate(entry_bytes,stats.f_frsize,stats.f_bavail)
        if result.available<result.required:
            raise InvalidJournal("insufficient ESP publication capacity")
        return result
    finally:
        os.close(fd)
