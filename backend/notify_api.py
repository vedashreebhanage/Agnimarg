"""Phase 5 endpoints: subscriptions, officer-approved alerts (CAP + email/webhook/Telegram), alert feeds, bulletin, burning advice."""
from __future__ import annotations

import os
import time
import uuid

import requests
from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

import audit
import bulletin
import cap
import danger
import incident_store
import incidents_api as ia
import notify
import web_api

router = APIRouter(prefix="/api/v1")


def _db() -> str:
    return web_api.settings()["database"]


class SubscribeBody(BaseModel):
    email: str = Field(max_length=254)
    region: str
    district: str | None = None


@router.post("/subscriptions", status_code=202)
def subscribe(body: SubscribeBody, request: Request):
    """Public sign-up by email. Nothing is sent until the owner of the address clicks the confirmation link."""
    web_api._ready_region(body.region)
    if not notify.valid_email(body.email):
        raise HTTPException(422, "That does not look like an email address.")
    if body.district is not None and body.district not in [f["properties"]["district"] for f in web_api._load("districts")["features"]]:
        raise HTTPException(404, "Unknown district.")
    if not os.environ.get("AGNIMARG_SMTP_HOST"):
        raise HTTPException(503, "Email is not configured on this server yet.")
    sub = notify.subscribe(_db(), "email", body.email.strip().lower(), body.region, body.district)
    if sub["new"]:
        link = f"{str(request.base_url).rstrip('/')}/api/v1/subscriptions/confirm?token={sub['token']}"
        try:
            notify.TRANSPORTS["email"](body.email, "Confirm your AGNIMARG fire alerts",
                                       f"Open this link to confirm. If you did not ask for alerts, ignore this message.\n\n{link}")
        except Exception:
            notify.unsubscribe(_db(), sub["token"])
            raise HTTPException(502, "Could not send the confirmation email.")
    return {"status": "check your email to confirm"}    # same answer whether or not the address was already known


@router.get("/subscriptions/confirm", response_class=HTMLResponse)
def confirm(token: str):
    if not notify.confirm(_db(), token):
        raise HTTPException(404, "This link is not valid.")
    return "<p>Confirmed. You will receive fire alerts for your area.</p>"


@router.get("/subscriptions/unsubscribe", response_class=HTMLResponse)
def unsubscribe(token: str):
    if not notify.unsubscribe(_db(), token):
        raise HTTPException(404, "This link is not valid.")
    return "<p>You are unsubscribed.</p>"


class WebhookBody(BaseModel):
    url: str = Field(max_length=500)
    district: str | None = None


@router.post("/regions/{region}/webhooks", status_code=201)
def register_webhook(region: str, body: WebhookBody, authorization: str | None = Header(default=None)):
    """Officials register an https endpoint (e.g. a district control room system) to receive approved alerts."""
    who = ia._official(authorization)
    web_api._ready_region(region)
    try:
        notify.check_webhook_url(body.url)
    except notify.UnsafeTarget as e:
        raise HTTPException(422, str(e))
    sub = notify.subscribe(_db(), "webhook", body.url, region, body.district, created_by=who["username"], confirmed=True)
    audit.record("webhook_registered", actor=who["username"], details={"region": region, "district": body.district})
    return {"id": sub["id"]}


class AlertBody(BaseModel):
    severity: str = "Severe"
    instruction: str = Field(default="Follow instructions from the forest department and local authorities.", max_length=500)
    note: str = Field(default="", max_length=500)


@router.post("/incidents/{incident_id}/alert", status_code=201)
def issue_alert(incident_id: str, body: AlertBody, request: Request, authorization: str | None = Header(default=None)):
    """An official approves and sends a public alert for a verified incident. This is the only way an alert goes out."""
    who = ia._official(authorization)
    inc = incident_store.get(_db(), incident_id)
    if inc is None:
        raise HTTPException(404, "No such incident.")
    if inc["status"] not in ("verified", "contained"):
        raise HTTPException(409, "Only verified incidents can be alerted.")
    if body.severity not in cap.SEVERITIES:
        raise HTTPException(422, f"Severity must be one of {', '.join(cap.SEVERITIES)}.")
    now = time.time()
    where = inc["district"] or "the area"
    headline = f"Forest fire near {where}"
    text_ = f"A forest fire has been verified in {where} (about {inc['lat']:.3f}N, {inc['lon']:.3f}E). {body.note}".strip()
    alert_id = uuid.uuid4().hex[:12]
    xml = cap.build(alert_id, "agnimarg", now, headline, text_, body.instruction, body.severity, where, expires_ts=now + 24 * 3600)
    payload = {"id": alert_id, "headline": headline, "description": text_, "instruction": body.instruction, "severity": body.severity,
               "district": inc["district"], "lat": inc["lat"], "lon": inc["lon"], "sent": now}
    delivery = notify.dispatch(_db(), inc["region"], inc["district"], headline, f"{text_}\n\n{body.instruction}", payload,
                               unsubscribe_base=str(request.base_url).rstrip("/"))
    notify.save_alert(_db(), id=alert_id, incident_id=incident_id, region=inc["region"], district=inc["district"], headline=headline,
                      body=text_, severity=body.severity, cap_xml=xml, approved_by=who["username"], delivery=delivery)
    audit.record("alert_issued", actor=who["username"], details={"alert": alert_id, "incident": incident_id, "severity": body.severity, "delivery": delivery})
    return {"id": alert_id, "delivery": delivery}


@router.get("/regions/{region}/alerts")
def alerts(region: str):
    web_api._ready_region(region)
    return {"alerts": notify.list_alerts(_db(), region)}


@router.get("/regions/{region}/alerts.atom")
def alerts_atom(region: str, request: Request):
    web_api._ready_region(region)
    items = [{"id": f"urn:agnimarg:alert:{a['id']}", "title": a["headline"], "summary": a["body"], "ts": a["created_at"]}
             for a in notify.list_alerts(_db(), region)]
    return Response(cap.atom_feed(f"AGNIMARG fire alerts: {region}", str(request.url), items), media_type="application/atom+xml")


@router.get("/alerts/{alert_id}/cap.xml")
def alert_cap(alert_id: str):
    a = notify.get_alert(_db(), alert_id)
    if a is None:
        raise HTTPException(404, "No such alert.")
    return Response(a["cap_xml"], media_type="application/cap+xml")


def _danger_days(region: str, district: str | None):
    out = ia.danger_forecast(region, district)
    return out


@router.get("/regions/{region}/bulletin")
def daily_bulletin(region: str):
    """Today's plain-language bulletin: danger by district and the verified fires being handled."""
    r = web_api._ready_region(region)
    d = ia.danger_forecast(region, None)
    date = web_api.datetime.now(web_api.IST).strftime("%Y-%m-%d")
    pub = [ia._public(i) for i in incident_store.list_incidents(_db(), region) if i["status"] in ("verified", "contained")]
    b = bulletin.daily(r["name"], date, d["districts"], pub)
    return b | {"date": date, "warnings": d["warnings"]}


@router.get("/regions/{region}/burning-advice")
def burning_advice(region: str, district: str):
    """For farmers and villagers: what the weather means for burning today (not a statement of the law)."""
    d = ia.danger_forecast(region, district)
    date = web_api.datetime.now(web_api.IST).strftime("%Y-%m-%d")
    day = next((x for x in d["districts"][0]["days"] if x["date"] == date), d["districts"][0]["days"][0])
    return bulletin.burning_advice(day) | {"district": district, "warnings": d["warnings"]}
