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
import math
import pathlib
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
OVERNIGHT = timedelta(hours=12)  # one date with an end before its start is the next morning, never later than this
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
# What a notice can say is wrong, with the misspellings seen in past notices: pattern, and the words that are published for it. Only these
# words are taken from a line that can hold a name, so nothing else in it gets out. "Closed" counts only when it is not about cars or people.
SAID = [(r"IMPROPER CHARACTERISTICS", "improper characteristics"), (r"EXTI[NGUSHI]{4,9}ED", "extinguished"), (r"MISSING", "missing"), (r"OFF[ -]?STATION", "off station"), (r"DAMAGED", "damaged"),
        (r"DESTROYED", "destroyed"), (r"SUBMERGED", "submerged"), (r"SUNK(?:EN)?", "sunk"), (r"ADRIFT", "adrift"), (r"WASHED (?:ASHORE|UP)", "washed ashore"), (r"STRUCK", "struck"), (r"LEANING", "leaning"),
        (r"RIDING LOW", "riding low"), (r"CONTIN\w*SLY LIT", "continuously lit"), (r"INOP(?:ERABLE|ERATIVE)?|NOT WORKING", "inoperable"), (r"UNABLE TO OPEN", "unable to open"), (r"STUCK", "stuck"), (r"OUT OF SERVICE|OOS", "out of service"),
        (r"(?:(?:IS|ARE|BE|BEEN|REMAINS?) CLOSED(?! TO)|CLOSED TO (?:VESSEL|MARINE|BOAT|ALL) TRAFFIC)", "closed")]
CAUSES = [(r"HIGH WINDS?|HEAVY WINDS?", "high winds"), (r"SEVERE WEATHER|WEATHER CONDITIONS", "weather conditions"), (r"MECHANICAL FAILURE", "mechanical failure"), (r"ELECTRICAL (?:ISSUES?|FAULT|FAILURE)", "electrical issues"), (r"MAINTENANCE", "maintenance")]
EVENTS = [(r"RE-?ENACTMENT", "reenactment"), (r"FIREWORKS?", "fireworks"), (r"DRONE (?:DISPLAY|SHOW)", "drone display"), (r"REGATTA", "regatta"), (r"PARADE", "parade"), (r"(?:PADDLE ?BOARD(?:ING)?) EVENT", "paddleboard event"),
          (r"SWIM(?:MING)? EVENT", "swim event"), (r"FILMING EVENT", "filming event")]


def seen(table, text):
    """The words of a table that a text says, in the text's own order. "Not", "no longer" or "never" right before one means the opposite: left out."""
    hits = [(m.start(), word) for pattern, word in table for m in re.finditer(rf"\b(?<!NOT )(?<!NO LONGER )(?<!NEVER )(?:{pattern})\b", text or "", re.I)]
    return list(dict.fromkeys(word for _, word in sorted(hits)))


def short_narrative(field):
    """The free-text "Narrative" line of a report holds whoever called it in, written any way at all, so it is not
    published as it stands: only whether the report was verified, the condition reported and its cause, or the event. Work by a
    Coast Guard unit (buoys taken out for the winter) is kept whole."""
    if re.search(UNIT_WORK, field, re.I) or re.match(ZONE_HEADING, field.strip(), re.I):
        return field
    said = "Report not verified" if re.search(r"NOT\s+VERIFIED|UNVERIFIED", field, re.I) else "Report verified" if re.search(r"VERIFIED", field, re.I) else "Reported"
    what = seen(SAID, field)
    why = seen(CAUSES, field)[:1] if what else []
    return said + (": " + ", ".join(what or seen(EVENTS, field)) if what or seen(EVENTS, field) else "") + (" due to " + why[0] if why else "") + "."


