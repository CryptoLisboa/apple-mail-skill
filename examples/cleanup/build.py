#!/usr/bin/env python3
"""Build a frozen, searchable snapshot of the local Apple Mail store.

Reads (never writes) ~/Library/Mail/V*/MailData/Envelope Index and the .emlx
files, and writes $MAIL_CLEANUP_DIR/mail.db (about 6 minutes and 550 MB for 53k messages):

  meta      snapshot time, cutoff, source, counts
  msg       one row per message: stable key (mailbox_id, remote_id), sender,
            decoded real sender (Hide-My-Email relays), subject, dates, size,
            flags, Mail category, local file kind, extracted body length
  fts       FTS5 full-text index over subject + extracted body text

Usage: python3 -I build.py [--limit N]
"""
import email
import email.policy
import os
import re
import sqlite3
import sys
import time
import uuid
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # siblings; -I drops the script dir
sys.dont_write_bytecode = True
import config

OUT = config.DB
MAX_BODY = 200_000


def mail_version_dir():
    return config.mail_version_dir()  # exits with a message when Mail has no local store


class Stripper(HTMLParser):
    SKIP = {"script", "style", "head", "title"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in ("br", "p", "div", "tr", "li", "td", "h1", "h2", "h3"):
            self.out.append(" ")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(html):
    s = Stripper()
    try:
        s.feed(html)
    except Exception:
        return re.sub(r"<[^>]+>", " ", html)
    return "".join(s.out)


def read_emlx(path):
    with open(path, "rb") as f:
        first = f.readline()
        try:
            n = int(first.strip())
        except ValueError:
            return first + f.read()
        return f.read(n)


def extract_text(raw):
    """Return (text, source) where source is plain|html|plain+html|none."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    plain, html = [], []
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        if (part.get_content_disposition() or "") == "attachment":
            continue
        try:
            content = part.get_content()
        except Exception:
            try:
                content = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
            except Exception:
                continue
        if not isinstance(content, str):
            continue
        (plain if ctype == "text/plain" else html).append(content)
    text_plain = "\n".join(plain).strip()
    text_html = html_to_text("\n".join(html)).strip() if html else ""
    # Many marketing mails ship a stub text/plain; keep whichever is richer, plus the other.
    if text_plain and text_html:
        text, src = text_plain + "\n" + text_html, "plain+html"
    elif text_plain:
        text, src = text_plain, "plain"
    elif text_html:
        text, src = text_html, "html"
    else:
        return "", "none"
    text = re.sub(r"[ \t ​‌͏﻿]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text)
    return text[:MAX_BODY], src


RELAY = re.compile(r"^(?P<local>.+)_at_(?P<dom>.+?)(?:_(?=[a-z]*\d)[0-9a-z]{6,16}){1,2}@(icloud\.com|privaterelay\.appleid\.com)$", re.I)


def real_sender(addr):
    """Decode Hide-My-Email relay: local_at_domain_tld_hash@icloud.com -> local@domain.tld"""
    m = RELAY.match(addr or "")
    if not m:
        return (addr or "").lower()
    return (m.group("local") + "@" + m.group("dom").replace("_", ".")).lower()


def main():
    limit = None
    if "--limit" in sys.argv:
        limit = int(sys.argv[sys.argv.index("--limit") + 1])

    vdir = mail_version_dir()
    src_path = vdir / "MailData" / "Envelope Index"
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    src.execute("BEGIN")

    t0 = time.time()
    print(f"source: {src_path}", flush=True)

    # Map ROWID -> local file
    files = {}
    for root, _dirs, names in os.walk(vdir):
        if not root.endswith("Messages"):
            continue
        for name in names:
            if name.endswith(".partial.emlx"):
                rid, kind = name[: -len(".partial.emlx")], "partial"
            elif name.endswith(".emlx"):
                rid, kind = name[: -len(".emlx")], "full"
            else:
                continue
            if rid.isdigit():
                rid = int(rid)
                if rid not in files or kind == "full":
                    files[rid] = (os.path.join(root, name), kind)
    print(f"emlx files mapped: {len(files)} ({time.time()-t0:.0f}s)", flush=True)

    tmp = OUT.with_suffix(".db.tmp")
    if tmp.exists():
        tmp.unlink()
    out = sqlite3.connect(tmp)
    out.executescript(
        """
        PRAGMA journal_mode=MEMORY; PRAGMA synchronous=OFF;
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE msg (
          rid INTEGER PRIMARY KEY,         -- Mail ROWID at snapshot time (NOT stable across index rebuilds)
          account TEXT, mailbox_id INTEGER, mailbox TEXT, remote_id INTEGER,  -- stable key: (mailbox, remote_id)
          msgid_hdr TEXT,
          sender_addr TEXT, sender_name TEXT, real_sender TEXT, real_domain TEXT,
          subject TEXT, subject_prefix TEXT, summary TEXT,
          date_received INTEGER, date_sent INTEGER, size INTEGER,
          read INTEGER, flagged INTEGER, flags INTEGER, replied INTEGER, forwarded INTEGER,
          conv INTEGER, viewed INTEGER, category INTEGER, natt INTEGER,
          emlx_kind TEXT, emlx_bytes INTEGER, body_src TEXT, body_chars INTEGER, parse_error TEXT
        );
        CREATE VIRTUAL TABLE fts USING fts5(subject, body, tokenize='unicode61 remove_diacritics 2');
        """
    )

    q = """
      SELECT m.ROWID, mb.ROWID, mb.url, m.remote_id, g.message_id_header,
             a.address, a.comment, s.subject, m.subject_prefix, su.summary,
             m.date_received, m.date_sent, m.size, m.read, m.flagged, m.flags,
             m.conversation_id, m.date_last_viewed, g.model_category,
             (SELECT COUNT(*) FROM attachments t WHERE t.message = m.ROWID)
      FROM messages m
      JOIN mailboxes mb ON mb.ROWID = m.mailbox
      LEFT JOIN addresses a ON a.ROWID = m.sender
      LEFT JOIN subjects s ON s.ROWID = m.subject
      LEFT JOIN summaries su ON su.ROWID = m.summary
      LEFT JOIN message_global_data g ON g.ROWID = m.global_message_id
      WHERE m.deleted = 0
      ORDER BY m.ROWID
    """
    if limit:
        q += f" LIMIT {int(limit)}"

    n = 0
    stats = {"full": 0, "partial": 0, "none": 0, "err": 0, "empty_body": 0}
    from urllib.parse import unquote

    for row in src.execute(q):
        (rid, mbid, url, remote_id, msgid, addr, name, subj, prefix, summ,
         drecv, dsent, size, read, flagged, flags, conv, viewed, cat, natt) = row
        m = re.match(r"^\w+://([^/]+)/(.*)$", url)
        account, mailbox = (m.group(1), unquote(m.group(2))) if m else ("?", url)
        rs = real_sender(addr)
        rdom = rs.split("@")[-1] if "@" in rs else ""

        kind, nbytes, text, bsrc, err = "none", 0, "", "none", None
        if rid in files:
            path, kind = files[rid]
            try:
                raw = read_emlx(path)
                nbytes = len(raw)
                text, bsrc = extract_text(raw)
            except Exception as e:  # keep going; record it
                err = f"{type(e).__name__}: {e}"[:200]
                stats["err"] += 1
        stats[kind] += 1
        if not text:
            stats["empty_body"] += 1

        full_subject = ((prefix or "") + (subj or "")).strip()
        out.execute(
            "INSERT INTO msg VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (rid, account, mbid, mailbox, remote_id, msgid, (addr or "").lower(), name, rs, rdom,
             full_subject, prefix, summ, drecv, dsent, size, read, flagged, flags,
             1 if flags & 4 else 0, 1 if flags & 256 else 0, conv,
             1 if (viewed or 0) > 0 else 0, cat, natt, kind, nbytes, bsrc, len(text), err),
        )
        out.execute("INSERT INTO fts(rowid, subject, body) VALUES (?,?,?)", (rid, full_subject, text))
        n += 1
        if n % 5000 == 0:
            out.commit()
            print(f"  {n} messages ({time.time()-t0:.0f}s)", flush=True)

    cutoff = out.execute("SELECT MAX(date_received) FROM msg").fetchone()[0]
    meta = {
        "snapshot_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "snapshot_id": uuid.uuid4().hex,  # unique per build: two builds in one second are still two snapshots
        "cutoff_date_received": str(cutoff),
        "cutoff_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(cutoff or 0)),
        "source": str(src_path),
        "messages": str(n),
        **{f"emlx_{k}": str(v) for k, v in stats.items()},
    }
    out.executemany("INSERT INTO meta VALUES (?,?)", meta.items())
    out.executescript(
        """
        CREATE UNIQUE INDEX msg_key ON msg(mailbox_id, remote_id);
        CREATE INDEX msg_real ON msg(real_sender);
        CREATE INDEX msg_addr ON msg(sender_addr);
        CREATE INDEX msg_conv ON msg(conv);
        """
    )
    out.commit()
    out.close()
    src.close()
    os.replace(tmp, OUT)
    os.chmod(OUT, 0o600)
    for k, v in meta.items():
        print(f"{k}: {v}")
    print(f"done in {time.time()-t0:.0f}s -> {OUT}")


if __name__ == "__main__":
    main()
