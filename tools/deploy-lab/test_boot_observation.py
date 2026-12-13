import hashlib
import unittest

from boot_observation import derive
from deployment_status import BootState

A,B,C = (hashlib.sha256(x).hexdigest() for x in (b"a",b"b",b"c"))


class BootObservationTests(unittest.TestCase):
    def check(self, state, **changes):
        inputs=dict(booted=B, selected="b.conf", count_path="none",
                    native="clean", entries={"a.conf":b"a","b.conf":b"b"},
                    latest_candidate=B)
        inputs.update(changes)
        value=derive(**inputs)
        self.assertEqual(value.assessment,state)
        return value

    def test_clean_and_exact_fallback(self):
        self.check(BootState.CLEAN)
        self.assertEqual(self.check(BootState.FALLBACK,
            latest_candidate=C,entries={"b.conf":b"b","c+0-2.conf":b"c"}).exhausted_candidate,C)
        self.check(BootState.CLEAN,latest_candidate=A,
                   entries={"b.conf":b"b","c+0-2.conf":b"c"})

    def test_counted_exhausted_and_confirmed(self):
        for native,name,state in (("indeterminate","b+1-1.conf",BootState.COUNTED),
                                  ("dirty","b+0-2.conf",BootState.EXHAUSTED)):
            self.check(state,native=native,count_path="/loader/entries/"+name,entries={name:b"b"})
        self.check(BootState.CONFIRMED,native="good",count_path="/loader/entries/b+1-1.conf",health_validated=True)

    def test_mismatches_fail_closed(self):
        baseline=dict(booted=B,selected="b.conf",count_path="none",native="clean",entries={"b.conf":b"b"})
        for changes in (dict(booted=A),dict(selected="a.conf"),dict(entries={"b.conf":b"a"}),
                        dict(entries={"b.conf":b"b","b+1-1.conf":b"b"}),
                        dict(entries={"b.conf":b"b","c.conf":b"b"}),
                        dict(native="good",count_path="/loader/entries/b+1-1.conf"),
                        dict(native="good",count_path="/loader/entries/c+1-1.conf",health_validated=True),
                        dict(native="dirty",count_path="/loader/entries/b+0-2.conf"),
                        dict(entries={"b.conf":b"b","../a.conf":b"a"}),
                        dict(native="indeterminate",count_path="/loader/entries/b+1-1.conf")):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                derive(**(baseline|changes))
