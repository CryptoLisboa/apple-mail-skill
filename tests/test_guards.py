"""Every Trash guard, the provider guard, the work-dir guard and the MAIL_HOLD / move-log guard.
Each refusal must name a way forward, and that way forward must then be accepted."""
import shutil
import sqlite3
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake import ACCT, HOLD, OTHER, REPO, World, has, main  # noqa: E402


def senders(w):
    f = w.root / "senders.txt"
    f.write_text("news@shop.example.com\ninfo@x.com\nnewsinfo@x.com\n")
    return str(f)


def refused(r, *parts):
    assert r.code not in (0, None), f"expected a refusal: {r!r}"
    has(r.text, *parts)


# ---- Trash, by its usual names (no Mail needed)

def test_mail_hold_trash_names_refused_everywhere():
    w = World()
    for name in ("Trash", "deleted messages", "Deleted  Messages", "BIN", "Deleted Items", "Recently Deleted"):
        for script, args in (("checks.py", ["ids"]), ("move.py", []), ("restore_keeps.py", []), ("shards.py", ["audit"]),
                             ("build.py", []), ("to_manifest.py", [])):
            refused(w.run(script, *args, env={"MAIL_HOLD": name}), "REFUSE: MAIL_HOLD is", "a Trash folder",
                    "Set MAIL_HOLD to a new folder of its own")
    assert not w.calls(), "a Trash refusal asked Mail first"
    # the way forward: unset MAIL_HOLD (default ToDelete-YYYY-MM) or name a folder of its own
    w.ok("checks.py", "ids", env={"MAIL_HOLD": None})
    w.ok("checks.py", "ids", env={"MAIL_HOLD": "ToDelete-own"})
    refused(w.run("checks.py", "ids", env={"MAIL_HOLD": "inbox"}), "MAIL_HOLD is INBOX", "folder of its own")
    refused(w.run("checks.py", "ids", env={"MAIL_HOLD": "INBOX "}), "MAIL_HOLD is INBOX", "folder of its own")

def test_test_source_trash_refused():
    w = World()
    for name in ("Trash", "Deleted Messages", "bin"):
        refused(w.run("checks.py", "ids", env={"MAIL_TEST_SOURCE": name}), "REFUSE: MAIL_TEST_SOURCE is", "Unset MAIL_TEST_SOURCE")
    refused(w.run("checks.py", "ids", env={"MAIL_TEST_SOURCE": HOLD}), "same folder", "holding folder of its own")
    w.ok("checks.py", "ids", env={"MAIL_TEST_SOURCE": "Bulk"})
    w.ok("checks.py", "ids", env={"MAIL_TEST_SOURCE": None})


def test_rule_folder_trash_refused_even_in_dry_run():
    w = World(other_account=False)
    s = senders(w)
    for name in ("Trash", "Deleted Messages", "bin"):
        refused(w.run("make_rule.py", "Junk senders", s, name), "REFUSE: the rule's folder is", "Name another folder")
        refused(w.run("make_rule.py", "Junk senders", s, name, "--execute"), "REFUSE: the rule's folder is")
    for name in ("INBOX", " INBOX", "INBOX ", "Inbox"):
        refused(w.run("make_rule.py", "Junk senders", s, name), "not INBOX")
        refused(w.run("make_rule.py", "Junk senders", s, name, "--execute"), "not INBOX")
    for name in (HOLD, HOLD.lower(), f" {HOLD} "):  # the job's holding folder: its mail is due to be erased
        refused(w.run("make_rule.py", "Junk senders", s, name, "--execute"), "a holding folder (MAIL_HOLD")
    # MAIL_HOLD's default changes with the month: a holding folder of another month is refused too
    for name in ("ToDelete-2026-10", "todelete-2025-01-2"):
        refused(w.run("make_rule.py", "Junk senders", s, name, "--execute", env={"MAIL_HOLD": None}), "a holding folder")
    refused(w.run("make_rule.py", "Junk senders", s, "a/b", "--execute"), "top-level folder")
    assert not w.calls("rule") and not w.load().get("rules")
    # the way forward: another folder, or the default
    r = w.ok("make_rule.py", "Junk senders", s)
    has(r.out, "-> folder 'Bulk'", "('info@x.com', 'newsinfo@x.com')", "dry-run: no rule created")
    w.ok("make_rule.py", "Junk senders", s, "Bulk", "--execute")
    assert w.load()["rules"] == [{"name": "Junk senders", "folder": "Bulk",
                                  "senders": ["news@shop.example.com", "info@x.com", "newsinfo@x.com"]}]