MAIL = r"[\w.%+'-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}"
# Who a notice names. A name can look like a notice's own words, so a word is taken for a name only when no past notice uses it (words.txt)
# and it does not end like a verb. What is left out is always marked, never cut silently: the reader sees it, and the official notice has it.
LEFT_OUT = "[name left out]"
PERHAPS = "[left out: may be a name]"
PERSON = r"LIEUTENANT(?:\s+COMMANDER|\s+JUNIOR\s+GRADE)?|LTJG|LCDR|ENSIGN|(?:SENIOR|MASTER)\s+CHIEF|PETTY\s+OFFICER(?:\s+(?:FIRST|SECOND|THIRD|1ST|2ND|3RD)\s+CLASS)?|BM[123C]|MK[123C]|OS[123C]|MRS?\.?|MS\."
MAYBE = r"CAPT(?:AIN|\.)?|CDR|CHIEF|LT\.|DR\."  # also a vessel's captain, a chief engineer, a light or a drive
TITLE = re.compile(rf"(?P<ask>\b(?:CONTACT|CALL|E-?MAIL|NOTIFY|POC:?|(?:DIRECTED|QUESTIONS|REPORT)\s+TO)\s+(?:THE\s+)?)?\b(?:(?P<person>{PERSON})|(?P<maybe>{MAYBE}))(?=\s)", re.I)
NEXT_WORD = re.compile(r"\s+([A-Za-z][A-Za-z'’-]*)(\.(?=\s+[A-Z]))?")
WORDS = frozenset((pathlib.Path(__file__).with_name("words.txt")).read_text().split())


def known(word, listed=False):
    """Whether a word is one that notices use, or looks like one, so it can be a fact and is never left out. listed: only those in words.txt."""
    w = word.upper().replace("’", "'")
    return bool(not listed and re.search(r"(?:ED|ING|LY|IONS?|MENT|ABLE|WARD|BOUND)$", w)) or all(x in WORDS or re.sub(r"'?S$", "", w) in WORDS for x in re.split(r"[-']", w) if len(x) > 1)


def without_names(text):
    """(the text with people's names marked as left out, whether a word that may still be a name is in it). A light (LT.), a drive (DR.), a
    captain or a chief is followed by a name only if we are told to contact them, or perhaps when two words in a row are not notice words; when one
    such word follows, it stays. Whenever it is not certain, a person looks at the notice (check maybe_name)."""
    out, at, doubt = [], 0, False
    for m in TITLE.finditer(text):
        if m.start() < at:
            continue
        names, end = [], m.end()
        while len(names) < 3 and (w := NEXT_WORD.match(text, end)) and w[1][0].isupper() and (not known(w[1]) or w[2] and len(w[1]) == 1):
            names.append(w[1])
            end = w.end(1) if not (w[2] and len(w[1]) == 1) else w.end()
        sure = m["person"] or m["ask"] or (len(names) > 1 and m["maybe"].upper() not in ("LT.", "DR."))
        if names and sure:
            out += [text[at:m.end()], " ", LEFT_OUT if m["person"] or m["ask"] else PERHAPS]
            at = end
        after = NEXT_WORD.match(text, end)
        more = after and after[1][0].isupper() and after[1].upper() not in STOP  # a surname can be a notice word too, such as Bell
        if names and not sure or more and (m["person"] and not names or sure and len(names) == 1 or m["maybe"] and not names and m["maybe"].upper() not in ("LT.", "DR.") and not known(after[1], True)):
            doubt = True
    done = "".join(out) + text[at:]
    return done, doubt or PERHAPS in done


STOP = frozenset("OF OR AND AT ON IN TO IS WAS WILL MAY FOR VIA THE FROM BY HAS THAT WHO".split())


def said_only(said):
    """What stands in for the words between "reported by" or "POC" and the phone number: no name, but any condition they held."""
    def put(m):
        what = seen(SAID, m.group(0))
        return said + (": " if said and what else "") + ", ".join(what)
    return put


