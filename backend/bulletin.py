"""Daily fire danger bulletin and the farmer/villager "burning today?" advice (Phase 5). Pure text builders over the danger forecast.

The burning advice only reports how dangerous the weather is; it does not state or replace any legal rule, and says so."""
from __future__ import annotations

BURN_ADVICE = {
    "low": "Weather danger is low. If burning is permitted where you are, keep it small, stay with it, and put it fully out.",
    "moderate": "Weather danger is moderate. Avoid burning near forest if you can; keep water and a beater at hand.",
    "high": "Weather danger is high. Do not burn near forest, grass or crops today.",
    "very high": "Weather danger is very high. Do not burn anything today. Fire spreads fast in these conditions.",
    "extreme": "Weather danger is extreme. Do not burn anything today and avoid any open flame or cigarettes in or near forest.",
}
DISCLAIMER = ("This describes weather danger only. Follow the forest department's rules and local orders; they decide what is allowed.")
ORDER = ["low", "moderate", "high", "very high", "extreme"]


def burning_advice(day: dict) -> dict:
    return {"date": day["date"], "class": day["class"], "advice": BURN_ADVICE[day["class"]], "disclaimer": DISCLAIMER}


def worst_class(days: list[dict]) -> str:
    return max((d["class"] for d in days), key=ORDER.index)


def daily(region_name: str, date: str, districts: list[dict], incidents: list[dict]) -> dict:
    """districts: [{district, days:[{date,class,score,...}]}] (the /danger output). incidents: public incident dicts.
    Returns {'headline', 'text', 'rows'} where rows list each district's class today and its worst class in 7 days."""
    rows = []
    for d in districts:
        today = next((x for x in d["days"] if x["date"] == date), d["days"][0])
        rows.append({"district": d["district"], "today": today["class"], "week_worst": worst_class(d["days"]), "score": today["score"]})
    rows.sort(key=lambda r: (-ORDER.index(r["today"]), -r["score"], r["district"]))
    hot = [r["district"] for r in rows if r["today"] in ("very high", "extreme")]
    active = [i for i in incidents if i["status"] in ("verified", "contained")]
    head = f"{region_name}: fire weather danger on {date}"
    head += f" is very high or extreme in {', '.join(hot)}." if hot else " is below very high in every district."
    lines = [head, f"Verified fires being handled: {len(active)}."]
    lines += [f"- {r['district']}: {r['today']} today, worst this week {r['week_worst']}" for r in rows]
    lines.append(DISCLAIMER)
    return {"headline": head, "text": "\n".join(lines), "rows": rows}
