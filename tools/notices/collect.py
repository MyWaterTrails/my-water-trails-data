"""Collect notices for paddlers into one file: out/notices.json.

Sources (all public, no keys):
  - NWS active alerts for the marine zones around New York Harbor, western Long Island Sound and the south shore
  - USCG Broadcast Notices to Mariners (BNM), Sector New York and Sector Long Island Sound RSS feeds
  - Federal Register: Coast Guard rules for safety zones, security zones and special local regulations in the
    Sector New York area

Each source is fetched on its own; a failed source is recorded in "sources" with its error and never stops the rest.
When the last published file is given, a failed source keeps its last good list, and "checked" says how old that is.
Text is kept as published (in a readable case), without the names and phone numbers of people who reported something;
nothing is invented. Times are ISO 8601 UTC where they can be parsed.
Standard library only, so it runs on a plain GitHub Actions runner and in AWS Lambda (aws/notices).
"""
import html
import json
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

ET_TZ = ZoneInfo("America/New_York")
NOW = datetime.now(timezone.utc)
KEEP_OPEN_DAYS = 60  # notices with no end date are dropped after this; the feed has no cancellation for every one
UNSURE_KEEP = timedelta(hours=24)  # a notice whose hours could not be read stays this long after its message is retired

UA = {"User-Agent": "MyWaterTrails notices collector (github.com/MyWaterTrails/my-water-trails-data)", "Accept": "*/*"}
NWS_ZONES = ["ANZ338", "ANZ335", "ANZ345", "ANZ353", "ANZ355"]
BNM_FEEDS = {
    "Sector New York": "https://public.govdelivery.com/topics/USDHSCG_379/feed.rss",
    "Sector Long Island Sound": "https://public.govdelivery.com/topics/USDHSCG_378/feed.rss",
}
FR_API = "https://www.federalregister.gov/api/v1/documents.json"
MONTHS = {m: i + 1 for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}


def get(url, timeout=20):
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


PHONE = r"(?:\+?1[-. ])?(?:\(\d{3}\)\s?|\b\d{3}[-. ]\s?)\d{3}[-. ]\d{4}\b"


NARRATIVE = r"(\bNARRATIVE:?\s*)(.*?)(?=\s+\d{1,2}\.\s|$)"
UNIT_WORK = r"DISESTABLISH|ESTABLISHED|RELOCAT|REPLACED|REMOVED"
ZONE_HEADING = r"(?:FIREWORKS? )?(?:SAFETY|SECURITY) ZONE ENFORCEMENT, (?:[A-Z]+ ){1,2}RIVER IN THE VICINITY OF (?:[A-Z]+ ){1,2}ISLAND\.?$"  # a heading, not a report: water and island only
CONDITIONS = r"IMPROPER CHARACTERISTICS|EXTINGUISHED|MISSING|OFF STATION|DAMAGED|DESTROYED|SUBMERGED|SUNK|ADRIFT|WASHED ASHORE|STRUCK|LEANING"


def short_narrative(field):
    """The free-text "Narrative" line of a report holds whoever called it in, written any way at all, so it is not
    published as it stands: only whether the report was verified, and the condition reported. Work by a Coast Guard
    unit (buoys taken out for the winter) is kept whole."""
    if re.search(UNIT_WORK, field, re.I) or re.match(ZONE_HEADING, field.strip(), re.I):
        return field
    said = "Report not verified" if re.search(r"NOT\s+VERIFIED|UNVERIFIED", field, re.I) else "Report verified" if re.search(r"VERIFIED", field, re.I) else "Reported"
    seen = list(dict.fromkeys(m.lower() for m in re.findall(CONDITIONS, field, re.I)))
    return said + (": " + ", ".join(seen) if seen else "") + "."


