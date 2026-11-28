"""Synthetic Mail for the tests: a fake Envelope Index (SQLite) under a fake HOME, and a fake
`osascript` first on PATH that answers the AppleScripts of mailas.py / make_rule.py from that index.
The real scripts run unmodified as subprocesses. No real mail, no Mail.app, no network: every
child gets HOME, PATH and proxy variables that point at this sandbox.
"""
import atexit
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path
from urllib.parse import quote

sys.dont_write_bytecode = True

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent
CLEANUP = REPO / "examples" / "cleanup"
ACCT = "00000000-0000-4000-8000-000000000001"
OTHER = "00000000-0000-4000-8000-000000000002"
HOLD = "ToDelete-2026-11"
TRASH = "Deleted Messages"
RS, GS = chr(30), chr(29)

SCHEMA = """
CREATE TABLE mailboxes(ROWID INTEGER PRIMARY KEY, url TEXT);
CREATE TABLE message_global_data(ROWID INTEGER PRIMARY KEY, message_id_header TEXT, model_category INTEGER);
CREATE TABLE addresses(ROWID INTEGER PRIMARY KEY, address TEXT, comment TEXT);
CREATE TABLE subjects(ROWID INTEGER PRIMARY KEY, subject TEXT);
CREATE TABLE summaries(ROWID INTEGER PRIMARY KEY, summary TEXT);
CREATE TABLE messages(ROWID INTEGER PRIMARY KEY AUTOINCREMENT, global_message_id INT, sender INT, subject_prefix TEXT,
  subject INT, summary INT, date_received INT, date_sent INT, size INT DEFAULT 1000, read INT DEFAULT 0, flagged INT DEFAULT 0,
  flags INT DEFAULT 0, conversation_id INT, date_last_viewed INT, mailbox INT, deleted INT DEFAULT 0, remote_id INT);
CREATE TABLE attachments(ROWID INTEGER PRIMARY KEY, message INT, name TEXT);
CREATE TABLE recipients(ROWID INTEGER PRIMARY KEY, message INT, address INT);
"""