def without_people(text):
    """The notice without who reported it or whom to phone or write to: names, numbers and email addresses stay out of the published file.
    The official notice, one tap away, still has them. Radio channels are kept."""
    t = re.sub(NARRATIVE, lambda m: m.group(1) + short_narrative(m.group(2)), text or "", flags=re.I)
    t = re.sub(r"\bPOC:?\s[^:]{0,60}?" + PHONE, said_only(""), t, flags=re.I)
    t = re.sub(r"\b(?:REPORTED BY|R/S)\s[^:]{0,60}?" + PHONE, said_only("Reported"), t, flags=re.I)
    t = re.sub(r"\bREPORTED BY\s+[^:.;/)]{1,60}?(?=\s*(?:/|\)|;|\.|NOT VERIFIED|\d{1,2}\.\s|$))", said_only("Reported"), t, flags=re.I)
    t = without_names(re.sub(MAIL, "", re.sub(PHONE, "", t)))[0]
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


WORDED = r"(\d{1,3})\s*DEGREES?\s+(\d{1,2}(?:\.\d+)?)\s*MINUTES?\s+(NORTH|WEST)\b"


def worded_limits(text):
    """An area whose limits are written out, "bounded by: 40 degrees 21 minutes north, 39 degrees 50 minutes north, 073 degrees 17 minutes west,
    073 degrees 57 minutes west" -> [[south, west], [north, east]]. None unless the text has two of each, apart, and says "bounded by"."""
    found = re.search(r"BOUNDED BY:?(.*)", text or "", re.I | re.S)
    at = {"NORTH": [], "WEST": []}
    for d, m, side in re.findall(WORDED, found.group(1) if found else "", re.I):
        if float(m) >= 60:
            return None
        at[side.upper()].append(round(int(d) + float(m) / 60, 5))
    n, w = sorted(at["NORTH"]), sorted(at["WEST"])
    return [[n[0], -w[1]], [n[1], -w[0]]] if len(n) == len(w) == 2 and n[0] < n[1] and w[0] < w[1] else None


# Named places and waters, to check a printed position against the notice's own words. Rough on purpose: a position within
# PLACE_MI of the place, or WATER_MI of the water, fits. A slip in the degrees is 50 miles or more, so a wide net costs nothing;
# a tight one would drop good positions (BNM 0589-26, a live fire exercise 3 miles from Execution Rocks). Only for that check:
# nothing is ever placed from this list.
PLACE_MI, WATER_MI = 5, 3
PLACES = [
    (r"liberty island|statue of liberty", [(40.689, -74.045)]), (r"ellis island", [(40.699, -74.040)]), (r"governors island", [(40.689, -74.017)]),
    (r"the battery\b|battery park", [(40.702, -74.016)]), (r"chelsea|chelsa", [(40.747, -74.010)]), (r"lincoln tunnel", [(40.763, -74.012)]),
    (r"holland tunnel", [(40.728, -74.020)]), (r"weehawken", [(40.766, -74.018)]), (r"hoboken", [(40.744, -74.025)]), (r"jersey city", [(40.716, -74.033)]),
    (r"yonkers", [(40.936, -73.905)]), (r"cuomo|tappan zee|tarrytown", [(41.071, -73.880)]), (r"poughkeepsie|mid[- ]hudson bridge", [(41.703, -73.945)]),
    (r"la ?guardia|bowery bay", [(40.779, -73.880)]), (r"roosevelt island", [(40.761, -73.951)]), (r"coney island", [(40.572, -73.985)]),
    (r"execution rocks", [(40.878, -73.738)]), (r"kings point|stepping ?stone", [(40.820, -73.762)]), (r"glen island", [(40.888, -73.780)]),
    (r"sandy hook", [(40.470, -74.010)]),
]
WATERS = [
    (r"hudson river", [(40.660, -74.045), (40.700, -74.021), (40.757, -74.008), (40.853, -73.955), (40.950, -73.900), (41.070, -73.885), (41.170, -73.920), (41.280, -73.950),
                       (41.390, -73.955), (41.500, -74.000), (41.700, -73.945), (41.930, -73.965), (42.220, -73.860), (42.450, -73.790), (42.640, -73.755), (42.750, -73.690)]),
    (r"east river", [(40.702, -74.003), (40.712, -73.975), (40.745, -73.965), (40.776, -73.941), (40.795, -73.915), (40.800, -73.830), (40.800, -73.790)]),
    (r"harlem river", [(40.800, -73.930), (40.842, -73.931), (40.878, -73.925)]), (r"newtown creek", [(40.737, -73.955), (40.716, -73.924)]),
    (r"upper bay", [(40.620, -74.050), (40.700, -74.021)]), (r"kill van kull", [(40.650, -74.080), (40.643, -74.134)]),
    (r"newark bay", [(40.651, -74.149), (40.720, -74.110)]), (r"arthur kill", [(40.500, -74.255), (40.578, -74.211), (40.640, -74.200)]),
    (r"raritan river", [(40.490, -74.270), (40.500, -74.400)]), (r"jamaica bay", [(40.575, -73.880), (40.600, -73.820), (40.640, -73.830)]),
]
NEAR_WORDS = r"\b(?:in\s+(?:the\s+)?vicinity\s+of|ivo(?:\s+of)?|near)\s+([^.;:()]{3,60})"