def without_people(text):
    """The notice without who reported it or whom to phone: private names and numbers stay out of the published file.
    The official notice, one tap away, still has them. Radio channels are kept."""
    t = re.sub(NARRATIVE, lambda m: m.group(1) + short_narrative(m.group(2)), text or "", flags=re.I)
    t = re.sub(r"\bPOC:?\s[^:]{0,60}?" + PHONE, "", t, flags=re.I)
    t = re.sub(r"\b(?:REPORTED BY|R/S)\s[^:]{0,60}?" + PHONE, "Reported", t, flags=re.I)
    t = re.sub(r"\bREPORTED BY\s+[^:.;/)]{1,60}?(?=\s*(?:/|\)|;|\.|NOT VERIFIED|\d{1,2}\.\s|$))", "Reported", t, flags=re.I)
    t = re.sub(PHONE, "", t)
    return re.sub(r"\s{2,}", " ", t).strip()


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
    """Positions written as 40-34-22.20N, 074-01-08.25W or 40-17.183N, 073-38.287W -> [[lat, lon], ...].
    Minutes or seconds of 60 or more can't be real, so that position is left out and never guessed (BNM 0619-26: 40° 76’ 84” N)."""
    out = []
    for m in re.finditer(r"(\d{2})\s*°\s*(\d{1,2}(?:\.\d+)?)\s*['’]\s*(?:(\d{1,2}(?:\.\d+)?)\s*[\"”])?\s*N[,\s]+0?(\d{2,3})\s*°\s*(\d{1,2}(?:\.\d+)?)\s*['’]\s*(?:(\d{1,2}(?:\.\d+)?)\s*[\"”])?\s*W", text or ""):
        d1, m1, s1, d2, m2, s2 = m.groups()
        lat = int(d1) + float(m1) / 60 + (float(s1) / 3600 if s1 else 0)
        lon = -(int(d2) + float(m2) / 60 + (float(s2) / 3600 if s2 else 0))
        if all(float(x or 0) < 60 for x in (m1, s1, m2, s2)):
            out.append([round(lat, 5), round(lon, 5)])
    for m in re.finditer(r"(\d{2})-(\d{2}(?:\.\d+)?)(?:-(\d{2}(?:\.\d+)?))?\s*N[,\s]+0?(\d{2,3})-(\d{2}(?:\.\d+)?)(?:-(\d{2}(?:\.\d+)?))?\s*W", text or "", re.I):
        d1, m1, s1, d2, m2, s2 = m.groups()
        lat = int(d1) + float(m1) / 60 + (float(s1) / 3600 if s1 else 0)
        lon = -(int(d2) + float(m2) / 60 + (float(s2) / 3600 if s2 else 0))
        if all(float(x or 0) < 60 for x in (m1, s1, m2, s2)):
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


DATE = r"([A-Z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})"
CLOCK = r"(\d{1,2}(?::\d{2})?)\s*([AP])\.?\s*M\b\.?"
UNTIL = r"\s+(?:UNTIL|TO|THROUGH)\s+(?:APPROXIMATELY\s+)?"


def local(mon, day, year, clock, ap):
    """New York wall-clock time. Raises KeyError or ValueError when the words are not a real date and time."""
    h, _, mi = clock.partition(":")
    if not 1 <= int(h) <= 12:
        raise ValueError("hour " + h)
    return datetime(int(year), MONTHS[mon[:3].upper()], int(day), int(h) % 12 + (12 if ap.upper() == "P" else 0), int(mi or 0), tzinfo=ET_TZ)


