#!/usr/bin/env python3
"""Read-only checks. Run them; do not reason your way around them.

  python3 -I checks.py ids        # mailbox ROWIDs and counts of MAIL_ACCT (find folders, see sync lag)
  python3 -I checks.py holding    # after every move run and before any erase by hand. Exit 0 only if
                                  # the holding folder holds ONLY manifest messages (matched on
                                  # Message-ID, sender, received second and subject together),
                                  # nothing flagged, and no message the audit judged keep (nor one
                                  # with a FAILED / ERROR / UNKNOWN row of restore_keeps.py)

`ids` reads Mail's index only. `holding` also asks Mail which folders are this account's Trash and
Junk, so Mail must be running. Exit code 1 when a check fails.
"""
import collections
import sys
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))  # siblings; -I drops the script dir
sys.dont_write_bytecode = True

import config
import verdicts

# subject = prefix + subject, as build.py stores it in msg.subject
ROW = """SELECT m.ROWID, COALESCE(g.message_id_header,''), LOWER(COALESCE(a.address,'')), m.date_received,
                TRIM(COALESCE(m.subject_prefix,'') || COALESCE(s.subject,'')), m.flagged FROM messages m
         LEFT JOIN message_global_data g ON g.ROWID = m.global_message_id
         LEFT JOIN addresses a ON a.ROWID = m.sender LEFT JOIN subjects s ON s.ROWID = m.subject
         WHERE m.mailbox = ? AND m.deleted = 0"""
NEW_ID = "audit keep (same message, new id)"


def norm(s):
    return " ".join((s or "").split())


def full(mid, sender, received, subject):
    """Strict key: Message-ID AND sender AND received second AND subject. Used wherever a match
    means "this is junk": a message that only shares a Message-ID with junk does not match."""
    received = "" if received in (None, "", "None") else str(received)
    return (mid or "", (sender or "").lower(), received, norm(subject))


def holding_report(live, db):
    """-> (rows, strangers, flagged). A stranger is a holding message no manifest row accounts for.
    Each manifest row can account for one message only."""
    hold = config.mailbox_rowid(config.HOLD)
    if hold is None:
        sys.exit(f"the holding folder \"{config.HOLD}\" does not exist in this account. Set MAIL_HOLD to the job's holding "
                 "folder (the one move.py moved the junk into, as `checks.py ids` lists it; its default changes with the month).")
    # Strict key (Message-ID, sender, received second, subject): a message that only shares a
    # Message-ID with a manifest row was never judged and is a stranger.
    want = collections.Counter(full(r[0], r[1], r[2], r[3]) for r in db.execute(
        "SELECT COALESCE(msgid_hdr,''), sender_addr, date_received, subject FROM manifest"))
    rows = live.execute(ROW, (hold,)).fetchall()
    strangers = []
    for rid, mid, addr, dt, subj, _flg in rows:
        key = full(mid, addr, dt, subj)
        if want[key] > 0:
            want[key] -= 1
        else:
            strangers.append((rid, addr, subj[:60]))
    return rows, strangers, sum(r[5] for r in rows)


def audit_keeps(rows, db):
    """-> (keeps still in the holding folder, shards of the audit not fully judged).

    A holding message is a keep left behind if the audit (shards.py audit + its judge files) did not
    call it junk, or if restore_keeps.py logged FAILED / ERROR / UNKNOWN for it and never RESTORED.
    Matched on its id (the audit's ids are holding-folder ids) and, while mail.db is still the
    snapshot the audit shards were cut from, also on the strict key: a keep that was moved out and
    back in has a new id. No audit yet: nothing to check here."""
    here = {r[0]: r for r in rows}
    out = {}
    if db.execute("SELECT COUNT(*) FROM audit").fetchone()[0]:
        _junk, keep, unjudged = verdicts.load(db, "audit")
        for h, why in keep.items():
            if h in here:
                out[h] = "audit keep: " + why
        r = db.execute("SELECT snapshot FROM stage_snapshot WHERE stage='audit'").fetchone()
        if r and r[0] == config.snapshot(db) and keep:
            ks = collections.Counter()
            for c in range(0, len(keep), 500):
                ch = list(keep)[c:c + 500]
                ks.update(full(*k) for k in db.execute(
                    f"SELECT COALESCE(msgid_hdr,''), sender_addr, date_received, subject FROM msg WHERE rid IN ({','.join('?' * len(ch))})", ch))
            ks -= collections.Counter(full(*here[h][1:5]) for h in out)  # keeps still here under their own id
            for rid, mid, addr, dt, subj, _flg in rows:
                k = full(mid, addr, dt, subj)
                if rid not in out and ks[k] > 0:
                    ks[k] -= 1
                    out[rid] = NEW_ID
    else:
        unjudged = []
    for h, res in db.execute("SELECT hid, result FROM audit_restore WHERE result NOT LIKE 'RESTORED%'"):
        if h in here and h not in out:
            out[h] = "restore_keeps: " + res[:60]
    return [(rid, here[rid][2], here[rid][4][:60], why) for rid, why in sorted(out.items())], unjudged


