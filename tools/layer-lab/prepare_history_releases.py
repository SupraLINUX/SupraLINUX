"""Sign only exact ephemeral lab BLS/boot assets and inventory."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy-lab"))
from release_identity import FILES,MAX_FILE,canonical

def identity(path):
    if not 0<path.stat().st_size<=MAX_FILE:
        raise ValueError("lab asset exceeds signed envelope bound")
    with path.open("rb") as stream:
        return {"sha256":hashlib.file_digest(stream,"sha256").hexdigest(),"size":path.stat().st_size}

def main(out,lab,prefix):
    if prefix not in ("rootfs-history","rootfs-history-recovery"):
        raise ValueError("unsupported history signing lane")
    root=lab/"stage/lab"
    anchor=root/"anchor"
    anchor.mkdir()
    releases=root/"releases"
    releases.mkdir()
    evidence=out/(prefix+"-signatures")
    evidence.mkdir()
    shared=releases/"assets"
    shared.mkdir()
    shutil.copyfile(lab/"kernel",shared/"vmlinuz")
    shutil.copyfile(lab/"initrd",shared/"initrd.img")
    inventories={"staged":"rootfs-layer-base-before.txt","layer":"rootfs-layer-layer-installed.txt","layer-next":"rootfs-layer-layer-installed.txt"}
    with tempfile.TemporaryDirectory(prefix="supra-history-sign-") as home:
        def gpg(*args):
            return subprocess.run(["/usr/bin/gpg","--homedir",home,"--batch",
                "--pinentry-mode","loopback","--passphrase","",*args],
                stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                check=True,timeout=30).stdout
        try:
            uid="Supra disposable history signer"
            gpg("--quick-generate-key",uid,"ed25519","sign","0")
            listing=gpg("--with-colons","--list-keys",uid).decode("ascii")
            fingerprints=[l.split(":")[9] for l in listing.splitlines() if l.startswith("fpr:")]
            if len(fingerprints)!=1: raise ValueError("unexpected signing identity")
            fingerprint=fingerprints[0]
            (anchor/"trusted.gpg").write_bytes(gpg("--export",fingerprint))
            (anchor/"fingerprint").write_text(fingerprint+"\n")
            shutil.copyfile(anchor/"trusted.gpg",evidence/"trusted.gpg")
            shutil.copyfile(anchor/"fingerprint",evidence/"fingerprint")
            for role,inventory in inventories.items():
                bundle=releases/role
                bundle.mkdir()
                shutil.copyfile(lab/(role+".conf"),bundle/"candidate.conf")
                shutil.copyfile(out/inventory,bundle/"inventory.txt")
                for name in ("vmlinuz","initrd.img"):
                    os.link(shared/name,bundle/name)
                assets={n:identity(bundle/n) for n in FILES}
                manifest={"schema":1,"channel":"lab","candidate":assets["candidate.conf"]["sha256"],"assets":assets}
                (bundle/"manifest.json").write_bytes(canonical(manifest))
                gpg("--local-user",fingerprint,"--output",str(bundle/"manifest.sig"),"--detach-sign",str(bundle/"manifest.json"))
                # Only public envelope evidence, never the third-party assets.
                role_out=evidence/role
                role_out.mkdir()
                for name in ("manifest.json","manifest.sig"):
                    shutil.copyfile(bundle/name,role_out/name)
        finally:
            subprocess.run(["/usr/bin/gpgconf","--homedir",home,"--kill","all"],
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10,check=False)

if __name__=="__main__": main(Path(sys.argv[1]),Path(sys.argv[2]),sys.argv[3] if len(sys.argv)==4 else "rootfs-history")
