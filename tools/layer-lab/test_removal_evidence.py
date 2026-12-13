import unittest
from unittest.mock import patch
from removal_evidence import report


class RemovalEvidence(unittest.TestCase):
    def setUp(self):
        self.plan = {"expected_inventory": {"base": "1", "tree": "2"},
                     "addition": {"name": "tree"}}
        digest = "a" * 64 + "  -\n"
        self.files = {
            "prepare-console.log": "SUPRA_LAYER_DEPENDENCY_REJECTED\nSUPRA_LAYER_REINSTALL_VERIFIED\nSUPRA_LAYER_REMOVAL_VERIFIED\nSUPRA_LAYER_PREPARED\n",
            "removal-negative-before.txt": "base 1\ntree 2\n",
            "removal-negative-after.txt": "base 1\ntree 2\n",
            "removal-negative-before.sha256": digest,
            "removal-negative-after.sha256": "b" * 64 + "  -\n",
            "removal-negative-copy.sha256": "b" * 64 + "  -\n",
            "removal-negative-preserved.sha256": "b" * 64 + "  -\n",
            "removal-negative-normalized.sha256": digest,
            "removal-negative-db-before.mtime": "2026-11-24 12:00:00.000000000 +0000\n",
            "removal-negative-db-after.mtime": "2026-11-24 12:00:01.000000000 +0000\n",
            "removal-negative-db-normalized.mtime": "2026-11-24 12:00:00.000000000 +0000\n",
            "removal-negative.log": "error: removing glibc breaks dependency 'glibc' required by tree\n",
            "removal-reinstall-installed.txt": "base 1\ntree 2\n",
            "removal-reinstall.log": "installing tree...\n",
            "tree-version.txt": "tree 2\n",
            "removal-reinstall-version.txt": "tree 2\n",
            "removal-installed.txt": "base 1\n",
            "removal-source-before.txt": "base 1\ntree 2\n",
            "removal-source-after.txt": "base 1\ntree 2\n",
            "removal-source-before.sha256": digest,
            "removal-source-after.sha256": digest,
            "removal.log": "removing tree...\n",
        }

    @patch("removal_evidence.ordered_marker")
    def test_exact_inventory_and_source(self, marker):
        result = report(self.plan, self.files.__getitem__)
        self.assertEqual(marker.call_count, 4)
        self.assertTrue(result['dependency_rejection_verified'])
        self.assertTrue(result['database_directory_mtime_changed'])
        self.assertFalse(result['dependency_rejection_raw_digest_equal'])
        self.assertTrue(result['same_version_reinstall_verified'])
        self.assertFalse(result['package_upgrade_verified'])
        self.assertTrue(result["native_package_removal_verified"])
        self.assertFalse(result["removal_boot_verified"])

    @patch("removal_evidence.ordered_marker")
    def test_fail_closed(self, _marker):
        for key, value in (
            ("removal-installed.txt", "base 1\ntree 2\n"),
            ("removal-source-after.txt", "base 1\n"),
            ("removal-source-after.sha256", "b" * 64 + "  -\n"),
            ("removal.log", "error: failed\n"),
            ("removal-negative-after.txt", "base 1\n"),
            ("removal-negative-after.sha256", "c" * 64 + "  -\n"),
            ("removal-negative-copy.sha256", "c" * 64 + "  -\n"),
            ("removal-negative-preserved.sha256", "c" * 64 + "  -\n"),
            ("removal-negative-normalized.sha256", "c" * 64 + "  -\n"),
            ("removal-negative-db-normalized.mtime", "2026-11-24 12:00:02.000000000 +0000\n"),
            ("removal-negative.log", "error: unrelated\n"),
            ("removal-reinstall-installed.txt", "base 1\n"),
            ("removal-reinstall-version.txt", "tree 3\n"),
            ("prepare-console.log", "SUPRA_LAYER_DEPENDENCY_REJECTED\nSUPRA_LAYER_REINSTALL_VERIFIED\nSUPRA_LAYER_PREPARED\nSUPRA_LAYER_REMOVAL_VERIFIED\n"),
        ):
            with self.subTest(key=key):
                changed = dict(self.files, **{key: value})
                with self.assertRaises(ValueError):
                    report(self.plan, changed.__getitem__)
