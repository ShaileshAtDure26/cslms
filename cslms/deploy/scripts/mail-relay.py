#!/usr/bin/env python3
"""CSLMS e-mail relay (Phase 9.5) — standard library only.

Turns e-mails into signed POSTs to /api/v1/integrations/mail/inbound.

  # 1) MTA pipe (e.g. Postfix alias: support: "|/opt/cslms/mail-relay.py --stdin")
  CSLMS_URL=https://cslms.example.com CSLMS_INBOUND_MAIL_SECRET=... mail-relay.py --stdin < message.eml

  # 2) Poll a mailbox over IMAPS (e.g. a Microsoft 365 / Google Workspace support mailbox)
  CSLMS_URL=... CSLMS_INBOUND_MAIL_SECRET=... IMAP_HOST=outlook.office365.com IMAP_USER=support@acme.com \
  IMAP_PASSWORD=... mail-relay.py --imap --interval 60

DKIM/SPF: the verdict is read from the ``Authentication-Results`` header added by YOUR receiving mail
server (first such header only). Only use this relay behind a server that adds that header and strips
any copies sent from outside; otherwise CSLMS (by default) rejects the message as unauthenticated.
Processed IMAP messages are flagged \\Seen; CSLMS de-duplicates on Message-ID, so re-runs are safe.
"""

from __future__ import annotations

import argparse
import base64
import email
import email.policy
import hashlib
import hmac
import imaplib
import json
import os
import sys
import time
import urllib.request


def to_payload(raw: bytes) -> dict:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    auth = str(msg.get("Authentication-Results", "")).lower()
    body = msg.get_body(preferencelist=("plain",))
    text = body.get_content() if body is not None else ""
    attachments = []
    for part in msg.iter_attachments():
        data = part.get_payload(decode=True) or b""
        if data and len(attachments) < 10:
            attachments.append({"filename": part.get_filename() or "attachment",
                                "content_b64": base64.b64encode(data).decode()})
    return {"message_id": str(msg.get("Message-ID", "")).strip() or hashlib.sha256(raw).hexdigest(),
            "from": str(msg.get("From", "")), "to": str(msg.get("Delivered-To") or msg.get("To", "")),
            "subject": str(msg.get("Subject", "")), "text": text,
            "dkim": "pass" if "dkim=pass" in auth else "none", "spf": "pass" if "spf=pass" in auth else "none",
            "attachments": attachments}


def post(payload: dict) -> dict:
    url = os.environ["CSLMS_URL"].rstrip("/") + "/api/v1/integrations/mail/inbound"
    secret = os.environ["CSLMS_INBOUND_MAIL_SECRET"].encode()
    body = json.dumps(payload).encode()
    ts = int(time.time())
    sig = hmac.new(secret, f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "X-CSLMS-Signature": f"t={ts},v1={sig}", "User-Agent": "cslms-mail-relay/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"{}")


def poll_imap(interval: int) -> None:
    while True:
        with imaplib.IMAP4_SSL(os.environ["IMAP_HOST"], int(os.environ.get("IMAP_PORT", "993"))) as m:
            m.login(os.environ["IMAP_USER"], os.environ["IMAP_PASSWORD"])
            m.select(os.environ.get("IMAP_FOLDER", "INBOX"))
            _, ids = m.search(None, "UNSEEN")
            for num in ids[0].split():
                _, data = m.fetch(num, "(BODY.PEEK[])")
                result = post(to_payload(data[0][1]))
                print(json.dumps({"imap_id": num.decode(), **result}), flush=True)
                m.store(num, "+FLAGS", "\\Seen")
        if interval <= 0:
            return
        time.sleep(interval)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--stdin", action="store_true", help="read one RFC 822 message from stdin")
    mode.add_argument("--imap", action="store_true", help="poll an IMAPS mailbox for unseen messages")
    ap.add_argument("--interval", type=int, default=60, help="IMAP poll interval in seconds (0 = once)")
    a = ap.parse_args()
    if a.stdin:
        print(json.dumps(post(to_payload(sys.stdin.buffer.read()))))
    else:
        poll_imap(a.interval)


if __name__ == "__main__":
    main()