def miles_to(point, line):
    """Miles from a position to the nearest part of a line of positions. Flat, which is exact enough for a few miles."""
    kx = 69.17 * math.cos(math.radians(point[0]))
    pts = [((lon - point[1]) * kx, (lat - point[0]) * 69.05) for lat, lon in line]
    best = min(math.hypot(x, y) for x, y in pts)
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        dx, dy = x2 - x1, y2 - y1
        k = max(0, min(1, -(x1 * dx + y1 * dy) / ((dx * dx + dy * dy) or 1)))
        best = min(best, math.hypot(x1 + k * dx, y1 + k * dy))
    return best


def fits_place(points, place, text):
    """True when a printed position is where the notice says it is, False when it is not (BNM 0599-26: Liberty Island, one degree
    too far north), None when the notice names no place on the list. The place named wins over the name of a long river."""
    said = " ".join([place or ""] + re.findall(NEAR_WORDS, text or "", re.I))
    for table, words, limit in ((PLACES, said, PLACE_MI), (WATERS, place or "", WATER_MI), (WATERS, text or "", WATER_MI)):
        named = [line for pattern, line in table if re.search(pattern, words, re.I)]
        if named:
            return any(miles_to(p, line) <= limit for p in points for line in named)
    return None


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
MIL = r"(\d{4})\s*(?:LOCAL|LCL|L|HRS?|HOURS)\b"  # 1600L, 0900 LOCAL: New York time
MIL_DATE = r"(\d{1,2})\s?([A-Z]{3,9})\s?(\d{4}|\d{2})\b"  # 25SEP26, 03DECEMBER2026
HOURS_IN = r"(?:" + CLOCK + "|" + MIL + ")"
UNTIL = r"\s+(?:UNTIL|TO|THROUGH)\s+(?:APPROXIMATELY\s+)?"


def local(mon, day, year, clock, ap):
    """New York wall-clock time. Raises KeyError or ValueError when the words are not a real date and time."""
    h, _, mi = clock.partition(":")
    if not 1 <= int(h) <= 12:
        raise ValueError("hour " + h)
    return datetime(int(year), MONTHS[mon[:3].upper()], int(day), int(h) % 12 + (12 if ap.upper() == "P" else 0), int(mi or 0), tzinfo=ET_TZ)


def military(day, mon, year, hhmm):
    """25SEP26 and 1100: New York time. 2400 is the end of that day. Raises like local() for anything that is not a time."""
    y = int(year) + (2000 if len(year) == 2 else 0)
    d = datetime(y, MONTHS[mon[:3].upper()], int(day), 0 if hhmm == "2400" else int(hhmm[:2]), int(hhmm[2:]), tzinfo=ET_TZ)
    return d + timedelta(days=1) if hhmm == "2400" else d


