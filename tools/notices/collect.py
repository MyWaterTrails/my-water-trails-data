"""Collect notices for paddlers into one file: out/notices.json.

Sources (all public, no keys):
  - NWS active alerts for the marine zones around New York Harbor, western Long Island Sound and the south shore
  - USCG Broadcast Notices to Mariners (BNM), Sector New York and Sector Long Island Sound RSS feeds
  - Federal Register: Coast Guard rules for safety zones, security zones and special local regulations in the
    Sector New York area

Each source is fetched on its own; a failed source is recorded in "sources" with its error and never stops the rest.
Text is kept as published (in a readable case); nothing is invented. Times are ISO 8601 UTC where they can be parsed.
Standard library only, so it runs on a plain GitHub Actions runner.
"""
import html
import json
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

ET_TZ = ZoneInfo("America/New_York")
NOW = datetime.now(timezone.utc)
KEEP_OPEN_DAYS = 60  # notices with no end date are dropped after this; the feed has no cancellation for every one

UA = {"User-Agent": "MyWaterTrails notices collector (github.com/MyWaterTrails/my-water-trails-data)", "Accept": "*/*"}
NWS_ZONES = ["ANZ338", "ANZ335", "ANZ345", "ANZ353", "ANZ355"]
BNM_FEEDS = {
    "Sector New York": "https://public.govdelivery.com/topics/USDHSCG_379/feed.rss",
    "Sector Long Island Sound": "https://public.govdelivery.com/topics/USDHSCG_378/feed.rss",
}
FR_API = "https://www.federalregister.gov/api/v1/documents.json"
MONTHS = {m: i + 1 for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}


