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

# --- 11. Found by running the rules over 174 past notices, Sep 2 to Dec 29, 2026: errors no card admitted to
def sectors(ny, lis, now):
    """The same as bnm(), with a list for each sector's feed."""
    def feed(notices): return '<rss><channel>' + ''.join(f'<item><title>{C.html.escape(t)}</title><description>{C.html.escape(x)}</description><link>https://example.test/{i}</link><pubDate>Wed, 23 Dec 2026 12:25:43 +0000</pubDate></item>' for i, (t, x) in enumerate(notices)) + '</channel></rss>'
    C.NOW = now
    C.get = lambda url, timeout=30: feed(ny if '379' in url else lis).encode()
    return [n['number'] for n in C.bnm()]
NY = lambda n, x='BUOY 1 LLNR: 37500 IS REPORTED MISSING. BT': (f'SAFETY/NEWARK BAY/ATON/SEC SNY BNM {n}', x)
LIS = lambda n, x='BUOY 2 LLNR: 24020 IS REPORTED MISSING. BT': (f'SAFETY/NEW HAVEN HARBOR/ATON/SEC LIS BNM {n}', x)
day = et(2026, 12, 26, 21)
check('cancelled in its own sector', sectors([NY('0004-27'), ('CANCELLATION/SEC SNY BNM 0004-27', '1. CANCEL SEC SNY BNM 0004-27 BT'), NY('0005-27')], [LIS('0009-27')], day) == ['BNM 0005-27', 'BNM 0009-27'])
check('a cancellation in one sector leaves the same number in the other', sectors([NY('0004-27')], [LIS('0009-27'), ('CANCELLATION/SEC LIS BNM 0004-27', '1. CANCEL SEC LIS BNM 0004-27 BT')], day) == ['BNM 0004-27', 'BNM 0009-27'])
check('both ways round', sectors([NY('0008-27'), ('CANCELLATION/SEC SNY BNM 0009-27', '1. CANCEL SEC SNY BNM 0009-27 BT')], [LIS('0009-27')], day) == ['BNM 0008-27', 'BNM 0009-27'])
swap = ('SAFETY/LONG ISLAND/ATON/SEC LIS BNM 0297-26', '1. CANCEL SEC LIS BNM 0297-26 DTG 290428Z NOV 26 A. AID NAME: BELLPORT BAY LIGHTED BUOY 1 B. LLNR: 30130 C. SUPERCEDED BY: BNM 0300-26: DAVIS PARK ENTRANCE LIGHTED BUOY 1 (LLNR 29955) D. COMMENTS: BT')
check('the notice that replaces a cancelled one stays (BNM 0300-26)', sectors([NY('0001-27')], [LIS('0300-26'), LIS('0297-26'), swap], day) == ['BNM 0001-27', 'BNM 0300-26'], sectors([NY('0001-27')], [LIS('0300-26'), LIS('0297-26'), swap], day))
for words in ('1. CANCEL BNM SEC-0603-26 130244Z DEC 2026', '1. CANCEL SEC SNY BNM 0603-26 DTG 130244Z DEC 26', '1. CANCEL BNM 0603-26', 'SUBJ: CANCELLATION 1. Cancel BNM SEC NY 0603-26 130244Z DEC 26', '1.NJ TRANSIT SAYS THE DRAWBRIDGE IS BACK IN SERVICE. 2. CANCEL SEC SNY BNM 0603-26 DTG 130244Z DEC 26'):
    for title in ['CANCELLATION/SEC SNY BNM 0603-26'] + ([] if 'NJ TRANSIT' in words else ['SAFETY/NY/ATON/SEC SNY BNM 0603-26']):
        got = sectors([NY('0603-26'), (title, words)], [LIS('0009-27')], day)
        check(f'cancelled, {title[:6].lower()} heading: ' + words[:44], got == ['BNM 0009-27'], got)
