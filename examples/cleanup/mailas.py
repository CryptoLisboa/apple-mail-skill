"""AppleScript helpers shared by the movers and checks. Forms used here are the ones that worked on
a 50k mailbox; see references/bulk-cleanup.md for the ones that do not. Nothing here deletes or
erases: the only scripts here that change mail are MOVE and MOVE_EXISTING, between two folders of one
account. MOVE creates the destination folder if it is missing (the holding folder); MOVE_EXISTING,
which the restores use, fails instead. make_rule.py holds the one that adds a rule."""
import subprocess

RS = chr(30)
GS = chr(29)

LIST = r'''
on run argv
    with timeout of 1800 seconds
        tell application "Mail"
            set src to mailbox (item 2 of argv) of account id (item 1 of argv)
            set ids to id of every message of src
            set mids to message id of every message of src
            set subs to subject of every message of src
        end tell
    end timeout
    set AppleScript's text item delimiters to (ASCII character 30)
    set a to ids as text
    set b to mids as text
    set c to subs as text
    set AppleScript's text item delimiters to ""
    return a & (ASCII character 29) & b & (ASCII character 29) & c
end run
'''

IDS = r'''
on run argv
    with timeout of 900 seconds
        tell application "Mail" to set ids to id of every message of (mailbox (item 2 of argv) of account id (item 1 of argv))
    end timeout
    set AppleScript's text item delimiters to ","
    set txt to ids as text
    set AppleScript's text item delimiters to ""
    return txt
end run
'''

MOVE = r'''
on run argv
    with timeout of 3600 seconds
        tell application "Mail"
            set acct to account id (item 1 of argv)
            set src to mailbox (item 2 of argv) of acct
            if not (exists mailbox (item 3 of argv) of acct) then
                make new mailbox with properties {name:(item 3 of argv)} at acct
                delay 2
            end if
            move (every message of src whose __COND__) to mailbox (item 3 of argv) of acct
        end tell
    end timeout
    return "done"
end run
'''

# The restores: the destination is the source folder the mail came from. If it is missing, fail:
# never make a folder (a mistyped name would otherwise become a new folder holding the mail).
MOVE_EXISTING = MOVE.replace('''            if not (exists mailbox (item 3 of argv) of acct) then
                make new mailbox with properties {name:(item 3 of argv)} at acct
                delay 2
            end if
''', '''            if not (exists mailbox (item 3 of argv) of acct) then error "no folder named " & (item 3 of argv) & " in this account; nothing moved"
''')
assert MOVE_EXISTING != MOVE


def osa(script, args, timeout=3700):
    p = subprocess.run(["osascript", "-", *args], input=script, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f"osascript failed: {p.stderr.strip()[:300]}")
    return p.stdout


def norm(s):
    return " ".join((s or "").split())


def strip_id(h):
    return (h or "").strip().strip("<>")


def parse_listing(raw):
    """Three parallel lists, never interleaved: text inside a subject cannot forge another
    message's id. Any separator character inside mail data breaks the counts and aborts."""
    if raw.endswith("\n"):
        raw = raw[:-1]
    parts = raw.split(GS)
    if len(parts) != 3:
        raise RuntimeError("mailbox listing: unexpected group separator in mail data; aborting")
    if parts[0] == "":
        return {}
    a, b, c = (p.split(RS) for p in parts)
    if not (len(a) == len(b) == len(c)) or len(set(a)) != len(a):
        raise RuntimeError(f"mailbox listing: list lengths differ ({len(a)}/{len(b)}/{len(c)}) or duplicate ids; aborting")
    return {int(i): (m, t) for i, m, t in zip(a, b, c)}


def _ghosts(found):
    """Ids Mail still lists although its index marks them deleted. Seen: after a move out of a
    folder whose messages had not reached the server yet, Mail copies, marks the original deleted
    and keeps listing it until the next server sync. Such a message has left the folder."""
    import config  # late: mailas stays importable on its own
    found, dead, live = sorted(found), set(), config.live()
    for c in range(0, len(found), 500):
        ch = found[c:c + 500]
        dead.update(r[0] for r in live.execute(f"SELECT ROWID FROM messages WHERE deleted = 1 AND ROWID IN ({','.join('?' * len(ch))})", ch))
    return dead


