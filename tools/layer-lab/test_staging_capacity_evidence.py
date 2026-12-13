import unittest
from staging_capacity_evidence import verify
class CapacityOracle(unittest.TestCase):
    def test_exact_order_and_budget(self):
        plan={"installed_bytes":96252,"compressed_bytes":44562}
        raw="\n".join(f"SUPRA_STAGE_CAPACITY_{name}=268435456 134361088 4096" for name in ("BEFORE","AFTER_SNAPSHOT","BEFORE_INSTALL"))+"\nSUPRA_LAYER_PREPARED"
        self.assertTrue(verify(plan,raw)["real_btrfs_staging_preflight_verified"])
        for invalid in (raw.replace("134361088","134361089"),raw.replace("268435456","0"),raw.replace("AFTER_SNAPSHOT","BEFORE"),raw.replace("SUPRA_LAYER_PREPARED","")):
            with self.assertRaises((ValueError,StopIteration)):verify(plan,invalid)

    def test_actual_systemd_transport_and_duplicate(self):
        plan={"installed_bytes":96252,"compressed_bytes":44562}
        raw="\n".join(f"[   {i}.123456] supra-boot-probe[309]: SUPRA_STAGE_CAPACITY_{name}=5056901120 134361088 4096" for i,name in enumerate(("BEFORE","AFTER_SNAPSHOT","BEFORE_INSTALL"),7))+"\nSUPRA_LAYER_PREPARED"
        self.assertTrue(verify(plan,raw)["real_btrfs_staging_preflight_verified"])
        with self.assertRaises(ValueError):verify(plan,raw.replace("SUPRA_STAGE_CAPACITY_BEFORE=", "untrusted SUPRA_STAGE_CAPACITY_BEFORE="))
        with self.assertRaises(ValueError):verify(plan,raw+"\n"+raw.splitlines()[0])
