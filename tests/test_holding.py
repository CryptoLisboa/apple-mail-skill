"""checks.py holding and restore_keeps.py: strangers, look-alikes, flags, audit keeps, FAILED keeps."""
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake import HOLD, World, has, main  # noqa: E402

LINE = 'holding folder "%s": %d messages; strangers (not in the manifest) %d; flagged %d; audit keeps still here %d'


def held(n=3):
    w = World()
    for i in range(n):
        w.add("INBOX", f"Deals {i}", mid=f"<deal{i}@example.com>")
    w.add("INBOX", "Invoice 7", sender="billing@shop.example.com")
    w.to_holding()
    return w


def test_clean_holding_passes():
    w = held()
    r = w.ok("checks.py", "holding")
    has(r.out, LINE % (HOLD, 3, 0, 0, 0))


def test_stranger_dropped_into_holding():
    w = held()
    w.add(HOLD, "Owner's letter", sender="person@example.org")
    r = w.run("checks.py", "holding")
    assert r.code == 1, r
    has(r.out, LINE % (HOLD, 4, 1, 0, 0), "STRANGER", "person@example.org", "move it back to INBOX")


def test_message_id_only_look_alike_is_a_stranger():
    w = held()
    # same Message-ID as a moved junk message, but another sender and subject: never judged
    w.add(HOLD, "Your statement", sender="bank@example.net", mid="<deal0@example.com>")
    r = w.run("checks.py", "holding")
    assert r.code == 1, r
    has(r.out, "strangers (not in the manifest) 1", "bank@example.net")


def test_two_copies_one_manifest_row():
    w = held()
    # a second copy with the identical key: one manifest row accounts for one message only
    con = w.con()
    m = con.execute("""SELECT m.date_received FROM messages m JOIN subjects s ON s.ROWID = m.subject
                       WHERE s.subject = 'Deals 1'""").fetchone()[0]
    con.close()
    w.add(HOLD, "Deals 1", mid="<deal1@example.com>", received=m)
    r = w.run("checks.py", "holding")
    assert r.code == 1, r
    has(r.out, "strangers (not in the manifest) 1")


def test_flagged_in_holding_fails():
    w = held()
    w.flag(w.ids(HOLD)[0])
    r = w.run("checks.py", "holding")
    assert r.code == 1, r
    has(r.out, LINE % (HOLD, 3, 0, 1, 0), "flagged message is the owner's")


def test_audit_keep_left_in_holding_then_restored():
    w = held(4)
    w.audit(junk=lambda r: True, rescue=lambda r: r["subject"] == "Deals 2")
    r = w.run("checks.py", "holding")
    assert r.code == 1, r
    has(r.out, LINE % (HOLD, 4, 0, 0, 1), "KEEP", "audit keep: rescue", "restore_keeps.py")
    before, moves = w.dump(), len(w.calls("move"))
    r = w.ok("restore_keeps.py")
    has(r.out, "junk 3 keep 1 todo 1 verified 1 failed identity check 0")
    assert w.dump() == before and len(w.calls("move")) == moves, "restore_keeps dry-run changed something"
    r = w.ok("restore_keeps.py", "--execute")
    has(r.out, "chunk 1: sent 1 restored 1")
    assert "Deals 2" in w.subjects("INBOX") and "Deals 2" not in w.subjects(HOLD)
    has(w.ok("checks.py", "holding").out, LINE % (HOLD, 3, 0, 0, 0))
    # rerun: nothing left to do
    has(w.ok("restore_keeps.py", "--execute").out, "todo 0")


def test_failed_identity_keep_blocks_holding_check():
    w = held(3)
    w.audit(junk=lambda r: True, rescue=lambda r: r["subject"] == "Deals 1")
    hid = [i for i in w.ids(HOLD)][1]
    w.override_listing(hid, subject="Not the audited message")
    r = w.ok("restore_keeps.py", "--execute")
    has(r.out, "failed identity check 1")
    assert w.ledger("SELECT result FROM audit_restore WHERE hid = ?", hid) == [("FAILED identity check",)]
    assert hid in w.ids(HOLD), "a keep that failed the identity check was moved"
    r = w.run("checks.py", "holding")
    assert r.code == 1, r
    has(r.out, "audit keeps still here 1", f"({hid},")
    # a fresh audit that now calls it junk does not clear the FAILED row: it must be resolved by hand
    w.audit(junk=lambda r: True)
    r = w.run("checks.py", "holding")
    assert r.code == 1, r
    has(r.out, "restore_keeps: FAILED identity check", "restore_keeps.py will not move them", "back to INBOX by hand in Mail")
    assert "rerun restore_keeps.py" not in r.out, "advice that cannot clear this keep"
    # the way forward the message names: move it back to INBOX by hand, then the check passes
    w.move_by_hand(hid, "INBOX")
    w.ok("checks.py", "holding")