def get(url, timeout=30):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def readable(text):
    """Sentence case for all-caps notices; leaves mixed-case text alone."""
    t = re.sub(r"\s+", " ", (text or "")).strip()
    letters = [c for c in t if c.isalpha()]
    if letters and sum(c.isupper() for c in letters) / len(letters) > 0.8:
        t = t.lower()
        t = re.sub(r"(^|[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), t)
        for w in ["Coast Guard", "New York", "Long Island Sound", "Fire Island", "Hudson River", "East River", "Sector",
                  "Upper Bay", "Lower Bay", "Ambrose", "Kill Van Kull", "Arthur Kill", "Harlem River", "Jamaica Bay"]:
            t = re.sub(re.escape(w), w, t, flags=re.I)
        t = re.sub(r"\b(llnr|bnm|lnm|vhf|uscg|cotp|nws|nm)\b", lambda m: m.group(1).upper(), t)
    return t


def name_case(text):
    """Aid and place names: Title Case, with buoy and light numbers such as 6B kept upper case."""
    t = readable(text).title()
    return re.sub(r"\b(\d+[A-Za-z]{0,2})\b", lambda m: m.group(1).upper(), t)


def dtg(text):
    """Military date-time group such as 211707Z DEC 26 -> ISO UTC, or None."""
    m = re.search(r"(\d{2})(\d{2})(\d{2})Z\s*([A-Z]{3})\s*(\d{2,4})", text or "", re.I)
    if not m:
        return None
    day, hh, mm, mon, yr = m.groups()
    year = int(yr) + (2000 if len(yr) == 2 else 0)
    try:
        return datetime(year, MONTHS[mon.upper()], int(day), int(hh), int(mm), tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
    except (KeyError, ValueError):
        return None


def positions(text):
    """Positions written as 40-34-22.20N, 074-01-08.25W or 40-17.183N, 073-38.287W -> [[lat, lon], ...]."""
    out = []
    for m in re.finditer(r"(\d{2})\s*°\s*(\d{1,2}(?:\.\d+)?)\s*['’]\s*(?:(\d{1,2}(?:\.\d+)?)\s*[\"”])?\s*N[,\s]+0?(\d{2,3})\s*°\s*(\d{1,2}(?:\.\d+)?)\s*['’]\s*(?:(\d{1,2}(?:\.\d+)?)\s*[\"”])?\s*W", text or ""):
        d1, m1, s1, d2, m2, s2 = m.groups()
        lat = int(d1) + float(m1) / 60 + (float(s1) / 3600 if s1 else 0)
        lon = -(int(d2) + float(m2) / 60 + (float(s2) / 3600 if s2 else 0))
        out.append([round(lat, 5), round(lon, 5)])
    for m in re.finditer(r"(\d{2})-(\d{2}(?:\.\d+)?)(?:-(\d{2}(?:\.\d+)?))?\s*N[,\s]+0?(\d{2,3})-(\d{2}(?:\.\d+)?)(?:-(\d{2}(?:\.\d+)?))?\s*W", text or "", re.I):
        d1, m1, s1, d2, m2, s2 = m.groups()
        lat = int(d1) + float(m1) / 60 + (float(s1) / 3600 if s1 else 0)
        lon = -(int(d2) + float(m2) / 60 + (float(s2) / 3600 if s2 else 0))
        out.append([round(lat, 5), round(lon, 5)])
    return out


def bnm_kind(text):
    t = (text or "").upper()
    if "SECURITY ZONE" in t or "SAFETY ZONE" in t:
        return "zone"
    if re.search(r"OFF STATION|EXTINGUISHED|MISSING|DAMAGED|SUBMERGED|ADRIFT|DISCREPAN|WASHED ASHORE", t):
        return "aid-to-navigation"
    if re.search(r"DREDG|CONSTRUCTION|DIVING|SURVEY|BRIDGE", t):
        return "marine-work"
    if re.search(r"REGATTA|SWIM|RACE|FIREWORK|MARINE EVENT|PARADE", t):
        return "marine-event"
    return "general"


def nws():
    url = "https://api.weather.gov/alerts/active?zone=" + ",".join(NWS_ZONES)
    data = json.loads(get(url))
    out = []
    for f in data.get("features", []):
        p = f.get("properties", {})
        sev = (p.get("severity") or "").lower()
        ev = p.get("event") or "Alert"
        level = "urgent" if ("Warning" in ev or sev in ("extreme", "severe")) else "advisory" if ("Advisory" in ev or "Watch" in ev) else "info"
        out.append({
            "id": "nws:" + (p.get("id") or f.get("id", "")),
            "source": "NWS", "kind": "weather", "level": level,
            "title": ev, "area": p.get("areaDesc", ""),
            "summary": readable(p.get("headline") or ""),
            "text": (p.get("description") or "").strip(),
            "instruction": (p.get("instruction") or "").strip() or None,
            "issued": p.get("sent"), "starts": p.get("onset") or p.get("effective"), "ends": p.get("ends") or p.get("expires"),
            "zones": [z.rsplit("/", 1)[-1] for z in p.get("affectedZones", [])],
            "points": [], "url": p.get("@id") or f.get("id"),
        })
    return out


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if dt else None


def event_window(text):
    """'ON DECEMBER 11, 2026, FROM 6:00 PM UNTIL 8:00 PM' (New York time) -> (start, end) as datetimes, else (None, None)."""
    m = re.search(r"(?:ON\s+)?([A-Z]+)\s+(\d{1,2}),?\s+(\d{4}),?\s+FROM\s+(?:APPROXIMATELY\s+)?(\d{1,2}(?::\d{2})?)\s*([AP])\.?\s*M\.?\s+(?:UNTIL|TO|THROUGH)\s+(?:APPROXIMATELY\s+)?(\d{1,2}(?::\d{2})?)\s*([AP])\.?\s*M", text or "", re.I)
    if not m:
        m2 = re.search(r"FROM\s+(\d{1,2}(?::\d{2})?)\s*([AP])\.?\s*M\.?\s+ON\s+([A-Z]+)\s+(\d{1,2}),?\s+(\d{4}),?\s+(?:THROUGH|UNTIL|TO)\s+(\d{1,2}(?::\d{2})?)\s*([AP])\.?\s*M\.?\s+ON\s+([A-Z]+)\s+(\d{1,2}),?\s+(\d{4})", text or "", re.I)
        if not m2:
            return None, None
        t1, ap1, mo1, d1, y1, t2, ap2, mo2, d2, y2 = m2.groups()

        def at2(t, ap, mo, d, y):
            h, _, mi = t.partition(":")
            return datetime(int(y), MONTHS[mo[:3].upper()], int(d), int(h) % 12 + (12 if ap.upper() == "P" else 0), int(mi or 0), tzinfo=ET_TZ)

        try:
            return at2(t1, ap1, mo1, d1, y1), at2(t2, ap2, mo2, d2, y2)
        except (KeyError, ValueError):
            return None, None
    mon, day, year, t1, ap1, t2, ap2 = m.groups()
    try:
        month = MONTHS[mon[:3].upper()]
    except KeyError:
        return None, None

    def at(t, ap):
        h, _, mi = t.partition(":")
        h = int(h) % 12 + (12 if ap.upper() == "P" else 0)
        return datetime(int(year), month, int(day), h, int(mi or 0), tzinfo=ET_TZ)

    try:
        start, end = at(t1, ap1), at(t2, ap2)
    except ValueError:
        return None, None
    return start, end


BNM_TYPES = {"aton": "Aid to navigation", "bridge": "Bridge", "marine event": "Marine event", "security": "Security zone",
             "hazard": "Hazard", "safety zone": "Safety zone", "pollution": "Pollution", "dredging": "Dredging"}


def bnm():
    raw = []
    for sector, url in BNM_FEEDS.items():
        root = ET.fromstring(get(url))
        for it in root.iter("item"):
            title = html.unescape(it.findtext("title") or "").strip()
            desc = html.unescape(re.sub(r"<[^>]+>", " ", it.findtext("description") or "")).replace("\u200e", "")
            desc = re.sub(r"\s+", " ", desc).replace(" BT", "").strip()
            pub = it.findtext("pubDate")
            try:
                issued = parsedate_to_datetime(pub) if pub else None
            except (TypeError, ValueError):
                issued = None
            raw.append((sector, url, title, desc, (it.findtext("link") or "").strip(), issued))

    # Cancellations name the notice they cancel; drop both.
    cancelled = set()
    for _, _, title, desc, _, _ in raw:
        full = title + " " + desc
        if re.match(r"cancel", title, re.I) or re.search(r"\bCANCEL\s+(?:SEC\s*SNY\s*|SEC[- ]?NY\s*)?BNM", desc, re.I):
            for n in re.findall(r"BNM\s*(?:SEC[- ]?)?(\d{3,4}-\d{2})", full, re.I):
                cancelled.add(n)

    out = []
    for sector, url, title, desc, link, issued in raw:
        if re.match(r"cancel", title, re.I):
            continue
        num = re.search(r"BNM\s*(?:SEC[- ]?(?:NY\s*)?)?(\d{3,4}-\d{2})", title + " " + desc, re.I)
        num = num.group(1) if num else None
        if num in cancelled:
            continue
        full = title + " " + desc
        parts = [p.strip() for p in title.split("/")]
        typ = BNM_TYPES.get(parts[2].lower()) if len(parts) >= 4 else None
        place = parts[1] if len(parts) >= 4 else None
        start, end = event_window(desc)
        cancel = re.search(r"CANCEL\s*AT\s*//?\s*([^/]+)//", full, re.I)
        if cancel and dtg(cancel.group(1)):
            end = datetime.fromisoformat(dtg(cancel.group(1)).replace("Z", "+00:00"))
        if end and end < NOW:
            continue
        if not end and issued and (NOW - issued).days > KEEP_OPEN_DAYS:
            continue
        aids = re.search(r"AID NAMES?(?:\(S\))?:\s*(.+?)(?:\s+\d\.\s|\s+LLNR|$)", full, re.I)
        aid_list = [a.strip(" :;.") for a in re.split(r"\s*[/,]\s*", aids.group(1))] if aids else []
        kind = bnm_kind(full)
        if typ in ("Security zone",) or (typ == "Marine event" and "ZONE" in full.upper()):
            kind = "zone"
        elif typ == "Bridge":
            kind = "bridge"
        elif typ == "Aid to navigation" and kind == "general":
            kind = "aid-to-navigation"
        if aid_list and len(aid_list) == 1:
            headline = name_case(aid_list[0])
        elif aid_list:
            headline = f"{len(aid_list)} aids to navigation"
        else:
            headline = typ or "Notice"
        level = "advisory"
        if kind == "zone" and start and start <= NOW <= (end or start):
            level = "urgent"
        elif kind == "bridge":
            level = "info"
        out.append({
            "id": "bnm:" + (num or link[-24:]),
            "source": "USCG " + sector, "kind": kind, "level": level,
            "number": f"BNM {num}" if num else None,
            "title": headline, "type": typ, "place": name_case(place) if place else None,
            "area": sector,
            "summary": readable(desc)[:420],
            "text": desc,
            "aids": [name_case(a) for a in aid_list][:30],
            "issued": iso(issued), "starts": iso(start), "ends": iso(end),
            "until_cancelled": end is None,
            "points": positions(full), "url": link or url,
        })
    return out


standing = []


def federal_register():
    q = [("conditions[agencies][]", "coast-guard"), ("conditions[type][]", "RULE"), ("conditions[term]", '"Sector New York"'),
         ("order", "newest"), ("per_page", "40")]
    for f in ["title", "abstract", "html_url", "publication_date", "effective_on", "dates", "document_number"]:
        q.append(("fields[]", f))
    standing.clear()
    data = json.loads(get(FR_API + "?" + urllib.parse.urlencode(q)))
    out = []
    for d in data.get("results", []):
        title = d.get("title") or ""
        if not re.search(r"safety zone|security zone|special local regulation|regulated navigation area", title, re.I):
            continue
        dates = d.get("dates") or ""
        ends = None
        thr = re.findall(r"through\s+(?:[\d:apm. ]+on\s+)?([A-Z][a-z]+\s+\d{1,2},\s+\d{4})", dates)
        if thr:
            try:
                ends = datetime.strptime(thr[-1], "%B %d, %Y").replace(hour=23, minute=59, tzinfo=ET_TZ)
            except ValueError:
                ends = None
        if ends and ends < NOW:
            continue
        if not ends:  # standing rules (recurring events, permanent zones) belong to the map's zones layer, not notices
            standing.append({"title": title, "url": d.get("html_url"), "published": d.get("publication_date")})
            continue
        place = title.split(";", 1)[1].strip() if ";" in title else None
        out.append({
            "id": "fr:" + (d.get("document_number") or title),
            "source": "Federal Register (Coast Guard)", "kind": "zone", "level": "advisory",
            "title": title.split(";")[0].strip(), "place": place, "area": "Sector New York",
            "summary": (d.get("abstract") or "").strip(),
            "text": dates.strip(),
            "issued": d.get("publication_date"), "starts": d.get("effective_on"), "ends": iso(ends),
            "until_cancelled": False,
            "points": positions(d.get("abstract") or ""), "url": d.get("html_url"),
        })
    return out


def main():
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    result = {"generated": now, "sources": [], "notices": []}
    for name, fn in [("NWS marine alerts", nws), ("USCG Broadcast Notices to Mariners", bnm), ("Federal Register, Coast Guard zones", federal_register)]:
        try:
            items = fn()
            result["notices"].extend(items)
            result["sources"].append({"name": name, "ok": True, "count": len(items)})
        except Exception as e:  # one failed source never stops the rest
            result["sources"].append({"name": name, "ok": False, "count": 0, "error": f"{type(e).__name__}: {e}"[:200]})
    result["standing_rules"] = standing
    result["notices"].sort(key=lambda n: {"urgent": 0, "advisory": 1, "info": 2}.get(n["level"], 3))
    import os
    os.makedirs("out", exist_ok=True)
    with open("out/notices.json", "w") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print(json.dumps(result["sources"]))
    return 0 if any(s["ok"] for s in result["sources"]) else 1


if __name__ == "__main__":
    sys.exit(main())
