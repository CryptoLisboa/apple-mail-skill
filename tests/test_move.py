"""move.py: start check, per-chunk re-verify, stop on a neighbour, failed move call, --restore undo."""
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake import HOLD, OTHER, World, has, main  # noqa: E402


def test_pipeline_moves_only_judged_junk():
    w = World()
    junk = [w.add("INBOX", f"Deals of week {i}") for i in range(4)]
    w.add("INBOX", "Invoice 2026-001", sender="billing@shop.example.com")
    rescued = w.add("INBOX", "Deal on your contract renewal")
    w.add("INBOX", "Deals from another account", acct=OTHER)
    r = w.to_holding(rescue=lambda row: "contract" in row["subject"])
    has(r.out, "verified 4", "chunk 1: sent 4 moved 4", "checks.py holding")
    assert w.subjects(HOLD) == sorted(f"Deals of week {i}" for i in range(4)), w.subjects(HOLD)
    assert sorted(w.subjects("INBOX")) == ["Deal on your contract renewal", "Invoice 2026-001"]
    assert w.ids("INBOX", OTHER), "the other account was touched"
    assert rescued in w.ids("INBOX")
    assert all(j not in w.ids("INBOX") for j in junk)
    assert w.ledger("SELECT COUNT(*) FROM moved WHERE result = 'MOVED'") == [(4,)]
    w.ok("checks.py", "holding")
    # a second run has nothing left to move
    has(w.ok("move.py", "--execute").out, "manifest rows to move: 0")


def test_start_check_skips_changed_messages():
    w = World()
    ids = [w.add("INBOX", f"Deals {i}") for i in range(6)]
    w.never_touch()
    w.ok("build.py")
    w.ok("shards.py", "judge")
    w.judge("judge", lambda r: True)
    w.ok("to_manifest.py", "--commit")
    w.flag(ids[0])                                         # owner flags it after judging
    w.override_listing(ids[1], subject="Something else")  # Mail shows another message under that id
    w.override_listing(ids[2], mid="other@example.com")
    w.move_by_hand(ids[3], "Archive")                     # owner files it away
    before = w.dump()
    r = w.ok("move.py")
    has(r.out, "verified 2", "'flagged': 1", "'subject mismatch': 1", "'message-id mismatch': 1", "'live index changed")
    assert w.dump() == before and not w.calls("move"), "dry-run changed something"
    r = w.ok("move.py", "--execute")
    has(r.out, "sent 2 moved 2")
    assert sorted(w.subjects(HOLD)) == ["Deals 4", "Deals 5"]


def test_per_chunk_reverify():
    w = World()
    ids = [w.add("INBOX", f"Deals {i:03d}") for i in range(304)]
    # right after chunk 1 (300 messages) is re-read (the 2nd id listing of the source), the owner flags
    # one message of chunk 2 and files another away
    w.hook(on="ids", n=2, flag=[ids[301]], relocate=[ids[302]], to="Archive")
    r = w.to_holding(junk=lambda row: True)
    has(r.out, "chunk 1: sent 300 moved 300", "chunk 2: 2 skipped", "chunk 2: sent 2 moved 2")
    assert len(w.ids(HOLD)) == 302
    assert ids[301] in w.ids("INBOX"), "a message flagged mid-run was moved"
    assert w.ledger("SELECT COUNT(*) FROM moved WHERE result LIKE 'SKIPPED%'") == [(2,)]


def test_stop_when_a_chunk_moves_a_neighbour():
    w = World()
    for i in range(3):
        w.add("INBOX", f"Deals {i}")
    w.add("INBOX", "A personal note", sender="friend@example.org")
    w.hook(on="move", n=1, neighbour=True)
    w.never_touch()
    w.ok("build.py")
    w.ok("shards.py", "judge")
    w.judge("judge", lambda r: r["subject"].startswith("Deals"))
    w.ok("to_manifest.py", "--commit")
    r = w.run("move.py", "--execute")
    assert r.code != 0, r
    has(r.text, "STOP:", "lost ids that were not sent")
    assert "A personal note" in w.subjects(HOLD)
    c = w.run("checks.py", "holding")
    assert c.code == 1, c
    has(c.out, "strangers (not in the manifest) 1", "STRANGER", "friend@example.org")