# The fake osascript. Reads the AppleScript on stdin, the arguments after "-", and the state file.
OSASCRIPT = r'''
import json, re, sqlite3, sys
from urllib.parse import quote
STATE = __STATE__
CALLS = __CALLS__
RS, GS = chr(30), chr(29)
script, args = sys.stdin.read(), sys.argv[2:]
st = json.load(open(STATE))
if "move (every message of src whose" in script:
    kind = "move"
elif "make new rule" in script:
    kind = "rule"
elif "account type of account id" in script:
    kind = "account_type"
elif "every mailbox of trash mailbox" in script:
    kind = "trash_names"
elif "every mailbox of junk mailbox" in script:
    kind = "junk_names"
elif "set ids to id of every account" in script:
    kind = "accounts"
elif "set mids to message id of every message" in script:
    kind = "list"
elif "set ids to id of every message" in script:
    kind = "ids"
else:
    kind = "UNKNOWN"
st["counts"][kind] = st["counts"].get(kind, 0) + 1
n = st["counts"][kind]
json.dump(st, open(STATE, "w"))
with open(CALLS, "a") as f:
    f.write(json.dumps({"kind": kind, "n": n, "args": args[:3]}) + "\n")

def fail(msg):
    sys.stderr.write("execution error: " + msg + "\n")
    sys.exit(1)

if kind == "UNKNOWN":
    fail("fake osascript: unknown script")
if not st["running"]:
    fail("Mail got an error: Application isn't running. (-600)")
if kind in ("trash_names", "junk_names"):
    a = args[0]
    sys.stdout.write(RS.join(st["accounts"].get(a, {}).get(kind.split("_")[0], [])) + "\n")
    sys.exit(0)
if kind == "accounts":
    sys.stdout.write(RS.join(st["accounts"]) + "\n")
    sys.exit(0)
acct = st["accounts"].get(args[0])
if acct is None:
    fail("Mail got an error: Can't get account id. (-1728)")
if kind == "account_type":
    sys.stdout.write(acct["type"] + "\n")
    sys.exit(0)
con = sqlite3.connect(st["index"])

def box(name, create=False):
    url = "imap://%s/%s" % (args[0], quote(name))
    r = con.execute("SELECT ROWID FROM mailboxes WHERE url = ? COLLATE NOCASE", (url,)).fetchone()
    if r:
        return r[0]
    if create:
        return con.execute("INSERT INTO mailboxes(url) VALUES (?)", (url,)).lastrowid
    fail("Mail got an error: Can't get mailbox \"%s\". (-1728)" % name)

def ids(b):
    return [r[0] for r in con.execute("SELECT ROWID FROM messages WHERE mailbox = ? AND deleted = 0 ORDER BY ROWID", (b,))]

def move(i, dest):
    cols = "global_message_id, sender, subject_prefix, subject, summary, date_received, date_sent, size, read, flagged, flags, conversation_id, date_last_viewed"
    r = con.execute("SELECT " + cols + " FROM messages WHERE ROWID = ?", (i,)).fetchone()
    con.execute("DELETE FROM messages WHERE ROWID = ?", (i,))
    new = con.execute("INSERT INTO messages(" + cols + ", mailbox) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (*r, dest)).lastrowid
    con.execute("UPDATE messages SET remote_id = ? WHERE ROWID = ?", (None if st.get("unsynced") else 100000 + new, new))
    con.execute("UPDATE attachments SET message = ? WHERE message = ?", (new, i))
    return new

def after_hooks(hooks):
    """The owner (or a Mail rule) acting right after this call: flag messages, file them elsewhere,
    delete an (empty) folder."""
    for h in hooks:
        if h.get("drop_box"):
            con.execute("DELETE FROM mailboxes WHERE url = ? COLLATE NOCASE", ("imap://%s/%s" % (args[0], quote(h["drop_box"])),))
        for i in h.get("flag", []):
            con.execute("UPDATE messages SET flagged = 1 WHERE ROWID = ?", (i,))
        for i in h.get("relocate", []):
            move(i, box(h.get("to", "Archive"), create=True))
    con.commit()

hooks = [h for h in st.get("hooks", []) if h.get("on") == kind and h.get("n") == n]
if kind == "ids":
    sys.stdout.write(",".join(map(str, ids(box(args[1])))) + "\n")
    after_hooks(hooks)
elif kind == "list":
    b = box(args[1])
    rows = con.execute("""SELECT m.ROWID, COALESCE(g.message_id_header, ''), TRIM(COALESCE(m.subject_prefix,'') || COALESCE(s.subject,''))
                          FROM messages m LEFT JOIN message_global_data g ON g.ROWID = m.global_message_id
                          LEFT JOIN subjects s ON s.ROWID = m.subject WHERE m.mailbox = ? AND m.deleted = 0 ORDER BY m.ROWID""", (b,)).fetchall()
    over = st.get("list_override", {})
    a = [str(r[0]) for r in rows]
    mids = [over.get(str(r[0]), {}).get("mid", r[1].strip().strip("<>")) for r in rows]
    subs = [over.get(str(r[0]), {}).get("subject", r[2]) for r in rows]
    sys.stdout.write(RS.join(a) + GS + RS.join(mids) + GS + RS.join(subs) + "\n")
elif kind == "move":
    cond = script.split("whose", 1)[1].split(")", 1)[0]
    want = [int(x) for x in re.findall(r"id is (\d+)", cond)]
    # like Mail: a missing destination is made only by the script that makes one (MOVE); the
    # restores' script (MOVE_EXISTING) fails on it
    src, dest = box(args[1]), box(args[2], create="make new mailbox" in script)
    if any(h.get("error") for h in hooks):
        con.commit()
        fail("Mail got an error: AppleEvent timed out. (-1712)")
    present = set(ids(src))
    for i in want:
        if i in present:
            move(i, dest)
    for h in hooks:
        if h.get("neighbour"):
            rest = [i for i in ids(src) if i not in want]
            if rest:
                move(rest[0], dest)
    after_hooks(hooks)
    sys.stdout.write("done\n")
elif kind == "rule":
    b = box(args[2])
    st = json.load(open(STATE))
    st.setdefault("rules", []).append({"name": args[1], "folder": args[2], "senders": args[3:]})
    json.dump(st, open(STATE, "w"))
    sys.stdout.write("conditions %d, enabled true, folder %s\n" % (len(args) - 3, args[2]))
'''


