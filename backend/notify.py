"""Alert delivery over free channels (Phase 5): email (SMTP), signed webhooks, one Telegram channel.

Safety rules, each tested:
- Webhook targets must be https, no credentials in the URL, and resolve only to public internet addresses (stops a registered webhook from
  being aimed at internal services). The check runs again right before each send, and redirects are not followed.
- Public subscriptions are email only and must be confirmed by a link sent to that address (no one can subscribe someone else).
- Alerts are sent only after an official approves them (enforced by notify_api); a failure in one channel never blocks the others."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import smtplib
import socket
import time
from email.message import EmailMessage
from urllib.parse import urlparse

import requests
from sqlalchemy import delete, insert, select, update

import store
from models import alerts as A, subscriptions as S


class UnsafeTarget(ValueError):
    pass


def check_webhook_url(url: str) -> str:
    p = urlparse(url)
    if p.scheme != "https" or not p.hostname:
        raise UnsafeTarget("Webhook must be an https URL.")
    if p.username or p.password:
        raise UnsafeTarget("Webhook URL must not contain credentials.")
    if p.port not in (None, 443, 8443):
        raise UnsafeTarget("Webhook port must be 443 or 8443.")
    try:
        infos = socket.getaddrinfo(p.hostname, p.port or 443, proto=socket.IPPROTO_TCP)
    except OSError:
        raise UnsafeTarget("Webhook host does not resolve.")
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise UnsafeTarget("Webhook host resolves to a non-public address.")
    return url


def valid_email(addr: str) -> bool:
    return 3 <= len(addr) <= 254 and addr.count("@") == 1 and "\n" not in addr and "\r" not in addr and " " not in addr \
        and "." in addr.split("@")[1] and bool(addr.split("@")[0])


# ---------------------------------------------------------------- transports (replaceable in tests)
def send_email(to: str, subject: str, body: str) -> None:
    host = os.environ.get("AGNIMARG_SMTP_HOST")
    if not host:
        raise RuntimeError("SMTP is not configured (AGNIMARG_SMTP_HOST).")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = os.environ.get("AGNIMARG_SMTP_FROM", "agnimarg@localhost"), to, subject.replace("\n", " ")
    msg.set_content(body)
    with smtplib.SMTP(host, int(os.environ.get("AGNIMARG_SMTP_PORT", "587")), timeout=15) as s:
        s.starttls()
        if os.environ.get("AGNIMARG_SMTP_USER"):
            s.login(os.environ["AGNIMARG_SMTP_USER"], os.environ.get("AGNIMARG_SMTP_PASSWORD", ""))
        s.send_message(msg)


def sign_webhook(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def send_webhook(url: str, payload: dict) -> None:
    check_webhook_url(url)
    body = json.dumps(payload, sort_keys=True).encode()
    secret = os.environ.get("AGNIMARG_WEBHOOK_SECRET", "")
    headers = {"Content-Type": "application/json", "X-Agnimarg-Signature": sign_webhook(secret, body)} if secret else {"Content-Type": "application/json"}
    requests.post(url, data=body, headers=headers, timeout=10, allow_redirects=False).raise_for_status()


def send_telegram(text: str) -> None:
    token, chat = os.environ.get("AGNIMARG_TELEGRAM_BOT_TOKEN"), os.environ.get("AGNIMARG_TELEGRAM_CHAT_ID")
    if not token or not chat:
        raise RuntimeError("Telegram is not configured.")
    requests.post(f"https://api.telegram.org/bot{token}/sendMessage", json={"chat_id": chat, "text": text[:4000]}, timeout=10).raise_for_status()


TRANSPORTS = {"email": send_email, "webhook": send_webhook, "telegram": send_telegram}


# ---------------------------------------------------------------- storage
def subscribe(path: str, channel: str, target: str, region: str, district: str | None, created_by: str | None = None,
              confirmed: bool = False) -> dict:
    token = secrets.token_urlsafe(24)
    with store.engine_for(path).begin() as c:
        existing = c.execute(select(S).where(S.c.channel == channel, S.c.target == target, S.c.region == region,
                                             S.c.district.is_(None) if district is None else S.c.district == district)).first()
        if existing:
            return {"id": existing.id, "token": existing.token, "new": False}
        sid = c.execute(insert(S).values(channel=channel, target=target, region=region, district=district, confirmed=int(confirmed),
                                         token=token, created_by=created_by, created_at=time.time())).inserted_primary_key[0]
    return {"id": int(sid), "token": token, "new": True}


def confirm(path: str, token: str) -> bool:
    with store.engine_for(path).begin() as c:
        return c.execute(update(S).where(S.c.token == token).values(confirmed=1)).rowcount == 1


def unsubscribe(path: str, token: str) -> bool:
    with store.engine_for(path).begin() as c:
        return c.execute(delete(S).where(S.c.token == token)).rowcount == 1


def recipients(path: str, region: str, district: str | None) -> list[dict]:
    with store.engine_for(path).connect() as c:
        rows = c.execute(select(S).where(S.c.region == region, S.c.confirmed == 1)).all()
    return [{"channel": r.channel, "target": r.target, "token": r.token} for r in rows if r.district is None or r.district == district]


def save_alert(path: str, **v) -> None:
    with store.engine_for(path).begin() as c:
        c.execute(insert(A).values(created_at=time.time(), **v))


def list_alerts(path: str, region: str, limit: int = 50) -> list[dict]:
    with store.engine_for(path).connect() as c:
        rows = c.execute(select(A).where(A.c.region == region).order_by(A.c.created_at.desc()).limit(limit)).all()
    return [{"id": r.id, "incident_id": r.incident_id, "district": r.district, "headline": r.headline, "body": r.body,
             "severity": r.severity, "created_at": r.created_at, "approved_by": r.approved_by} for r in rows]


def get_alert(path: str, alert_id: str) -> dict | None:
    with store.engine_for(path).connect() as c:
        r = c.execute(select(A).where(A.c.id == alert_id)).first()
    return None if r is None else {"id": r.id, "cap_xml": r.cap_xml, "headline": r.headline, "region": r.region}


def dispatch(path: str, region: str, district: str | None, headline: str, body: str, payload: dict, transports: dict | None = None,
             unsubscribe_base: str = "") -> dict:
    """Send to every confirmed subscriber and the Telegram channel (if configured). One failure never stops the rest."""
    t = transports or TRANSPORTS
    result = {"email": {"sent": 0, "failed": 0}, "webhook": {"sent": 0, "failed": 0}, "telegram": {"sent": 0, "failed": 0}}
    for r in recipients(path, region, district):
        try:
            if r["channel"] == "email":
                foot = f"\n\nUnsubscribe: {unsubscribe_base}/api/v1/subscriptions/unsubscribe?token={r['token']}" if unsubscribe_base else ""
                t["email"](r["target"], headline, body + foot)
            else:
                t["webhook"](r["target"], payload)
            result[r["channel"]]["sent"] += 1
        except Exception:
            result[r["channel"]]["failed"] += 1
    if os.environ.get("AGNIMARG_TELEGRAM_CHAT_ID") or transports:
        try:
            if os.environ.get("AGNIMARG_TELEGRAM_CHAT_ID"):
                t["telegram"](f"{headline}\n\n{body}")
                result["telegram"]["sent"] += 1
        except Exception:
            result["telegram"]["failed"] += 1
    return result