def event_window(text):
    """The hours a notice says it is in force, New York time: (start, end, problem).

    Reads three ways the Coast Guard writes them:
      ON DECEMBER 31, 2026, FROM 11:59 PM UNTIL 12:30 AM          one date; an end at or before the start is the next day
      from 1:00 a.m. to 8:00 p.m. on December 24, 2026            the same, with the date last
      FROM 8:00 PM ON DECEMBER 30, 2026 UNTIL 2:00 AM ON DECEMBER 31, 2026   both dates written out

    problem is None, or says why the hours cannot be relied on: "time_not_read" (the text gives hours in a way not listed
    here), "end_before_start" (both dates written out, but in the wrong order), "more_than_one_time" (several windows or
    dates; only one could be shown). With a problem, start and end are both None: hours are never guessed.
    """
    t = re.sub(r"\s+", " ", text or "")
    found, used = [], set()
    try:
        for m in re.finditer(DATE + r",?\s+FROM\s+(?:APPROXIMATELY\s+)?" + CLOCK + UNTIL + CLOCK + r"(?!\s+ON\s+[A-Z]{3,9}\.?\s+\d)", t, re.I):
            mon, day, year, t1, ap1, t2, ap2 = m.groups()
            found.append((local(mon, day, year, t1, ap1), local(mon, day, year, t2, ap2), True))
        for m in re.finditer(r"FROM\s+(?:APPROXIMATELY\s+)?" + CLOCK + UNTIL + CLOCK + r",?\s+ON\s+(?:[A-Z]+DAY,?\s+)?" + DATE, t, re.I):
            t1, ap1, t2, ap2, mon, day, year = m.groups()
            found.append((local(mon, day, year, t1, ap1), local(mon, day, year, t2, ap2), True))
        for m in re.finditer(r"FROM\s+(?:APPROXIMATELY\s+)?" + CLOCK + r",?\s+ON\s+(?:[A-Z]+DAY,?\s+)?" + DATE + r",?" + UNTIL + CLOCK + r",?\s+ON\s+(?:[A-Z]+DAY,?\s+)?" + DATE, t, re.I):
            t1, ap1, mo1, d1, y1, t2, ap2, mo2, d2, y2 = m.groups()
            found.append((local(mo1, d1, y1, t1, ap1), local(mo2, d2, y2, t2, ap2), False))
    except (KeyError, ValueError):
        return None, None, "time_not_read"
    if not found:
        return None, None, "time_not_read" if re.search(CLOCK, t, re.I) else None
    if len({(s, e) for s, e, _ in found}) > 1:
        return None, None, "more_than_one_time"
    start, end, one_date = found[0]
    if end <= start:
        if not one_date:
            return None, None, "end_before_start"
        end += timedelta(days=1)
    for mon, day, year in re.findall(DATE, t, re.I):
        try:
            used.add(datetime(int(year), MONTHS[mon[:3].upper()], int(day)).date())
        except (KeyError, ValueError):
            pass
    if used - {start.date(), end.date()}:
        return None, None, "more_than_one_time"
    return start, end, None


def message_end(text):
    """The "CANCEL AT//011730Z JAN 27//" line: when the Coast Guard retires the message. Not when the event ends."""
    m = re.search(r"CANCEL\s*AT\s*//?\s*([^/]+)//", text or "", re.I)
    d = dtg(m.group(1)) if m else None
    return datetime.fromisoformat(d.replace("Z", "+00:00")) if d else None


NO_ENTRY = r"MAY NOT ENTER|NOT AUTHORIZED TO ENTER|(?:ENTRY|TRANSIT)\b[^.]{0,80}\b(?:PROHIBITED|NOT (?:PERMITTED|ALLOWED|AUTHORIZED))|NO VESSELS? (?:MAY|SHALL|WILL BE PERMITTED TO) ENTER"
BRIDGE_SHUT = r"\b(?:DRAW)?BRIDGE\b.*(?:DOWN POSITION|CLOSED POSITION|OUT OF SERVICE|\bOOS\b|\bSTUCK\b|INOPERABLE|UNABLE TO OPEN)"


def zone_title(text):
    """The zone's own name as the notice words it, such as "Fireworks safety zone", or None."""
    named = r"\b(FIREWORKS?)\s+(SAFETY|SECURITY)\s+ZONE\b"  # a heading line can say only "safety zone"; the fuller name wins
    m = re.search(named, text or "", re.I) or re.search(r"\b(SAFETY|SECURITY)\s+ZONE\b", text or "", re.I)
    return " ".join(w for w in m.groups() if w).lower().capitalize() + " zone" if m else None


BNM_TYPES = {"aton": "Aid to navigation", "bridge": "Bridge", "marine event": "Marine event", "security": "Security zone",
             "hazard": "Hazard", "safety zone": "Safety zone", "pollution": "Pollution", "dredging": "Dredging"}


