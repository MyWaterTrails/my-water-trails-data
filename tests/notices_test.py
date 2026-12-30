"""Checks for the notices collector (tools/notices). No network: real Coast Guard notices, in the words they were
published, go through the collector at set times. Names and phone numbers of people who reported something are left out.

Run: python3 tests/notices_test.py
"""
import json, os, sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'tools', 'notices'))
import collect as C

FAILS = []
def check(name, ok, got=None):
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'  got: {got}'))
    if not ok: FAILS.append(name)

def et(y, mo, d, h=0, mi=0): return datetime(y, mo, d, h, mi, tzinfo=C.ET_TZ)
def when(v): return v and datetime.fromisoformat(v.replace('Z', '+00:00')).astimezone(C.ET_TZ).strftime('%b %-d %-I:%M %p')

OTHER_FEED = '<item><title>CANCEL BNM 0001-26</title><description>CANCEL BNM 0001-26</description></item>'  # a feed is never empty

def bnm(notices, now):
    """What the collector publishes at `now` from a feed holding these (title, text) notices."""
    items = ''.join(f'<item><title>{C.html.escape(t)}</title><description>{C.html.escape(x)}</description>'
                    f'<link>https://example.test/{i}</link><pubDate>Wed, 23 Dec 2026 12:25:43 +0000</pubDate></item>' for i, (t, x) in enumerate(notices))
    C.NOW = now
    C.get = lambda url, timeout=20: f'<rss><channel>{items if "379" in url else OTHER_FEED}</channel></rss>'.encode()
    return C.bnm()

def rule(now, **d):
    C.NOW = now
    C.get = lambda url, timeout=20: json.dumps({'results': [d]}).encode()
    return C.federal_register()

# --- 1. Fireworks on New Year's Eve (BNM 0609-26): past midnight, and a no-entry zone sent as "Marine event"
FIRE = ('SAFETY/HUDSON RIVER/MARINE EVENT/SEC SNY BNM 0609-26',
        'NEW YORK, NY - HUDSON RIVER – FIREWORKS SAFETY ZONE – MARINERS ARE ADVISED THAT A SAFETY ZONE WILL BE ENFORCED A BARGE-BASED '
        'FIREWORKS DISPLAY, ON DECEMBER 31, 2026, FROM 11:59 PM UNTIL 12:30 AM. THE FIREWORK BARGE WILL BE IN APPROXIMATE POSITION '
        '40° 44’ 39” N, 74° 1’ 17” W (NAD 83) AND THE SAFETY ZONE ENCOMPASS ALL WATERS WITHIN A 720 YARD RADIUS FROM THE BARGE, IN THE '
        'VICINITY OF SOUTHEAST OF CHELSA PIERS. VESSELS MAY NOT ENTER, REMAIN IN, OR TRANSIT THROUGH THE SAFETY ZONE DURING THE '
        'ENFORCEMENT PERIOD UNLESS AUTHORIZED BY THE COAST GUARD CAPTAIN OF THE PORT. CANCEL AT//011730Z JAN 27// BT')
