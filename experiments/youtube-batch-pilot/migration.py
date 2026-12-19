"""Offline migration candidate. Existing youtube_uploads rows are never modified."""
import sqlite3
from contextlib import closing

EXPECTED=("idempotency_key","channel_id","created_at","status","video_id")

def add_batch_map(path):
    with closing(sqlite3.connect(path,timeout=10)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        old=db.execute("PRAGMA table_info(youtube_uploads)").fetchall()
        if tuple(c[1] for c in old)!=EXPECTED or old[0][5]!=1:
            raise ValueError("unsupported legacy schema")
        db.execute("""CREATE TABLE IF NOT EXISTS batch_map (
                   batch TEXT NOT NULL CHECK(length(batch)=32),
                   item TEXT PRIMARY KEY NOT NULL CHECK(length(item)=32))""")
        columns=db.execute("PRAGMA table_info(batch_map)").fetchall()
        if tuple((c[1],c[5],c[3]) for c in columns)!=(("batch",0,1),("item",1,1)):
            raise ValueError("unsupported batch schema")
