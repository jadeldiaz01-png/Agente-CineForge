"""Internal staging boundary for a verified batch item; this module cannot upload."""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib,json,os,re,stat
from pathlib import Path
from tempfile import TemporaryDirectory
try:
    from .youtube_batch_approval import VerifiedBatch, Item, canonical, matches_item
except ImportError:
    if __package__: raise
    from youtube_batch_approval import VerifiedBatch, Item, canonical, matches_item

@dataclass(frozen=True)
class SealedBatchMedia:
    item: Item
    path: Path
    metadata_bytes: bytes

@contextmanager
def stage_verified_item(*, verified: VerifiedBatch, item_id: str, root: Path, name: str,
                        metadata: dict, now: int):
    """`verified` is constructed only by receipt verification inside the trusted process."""
    if not isinstance(root,Path) or not root.is_absolute() or root.resolve()!=root:
        raise ValueError("Invalid batch media root.")
    if not isinstance(name,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,110}\.mp4",name):
        raise ValueError("Use an MP4 in the protected batch folder.")
    approved=tuple(i for i in verified.items if i.id==item_id)
    if len(approved)!=1: raise ValueError("Item not authorized.")
    item=approved[0]
    snapshot=canonical(metadata)
    if len(snapshot)>8192 or not matches_item(item,file_sha256=item.sha256,file_bytes=item.bytes,metadata=json.loads(snapshot),now=now,expires=verified.expires):
        raise ValueError("Item metadata or time not authorized.")
    folder=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        fd=os.open(name,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=folder)
        with os.fdopen(fd,"rb") as source, TemporaryDirectory(prefix="cineforge-batch-sealed-") as work:
            st=os.fstat(source.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size!=item.bytes or not 0<item.bytes<=128*1024*1024:
                raise ValueError("Unexpected batch file size or type.")
            out=Path(work)/"approved.mp4"
            digest=hashlib.sha256()
            written=0
            with out.open("xb") as sink:
                while data:=source.read(1024*1024):
                    written+=len(data)
                    if written>item.bytes: raise ValueError("File changed during sealing.")
                    digest.update(data);sink.write(data)
            if (digest.hexdigest(),written)!=(item.sha256,item.bytes):
                raise ValueError("File no longer matches approved item.")
            out.chmod(0o400)
            yield SealedBatchMedia(item,out,snapshot)
    finally:
        os.close(folder)