def test_rule_senders_must_be_full_addresses():
    """"From contains @" (or a bare domain) would file nearly all new mail into the rule's folder."""
    w = World(other_account=False)
    f = w.root / "senders.txt"
    for line in ("@", "@example.com", "example.com", "news@", "news@localhost", "a b@x.com", 'a"b@x.com', "news@x..com"):
        f.write_text(f"news@shop.example.com\n{line}\n")
        for args in ((), ("Bulk", "--execute")):
            refused(w.run("make_rule.py", "Junk senders", str(f), *args), "one plain address per line")
    assert not w.calls("rule") and not w.load().get("rules")
    f.write_text("news@shop.example.com\n")
    w.ok("make_rule.py", "Junk senders", str(f), "Bulk", "--execute")
    assert w.load()["rules"][0]["senders"] == ["news@shop.example.com"]


# ---- Trash, by the name Mail itself gives this account's Trash (needs Mail)

def test_trash_by_mails_own_name():
    w = World(trash="Rubbish", other_account=False)
    w.add("INBOX", "Deals 1")
    w.never_touch()
    w.ok("build.py")
    w.mbox("Rubbish")
    s = senders(w)
    hold = {"MAIL_HOLD": "Rubbish"}
    refused(w.run("move.py", env=hold), "REFUSE: MAIL_HOLD is \"Rubbish\"", "Set MAIL_HOLD")
    refused(w.run("move.py", "--execute", env=hold), "REFUSE: MAIL_HOLD is \"Rubbish\"")
    refused(w.run("checks.py", "holding", env=hold), "REFUSE: MAIL_HOLD is \"Rubbish\"")
    refused(w.run("restore_keeps.py", env=hold), "REFUSE: MAIL_HOLD is \"Rubbish\"")
    src = {"MAIL_TEST_SOURCE": "Rubbish"}
    refused(w.run("move.py", env=src), "the source folder (MAIL_TEST_SOURCE) is \"Rubbish\"", "Unset MAIL_TEST_SOURCE")
    refused(w.run("restore_keeps.py", "--execute", env=src), "is \"Rubbish\"", "Unset MAIL_TEST_SOURCE")
    refused(w.run("make_rule.py", "Junk", s, "rubbish", "--execute"), "REFUSE: the rule's folder is \"rubbish\"", "Name another folder")
    # a rehearsal's source goes to the model: shards.py asks Mail too, and writes no shard
    refused(w.run("shards.py", "judge", env=src), "the source folder (MAIL_TEST_SOURCE) is \"Rubbish\"", "Unset MAIL_TEST_SOURCE")
    assert not (w.work / "judge").exists(), "shards were cut from Trash"
    assert not w.calls("move") and not w.calls("rule")
    # way forward: the same commands with a folder of its own
    w.ok("move.py")
    w.ok("make_rule.py", "Junk", s, "Bulk", "--execute")


def test_mail_names_no_single_trash():
    w = World()
    w.add("INBOX", "Deals 1")
    w.to_holding()
    w.load()
    w.state["accounts"][w.env["MAIL_ACCT"]]["trash"] = []
    w.save()
    refused(w.run("checks.py", "holding"), "Mail names 0 Trash folders", "open that account's Trash in Mail once")
    w.set(running=False)
    refused(w.run("move.py"), "cannot ask Mail which folder is this account's Trash", "Start Mail and rerun")


# ---- system folders (Junk / Spam, Sent, Drafts, Archive) and a holding folder that is not new

def test_system_folder_names_refused():
    w = World(other_account=False)
    s = senders(w)
    for name in ("Junk", "spam", "Archive", "Sent Messages", "sent  messages", "Drafts", "Bulk Mail"):
        for script, args in (("checks.py", ["ids"]), ("move.py", []), ("restore_keeps.py", []), ("shards.py", ["audit"]),
                             ("to_manifest.py", [])):
            refused(w.run(script, *args, env={"MAIL_HOLD": name}), "REFUSE: MAIL_HOLD is", "a system folder",
                    "Set MAIL_HOLD to a new folder of its own")
        refused(w.run("checks.py", "ids", env={"MAIL_TEST_SOURCE": name}), "REFUSE: MAIL_TEST_SOURCE is", "a system folder",
                "Unset MAIL_TEST_SOURCE")
        refused(w.run("make_rule.py", "Junk senders", s, name), "REFUSE: the rule's folder is", "a system folder", "Name another folder")
        refused(w.run("make_rule.py", "Junk senders", s, name, "--execute"), "REFUSE: the rule's folder is", "a system folder")
    assert not w.calls(), "a system-folder refusal asked Mail first"
    # the way forward named: a folder of its own
    w.ok("checks.py", "ids", env={"MAIL_HOLD": "ToDelete-own"})
    w.ok("make_rule.py", "Junk senders", s, "Bulk", "--execute")


