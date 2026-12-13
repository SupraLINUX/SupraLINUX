"""Independent host oracle for the bounded native removal experiment."""
import json
from pathlib import Path
import re
import sys

from layer_evidence import inventory, ordered_marker


def report(plan, files):
    console = files("prepare-console.log")
    ordered_marker(console, "SUPRA_LAYER_DEPENDENCY_REJECTED")
    ordered_marker(console, "SUPRA_LAYER_REINSTALL_VERIFIED")
    ordered_marker(console, "SUPRA_LAYER_REMOVAL_VERIFIED")
    ordered_marker(console, "SUPRA_LAYER_PREPARED")
    lines = console.splitlines()
    markers = ("SUPRA_LAYER_DEPENDENCY_REJECTED", "SUPRA_LAYER_REINSTALL_VERIFIED",
               "SUPRA_LAYER_REMOVAL_VERIFIED", "SUPRA_LAYER_PREPARED")
    positions = [lines.index(marker) for marker in markers]
    if positions != sorted(set(positions)):
        raise ValueError("removal occurred after preparation")
    expected = plan["expected_inventory"]
    name = plan["addition"]["name"]
    if name != "tree" or name not in expected:
        raise ValueError("unexpected fixture")
    base = dict(expected)
    del base[name]
    if inventory(files("removal-installed.txt")) != base:
        raise ValueError("removal inventory mismatch")
    for phase in ("before", "after"):
        if inventory(files(f"removal-source-{phase}.txt")) != expected:
            raise ValueError("source inventory mismatch")
    before = files("removal-source-before.sha256").strip()
    after = files("removal-source-after.sha256").strip()
    if not re.fullmatch(r"[0-9a-f]{64}  -", before) or before != after:
        raise ValueError("source content mismatch")
    log = files("removal.log")
    if not log.strip() or re.search(r"(^|\s)(error:|failed to execute|failed to run)", log, re.I):
        raise ValueError("missing or failed removal transaction")
    for phase in ("before", "after"):
        if inventory(files(f"removal-negative-{phase}.txt")) != expected:
            raise ValueError("dependency rejection changed inventory")
    negative_before = files("removal-negative-before.sha256").strip()
    negative_after = files("removal-negative-after.sha256").strip()
    if any(not re.fullmatch(r"[0-9a-f]{64}  -", value) for value in (negative_before, negative_after)):
        raise ValueError("invalid raw dependency digest")
    for kind, expected_digest in (("copy", negative_after), ("preserved", negative_after),
                                  ("normalized", negative_before)):
        if files(f"removal-negative-{kind}.sha256").strip() != expected_digest:
            raise ValueError("dependency rejection changed more than database directory mtime")
    before_mtime = files("removal-negative-db-before.mtime").strip()
    after_mtime = files("removal-negative-db-after.mtime").strip()
    if any(not re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{9} [+-]\d{4}", value)
           for value in (before_mtime, after_mtime)):
        raise ValueError("invalid database directory timestamp")
    if files("removal-negative-db-normalized.mtime").strip() != before_mtime:
        raise ValueError("timestamp normalization mismatch")
    if (negative_before == negative_after) != (before_mtime == after_mtime):
        raise ValueError("raw digest and timestamp evidence disagree")
    if not re.search(r"removing glibc breaks dependency .*glibc.* required by tree",
                     files("removal-negative.log")):
        raise ValueError("missing exact dependency rejection")
    if inventory(files("removal-reinstall-installed.txt")) != expected:
        raise ValueError("reinstalled inventory mismatch")
    reinstall_log = files("removal-reinstall.log")
    if not reinstall_log.strip() or re.search(r"(^|\s)(error:|failed to execute|failed to run)", reinstall_log, re.I):
        raise ValueError("failed reinstall")
    if not files("tree-version.txt").strip() or files("removal-reinstall-version.txt") != files("tree-version.txt"):
        raise ValueError("reinstalled version mismatch")
    return {"schema": 3, "native_package_removal_verified": True,
            "dependency_rejection_logical_content_verified": True,
            "dependency_rejection_raw_digest_equal": negative_before == negative_after,
            "database_directory_mtime_changed": before_mtime != after_mtime,
            "dependency_rejection_verified": True, "same_version_reinstall_verified": True,
            "package_upgrade_verified": False,
            "source_inventory_preserved": True, "source_content_preserved": True,
            "before_count": len(expected), "after_count": len(base),
            "unpublished_disposable_snapshot": True,
            "removal_boot_verified": False, "removal_activation_verified": False,
            "general_package_removal_verified": False}


if __name__ == "__main__":
    out = Path(sys.argv[1])
    plan = json.loads((out / "rootfs-layer-plan.json").read_text())
    result = report(plan, lambda name: (out / ("rootfs-layer-" + name)).read_text(errors="replace"))
    (out / "rootfs-layer-removal-report.json").write_text(json.dumps(result, sort_keys=True) + "\n")
    print(json.dumps(result, sort_keys=True))
