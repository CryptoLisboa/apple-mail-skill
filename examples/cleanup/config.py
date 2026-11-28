"""Shared settings for the cleanup scripts. Everything job-specific comes from the environment,
nothing is hardcoded:

  MAIL_CLEANUP_DIR   private work directory (mail.db, shards, logs). Required. Must NOT be inside
                     the skill directory. chmod 700 it: it will hold mail text.
  MAIL_ACCT          Mail account id the owner named for this job (a UUID). Find it with
                     `apple-mail.sh mailboxes`: it is the host part of the mailbox url
                     imap://<ACCOUNT-ID>/INBOX. Required for anything that reads the account's folders
                     or changes mail.
  MAIL_HOLD          holding folder name (default ToDelete-YYYY-MM of the current month). Must be new
                     to the job: missing, empty, or a folder this work dir's move log moved into
  MAIL_TEST_SOURCE   rehearsal only: a folder to use in place of INBOX (owner's go needed)

Two databases in the work dir: mail.db is the snapshot (build.py REPLACES it on every run);
ledger.db holds manifest / moved / pool / audit / audit_restore and is never replaced.

Guards every script gets from here: the work dir is outside the skill; no folder name that enters
(MAIL_HOLD, MAIL_TEST_SOURCE, a rule's folder, a restore destination) may be a Trash folder or a
system folder (Junk / Spam, Sent, Drafts, Archive), by the usual names and by the names Mail itself
gives this account's Trash and Junk (refuse_folder, trash); a work dir belongs to the one account its
manifest and move log name (db); the holding folder must be new to the job:
an existing folder that holds mail this job's move log did not put there is refused (db); the source
folder must be the one the move log took mail out of (db), and a restore goes only into that folder,
which must still exist (restore_dest); anything
that changes mail runs on an iCloud account only (require_icloud).
"""
import os
import re
import sqlite3
import sys
import time
from pathlib import Path
from urllib.parse import quote

SKILL = Path(__file__).resolve().parents[2]


def _work():
    w = os.environ.get("MAIL_CLEANUP_DIR")
    if not w:
        sys.exit("set MAIL_CLEANUP_DIR to a private work directory outside the skill (for example ~/mail-cleanup-YYYY-MM)")
    w = Path(w).expanduser().resolve()
    if SKILL == w or SKILL in w.parents:
        sys.exit(f"REFUSE: MAIL_CLEANUP_DIR is inside the skill directory {SKILL}: the work dir holds mail text and must stay out "
                 "of the skill and of git. Set it to a private directory outside, for example ~/mail-cleanup-YYYY-MM.")
    w.mkdir(mode=0o700, parents=True, exist_ok=True)
    return w


WORK = _work()
DB = WORK / "mail.db"
LEDGER = WORK / "ledger.db"
HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
HOLD = os.environ.get("MAIL_HOLD") or time.strftime("ToDelete-%Y-%m")
INBOX = "INBOX"
NAME = re.compile(r"[A-Za-z0-9 _-]{3,40}")
# Never usable as a holding folder, source folder, rule folder or restore destination. trash() adds
# the name Mail itself gives this account's Trash (the server name can differ from these labels).
TRASH_NAMES = ("Deleted Messages", "Trash", "Bin", "Deleted Items", "Recently Deleted")
# Folders of the account or of the provider that hold the owner's own mail (Sent, Drafts, Archive),
# or that the server may empty by itself (Junk / Spam). Never a holding folder, rule folder or
# rehearsal source. trash() adds the name Mail itself gives this account's Junk.
SYSTEM_NAMES = ("Junk", "Junk E-mail", "Junk Email", "Spam", "Bulk Mail", "Sent", "Sent Messages", "Sent Items",
                "Sent Mail", "Drafts", "Archive", "Archives", "Outbox")
_MAIL_TRASH = []  # filled by trash(): the name Mail gives this account's Trash
_MAIL_JUNK = []   # filled by trash(): the name(s) Mail gives this account's Junk


def key(name):
    """Folder name as compared by every guard: whitespace collapsed, case ignored."""
    return " ".join((name or "").split()).lower()


