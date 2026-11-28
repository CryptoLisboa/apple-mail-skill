"""Every dry-run changes nothing: not Mail's index, not the ledger, not the snapshot, no rule, no move
call, no unsubscribe request. And the read-only steps never write Mail's index."""
import csv
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake import HOLD, World, main  # noqa: E402


def test_every_dry_run_changes_nothing():
    w = World()
    for i in range(4):
        w.add("INBOX", f"Deals {i}")
    w.add("INBOX", "Invoice 9")
    w.to_holding()
    w.audit(junk=lambda r: True, rescue=lambda r: r["subject"] == "Deals 3")
    w.ok("unsub.py")
    assert (w.work / "unsubscribe.csv").exists()
    with open(w.work / "unsubscribe.csv", "a", newline="") as f:
        csv.writer(f).writerow(["news@shop.example.com", "Shop", 9, 9, "https://unsub.example.com/u?x=1", "", "True"])
    senders = w.root / "senders.txt"
    senders.write_text("news@shop.example.com\n")
    rid = w.ledger("SELECT rid FROM manifest ORDER BY rid")[0][0]
    before, calls = w.dump(), len(w.calls())
    dry = [("move.py",), ("move.py", "--restore", str(rid)), ("restore_keeps.py",), ("make_rule.py", "Junk", str(senders)),
           ("make_rule.py", "Junk", str(senders), "Bulk"), ("unsub_run.py",), ("checks.py", "ids"), ("checks.py", "holding"),
           ("to_manifest.py",), ("judge_prompts.py", "audit")]
    for args in dry:
        r = w.run(*args)
        # checks.py holding fails on the audit keep; to_manifest.py refuses the snapshot rebuilt for the audit
        assert r.code == 0 or args[0] in ("checks.py", "to_manifest.py"), f"dry-run {args} failed: {r!r}"
        assert w.dump() == before, f"dry-run {args} changed mail, the ledger, the snapshot or the rules"
    kinds = {c["kind"] for c in w.calls()[calls:]}
    assert kinds <= {"list", "ids", "trash_names", "junk_names"}, f"a dry-run sent {kinds} to Mail"
    assert not (w.work / "unsub-results.csv").exists() and not (w.work / "unsub-pages").exists()
    # the read-only steps write their own files, never Mail's index
    index = before["index"]
    for args in (("build.py",), ("shards.py", "audit", "--fresh"), ("unsub.py",)):
        w.ok(*args)
        assert w.dump()["index"] == index, f"{args} wrote Mail's index"
    assert len(w.ids(HOLD)) == 4


def test_unsubscribe_links_to_local_addresses_are_refused():
    # The links come from mail headers anyone can write: none may reach this Mac or its network.
    w = World()
    w.add("INBOX", "Deals 0")
    w.ok("build.py")
    w.ok("unsub.py")
    with open(w.work / "unsubscribe.csv", newline="") as f:
        cols = csv.DictReader(f).fieldnames
    bad = ["https://127.0.0.1:9/u", "https://localhost:9/u", "https://192.168.1.1/u", "https://10.0.0.1/u",
           "https://169.254.169.254/latest", "https://[::1]:9/u"]
    with open(w.work / "unsubscribe.csv", "w", newline="") as f:
        cw = csv.DictWriter(f, fieldnames=cols)
        cw.writeheader()
        for i, u in enumerate(bad):
            cw.writerow({**{c: "" for c in cols}, "sender": f"s{i}@shop.example.com", "last_12_months": 9,
                         "unsubscribe_url": u, "one_click": "True"})
    w.ok("unsub_run.py", "--execute")
    with open(w.work / "unsub-results.csv", newline="") as f:
        out = list(csv.DictReader(f))
    assert len(out) == len(bad)
    for r in out:
        assert r["outcome"] == "error" and "non-public address" in r["detail"], r
    assert not list((w.work / "unsub-pages").glob("*.html")), "a page was fetched"


if __name__ == "__main__":
    main(globals())