def event_window(text):
    """The hours a notice says it is in force, New York time: (start, end, problem).

    Reads these ways the Coast Guard writes them:
      ON DECEMBER 31, 2026, FROM 11:59 PM UNTIL 12:30 AM          one date; an end at or before the start is the next day
      from 1:00 a.m. to 8:00 p.m. on December 24, 2026            the same, with the date last
      FROM 8:00 PM ON DECEMBER 30, 2026 UNTIL 2:00 AM ON DECEMBER 31, 2026   both dates written out
      ON OCTOBER 14, 2026, BETWEEN 6:45 P.M. AND 7:15 P.M.        one date
      FROM 25SEP26 AT 1100L TO 29SEP26 AT 1000L, FROM 1600L 24SEP26 UNTIL 1700L ON 25SEP26   military time, both dates
      AT APPROX 0900 LOCAL UNTIL APPROX 1300 LOCAL ON 03DECEMBER2026   military time, one date

    problem is None, or says why the hours cannot be relied on: "time_not_read" (the text gives hours in a way not listed
    here), "end_before_start" (both dates written out, but in the wrong order), "more_than_one_time" (several windows or
    dates; only one could be shown). With a problem, start and end are both None: hours are never guessed.
    """
    t = re.sub(r"\s+", " ", re.sub(r"CANCEL\s*AT\s*//?[^/]*//", " ", text or "", flags=re.I))  # when the message is retired is not an hour of the event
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
        for m in re.finditer(DATE + r",?\s+BETWEEN\s+(?:APPROXIMATELY\s+)?" + CLOCK + r"\s+AND\s+(?:APPROXIMATELY\s+)?" + CLOCK + r"(?!\s+EACH)", t, re.I):
            mon, day, year, t1, ap1, t2, ap2 = m.groups()
            found.append((local(mon, day, year, t1, ap1), local(mon, day, year, t2, ap2), True))
        at = r"(?:" + MIL_DATE + r"\s+(?:AT\s+)?" + MIL + "|" + MIL + r"\s+(?:ON\s+)?" + MIL_DATE + ")"
        both = lambda g: military(*g[:4]) if g[0] else military(*g[5:8], g[4])
        for m in re.finditer(r"(?:FROM|BEGINNING(?:\s+AT)?)\s+" + at + r"\s+(?:UNTIL|TO|THROUGH)\s+" + at, t, re.I):
            g = m.groups()
            found.append((both(g[:8]), both(g[8:]), False))
        for m in re.finditer(r"(?:AT|FROM)\s+(?:APPROX(?:IMATELY)?\.?\s+)?" + MIL + r"\s+(?:UNTIL|TO)\s+(?:APPROX(?:IMATELY)?\.?\s+)?" + MIL + r"\s+ON\s+" + MIL_DATE, t, re.I):
            t1, t2, day, mon, year = m.groups()
            found.append((military(day, mon, year, t1), military(day, mon, year, t2), True))
    except (KeyError, ValueError):
        return None, None, "time_not_read"
    if not found:
        return None, None, "time_not_read" if re.search(HOURS_IN, t, re.I) else None
    if len({(s, e) for s, e, _ in found}) > 1:
        return None, None, "more_than_one_time"
    start, end, one_date = found[0]
    if end <= start:
        if not one_date:
            return None, None, "end_before_start"
        end += timedelta(days=1)
        if end - start > OVERNIGHT:  # "between 7:00 P.M. and 12:00 P.M." (BNM 0533-26): a slip, not a night
            return None, None, "time_not_read"
    for mon, day, year in re.findall(DATE, t, re.I):
        try:
            used.add(datetime(int(year), MONTHS[mon[:3].upper()], int(day)).date())
        except (KeyError, ValueError):
            pass
    if used - {start.date(), end.date()}:
        return None, None, "more_than_one_time"
    return start, end, None


