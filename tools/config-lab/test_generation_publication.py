"""Actual private filesystem and process-crash fixtures, not physical loss."""
from multiprocessing import get_context
from pathlib import Path
import signal
import sqlite3
import tempfile
import unittest

from configuration_merge import Entry
from generation_contract import prepare, digest
from generation_migration import create_fixture, read_settings
from generation_publication import publish, observe, SOURCE, CANDIDATE, CONFIG, MARKER


DIR = Entry("directory", 0o755, 0, 0)


def file(data):
    return Entry("file", 0o644, 0, 0, data)


def trees():
    return ({"demo": DIR, "demo/preferences.conf": file(b"default"), "demo/theme.conf": file(b"old")},
            {"demo": DIR, "demo/preferences.conf": file(b"user"), "demo/theme.conf": file(b"old")},
            {"demo": DIR, "demo/preferences.conf": file(b"default"), "demo/theme.conf": file(b"new")})


def prepared():
    return prepare("a"*64, "b"*64, *trees())


def init(root):
    source = root / SOURCE
    create_fixture(source)
    with sqlite3.connect(source) as db:
        db.execute("INSERT INTO settings VALUES (?,?)", (1, b"original\x00\xff"))
    return digest(source.read_bytes())


def worker(root, point, pipe):
    def pause(current):
        if current == point:
            pipe.send(current)
            pipe.recv()  # parent terminates this child, no cleanup handler
    try:
        publish(root, prepared(), lambda: trees()[1], pause)
    finally:
        pipe.close()


class PublicationTests(unittest.TestCase):
    def test_policy_and_identity(self):
        old, local, new = trees()
        item = prepared()
        self.assertIn(b"75736572", item.config(local))
        for invalid in ({"demo/secret": file(b"x")}, {"demo/preferences.conf": Entry("symlink",0o777,0,0,b"x")},
                        {"demo/preferences.conf": Entry("file",0o4644,0,0,b"x")}):
            with self.assertRaises(ValueError):
                prepare("a"*64,"b"*64,old,{**local,**invalid},new)
        with self.assertRaises(ValueError):
            prepare("a"*64,"a"*64,old,local,new)
        with self.assertRaises(ValueError):
            prepare("unknown","b"*64,old,local,new)
        with self.assertRaises(ValueError):
            prepare("a"*64,"b"*64,old,local,{**new,"demo/preferences.conf":file(b"conflict")})
        self.assertEqual(item,prepare("a"*64,"b"*64,old,dict(reversed(list(local.items()))),new))

    def test_success_and_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            before=init(root)
            publish(root,prepared(),lambda: trees()[1])
            self.assertEqual(observe(root,prepared(),trees()[1]),"published")
            self.assertEqual(digest((root/SOURCE).read_bytes()),before)
            self.assertEqual(read_settings(root/CANDIDATE,2),[(1,b"original\x00\xff",None)])
            original=(root/MARKER).read_bytes()
            for data in (original+b"\n",original.replace(b'"schema":1',b'"schema":2'),
                         original.replace(b'"candidate_schema":2',b'"candidate_schema":3')):
                (root/MARKER).write_bytes(data)
                with self.assertRaises(ValueError):
                    observe(root,prepared(),trees()[1])
            (root/MARKER).write_bytes(original)
            (root/CONFIG).write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                observe(root,prepared(),trees()[1])
            with self.assertRaises(FileExistsError):
                publish(root,prepared(),lambda: trees()[1])

    def test_late_config_and_database_change_block_marker(self):
        for change in ("config","database"):
            with self.subTest(change=change),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                init(root)
                local=trees()[1]
                def late(point):
                    if point=="before_marker":
                        if change=="config":
                            local["demo/preferences.conf"]=file(b"late")
                        else:
                            with sqlite3.connect(root/SOURCE) as db:
                                db.execute("UPDATE settings SET value=?",(b"late",))
                with self.assertRaisesRegex(ValueError,"stale"):
                    publish(root,prepared(),lambda: local,late)
                self.assertEqual(observe(root,prepared(),local),"unpublished")
                self.assertFalse((root/MARKER).exists())
                self.assertEqual(read_settings(root/SOURCE,1),[(1,b"late" if change=="database" else b"original\x00\xff")])
                if change=="config":
                    self.assertEqual(local["demo/preferences.conf"],file(b"late"))

    def test_sigkill_publication_boundary(self):
        ctx=get_context("fork")
        for point in ("database_staged","before_marker","marker_linked","marker_synced"):
            with self.subTest(point=point),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                old_digest=init(root)
                parent,child=ctx.Pipe()
                p=ctx.Process(target=worker,args=(root,point,child))
                p.start()
                child.close()
                try:
                    self.assertTrue(parent.poll(10),"missing child checkpoint")
                    self.assertEqual(parent.recv(),point)
                    p.kill()
                    p.join(5)
                    self.assertEqual(p.exitcode,-signal.SIGKILL)
                finally:
                    if p.is_alive():
                        p.kill()
                        p.join(5)
                    parent.close()
                    p.close()
                self.assertEqual(digest((root/SOURCE).read_bytes()),old_digest)
                state="published" if point.startswith("marker_") else "unpublished"
                self.assertEqual(observe(root,prepared(),trees()[1]),state)
                self.assertEqual(read_settings(root/CANDIDATE,2),[(1,b"original\x00\xff",None)])
                with self.assertRaises(FileExistsError):
                    publish(root,prepared(),lambda: trees()[1])


if __name__=="__main__":
    unittest.main()