def test_junk_by_mails_own_name():
    w = World(junk="Unwanted", other_account=False)
    w.add("INBOX", "Deals 1")
    w.never_touch()
    w.ok("build.py")
    s = senders(w)
    refused(w.run("move.py", env={"MAIL_HOLD": "Unwanted"}), "REFUSE: MAIL_HOLD is \"Unwanted\"", "a system folder")
    refused(w.run("move.py", "--execute", env={"MAIL_HOLD": "unwanted"}), "REFUSE: MAIL_HOLD is \"unwanted\"", "a system folder")
    refused(w.run("checks.py", "holding", env={"MAIL_HOLD": "Unwanted"}), "a system folder")
    refused(w.run("move.py", env={"MAIL_TEST_SOURCE": "Unwanted"}), "the source folder (MAIL_TEST_SOURCE) is \"Unwanted\"")
    refused(w.run("make_rule.py", "Junk", s, "Unwanted", "--execute"), "REFUSE: the rule's folder is \"Unwanted\"", "Name another folder")
    assert not w.calls("move") and not w.calls("rule")
    w.ok("move.py")
    w.ok("make_rule.py", "Junk", s, "Bulk", "--execute")
    # Mail cannot say which folder is the Junk: refuse, do not guess
    p = w.bin / "osascript"
    p.write_text(p.read_text().replace('if kind in ("trash_names", "junk_names"):', 'if kind == "junk_names":\n'
                                       '    fail("Mail got an error (-1728)")\nif kind in ("trash_names", "junk_names"):'))
    refused(w.run("move.py"), "cannot ask Mail which folder is this account's Junk", "Start Mail and rerun")


def test_holding_folder_must_be_new_to_the_job():
    w = World()
    for i in range(3):
        w.add("INBOX", f"Deals {i}")
    w.mbox("Filed 2025")
    w.add("Filed 2025", "Lease contract signed", sender="landlord@example.org")
    w.add("Filed 2025", "Tax return 2025", sender="accountant@example.org")
    w.never_touch()
    w.ok("build.py")
    old = {"MAIL_HOLD": "Filed 2025"}
    for script, args in (("shards.py", ["judge"]), ("to_manifest.py", []), ("move.py", []), ("move.py", ["--execute"]),
                         ("checks.py", ["holding"]), ("shards.py", ["audit"]), ("restore_keeps.py", []),
                         ("restore_keeps.py", ["--execute"]), ("unsub.py", [])):
        refused(w.run(script, *args, env=old), "REFUSE: the holding folder \"Filed 2025\" already exists", "holds 2 message(s)",
                "Set MAIL_HOLD to a name no folder of this account has yet")
    assert not w.calls("move")
    assert w.subjects("Filed 2025") == ["Lease contract signed", "Tax return 2025"]
    # the way forward: a new name (move.py creates the folder); an existing EMPTY folder is fine too
    w.mbox("Empty one")
    w.ok("shards.py", "judge", env={"MAIL_HOLD": "Empty one"})
    w.to_holding()
    assert w.subjects(HOLD) == ["Deals 0", "Deals 1", "Deals 2"]
    w.ok("checks.py", "holding")
    # once this job moved into it, its own folder is accepted (and the other one still refused)
    w.ok("move.py", "--restore", str(w.ledger("SELECT rid FROM manifest ORDER BY rid")[0][0]), "--execute")
    w.ok("checks.py", "holding")
    refused(w.run("checks.py", "holding", env=old), "REFUSE: MAIL_HOLD is \"Filed 2025\"")
    assert w.subjects("Filed 2025") == ["Lease contract signed", "Tax return 2025"]


def test_rule_refuses_the_move_logs_holding_folder():
    """With MAIL_HOLD unset (or changed) later, the folder the move log moved junk into is still refused."""
    w = World(hold="Held mail", other_account=False)
    w.add("INBOX", "Deals 1")
    w.to_holding()
    for env in ({"MAIL_HOLD": None}, {"MAIL_HOLD": "Other name"}):
        refused(w.run("make_rule.py", "Junk senders", senders(w), "held  MAIL", "--execute", env=env), "a holding folder")
    assert not w.calls("rule")
    w.ok("make_rule.py", "Junk senders", senders(w), "Bulk", "--execute", env={"MAIL_HOLD": None})


