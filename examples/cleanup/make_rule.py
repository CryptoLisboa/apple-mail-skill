#!/usr/bin/env python3
"""Create a Mail rule that files mail FROM a list of senders into a folder of MAIL_ACCT. Never deletes.
The AppleScript below is the one that created a 131-sender rule on 2026-11-23 (run inline then;
this wrapper is new, and it now checks that the folder exists before it makes the rule). A new rule
starts disabled; this enables it. The match is "From contains <address>", so info@x.com also
catches newsinfo@x.com: check the list for such pairs.
The rule has no "Account" condition (in an "any condition" rule one would match all of that
account's mail), and a Mail rule without one acts on new mail of every account in Mail on that
Mac: it would file another account's mail from these senders into this account's folder. So
--execute refuses while Mail has any account besides MAIL_ACCT (enabled or not).
Dry-run unless --execute. The folder must exist and must not be INBOX, a holding folder
(MAIL_HOLD, any folder the work dir's move log moved junk into, any ToDelete-YYYY-MM), Trash,
Junk / Spam, Sent, Drafts or Archive. --execute needs Mail running and runs on an iCloud account only.
To change a rule later: make a new one and disable the old one (deleting a rule condition by
AppleScript crashed Mail and left the rule disabled).

  python3 -I make_rule.py "Rule name" senders.txt [Folder] [--execute]     # Folder default: Bulk
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # siblings; -I drops the script dir
sys.dont_write_bytecode = True

import config
import mailas

SCRIPT = r'''
on run argv
    tell application "Mail"
        set acct to account id (item 1 of argv)
        if not (exists mailbox (item 3 of argv) of acct) then error "no folder named " & (item 3 of argv) & " in this account; nothing created"
        set r to make new rule at end of rules with properties {name:(item 2 of argv), all conditions must be met:false, should move message:true, stop evaluating rules:true}
        set move message of r to mailbox (item 3 of argv) of acct
        repeat with i from 4 to (count of argv)
            make new rule condition at end of rule conditions of r with properties {rule type:from header, qualifier:does contain value, expression:(item i of argv)}
        end repeat
        set enabled of r to true
        return "conditions " & (count of rule conditions of r) & ", enabled " & (enabled of r) & ", folder " & (name of (move message of r))
    end tell
end run
'''

if __name__ == "__main__":
    argv = [x for x in sys.argv[1:] if x != "--execute"]
    if len(argv) < 2:
        sys.exit(__doc__)
    addrs = [l.strip().lower() for l in open(argv[1]) if l.strip()]
    # local part, "@", a domain with a dot: "@", "@example.com" or "example.com" would make "From contains" catch far more
    plain = re.compile(r"[^@\s\"\\]+@[^@\s\"\\.]+(\.[^@\s\"\\.]+)+")
    bad = [a for a in addrs if not plain.fullmatch(a)]
    if not addrs or bad:
        sys.exit(f"senders file: one plain address per line (name@domain.tld); not one: {bad[:5]}")
    over = [(a, b) for a in addrs for b in addrs if a != b and a in b]
    folder = argv[2] if len(argv) > 2 else "Bulk"
    fix = "Name another folder as the third argument (default: Bulk)."
    if not config.NAME.fullmatch(folder) or config.key(folder) == "inbox":
        sys.exit(f"REFUSE: the rule's folder is \"{folder}\": it must be a top-level folder of 3-40 letters, digits, spaces, _ or -, "
                 f"and not INBOX. {fix}")
    # The holding folder by MAIL_HOLD, by every folder the move log moved junk into (MAIL_HOLD's default
    # changes with the month), and by the default's form ToDelete-YYYY-MM of any month.
    held = [config.HOLD, *config.holding_folders()]
    if config.key(folder) in {config.key(h) for h in held} or re.fullmatch(r"todelete-\d{4}-\d{2}(\b.*)?", config.key(folder)):
        sys.exit(f"REFUSE: the rule's folder is \"{folder}\", a holding folder (MAIL_HOLD, the move log's, or a ToDelete-YYYY-MM "
                 f"name): its mail is due to be erased, and mail a rule files there was never judged. {fix}")
    config.refuse_folder(folder, "the rule's folder", fix)
    print(f"rule {argv[0]!r}: {len(addrs)} senders -> folder {folder!r}; substring overlaps inside the list: {over[:5]}")
    if "--execute" in sys.argv:
        config.trash()
        config.refuse_folder(folder, "the rule's folder", fix)  # again, now against the names Mail gives this account's Trash and Junk
        config.require_icloud("make_rule.py --execute")
        acct = config.acct()
        try:
            others = [a for a in mailas.account_ids() if a.lower() != acct.lower()]
        except Exception as e:  # noqa: BLE001
            sys.exit(f"cannot ask Mail which accounts it has ({str(e)[:200]}). Start Mail and rerun; nothing was created.")
        if others:
            sys.exit(f"REFUSE: Mail has {len(others)} account(s) besides MAIL_ACCT. The rule has no account condition, so Mail would "
                     "apply it to their new mail too and file their mail from these senders into this account's folder. "
                     "make_rule.py creates a rule only when MAIL_ACCT is the only account in Mail (Mail > Settings > Accounts). "
                     "With more accounts, leave the rule out (nothing else in the cleanup needs it), or tell the owner and let them "
                     "make it by hand in Mail, knowing it acts on every account.")
        print(mailas.osa(SCRIPT, [acct, argv[0], folder, *addrs], timeout=900))
    else:
        print("dry-run: no rule created")
