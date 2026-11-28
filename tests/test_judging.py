"""verdicts.py (malformed rows, empty / cut-off rescue), to_manifest.py, shards.py exclusions and what
goes to the judges, judge_prompts.py against judge-workflow.js."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake import CLEANUP, World, has, main  # noqa: E402


def load_verdicts(tmp, out_text, ver_text, ids=(1, 2, 3)):
    """verdicts.load on one shard, in a child process with the sandbox environment."""
    w = tmp
    (w.work / "judge" / "out").mkdir(parents=True, exist_ok=True)
    (w.work / "judge" / "ver").mkdir(parents=True, exist_ok=True)
    for p, t in ((w.work / "judge" / "out" / "shard_000.csv", out_text), (w.work / "judge" / "ver" / "shard_000.csv", ver_text)):
        if t is None:
            p.unlink(missing_ok=True)
        else:
            p.write_text(t)
    code = ("import json, sqlite3, sys; sys.path.insert(0, %r); import verdicts\n"
            "c = sqlite3.connect(':memory:'); c.execute('CREATE TABLE pool (rid, shard, att)')\n"
            "c.executemany('INSERT INTO pool VALUES (?, 0, \"\")', [(i,) for i in %r])\n"
            "j, k, u = verdicts.load(c, 'judge'); print(json.dumps([sorted(j), {str(a): b for a, b in k.items()}, u]))") % (
        str(CLEANUP), list(ids))
    p = subprocess.run([sys.executable, "-I", "-B", "-c", code], capture_output=True, text=True, env=w.env)
    assert p.returncode == 0, p.stderr
    junk, keep, unjudged = json.loads(p.stdout)
    return set(junk), {int(a): b for a, b in keep.items()}, unjudged


def test_verdicts_reader():
    w = World()
    head = "id,verdict,cat\n"
    good = head + "1,junk,promo\n2,junk,promo\n3,keep,invoice\n"
    done = "id,reason\n#done rows_read=3\n"
    j, k, u = load_verdicts(w, good, done)
    assert j == {1, 2} and set(k) == {3} and u == [], (j, k, u)
    # rescued
    j, k, u = load_verdicts(w, good, "id,reason\n2,looks like a receipt\n#done rows_read=3\n")
    assert j == {1} and k[2].startswith("rescue:")
    # malformed first-judge rows: sender in the id column, one row short, duplicate row
    bad = head + "news@x.com,junk,promo\n2,junk,promo\n2,junk,promo\n"
    j, k, u = load_verdicts(w, bad, done)
    assert j == set() and k[1] == "no usable verdict" and k[2] == "duplicate verdict rows", k
    # verdict must be exactly "junk"
    j, k, u = load_verdicts(w, head + "1,Junk?,x\n2,junk,x\n3,junk,x\n", done)
    assert j == {2, 3}
    # empty rescue file, cut-off rescue (no #done), wrong count, unreadable line, missing files, wrong headers
    for ver in ("", "id,reason\n", "id,reason\n2,receipt\n", "id,reason\n#done rows_read=2\n",
                "id,reason\nnews@x.com,receipt\n#done rows_read=3\n", None, "reason,id\n#done rows_read=3\n"):
        j, k, u = load_verdicts(w, good, ver)
        assert j == set() and u == [0] and set(k) == {1, 2, 3}, (ver, j, k, u)
        assert all(v == "shard not fully judged" for v in k.values())
    for out in (None, "", "id,cat,verdict\n1,promo,junk\n"):
        j, k, u = load_verdicts(w, out, done)
        assert j == set() and u == [0], (out, j, u)


def test_to_manifest_and_stale_snapshot():
    w = World()
    for i in range(3):
        w.add("INBOX", f"Deals {i}")
    w.add("INBOX", "Receipt 42")
    w.never_touch()
    w.ok("build.py")
    w.ok("shards.py", "judge")
    w.judge("judge", lambda r: r["subject"].startswith("Deals"), rescue=lambda r: r["subject"] == "Deals 2")
    before = w.dump()
    r = w.ok("to_manifest.py")
    has(r.out, "junk 2; kept 2", "shards not fully judged: none")
    assert w.dump() == before, "to_manifest.py without --commit changed something"
    r = w.ok("to_manifest.py", "--commit")
    assert sorted(x[0] for x in w.ledger("SELECT subject FROM manifest")) == ["Deals 0", "Deals 1"]
    w.ok("to_manifest.py", "--commit")  # idempotent
    assert w.ledger("SELECT COUNT(*) FROM manifest") == [(2,)]
    # after a rebuild the shard ids may name other messages: refused until cut and judged again
    w.ok("build.py")
    r = w.run("to_manifest.py")
    assert r.code != 0
    has(r.text, "REFUSE: mail.db was rebuilt", "Cut the shards and judge again")
    r = w.run("shards.py", "judge")
    assert r.code != 0
    has(r.text, "Rerun with --fresh")
    w.ok("shards.py", "judge", "--fresh")
    w.judge("judge", lambda r: True)
    has(w.ok("to_manifest.py").out, "junk 4")
    # the manifest survived the rebuild (ledger.db is never replaced)
    assert w.ledger("SELECT COUNT(*) FROM manifest") == [(2,)]


def test_shards_exclusions_and_judge_input():
    w = World()
    w.add("INBOX", "Deals 1", sender="promo@shop.example.com", name="Shop", body="Big sale today " + "x" * 400,
          attachments=["banner.png"])
    w.add("INBOX", "Family news", sender="aunt@family.example.net")
    w.add("INBOX", "From a domain", sender="anyone@friends.example.org")
    w.add("INBOX", "Hi", sender="placeholder@gmail.com")
    w.add("INBOX", "Newsletter", sender="news@mail.brand.example.com")
    w.add("INBOX", "Flagged one", flagged=1)
    w.add("INBOX", "Replied one", flags=4)
    w.add("INBOX", "Forwarded one", flags=256)
    sent = w.add("Sent Messages", "My mail to a shop", sender="me@example.com")
    w.add("INBOX", "Reply from shop", sender="contact@shop2.example.com")
    con = w.con()
    a = con.execute("INSERT INTO addresses(address) VALUES ('contact@shop2.example.com')").lastrowid
    con.execute("INSERT INTO recipients(message, address) VALUES (?, ?)", (sent, a))
    con.commit()
    con.close()
    thread = w.add("INBOX", "Re: our thread", sender="other@shop3.example.com")
    con = w.con()
    con.execute("UPDATE messages SET conversation_id = ? WHERE ROWID = ?", (thread, sent))
    con.commit()
    con.close()
    r = w.run("shards.py", "judge")
    assert r.code != 0
    has(r.text, "run build.py first")
    w.ok("build.py")
    r = w.run("shards.py", "judge")
    assert r.code != 0
    has(r.text, "never-touch.txt first")
    w.never_touch("# family", "aunt@family.example.net", "@friends.example.org")
    r = w.ok("shards.py", "judge")
    has(r.out, "'never-touch': 2", "'personal domain': 1", "'owner wrote to sender': 1", "'owner wrote in thread': 1",
        "'replied/forwarded/flagged': 3", "judge: 2 rows in 1 shards")
    rows = w.shard_rows("judge")[0]
    assert sorted(x["subject"] for x in rows) == ["Deals 1", "Newsletter"], rows
    d = [x for x in rows if x["subject"] == "Deals 1"][0]
    # exactly what a judge sees: id, sender address, name, date, subject, ~220 body chars, attachment names
    assert list(d) == ["id", "sender", "name", "date", "subject", "body_start", "attachment_names"]
    assert d["sender"] == "promo@shop.example.com" and d["name"] == "Shop" and d["attachment_names"] == "banner.png"
    assert d["body_start"].startswith("Big sale today") and len(d["body_start"]) == 220
    assert len(d["date"]) == 10


def node_prompts(w, stage, today, stale, notes, n):
    harness = w.root / "wf.mjs"
    harness.write_text(r"""