def refuse_trash(name, what, fix):
    """Exit if `name` is a Trash folder: by the usual names, or by the name Mail gave this account's
    Trash once trash() has asked. `what` names the setting, `fix` says what to set instead."""
    trash_names = {key(n) for n in TRASH_NAMES} | {key(n) for n in _MAIL_TRASH}
    if key(name) in trash_names:
        sys.exit(f"REFUSE: {what} is \"{name}\", a Trash folder. Nothing here files mail into Trash or takes mail out of it. {fix}")


def refuse_folder(name, what, fix):
    """refuse_trash(), then exit if `name` is a system folder: Junk / Spam, Sent, Drafts, Archive by
    the usual names, or the name Mail gave this account's Junk once trash() has asked."""
    refuse_trash(name, what, fix)
    system = {key(n) for n in SYSTEM_NAMES} | {key(n) for n in _MAIL_JUNK}
    if key(name) in system:
        sys.exit(f"REFUSE: {what} is \"{name}\", a system folder (Junk / Spam, Sent, Drafts or Archive). It holds the owner's own "
                 f"mail, or the server may empty it by itself: nothing here files mail into it or works on it. {fix}")


if not NAME.fullmatch(HOLD):
    sys.exit("bad MAIL_HOLD: 3-40 letters, digits, spaces, _ or -. Unset it to use the default ToDelete-YYYY-MM.")
refuse_folder(HOLD, "MAIL_HOLD", "Set MAIL_HOLD to a new folder of its own, or unset it for the default ToDelete-YYYY-MM.")
if key(HOLD) == "inbox":
    sys.exit("REFUSE: MAIL_HOLD is INBOX. Set MAIL_HOLD to a folder of its own, or unset it for the default ToDelete-YYYY-MM.")
if os.environ.get("MAIL_TEST_SOURCE"):
    # Rehearsal only: run the whole pipeline on another folder (e.g. a folder of known bulk mail).
    # Real jobs are INBOX only. Never point this at a folder the owner filed mail into without their go.
    INBOX = os.environ["MAIL_TEST_SOURCE"]
    if not NAME.fullmatch(INBOX):
        sys.exit("bad MAIL_TEST_SOURCE: 3-40 letters, digits, spaces, _ or -. Unset it for a real job (INBOX).")
    refuse_folder(INBOX, "MAIL_TEST_SOURCE", "Unset MAIL_TEST_SOURCE (a real job works on INBOX), or name a rehearsal folder "
                  "that is not Trash, Junk, Sent, Drafts or Archive (for example a folder of known bulk mail).")
    if key(INBOX) == key(HOLD):
        sys.exit("REFUSE: MAIL_TEST_SOURCE and MAIL_HOLD name the same folder. Give the rehearsal a holding folder of its own in MAIL_HOLD.")
    print(f"TEST RUN: source folder is \"{INBOX}\", not INBOX", file=sys.stderr)


def acct():
    a = os.environ.get("MAIL_ACCT", "")
    if not re.fullmatch(r"[0-9A-Fa-f-]{36}", a):
        sys.exit("set MAIL_ACCT to the account id (UUID) of the ONE account the owner named")
    return a


def mail_version_dir():
    """~/Library/Mail/V<highest>: Mail's local store. Exits with a message when there is none."""
    mail = Path.home() / "Library" / "Mail"
    try:
        vs = [d for d in mail.iterdir() if d.is_dir() and re.fullmatch(r"V\d+", d.name)]
    except OSError as e:
        sys.exit(f"cannot read {mail} ({e.strerror}). This needs macOS Mail with the account set up, and the terminal needs "
                 "Full Disk Access (System Settings > Privacy & Security). Then rerun.")
    if not vs:
        sys.exit(f"no V* folder in {mail}: Mail has no local store on this Mac yet. Open Mail once with the account set up, "
                 "let it download, then rerun.")
    return max(vs, key=lambda d: int(d.name[1:]))


def envelope_path():
    p = mail_version_dir() / "MailData" / "Envelope Index"
    if not p.exists():
        sys.exit(f"no Envelope Index in {p.parent}: open Mail once and let it finish indexing, then rerun.")
    return p


def live():
    """Mail's own index, read-only. Never write to it."""
    return sqlite3.connect(f"file:{envelope_path()}?mode=ro", uri=True)


