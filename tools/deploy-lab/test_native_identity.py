import os
from pathlib import Path
import tempfile
import unittest

from native_identity import GUID, NativeIdentity, capture, read_identity


class NativeIdentityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, self.fd)
        self.write("LoaderEntrySelected", "a.conf")

    def path(self, variable):
        return self.directory / (variable + "-" + GUID)

    def write(self, variable, value):
        self.path(variable).write_bytes(b"\x07\0\0\0" + (value+"\0").encode("utf-16-le"))

    def test_reads_live_values_and_optional_count(self):
        self.assertEqual(read_identity(self.fd), NativeIdentity("a.conf", "none"))
        self.write("LoaderBootCountPath", "\\loader\\entries\\a+1-1.conf")
        self.assertEqual(read_identity(self.fd), NativeIdentity("a.conf", "/loader/entries/a+1-1.conf"))
        self.path("LoaderBootCountPath").unlink()
        self.assertEqual(read_identity(self.fd).count_path, "none")

    def test_rejects_malformed_missing_and_nonregular(self):
        p = self.path("LoaderEntrySelected")
        for raw in (b"", b"\0"*5, b"\0"*4100, b"\0"*4+b"a\0", b"\0"*4+b"a\0\0\0b\0\0\0"):
            with self.subTest(raw=raw[:12]), self.assertRaises(ValueError):
                p.write_bytes(raw)
                read_identity(self.fd)
        p.unlink()
        with self.assertRaises(FileNotFoundError):
            read_identity(self.fd)
        p.symlink_to("other")
        with self.assertRaises(OSError):
            read_identity(self.fd)

    def test_brackets_inventory_and_rejects_changes(self):
        expected = NativeIdentity("a.conf", "none")
        self.assertEqual(capture(self.fd, expected, lambda: {"a.conf": b"entry"}),
                         (expected, {"a.conf": b"entry"}))
        def changed():
            self.write("LoaderBootCountPath", "\\loader\\entries\\a+1-1.conf")
            return {}
        with self.assertRaisesRegex(ValueError, "during"):
            capture(self.fd, expected, changed)
        with self.assertRaisesRegex(ValueError, "before"):
            capture(self.fd, expected, lambda: self.fail("inventory must not be read"))