n = bnm([FIRE], et(2026, 12, 26, 21))[0]
check('fireworks: starts Dec 31 at 11:59 PM', when(n['starts']) == 'Dec 31 11:59 PM', when(n['starts']))
check('fireworks: ends Jan 1 at 12:30 AM, not 12:30 PM', when(n['ends']) == 'Jan 1 12:30 AM', when(n['ends']))
check('fireworks: the retire time is kept apart', when(n['message_ends']) == 'Jan 1 12:30 PM', when(n['message_ends']))
check('fireworks: titled as a safety zone', n['title'] == 'Fireworks safety zone', n['title'])
check('fireworks: no entry is marked', n['no_entry'] is True)
check('fireworks: advisory before it starts', n['level'] == 'advisory', n['level'])
check('fireworks: time confirmed, nothing to check', n['time_confirmed'] and n['checks'] == [], n['checks'])
at = lambda *t: (lambda r: r[0]['level'] if r else 'gone')(bnm([FIRE], et(*t)))
check('fireworks: still listed on the day', at(2026, 12, 31, 9) == 'advisory', at(2026, 12, 31, 9))
check('fireworks: warning while it is enforced', at(2027, 1, 1, 0, 10) == 'urgent', at(2027, 1, 1, 0, 10))
check('fireworks: gone once it has ended', at(2027, 1, 1, 0, 31) == 'gone', at(2027, 1, 1, 0, 31))
bare = (FIRE[0], FIRE[1].replace('CANCEL AT//011730Z JAN 27// ', ''))
r = bnm([bare], et(2026, 12, 31, 9))
check('fireworks without a cancel line: still listed on the day', len(r) == 1 and when(r[0]['ends']) == 'Jan 1 12:30 AM', r)

# --- 2. Rail bridges held closed for the Dec 24 storm (BNM 0610-26): date last, message retired before the closure ended
BRIDGES = ('SAFETY/NEW YORK CITY, NY/ATON/SEC SNY BNM 0610-26',
           '1. Due to forecasted high winds and coastal flooding, the Coast Guard has issued a temporary deviation from the regulation '
           'governing the operation of the Spuyten Duyvil Railroad Bridge, mile 7.9, over the Harlem River in Manhattan, NY and the Pelham '
           'Bay Railroad Bridge, mile 0.5, over the Hutchinson River in Bronx, NY. Under this temporary deviation, the bridges will remain '
           'in the closed position from 1:00 a.m. to 8:00 p.m. on December 24, 2026. Vessels that are able to pass under the bridges in the '
           'closed position will be allowed to do so. CANCEL AT//242359Z DEC 26// BT')
n = bnm([BRIDGES], et(2026, 12, 24, 12))[0]
check('bridges: closed 1 AM to 8 PM', (when(n['starts']), when(n['ends'])) == ('Dec 24 1:00 AM', 'Dec 24 8:00 PM'), (when(n['starts']), when(n['ends'])))
check('bridges: titled and filed as a bridge', (n['title'], n['kind'], n['level']) == ('Bridge', 'bridge', 'info'), (n['title'], n['kind'], n['level']))
check('bridges: the early retire time is reported', n['checks'] == ['message_ends_before_event'] and n['time_confirmed'], n['checks'])
check('bridges: still listed at 7:30 PM', len(bnm([BRIDGES], et(2026, 12, 24, 19, 30))) == 1)
check('bridges: gone after 8 PM', bnm([BRIDGES], et(2026, 12, 24, 20, 1)) == [])

# --- 3. Greenpoint Ave Bridge (BNM 0607-26, 0608-26): sent under the aid to navigation heading, then cancelled
STUCK = ('URGENT/NEWTOWN CREEK/ATON/SEC SNY BNM 0608-26', 'SEC SNY BNM 0608-26 NEWTOWN CREEK 1.The Greenpoint Ave Bridge is currently stuck in '
         'the down position. No ETR at this time. All mariners use caution in this area. BT')
n = bnm([STUCK], et(2026, 12, 23, 9))[0]
check('stuck bridge: filed as a bridge, until cancelled', (n['kind'], n['until_cancelled']) == ('bridge', True), (n['kind'], n['until_cancelled']))
check('stuck bridge: gone once cancelled', bnm([STUCK, ('CANCELLATION/SEC SNY BNM 0608-26', '1. CANCEL SEC SNY BNM 0608-26 DTG 222300Z DEC 26 BT')], et(2026, 12, 24, 9)) == [])