def test_error_restore_row_blocks_holding_check():
    w = held(3)
    w.audit(junk=lambda r: r["subject"] != "Deals 0")
    w.hook(on="move", n=2, error=True)  # move 1 was move.py's; this is restore_keeps' first chunk
    r = w.run("restore_keeps.py", "--execute")
    assert r.code != 0
    has(r.text, "STOP: the move call failed")
    r = w.run("checks.py", "holding")
    assert r.code == 1
    has(r.out, "audit keeps still here 1")
    # a fresh audit that now calls it junk does not clear the ERROR row (this checks the restore log on its own)
    w.audit(junk=lambda r: True)
    r = w.run("checks.py", "holding")
    assert r.code == 1, r
    has(r.out, "audit keeps still here 1", "restore_keeps: ERROR", "restore_keeps.py will not move them",
        "back to INBOX by hand in Mail")
    assert "rerun restore_keeps.py" not in r.out, "advice that cannot clear this keep: a rerun moves nothing"
    # a rerun indeed moves nothing and the check fails the same way
    moves = len(w.calls("move"))
    has(w.ok("restore_keeps.py", "--execute").out, "keep 0 todo 0")
    assert len(w.calls("move")) == moves
    assert w.run("checks.py", "holding").code == 1
    # the way forward the message names: move it back to INBOX by hand, then the check passes
    hid = [h for h in w.ids(HOLD) if w.ledger("SELECT result FROM audit_restore WHERE hid = ?", h)]
    assert len(hid) == 1, hid
    w.move_by_hand(hid[0], "INBOX")
    has(w.ok("checks.py", "holding").out, "audit keeps still here 0")


def test_restore_row_and_plain_keep_get_both_advices():
    """A keep restore_keeps.py can still move and one it cannot: each gets its own way forward."""
    w = held(3)
    w.audit(junk=lambda r: r["subject"] != "Deals 0")
    w.hook(on="move", n=2, error=True)
    assert w.run("restore_keeps.py", "--execute").code != 0
    w.audit(junk=lambda r: r["subject"] != "Deals 2")  # Deals 0 now junk (ERROR row), Deals 2 a plain keep
    r = w.run("checks.py", "holding")
    assert r.code == 1, r
    has(r.out, "audit keeps still here 2", "audit keep: ", "restore_keeps: ERROR", "rerun restore_keeps.py",
        "1 keep(s) marked \"restore_keeps: ...\"", "restore_keeps.py will not move them")


def test_incomplete_audit_counts_as_keep():
    w = held(3)
    w.ok("build.py")
    w.ok("shards.py", "audit", "--fresh")  # judged by nobody yet
    r = w.run("checks.py", "holding")
    assert r.code == 1, r
    has(r.out, "audit keeps still here 3", "no complete judge files", "step 9c")
    r = w.run("restore_keeps.py")
    assert r.code != 0
    has(r.text, "REFUSE: audit shards without both judge files")


def test_keep_moved_out_and_back_in_is_still_found():
    w = held(3)
    w.audit(junk=lambda r: True, rescue=lambda r: r["subject"] == "Deals 0")
    hid = w.ids(HOLD)[0]
    back = w.move_by_hand(w.move_by_hand(hid, "INBOX"), HOLD)  # new id in holding, same message
    r = w.run("checks.py", "holding")
    assert r.code == 1, r
    has(r.out, "audit keep (same message, new id)", f"({back},", "restore_keeps.py does not move them", "by hand in Mail",
        "shards.py audit --fresh")
    assert "Keeps must go back to INBOX: rerun restore_keeps.py" not in r.out, "advice that cannot clear this keep"
    # restore_keeps.py indeed cannot move it
    has(w.ok("restore_keeps.py", "--execute").out, "verified 0", "already out of holding 1")
    assert back in w.ids(HOLD)
    # the second way forward named: rebuild, a fresh audit, judge, restore_keeps.py
    w.audit(junk=lambda r: True, rescue=lambda r: r["subject"] == "Deals 0")
    has(w.ok("restore_keeps.py", "--execute").out, "chunk 1: sent 1 restored 1")
    assert "Deals 0" in w.subjects("INBOX") and "Deals 0" not in w.subjects(HOLD)
    w.ok("checks.py", "holding")