both = LIS('0264-26')
check('a notice sent to both feeds is listed once', sectors([NY('0001-27'), both], [both], day) == ['BNM 0001-27', 'BNM 0264-26'], sectors([NY('0001-27'), both], [both], day))
check('and it keeps the name of the sector that wrote it', [x['area'] for x in C.bnm()] == ['Sector New York', 'Sector Long Island Sound'], [x['area'] for x in C.bnm()])
check('a cancellation in its own feed also ends the copy in the other', sectors([NY('0001-27'), both], [both, ('CANCELLATION/SEC LIS BNM 0264-26', '1. CANCEL SEC LIS BNM 0264-26 BT')], day) == ['BNM 0001-27'])
sectors([NY('0004-27')], [LIS('0004-27')], day)
check('the same number in both sectors: two notices, two ids', sorted(x['id'] for x in C.bnm()) == ['bnm:0004-27', 'bnm:long-island-sound:0004-27'], [x['id'] for x in C.bnm()])
SHUT = ('SAFETY/RARITAN RIVER, NEW JERSEY /BRIDGE/SEC SNY BNM 0549-26', 'SAFETY BROADCAST NOTICE TO MARINERS CANCELLATION 0549-26 1. BNM SEC-0549-26 NJ-RARITAN RIVER. THE RARITAN RIVER DRAW BRIDGE WILL BE CLOSED FOR 24 HOURS '
        'BEGINNING AT 2359 LCL 27DEC26 UNTIL 2359 LCL 28DEC26. 2. CANCEL SEC SNY BNM 0549-26 DTG 290359Z DEC 26. CANCEL AT//290459Z DEC 26// BT')
r = bnm([SHUT], day)
check('a bridge that says when its notice will be cancelled is still listed (BNM 0549-26)', len(r) == 1 and (when(r[0]['starts']), when(r[0]['ends'])) == ('Dec 27 11:59 PM', 'Dec 28 11:59 PM'), r)
up = lambda k: (f'UPDATE/NEWARK BAY/ATON/SEC SNY BNM 0004-27 UPDATE-{k}', f'BUOY 1 LLNR: 37500 IS REPORTED OFF STATION, UPDATE {k}. BT')
C.NOW = day; r = bnm([NY('0004-27'), up(1), up(2)], day)
check('an update takes the place of the notice it updates', len(r) == 1 and 'UPDATE 2' in r[0]['text'], [x['text'] for x in r])
check('a cancelled notice takes its update with it', sectors([NY('0004-27'), up(1), ('CANCELLATION/SEC SNY BNM 0004-27', '1. CANCEL SEC SNY BNM 0004-27 BT')], [LIS('0009-27')], day) == ['BNM 0009-27'])

LIB = lambda pos: ('SAFETY/NEW YORK, NY – LIBERTY ISLAND/MARINE EVENT/SEC SNY BNM 0599-26', 'NEW YORK, NY – LIBERTY ISLAND – FIREWORKS SAFETY ZONE. A SAFETY ZONE WILL BE ENFORCED, ON DECEMBER 28, 2026, FROM 6:00 PM UNTIL 8:00 PM. '
                   f'THE FIREWORKS BARGE WILL BE LOCATED SOUTHEAST OF LIBERTY ISLAND IN APPROXIMATE POSITION {pos} WITHIN A 1,000-FOOT RADIUS OF THE BARGE. VESSELS MAY NOT ENTER.')
n = bnm([LIB('41° 41’ 10” N, 74° 02’ 26” W')], day)[0]
check('Liberty Island, one degree too far north: the position is left out and the notice says why', n['points'] == [] and n['checks'] == ['position_not_at_place'], (n['points'], n['checks']))
check('Liberty Island, one degree off: hours and no entry stay', (when(n['starts']), n['time_confirmed'], n['no_entry']) == ('Dec 28 6:00 PM', True, True), n)
n = bnm([LIB('40° 41’ 10” N, 74° 02’ 26” W')], day)[0]
check('Liberty Island, the right position is kept', n['points'] == [[40.68611, -74.04056]] and n['checks'] == [], (n['points'], n['checks']))
for name, place, pt, want in [('Poughkeepsie', 'POUGHKEEPSIE, NY – HUDSON RIVER', (41.69847, -73.94291), True), ('the Hudson at 41 N instead of 40 N, inland', 'HUDSON RIVER', (41.76, -74.01), False),
                              ('Tarrytown', 'HUDSON RIVER IN THE VICINITY OF THE GOVERNOR MARIO CUOMO BRIDGE', (41.06034, -73.8714), True), ('a live fire exercise 3 miles from Execution Rocks (BNM 0589-26)', 'EXECUTION ROCKS - LONG ISLAND SOUND, NY', (40.88, -73.68), True), ('a place not on the list', 'SHINNECOCK BAY', (40.86, -72.47), None)]:
    check('position and place: ' + name, C.fits_place([pt], place, '') is want, C.fits_place([pt], place, ''))