def test_stop_when_the_owner_files_mail_during_a_chunk():
    w = World()
    ids = [w.add("INBOX", f"Deals {i}") for i in range(3)]
    other = w.add("INBOX", "Owner's own mail")
    w.hook(on="move", n=1, relocate=[other], to="Archive")
    w.never_touch()
    w.ok("build.py")
    w.ok("shards.py", "judge")
    w.judge("judge", lambda r: r["subject"].startswith("Deals"))
    w.ok("to_manifest.py", "--commit")
    r = w.run("move.py", "--execute")
    assert r.code != 0
    has(r.text, "STOP:", "lost ids that were not sent")
    assert len(w.ids(HOLD)) == 3 and w.subjects("Archive") == ["Owner's own mail"]


def test_failed_move_call_stops_and_logs():
    w = World()
    for i in range(3):
        w.add("INBOX", f"Deals {i}")
    w.hook(on="move", n=1, error=True)
    w.never_touch()
    w.ok("build.py")
    w.ok("shards.py", "judge")
    w.judge("judge", lambda r: True)
    w.ok("to_manifest.py", "--commit")
    r = w.run("move.py", "--execute")
    assert r.code != 0
    has(r.text, "STOP: the move call failed")
    assert w.ledger("SELECT COUNT(*) FROM moved WHERE result LIKE 'ERROR%'") == [(3,)]
    assert len(w.ids("INBOX")) == 3
    # rerun after "reopening Mail": the ledger lets it pick up the same rows
    has(w.ok("move.py", "--execute").out, "sent 3 moved 3")


def test_restore_undo():
    w = World()
    for i in range(3):
        w.add("INBOX", f"Deals {i}")
    w.to_holding()
    rids = [r[0] for r in w.ledger("SELECT rid FROM manifest ORDER BY rid")]
    arg = ",".join(map(str, rids[:2]))
    before, moves = w.dump(), len(w.calls("move"))
    r = w.ok("move.py", "--restore", arg)
    has(r.out, "asked 2, in ledger as moved 2, identified 2")
    assert w.dump() == before and len(w.calls("move")) == moves, "dry-run changed something"
    r = w.ok("move.py", "--restore", arg, "--execute")
    assert sorted(w.subjects("INBOX")) == ["Deals 0", "Deals 1"]
    assert w.subjects(HOLD) == ["Deals 2"]
    # also after a rebuild of mail.db: the manifest rids still name them
    w.ok("build.py")
    w.ok("move.py", "--restore", str(rids[2]), "--execute")
    assert w.subjects(HOLD) == [] and len(w.ids("INBOX")) == 3
    # restored rows are no longer "moved": asking again finds nothing to do
    has(w.ok("move.py", "--restore", arg).out, "in ledger as moved 0")
    r = w.run("move.py", "--restore", "x,y")
    assert r.code != 0
    has(r.text, "--restore takes manifest rids")


def rehearsal():
    """Steps 1-6 on the folder Bulk (MAIL_TEST_SOURCE), with an owner folder Newsletters next to it."""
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
    has(w.ok("move.py", "--execute", env=env).out, "sent 3 moved 3")
    rids = ",".join(str(r[0]) for r in w.ledger("SELECT rid FROM manifest ORDER BY rid"))
    return w, env, rids


def test_restore_only_into_the_recorded_source():
    """The undo of a rehearsal goes back to Bulk, never to INBOX or another folder the shell names."""
    w, env, rids = rehearsal()
    for other, says in ((None, 'Set MAIL_TEST_SOURCE="Bulk"'), ("Newsletters", 'Set MAIL_TEST_SOURCE="Bulk"'),
                        ("Bulkk", 'Set MAIL_TEST_SOURCE="Bulk"')):
        for args in (("--restore", rids), ("--restore", rids, "--execute"), ("--execute",), ()):
            r = w.run("move.py", *args, env={"MAIL_TEST_SOURCE": other})
            assert r.code not in (0, None), f"{other} {args}: {r!r}"
            has(r.text, "REFUSE: the source folder is", "moved its mail out of ['Bulk']", says)
        # every other script that opens the ledger agrees, so no advice names the wrong folder either
        r = w.run("checks.py", "holding", env={"MAIL_TEST_SOURCE": other})
        assert r.code not in (0, None) and "moved its mail out of ['Bulk']" in r.text, r
    assert len(w.calls("move")) == 1, "a refused restore sent a move"
    assert w.subjects("INBOX") == [] and w.subjects("Newsletters") == ["Owner filed newsletter"]
    assert not w.box_exists("Bulkk"), "a mistyped source folder was created"
    assert w.subjects(HOLD) == ["Deals 0", "Deals 1", "Deals 2"]
    # the way forward the refusal names
    w.ok("move.py", "--restore", rids, "--execute", env=env)
    assert w.subjects("Bulk") == ["Deals 0", "Deals 1", "Deals 2"] and w.subjects(HOLD) == []
    assert w.ledger("SELECT DISTINCT dest_mailbox FROM moved WHERE action = 'restore'") == [("Bulk",)]


