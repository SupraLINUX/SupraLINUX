import unittest
from configuration_merge import Entry, plan


def file(data=b"base", mode=0o644, uid=0, gid=0):
    return Entry("file", mode, uid, gid, data)


DIR = Entry("directory", 0o755, 0, 0)
LINK = Entry("symlink", 0o777, 0, 0, b"../target")


class ConfigurationMergeTests(unittest.TestCase):
    def test_independent_edits_and_rollback_preserve_old(self):
        old = {"a": file(), "b": file()}
        local = {"a": file(b"user"), "b": file()}
        new = {"a": file(), "b": file(b"new")}
        result = plan(old, local, new)
        candidate = result.candidate_if_current(local)
        self.assertEqual(candidate, {"a": file(b"user"), "b": file(b"new")})
        candidate["a"] = file(b"candidate edit")
        self.assertEqual(local["a"], file(b"user"))
        self.assertEqual(result.candidate_if_current(local)["a"], file(b"user"))
        self.assertEqual(old["b"], file())

    def test_equal_edits_deletions_and_additions(self):
        self.assertEqual(plan({"a": file()}, {}, {}).candidate_if_current({}), {})
        self.assertEqual(plan({}, {"a": LINK}, {"a": LINK}).candidate_if_current({"a": LINK}), {"a": LINK})
        self.assertEqual(plan({"a": file()}, {}, {"a": file()}).candidate_if_current({}), {})
        self.assertEqual(plan({}, {"a": file()}, {"b": LINK}).candidate_if_current({"a": file()}),
                         {"a": file(), "b": LINK})

    def test_double_change_is_conflict_including_metadata_and_binary(self):
        cases = [(file(b"\xff"), file(b"\x00")),
                 (file(mode=0o600), file(uid=42)),
                 (None, file(b"updated")),
                 (LINK, file(b"updated"))]
        for user, after in cases:
            with self.subTest(user=user, after=after):
                local = {} if user is None else {"a": user}
                result = plan({"a": file()}, local, {"a": after})
                self.assertEqual(result.conflicts, ("a",))
                self.assertIsNone(result.candidate)
                with self.assertRaises(ValueError):
                    result.candidate_if_current(local)

    def test_parent_delete_or_type_change_vs_added_child(self):
        for replacement in ({}, {"d": LINK}):
            result = plan({"d": DIR}, {"d": DIR, "d/a": file()}, replacement)
            self.assertEqual(result.conflicts, ("d/a",))
            self.assertIsNone(result.candidate)

    def test_directory_delete_without_conflicting_addition(self):
        old = {"d": DIR, "d/a": file()}
        self.assertEqual(plan(old, old, {}).candidate_if_current(old), {})

    def test_stale_local_identity_includes_metadata(self):
        local = {"a": file()}
        result = plan(local, local, {"a": file(b"new")})
        for changed in ({"a": file(mode=0o600)}, {"a": file(gid=7)}, {}, {"a": file(b"late")}):
            with self.assertRaisesRegex(ValueError, "stale"):
                result.candidate_if_current(changed)

    def test_order_independent_and_no_mutation(self):
        a = {"b": LINK, "a": file(b"\xff")}
        b = dict(reversed(list(a.items())))
        self.assertEqual(plan(a, a, b), plan(b, a, a))
        self.assertEqual(list(a), ["b", "a"])

    def test_reject_invalid_paths_and_topology(self):
        for path in ("", "/a", "a/../b", "./a", "a//b", "a\0b", "a/"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                plan({}, {path: file()}, {})
        for tree in ({"a/b": file()}, {"a": LINK, "a/b": file()}):
            with self.assertRaises(ValueError):
                plan({}, tree, {})

    def test_reject_unsupported_entries(self):
        for args in (("device", 0, 0, 0), ("file", -1, 0, 0),
                     ("file", 0, -1, 0), ("directory", 0, 0, 0, b"x"),
                     ("symlink", 0, 0, 0, b"")):
            with self.assertRaises(ValueError):
                Entry(*args)


if __name__ == "__main__":
    unittest.main()
