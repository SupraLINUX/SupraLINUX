"""Experimental signed candidate bundle verification; no production trust.

A caller supplies an independent, already trusted public keyring and exact
primary signer fingerprint. Only fixed synthetic bundle names are supported.
GnuPG verifies detached signatures; no home-grown signature cryptography.
The journal's BLS digest remains the deployment identity; the signed envelope
binds that identity to boot assets and the package inventory. No rootfs
attestation, rollback/expiry policy, TUF implementation or Secure Boot.
"""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from deployment_journal import InvalidJournal, HEX

FILES=("candidate.conf","vmlinuz","initrd.img","inventory.txt")
MAX_META=64*1024
MAX_FILE=64*1024*1024


def canonical(manifest):
    return (json.dumps(manifest,sort_keys=True,separators=(",",":"),ensure_ascii=True)+"\n").encode("ascii")


def _stable_read(directory_fd,name,limit,*,retain):
    fd=os.open(name,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_NONBLOCK,
               dir_fd=directory_fd)
    try:
        before=os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or not 0<before.st_size<=limit:
            raise InvalidJournal("unexpected bundle file type/size")
        digest=hashlib.sha256()
        content=bytearray()
        total=0
        while True:
            part=os.read(fd,min(65536,limit-total+1))
            if not part: break
            total+=len(part)
            if total>limit: raise InvalidJournal("bundle file too large")
            digest.update(part)
            if retain: content.extend(part)
        after=os.fstat(fd)
        if total!=before.st_size or (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(
                after.st_size,after.st_mtime_ns,after.st_ctime_ns):
            raise InvalidJournal("bundle changed during read")
        return bytes(content) if retain else {"sha256":digest.hexdigest(),"size":total}
    finally:
        os.close(fd)


@dataclass(frozen=True)
class Anchor:
    keyring: bytes
    fingerprint: str
    def __post_init__(self):
        if (type(self.keyring) is not bytes or not 0<len(self.keyring)<=MAX_META
                or not isinstance(self.fingerprint,str)
                or not re.fullmatch(r"[0-9A-F]{40}",self.fingerprint)):
            raise ValueError("invalid lab trust anchor")


def _verify_signature(anchor,raw,signature):
    # Copy exact observed bytes to a private directory. Do not use the
    # bundle's keyring or a user's GPG home. Separate status from diagnostics.
    with tempfile.TemporaryDirectory(prefix="supra-lab-verify-") as work:
        root=Path(work)
        (root/"trusted.gpg").write_bytes(anchor.keyring)
        (root/"manifest").write_bytes(raw)
        (root/"signature").write_bytes(signature)
        result=subprocess.run(
            ["/usr/bin/gpgv","--homedir",work,"--keyring",str(root/"trusted.gpg"),
             "--status-fd","1",str(root/"signature"),str(root/"manifest")],
            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            env={"PATH":"/usr/bin:/bin","LC_ALL":"C"},timeout=10,check=False)
        statuses=[line.split() for line in result.stdout.decode("ascii",errors="strict").splitlines()
                  if line.startswith("[GNUPG:] ")]
        valid=[line for line in statuses if len(line)>2 and line[1]=="VALIDSIG"]
        bad={"BADSIG","ERRSIG","EXPSIG","EXPKEYSIG","REVKEYSIG","KEYEXPIRED","SIGEXPIRED","NO_PUBKEY","FAILURE","ERROR"}
        if (result.returncode!=0 or len(valid)!=1 or
                any(len(line)>1 and line[1] in bad for line in statuses)):
            raise InvalidJournal("release signature rejected")
        # VALIDSIG carries the signing fingerprint and optional primary
        # fingerprint. This lab accepts the pinned primary signer itself,
        # not delegated signing subkeys, rotation or multiple signatures.
        if valid[0][2]!=anchor.fingerprint:
            raise InvalidJournal("release signer not pinned")


class CandidateTrust:
    def __init__(self,directory,anchor:Anchor):
        if not isinstance(anchor,Anchor): raise ValueError("expected independent anchor")
        self.directory=Path(directory)
        self.anchor=anchor

    def __call__(self,candidate):
        if not isinstance(candidate,str) or not HEX.fullmatch(candidate):
            raise InvalidJournal("invalid candidate identity")
        try:
            fd=os.open(self.directory,os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC|os.O_NOFOLLOW)
            try:
                raw=_stable_read(fd,"manifest.json",MAX_META,retain=True)
                sig=_stable_read(fd,"manifest.sig",MAX_META,retain=True)
                _verify_signature(self.anchor,raw,sig)
                manifest=json.loads(raw)
                if (type(manifest) is not dict or set(manifest)!={"schema","channel","candidate","assets"}
                        or type(manifest["schema"]) is not int or manifest["schema"]!=1
                        or manifest["channel"]!="lab" or manifest["candidate"]!=candidate
                        or type(manifest["assets"]) is not dict or set(manifest["assets"])!=set(FILES)
                        or raw!=canonical(manifest)):
                    raise InvalidJournal("unexpected signed release manifest")
                expected={}
                for name in FILES:
                    info=manifest["assets"][name]
                    if (type(info) is not dict or set(info)!={"sha256","size"}
                            or not isinstance(info["sha256"],str) or not HEX.fullmatch(info["sha256"])
                            or type(info["size"]) is not int or not 0<info["size"]<=MAX_FILE):
                        raise InvalidJournal("invalid signed file identity")
                    expected[name]=_stable_read(fd,name,MAX_FILE,retain=False)
                if expected!=manifest["assets"] or expected["candidate.conf"]["sha256"]!=candidate:
                    raise InvalidJournal("signed release assets differ")
                # Re-read the envelope after asset verification; still only
                # a cooperating private directory, not an atomic hostile FS.
                if (_stable_read(fd,"manifest.json",MAX_META,retain=True)!=raw or
                        _stable_read(fd,"manifest.sig",MAX_META,retain=True)!=sig):
                    raise InvalidJournal("release envelope changed")
                return expected
            finally:
                os.close(fd)
        except (OSError,ValueError,UnicodeError,subprocess.SubprocessError) as exc:
            if isinstance(exc,InvalidJournal): raise
            raise InvalidJournal("release bundle verification failed") from exc

    def verify_esp(self,candidate,esp,inventory_sha256,*,entry_name=None):
        """Lab-only check of actual destination, not just the signed source.
        
        With no entry_name, verify the pre-publication boot assets and
        intended inventory. With an entry_name, independently read the
        durable BLS entry. Counted names do not change the BLS digest.
        Caller controls the private mount and exact fixture entry name.
        """
        expected=self(candidate)
        if inventory_sha256!=expected["inventory.txt"]["sha256"]:
            raise InvalidJournal("signed package inventory differs")
        if entry_name is not None and (not isinstance(entry_name,str) or
                not re.fullmatch(r"supra-history-[abc](?:\+[0-9]+(?:-[0-9]+)?)?\.conf",entry_name)):
            raise InvalidJournal("invalid lab BLS destination name")
        flags=os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC|os.O_NOFOLLOW
        try:
            fd=os.open(esp,flags)
            try:
                actual={}
                for name,source in (("vmlinuz-linux-lts","vmlinuz"),("initramfs-linux-lts.img","initrd.img")):
                    actual[name]=_stable_read(fd,name,MAX_FILE,retain=False)
                    if actual[name]!=expected[source]:
                        raise InvalidJournal("signed ESP boot asset differs")
                if entry_name is not None:
                    loader=os.open("loader",flags,dir_fd=fd)
                    try:
                        entries=os.open("entries",flags,dir_fd=loader)
                        try:
                            if _stable_read(entries,entry_name,MAX_FILE,retain=False)!=expected["candidate.conf"]:
                                raise InvalidJournal("signed destination BLS differs")
                        finally: os.close(entries)
                    finally: os.close(loader)
                return {"candidate":candidate,"entry":entry_name,
                        "inventory_sha256":inventory_sha256,"boot_assets":actual}
            finally: os.close(fd)
        except OSError as exc:
            raise InvalidJournal("ESP destination verification failed") from exc