EACH = r"\s+(?:EACH|EVERY)\s+(?:DAY|NIGHT)\b"
DATES = r"FROM\s+" + DATE + r",?\s+(?:THROUGH|UNTIL|TO)\s+" + DATE


def each_day(text, retired=None):
    """Hours that repeat, New York time: (first start, last end, ["16:00", "04:00"]), or None when the text does not give them in one of these ways:

      FROM 4:00 P.M. UNTIL 4:00 A.M. EACH DAY STARTING ON OCTOBER 26, 2026, AND ENDING AT 4:00 A.M. ON OCTOBER 29, 2026
      FROM OCTOBER 29, 2026, THROUGH OCTOBER 30, 2026, BETWEEN 4:00 P.M. AND 4:00 A.M. EACH DAY

    The hours must fit the rest of the notice: the end it prints is the end of one of the nights, the number of days it gives is right, and its
    message does not run out before the last end (BNM 0542-26 does, so a second night can't be confirmed). Otherwise nothing is read."""
    t = re.sub(r"\s+", " ", text or "")
    clocks = r"(?:FROM|BETWEEN)\s+" + CLOCK + r"\s+(?:UNTIL|TO|AND)\s+" + CLOCK + EACH
    a = re.search(clocks + r",?\s+STARTING\s+(?:ON\s+)?" + DATE + r",?\s+AND\s+ENDING\s+AT\s+" + CLOCK + r"\s+ON\s+" + DATE, t, re.I)
    b = None if a else re.search(DATES + r",?\s+" + clocks, t, re.I)
    if not a and not b:
        return None
    if len(re.findall(EACH, t, re.I)) != 1:
        return None
    try:
        if a:
            t1, ap1, t2, ap2, mo1, d1, y1, t3, ap3, mo2, d2, y2 = a.groups()
            start, first, end = local(mo1, d1, y1, t1, ap1), local(mo1, d1, y1, t2, ap2), local(mo2, d2, y2, t3, ap3)
        else:
            mo1, d1, y1, mo2, d2, y2, t1, ap1, t2, ap2 = b.groups()
            start, first, end = local(mo1, d1, y1, t1, ap1), local(mo1, d1, y1, t2, ap2), local(mo2, d2, y2, t2, ap2)
    except (KeyError, ValueError):
        return None
    night = first <= start
    if b and night:
        end += timedelta(days=1)
    days = (end.date() - start.date()).days + (0 if night else 1)
    said = re.search(r"\b(TWO|THREE|FOUR|FIVE|SIX|SEVEN|\d{1,2})\s+(?:CONSECUTIVE\s+)?(?:DAYS|NIGHTS)\b", t, re.I)
    told = said and {"TWO": 2, "THREE": 3, "FOUR": 4, "FIVE": 5, "SIX": 6, "SEVEN": 7}.get(said.group(1).upper(), 0) or (int(said.group(1)) if said and said.group(1).isdigit() else None)
    if (end.hour, end.minute) != (first.hour, first.minute) or not 1 < days <= 31 or told and told != days or retired and retired < end:
        return None
    return start, end, [start.strftime("%H:%M"), first.strftime("%H:%M")]


def in_hours(now, start, end, daily):
    """Whether a notice is in force: between its start and end, and inside its hours of the day when it repeats."""
    if not (start and end and start <= now < end):
        return False
    if not daily:
        return True
    clock = now.astimezone(ET_TZ).strftime("%H:%M")
    return daily[0] <= clock < daily[1] if daily[0] < daily[1] else clock >= daily[0] or clock < daily[1]


def in_effect_through(text):
    """The last minute of the day in "is in effect through November 29, 2026", when the text gives one such day and no hours. The end of the
    notice itself, which can come after the message that carries it is retired."""
    days = set(re.findall(r"\bIN EFFECT THROUGH\s+" + DATE, text or "", re.I))
    if len(days) != 1:
        return None
    mon, day, year = days.pop()
    try:
        return datetime(int(year), MONTHS[mon[:3].upper()], int(day), 23, 59, tzinfo=ET_TZ)
    except (KeyError, ValueError):
        return None


