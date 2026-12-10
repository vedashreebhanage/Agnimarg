"""Common Alerting Protocol 1.2 (the standard India's NDMA SACHET uses). We only produce the XML; sending it to any
government system is that authority's decision. Pure functions."""
from __future__ import annotations

from datetime import datetime, timezone
from xml.sax.saxutils import escape

NS = "urn:oasis:names:tc:emergency:cap:1.2"
SEVERITIES = ("Minor", "Moderate", "Severe", "Extreme")
URGENCY = {"Minor": "Future", "Moderate": "Expected", "Severe": "Expected", "Extreme": "Immediate"}


def _t(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def build(alert_id: str, sender: str, sent_ts: float, headline: str, description: str, instruction: str, severity: str,
          area_desc: str, polygon_latlon: list[list[float]] | None = None, expires_ts: float | None = None) -> str:
    if severity not in SEVERITIES:
        raise ValueError(f"severity must be one of {SEVERITIES}")
    area = f"<areaDesc>{escape(area_desc)}</areaDesc>"
    if polygon_latlon:
        area += "<polygon>" + " ".join(f"{lat:.5f},{lon:.5f}" for lat, lon in polygon_latlon) + "</polygon>"
    exp = f"<expires>{_t(expires_ts)}</expires>" if expires_ts else ""
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<alert xmlns="{NS}"><identifier>{escape(alert_id)}</identifier>'
            f"<sender>{escape(sender)}</sender><sent>{_t(sent_ts)}</sent><status>Actual</status><msgType>Alert</msgType>"
            f"<scope>Public</scope><info><language>en-IN</language><category>Fire</category><event>Forest fire</event>"
            f"<urgency>{URGENCY[severity]}</urgency><severity>{severity}</severity><certainty>Observed</certainty>{exp}"
            f"<senderName>AGNIMARG</senderName><headline>{escape(headline)}</headline><description>{escape(description)}</description>"
            f"<instruction>{escape(instruction)}</instruction><area>{area}</area></info></alert>")


def atom_feed(title: str, link: str, entries: list[dict]) -> str:
    """entries: [{id, title, summary, ts}] newest first."""
    items = "".join(f"<entry><id>{escape(e['id'])}</id><title>{escape(e['title'])}</title><updated>{_t(e['ts'])}</updated>"
                    f"<summary>{escape(e['summary'])}</summary></entry>" for e in entries)
    updated = _t(entries[0]["ts"]) if entries else _t(0)
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<feed xmlns="http://www.w3.org/2005/Atom"><title>{escape(title)}</title>'
            f'<id>{escape(link)}</id><updated>{updated}</updated>{items}</feed>')