# --- 4. Pier 66 safety zone (Federal Register 2026-09145): in effect since May, filed as an advisory
PIER66 = dict(title='Safety Zone; Hudson River, Manhattan, NY', document_number='2026-09145', html_url='https://example.test/r', publication_date='2026-05-08', effective_on='2026-05-08',
              abstract='The Coast Guard is establishing a temporary safety zone for navigable waters of the Hudson River in the vicinity of Pier 66, New York City, Manhattan, NY. The safety zone '
                       'is needed to protect personnel, vessels, and the marine environment from potential hazards associated with the Hudson Tunnel Project construction activities. Entry of vessels or '
                       'persons into this zone is prohibited unless specifically authorized by the Captain of the Port, New York, or their designated representative.',
              dates='This rule is effective without actual notice from May 8, 2026, through January 20, 2029. For the purposes of enforcement, actual notice will be used from May 1, 2026, until May 8, 2026.')
n = rule(et(2026, 12, 26, 21), **PIER66)[0]
check('Pier 66: warning while in effect', n['level'] == 'urgent', n['level'])
check('Pier 66: ends Jan 20, 2029', n['ends'].startswith('2029-01-21T04:59'), n['ends'])
check('Pier 66: marked as read from the summary only', 'summary_only' in n['checks'], n['checks'])
check('Pier 66: advisory before it takes effect', rule(et(2026, 5, 1), **PIER66)[0]['level'] == 'advisory')

# --- 5. Zones enforced only while work is under way (2024-28295, 2026-23567)
GLEN = dict(PIER66, document_number='2024-28295', effective_on='2024-12-03', dates='This rule is effective without notice from December 3, 2024, through 5 p.m. on May 27, 2027. For the purposes of enforcement, '
            'actual notice will be used from midnight on December 2, 2024, until December 3, 2024. This rule will only be enforced during periods when construction operations at the bridge are in progress.')
n = rule(et(2026, 12, 26, 21), **GLEN)[0]
check('Glen Island: ends at 5 PM on May 27, 2027', n['ends'] == '2027-05-27T21:00:00Z', n['ends'])
check('Glen Island: stays an advisory, enforced part of the time', n['level'] == 'advisory' and 'enforced_part_time' in n['checks'], (n['level'], n['checks']))
HACK = dict(GLEN, dates='Effective date: This rule is effective without actual notice from 6 a.m. November 19, 2026 through 11:59 p.m. on May 27, 2027. For purposes of enforcement the Coast Guard will use actual notice '
            'from 6 a.m. on November 17, 2026, through 6 a.m. November 19, 2026 The Coast Guard will only enforce this temporary safety zone during periods during which barges are within the channels at the existing bridge.')
r = rule(et(2026, 12, 26, 21), **HACK)
check('Hackensack: the earlier "through" date does not end it', len(r) == 1 and r[0]['ends'] == '2027-05-28T03:59:00Z', r and r[0]['ends'])

# --- 6. An aid with only a retire time (BNM 0316-26 pattern), and one with no end
AID = ('SAFETY/LONG ISLAND SOUND/ATON/SEC LIS BNM 0316-26', '1. AID NAME: NEW HAVEN HARBOR OUTER CHANNEL RANGE FRONT LIGHT 2. LLNR: 24020 SHOWING IMPROPER CHARACTERISTICS. CANCEL AT//290041Z DEC 26// BT')
n = bnm([AID], et(2026, 12, 26, 21))[0]
check('aid: the retire time is not shown as an event end', n['ends'] is None and when(n['message_ends']) == 'Dec 28 7:41 PM', (n['ends'], n['message_ends']))
check('aid: gone when the message is retired', bnm([AID], et(2026, 12, 28, 19, 42)) == [])
LIGHT = ('SAFETY/EAST RIVER/ATON/SEC SNY BNM 0614-26', '2. Aid name: POORHOUSE FLATS RANGE REAR LIGHT 3. LLNR: 27330 5. BNM SEC NY 0614-26 - NY - EAST RIVER - POORHOUSE FLATS RANGE REAR LIGHT (LLNR 27330) is reported extinguished. BT')
n = bnm([LIGHT], et(2026, 12, 26, 21))[0]
check('light: named, until cancelled, nothing to check', (n['title'], n['until_cancelled'], n['checks']) == ('Poorhouse Flats Range Rear Light', True, []), n)

