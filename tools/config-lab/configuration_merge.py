"""Offline, synthetic configuration merge policy. No filesystem access."""
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Mapping


@dataclass(frozen=True)
class Entry:
    kind: str
    mode: int
    uid: int
    gid: int
    data: bytes = b""

    def __post_init__(self):
        if self.kind not in ("file", "directory", "symlink"):
            raise ValueError("unsupported entry kind")
        if type(self.mode) is not int or not 0 <= self.mode <= 0o7777:
            raise ValueError("invalid mode")
        if any(type(n) is not int or not 0 <= n < 2**32
               for n in (self.uid, self.gid)):
            raise ValueError("invalid owner")
        if type(self.data) is not bytes:
            raise ValueError("expected bytes")
        if self.kind == "directory" and self.data:
            raise ValueError("directory payload")
        if self.kind == "symlink" and (not self.data or b"\0" in self.data):
            raise ValueError("invalid symlink payload")


Tree = Mapping[str, Entry]


def _validate_paths(tree: Tree) -> None:
    for path, entry in tree.items():
        if (not isinstance(path, str) or "\0" in path
                or any(p in ("", ".", "..") for p in path.split("/"))):
            raise ValueError("invalid relative path")
        if not isinstance(entry, Entry):
            raise ValueError("invalid entry")


def _orphans(tree: Tree) -> tuple[str, ...]:
    result = []
    for path in tree:
        if "/" in path:
            parent = tree.get(path.rsplit("/", 1)[0])
            if parent is None or parent.kind != "directory":
                result.append(path)
    return tuple(sorted(result))


def _snapshot(tree: Tree) -> dict[str, Entry]:
    result = dict(tree)
    _validate_paths(result)
    if _orphans(result):
        raise ValueError("invalid parent topology")
    return result


def canonical_tree(tree: Tree) -> bytes:
    """Versioned synthetic representation; never use to log real secrets."""
    records = [[path, e.kind, e.mode, e.uid, e.gid, e.data.hex()]
               for path, e in sorted(_snapshot(tree).items())]
    return json.dumps([1, records], ensure_ascii=True,
                      separators=(",", ":")).encode("ascii")


def _identity(tree: Tree) -> str:
    return sha256(canonical_tree(tree)).hexdigest()


@dataclass(frozen=True)
class Plan:
    old_default: str
    observed_local: str
    new_default: str
    candidate: tuple[tuple[str, Entry], ...] | None
    conflicts: tuple[str, ...]

    def candidate_if_current(self, local: Tree) -> dict[str, Entry]:
        """Reject stale inputs; caller still needs a real atomic publication."""
        if self.candidate is None:
            raise ValueError("unresolved configuration conflicts")
        if _identity(_snapshot(local)) != self.observed_local:
            raise ValueError("stale local configuration")
        return dict(self.candidate)


def plan(old: Tree, local: Tree, new: Tree) -> Plan:
    """Conservative three-way merge at complete-entry granularity.

    Concurrent unequal modifications conflict, including metadata and type.
    No partial candidate escapes on conflict. All inputs remain unchanged.
    """
    old, local, new = map(_snapshot, (old, local, new))
    merged = {}
    conflicts = set()
    for path in sorted(old.keys() | local.keys() | new.keys()):
        before, user, after = old.get(path), local.get(path), new.get(path)
        if user == after:
            chosen = user
        elif user == before:
            chosen = after
        elif after == before:
            chosen = user
        else:
            conflicts.add(path)
            continue
        if chosen is not None:
            merged[path] = chosen
    # A directory deletion or type change on one side can conflict with
    # additions on the other, even when no individual entry differs twice.
    conflicts.update(_orphans(merged))
    return Plan(_identity(old), _identity(local), _identity(new),
                None if conflicts else tuple(sorted(merged.items())),
                tuple(sorted(conflicts)))