class Result:
    def __init__(self, code, out, err):
        self.code, self.out, self.err = code, out, err

    @property
    def text(self):
        return self.out + self.err

    def __repr__(self):
        return f"<exit {self.code}>\n--- stdout\n{self.out}\n--- stderr\n{self.err}"


class World:
    def __init__(self, hold=HOLD, acct_type="iCloud", trash=TRASH, junk="Junk", other_account=True):
        self.root = Path(tempfile.mkdtemp(prefix="apple-mail-test-")).resolve()
        atexit.register(shutil.rmtree, self.root, True)
        self.home = self.root / "home"
        self.vdir = self.home / "Library" / "Mail" / "V10"
        (self.vdir / "MailData").mkdir(parents=True)
        self.index = self.vdir / "MailData" / "Envelope Index"
        self.work = self.root / "work"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        (self.root / "tmp").mkdir()
        self.state_file = self.root / "mail-state.json"
        self.calls_file = self.root / "calls.jsonl"
        self.calls_file.write_text("")
        self.hold = hold
        self.state = {"index": str(self.index), "running": True, "counts": {}, "hooks": [], "list_override": {},
                      "accounts": {ACCT: {"type": acct_type, "trash": [trash], "junk": [junk] if junk else []}}}
        if other_account:  # a second account in Mail, of another provider
            self.state["accounts"][OTHER] = {"type": "imap", "trash": ["Trash"], "junk": ["Spam"]}
        self.save()
        osa = self.bin / "osascript"
        osa.write_text(f"#!{sys.executable} -I\n" + OSASCRIPT.replace("__STATE__", repr(str(self.state_file)))
                       .replace("__CALLS__", repr(str(self.calls_file))))
        osa.chmod(0o755)
        con = sqlite3.connect(self.index)
        con.executescript(SCHEMA)
        con.commit()
        con.close()
        for b in ("INBOX", "Sent Messages", trash, "Bulk") + ((junk,) if junk else ()):
            self.mbox(b)
        if other_account:
            self.mbox("INBOX", OTHER)
        self.env = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "TMPDIR": str(self.root / "tmp"),
                    "LANG": "en_US.UTF-8", "MAIL_CLEANUP_DIR": str(self.work), "MAIL_ACCT": ACCT, "MAIL_HOLD": hold,
                    "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9", "ALL_PROXY": "http://127.0.0.1:9",
                    "http_proxy": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9", "no_proxy": "", "NO_PROXY": ""}
        # The one thing that must never happen: a child reaching the real osascript or the real mail store.
        assert shutil.which("osascript", path=self.env["PATH"]) == str(osa), "fake osascript is not first on PATH"
        assert self.home != Path.home()
        self._msg = 0

    # ---- state of the fake Mail
    def save(self):
        self.state_file.write_text(json.dumps(self.state))

    def load(self):
        self.state = json.loads(self.state_file.read_text())
        return self.state

    def set(self, **kw):
        self.load()
        self.state.update(kw)
        self.save()

    def hook(self, **kw):
        self.load()
        self.state["hooks"].append(kw)
        self.save()

    def override_listing(self, rid, **kw):
        self.load()
        self.state["list_override"][str(rid)] = kw
        self.save()

    def calls(self, kind=None):
        cs = [json.loads(l) for l in self.calls_file.read_text().splitlines() if l]
        return [c for c in cs if kind is None or c["kind"] == kind]

    # ---- fake index
    def con(self):
        return sqlite3.connect(self.index)

    def mbox(self, name, acct=ACCT):
        url = f"imap://{acct}/{quote(name)}"
        with self.con() as c:
            r = c.execute("SELECT ROWID FROM mailboxes WHERE url = ?", (url,)).fetchone()
            return r[0] if r else c.execute("INSERT INTO mailboxes(url) VALUES (?)", (url,)).lastrowid

    def add(self, box, subject, sender="news@shop.example.com", mid=None, name="Shop", received=None, flagged=0,
            body="Hello, this is a synthetic message.", attachments=(), acct=ACCT, flags=0):
        self._msg += 1
        mid = f"<m{self._msg}@example.com>" if mid is None else mid
        received = received or 1_790_000_000 + self._msg * 60
        mb = self.mbox(box, acct)  # before the transaction below: mbox() opens a connection of its own
        with self.con() as c:
            g = c.execute("INSERT INTO message_global_data(message_id_header) VALUES (?)", (mid,)).lastrowid
            a = c.execute("INSERT INTO addresses(address, comment) VALUES (?,?)", (sender, name)).lastrowid
            s = c.execute("INSERT INTO subjects(subject) VALUES (?)", (subject,)).lastrowid
            r = c.execute("""INSERT INTO messages(global_message_id, sender, subject_prefix, subject, date_received, date_sent,
                             flagged, flags, mailbox) VALUES (?,?,?,?,?,?,?,?,?)""",
                          (g, a, "", s, received, received - 5, flagged, flags, mb)).lastrowid
            c.execute("UPDATE messages SET remote_id = ?, conversation_id = ? WHERE ROWID = ?", (r, r, r))
            for n in attachments:
                c.execute("INSERT INTO attachments(message, name) VALUES (?,?)", (r, n))
        d = self.vdir / acct / f"{box}.mbox" / "Data" / "Messages"
        d.mkdir(parents=True, exist_ok=True)
        raw = (f"From: {name} <{sender}>\r\nSubject: {subject}\r\nMessage-ID: {mid}\r\n"
               f"Content-Type: text/plain; charset=utf-8\r\n\r\n{body}\r\n").encode()
        (d / f"{r}.emlx").write_bytes(str(len(raw)).encode() + b"\n" + raw)
        return r

    def box_exists(self, name, acct=ACCT):
        """Unlike mbox() / ids() / subjects(), never creates the folder."""
        with self.con() as c:
            return c.execute("SELECT 1 FROM mailboxes WHERE url = ?", (f"imap://{acct}/{quote(name)}",)).fetchone() is not None

    def drop_box(self, name, acct=ACCT):
        """The owner deleting an (empty) folder in Mail."""
        with self.con() as c:
            c.execute("DELETE FROM mailboxes WHERE url = ?", (f"imap://{acct}/{quote(name)}",))

    def ids(self, box, acct=ACCT):
        with self.con() as c:
            return [r[0] for r in c.execute("SELECT ROWID FROM messages WHERE mailbox = ? AND deleted = 0 ORDER BY ROWID",
                                            (self.mbox(box, acct),))]

    def subjects(self, box, acct=ACCT):
        with self.con() as c:
            return sorted(r[0] for r in c.execute("""SELECT s.subject FROM messages m JOIN subjects s ON s.ROWID = m.subject
                                                     WHERE m.mailbox = ? AND m.deleted = 0""", (self.mbox(box, acct),)))

    def flag(self, rid, value=1):
        with self.con() as c:
            c.execute("UPDATE messages SET flagged = ? WHERE ROWID = ?", (value, rid))

    def move_by_hand(self, rid, dest, acct=ACCT):
        """What the owner dragging a message in Mail looks like in the index: a new ROWID in dest."""
        cols = ("global_message_id, sender, subject_prefix, subject, summary, date_received, date_sent, size, read, flagged, "
                "flags, conversation_id, date_last_viewed")
        dest_id = self.mbox(dest, acct)
        with self.con() as c:
            r = c.execute(f"SELECT {cols} FROM messages WHERE ROWID = ?", (rid,)).fetchone()
            c.execute("DELETE FROM messages WHERE ROWID = ?", (rid,))
            new = c.execute(f"INSERT INTO messages({cols}, mailbox) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (*r, dest_id)).lastrowid
            c.execute("UPDATE messages SET remote_id = ? WHERE ROWID = ?", (200000 + new, new))
        return new

    def dump(self):
        """Everything a dry-run must leave as it was: Mail's index, the ledger, the snapshot, rules."""
        out = {}
        for name, p in (("index", self.index), ("ledger", self.work / "ledger.db"), ("mail", self.work / "mail.db")):
            if p.exists():
                c = sqlite3.connect(p)
                out[name] = list(c.iterdump())
                c.close()
        out["rules"] = self.load().get("rules", [])
        return out

    # ---- running the real scripts
    def run(self, script, *args, env=None, cwd=None):
        e = dict(self.env)
        for k, v in (env or {}).items():
            if v is None:
                e.pop(k, None)
            else:
                e[k] = v
        assert shutil.which("osascript", path=e["PATH"]) == str(self.bin / "osascript")
        p = subprocess.run([sys.executable, "-I", "-B", str(CLEANUP / script), *args], capture_output=True, text=True,
                           env=e, cwd=cwd or self.root, timeout=300)
        return Result(p.returncode, p.stdout, p.stderr)

    def ok(self, script, *args, **kw):
        r = self.run(script, *args, **kw)
        assert r.code == 0, f"{script} {args} failed: {r!r}"
        return r

    def ledger(self, sql, *a):
        c = sqlite3.connect(self.work / "ledger.db")
        try:
            return c.execute(sql, a).fetchall()
        finally:
            c.close()

    # ---- judging, as the judge agents would write it
    def shard_rows(self, stage):
        out = {}
        for f in sorted((self.work / stage / "in").glob("shard_*.tsv")):
            lines = f.read_text(encoding="utf-8").splitlines()
            head = lines[0].split("\t")
            out[int(f.stem.split("_")[1])] = [dict(zip(head, l.split("\t"))) for l in lines[1:] if l]
        return out

    def judge(self, stage, junk, rescue=lambda r: False):
        """junk / rescue: predicates on a shard row (dict with id, sender, subject, ...)."""
        for sh, rows in self.shard_rows(stage).items():
            o = self.work / stage / "out" / f"shard_{sh:03d}.csv"
            v = self.work / stage / "ver" / f"shard_{sh:03d}.csv"
            o.write_text("id,verdict,cat\n" + "".join(f"{r['id']},{'junk' if junk(r) else 'keep'},test\n" for r in rows))
            v.write_text("id,reason\n" + "".join(f"{r['id']},rescued by test\n" for r in rows if rescue(r))
                         + f"#done rows_read={len(rows)}\n")

    def never_touch(self, *lines):
        self.work.mkdir(parents=True, exist_ok=True)
        (self.work / "never-touch.txt").write_text("".join(l + "\n" for l in lines))

    def to_holding(self, junk=lambda r: r["subject"].startswith("Deal"), rescue=lambda r: False):
        """Playbook steps 1-6: never-touch, build, shards, judge, manifest, move. Returns move.py's result."""
        if not (self.work / "never-touch.txt").exists():
            self.never_touch()
        self.ok("build.py")
        self.ok("shards.py", "judge")
        self.judge("judge", junk, rescue)
        self.ok("to_manifest.py", "--commit")
        return self.ok("move.py", "--execute")

    def audit(self, junk=lambda r: True, rescue=lambda r: False):
        """Steps 9a-9c: rebuild, audit shards, judge them."""
        self.ok("build.py")
        self.ok("shards.py", "audit", "--fresh")
        self.judge("audit", junk, rescue)


# ---- a tiny runner: each test file calls main(globals())
def main(ns):
    tests = [(k, v) for k, v in ns.items() if k.startswith("test_") and callable(v)]
    only = sys.argv[1:]
    failed = 0
    for name, fn in tests:
        if only and name not in only:
            continue
        try:
            fn()
            print(f"  PASS {name}")
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"  FAIL {name}")
            traceback.print_exc(file=sys.stdout)
    sys.exit(1 if failed else 0)


def has(text, *parts):
    for p in parts:
        assert p in text, f"expected {p!r} in:\n{text}"