def main():
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    acct = config.acct()
    live = config.live()
    if what == "ids":
        for r in live.execute("""SELECT b.ROWID, b.url, COUNT(m.ROWID), COALESCE(SUM(m.ROWID IS NOT NULL AND m.remote_id IS NULL),0) FROM mailboxes b
                LEFT JOIN messages m ON m.mailbox = b.ROWID AND m.deleted = 0 WHERE b.url LIKE ? GROUP BY 1""", (f"imap://{acct}/%",)):
            print(f"{r[0]:>5}  {r[2]:>7} msgs  {r[3]:>6} not yet synced  {unquote(r[1].split('/', 3)[-1])}")
        return
    if what == "holding":
        config.trash()  # exits if MAIL_HOLD is the folder Mail names as this account's Trash or Junk
        db = config.db()
        back = "INBOX" if config.INBOX == "INBOX" else f"the rehearsal's source folder \"{config.INBOX}\" (MAIL_TEST_SOURCE)"
        rows, strangers, flagged = holding_report(live, db)
        keeps, unjudged = audit_keeps(rows, db)
        print(f"holding folder \"{config.HOLD}\": {len(rows)} messages; strangers (not in the manifest) {len(strangers)}; "
              f"flagged {flagged}; audit keeps still here {len(keeps)}")
        for s in strangers[:20]:
            print("  STRANGER", s)
        for k in keeps[:20]:
            print("  KEEP", k)
        if unjudged:
            print(f"  audit shards {unjudged} have no complete judge files: every message in them counts as keep. Finish judging "
                  "them (playbook step 9c), run restore_keeps.py --execute, then this check again.")
        if strangers:
            print(f"  A stranger was never judged junk: move it back to {back} in Mail (or find out how it got here) before anything else.")
        if flagged:
            print(f"  A flagged message is the owner's: move it back to {back} in Mail.")
        moved_back = [k for k in keeps if k[3] == NEW_ID]
        # A FAILED / ERROR / UNKNOWN row of restore_keeps.py for a message the current audit does not keep (a fresh
        # audit judged it junk): restore_keeps.py works on the current keep set only, so a rerun never moves it.
        by_hand = [k for k in keeps if k[3].startswith("restore_keeps:")]
        if len(moved_back) + len(by_hand) < len(keeps) and not unjudged:
            print(f"  Keeps must go back to {back}: rerun restore_keeps.py (dry-run, then --execute); move the ones it reports as "
                  "failing the identity check back by hand in Mail. Then this check again.")
        if moved_back and not unjudged:
            # restore_keeps.py moves audit ids only; this message left the holding folder and came back under a new id,
            # so it reports it as "already out of holding" and moves nothing.
            print(f"  {len(moved_back)} keep(s) marked \"{NEW_ID}\" were moved out of the holding folder and back in: "
                  "restore_keeps.py does not move them (it works on the audit's ids and counts them as already out of "
                  f"holding). Move them back to {back} by hand in Mail; or run build.py, shards.py audit --fresh, judge the "
                  "audit again (playbook step 9c) and restore_keeps.py (dry-run, then --execute). Then this check again.")
        if by_hand:
            print(f"  {len(by_hand)} keep(s) marked \"restore_keeps: ...\" have a FAILED / ERROR / UNKNOWN row in restore_keeps.py's "
                  "log and the current audit does not keep them: restore_keeps.py will not move them. Move them back to "
                  f"{back} by hand in Mail (look them up by the subject above). Then this check again.")
        sys.exit(1 if strangers or flagged or keeps else 0)
    sys.exit(__doc__)


if __name__ == "__main__":
    main()
