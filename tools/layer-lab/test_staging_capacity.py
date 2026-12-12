"""Arithmetic and actual filesystem observation; no privileged writes."""
import subprocess,tempfile,unittest
from pathlib import Path
SCRIPT=Path(__file__).with_name("staging_capacity.sh").resolve()
def run(command,*args):
    return subprocess.run(["bash","-c",'source "$1"; shift; '+command,"bash",str(SCRIPT),*map(str,args)],capture_output=True,text=True,check=False)
class StagingCapacity(unittest.TestCase):
    def test_rounding_and_margin(self):
        p=run('stage_required_bytes "$@"',96252,44562,4096)
        self.assertEqual(p.returncode,0)
        self.assertEqual(int(p.stdout),134361088)
    def test_invalid_input(self):
        for values in [(0,1,4096),("01",1,4096),(1,1,0),(1073741825,1,4096),(1,1,1048577),("-1",1,4096)]:
            self.assertEqual(run('stage_required_bytes "$@"',*values).returncode,2)
    def test_actual_statfs(self):
        with tempfile.TemporaryDirectory() as directory:
            p=run('stage_capacity "$@"',directory,96252,44562)
            available,required,unit=map(int,p.stdout.split())
            self.assertEqual(required,((96252+44562+unit-1)//unit)*unit+134217728)
            self.assertEqual(p.returncode,int(available<required))
