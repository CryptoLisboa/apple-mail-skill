#!/usr/bin/env bash
#
# mail-draft.sh — Create a draft in Apple Mail's Drafts mailbox. NEVER sends.
#
# Usage:
#   mail-draft.sh --to <addr>[,<addr>...] --subject <text> (--body-file <path> | --body <text> | stdin)
#                 [--cc <addr>[,...]] [--bcc <addr>[,...]] [--from <sender address>]
#
# Notes:
#   - The draft is saved, not sent. A human sends it from Mail.app.
#   - Plain-text body only.
#   - --from must match an address of an account configured in Mail.app;
#     omitted = Mail's default account.
#   - All values reach AppleScript as argv, never interpolated into script text.
#   - First run triggers the macOS "control Mail" Automation prompt.
#
# Examples:
#   mail-draft.sh --to "ana@example.com" --subject "Friday" --body "See you at 10."
#   mail-draft.sh --to "a@x.com,b@y.com" --cc "c@z.com" --subject "Notes" --body-file notes.txt
#
set -euo pipefail

to="" cc="" bcc="" subject="" body="" body_file="" from="" have_body=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --to)        to="$2"; shift 2 ;;
        --cc)        cc="$2"; shift 2 ;;
        --bcc)       bcc="$2"; shift 2 ;;
        --subject)   subject="$2"; shift 2 ;;
        --body)      body="$2"; have_body=1; shift 2 ;;
        --body-file) body_file="$2"; shift 2 ;;
        --from)      from="$2"; shift 2 ;;
        help|--help|-h) sed -n '2,/^$/{ s/^# //; s/^#//; p; }' "$0"; exit 0 ;;
        *) echo "Unknown option: $1" >&2; exit 1 ;;
    esac
done

if [[ -n "$body_file" ]]; then
    [[ -f "$body_file" ]] || { echo "Error: body file not found: $body_file" >&2; exit 1; }
    body=$(cat "$body_file")
elif [[ $have_body -eq 0 ]]; then
    if [[ -t 0 ]]; then
        echo "Error: no body (use --body, --body-file or pipe stdin)" >&2; exit 1
    fi
    body=$(cat)
fi

[[ -n "$to" ]] || { echo "Error: --to is required" >&2; exit 1; }
[[ -n "$subject" ]] || { echo "Error: --subject is required" >&2; exit 1; }
if [[ "$subject" == *$'\n'* || "$subject" == *$'\r'* ]]; then
    echo "Error: subject must be a single line" >&2; exit 1
fi

# Comma list -> newline list, each entry validated as a bare address
normalize_addrs() {
    local label="$1" list="$2" out="" addr
    local IFS=','
    for addr in $list; do
        addr="${addr#"${addr%%[![:space:]]*}"}"
        addr="${addr%"${addr##*[![:space:]]}"}"
        [[ -z "$addr" ]] && continue
        if [[ ! "$addr" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]]; then
            echo "Error: invalid $label address: '$addr'" >&2; exit 1
        fi
        out+="$addr"$'\n'
    done
    printf '%s' "$out"
}

to_n=$(normalize_addrs "--to" "$to")
cc_n=$(normalize_addrs "--cc" "$cc")
bcc_n=$(normalize_addrs "--bcc" "$bcc")
[[ -n "$to_n" ]] || { echo "Error: --to has no valid address" >&2; exit 1; }
if [[ -n "$from" ]]; then
    from=$(normalize_addrs "--from" "$from")
    [[ $(printf '%s\n' "$from" | wc -l) -eq 1 ]] || { echo "Error: --from takes one address" >&2; exit 1; }
fi

osascript - "$subject" "$body" "$to_n" "$cc_n" "$bcc_n" "$from" <<'APPLESCRIPT'
on splitLines(t)
    if t is "" then return {}
    set AppleScript's text item delimiters to linefeed
    set parts to text items of t
    set AppleScript's text item delimiters to ""
    return parts
end splitLines

on run argv
    set theSubject to item 1 of argv
    set theBody to item 2 of argv
    set toList to my splitLines(item 3 of argv)
    set ccList to my splitLines(item 4 of argv)
    set bccList to my splitLines(item 5 of argv)
    set theSender to item 6 of argv

    tell application "Mail"
        if theSender is not "" then
            set known to false
            repeat with acct in accounts
                if (email addresses of acct) contains theSender then set known to true
            end repeat
            if not known then error "--from address is not configured in Mail: " & theSender
        end if

        set msg to make new outgoing message with properties {subject:theSubject, content:theBody, visible:false}
        tell msg
            repeat with a in toList
                if (a as text) is not "" then make new to recipient at end of to recipients with properties {address:(a as text)}
            end repeat
            repeat with a in ccList
                if (a as text) is not "" then make new cc recipient at end of cc recipients with properties {address:(a as text)}
            end repeat
            repeat with a in bccList
                if (a as text) is not "" then make new bcc recipient at end of bcc recipients with properties {address:(a as text)}
            end repeat
            if theSender is not "" then set sender to theSender
        end tell
        save msg
    end tell
    return "Draft saved (not sent): " & theSubject
end run
APPLESCRIPT
