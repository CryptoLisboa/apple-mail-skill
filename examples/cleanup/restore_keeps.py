#!/usr/bin/env python3
"""After the holding-folder audit: move every message that is not judged junk back to INBOX (or to
MAIL_TEST_SOURCE in a rehearsal: keep it set as it was for move.py).

The destination must be the source folder this work dir's move log took the mail out of, and it
must exist: the script refuses otherwise and never creates a folder.

Keep set comes from verdicts.load(): rescued, first-judge keep, AND any message without a usable
verdict. Refuses while any audit shard lacks its two judge files. Ids are Mail ids in the holding
folder (table audit). Identity check: Mail's subject for that id must equal the snapshot's subject;
a keep that fails it is logged as FAILED and not moved: `checks.py holding` then fails while it is
in the holding folder, until you move it back by hand.
After each chunk the holding folder must have lost exactly the ids sent. Dry-run by default.
Needs Mail running, also for the dry-run. --execute runs on an iCloud account only.

NOTE: Mail rules treat a message moved into INBOX as new mail. Disable bulk-filing rules first.

  python3 -I restore_keeps.py [--execute]
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # siblings; -I drops the script dir
sys.dont_write_bytecode = True

import config
import mailas
import verdicts


def main():
    execute = "--execute" in sys.argv
    acct = config.acct()
    config.refuse_folder(config.INBOX, "the restore destination (MAIL_TEST_SOURCE)",
                         "Unset MAIL_TEST_SOURCE: keeps go back to INBOX.")
    config.trash()  # exits if MAIL_HOLD or the destination is the folder Mail names as this account's Trash or Junk
    if execute:
        config.require_icloud("restore_keeps.py --execute")
    db = config.db()
    dest = config.restore_dest(db)  # exits unless the move log's source is this folder and it exists
    config.require_stage(db, "audit")
    junk, keep, unjudged = verdicts.load(db, "audit")
    if unjudged:
        sys.exit(f"REFUSE: audit shards without both judge files: {unjudged}. Finish judging first.")
    subj = {h: s for h, s in db.execute("SELECT a.hid, m.subject FROM audit a JOIN msg m ON m.rid = a.rid")}
    done = {r[0] for r in db.execute("SELECT hid FROM audit_restore WHERE result='RESTORED'")}
    todo = [h for h in sorted(keep) if h not in done]
    hold = mailas.listing(acct, config.HOLD)
    ok = [h for h in todo if h in hold and mailas.norm(hold[h][1]) == mailas.norm(subj.get(h))]
    failed = [h for h in todo if h not in ok and h in hold]
    print(f"junk {len(junk)} keep {len(keep)} todo {len(todo)} verified {len(ok)} failed identity check {len(failed)} "
          f"already out of holding {len(todo) - len(ok) - len(failed)}", flush=True)
    if not execute:
        return
    now = lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())  # noqa: E731
    for h in failed:
        db.execute("INSERT OR REPLACE INTO audit_restore VALUES (?,?,?,?)", (h, keep[h], "FAILED identity check", now()))
    db.commit()
    for c in range(0, len(ok), 100):
        chunk = ok[c:c + 100]
        gone, extra, err = mailas.move_exact(acct, config.HOLD, dest, chunk)
        for h in chunk:
            db.execute("INSERT OR REPLACE INTO audit_restore VALUES (?,?,?,?)",
                       (h, keep[h], f"UNKNOWN ({err})" if gone is None else
                        "RESTORED" if h in gone else f"ERROR still in holding ({err or 'no error reported'})", now()))
        db.commit()
        if gone is None:
            raise SystemExit("STOP: could not re-read the holding folder after the move; rows logged UNKNOWN. Reopen Mail and rerun: "
                             f"keeps already in {dest} are skipped, the rest are retried.")
        print(f"chunk {c // 100 + 1}: sent {len(chunk)} restored {len(gone)} unexpectedly gone {sorted(extra)} error {err}", flush=True)
        if extra:
            raise SystemExit(f"STOP: the holding folder lost {len(extra)} message(s) that were not sent: {sorted(extra)[:10]}. Find them "
                             "(the source folder, or where a Mail rule or the owner moved them); if they are judged junk, move them "
                             "back to the holding folder by hand. Then `checks.py holding` and rerun the dry-run.")
        if not err and len(gone) != len(chunk):
            raise SystemExit(f"STOP: {len(chunk) - len(gone)} of {len(chunk)} keeps did not leave the holding folder and Mail reported "
                             "no error. They are logged as ERROR. Look at both folders in Mail, then rerun the dry-run.")
        if err:
            raise SystemExit("STOP: the move call failed (is Mail still running?). Ledger is up to date; reopen Mail and rerun.")


if __name__ == "__main__":
    main()