def mailbox_rowid(name, account=None):
    """ROWID of a mailbox of the job's account, looked up by name; None if it does not exist."""
    url = f"imap://{account or acct()}/{quote(name)}"
    r = live().execute("SELECT ROWID FROM mailboxes WHERE url = ? COLLATE NOCASE", (url,)).fetchone()
    return r[0] if r else None


def subdir(*parts):
    d = WORK.joinpath(*parts)
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


LEDGER_TABLES = {"manifest", "moved", "pool", "audit", "audit_restore", "stage_snapshot"}


def db():
    """Snapshot (main) with the ledger attached. Unqualified manifest / moved / pool / audit /
    audit_restore / stage_snapshot resolve to the ledger, which build.py never replaces."""
    if not DB.exists():
        sys.exit("no mail.db in the work dir: run build.py first")
    led = sqlite3.connect(LEDGER)
    try:
        led.executescript((HERE / "schema.sql").read_text())
    except sqlite3.IntegrityError as e:
        sys.exit(f"ledger.db: cannot create a unique index ({e}). The manifest has duplicate rows: deduplicate it by hand.")
    led.commit()
    led.close()
    os.chmod(LEDGER, 0o600)
    con = sqlite3.connect(DB)
    main = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "meta" not in main or "msg" not in main:
        sys.exit("mail.db is not a build.py snapshot: run build.py first")
    clash = main & LEDGER_TABLES
    if clash:
        # SQLite resolves an unqualified table name in main BEFORE an attached file: a stale copy would win.
        sys.exit(f"REFUSE: mail.db contains ledger tables {sorted(clash)} (old layout). Run build.py to rebuild it.")
    con.execute("ATTACH DATABASE ? AS led", (str(LEDGER),))
    # One work dir, one account. The checks below read the move log as "what this job did in this
    # account": a log of another account's job would let an existing folder of THIS account pass as
    # the job's holding folder (its move log has moves into a folder of that name) and get junk moved
    # into mail nobody judged. The manifest and the move log name the account of every row.
    owners = sorted({r[0] for r in con.execute("SELECT account FROM led.moved UNION SELECT account FROM led.manifest")
                     if r[0] is not None})
    if owners and [a.lower() for a in owners] != [acct().lower()]:
        sys.exit(f"REFUSE: MAIL_ACCT is {acct()} but this work dir's manifest and move log belong to {owners}. One work dir, one "
                 "account: every check of the holding and source folder rests on that log. To go on with that job, set MAIL_ACCT "
                 "back to its account. A job on another account needs a new work dir (MAIL_CLEANUP_DIR), and a holding folder "
                 "that account does not have yet.")
    # One work dir, one holding folder: the move log is the record of where this job put its junk.
    # Checked here so that EVERY script that opens the ledger refuses another folder (a lost or
    # month-rolled MAIL_HOLD would otherwise make a mover or a check act on the wrong folder).
    # UNKNOWN rows count: Mail may have moved them (the source could not be re-read afterwards).
    done = "action = 'move' AND (result = 'MOVED' OR result LIKE 'UNKNOWN%')"
    used = sorted(r[0] for r in con.execute(f"SELECT DISTINCT dest_mailbox FROM led.moved WHERE {done}"))
    if used and HOLD not in used:
        sys.exit(f"REFUSE: MAIL_HOLD is \"{HOLD}\" but this work dir moved its junk to {used}. Set MAIL_HOLD to that folder; nothing in "
                 f"\"{HOLD}\" is to be touched. A new job with a new holding folder needs a new work dir (MAIL_CLEANUP_DIR). If two "
                 "folders are listed, a run with a wrong MAIL_HOLD moved judged junk into a second one: tell the owner, and move "
                 "that mail by hand into the job's real holding folder (the manifest lists it); then set MAIL_HOLD to that folder.")
    # One work dir, one source folder, for the same reason: the restores move held mail back into the
    # source (INBOX, or MAIL_TEST_SOURCE), so a shell without MAIL_TEST_SOURCE, or with another or a
    # mistyped one, would put a rehearsal's mail into INBOX or into a folder of the owner's.
    srcs = sorted(r[0] for r in con.execute(f"SELECT DISTINCT src_mailbox FROM led.moved WHERE {done}"))
    if srcs and srcs != [INBOX]:
        if len(srcs) > 1:
            way = ("Two source folders are listed: runs with different MAIL_TEST_SOURCE settings shared this work dir. Nothing "
                   "here can tell which held message goes back where: tell the owner, and move the held mail back by hand in Mail "
                   "(the manifest in ledger.db names each message's folder).")
        elif srcs[0] == "INBOX":
            way = "Unset MAIL_TEST_SOURCE: this job works on INBOX."
        else:
            way = f"Set MAIL_TEST_SOURCE=\"{srcs[0]}\" (the rehearsal's source folder) in this shell and rerun."
        sys.exit(f"REFUSE: the source folder is \"{INBOX}\" but this work dir moved its mail out of {srcs}. Every restore puts mail "
                 f"back into the source folder, so nothing runs on another one. {way} A job on another folder needs a new work dir "
                 "(MAIL_CLEANUP_DIR) and a new holding folder (MAIL_HOLD).")
    # The holding folder must be new to the job. An existing folder with mail in it that this job never
    # moved anything into is the owner's (Archive, a folder they filed into) or an earlier job's: moving
    # junk into it, listing its mail as strangers, sending it to the audit and "restoring" it to INBOX
    # would all act on mail nobody judged. Any move row into it (also UNKNOWN / ERROR) means this job
    # found it empty or missing and started using it.
    if not con.execute("SELECT 1 FROM led.moved WHERE action = 'move' AND dest_mailbox = ? LIMIT 1", (HOLD,)).fetchone():
        box = mailbox_rowid(HOLD)
        n = live().execute("SELECT COUNT(*) FROM messages WHERE mailbox = ? AND deleted = 0", (box,)).fetchone()[0] if box else 0
        if n:
            sys.exit(f"REFUSE: the holding folder \"{HOLD}\" already exists in this account and holds {n} message(s) this job did not "
                     "put there (its move log has no move into it). That mail is the owner's or an earlier job's: nothing here moves "
                     "junk into it, audits it or moves it to INBOX. Set MAIL_HOLD to a name no folder of this account has yet (for "
                     f"example {time.strftime('ToDelete-%Y-%m')}-2); move.py creates it. If this is the folder of an earlier run "
                     "of this same job, set MAIL_CLEANUP_DIR to that job's work dir.")
    return con


