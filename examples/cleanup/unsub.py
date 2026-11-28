#!/usr/bin/env python3
"""Unsubscribe list: junk senders still mailing in the last 12 months, with the
List-Unsubscribe target of their latest message. Reads .emlx read-only.
Writes unsubscribe.csv and unsubscribe.md in $MAIL_CLEANUP_DIR.
A sender is listed only if it has mail in the holding folder AND no message of it was judged keep,
by the first judging (stage judge) or by the audit (stage audit), nor sits in a shard that was not
fully judged: a sender that also sends mail the owner keeps is left out and printed, for the owner
to decide by hand. Needs a build.py run made AFTER the move (it reads the holding folder from
mail.db) and before any erase by hand. Changes no mail and sends nothing.
Usage: python3 -I unsub.py"""
import csv, email, email.policy, os, re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # siblings; -I drops the script dir
sys.dont_write_bytecode = True
import config
import verdicts
HERE = config.WORK
db = config.db()


def kept_senders():
    """{sender: why} for every sender with a message judged keep in either stage (the sender column
    of the shard files, as the judges saw it). Shard files belong to the run that wrote the verdicts."""
    out = {}
    for stage in ("judge", "audit"):
        _junk, keep, _unjudged = verdicts.load(db, stage)
        if not keep:
            continue
        for f in sorted((HERE / stage / "in").glob("shard_*.tsv")):
            for line in f.read_text(encoding="utf-8", errors="replace").splitlines()[1:]:
                p = line.split("\t")
                if len(p) > 1 and p[0].isdigit() and int(p[0]) in keep:
                    out.setdefault(p[1].strip().lower(), f"{stage}: {keep[int(p[0])][:60]}")
    return out


cut = int(db.execute("SELECT value FROM meta WHERE key='cutoff_date_received'").fetchone()[0])
rows = db.execute("""
  SELECT real_sender, MAX(sender_name), COUNT(*) n, SUM(date_received >= ?) recent,
         MAX(date_received), (SELECT rid FROM msg x WHERE x.real_sender = m.real_sender AND x.account = m.account
                              AND x.mailbox = m.mailbox ORDER BY date_received DESC LIMIT 1)
  FROM msg m WHERE account = ? AND mailbox = ? GROUP BY 1 HAVING recent > 0 ORDER BY recent DESC, n DESC""",
  (cut - 365 * 86400, config.acct(), config.HOLD)).fetchall()
kept = kept_senders()
left_out = [(r[0], kept[(r[0] or "").lower()]) for r in rows if (r[0] or "").lower() in kept]
rows = [r for r in rows if (r[0] or "").lower() not in kept]
vdir = config.mail_version_dir()
want = {r[5] for r in rows}
files = {}
for root, _d, names in os.walk(vdir):
    if root.endswith("Messages"):
        for n in names:
            stem = n.split(".")[0]
            if n.endswith(".emlx") and stem.isdigit() and int(stem) in want:
                files.setdefault(int(stem), os.path.join(root, n))
WORDS = r"(unsubscribe|unsubscrib|opt[ -]?out|cancelar a? ?subscri|anular a? ?subscri|remover|darse de baja|cancelar suscrip|d[eé]sinscri|deixar de receber|manage (your )?(email )?preferences|email preferences|prefer[eê]ncias)"
A = re.compile(r'<a\b[^>]*?href=["\']([^"\']+)["\'][^>]*>(.{0,300}?)</a>', re.I | re.S)

def body_link(path):
    """Fallback: Mail strips List-Unsubscribe from stored files, so read the footer link."""
    try:
        with open(path, "rb") as f:
            n = int(f.readline().strip()); raw = f.read(n)
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                html = part.get_content()
                hits = [u for u, t in A.findall(html) if re.search(WORDS, re.sub(r"<[^>]+>", " ", t), re.I) and u.lower().startswith("http")]
                if hits: return hits[-1]
                hits = [u for u, t in A.findall(html) if re.search(r"unsub|optout|opt-out|preferences", u, re.I) and u.lower().startswith("http")]
                if hits: return hits[-1]
    except Exception:
        pass
    return ""

out = []
for rs, name, n, recent, last, rid in rows:
    http = mailto = ""; oneclick = False
    p = files.get(rid)
    if p:
        with open(p, "rb") as f:
            f.readline(); head = f.read(64000)
        m = re.search(rb"\r?\n\r?\n", head)
        h = email.message_from_bytes(head[: m.start()] if m else head, policy=email.policy.compat32)
        lu = re.sub(r"\s+", "", str(h.get("List-Unsubscribe") or ""))
        for t in re.findall(r"<([^>]+)>", lu):
            if t.lower().startswith("http") and not http: http = t
            if t.lower().startswith("mailto:") and not mailto: mailto = t
        oneclick = "one-click" in str(h.get("List-Unsubscribe-Post") or "").lower()
        if not http:
            http = body_link(p)
    out.append((rs, name or "", n, recent, http, mailto, oneclick))
with open(HERE / "unsubscribe.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["sender", "name", "total", "last_12_months", "unsubscribe_url", "unsubscribe_mailto", "one_click"]); w.writerows(out)
with open(HERE / "unsubscribe.md", "w") as f:
    f.write("# Unsubscribe list\n\nJunk senders still mailing in the last 12 months, busiest first.\n\n| # | Sender | Last 12 mo | Unsubscribe |\n|---|---|---|---|\n")
    for i, (rs, name, n, recent, http, mailto, oc) in enumerate(out[:150], 1):
        link = f"[link]({http})" if http else ("mail only" if mailto else "none in header, use footer link")
        f.write(f"| {i} | {name[:30].replace('|',' ')} `{rs}` | {recent} | {link} |\n")
os.chmod(HERE / "unsubscribe.csv", 0o600); os.chmod(HERE / "unsubscribe.md", 0o600)
tot = sum(r[3] for r in out)
print("senders active in last 12 months:", len(out), "| their mail in that year:", tot)
print("left out because some of their mail was judged keep (owner decides by hand):", len(left_out))
for s_, why in left_out[:12]: print("  LEFT OUT", s_, "|", why)
print("with http link:", sum(1 for r in out if r[4]), "one-click:", sum(1 for r in out if r[6]), "mailto only:", sum(1 for r in out if not r[4] and r[5]), "none:", sum(1 for r in out if not r[4] and not r[5]))
top = out[:100]; print("top 100 cover", sum(r[3] for r in top), "of", tot)
for r in out[:12]: print(r[0], r[3], "http" if r[4] else ("mailto" if r[5] else "none"), "1click" if r[6] else "")
