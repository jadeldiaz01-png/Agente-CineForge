"""Internal composition for one protected, local batch job. No remote entry point."""
from __future__ import annotations
import base64,json,os,re,sqlite3,stat
from contextlib import closing
from pathlib import Path
from time import time
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from .youtube_batch_ledger import SharedBatchLedger
from .youtube_batch_worker import WorkerConfig,run_approved_item

def _exact_path(value:Path, *, directory=False):
    if not value.is_absolute() or value.resolve()!=value:
        raise ValueError("Unsafe protected path.")
    st=value.stat()
    if (directory and not stat.S_ISDIR(st.st_mode)) or (not directory and not stat.S_ISREG(st.st_mode)):
        raise ValueError("Unexpected protected path type.")
    if st.st_mode&0o022:raise ValueError("Protected path is group/world writable.")
    return value

def _read_job(root:Path,name:str):
    if not isinstance(name,str) or not re.fullmatch(r"[a-f0-9]{32}\.json",name):
        raise ValueError("Invalid inbox job name.")
    directory=os.open(_exact_path(root,directory=True),os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=directory)
        with os.fdopen(fd,"rb") as source:
            st=os.fstat(source.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_mode&0o022 or not 0<st.st_size<=65536:
                raise ValueError("Invalid inbox job.")
            raw=source.read(65537)
            if len(raw)>65536: raise ValueError("Oversized inbox job.")
    finally:
        os.close(directory)
    def unique(pairs):
        result={}
        for k,v in pairs:
            if k in result: raise ValueError("Duplicate field.")
            result[k]=v
        return result
    item=json.loads(raw,object_pairs_hook=unique)
    if type(item) is not dict or set(item)!={"receipt","proof","item_id","media_name","metadata"} or item["item_id"]!=name[:-5]:
        raise ValueError("Inbox identity mismatch.")
    return item

def run_local_inbox(*,env,job_name,client,clock=time):
    """`env` must come from the supervisor, never from a remote request.
    The explicit migration and permission setup are performed by a separate deploy step.
    """
    if any(env.get(k)!="true" for k in ("YOUTUBE_BATCH_WORKER_ENABLED","YOUTUBE_MCP_PUBLIC_UPLOAD_ENABLED","YOUTUBE_PUBLIC_POSTING_AUDITED")):
        return "disabled"
    try:
        release=env["CINEFORGE_RELEASE_SHA"]
        if release!=env["YOUTUBE_APPROVED_RELEASE_SHA"] or not re.fullmatch(r"[a-f0-9]{40}",release):
            return "denied"
        owner=env["YOUTUBE_BATCH_OWNER_SUB"];issuer=env["YOUTUBE_BATCH_ISSUER"];channel=env["YOUTUBE_CHANNEL_ID"]
        if not all((owner,issuer,channel)):return "denied"
        def key(name):
            with _exact_path(Path(env[name])).open("rb") as source:
                out=load_pem_public_key(source.read(4097))
            if not isinstance(out,Ed25519PublicKey):raise ValueError("Invalid key type.")
            return out
        pinned=key("YOUTUBE_BATCH_ISSUER_PUBLIC_KEY_FILE")
        manual=key("YOUTUBE_OWNER_APPROVAL_PUBLIC_KEY_FILE")
        if pinned.public_bytes_raw()==manual.public_bytes_raw():
            return "denied"
        state=_exact_path(Path(env["YOUTUBE_BATCH_ISSUER_STATE_RO"]))
        ledger_path=_exact_path(Path(env["YOUTUBE_LEDGER_PATH"]))
        if state==ledger_path:return "denied"
        job=_read_job(Path(env["YOUTUBE_BATCH_INBOX"]),job_name)
        raw=base64.b64decode(job["receipt"],validate=True)
        proof=base64.b64decode(job["proof"],validate=True)
        def revoked(batch):
            try:
                with closing(sqlite3.connect(state.as_uri()+"?mode=ro",uri=True,timeout=3)) as db:
                    row=db.execute("SELECT state,payload,signature FROM approval_decisions WHERE lot=?",(batch,)).fetchone()
                # The protected issuer database must still contain this exact, unrevoked decision.
                return row!=("approve",raw,proof)
            except sqlite3.Error:
                return True
        cfg=WorkerConfig(pinned,issuer,owner,channel,release,
                         _exact_path(Path(env["YOUTUBE_ALLOWED_VIDEO_DIR"]),directory=True),
                         enabled=True,audited_public=True)
        return run_approved_item(config=cfg,receipt=raw,proof=proof,item_id=job["item_id"],name=job["media_name"],
                   metadata=job["metadata"],client=client,reservation=SharedBatchLedger(ledger_path),revoked=revoked,clock=clock)
    except (KeyError,ValueError,OSError,TypeError,sqlite3.Error,RecursionError):
        return "denied"