# --- 7. When the hours cannot be read with confidence: never a guess, never hidden (made-up wording, same form)
def zone(words): return ('SAFETY/HUDSON RIVER/MARINE EVENT/SEC SNY BNM 0999-26', f'A SAFETY ZONE WILL BE ENFORCED {words} VESSELS MAY NOT ENTER THE SAFETY ZONE. CANCEL AT//011730Z JAN 27// BT')
for name, words, why in [
    ('until midnight in words', 'ON DECEMBER 31, 2026, FROM 11:00 PM UNTIL MIDNIGHT.', 'time_not_read'),
    ('dates in the wrong order', 'FROM 8:00 PM ON DECEMBER 31, 2026 UNTIL 2:00 AM ON DECEMBER 30, 2026.', 'end_before_start'),
    ('two evenings', 'ON DECEMBER 30, 2026, FROM 8:00 PM UNTIL 9:00 PM AND ON DECEMBER 31, 2026, FROM 8:00 PM UNTIL 9:00 PM.', 'more_than_one_time'),
    ('a rain date', 'ON DECEMBER 30, 2026, FROM 8:00 PM UNTIL 9:00 PM. RAIN DATE JANUARY 2, 2027.', 'more_than_one_time'),
    ('an impossible date', 'ON DECEMBER 32, 2026, FROM 8:00 PM UNTIL 9:00 PM.', 'time_not_read'),
    ('no hours at all', 'UNTIL FURTHER NOTICE.', 'no_hours_given')]:
    n = bnm([zone(words)], et(2026, 12, 26, 21))[0]
    check(f'unsure, {name}: flagged, with no hours given', why in n['checks'] and not n['time_confirmed'] and n['starts'] is None and n['ends'] is None, (n['checks'], n['starts'], n['ends']))
    check(f'unsure, {name}: the Coast Guard text is kept', words.split('.')[0] in n['text'])
z = zone('ON DECEMBER 31, 2026, FROM 11:00 PM UNTIL MIDNIGHT.')
check('unsure: still listed after its message is retired', len(bnm([z], et(2027, 1, 1, 20))) == 1)
check('unsure: gone a day later', bnm([z], et(2027, 1, 2, 13)) == [])
n = bnm([zone('FROM 8:00 PM ON DECEMBER 30, 2026 UNTIL 2:00 AM ON DECEMBER 31, 2026.')], et(2026, 12, 26, 21))[0]
check('two dates written out: read as written', (when(n['starts']), when(n['ends'])) == ('Dec 30 8:00 PM', 'Dec 31 2:00 AM'), (when(n['starts']), when(n['ends'])))
n = bnm([('SAFETY/EAST RIVER/HAZARD/SEC SNY BNM 0998-26', 'VESSELS MAY NOT ENTER THE WATERS NEAR THE PIER. BT')], et(2026, 12, 26, 21))[0]
check('no entry without a zone name: flagged for a person', 'no_entry_not_in_title' in n['checks'], n['checks'])