def holding_folders():
    """Every folder this work dir's move log moved junk into (any result), read-only; no ledger, none.
    For scripts that do not open the ledger with db() but must not file mail into a holding folder."""
    if not LEDGER.exists():
        return []
    con = sqlite3.connect(f"file:{LEDGER}?mode=ro", uri=True)
    try:
        return sorted({r[0] for r in con.execute("SELECT dest_mailbox FROM moved WHERE action = 'move'")})
    except sqlite3.Error:
        return []
    finally:
        con.close()


def restore_dest(con, rids=None):
    """The folder a restore moves held mail back into: the source folder the move log recorded for
    these manifest rids (all of the job's moves when rids is None). Exits unless that is exactly the
    current source (INBOX, or MAIL_TEST_SOURCE) and the folder still exists: a restore never goes to
    a folder the mail did not come from, and never creates one."""
    sql = "SELECT DISTINCT src_mailbox FROM led.moved WHERE action = 'move' AND result = 'MOVED'"
    if rids is not None:
        rids = list(rids)
        if not rids:
            return INBOX
        sql += f" AND rid IN ({','.join('?' * len(rids))})"
    srcs = sorted(r[0] for r in con.execute(sql, rids or ()))
    if srcs and srcs != [INBOX]:  # db() refuses this already; checked again here, per row, right before mail moves
        sys.exit(f"REFUSE: these messages came out of {srcs}, not \"{INBOX}\". A restore puts mail back where it came from only: "
                 + ("unset MAIL_TEST_SOURCE." if srcs == ["INBOX"] else
                    f"set MAIL_TEST_SOURCE=\"{srcs[0]}\"." if len(srcs) == 1 else "restore one source folder at a time."))
    if mailbox_rowid(INBOX) is None:
        sys.exit(f"REFUSE: the source folder \"{INBOX}\" no longer exists in this account, and nothing here creates a folder to "
                 "restore into. Tell the owner: they can make the folder again in Mail (same name), then rerun; or move the held "
                 "mail back by hand.")
    return INBOX