def bnm():
    raw = []
    for sector, url in BNM_FEEDS.items():
        items = list(ET.fromstring(get(url)).iter("item"))
        if not items:  # the feed lists past notices too, so an empty one is a fault, not a quiet day
            raise ValueError(f"no notices in the {sector} feed")
        for it in items:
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
        start, end, problem = event_window(desc)
        retired = message_end(full)
        checks = [problem] if problem else []
        if end and retired and retired < end:
            checks.append("message_ends_before_event")  # the hours in the text are kept; the message ran out first
        # Leaves at the end of the event. Without one, when its message is retired, and later if its hours are in doubt.
        gone = end or (retired + UNSURE_KEEP if retired and problem else retired)
        if gone and gone < NOW:
            continue
        if not gone and issued and (NOW - issued).days > KEEP_OPEN_DAYS:
            continue
        aids = re.search(r"AID NAMES?(?:\(S\))?:\s*(.+?)(?:\s+\d\.\s|\s+LLNR|$)", full, re.I)
        aid_list = [a.strip(" :;.") for a in re.split(r"\s*[/,]\s*", aids.group(1))] if aids else []
        kind = bnm_kind(full)
        if typ in ("Security zone",) or (typ == "Marine event" and "ZONE" in full.upper()):
            kind = "zone"
        elif typ == "Bridge":
            kind = "bridge"
        elif kind != "zone" and re.search(BRIDGE_SHUT, desc, re.I):
            kind = "bridge"  # some bridge closures are sent under the aid to navigation heading
        elif typ == "Aid to navigation" and kind == "general":
            kind = "aid-to-navigation"
        if aid_list and len(aid_list) == 1:
            headline = name_case(aid_list[0])
        elif aid_list:
            headline = f"{len(aid_list)} aids to navigation"
        else:
            headline = typ or "Notice"
        # The heading the notice was sent under can be milder than what it says: a no-entry zone sent as "Marine event".
        if kind == "zone":
            headline = zone_title(full) or headline
        elif kind == "bridge":
            headline = "Bridge"
        no_entry = bool(re.search(NO_ENTRY, desc, re.I))
        if no_entry and not re.search(r"zone", headline, re.I):
            checks.append("no_entry_not_in_title")
        if kind == "zone" and not start and not problem:
            checks.append("no_hours_given")
        level = "advisory"
        if kind == "zone" and start and start <= NOW < end:
            level = "urgent"
        elif kind == "bridge":
            level = "info"
        public = without_people(desc)  # everything above is read from the full text; only this is published
        out.append({
            "id": "bnm:" + (num or link[-24:]),
            "source": "USCG " + sector, "kind": kind, "level": level,
            "number": f"BNM {num}" if num else None,
            "title": headline, "type": typ, "place": name_case(place) if place else None,
            "area": sector,
            "summary": readable(public)[:420],
            "text": public,
            "aids": [name_case(a) for a in aid_list][:30],
            "issued": iso(issued), "starts": iso(start), "ends": iso(end),
            "message_ends": iso(retired),
            "until_cancelled": end is None and retired is None,
            "no_entry": no_entry,
            "checks": checks, "time_confirmed": not (set(checks) - {"message_ends_before_event", "no_entry_not_in_title"}),
            "points": positions(full), "url": link or url,
        })
    return out


standing = []


