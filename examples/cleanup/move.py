#!/usr/bin/env python3
"""Move manifest messages from INBOX into the holding folder on the server. Never deletes.

Only manifest rows of MAIL_ACCT and mailbox INBOX are considered. Each must pass when the run starts (and its
place in the source folder and its flag are read again right before its chunk is sent):
  1. live index: same ROWID still in the same mailbox with the same IMAP UID, not deleted, not flagged
  2. Mail itself: the message with that id has the manifest's Message-ID (when the header is not
     empty) AND the manifest's subject
Chunks of 300; after each chunk the source must have lost exactly the ids sent, else the run stops.
Dry-run by default. Needs Mail running, also for the dry-run. --execute runs on an iCloud account only.

  python3 -I move.py                      # dry-run: how many would move, why others are skipped
  python3 -I move.py --execute
  python3 -I move.py --restore 83,115 [--execute]   # put manifest rids back in the folder they came from

--restore moves only into the source folder the move log recorded for those rids (INBOX, or the
rehearsal's MAIL_TEST_SOURCE: keep it set as it was for the move), and only if that folder exists.
"""
import argparse
import shlex
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # siblings; -I drops the script dir
sys.dont_write_bytecode = True

import config
import mailas

CHUNK = 300


def log(db, r, src, dest, action, result):
    db.execute("INSERT INTO moved VALUES (?,?,?,?,?,?,?,?,?,?)",
               (r[0], r[1], r[2], r[3], r[4], src, dest, action, result, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))


