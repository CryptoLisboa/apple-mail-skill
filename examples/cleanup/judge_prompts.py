#!/usr/bin/env python3
"""The two judge prompts as plain text, for when the Workflow tool is not available.
They are read out of judge-workflow.js, so there is one source for the wording.

  python3 -I judge_prompts.py judge|audit [--today YYYY-MM-DD] [--stale-before YYYY-MM-DD] [--owner-notes "text"]

Writes prompt_judge_NNN.txt and prompt_rescue_NNN.txt for every shard into the stage's folder
($MAIL_CLEANUP_DIR/judge or .../audit) and prints the paths. Give each file, as is, to one
subagent: first the judge prompt of a shard (a mid-tier model), then, when its output file exists,
the rescue prompt (the strongest model). They write out/shard_NNN.csv and ver/shard_NNN.csv, the
files verdicts.py reads. Changes no mail.
"""
import argparse
import datetime
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # siblings; -I drops the script dir
sys.dont_write_bytecode = True

import config


def template(js, name):
    m = re.search(r"const " + re.escape(name) + r" = (?:id => )?`(.*?)`\n", js, re.S)
    if not m:
        sys.exit(f"judge-workflow.js: cannot find the template {name}")
    return m.group(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["judge", "audit"])
    ap.add_argument("--today", default=datetime.date.today().isoformat())
    ap.add_argument("--stale-before")
    ap.add_argument("--owner-notes", default="")
    a = ap.parse_args()
    stale = a.stale_before or (datetime.date.fromisoformat(a.today) - datetime.timedelta(days=30)).isoformat()
    js = (config.HERE / "judge-workflow.js").read_text(encoding="utf-8")
    fates = re.search(r"const fate = stage === 'audit'\s*\? '(.*?)'\s*: '(.*?)'\n", js, re.S)
    if not fates:
        sys.exit("judge-workflow.js: cannot find the fate lines")
    d = config.WORK / a.stage
    shards = sorted((d / "in").glob("shard_*.tsv"))
    if not shards:
        sys.exit(f"no shards in {d}/in: run shards.py {a.stage} first")
    rules = template(js, "RULES")
    rules = rules.replace("${ownerNotes ? 'Owner notes: ' + ownerNotes : ''}", ("Owner notes: " + a.owner_notes) if a.owner_notes else "")
    fill = {"fate": fates.group(1 if a.stage == "audit" else 2), "today": a.today, "staleBefore": stale, "dir": str(d)}
    for s in shards:
        sid = s.stem.split("_")[1]
        for kind in ("judge", "rescue"):
            text = template(js, kind + "Prompt").replace("${RULES}", rules)
            for k, v in {**fill, "id": sid}.items():
                text = text.replace("${" + k + "}", v)
            if "${" in text:
                sys.exit(f"judge-workflow.js has a placeholder this script does not know: {text[text.index('${'):][:40]}")
            out = d / f"prompt_{kind}_{sid}.txt"
            out.write_text(text + "\n", encoding="utf-8")
            out.chmod(0o600)
            print(out)


if __name__ == "__main__":
    main()