def rule_end(dates):
    """The end of a rule from its dates line, with its hour when it gives one: "through 5 p.m. on May 27, 2027".
    The line can also give an earlier, already past "through" date for actual notice, so the latest one counts."""
    ends = []
    for clock, ap, mon, day, year in re.findall(r"through\s+(?:" + CLOCK + r"\s+(?:on\s+)?)?" + DATE, dates or "", re.I):
        try:
            ends.append(local(mon, day, year, clock, ap) if clock else datetime(int(year), MONTHS[mon[:3].upper()], int(day), 23, 59, tzinfo=ET_TZ))
        except (KeyError, ValueError):
            continue
    return max(ends, default=None)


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
        ends = rule_end(dates)
        if ends and ends < NOW:
            continue
        if not ends:  # standing rules (recurring events, permanent zones) belong to the map's zones layer, not notices
            standing.append({"title": title, "url": d.get("html_url"), "published": d.get("publication_date")})
            continue
        place = title.split(";", 1)[1].strip() if ";" in title else None
        abstract = (d.get("abstract") or "").strip()
        no_entry = bool(re.search(NO_ENTRY, abstract, re.I))
        # "will only be enforced during periods when ...": in effect, but enforced only some of the time
        part_time = bool(re.search(r"only\s+(?:be\s+)?enforced?\b", dates + " " + abstract, re.I))
        in_effect = (d.get("effective_on") or "9999") <= NOW.astimezone(ET_TZ).date().isoformat()
        out.append({
            "id": "fr:" + (d.get("document_number") or title),
            "source": "Federal Register (Coast Guard)", "kind": "zone", "level": "urgent" if no_entry and in_effect and not part_time else "advisory",
            "title": title.split(";")[0].strip(), "place": place, "area": "Sector New York",
            "summary": (d.get("abstract") or "").strip(),
            "text": dates.strip(),
            "issued": d.get("publication_date"), "starts": d.get("effective_on"), "ends": iso(ends),
            "message_ends": None, "until_cancelled": False, "no_entry": no_entry,
            # only the summary is read here; who is exempt is in the full rule
            "checks": ["summary_only"] + (["enforced_part_time"] if part_time else []), "time_confirmed": True,
            "points": positions(d.get("abstract") or ""), "url": d.get("html_url"),
        })
    return out


SOURCES = [("nws", "NWS marine alerts", nws), ("bnm", "USCG Broadcast Notices to Mariners", bnm),
           ("fr", "Federal Register, Coast Guard zones", federal_register)]


def parse(v):
    """An ISO time from a published file, or None for a missing value or a date alone."""
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return d if d.tzinfo else None
    except (AttributeError, ValueError):
        return None


def still_open(n):
    """A notice kept from the last good check: whether it is still open now. The same rules as when it was read."""
    ends, retired = parse(n.get("ends")), parse(n.get("message_ends"))
    gone = ends or (retired + UNSURE_KEEP if retired and not n.get("time_confirmed", True) else retired)
    return not gone or gone >= NOW


def as_of_now(n):
    """A kept Coast Guard zone turns into a warning when its hours begin, even while the feed cannot be read."""
    starts, ends = parse(n.get("starts")), parse(n.get("ends"))
    if n["id"].startswith("bnm:") and n.get("kind") == "zone" and starts and ends and starts <= NOW < ends:
        return dict(n, level="urgent")
    return n


def collect(previous=None, now=None):
    """Read every source once. previous is the last published file: a source that fails keeps its last good list from
    there, less what has ended since. Each source's "checked" is the last time it was read in full."""
    global NOW
    NOW = now or datetime.now(timezone.utc)
    stamp = iso(NOW.replace(microsecond=0))
    before = previous if isinstance(previous, dict) else {}
    was = {x.get("name"): x for x in before.get("sources", [])}
    result = {"generated": stamp, "sources": [], "notices": [], "standing_rules": []}
    for key, name, fn in SOURCES:
        try:
            items = fn()
            result["sources"].append({"name": name, "ok": True, "count": len(items), "checked": stamp})
            if key == "fr":
                result["standing_rules"] = list(standing)
        except Exception as e:  # one failed source never stops the rest
            old = was.get(name, {})
            items = [as_of_now(n) for n in before.get("notices", []) if n.get("id", "").startswith(key + ":") and still_open(n)]
            result["sources"].append({"name": name, "ok": False, "count": len(items),
                                      "checked": old.get("checked") or (before.get("generated") if old.get("ok") else None),
                                      "error": f"{type(e).__name__}: {e}"[:200]})
            if key == "fr":
                result["standing_rules"] = before.get("standing_rules", [])
        result["notices"].extend(items)
    result["notices"].sort(key=lambda n: {"urgent": 0, "advisory": 1, "info": 2}.get(n["level"], 3))
    return result


def main():
    result = collect()
    import os
    os.makedirs("out", exist_ok=True)
    with open("out/notices.json", "w") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print(json.dumps(result["sources"]))
    return 0 if any(s["ok"] for s in result["sources"]) else 1


if __name__ == "__main__":
    sys.exit(main())
