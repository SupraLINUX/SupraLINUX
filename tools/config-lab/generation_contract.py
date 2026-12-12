"""Explicit synthetic-domain generation contract; no live configuration."""
from dataclasses import dataclass
from hashlib import sha256
import json
import re

from configuration_merge import Plan, Tree, canonical_tree, plan

# Exact fixture paths, not prefixes or an /etc policy. Machine identity,
# secrets, symlinks, arbitrary service files and additional metadata are
# outside this experiment, and must not be silently accepted.
DOMAIN = "demo-service-v1"
ALLOWED = {"demo": "directory", "demo/preferences.conf": "file",
           "demo/theme.conf": "file"}


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def _sha(value: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("invalid SHA256 identity")
    return value


def _domain(tree: Tree) -> dict:
    snapshot = dict(tree)
    for name, entry in snapshot.items():
        if name not in ALLOWED or entry.kind != ALLOWED[name]:
            raise ValueError("entry outside synthetic configuration domain")
        if entry.mode & 0o7000 or entry.uid != 0 or entry.gid != 0:
            raise ValueError("unsupported synthetic metadata")
    # canonical_tree also rejects invalid parent topology.
    canonical_tree(snapshot)
    return snapshot


@dataclass(frozen=True)
class Prepared:
    previous: str
    candidate: str
    merge: Plan

    def config(self, local: Tree) -> bytes:
        return canonical_tree(self.merge.candidate_if_current(_domain(local)))

    def manifest(self, local: Tree, source_db: str, candidate_db: str) -> bytes:
        config = self.config(local)
        fields = {
            "schema": 1,
            "domain": DOMAIN,
            "previous_deployment": self.previous,
            "candidate_deployment": self.candidate,
            "old_default": self.merge.old_default,
            "observed_local": self.merge.observed_local,
            "new_default": self.merge.new_default,
            "candidate_config_sha256": digest(config),
            "source_db_sha256": _sha(source_db),
            "candidate_db_sha256": _sha(candidate_db),
            "source_schema": 1,
            "candidate_schema": 2,
        }
        return (json.dumps(fields, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=True, allow_nan=False) + "\n").encode("ascii")


def prepare(previous: str, candidate: str, old: Tree, local: Tree, new: Tree) -> Prepared:
    _sha(previous)
    _sha(candidate)
    if previous == candidate:
        raise ValueError("deployment identities must differ")
    merged = plan(_domain(old), _domain(local), _domain(new))
    if merged.candidate is None:
        raise ValueError("unresolved configuration conflicts")
    _domain(dict(merged.candidate))
    return Prepared(previous, candidate, merged)