ZONE = 'THE UNITED STATES COAST GUARD IS ENFORCING A SECURITY ZONE IN THE BOWERY BAY IN THE VICINITY OF THE LAGUARDIA AIRPORT IN QUEENS, NY, ON DECEMBER 28, 2026, FROM APPROXIMATELY 2:50 P.M. UNTIL 3:30 P.M. NO VESSEL TRANSITS WILL BE PERMITTED WITHIN THE SECURITY ZONE WHILE IT IS IN EFFECT.'
n = bnm([('SCHEDULED/BOWERY BAY, NEW YORK/SECURITY/SEC SNY BNM 0564-26', ZONE)], day)[0]
check('LaGuardia: "no vessel transits will be permitted" is no entry', n['no_entry'] and when(n['starts']) == 'Dec 28 2:50 PM', n)
check('LaGuardia: a warning while it is in effect', bnm([('SCHEDULED/BOWERY BAY, NEW YORK/SECURITY/SEC SNY BNM 0564-26', ZONE)], et(2026, 12, 28, 15))[0]['level'] == 'urgent')

def hours(words):
    s, e, why = C.event_window(words)
    return why or (when(C.iso(s)), when(C.iso(e)))
for words, want in [
    ('INOPERABLE DUE HIGH WINDS FROM 25SEP26 AT 1100L TO 29SEP26 AT 1000L. CANCEL AT//301400Z SEP 26//', ('Sep 25 11:00 AM', 'Sep 29 10:00 AM')),
    ('INOPERABLE DUE TO MAINTENANCE FROM 1600L 24SEP26 UNTIL 1700L ON 25SEP26.', ('Sep 24 4:00 PM', 'Sep 25 5:00 PM')),
    ('COMMENCING AT APPROX 0900 LOCAL UNTIL APPROX 1300 LOCAL ON 03DECEMBER2026.', ('Dec 3 9:00 AM', 'Dec 3 1:00 PM')),
    ('ON OCTOBER 14, 2026, BETWEEN 6:45 P.M. AND 7:15 P.M.', ('Oct 14 6:45 PM', 'Oct 14 7:15 PM')),
    ('ON OCTOBER 22, 2026, BETWEEN 7:00 P.M. AND 12:00 P.M.', 'time_not_read'), ('CLOSED UNTIL 1000 LOCAL TOMORROW.', 'time_not_read'),
    ('AT IRREGULAR INTERVALS BETWEEN 0000 LOCAL 21 AUG 2026 UNTIL 1800 LOCAL 26 DEC 2026.', 'time_not_read'), ('FROM 25SEP26 AT 2560L TO 29SEP26 AT 1000L.', 'time_not_read'),
    ('BETWEEN 4:00 P.M. AND 4:00 A.M. EACH DAY FROM OCTOBER 29, 2026, THROUGH OCTOBER 30, 2026.', 'time_not_read'), ('BUOY 5 IS REPORTED MISSING. CANCEL AT//301400Z SEP 26//', (None, None))]:
    got = hours(words)
    check('hours: ' + words[:52], got == want, got)