def test_rule_refused_while_mail_has_another_account():
    w = World()  # a second (imap) account is set up in Mail
    s = senders(w)
    w.ok("make_rule.py", "Junk senders", s, "Bulk")  # the dry-run still works
    refused(w.run("make_rule.py", "Junk senders", s, "Bulk", "--execute"), "Mail has 1 account(s) besides MAIL_ACCT",
            "no account condition", "only account in Mail", "leave the rule out")
    assert not w.calls("rule") and not w.load().get("rules")
    # Mail does not answer the account list: refuse
    w = World(other_account=False)
    s = senders(w)
    p = w.bin / "osascript"
    p.write_text(p.read_text().replace('if kind == "accounts":\n', 'if kind == "accounts":\n    fail("Mail got an error (-600)")\n'))
    refused(w.run("make_rule.py", "Junk senders", s, "Bulk", "--execute"), "cannot ask Mail which accounts it has", "Start Mail")
    assert not w.calls("rule")
    # the way forward: MAIL_ACCT is the only account
    w = World(other_account=False)
    w.ok("make_rule.py", "Junk senders", senders(w), "Bulk", "--execute")
    assert len(w.load()["rules"]) == 1


def test_no_mail_store_is_a_refusal_not_a_traceback():
    w = World()
    shutil.rmtree(w.home / "Library" / "Mail" / "V10")
    for script, args in (("checks.py", ["ids"]), ("build.py", [])):
        r = w.run(script, *args)
        refused(r, "no V* folder in", "Open Mail once")
        assert "Traceback" not in r.text, r


# ---- provider guard

def test_non_icloud_account_refuses_every_mail_change():
    for kind in ("imap", "pop", "unknown"):
        w = World(acct_type=kind)
        for i in range(3):
            w.add("INBOX", f"Deals {i}")
        w.never_touch()
        w.ok("build.py")
        w.ok("shards.py", "judge")
        w.judge("judge", lambda r: True)
        w.ok("to_manifest.py", "--commit")
        for script, args in (("move.py", ["--execute"]), ("move.py", ["--restore", "1", "--execute"]),
                             ("restore_keeps.py", ["--execute"]), ("make_rule.py", ["Junk", senders(w), "--execute"])):
            refused(w.run(script, *args), f"Mail says this account is \"{kind}\", not iCloud", "every script without --execute",
                    "mail-draft.sh", "checks.py", "set MAIL_ACCT to that account's id")
        assert not w.calls("move") and not w.calls("rule"), w.calls()
        assert len(w.ids("INBOX")) == 3
        # what still works: the dry-runs and the checks
        has(w.ok("move.py").out, "verified 3")
        w.ok("make_rule.py", "Junk", senders(w))
        w.ok("checks.py", "ids")


def test_provider_unknown_when_mail_not_running():
    w = World()
    w.add("INBOX", "Deals 1")
    w.never_touch()
    w.ok("build.py")
    w.ok("shards.py", "judge")
    w.judge("judge", lambda r: True)
    w.ok("to_manifest.py", "--commit")
    # Mail answers the Trash question but not the account type: still no move
    p = w.bin / "osascript"
    src = p.read_text().replace('if kind == "account_type":\n    sys.stdout.write(acct["type"] + "\\n")',
                                'if kind == "account_type":\n    fail("Mail got an error (-600)")')
    p.write_text(src)
    refused(w.run("move.py", "--execute"), "cannot ask Mail for the account type", "Start Mail and rerun", "dry-run")
    assert not w.calls("move")


# ---- work dir, MAIL_ACCT, MAIL_HOLD against the move log

def test_work_dir_inside_the_skill_refused():
    w = World()
    for inside in (REPO / "tests" / "work-probe", REPO, REPO / "examples" / ".." / "work-probe"):
        r = w.run("checks.py", "ids", env={"MAIL_CLEANUP_DIR": str(inside)})
        refused(r, "REFUSE: MAIL_CLEANUP_DIR is inside the skill directory", "Set it to a private directory outside")
    for p in (REPO / "tests" / "work-probe", REPO / "work-probe"):
        assert not p.exists(), f"refusal created {p}"
        shutil.rmtree(p, ignore_errors=True)
    # via a symlink that points into the skill
    link = w.root / "link-to-skill"
    link.symlink_to(REPO)
    refused(w.run("checks.py", "ids", env={"MAIL_CLEANUP_DIR": str(link / "x")}), "inside the skill directory")
    refused(w.run("checks.py", "ids", env={"MAIL_CLEANUP_DIR": None}), "set MAIL_CLEANUP_DIR")
    w.ok("checks.py", "ids", env={"MAIL_CLEANUP_DIR": str(w.root / "elsewhere")})
    refused(w.run("checks.py", "ids", env={"MAIL_ACCT": "not-a-uuid"}), "set MAIL_ACCT")


