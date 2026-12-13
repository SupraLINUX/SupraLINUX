import unittest
from unittest.mock import patch
from removal_evidence import report


class RemovalEvidence(unittest.TestCase):
    def setUp(self):
        self.plan = {"expected_inventory": {"base": "1", "tree": "2"},
                     "addition": {"name": "tree"}}
        digest = "a" * 64 + "  -\n"
        self.files = {
            "prepare-console.log": "SUPRA_LAYER_REMOVAL_VERIFIED\nSUPRA_LAYER_PREPARED\n",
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
        self.assertEqual(marker.call_count, 2)
        self.assertTrue(result["native_package_removal_verified"])
        self.assertFalse(result["removal_boot_verified"])

    @patch("removal_evidence.ordered_marker")
    def test_fail_closed(self, _marker):
        for key, value in (
            ("removal-installed.txt", "base 1\ntree 2\n"),
            ("removal-source-after.txt", "base 1\n"),
            ("removal-source-after.sha256", "b" * 64 + "  -\n"),
            ("removal.log", "error: failed\n"),
            ("prepare-console.log", "SUPRA_LAYER_PREPARED\nSUPRA_LAYER_REMOVAL_VERIFIED\n"),
        ):
            with self.subTest(key=key):
                changed = dict(self.files, **{key: value})
                with self.assertRaises(ValueError):
                    report(self.plan, changed.__getitem__)
