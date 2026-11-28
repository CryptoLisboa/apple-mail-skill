#!/usr/bin/env python3
"""Turn judge verdicts into the manifest (the frozen list move.py may move).

A message enters the manifest only if verdicts.load() calls it junk: its shard has both judge
files, the first judge wrote a valid junk row, and the rescue judge did not list it. It must also
be in table pool (so it passed the hard exclusions) and mail.db must be the snapshot the shards
were cut from.

  python3 -I to_manifest.py            # report only
  python3 -I to_manifest.py --commit   # write rows to manifest as batch judge-YYYY-MM-DD
"""
import time
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # siblings; -I drops the script dir
sys.dont_write_bytecode = True

import config
import verdicts


def main():
    db = config.db()
    config.require_stage(db, "judge")
    junk, keep, unjudged = verdicts.load(db, "judge")
    why = {}
    for r in keep.values():
        k = r.split(":")[0]
        why[k] = why.get(k, 0) + 1
    print(f"junk {len(junk)}; kept {len(keep)} {why}; shards not fully judged: {unjudged or 'none'}")
    if "--commit" not in sys.argv:
        return
    batch = time.strftime("judge-%Y-%m-%d")
    for rid in sorted(junk):
        db.execute("""INSERT OR IGNORE INTO manifest
            SELECT ?, rid, account, mailbox_id, mailbox, remote_id, msgid_hdr, real_sender, sender_addr, sender_name,
                   subject, date_sent, date_received, size, 'judged junk' FROM msg WHERE rid = ?""", (batch, rid))
    db.commit()
    print("manifest:", db.execute("SELECT batch, COUNT(*) FROM manifest GROUP BY 1").fetchall())


if __name__ == "__main__":
    main()
