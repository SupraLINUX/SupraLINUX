"""Pure BLS observation adapter for the controlled Type #1 boot lab.

Inputs are collected by a trusted, serialized backend; no firmware access,
health policy, authentication, entry publication or boot selection here.
Only the fixture's ASCII names and explicit two-counter form are supported.
"""
import hashlib
import re

from deployment_journal import HEX
from deployment_status import BootState, Observation

_NAME = re.compile(r"([a-z0-9][a-z0-9-]{0,95})(?:\+(0|[1-9][0-9]{0,8})-(0|[1-9][0-9]{0,8})|\+([1-9][0-9]{0,8}))?\.conf")


def parse(name):
    if not isinstance(name, str) or not (match := _NAME.fullmatch(name)):
        raise ValueError("unsupported BLS name")
    stem, left, done, initial = match.groups()
    return stem + ".conf", (int(left) if left is not None else int(initial) if initial else None)


def derive(*, booted, selected, count_path, native, entries, latest_candidate=None,
           health_validated=False):
    if not isinstance(booted, str) or not HEX.fullmatch(booted):
        raise ValueError("invalid root identity")
    if latest_candidate is not None and (not isinstance(latest_candidate, str) or not HEX.fullmatch(latest_candidate)):
        raise ValueError("invalid candidate identity")
    if type(health_validated) is not bool or type(entries) is not dict:
        raise ValueError("invalid observation inputs")
    selected_name, selected_count = parse(selected)
    if selected_count is not None:
        raise ValueError("expected normalized EFI selected ID")
    by_name = {}
    identities = set()
    for name, payload in entries.items():
        stable, left = parse(name)
        if not isinstance(payload, bytes) or not payload:
            raise ValueError("invalid BLS payload")
        identity = hashlib.sha256(payload).hexdigest()
        if stable in by_name or identity in identities:
            raise ValueError("ambiguous BLS identity")
        by_name[stable] = (name, left, identity)
        identities.add(identity)
    current = by_name.get(selected_name)
    if current is None or current[2] != booted:
        raise ValueError("selected entry differs from actual root")
    actual_name, left, _ = current
    if native == "clean" and count_path == "none" and left is None:
        exhausted = [i for _, remaining, i in by_name.values()
                     if remaining == 0 and i == latest_candidate and i != booted]
        if exhausted:
            return Observation(booted, BootState.FALLBACK, exhausted[0])
        return Observation(booted, BootState.CLEAN)
    prefix = "/loader/entries/"
    if not isinstance(count_path, str) or not count_path.startswith(prefix):
        raise ValueError("missing EFI count path")
    old = count_path[len(prefix):]
    stable, remaining = parse(old)
    if stable != selected_name or remaining is None:
        raise ValueError("count path identity mismatch")
    if native == "good" and left is None and remaining > 0 and health_validated:
        return Observation(booted, BootState.CONFIRMED)
    if old == actual_name and left == remaining:
        if native == "indeterminate" and left > 0:
            return Observation(booted, BootState.COUNTED)
        if native == "dirty" and left == 0:
            return Observation(booted, BootState.EXHAUSTED)
    raise ValueError("inconsistent native boot assessment")