# --- 8. Names and phone numbers of people who reported something stay out of the published file (made-up people)
for words, want in [
    ('4. Narrative: Reported by PAT EXAMPLE 212-555-0142 5. TEST LIGHT is out.', '4. Narrative: Reported. 5. TEST LIGHT is out.'),
    ('NARRATIVE: DISCREPANCY REPORTED BY CAPT PAT EXAMPLE 908-555-0142/ NOT VERIFIED 6. BUOY', 'NARRATIVE: Report not verified. 6. BUOY'),
    ('4. NARRATIVE: REPORT NOT VERIFIED / HARBOR MASTER: PAT EXAMPLE, 5. BUOY 5 IS REPORTED MISSING.', '4. NARRATIVE: Report not verified. 5. BUOY 5 IS REPORTED MISSING.'),
    ('NARRATIVE: PAT EXAMPLE REPORTED AIDS SHOWING IMPROPER CHARACTERISTICS (UNVERIFIED).', 'NARRATIVE: Report not verified: improper characteristics.'),
    ('5. NARRATIVE: CG ANT EXAMPLE DISESTABLISHED TEST RIVER LB 95 (38385), TEST RIVER 104 (38415) 6. BNM', '5. NARRATIVE: CG ANT EXAMPLE DISESTABLISHED TEST RIVER LB 95 (38385), TEST RIVER 104 (38415) 6. BNM'),
    ('REPORT NOT VERIFIED R/S TUG EXAMPLE 718-555-0142 6. BNM', 'REPORT NOT VERIFIED Reported 6. BNM'),
    ('CAUTION. 8. POC: BM1 PAT EXAMPLE (845) 555-0142 9. HUDSON RIVER', 'CAUTION. 8. 9. HUDSON RIVER'),
    ('Reported by Pat Not Verified', 'Reported Not Verified'),
    ('CONTACT VTS NEW YORK ON VHF CHANNEL 14.', 'CONTACT VTS NEW YORK ON VHF CHANNEL 14.'),
    ('POSITION 40-36.117N 074-00.800W (LLNR 37663.3) BNM SEC NY 0614-26', 'POSITION 40-36.117N 074-00.800W (LLNR 37663.3) BNM SEC NY 0614-26')]:
    check('people: ' + want[:48], C.without_people(words) == want, C.without_people(words))
n = bnm([('SAFETY/EAST RIVER/ATON/SEC SNY BNM 0902-26', '2. Aid name: TEST LIGHT 3. LLNR: 27330 4. Narrative: Reported by PAT EXAMPLE 212-555-0142 5. TEST LIGHT (LLNR 27330) is reported extinguished. BT')], et(2026, 12, 26, 21))[0]
check('published notice: no reporter, and what is wrong is kept', not any(w in json.dumps(n).upper() for w in ('PAT EXAMPLE', '555-0142')) and 'reported extinguished' in n['text'], n['text'])

# --- 9. Titles that hid what a notice is (BNM 0616-26 and 0617-26, Dec 28)
LIBERTY = ('SCHEDULED/NEW YORK, NY - HUDSON RIVER/MARINE EVENT/SEC SNY BNM 0616-26',
           '1. NARRATIVE: SAFETY ZONE ENFORCEMENT, HUDSON RIVER IN THE VICINITY OF LIBERTY ISLAND 2. NEW YORK, NY - HUDSON RIVER – FIREWORKS '
           'SAFETY ZONE – MARINERS ARE ADVISED THAT A SAFETY ZONE WILL BE ENFORCED A BARGE-BASED FIREWORKS DISPLAY, ON DECEMBER 31, 2026, FROM '
           '11:15 PM UNTIL 01:30 A.M. THE FIREWORK BARGE WILL BE IN APPROXIMATE POSITION 40° 41’ 11.98” N, 74° 2’ 27.74” W AND THE SAFETY ZONE '
           'ENCOMPASS ALL WATERS WITHIN A 2,000-FOOT RADIUS FROM THE BARGE, IN THE VICINITY OF SOUTHEAST OF LIBERTY ISLAND. VESSELS MAY NOT '
           'ENTER, REMAIN IN, OR TRANSIT THROUGH THE SAFETY ZONE DURING THE ENFORCEMENT PERIOD UNLESS AUTHORIZED BY THE COAST GUARD CAPTAIN OF '
           'THE PORT. 3. SECNY BROADCAST 30 MINUTES PRIOR TO, AND EVERY 15 MINUTES UNTIL COMPLETION. CANCEL AT//010700Z JAN 27// BT')