def listing(acct, mbox):
    """{mail id: (Message-ID, subject)} as Mail itself sees the mailbox, minus ghosts. Mail's id == Envelope Index ROWID."""
    got = parse_listing(osa(LIST, [acct, mbox]))
    for i in _ghosts(got):
        del got[i]
    return got


def ids(acct, mbox):
    got = {int(x) for x in osa(IDS, [acct, mbox], timeout=1000).strip().split(",") if x.strip()}
    return got - _ghosts(got)


def move_exact(acct, src, dest, want, create=False):
    """Move exactly the ids in `want` that are in src to dest (dest is created if missing only when
    `create`: the holding folder; a restore's destination must exist), then
    re-read src. Returns (gone, extra, err): ids that left src, ids that left src WITHOUT being asked
    for, and the osascript error text if the call failed (Mail can quit mid-move: the source is
    re-read either way, so the ledger stays true). gone is None when even the re-read failed: what
    moved is then UNKNOWN and must be logged as such. Callers must STOP when extra or err is set:
    one run moved a neighbouring message, and only this comparison shows it."""
    try:
        before = ids(acct, src)
    except Exception as e:  # noqa: BLE001  (Mail not running, folder missing): nothing was sent
        return set(), set(), f"could not read the source folder, nothing sent: {e}"[:400]
    send = [i for i in want if i in before]
    if not send:
        return set(), set(), None
    cond = " or ".join(f"id is {int(i)}" for i in send)
    err = None
    try:
        osa((MOVE if create else MOVE_EXISTING).replace("__COND__", cond), [acct, src, dest])
    except Exception as e:  # noqa: BLE001
        err = str(e)[:300]
    try:
        after = ids(acct, src)
    except Exception as e:  # noqa: BLE001
        return None, set(), f"{err or ''} | could not re-read source after the move: {e}"[:400]
    gone = before - after
    return gone & set(send), gone - set(send), err


ACCOUNT_TYPE = r'''
on run argv
    tell application "Mail" to return (account type of account id (item 1 of argv)) as text
end run
'''


def account_type(acct):
    """Mail's account type of the account as text: "iCloud", "imap", "pop", ..."""
    return osa(ACCOUNT_TYPE, [acct], timeout=60).strip()


TRASH_OF = r'''
on run argv
    set out to {}
    tell application "Mail"
        repeat with mb in (every mailbox of trash mailbox)
            if (id of account of mb) is (item 1 of argv) then set end of out to (name of mb)
        end repeat
    end tell
    set AppleScript's text item delimiters to (ASCII character 30)
    set txt to out as text
    set AppleScript's text item delimiters to ""
    return txt
end run
'''


def trash_names(acct):
    """Names of the account's Trash mailbox(es) as Mail itself has them (members of its unified
    Trash). This is Mail's own answer, not a guess from folder names."""
    raw = osa(TRASH_OF, [acct], timeout=120)
    raw = raw[:-1] if raw.endswith("\n") else raw
    return [x for x in raw.split(RS) if x]


JUNK_OF = TRASH_OF.replace("trash mailbox", "junk mailbox")


def junk_names(acct):
    """Names of the account's Junk mailbox(es) as Mail itself has them (members of its unified
    Junk), asked the same way as trash_names(). May be empty."""
    raw = osa(JUNK_OF, [acct], timeout=120)
    raw = raw[:-1] if raw.endswith("\n") else raw
    return [x for x in raw.split(RS) if x]


ACCOUNTS = r'''
on run argv
    tell application "Mail" to set ids to id of every account
    set AppleScript's text item delimiters to (ASCII character 30)
    set txt to ids as text
    set AppleScript's text item delimiters to ""
    return txt
end run
'''


def account_ids():
    """Ids of every account set up in Mail, enabled or not."""
    raw = osa(ACCOUNTS, [], timeout=120)
    raw = raw[:-1] if raw.endswith("\n") else raw
    return [x for x in raw.split(RS) if x]
