#!/usr/bin/env python3
"""Write judge input: one TSV row per message, <=300 rows per shard, under $MAIL_CLEANUP_DIR/<stage>/in/.

  python3 -I shards.py judge    # INBOX of MAIL_ACCT, minus the hard exclusions below -> table pool
  python3 -I shards.py audit    # every message now in the holding folder            -> table audit
  add --fresh to set aside verdict files of an earlier run of the same stage

Hard exclusions for `judge` (never shown to a judge, never moved):
  - senders listed in $MAIL_CLEANUP_DIR/never-touch.txt (one address or @domain per line: family,
    personal contacts, anything the owner named). The file must exist, even if empty.
  - personal-mail domains (gmail, icloud, hotmail, ...), full-domain match only
  - any address the owner ever wrote to; any thread the owner wrote in
  - messages replied to, forwarded or flagged
Run build.py first (and again after a move, before `audit`: moved messages get new ROWIDs).
Reads Mail's files only, except in a rehearsal (MAIL_TEST_SOURCE set): then it asks Mail which
folders are this account's Trash and Junk and refuses either as the source, so Mail must run.
"""
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # siblings; -I drops the script dir
sys.dont_write_bytecode = True
import config

SHARD = 300
PAD = re.compile(r"[­͏​-‏⁠﻿  ]+")
PERSONAL = re.compile(
    r"@((gmail|googlemail|icloud|me|mac|protonmail|aol|msn)\.com|proton\.me|mail\.com|gmx\.[a-z]+|"
    r"(hotmail|outlook|live|yahoo)\.[a-z.]+)$")
HEAD = "id\tsender\tname\tdate\tsubject\tbody_start\tattachment_names\n"


def clean(s, n):
    return re.sub(r"\s+", " ", PAD.sub(" ", s or "")).strip()[:n]


def main():
    stage = sys.argv[1] if len(sys.argv) > 1 else ""
    if stage not in ("judge", "audit"):
        sys.exit(__doc__)
    acct = config.acct()
    if config.INBOX != "INBOX":
        # Rehearsal: the source folder's mail goes to the model. Ask Mail which folders are this
        # account's Trash and Junk (their server names can be anything), refuse either.
        config.trash()
    db = config.db()
    for d in ("out", "ver"):
        old = config.WORK / stage / d
        if old.exists() and any(old.iterdir()):
            if "--fresh" not in sys.argv:
                sys.exit(f"REFUSE: {old} holds verdicts of an earlier run; they would be read against the new shards. "
                         "Rerun with --fresh to set them aside.")
            old.rename(old.with_name(f"{d}.old-{int(time.time())}"))
    live = config.live()
    att = {}
    for mid, name in live.execute("SELECT message, name FROM attachments"):
        att.setdefault(mid, []).append(name or "?")
    q = """SELECT m.rid, m.real_sender, m.sender_addr, m.sender_name, m.date_received, m.subject, f.body, m.conv,
                  m.replied, m.forwarded, m.flagged
           FROM msg m LEFT JOIN fts f ON f.rowid = m.rid WHERE m.account = ? AND m.mailbox = ?"""
    if stage == "judge":
        nt = config.WORK / "never-touch.txt"
        if not nt.exists():
            sys.exit(f"create {nt} first (ask the owner who is untouchable; empty file if nobody)")
        never = {l.strip().lower() for l in nt.read_text().splitlines() if l.strip() and not l.startswith("#")}
        wrote = {r[0].lower() for r in live.execute(
            """SELECT DISTINCT a.address FROM recipients r JOIN addresses a ON a.ROWID = r.address
               JOIN messages m ON m.ROWID = r.message JOIN mailboxes b ON b.ROWID = m.mailbox
               WHERE b.url LIKE '%/Sent%'""")}
        threads = {r[0] for r in db.execute("SELECT DISTINCT conv FROM msg WHERE mailbox LIKE 'Sent%' OR mailbox LIKE '%/Sent%'")}
        rows, skipped = [], {}
        for rid, rs, addr, name, dt, subj, body, conv, rep, fwd, flg in db.execute(q, (acct, config.INBOX)):
            s = (rs or addr or "").lower()
            dom = "@" + s.split("@")[-1]
            why = ("never-touch" if s in never or (addr or "").lower() in never or dom in never else
                   "personal domain" if PERSONAL.search(s) else
                   "owner wrote to sender" if s in wrote or (addr or "").lower() in wrote else
                   "owner wrote in thread" if conv in threads else
                   "replied/forwarded/flagged" if rep or fwd or flg else None)
            if why:
                skipped[why] = skipped.get(why, 0) + 1
                continue
            rows.append((s, dt or 0, rid, rid, name, subj, body))
        print("excluded before judging:", skipped)
        table, key = "pool", "rid"
    else:
        hold = config.mailbox_rowid(config.HOLD)
        in_db = {r[0] for r in db.execute("SELECT rid FROM msg WHERE account=? AND mailbox=?", (acct, config.HOLD))}
        live_ids = {r[0] for r in live.execute("SELECT ROWID FROM messages WHERE mailbox=? AND deleted=0", (hold,))}
        if in_db != live_ids:
            sys.exit(f"mail.db is stale for the holding folder ({len(in_db)} vs live {len(live_ids)}): run build.py again")
        rows = [((rs or addr or "").lower(), dt or 0, rid, rid, name, subj, body)
                for rid, rs, addr, name, dt, subj, body, *_ in db.execute(q, (acct, config.HOLD))]
        table, key = "audit", "hid"
    rows.sort()
    out = config.subdir(stage, "in")
    for old in out.glob("shard_*.tsv"):
        old.unlink()
    config.subdir(stage, "out"), config.subdir(stage, "ver")
    db.execute(f"DELETE FROM {table}")
    shard, n, lines = 0, 0, []

    def flush():
        f = out / f"shard_{shard:03d}.tsv"
        f.write_text(HEAD + "\n".join(lines) + "\n", encoding="utf-8")
        f.chmod(0o600)

    for s, dt, mid, rid, name, subj, body in rows:
        if n >= SHARD:
            flush()
            shard, n, lines = shard + 1, 0, []
        an = clean(" ; ".join(att.get(mid, [])), 300)
        if table == "pool":
            db.execute("INSERT INTO pool VALUES (?,?,?)", (rid, shard, an))
        else:
            db.execute("INSERT INTO audit VALUES (?,?,?,?)", (mid, rid, shard, an))
        lines.append("\t".join([str(mid), s, clean(name, 30), time.strftime("%Y-%m-%d", time.gmtime(dt)),
                                clean(subj, 160), clean(body, 220), an]))
        n += 1
    if lines:
        flush()
    config.mark_stage(db, stage)
    db.commit()
    print(f"{stage}: {len(rows)} rows in {shard + (1 if lines else 0)} shards under {out}")


if __name__ == "__main__":
    main()
