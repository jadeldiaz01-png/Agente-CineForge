"""Deliver exact approved jobs to a local inbox, without overwriting any job."""
from __future__ import annotations
import base64
from hashlib import sha256
import os,re,secrets,sqlite3,stat
from contextlib import closing
from pathlib import Path
try:
    from .youtube_batch_approval import canonical,validate_receipt
except ImportError:
    if __package__: raise
    from youtube_batch_approval import canonical,validate_receipt

def _decision(path,lot):
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
        return db.execute("SELECT state,payload,signature FROM approval_decisions WHERE lot=?",(lot,)).fetchone()

def _deliver(dfd,name,content):
    temp=".tmp-"+secrets.token_hex(20)
    fd=os.open(temp,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=dfd)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(content)
            os.fchmod(f.fileno(),0o640)
            f.flush();os.fsync(f.fileno())
        try:
            os.link(temp,name,src_dir_fd=dfd,dst_dir_fd=dfd,follow_symlinks=False)
        except FileExistsError:
            fd_existing=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=dfd)
            with os.fdopen(fd_existing,"rb") as retained:
                st=os.fstat(retained.fileno())
                if (not stat.S_ISREG(st.st_mode) or st.st_size!=len(content) or st.st_mode&0o022
                    or retained.read(len(content)+1)!=content):
                    raise ValueError("Conflicting job already exists.")
        os.fsync(dfd)
    finally:
        os.unlink(temp,dir_fd=dfd)

def enqueue_approved(*,state:Path,inbox:Path,lot:str,entries:dict,key,issuer,owner,channel,release,now:int):
    """The issuer state is authoritative; entries supply only locally staged filenames/metadata."""
    if (not re.fullmatch(r"[0-9a-f]{32}",lot) or not state.is_absolute() or state.resolve()!=state
        or not state.is_file() or state.stat().st_mode&0o022
        or not inbox.is_absolute() or inbox.resolve()!=inbox or not inbox.is_dir() or inbox.stat().st_mode&0o022):
        raise ValueError("Invalid protected path.")
    original=_decision(state,lot)
    if not original or original[0]!="approve": raise ValueError("Approval missing.")
    _,raw,proof=original
    batch=validate_receipt(raw,proof,key=key,issuer=issuer,owner=owner,channel=channel,
                          release=release,now=now,is_revoked=lambda _: _decision(state,lot)!=original)
    if batch.batch!=lot or set(entries)!={x.id for x in batch.items}:
        raise ValueError("Unexpected jobs for lot.")
    pending=[]
    for item in batch.items:
        e=entries[item.id]
        if type(e) is not dict or set(e)!={"name","metadata"} or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,110}\.mp4",e["name"]):
            raise ValueError("Invalid entry.")
        if sha256(canonical(e["metadata"])).hexdigest()!=item.metadata_sha256:
            raise ValueError("Metadata not approved.")
        body=canonical(dict(receipt=base64.b64encode(raw).decode("ascii"),proof=base64.b64encode(proof).decode("ascii"),
                            item_id=item.id,media_name=e["name"],metadata=e["metadata"]))
        if len(body)>65536:raise ValueError("Oversized job.")
        pending.append((item.id+".json",body))
    dfd=os.open(inbox,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        for name,body in pending:
            if _decision(state,lot)!=original:raise ValueError("Approval changed.")
            _deliver(dfd,name,body)
    finally:
        os.close(dfd)
    return tuple(n for n,_ in pending)