def test_rehearsal_source_set_on_a_real_job_work_dir_is_refused():
    w = World()
    for i in range(2):
        w.add("INBOX", f"Deals {i}")
    w.to_holding()
    rid = str(w.ledger("SELECT rid FROM manifest ORDER BY rid")[0][0])
    r = w.run("move.py", "--restore", rid, "--execute", env={"MAIL_TEST_SOURCE": "Bulk"})
    assert r.code not in (0, None), r
    has(r.text, "moved its mail out of ['INBOX']", "Unset MAIL_TEST_SOURCE")
    assert w.subjects("Bulk") == [] and len(w.ids(HOLD)) == 2


def test_restore_never_creates_the_source_folder():
    w, env, rids = rehearsal()
    # the owner deleted the (now empty) source folder: refused before anything is sent
    w.drop_box("Bulk")
    r = w.run("move.py", "--restore", rids, "--execute", env=env)
    assert r.code not in (0, None), r
    has(r.text, "REFUSE: the source folder \"Bulk\" no longer exists", "nothing here creates a folder")
    assert not w.box_exists("Bulk") and len(w.calls("move")) == 1
    # ... and if it goes between that check and the move call, Mail's move fails instead of making it
    w.mbox("Bulk")
    w.hook(on="ids", n=w.load()["counts"]["ids"] + 1, drop_box="Bulk")  # right after the holding folder is read
    r = w.run("move.py", "--restore", rids, "--execute", env=env)
    assert r.code not in (0, None), r
    has(r.text, "STOP: the move call failed")
    assert not w.box_exists("Bulk"), "the restore's move created the folder"
    assert w.subjects(HOLD) == ["Deals 0", "Deals 1", "Deals 2"]
    assert w.ledger("SELECT COUNT(*) FROM moved WHERE action = 'restore' AND result = 'MOVED'") == [(0,)]


def test_restore_skip_names_the_way_forward():
    w = World()
    for _ in range(2):
        w.add("INBOX", "Deals of the day", mid="")  # no Message-ID, same subject: cannot be told apart
    w.to_holding()
    rids = ",".join(str(r[0]) for r in w.ledger("SELECT rid FROM manifest ORDER BY rid"))
    r = w.ok("move.py", "--restore", rids)
    has(r.out, "SKIP: 2 matches in holding, not moved", "several have its subject",
        f"in \"{HOLD}\" in Mail and move it to \"INBOX\" by hand", "identified 0")


def test_restore_puts_back_identical_copies():
    # Seen on real mail (2026-11-28 rehearsal): 33 pairs of copies with one Message-ID and subject; each copy is its own row.
    w = World()
    for _ in range(2):
        w.add("INBOX", "Deals digest", mid="<same@example.com>")
    w.add("INBOX", "Deals other")
    w.to_holding()
    rids = [r[0] for r in w.ledger("SELECT rid FROM manifest ORDER BY rid")]
    has(w.ok("move.py", "--restore", str(rids[0])).out, "identified 1")  # one row asked: one copy, never both
    w.ok("move.py", "--restore", ",".join(map(str, rids)), "--execute")
    assert w.subjects(HOLD) == [] and sorted(w.subjects("INBOX")) == ["Deals digest", "Deals digest", "Deals other"]
    # restored rows are no longer counted as moved
    has(w.ok("move.py", "--restore", str(rids[0])).out, "in ledger as moved 0")


if __name__ == "__main__":
    main(globals())