def test_keep_moved_out_and_back_in_by_hand():
    """The first way forward for a new-id keep: move it back by hand; then the check passes."""
    w = held(3)
    w.audit(junk=lambda r: True, rescue=lambda r: r["subject"] == "Deals 0")
    back = w.move_by_hand(w.move_by_hand(w.ids(HOLD)[0], "INBOX"), HOLD)
    assert w.run("checks.py", "holding").code == 1
    w.move_by_hand(back, "INBOX")
    w.ok("checks.py", "holding")



def test_rehearsal_advice_names_the_source_folder():
    """In a rehearsal the mail came from MAIL_TEST_SOURCE: the way back is that folder, never INBOX."""
    w = World()
    for i in range(2):
        w.add("Bulk", f"Deals {i}")
    w.add("Bulk", "Club assembly notice", sender="club@example.org")
    env = {"MAIL_TEST_SOURCE": "Bulk"}
    w.never_touch()
    w.ok("build.py", env=env)
    w.ok("shards.py", "judge", env=env)
    w.judge("judge", lambda r: r["subject"].startswith("Deals"))
    w.ok("to_manifest.py", "--commit", env=env)
    w.hook(on="move", n=1, neighbour=True)
    w.run("move.py", "--execute", env=env)
    w.flag(w.ids(HOLD)[0])
    r = w.run("checks.py", "holding", env=env)
    assert r.code == 1, r
    has(r.out, "STRANGER", "club@example.org", 'move it back to the rehearsal\'s source folder "Bulk" (MAIL_TEST_SOURCE)',
        'A flagged message is the owner\'s: move it back to the rehearsal\'s source folder "Bulk"')
    assert "back to INBOX" not in r.out, r.out


def test_rehearsal_keeps_go_back_to_the_source_only():
    """restore_keeps.py puts keeps into the folder the move log took them from: never INBOX, another
    folder, or a mistyped name it would create."""
    w = World()
    for i in range(3):
        w.add("Bulk", f"Deals {i}")
    w.add("Newsletters", "Owner filed newsletter")
    env = {"MAIL_TEST_SOURCE": "Bulk"}
    w.never_touch()
    w.ok("build.py", env=env)
    w.ok("shards.py", "judge", env=env)
    w.judge("judge", lambda r: True)
    w.ok("to_manifest.py", "--commit", env=env)
    w.ok("move.py", "--execute", env=env)
    w.ok("build.py", env=env)
    w.ok("shards.py", "audit", "--fresh", env=env)
    w.judge("audit", lambda r: False)  # every held message is a keep
    for other in (None, "Newsletters", "Bulkk"):
        for args in ((), ("--execute",)):
            r = w.run("restore_keeps.py", *args, env={"MAIL_TEST_SOURCE": other})
            assert r.code not in (0, None), f"{other} {args}: {r!r}"
            has(r.text, "REFUSE: the source folder is", "moved its mail out of ['Bulk']", 'Set MAIL_TEST_SOURCE="Bulk"')
    assert len(w.calls("move")) == 1, "a refused restore sent a move"
    assert not w.box_exists("Bulkk") and w.subjects("INBOX") == [] and w.subjects("Newsletters") == ["Owner filed newsletter"]
    # the source folder deleted by the owner: refused, not re-created
    w.drop_box("Bulk")
    r = w.run("restore_keeps.py", "--execute", env=env)
    assert r.code not in (0, None), r
    has(r.text, "REFUSE: the source folder \"Bulk\" no longer exists")
    assert not w.box_exists("Bulk") and len(w.calls("move")) == 1
    w.mbox("Bulk")
    has(w.ok("restore_keeps.py", "--execute", env=env).out, "chunk 1: sent 3 restored 3")
    assert w.subjects("Bulk") == ["Deals 0", "Deals 1", "Deals 2"] and w.subjects(HOLD) == []


if __name__ == "__main__":
    main(globals())
