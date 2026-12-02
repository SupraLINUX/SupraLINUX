"""Three distinct root identities, single history and ESP, no host writes after initialization."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

from deployment_history import History
from entry_publication import identity, read_regular, sync_directory
from fat_barrier import sync_published

ROLES=("staged","layer","layer-next")
NAMES=("supra-history-a.conf","supra-history-b.conf","supra-history-c.conf")
B_COUNT="supra-history-b+2.conf"
B_TRIAL="supra-history-b+1-1.conf"
C_COUNT="supra-history-c+2.conf"
C_TRIAL="supra-history-c+1-1.conf"
C_EXHAUSTED="supra-history-c+0-2.conf"


def check(value, msg):
    if not value: raise ValueError(msg)


def main():
    role,selected,count,status,inventory,action=sys.argv[1:]
    entries=Path("/esp/loader/entries")
    data=[Path("/lab/"+x+".conf").read_bytes() for x in ROLES]
    ids=[identity(x) for x in data]
    expected=json.loads(Path("/lab/inventories.json").read_text())
    check(inventory==expected[role],"Wrong package inventory")
    selected_id=NAMES[ROLES.index(role)]
    check(selected==selected_id,"Wrong EFI selected entry")
    path=Path("/state/supra-history")
    if not path.exists():
        check(role=="staged","History absent on candidate")
        path.mkdir()
        sync_directory(path.parent)
    h=History(path,ids[0])
    def observe(names):
        check(set(p.name for p in entries.iterdir())==set(names),"Unexpected ESP inventory")
        for name,index in names.items():
            check(read_regular(entries/name)==data[index],"BLS bytes changed")
    def append(previous,candidate,phase):
        h.append(ids[previous],ids[candidate],phase,expected_hash=h.state().head)
    def publish(previous,candidate,name):
        for phase in ("prepared","staged","publish_intent"):
            append(previous,candidate,phase)
        check(not (entries/name).exists(),"Candidate already exists")
        fd,tmp=tempfile.mkstemp(prefix=".pending-",dir=entries)
        with os.fdopen(fd,"wb") as f:
            f.write(data[candidate]);f.flush();os.fsync(f.fileno())
        os.rename(tmp,entries/name)
        sync_published(entries,data[candidate],name)
        append(previous,candidate,"published")
    state=h.state()
    a,b,c=NAMES
    if action=="confirm":
        check(role=="layer" and count=="/loader/entries/"+B_TRIAL and status=="good" and state.phase=="published" and state.transactions==1,"Wrong native confirmation")
        observe({a:0,b:1})
        sync_published(entries,data[1],b)
        append(0,1,"confirmed")
        step="confirm_b"
    elif action=="observe":
        if role=="staged":
            check(count=="none" and status=="clean" and state.transactions==0,"Unexpected old fallback")
            observe({a:0})
            publish(0,1,B_COUNT)
            step="publish_b"
        elif role=="layer" and count=="/loader/entries/"+B_TRIAL:
            check(status=="indeterminate" and state.transactions==1 and state.phase=="published","Unexpected B trial")
            observe({a:0,B_TRIAL:1})
            step="trial_b"
        elif role=="layer" and count=="none":
            check(status=="clean" and state.known_good==ids[1],"B not confirmed")
            if state.transactions==1:
                check(state.phase=="confirmed","Unexpected B terminal state")
                observe({a:0,b:1})
                publish(1,2,C_COUNT)
                step="publish_c"
            else:
                observe({a:0,b:1,C_EXHAUSTED:2})
                if state.phase=="published":
                    append(1,2,"rolled_back")
                    step="rollback_c"
                else:
                    check(state.phase=="rolled_back","Unexpected terminal state")
                    step="persist_b"
        elif role=="layer-next":
            check(state.transactions==2 and state.phase=="published" and state.known_good==ids[1],"Wrong C transaction")
            if count=="/loader/entries/"+C_TRIAL:
                check(status=="indeterminate","Wrong C trial")
                observe({a:0,b:1,C_TRIAL:2})
                step="trial_c"
            else:
                check(count=="/loader/entries/"+C_EXHAUSTED and status=="dirty","Wrong exhausted C")
                observe({a:0,b:1,C_EXHAUSTED:2})
                step="exhausted_c"
            # Deliberate lab rejection, not an assessment of package health.
        else: raise ValueError("Unexpected boot")
    else: raise ValueError("Unknown action")
    with os.fdopen(3,"w",closefd=False) as serial:
        print("SUPRA_HISTORY_REPORT="+json.dumps({"step":step,"role":role,"selected":selected,"count":count,
              "status":status,"inventory":inventory,"known_good":h.state().known_good,
              "records":h.read()},sort_keys=True),file=serial,flush=True)


if __name__=="__main__": main()
