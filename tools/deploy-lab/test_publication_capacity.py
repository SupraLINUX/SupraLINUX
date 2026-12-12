import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from deployment_journal import InvalidJournal
from publication_capacity import estimate,require_capacity

class PublicationCapacityTests(unittest.TestCase):
    def test_rounding_reserve_and_exact_boundary(self):
        self.assertEqual(estimate(4097,4096,4).required,16384)
        self.assertEqual(estimate(4097,4096,4).available,16384)
        with tempfile.TemporaryDirectory() as work:
            for blocks,ok in [(3,False),(4,True),(5,True)]:
                with patch("publication_capacity.os.fstatvfs",return_value=SimpleNamespace(f_frsize=4096,f_bavail=blocks)):
                    if ok:self.assertEqual(require_capacity(work,4097).available,blocks*4096)
                    else:
                        with self.assertRaisesRegex(InvalidJournal,"insufficient ESP"):require_capacity(work,4097)
    def test_invalid_observations_and_symlink(self):
        for args in [(0,4096,4),(65537,4096,4),(1,0,4),(1,4096,-1),(True,4096,4),(1,True,4)]:
            with self.assertRaises(InvalidJournal):estimate(*args)
        with tempfile.TemporaryDirectory() as work:
            root=Path(work);(root/"real").mkdir();(root/"link").symlink_to(root/"real")
            with self.assertRaises(OSError):require_capacity(root/"link",1)
