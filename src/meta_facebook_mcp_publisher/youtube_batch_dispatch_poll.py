"""Candidate read-only selector for committed approvals."""
from contextlib import closing
from pathlib import Path
import os, re, sqlite3, time
from meta_facebook_mcp_publisher.youtube_batch_dispatch import dispatch
def poll(env, now):
    if env.get("CINEFORGE_APPROVAL_DISPATCH_ENABLED") != "true" or any(k.startswith("YOUTUBE_") for k in env):
        raise ValueError("Dispatcher disabled or mixed environment")
    state=Path(env["CINEFORGE_APPROVAL_STATE"])
    if not state.is_absolute() or state.resolve()!=state or not state.is_file() or state.stat().st_mode&0o022:
        raise ValueError("Unsafe state")
    with closing(sqlite3.connect(state.as_uri()+"?mode=ro", uri=True, timeout=5)) as db:
        ids=db.execute("""SELECT lot FROM approval_decisions
          WHERE state='approve' AND CASE WHEN json_valid(payload) THEN
          json_extract(payload,'$.iat') <= ? AND json_extract(payload,'$.exp') > ?
          ELSE 0 END ORDER BY lot LIMIT 65""",(now,now)).fetchall()
    if len(ids)>64: raise ValueError("Approval scan over capacity")
    jobs=0
    for (lot,) in ids:
        if re.fullmatch(r"[a-f0-9]{32}",lot):
            jobs+=len(dispatch(env,lot,now))
    return jobs
if __name__=="__main__":
    print(poll(os.environ,int(time.time())))