def run_chunks(db, acct, src, dest, action, picks):
    """picks: {mail id in src: manifest row}. Logs every outcome, stops on anything unexpected."""
    ids, total = list(picks), 0
    for c in range(0, len(ids), CHUNK):
        chunk = ids[c:c + CHUNK]
        if action == "move":
            # Again right before this chunk, on a FRESH look at Mail's index: a big run takes hours, the
            # owner may flag or move mail meanwhile, and if Mail rebuilds its index an id names another message.
            live, src_id = config.live(), config.mailbox_rowid(src)
            still = set()
            for i in chunk:
                rid, mbid, remote, msgid = picks[i][:4]
                lv = live.execute("""SELECT m.mailbox, m.remote_id, g.message_id_header, m.deleted, m.flagged FROM messages m
                                     LEFT JOIN message_global_data g ON g.ROWID = m.global_message_id WHERE m.ROWID=?""", (rid,)).fetchone()
                if lv and lv[0] == src_id == mbid and lv[1] == remote and (lv[2] or "") == (msgid or "") and not lv[3] and not lv[4]:
                    still.add(i)
            for i in chunk:
                if i not in still:
                    log(db, picks[i], src, dest, action, "SKIPPED: flagged, moved, deleted or no longer the same message since the run started")
            db.commit()
            if len(still) != len(chunk):
                print(f"chunk {c // CHUNK + 1}: {len(chunk) - len(still)} skipped (flagged, moved or deleted since the run started)", flush=True)
            chunk = [i for i in chunk if i in still]
            if not chunk:
                continue
        gone, extra, err = mailas.move_exact(acct, src, dest, chunk, create=action == "move")
        for i in chunk:
            log(db, picks[i], src, dest, action, f"UNKNOWN ({err})" if gone is None else
                "MOVED" if i in gone else f"ERROR still in source ({err or 'no error reported'})")
        db.commit()
        if gone is None:
            raise SystemExit(f"STOP: could not re-read {src} after the move; {len(chunk)} rows logged UNKNOWN. Reopen Mail, run "
                             "`checks.py holding`, and compare both folders by hand before any rerun.")
        total += len(gone)
        print(f"chunk {c // CHUNK + 1}: sent {len(chunk)} moved {len(gone)} total {total} unexpectedly gone {sorted(extra)} error {err}", flush=True)
        if extra:
            raise SystemExit(f"STOP: {src} lost ids that were not sent. Find them in {dest} and move them back before anything else.")
        if err:
            raise SystemExit("STOP: the move call failed (is Mail still running?). The ledger is up to date; reopen Mail and rerun.")
        if len(gone) != len(chunk):
            raise SystemExit(f"STOP: {len(chunk) - len(gone)} of {len(chunk)} messages did not leave {src} and Mail reported no error. "
                             "They are logged as ERROR. Look at both folders in Mail (a move may still be in progress), then rerun the dry-run.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true")
    ap.add_argument("--restore")
    a = ap.parse_args()
    acct = config.acct()
    config.trash()  # exits if MAIL_HOLD or the source is the folder Mail names as this account's Trash or Junk
    if a.execute:
        config.require_icloud("move.py --execute")
    db = config.db()
    live = config.live()
    cols = "rid, mailbox_id, remote_id, msgid_hdr, account, mailbox, subject, real_sender"
    moved_now = """SELECT rid FROM moved GROUP BY rid HAVING
                   SUM(action='move' AND result='MOVED') > SUM(action='restore' AND result='MOVED')"""

    if a.restore:
        try:
            want = [int(x) for x in a.restore.split(",") if x.strip()]
        except ValueError:
            sys.exit("--restore takes manifest rids separated by commas, e.g. --restore 83,115 (SELECT rid FROM manifest in ledger.db)")
        if not want:
            sys.exit("--restore takes manifest rids separated by commas, e.g. --restore 83,115 (SELECT rid FROM manifest in ledger.db)")
        rows = db.execute(f"SELECT {cols} FROM manifest WHERE rid IN ({','.join('?' * len(want))}) AND rid IN ({moved_now})", want).fetchall()
        dest = config.restore_dest(db, [r[0] for r in rows])  # exits unless every row came out of this folder and it exists
        hold = mailas.listing(acct, config.HOLD)
        pick = {}
        for r in rows:
            m = [i for i, (mid, sub) in hold.items() if i not in pick
                 and mailas.norm(sub) == mailas.norm(r[6]) and (not mailas.strip_id(r[3]) or mid == mailas.strip_id(r[3]))]
            if len(m) == 1 or (m and mailas.strip_id(r[3])):
                # Several matches share the row's Message-ID and subject: copies of one mail, so any one stands for this row.
                # One copy per row, never more than were asked for; it may be a twin rather than the row's own copy (same
                # mail either way). A keep restore_keeps.py returned still counts as moved here: leave its rid out.
                pick[m[0]] = r
            elif not m:
                print(r[0], "SKIP: not in holding: no message there has its subject and Message-ID (already back via "
                      f"restore_keeps.py, or moved out by hand?). Look for subject {mailas.norm(r[6])!r} in \"{dest}\" in Mail.")
            else:
                print(r[0], "SKIP:", len(m), "matches in holding, not moved: several have its subject and it has no Message-ID "
                      f"to tell them apart. Look for subject {mailas.norm(r[6])!r} in \"{config.HOLD}\" in Mail and move it to "
                      f"\"{dest}\" by hand.")
        print(f"restore: asked {len(want)}, in ledger as moved {len(rows)}, identified {len(pick)}")
        if a.execute:
            run_chunks(db, acct, config.HOLD, dest, "restore", pick)
        return

    other = db.execute(f"SELECT COUNT(*) FROM manifest WHERE (account != ? OR mailbox != ?) AND rid NOT IN ({moved_now})", (acct, config.INBOX)).fetchone()[0]
    rows = db.execute(f"SELECT {cols} FROM manifest WHERE account = ? AND mailbox = ? AND rid NOT IN ({moved_now}) ORDER BY rid", (acct, config.INBOX)).fetchall()
    print(f"manifest rows to move: {len(rows)}; ignored (other account or not INBOX): {other}", flush=True)
    if not rows:
        return
    inbox = mailas.listing(acct, config.INBOX)
    ok, why = {}, {}
    for r in rows:
        rid, mbid, remote, msgid = r[:4]
        lv = live.execute("""SELECT m.mailbox, m.remote_id, g.message_id_header, m.deleted, m.flagged FROM messages m
                             LEFT JOIN message_global_data g ON g.ROWID = m.global_message_id WHERE m.ROWID=?""", (rid,)).fetchone()
        if not lv or lv[0] != mbid or lv[1] != remote or (lv[2] or "") != (msgid or "") or lv[3]:
            reason = "live index changed (rebuilt snapshot, or already moved)"
        elif lv[4]:
            reason = "flagged"
        elif rid not in inbox:
            reason = "not in Mail's INBOX listing"
        elif mailas.strip_id(msgid) and inbox[rid][0] != mailas.strip_id(msgid):
            reason = "message-id mismatch"
        elif mailas.norm(inbox[rid][1]) != mailas.norm(r[6]):
            reason = "subject mismatch"
        else:
            ok[rid] = r
            continue
        why[reason] = why.get(reason, 0) + 1
    print(f"verified {len(ok)}, skipped {why}", flush=True)
    if a.execute:
        run_chunks(db, acct, config.INBOX, config.HOLD, "move", ok)
        print(f"done. Now run: python3 -I {shlex.quote(str(Path(__file__).resolve().parent / 'checks.py'))} holding")


if __name__ == "__main__":
    main()