X = C.LEFT_OUT
for name, words, want in [
    # a notice's own words always stay
    ('LT. is a light, and it is out', 'AMBROSE LT. EXTINGUISHED AND OFF STATION', None), ('DR. is a drive', 'PIER AT RIVERSIDE DR. NORTH OF 125 ST', None),
    ('a chief engineer at work', 'DREDGE CHIEF ENGINEER WORKING CHANNEL 13', None), ('LT is a light', 'HUDSON RIVER LT 93 AND AMBROSE LT EXTINGUISHED', None),
    ('the Captain of the Port', 'UNLESS AUTHORIZED BY THE COAST GUARD CAPTAIN OF THE PORT. SECNY', None), ('a patrol commander', "WITHOUT THE COAST GUARD PATROL COMMANDER'S APPROVAL", None),
    ('a captain in trouble', 'VESSEL CAPTAIN STRANDED, VESSEL CAPSIZED AND SUBMERGED', None), ('pilots to contact', 'CONTACT CAPTAIN SANDY HOOK PILOTS ON CHANNEL 13', None),
    ('a tug to contact', 'CONTACT THE CAPTAIN TUG AND BARGE ON VHF 13', None), ('a captain who saw it', 'VESSEL CAPTAIN SAW BUOY 5 ADRIFT', None), ('petty officer on duty', 'REPORTED TO PETTY OFFICER ON WATCH, LIGHT DIM', None),
    # a name is marked, and the words around it stay
    ('a captain by name, aground', 'VESSEL CAPTAIN JOHN SMITH AGROUND NEAR BUOY 3', f'VESSEL CAPTAIN {C.PERHAPS} AGROUND NEAR BUOY 3'),
    ('an officer', 'may be directed to Lieutenant Pat Example, Chief of Waterways Management', f'may be directed to Lieutenant {X}, Chief of Waterways Management'),
    ('a rank in capitals', 'CONTACT CAPT PAT EXAMPLE ON CHANNEL 13', f'CONTACT CAPT {X} ON CHANNEL 13'), ('a rank with its dot, and an initial', 'CALL LT. J. EXAMPLE. BUOY 5 IS MISSING', f'CALL LT. {X}. BUOY 5 IS MISSING'),
    ('a petty officer', 'BM2 PATEXAMPLE REPORTS BUOY 5 SUBMERGED', f'BM2 {X} REPORTS BUOY 5 SUBMERGED'), ('an email address', 'QUESTIONS TO PAT.EXAMPLE@EXAMPLE.MIL. 4. CANCEL AT//', 'QUESTIONS TO . 4. CANCEL AT//'),
    ('an email address beside a fact', 'BUOY 5 OUT/PAT@EXAMPLE.MIL/LIGHT DIM', 'BUOY 5 OUT//LIGHT DIM'), ('who reported it goes, what they saw stays', 'REPORTED BY MV PATEXAMPLE BUOY 5 OFF STATION.', 'Reported: off station.')]:
    check('people: ' + name, C.without_people(words) == (want or words), C.without_people(words))
for name, words, want in [('a captain and one unknown word', 'CAPTAIN PATEXAMPLE SAW BUOY 5 OUT', True), ('a surname that is also a notice word', 'MR. PATRICK BELL SAW BUOY 5 OUT', True), ('a name that looks like a verb', 'CAPTAIN EXAMPLED SAW BUOY 5 OUT', True), ('a captain by name, perhaps', C.without_people('VESSEL CAPTAIN JOHN SMITH AGROUND NEAR BUOY 3'), True), ('a light', 'AMBROSE LT. EXTINGUISHED', False),
                          ('the Captain of the Port', 'CAPTAIN OF THE PORT', False), ('a name already marked', C.without_people('MR. PAT EXAMPLE, BUOY 5'), False)]:
    check('a person looks at it: ' + name, C.without_names(words)[1] == want, C.without_names(words))

# Words kept from a line that can hold a name (the six rules, Dec 30): the condition and its cause, or the event, never anything else.
W = lambda line: C.short_narrative(line)
for name, line, want in [
    ('a bridge that can not open', 'WRECK LEAD BRIDGE WILL BE INOPERABLE DUE HIGH WINDS FROM 25SEP26 AT 1100L TO 29SEP26 AT 1000L.', 'Reported: inoperable due to high winds.'),
    ('a mechanical failure', 'DUE TO MECHANICAL FAILURE, THE BRIDGE IS INOPERABLE AND UNABLE TO OPEN FOR VESSEL TRAFFIC', 'Reported: inoperable, unable to open due to mechanical failure.'),
    ('a closed barrier', 'DUE TO WEATHER CONDITIONS, THE STAMFORD HURRICANE BARRIER IS CLOSED UNTIL FUTHER NOTICE.', 'Reported: closed due to weather conditions.'),
    ('riding low', 'COAST GUARD - VERIFIED - BUOY 11 IS REPORTED RIDING LOW.', 'Report verified: riding low.'), ('lit all day, misspelled', 'VERIFIED - BUOY 80 CONTINOUSLY LIT.', 'Report verified: continuously lit.'),
    ('washed up', 'GOOD SAM - UNVERIFIED - BUOY 24 OFFSTATION AND WASHED UP ON GREAT GUN BEACH.', 'Report not verified: off station, washed ashore.'), ('out, misspelled', 'LIGHTED BUOY 11 REPORTED EXTIGUSIHED.', 'Reported: extinguished.'),
    ('an event', 'A MARITIME REENACTMENT EVENT WITH PAT EXAMPLE ON PELHAM BAY', 'Reported: reenactment.'), ('nobody\'s name', 'PAT EXAMPLE SAYS THE BUOY IS MISSING', 'Reported: missing.'),
    ('the opposite is not a condition', 'BUOY 5 IS NO LONGER MISSING, LIGHT NOT EXTINGUISHED', 'Reported.'), ('undamaged', 'BUOY 5 UNDAMAGED', 'Reported.'), ('closed to cars, not to boats', 'BRIDGE IS CLOSED TO CARS', 'Reported.')]:
    check('words kept: ' + name, W(line) == want, W(line))

