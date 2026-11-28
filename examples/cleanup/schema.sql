-- Ledger tables, kept in $MAIL_CLEANUP_DIR/ledger.db (config.db() creates them and attaches the file).
-- The snapshot tables msg / fts / meta live in mail.db, which build.py replaces on every run.

CREATE TABLE IF NOT EXISTS manifest (          -- frozen list of messages approved to leave INBOX
  batch TEXT, rid INTEGER, account TEXT, mailbox_id INTEGER, mailbox TEXT, remote_id INTEGER,
  msgid_hdr TEXT, real_sender TEXT, sender_addr TEXT, sender_name TEXT, subject TEXT,
  date_sent INTEGER, date_received INTEGER, size INTEGER, why TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS manifest_key ON manifest(mailbox_id, remote_id);
CREATE UNIQUE INDEX IF NOT EXISTS manifest_rid ON manifest(rid);   -- remote_id can be NULL for unsynced mail

CREATE TABLE IF NOT EXISTS moved (             -- one row per move / restore attempt
  rid INTEGER, mailbox_id INTEGER, remote_id INTEGER, msgid_hdr TEXT, account TEXT,
  src_mailbox TEXT, dest_mailbox TEXT, action TEXT, result TEXT, at_utc TEXT);

CREATE TABLE IF NOT EXISTS pool (rid INTEGER PRIMARY KEY, shard INT, att TEXT);            -- INBOX mail given to judges
CREATE TABLE IF NOT EXISTS audit (hid INTEGER PRIMARY KEY, rid INT, shard INT, att TEXT);  -- holding mail given to judges
CREATE TABLE IF NOT EXISTS audit_restore (hid INTEGER PRIMARY KEY, reason TEXT, result TEXT, at_utc TEXT);
CREATE TABLE IF NOT EXISTS stage_snapshot (stage TEXT PRIMARY KEY, snapshot TEXT);         -- which mail.db the shards came from
