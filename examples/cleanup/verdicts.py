"""One reading of judge output, shared by to_manifest.py, restore_keeps.py and checks.py.

A message is JUNK only when ALL hold:
  - its shard's first-judge file starts with the header "id,verdict,cat" and has exactly ONE row for
    the message, and that row's verdict is exactly "junk"
  - its shard's rescue file starts with "id,reason" and ENDS with the line "#done rows_read=N" where
    N is the number of messages in the shard (an empty, cut-off or crashed rescue is not a rescue),
    and EVERY line in between is "<id of this shard>,<reason>" (one unreadable line voids the file)
  - the rescue file does not list the message
Everything else is KEEP: rescued, first-judge keep, duplicate or missing row, or a shard whose
files are missing or incomplete.
"""
import config


def _lines(path):
    if not path.exists():
        return None
    return [l.strip() for l in path.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]


def first_judge(path, ids):
    """-> {id: [rows]} or None when the file is missing or has the wrong header."""
    ls = _lines(path)
    if not ls or ls[0].replace(" ", "").lower() != "id,verdict,cat":
        return None
    out = {}
    for l in ls[1:]:
        p = [x.strip() for x in l.split(",")]
        if p[0].isdigit() and int(p[0]) in ids:
            out.setdefault(int(p[0]), []).append(p[1:] or [""])
    return out


def rescue(path, ids):
    """-> {id: reason} or None unless the file is complete for this shard."""
    ls = _lines(path)
    if not ls or ls[0].replace(" ", "").lower() != "id,reason" or ls[-1] != f"#done rows_read={len(ids)}":
        return None
    out = {}
    for l in ls[1:-1]:
        h, sep, r = l.partition(",")
        h = h.strip()
        if not sep or not h.isdigit() or int(h) not in ids:
            return None      # a rescue line we cannot read may be a keep we would lose: shard unjudged
        out[int(h)] = r.strip()
    return out


def load(con, stage):
    """-> (junk: set of ids, keep: {id: reason}, unjudged: [shard numbers without two complete files])"""
    table, col = ("pool", "rid") if stage == "judge" else ("audit", "hid")
    shards = {}
    for i, sh in con.execute(f"SELECT {col}, shard FROM {table}"):
        shards.setdefault(sh, set()).add(i)
    junk, keep, unjudged = set(), {}, []
    for sh, ids in sorted(shards.items()):
        v = first_judge(config.WORK / stage / "out" / f"shard_{sh:03d}.csv", ids)
        r = rescue(config.WORK / stage / "ver" / f"shard_{sh:03d}.csv", ids)
        if v is None or r is None:
            unjudged.append(sh)
            keep.update({i: "shard not fully judged" for i in ids})
            continue
        for i in ids:
            rows = v.get(i, [])
            if i in r:
                keep[i] = "rescue: " + r[i][:120]
            elif len(rows) == 1 and rows[0][0] == "junk":
                junk.add(i)
            elif len(rows) == 1:
                keep[i] = "first judge: " + rows[0][-1]
            else:
                keep[i] = "no usable verdict" if not rows else "duplicate verdict rows"
    return junk, keep, unjudged