def message_end(text):
    """The "CANCEL AT//011730Z JAN 27//" line: when the Coast Guard retires the message. Not when the event ends."""
    m = re.search(r"CANCEL\s*AT\s*//?\s*([^/]+)//", text or "", re.I)
    d = dtg(m.group(1)) if m else None
    return datetime.fromisoformat(d.replace("Z", "+00:00")) if d else None


NO_ENTRY = r"MAY NOT ENTER|NOT AUTHORIZED TO ENTER|NO VESSEL (?:TRANSITS?|TRAFFIC|ENTRY)\b[^.]{0,40}\b(?:PERMITTED|ALLOWED|AUTHORIZED)|(?:ENTRY|TRANSIT)\b[^.]{0,80}\b(?:PROHIBITED|NOT (?:PERMITTED|ALLOWED|AUTHORIZED))|NO VESSELS? (?:MAY|SHALL|WILL BE PERMITTED TO) ENTER"
BRIDGE_SHUT = r"\b(?:DRAW)?BRIDGE\b.*(?:DOWN POSITION|CLOSED POSITION|OUT OF SERVICE|\bOOS\b|\bSTUCK\b|INOPERABLE|UNABLE TO OPEN)"


def zone_title(text):
    """The zone's own name as the notice words it, such as "Fireworks safety zone", or None."""
    named = r"\b(FIREWORKS?)\s+(SAFETY|SECURITY)\s+ZONE\b"  # a heading line can say only "safety zone"; the fuller name wins
    m = re.search(named, text or "", re.I) or re.search(r"\b(SAFETY|SECURITY)\s+ZONE\b", text or "", re.I)
    return " ".join(w for w in m.groups() if w).lower().capitalize() + " zone" if m else None


BNM_TYPES = {"aton": "Aid to navigation", "bridge": "Bridge", "marine event": "Marine event", "security": "Security zone",
             "hazard": "Hazard", "safety zone": "Safety zone", "pollution": "Pollution", "dredging": "Dredging"}


BNM_ID = r"(?:\b(SEC\s*[A-Z]{2,4}|CGD[- ]?[A-Z]{2}|CCGD\d+)\s+)?BNM\s*(?:SEC[- ]*)?((?:SNY|NY|S?LIS)\b)?[- ]*(\d{3,4}-\d{2})"
CANCELS = r"\bCANCEL\s+(?:THE\s+)?((?:SEC[- ]*[A-Z]{2,4}\s+|CGD[- ]?[A-Z]{2}\s+)?BNM\s*(?:SEC[- ]*)?(?:(?:SNY|NY|S?LIS)\b)?[- ]*\d{3,4}-\d{2})"
OFFICES = {"SNY": "Sector New York", "NY": "Sector New York", "LIS": "Sector Long Island Sound", "SLIS": "Sector Long Island Sound"}
UPDATE = r"^UPDATE\b.*?(?:\bUPDATE-(\d+))?\s*$"