def snapshot(con):
    """Id of this mail.db build (its time, for a snapshot made before builds had an id)."""
    r = con.execute("SELECT value FROM meta WHERE key IN ('snapshot_id', 'snapshot_utc') ORDER BY key = 'snapshot_id' DESC").fetchone()
    return r[0] if r else None


def mark_stage(con, stage):
    con.execute("INSERT OR REPLACE INTO stage_snapshot VALUES (?, ?)", (stage, snapshot(con)))


def require_stage(con, stage):
    """Shard ids are ROWIDs of one snapshot. Refuse if mail.db was rebuilt since the shards were cut."""
    r = con.execute("SELECT snapshot FROM stage_snapshot WHERE stage=?", (stage,)).fetchone()
    if not r or r[0] != snapshot(con):
        sys.exit(f"REFUSE: mail.db was rebuilt after `shards.py {stage}` (or it never ran). Cut the shards and judge again.")


def trash():
    """Name of the account's Trash as Mail itself names it (the account's member of Mail's unified
    Trash): not guessed from folder names and not configurable. Also asks for the account's Junk the
    same way. A read-only guard: exits if MAIL_HOLD or the source folder is either folder, and
    refuse_trash() / refuse_folder() check every later name against them too.
    Needs Mail running. The name is the server folder name; Mail's sidebar may show another label
    (seen: "Deleted Messages", sidebar "Bin")."""
    import mailas  # late: config stays importable without Mail
    try:
        names = mailas.trash_names(acct())
    except Exception as e:  # noqa: BLE001
        sys.exit(f"cannot ask Mail which folder is this account's Trash ({str(e)[:200]}). Start Mail and rerun.")
    if len(names) != 1:
        sys.exit(f"Mail names {len(names)} Trash folders for this account ({names}); exactly one is needed. Check that MAIL_ACCT "
                 "is the id `apple-mail.sh mailboxes` shows for the account, open that account's Trash in Mail once, and rerun.")
    _MAIL_TRASH[:] = names
    try:
        junk = mailas.junk_names(acct())
    except Exception as e:  # noqa: BLE001
        sys.exit(f"cannot ask Mail which folder is this account's Junk ({str(e)[:200]}). Start Mail and rerun.")
    _MAIL_JUNK[:] = junk  # none is possible (an account without a Junk folder): the usual names still apply
    refuse_folder(HOLD, "MAIL_HOLD", "Set MAIL_HOLD to a new folder of its own, or unset it for the default ToDelete-YYYY-MM.")
    refuse_folder(INBOX, "the source folder (MAIL_TEST_SOURCE)",
                  "Unset MAIL_TEST_SOURCE (a real job works on INBOX), or name a rehearsal folder that is not Trash, Junk, "
                  "Sent, Drafts or Archive.")
    return names[0]


def require_icloud(what):
    """Exit unless Mail says MAIL_ACCT is an iCloud account: the only provider these scripts ever
    ran on. Called by every path that changes mail, before it changes anything."""
    import mailas  # late: config stays importable without Mail
    try:
        kind = mailas.account_type(acct())
    except Exception as e:  # noqa: BLE001
        sys.exit(f"cannot ask Mail for the account type ({str(e)[:200]}). Start Mail and rerun; without --execute, {what} is a "
                 "dry-run and does not need this.")
    if kind.strip().lower() != "icloud":
        sys.exit(f"REFUSE: {what} changes mail and Mail says this account is \"{kind.strip()}\", not iCloud. Only iCloud accounts were "
                 "ever tested, so nothing here moves mail or creates a rule on other accounts. What still works on this account: "
                 "search, read and attachments (apple-mail.sh), drafts (mail-draft.sh), build.py, shards.py, judging, "
                 "to_manifest.py, checks.py, and every script without --execute (the dry-run). To move mail of an iCloud "
                 "account, set MAIL_ACCT to that account's id.")
