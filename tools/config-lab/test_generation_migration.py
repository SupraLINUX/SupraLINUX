import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest

from generation_migration import create_fixture, read_settings, stage


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class GenerationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.old = self.root / "v1.db"
        self.new = self.root / "v2.db"
        create_fixture(self.old)
        with sqlite3.connect(self.old) as db:
            db.execute("INSERT INTO settings VALUES (?,?)", (1, b"original\x00\xff"))
            db.execute("INSERT INTO settings VALUES (?,?)", (2, b"user"))
        self.old_digest = digest(self.old)

    def test_forward_then_rollback_retains_both_generations(self):
        stage(self.old, self.new)
        self.assertEqual(read_settings(self.new, 2), [(1, b"original\x00\xff", None), (2, b"user", None)])
        self.assertEqual(digest(self.old), self.old_digest)
        with sqlite3.connect(self.new) as db:
            db.execute("UPDATE settings SET label=? WHERE id=1", ("new-only",))
            db.execute("INSERT INTO settings VALUES (?,?,?)", (3, b"later", "candidate"))
        candidate_digest = digest(self.new)
        # Rollback selection reads the original generation; it does not
        # downgrade or delete the newer one. User-data reconciliation is a
        # separate policy, not simulated by silently applying v2 writes.
        self.assertEqual(read_settings(self.old, 1), [(1, b"original\x00\xff"), (2, b"user")])
        self.assertEqual(digest(self.old), self.old_digest)
        self.assertEqual(digest(self.new), candidate_digest)
        self.assertEqual(read_settings(self.new, 2)[-1], (3, b"later", "candidate"))
        with self.assertRaises(ValueError):
            read_settings(self.new, 1)

    def test_faults_before_publication_are_retryable(self):
        for point in ("backed_up", "schema_changed", "before_commit", "committed", "file_synced"):
            def fail(current):
                if current == point:
                    raise RuntimeError(point)
            with self.subTest(point=point), self.assertRaisesRegex(RuntimeError, point):
                stage(self.old, self.new, fail)
            self.assertFalse(self.new.exists())
            self.assertEqual(digest(self.old), self.old_digest)
            self.assertEqual(list(self.root.glob(".migration-*")), [])
        stage(self.old, self.new)
        self.assertEqual(digest(self.old), self.old_digest)
        self.assertEqual(len(read_settings(self.new, 2)), 2)

    def test_never_replace_existing_generation(self):
        self.new.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            stage(self.old, self.new)
        self.assertEqual(self.new.read_bytes(), b"existing")
        self.assertEqual(digest(self.old), self.old_digest)

    def test_race_at_publication_does_not_overwrite(self):
        def competing_writer(point):
            if point == "file_synced":
                self.new.write_bytes(b"other candidate")
        with self.assertRaises(FileExistsError):
            stage(self.old, self.new, competing_writer)
        self.assertEqual(self.new.read_bytes(), b"other candidate")
        self.assertEqual(digest(self.old), self.old_digest)

    def test_reject_unexpected_schema_without_publication(self):
        with sqlite3.connect(self.old) as db:
            db.execute("CREATE TABLE unexpected(value)")
        source_digest = digest(self.old)
        with self.assertRaisesRegex(ValueError, "schema objects"):
            stage(self.old, self.new)
        self.assertFalse(self.new.exists())
        self.assertEqual(digest(self.old), source_digest)


if __name__ == "__main__":
    unittest.main()