def test_mail_hold_mismatch_with_move_log():
    w = World()
    for i in range(2):
        w.add("INBOX", f"Deals {i}")
    w.to_holding()
    other = {"MAIL_HOLD": "ToDelete-2026-12"}
    for script, args in (("checks.py", ["holding"]), ("move.py", []), ("move.py", ["--execute"]), ("restore_keeps.py", []),
                         ("shards.py", ["audit"]), ("to_manifest.py", [])):
        refused(w.run(script, *args, env=other), "REFUSE: MAIL_HOLD is \"ToDelete-2026-12\"", f"['{HOLD}']",
                "Set MAIL_HOLD to that folder")
    assert len(w.calls("move")) == 1
    w.ok("checks.py", "holding", env={"MAIL_HOLD": HOLD})


def test_unknown_move_rows_tie_the_holding_folder():
    """A first run whose rows are all UNKNOWN (Mail may have moved them) still names the holding folder."""
    w = World()
    w.add("INBOX", "Deals 1")
    w.never_touch()
    w.ok("build.py")
    w.ok("shards.py", "judge")
    w.judge("judge", lambda r: True)
    w.ok("to_manifest.py", "--commit")
    c = sqlite3.connect(w.work / "ledger.db")
    c.execute("""INSERT INTO moved SELECT rid, mailbox_id, remote_id, msgid_hdr, account, 'INBOX', ?, 'move',
                 'UNKNOWN (timed out)', '2026-11-01T00:00:00Z' FROM manifest""", (HOLD,))
    c.commit()
    c.close()
    refused(w.run("move.py", env={"MAIL_HOLD": "ToDelete-2026-12"}), "REFUSE: MAIL_HOLD is \"ToDelete-2026-12\"", f"['{HOLD}']")
    w.ok("move.py")


def test_work_dir_belongs_to_one_account():
    """A finished job's work dir reused for a second iCloud account whose folder of the same name holds
    the owner's mail: refused, never \"the job's own holding folder\"."""
    w = World()
    w.load()
    w.state["accounts"][OTHER] = {"type": "iCloud", "trash": ["Deleted Messages"], "junk": ["Junk"]}
    w.save()
    for i in range(2):
        w.add("INBOX", f"Deals {i}")
    w.to_holding()
    w.add(HOLD, "Owner kept letter in B", sender="person@example.org", acct=OTHER)
    w.add("INBOX", "Deals B", acct=OTHER)
    b = {"MAIL_ACCT": OTHER}
    w.ok("build.py", env=b)  # reads Mail's files only; replaces the snapshot, never the ledger
    for script, args in (("shards.py", ["judge", "--fresh"]), ("to_manifest.py", []), ("move.py", []), ("move.py", ["--execute"]),
                         ("move.py", ["--restore", "1", "--execute"]), ("checks.py", ["holding"]), ("shards.py", ["audit"]),
                         ("restore_keeps.py", ["--execute"]), ("unsub.py", [])):
        refused(w.run(script, *args, env=b), f"REFUSE: MAIL_ACCT is {OTHER}", f"belong to ['{ACCT}']", "new work dir")
    assert len(w.calls("move")) == 1
    assert w.subjects(HOLD, OTHER) == ["Owner kept letter in B"] and w.subjects("INBOX", OTHER) == ["Deals B"]
    # the ways forward: a new work dir for B (whose holding folder must then be new to it), or MAIL_ACCT back to A
    fresh = {**b, "MAIL_CLEANUP_DIR": str(w.root / "work-b")}
    w.ok("build.py", env=fresh)
    refused(w.run("move.py", env=fresh), f"REFUSE: the holding folder \"{HOLD}\" already exists", "holds 1 message(s)")
    w.ok("move.py", env={**fresh, "MAIL_HOLD": "ToDelete-2026-11-2"})
    w.ok("build.py")
    w.ok("checks.py", "holding")


if __name__ == "__main__":
    main(globals())
