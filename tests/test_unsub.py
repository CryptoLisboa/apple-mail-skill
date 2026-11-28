"""unsub.py: the unsubscribe list holds only senders whose every judged message was junk."""
import csv
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake import World, has, main  # noqa: E402


def listed(w):
    with open(w.work / "unsubscribe.csv", newline="") as f:
        return sorted(r["sender"] for r in csv.DictReader(f))


def test_senders_with_a_keep_are_left_out():
    w = World()
    for i in range(3):
        w.add("INBOX", f"Deals {i}")
    for i in range(3):
        w.add("INBOX", f"Deals member notice {i}", sender="members@club.example.org")
    w.add("INBOX", "Deals digest", sender="digest@mixed.example.com")
    w.add("INBOX", "Account statement", sender="digest@mixed.example.com")  # judged keep, stays in INBOX
    w.to_holding()
    w.ok("build.py")  # unsub.py reads the holding folder from a snapshot made after the move
    w.ok("unsub.py")
    # after the first judging: the mixed sender is out, the club notices are still junk
    assert listed(w) == ["members@club.example.org", "news@shop.example.com"], listed(w)
    # steps 9a-9c: the audit rescues the club notices; step 10 runs on the 9a snapshot, before 9d
    w.audit(junk=lambda r: True, rescue=lambda r: "member" in r["subject"])
    r = w.ok("unsub.py")
    assert listed(w) == ["news@shop.example.com"], listed(w)
    has(r.out, "left out because some of their mail was judged keep (owner decides by hand): 2", "members@club.example.org",
        "digest@mixed.example.com")
    assert "members@club.example.org" not in (w.work / "unsubscribe.md").read_text()
    # an audit shard nobody judged yet: every sender in it counts as kept
    w.ok("shards.py", "audit", "--fresh")
    w.ok("unsub.py")
    assert listed(w) == [], listed(w)
    # unsub_run.py dry-run: says what it would open, sends nothing, writes nothing
    r = w.ok("unsub_run.py")
    has(r.out, "dry-run: no request sent")
    assert not (w.work / "unsub-pages").exists() and not (w.work / "unsub-results.csv").exists()


if __name__ == "__main__":
    main(globals())