WHALE = 'THIS RIGHT WHALE SLOW ZONE IS IN EFFECT THROUGH JANUARY 9, 2027. THE ZONE IS BOUNDED BY: 40 DEGREES 21 MINUTES NORTH, 39 DEGREES 50 MINUTES NORTH, 073 DEGREES 17 MINUTES WEST, 073 DEGREES 57 MINUTES WEST. CANCEL AT//300121Z DEC 26//'
n = bnm([('SAFETY/NEW YORK, NEW YORK/GENERAL/SEC SNY BNM 0561-26', WHALE)], day)[0]
check('limits written out in words', n['bounds'] == [[39.83333, -73.95], [40.35, -73.28333]] and n['points'] == [], n.get('bounds'))
check('"in effect through" is the end, not the day the message is retired', when(n['ends']) == 'Jan 9 11:59 PM' and n['time_confirmed'], (n['ends'], n['checks']))
for name, words in [('three limits', WHALE.replace(', 073 DEGREES 57 MINUTES WEST', '')), ('75 minutes', WHALE.replace('50 MINUTES', '75 MINUTES')), ('the same limit twice', WHALE.replace('39 DEGREES 50', '40 DEGREES 21')), ('no "bounded by"', WHALE.replace('BOUNDED BY', 'NEAR'))]:
    check('limits in words are not guessed: ' + name, C.worded_limits(words) is None, C.worded_limits(words))
check('two days "in effect through"', C.in_effect_through(WHALE + ' IN EFFECT THROUGH JANUARY 12, 2027.') is None)

A = 'FILMING ON THREE CONSECUTIVE DAYS FROM 4:00 P.M. UNTIL 4:00 A.M. EACH DAY STARTING ON OCTOBER 26, 2026, AND ENDING AT 4:00 A.M. ON OCTOBER 29, 2026.'
B = 'FILMING FOR TWO CONSECUTIVE DAYS FROM OCTOBER 29, 2026, THROUGH OCTOBER 30, 2026, BETWEEN 4:00 P.M. AND 4:00 A.M. EACH DAY.'
r = C.each_day(A, et(2026, 10, 29, 8))
check('hours that repeat each night', r and (when(C.iso(r[0])), when(C.iso(r[1])), r[2]) == ('Oct 26 4:00 PM', 'Oct 29 4:00 AM', ['16:00', '04:00']), r)
check('a second night after the message runs out is not confirmed (BNM 0542-26)', C.each_day(B, et(2026, 10, 30, 8)) is None and C.each_day(B, et(2026, 10, 31, 8)) is not None)
check('hours of the day that repeat', C.each_day('FROM MAY 3, 2027 THROUGH MAY 5, 2027, FROM 8:00 AM UNTIL 4:00 PM EACH DAY')[1] == et(2027, 5, 5, 16))
for name, words in [('a number of days that does not fit', A.replace('THREE', 'FIVE')), ('an end that is not the end of a night', A.replace('AT 4:00 A.M. ON', 'AT 9:00 A.M. ON')), ('two sets of hours', A + ' ALSO FROM 1:00 P.M. UNTIL 2:00 P.M. EACH DAY')]:
    check('repeated hours are not guessed: ' + name, C.each_day(words) is None, C.each_day(words))
s, e, d = r
check('in force at night, not at noon', C.in_hours(et(2026, 10, 27, 23), s, e, d) and C.in_hours(et(2026, 10, 27, 3), s, e, d) and not C.in_hours(et(2026, 10, 27, 12), s, e, d) and not C.in_hours(et(2026, 10, 29, 5), s, e, d))

print('\nall checks passed' if not FAILS else f'\n{len(FAILS)} failed')
sys.exit(1 if FAILS else 0)