def notice_id(words, sector):
    """(office, number) for a notice: "SEC LIS BNM 0318-26" is Long Island Sound's 0318-26. When the words name no office, it is
    the one whose feed they came in. None without a number."""
    m = re.search(BNM_ID, words or "", re.I)
    if not m:
        return None
    said = re.sub(r"^SEC\s*", "", (m.group(1) or m.group(2) or "").upper())
    return OFFICES.get(said, said or sector), m.group(3)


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

    # A cancellation names the notice it cancels; drop both. Each sector numbers its own notices, and starts again every January,
    # so the same number is a different notice in the other sector. A notice named only as the replacement ("SUPERCEDED BY:
    # BNM 0300-26") stays, and so does one that only says when it will be cancelled (BNM 0549-26, a bridge closed for 24 hours).
    # An update ("... BNM 0152-26 UPDATE-1") takes the place of the notice with its number.
    cancelled, updated = set(), {}
    for sector, _, title, desc, _, _ in raw:
        own = notice_id(title, sector) or notice_id(desc, sector)
        gone = [notice_id(title, sector)] if re.match(r"cancel", title, re.I) else []
        gone += [notice_id(c, own[0] if own else sector) for c in re.findall(CANCELS, desc, re.I)]
        ends_later = not re.match(r"cancel", title, re.I) and not re.match(r"\W*(?:SUBJ:?[^.]*?)?(?:\d\.\s*)?CANCEL\b", desc, re.I)
        cancelled.update(g for g in gone if g and not (ends_later and g == own))
        u = re.search(UPDATE, title, re.I)
        if u and own:
            updated[own] = max(updated.get(own, 0), int(u.group(1) or 1))

    out, listed = [], set()
    for sector, url, title, desc, link, issued in raw:
        if re.match(r"cancel", title, re.I):
            continue
        own = notice_id(title, sector) or notice_id(desc, sector)
        num = own and own[1]
        if own in cancelled:
            continue
        u = re.search(UPDATE, title, re.I)
        if (int(u.group(1) or 1) if u else 0) < updated.get(own, 0):
            continue  # an update with this number is in the list
        if own and own in listed:
            continue  # some notices are sent to both feeds
        listed.add(own)
        home = own[0] if own and own[0] in BNM_FEEDS else sector  # the sector that wrote it, whichever feed it came in
        full = title + " " + desc
        parts = [p.strip() for p in title.split("/")]
        typ = BNM_TYPES.get(parts[2].lower()) if len(parts) >= 4 else None
        place = parts[1] if len(parts) >= 4 else None
        start, end, problem = event_window(desc)
        retired = message_end(full)
        repeats = each_day(desc, retired)
        daily = None
        if repeats:
            start, end, daily = repeats
            problem = None
        elif not start and not problem:
            end = in_effect_through(desc)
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
        points = positions(full)
        if points and fits_place(points, place, desc) is False:
            points = []  # the notice's place and its position disagree: neither is guessed, and the card says so
            checks.append("position_not_at_place")
        level = "advisory"
        if kind == "zone" and in_hours(NOW, start, end, daily):
            level = "urgent"
        elif kind == "bridge":
            level = "info"
        public = without_people(desc)  # everything above is read from the full text; only this is published
        if without_names(public)[1]:
            checks.append("maybe_name")  # the words stay here, and a person looks at them (tools/kept)
        out.append({
            "id": "bnm:" + (("" if own[0] == "Sector New York" else own[0].replace("Sector ", "").replace(" ", "-").lower() + ":") + num if num else link[-24:]),
            "source": "USCG " + home, "kind": kind, "level": level,
            "number": f"BNM {num}" if num else None,
            "title": headline, "type": typ, "place": name_case(place) if place else None,
            "area": home,
            "summary": readable(public)[:420],
            "text": public,
            "aids": [name_case(a) for a in aid_list][:30],
            "issued": iso(issued), "starts": iso(start), "ends": iso(end),
            "message_ends": iso(retired),
            "until_cancelled": end is None and retired is None,
            "no_entry": no_entry,
            "checks": checks, "time_confirmed": not (set(checks) - {"message_ends_before_event", "no_entry_not_in_title", "position_not_at_place", "maybe_name"}),
            "points": points, "url": link or url,
        })
        limits = worded_limits(desc)
        if limits:
            out[-1]["bounds"] = limits  # [[south, west], [north, east]]
        if daily:
            out[-1]["daily"] = daily  # New York hours that repeat between starts and ends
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
    if n["id"].startswith("bnm:") and n.get("kind") == "zone" and in_hours(NOW, starts, ends, n.get("daily")):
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
