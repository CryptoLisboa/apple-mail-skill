#!/usr/bin/env python3
"""First unsubscribe pass: open each sender's unsubscribe link (GET, then RFC 8058 one-click
POST where advertised) and record what the page says. Network: every sender's server sees the request. Never logs in, never fills a form.
Reads unsubscribe.csv, writes unsub-results.csv and unsub-pages/<n>.html. Usage: python3 -I unsub_run.py [--execute]"""
import collections, csv, re, ssl, urllib.request, urllib.parse
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # siblings; -I drops the script dir
sys.dont_write_bytecode = True
import config
HERE = config.WORK
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
OK = re.compile(r"(unsubscribed|you('| ha)ve been (removed|unsubscribed)|successfully (removed|unsubscribed|updated)|no longer receive|"
                r"won.t (receive|send)|sorry to see you go|subscri[cç][aã]o (foi )?(cancelada|removida)|foi removido|removido com sucesso|"
                r"cancelad[ao] com sucesso|deixar[aá] de receber|darte de baja|te has dado de baja|d[eé]sinscrit|d[eé]sabonn[eé]|"
                r"preferences (have been )?(saved|updated)|you are now unsubscribed|has been removed from)", re.I)
ACT = re.compile(r"(<form|<button|type=[\"']submit|confirm|are you sure|click (here|below) to unsubscribe|log ?in|sign ?in|captcha)", re.I)

def fetch(url, data=None):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, "Accept": "text/html,*/*"})
    if data is not None:
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    with urllib.request.urlopen(req, timeout=25, context=ssl.create_default_context()) as r:
        return r.status, r.geturl(), r.read(400_000).decode("utf-8", "replace")

def one(args):
    i, row = args
    url = row["unsubscribe_url"]
    res = dict(n=i, sender=row["sender"], last_12_months=row["last_12_months"], url=url, outcome="", detail="", final_url="")
    try:
        st, final, html = fetch(url)
        text = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        res["final_url"] = final[:300]
        (HERE / "unsub-pages" / f"{i}.html").write_text(html)
        if OK.search(text) and not re.search(r"(click|confirm|are you sure|to unsubscribe,? )", text[:3000], re.I):
            res["outcome"], res["detail"] = "done", "page confirms: " + OK.search(text).group(0)[:40]
        elif row["one_click"] == "True":
            st2, _f, html2 = fetch(url, data=b"List-Unsubscribe=One-Click")
            t2 = re.sub(r"<[^>]+>", " ", html2)
            # HTTP 200 alone proves nothing (GitHub's link only mutes one thread): done needs confirmation text
            res["outcome"] = "done" if st2 < 300 and OK.search(t2) else ("doubtful" if st2 < 300 else "needs_action")
            res["detail"] = f"one-click POST status {st2}" + ("" if OK.search(t2) else ", no confirmation text")
        elif OK.search(text):
            res["outcome"], res["detail"] = "check", "success words but also a confirm prompt"
        elif ACT.search(html):
            res["outcome"], res["detail"] = "needs_action", "page has a form or button"
        else:
            res["outcome"], res["detail"] = "unclear", f"status {st}, no recognisable text"
    except Exception as e:
        res["outcome"], res["detail"] = "error", f"{type(e).__name__}: {e}"[:120]
    return res

if not (HERE / "unsubscribe.csv").exists():
    sys.exit("no unsubscribe.csv in the work dir: run unsub.py first")
rows = [r for r in csv.DictReader(open(HERE / "unsubscribe.csv")) if r["unsubscribe_url"].lower().startswith("https://") and int(r["last_12_months"]) >= 3]
skipped = [r for r in csv.DictReader(open(HERE / "unsubscribe.csv")) if not (r["unsubscribe_url"].lower().startswith("https://") and int(r["last_12_months"]) >= 3)]
print(f"{len(rows)} unsubscribe links to open, {len(skipped)} skipped (not https or fewer than 3 mails in 12 months)")
if "--execute" not in sys.argv:
    print("dry-run: no request sent. Add --execute to open the links (each sender's server sees it).")
    sys.exit(0)
if not rows:
    sys.exit(0)
config.subdir('unsub-pages')
with ThreadPoolExecutor(8) as ex:
    out = list(ex.map(one, enumerate(rows, 1)))
with open(HERE / "unsub-results.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
print("tried", len(out), "| not tried (no https link or <3 mails/yr)", len(skipped))
print(collections.Counter(r["outcome"] for r in out))