n = bnm([LIBERTY], et(2026, 12, 28, 19))[0]
check('Liberty Island: titled as fireworks, though its heading says only "safety zone"', n['title'] == 'Fireworks safety zone', n['title'])
check('Liberty Island: hours, no entry and position', (when(n['starts']), when(n['ends']), n['no_entry'], n['points']) == ('Dec 31 11:15 PM', 'Jan 1 1:30 AM', True, [[40.68666, -74.04104]]), n)
check('Liberty Island: its heading is kept', 'HUDSON RIVER IN THE VICINITY OF LIBERTY ISLAND 2.' in n['text'], n['text'][:120])
named = LIBERTY[1].replace('LIBERTY ISLAND 2.', 'LIBERTY ISLAND REPORTED BY PAT EXAMPLE 2.')
check('Liberty Island: a heading that names a person is not kept', 'EXAMPLE' not in bnm([(LIBERTY[0], named)], et(2026, 12, 28, 19))[0]['text'])
check('a plain safety zone keeps its own title', bnm([zone('ON DECEMBER 31, 2026, FROM 8:00 PM UNTIL 9:00 PM.')], et(2026, 12, 28, 19))[0]['title'] == 'Safety zone')
RARITAN = ('SAFETY/RARITAN RIVER, NJ /CLOSURE/SEC SNY BNM 0617-26',
           'SAFETY BROADCAST NOTICE TO MARINERS 0617-26 SEC SNY BNM 0617-26 NJ - RARITAN RIVER 1. THE RARITAN RIVER DRAWBRIDGE IN THE RARITAN '
           'RIVER WILL BE OOS DUE TO HIGH WINDS UNTIL FURTHER NOTICE. 2. ALL MARINERS ARE REQUESTED TO TRANSIT THE AREA WITH CAUTION. BT')
n = bnm([RARITAN], et(2026, 12, 28, 19))[0]
check('Raritan drawbridge: filed as a bridge, not marine work', (n['kind'], n['title'], n['level']) == ('bridge', 'Bridge', 'info'), (n['kind'], n['title'], n['level']))
check('Raritan drawbridge: until cancelled', n['until_cancelled'] is True)

# --- 10. A printed position that can't be real (BNM 0619-26, Dec 29): 76 minutes and 84 seconds put a Weehawken zone 40 miles inland
DRONES = ('SAFETY/HUDSON RIVER /MARINE EVENT/SEC SNY BNM 0619-26',
          'NEW YORK, NY - HUDSON RIVER – DRONE DISPLAY SAFETY ZONE – MARINERS ARE ADVISED THAT A SAFETY ZONE WILL BE ENFORCED FOR A DRONE DISPLAY, ON '
          'DECEMBER 31, 2026, FROM 11:15 PM UNTIL 11:45 PM. THE DRONE DISPLY WILL BE IN APPROXIMATE POSITION 40° 76’ 84” N, 74° 18’ 72” W (NAD 83) AND '
          'THE SAFETY ZONE ENCOMPASS ALL WATERS WITHIN A 200 YARD RADIUS FROM THE SHORELINE, IN THE VICINITY OF WEEHAWKEN STATE PARK. VESSELS MAY NOT ENTER, REMAIN IN, OR TRANSIT THROUGH THE SAFETY ZONE.')
n = bnm([DRONES], et(2026, 12, 29, 9))[0]
check('drone display: an impossible position is left out, not guessed', n['points'] == [], n['points'])
check('drone display: its water, hours and no entry stay', (n['place'], when(n['starts']), when(n['ends']), n['no_entry']) == ('Hudson River', 'Dec 31 11:15 PM', 'Dec 31 11:45 PM', True), n)
check('60 seconds is not a position, 59.9 is', C.positions('40-41-60N, 074-02-10W') == [] and len(C.positions('40-41-59.9N, 074-02-10W')) == 1)

print('\nall checks passed' if not FAILS else f'\n{len(FAILS)} failed')
sys.exit(1 if FAILS else 0)
