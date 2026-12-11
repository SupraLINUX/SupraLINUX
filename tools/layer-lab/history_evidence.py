"""Host oracle: exact record chain, boot sequence, BLS inventory and native confirmation."""
import hashlib
import json
from pathlib import Path
import sys
import subprocess
import tempfile


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(obj):
    return (json.dumps(obj,sort_keys=True,separators=(",",":"))+"\n").encode()


def verify(prefix,lab):
    ids=[sha((lab/(role+".conf")).read_bytes()) for role in ("staged","layer","layer-next")]
    inv=json.loads((lab/"inventories.json").read_text())
    signed=[]
    trust_dir=Path(prefix+"-signatures")
    fingerprint=(trust_dir/"fingerprint").read_text().strip()
    if len(fingerprint)!=40: raise ValueError("invalid host signing fingerprint")
    def asset(path):
        with path.open("rb") as stream:
            return {"sha256":hashlib.file_digest(stream,"sha256").hexdigest(),"size":path.stat().st_size}
    boot_assets={"vmlinuz-linux-lts":asset(lab/"kernel"),"initramfs-linux-lts.img":asset(lab/"initrd")}
    roles=("staged","layer","layer-next")
    inventory_files=("rootfs-layer-base-before.txt","rootfs-layer-layer-installed.txt","rootfs-layer-layer-installed.txt")
    # Verify public evidence independently of CandidateTrust and check it
    # against the actual host sources that were compared to the ESP.
    with tempfile.TemporaryDirectory(prefix="supra-history-oracle-") as home:
        for index,role in enumerate(roles):
            directory=trust_dir/role
            manifest_path=directory/"manifest.json"
            raw=manifest_path.read_bytes()
            expected_manifest={"schema":1,"channel":"lab","candidate":ids[index],"assets":{
                "candidate.conf":asset(lab/(role+".conf")),"vmlinuz":boot_assets["vmlinuz-linux-lts"],
                "initrd.img":boot_assets["initramfs-linux-lts.img"],
                "inventory.txt":asset(Path(prefix).parent/inventory_files[index])}}
            if raw!=canonical(expected_manifest) or expected_manifest["assets"]["inventory.txt"]["sha256"]!=inv[role]:
                raise ValueError("signed host source mismatch")
            proc=subprocess.run(["/usr/bin/gpgv","--homedir",home,"--keyring",str(trust_dir/"trusted.gpg"),
                    "--status-fd","1",str(directory/"manifest.sig"),str(manifest_path)],
                    stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=10)
            valid=[line.split()[2] for line in proc.stdout.decode("ascii").splitlines() if line.startswith("[GNUPG:] VALIDSIG ")]
            if valid!=[fingerprint]: raise ValueError("host signature signer mismatch")
    def receipt(event,index,entry):
        return {"event":event,"candidate":ids[index],"entry":entry,
                "inventory_sha256":inv[roles[index]],"boot_assets":boot_assets}
    expected=[
        ("publish-b",[("publish_b","staged","clean",4,0)],["supra-history-a.conf","supra-history-b+2.conf"]),
        ("trial-b",[("trial_b","layer","indeterminate",4,0),("confirm_b","layer","good",5,1)],["supra-history-a.conf","supra-history-b.conf"]),
        ("publish-c",[("publish_c","layer","clean",9,1)],["supra-history-a.conf","supra-history-b.conf","supra-history-c+2.conf"]),
        ("trial-c",[("trial_c","layer-next","indeterminate",9,1)],["supra-history-a.conf","supra-history-b.conf","supra-history-c+1-1.conf"]),
        ("exhausted-c",[("exhausted_c","layer-next","dirty",9,1)],["supra-history-a.conf","supra-history-b.conf","supra-history-c+0-2.conf"]),
        ("rollback-c",[("rollback_c","layer","clean",10,1)],["supra-history-a.conf","supra-history-b.conf","supra-history-c+0-2.conf"]),
        ("persist-b",[("persist_b","layer","clean",10,1)],["supra-history-a.conf","supra-history-b.conf","supra-history-c+0-2.conf"])]
    chain=[]
    for i,(a,b,phase) in enumerate([(0,1,p) for p in ("prepared","staged","publish_intent","published","confirmed")]+[(1,2,p) for p in ("prepared","staged","publish_intent","published","rolled_back")],1):
        chain.append({"schema":1,"seq":i,"previous_hash":sha(canonical(chain[-1])) if chain else "0"*64,
                      "previous":ids[a],"candidate":ids[b],"phase":phase})
    # Independent expectations; do not import the implementation under test.
    # Each tuple carries label, assessment, exhausted identity index, journal
    # prefix length, known-good index, active index, booted index, recommendation, idle.
    projections={
        "publish-b":[("before-publish-b","clean",None,0,0,None,0,"no_transaction",True)],
        "trial-b":[("trial-b","counted",None,4,0,1,1,"await_health",False),
                   ("before-confirm-b","confirmed",None,4,0,1,1,"record_confirmed",False),
                   ("after-confirm-b","confirmed",None,5,1,None,1,"terminal_consistent",True)],
        "publish-c":[("before-publish-c","clean",None,5,1,None,1,"terminal_consistent",True)],
        "trial-c":[("trial-c","counted",None,9,1,2,2,"await_health",False)],
        "exhausted-c":[("exhausted-c","exhausted",None,9,1,2,2,"await_fallback",False)],
        "rollback-c":[("before-rollback-c","fallback",2,9,1,2,1,"record_rollback",False),
                      ("after-rollback-c","fallback",2,10,1,None,1,"terminal_consistent",True)],
        "persist-b":[("persist-b","fallback",2,10,1,None,1,"terminal_consistent",True)],
    }
    observations=[]
    status_observations=[]
    transaction_observations=[]
    efi_samples=[]
    for phase,steps,names in expected:
        lines=Path(prefix+"-"+phase+"-console.log").read_text(errors="replace").splitlines()
        reports=[json.loads(x.split("=",1)[1]) for x in lines if x.startswith("SUPRA_HISTORY_REPORT=")]
        if len(reports)!=len(steps) or lines.count("SUPRA_HISTORY_READY")!=1 or lines.count("SUPRA_TARGET_BOOT_READY")!=1:
            raise ValueError("Incomplete boot "+phase)
        for report,(step,role,status,n,good) in zip(reports,steps):
            count={"trial_b":"/loader/entries/supra-history-b+1-1.conf","confirm_b":"/loader/entries/supra-history-b+1-1.conf",
                   "trial_c":"/loader/entries/supra-history-c+1-1.conf","exhausted_c":"/loader/entries/supra-history-c+0-2.conf"}.get(step,"none")
            selected="supra-history-"+{"staged":"a","layer":"b","layer-next":"c"}[role]+".conf"
            if report!={"step":step,"role":role,"selected":selected,"count":count,"status":status,"inventory":inv[role],
                        "known_good":ids[good],"records":chain[:n]}:
                raise ValueError("Wrong history "+step)
        statuses=[json.loads(x.split("=",1)[1]) for x in lines if x.startswith("SUPRA_HISTORY_STATUS=")]
        wanted=[]
        for label,assessment,exhausted,n,good,active,booted,recommendation,idle in projections[phase]:
            wanted.append({"label":label,"assessment":assessment,
                           "exhausted_candidate":None if exhausted is None else ids[exhausted],
                           "projection":{"schema":1,"journal_head":sha(canonical(chain[n-1])) if n else "0"*64,
                                         "known_good":ids[good],"active_candidate":None if active is None else ids[active],
                                         "phase":chain[n-1]["phase"] if n else None,"transactions":0 if not n else 1 if n<=5 else 2,
                                         "booted":ids[booted],"recommendation":recommendation,"idle_consistent":idle}})
        if statuses!=wanted:
            raise ValueError("Wrong deployment status evidence "+phase)
        if phase=="trial-b":
            native=lines.index("SUPRA_HISTORY_NATIVE_GOOD")
            status_lines=[i for i,x in enumerate(lines) if x.startswith("SUPRA_HISTORY_STATUS=")]
            if not status_lines[0]<native<status_lines[1]<status_lines[2]:
                raise ValueError("Confirmation projection before native good")
        status_observations.extend(statuses)
        # For every status projection and every transaction plan/check,
        # expect the independently sampled EFI identity and exact head.
        sample_lines=[i for i,x in enumerate(lines) if x.startswith("SUPRA_HISTORY_EFI_SAMPLE=")]
        samples=[json.loads(lines[i].split("=",1)[1]) for i in sample_lines]
        expected_samples=[]
        for projection in wanted:
            boot=projection["projection"]["booted"]
            selection="supra-history-"+("a" if boot==ids[0] else "b" if boot==ids[1] else "c")+".conf"
            assessment=projection["assessment"]
            count={"counted":"/loader/entries/supra-history-"+("b" if boot==ids[1] else "c")+"+1-1.conf",
                   "confirmed":"/loader/entries/supra-history-b+1-1.conf",
                   "exhausted":"/loader/entries/supra-history-c+0-2.conf"}.get(assessment,"none")
            expected_samples.append({"selected":selection,"count":count,"assessment":assessment,
                                     "head":projection["projection"]["journal_head"]})
        if phase in ("publish-b","publish-c"):
            offset=0 if phase=="publish-b" else 5
            # plan + execute admission + check after begin, after stage,
            # after staged append, after intent append.
            for n in (offset,offset,offset+1,offset+1,offset+2,offset+3):
                expected_samples.append(dict(expected_samples[0],
                    head=sha(canonical(chain[n-1])) if n else "0"*64))
        if samples!=expected_samples:
            raise ValueError("Wrong live EFI observation sequence "+phase)
        for index in [i for i,x in enumerate(lines) if x.startswith("SUPRA_HISTORY_STATUS=")]:
            if not any(i<index for i in sample_lines):
                raise ValueError("Status without preceding EFI sample")
        efi_samples.extend(samples)
        tx_lines=[i for i,x in enumerate(lines) if x.startswith("SUPRA_HISTORY_TRANSACTION=")]
        tx_records=[json.loads(lines[i].split("=",1)[1]) for i in tx_lines]
        if phase in ("publish-b","publish-c"):
            offset=0 if phase=="publish-b" else 5
            prev,candidate=(0,1) if offset==0 else (1,2)
            expected_tx=[{"event":event,"previous":ids[prev],"candidate":ids[candidate],
                          "head":sha(canonical(chain[offset+n-1]))}
                         for event,n in (("stage_verified",1),("entry_synced",3),
                                         ("publication_verified",3),("journal_published",4))]
            status_line=next(i for i,x in enumerate(lines) if x.startswith("SUPRA_HISTORY_STATUS="))
            report_line=next(i for i,x in enumerate(lines) if x.startswith("SUPRA_HISTORY_REPORT="))
            if tx_records!=expected_tx or not status_line<tx_lines[0]<tx_lines[1]<tx_lines[2]<tx_lines[3]<report_line:
                raise ValueError("Wrong transaction boundary evidence "+phase)
            transaction_observations.extend(tx_records)
        elif tx_records:
            raise ValueError("Unexpected transaction publication evidence "+phase)
        if lines.count("SUPRA_HISTORY_NATIVE_GOOD")!=(1 if phase=="trial-b" else 0):
            raise ValueError("Unexpected native good")
        entries=Path(prefix+"-"+phase+"-entries.txt").read_text().splitlines()
        if sorted(x.rsplit("/",1)[-1] for x in entries if x.strip())!=sorted(names):
            raise ValueError("Wrong ESP entries "+phase)
        # Independent expected signed destination identities for each boot
        # and each actual publication. Counted renames preserve bytes.
        signed_lines=[i for i,x in enumerate(lines) if x.startswith("SUPRA_HISTORY_SIGNED=")]
        received=[json.loads(lines[i].split("=",1)[1]) for i in signed_lines]
        expected_signed={
            "publish-b":[receipt("boot",0,"supra-history-a.conf"),receipt("published",1,"supra-history-b+2.conf")],
            "trial-b":[receipt("boot",1,"supra-history-b+1-1.conf"),receipt("boot",1,"supra-history-b.conf")],
            "publish-c":[receipt("boot",1,"supra-history-b.conf"),receipt("published",2,"supra-history-c+2.conf")],
            "trial-c":[receipt("boot",2,"supra-history-c+1-1.conf")],
            "exhausted-c":[receipt("boot",2,"supra-history-c+0-2.conf")],
            "rollback-c":[receipt("boot",1,"supra-history-b.conf")],
            "persist-b":[receipt("boot",1,"supra-history-b.conf")],
        }[phase]
        if received!=expected_signed: raise ValueError("wrong signed destination receipt "+phase)
        if signed_lines[0]>=sample_lines[0]: raise ValueError("boot verified after observation")
        if phase in ("publish-b","publish-c") and not tx_lines[1]<signed_lines[1]<tx_lines[2]:
            raise ValueError("destination not verified before journal publication")
        if phase=="trial-b" and not signed_lines[0]<native<signed_lines[1]<status_lines[1]:
            raise ValueError("signed counted boot or stable rename order")
        signed.extend(received)
        observations.extend(reports)
    result={"schema":2,"signed_esp_destination_verified":True,"signed_release_receipts":signed,
            "signed_release_receipt_count":len(signed),"production_root_attestation_verified":False,
            "signer_fingerprint":fingerprint,"three_distinct_bls_identities":len(set(ids))==3,
            "native_consecutive_rollback_verified":True,"history_records":10,"boots":7,
            "known_good":ids[1],"physical_power_loss_verified":False,"production_health_verified":False,
            "observations":observations,"deployment_status_verified":True,
            "status_observation_count":len(status_observations),"status_observations":status_observations,
            "lab_bls_observation_adapter_verified":True,"production_observation_adapter_verified":False,
            "cooperative_transaction_backend_verified":True,"transaction_observations":transaction_observations,
            "transaction_publication_count":2,
            "fresh_efi_identity_samples_verified":True,"efi_samples":efi_samples,
            "efi_sample_count":len(efi_samples)}
    Path(prefix+"-report.json").write_text(json.dumps(result,sort_keys=True)+"\n")
    print(json.dumps(result,sort_keys=True))


if __name__=="__main__":verify(sys.argv[1],Path(sys.argv[2]))