import fs from 'fs'
const [wf, dir, stage, today, staleBefore, ownerNotes, n] = process.argv.slice(2)
const src = fs.readFileSync(wf, 'utf8').replace(/^export const meta/m, 'const meta')
const AsyncFunction = (async function () {}).constructor
const prompts = {}
const agent = async (prompt, opts) => { prompts[opts.label] = prompt; return opts.phase === 'Judge' ? { rows: 1, junk: 0, keep: 1 } : { rows_read: 1, keep_listed: 1 } }
const pipeline = async (items, a, b) => Promise.all(items.map(async id => b(await a(id), id)))
const log = () => {}
const run = new AsyncFunction('args', 'agent', 'pipeline', 'log', src)
const out = await run({ dir, shards: Number(n), today, staleBefore, stage, ownerNotes }, agent, pipeline, log)
process.stdout.write(JSON.stringify({ prompts, out }))
""")
    p = subprocess.run(["node", str(harness), str(CLEANUP / "judge-workflow.js"), str(w.work / stage), stage, today, stale, notes,
                        str(n)], capture_output=True, text=True, env={"PATH": os.environ.get("PATH", ""), "HOME": w.env["HOME"]},
                       timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_judge_prompts_equal_the_workflow_template():
    w = World()
    for i in range(3):
        w.add("INBOX", f"Deals {i}")
    w.never_touch()
    w.ok("build.py")
    w.ok("shards.py", "judge")
    for notes in ("", "keep anything from the rowing club"):
        args = ["judge", "--today", "2026-11-28"] + (["--owner-notes", notes] if notes else [])
        r = w.ok("judge_prompts.py", *args)
        files = sorted(Path(x) for x in r.out.split())
        assert [f.name for f in files] == ["prompt_judge_000.txt", "prompt_rescue_000.txt"]
        texts = {f.name: f.read_text() for f in files}
        for t in texts.values():
            assert "${" not in t and "2026-10-29" in t and str(w.work / "judge") in t
            assert ("Owner notes: " + notes in t) if notes else "Owner notes" not in t
            assert "renumbering" not in t
        if not shutil.which("node"):
            print("  SKIP node comparison: node not installed")
            continue
        got = node_prompts(w, "judge", "2026-11-28", "2026-10-29", notes, 1)
        assert got["out"]["shards_done"] == 1
        assert texts["prompt_judge_000.txt"] == got["prompts"]["judge:000"] + "\n"
        assert texts["prompt_rescue_000.txt"] == got["prompts"]["rescue:000"] + "\n"
    r = w.run("judge_prompts.py", "audit")
    assert r.code != 0
    has(r.text, "run shards.py audit first")


if __name__ == "__main__":
    main(globals())
