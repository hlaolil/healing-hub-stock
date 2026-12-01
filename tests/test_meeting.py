"""Staff meeting indicators on the dashboard, and the medication errors log."""
from _root import ROOT  # noqa: F401
import os
os.environ['SECRET_KEY'] = 'test-secret-key'
import mongomock
import pymongo
from datetime import datetime, timedelta, timezone

_fake = mongomock.MongoClient()
pymongo.MongoClient = lambda *a, **k: _fake
import app as A
A.get_mongo_client = lambda _client=_fake: _client
A.init_db_collections()
from test_support import arm_csrf

db = _fake[A.DB_NAME]
client = A.app.test_client()
arm_csrf(client)
PASS, FAIL = [], []


def check(label, cond, detail=''):
    (PASS if cond else FAIL).append(label)
    print(('  PASS  ' if cond else '  FAIL  ') + label + (('  ->  ' + detail) if detail and not cond else ''))


def login(role='admin'):
    with client.session_transaction() as s:
        s['user'] = {'name': 'Admin User', 'login': 'x', 'role': role}
        s['last_activity'] = datetime.now(timezone.utc).isoformat()


login()
# A fixed "today" in mid-August, so the test means the same whatever the
# real date: the indicators run from 1 January to this day.
today = datetime(A.local_now().year, 8, 15, 10, 0)
now = A.local_now()
start, _ = A._local_month_bounds(today.year, 7)          # 1 July
mid = start + timedelta(days=10)
jan, _ = A._local_month_bounds(today.year, 1)
today_utc = today - timedelta(hours=A.PHARMACY_UTC_OFFSET_HOURS)

db['medications'].insert_many([
    {'name': 'A', 'balance': 10, 'price': 2.0},
    {'name': 'B', 'balance': 50, 'price': 1.0},
    {'name': 'C', 'balance': 0, 'price': 1.0},
    {'name': 'D', 'balance': 0, 'price': 1.0},
    {'name': 'F', 'balance': 5, 'price': 1.0},
    {'name': 'G', 'balance': 0, 'price': 1.0},
    {'name': 'H', 'balance': 0, 'price': 1.0},
    {'name': 'J', 'balance': 0, 'price': 1.0},
    {'name': 'K', 'balance': 0, 'price': 1.0},
    {'name': 'N', 'balance': 12, 'price': 1.0},
    {'name': 'P', 'balance': 8, 'price': 1.0},
    {'name': 'Q', 'balance': 4, 'price': 1.0},
    {'name': 'R', 'balance': 30, 'price': 1.0},
])
db['transactions'].insert_many([
    # A: dispensed to zero in July, then refilled: a stock-out this year
    {'med_name': 'A', 'type': 'dispense', 'quantity': 10, 'timestamp': mid},
    {'med_name': 'A', 'type': 'receive', 'quantity': 10, 'timestamp': mid + timedelta(days=5)},
    {'med_name': 'B', 'type': 'dispense', 'quantity': 5, 'timestamp': mid},
    {'med_name': 'B', 'type': 'expiry_removal', 'quantity': -4, 'price': 1.5, 'timestamp': mid},
    # an expiry write-off in February counts too: the year to date
    {'med_name': 'B', 'type': 'expiry_removal', 'quantity': -2, 'price': 1.0,
     'timestamp': jan + timedelta(days=40)},
    # ...but not one from last year
    {'med_name': 'B', 'type': 'expiry_removal', 'quantity': -9, 'price': 1.0,
     'timestamp': jan - timedelta(days=3)},
    # C ran out in early June: under three months at zero, so a stock-out
    {'med_name': 'C', 'type': 'dispense', 'quantity': 4, 'timestamp': start - timedelta(days=25)},
    # H ran out in April and is still out: over three months, dormant
    {'med_name': 'H', 'type': 'dispense', 'quantity': 4, 'timestamp': start - timedelta(days=80)},
    # J ran out in mid-May, 3 months and a day before today: dormant
    {'med_name': 'J', 'type': 'dispense', 'quantity': 1,
     'timestamp': today_utc - timedelta(days=93)},
    # K ran out in late May, under three months before today: a stock-out
    {'med_name': 'K', 'type': 'dispense', 'quantity': 1,
     'timestamp': today_utc - timedelta(days=88)},
    # D has had nothing for over a year: dormant, left out
    {'med_name': 'D', 'type': 'dispense', 'quantity': 4, 'timestamp': start - timedelta(days=400)},
    # F ran out in February and was restocked in May: a stock-out this year
    {'med_name': 'F', 'type': 'dispense', 'quantity': 3, 'timestamp': jan + timedelta(days=35)},
    {'med_name': 'F', 'type': 'receive', 'quantity': 5, 'timestamp': jan + timedelta(days=125)},
    # G last had stock in January and has been at zero since: dormant
    {'med_name': 'G', 'type': 'dispense', 'quantity': 2, 'timestamp': jan + timedelta(days=20)},
    # N was added in March with 20 and never ran low: before March it did
    # not exist, which is not a stock-out
    {'med_name': 'N', 'type': 'opening_balance', 'quantity': 20, 'timestamp': jan + timedelta(days=70)},
    {'med_name': 'N', 'type': 'dispense', 'quantity': 8, 'timestamp': mid},
    # P has no opening balance on record: its first entry is a receipt in
    # April (from nothing), then dispensing; never at zero since
    {'med_name': 'P', 'type': 'receive', 'quantity': 10, 'timestamp': jan + timedelta(days=100)},
    {'med_name': 'P', 'type': 'dispense', 'quantity': 2, 'timestamp': mid},
    # Q was added in February, then ran out in May and was restocked: a stock-out
    {'med_name': 'Q', 'type': 'opening_balance', 'quantity': 3, 'timestamp': jan + timedelta(days=40)},
    {'med_name': 'Q', 'type': 'dispense', 'quantity': 3, 'timestamp': jan + timedelta(days=130)},
    {'med_name': 'Q', 'type': 'receive', 'quantity': 4, 'timestamp': jan + timedelta(days=150)},
    # R: the system ran it to zero in March, and it stayed at zero until the
    # stock take in August found 30 on the shelf - stock that came in without
    # being recorded. A recording gap, not a stock-out.
    {'med_name': 'R', 'type': 'opening_balance', 'quantity': 5, 'timestamp': jan + timedelta(days=10)},
    {'med_name': 'R', 'type': 'dispense', 'quantity': 5, 'timestamp': jan + timedelta(days=70)},
    {'med_name': 'R', 'type': 'adjustment', 'quantity': 30, 'timestamp': today_utc - timedelta(days=6)},
    # After "today": B received 20 (so today's balance was 30); not in the figures
    {'med_name': 'B', 'type': 'receive', 'quantity': 20, 'timestamp': today_utc + timedelta(hours=30)},
])
# A full count closed in August, after the end of July - the case that showed
# 0 when the indicators were for the last complete month.
full = db['stock_takes'].insert_one({'reference': 'ST-1', 'status': 'closed',
                                     'closed_at': today_utc - timedelta(days=5)}).inserted_id
part = db['stock_takes'].insert_one({'reference': 'ST-2', 'status': 'closed', 'closed_at': mid}).inserted_id
old = db['stock_takes'].insert_one({'reference': 'ST-0', 'status': 'closed',
                                    'closed_at': jan - timedelta(days=20)}).inserted_id
db['stock_takes'].insert_one({'reference': 'ST-3', 'status': 'open', 'started_at': today_utc})
for n in ('A', 'B', 'C', 'D', 'F', 'G', 'H', 'J', 'K', 'N', 'P', 'Q', 'R'):
    db['stock_take_counts'].insert_one({'stock_take_id': str(full), 'med_name': n, 'counted': 1})
    db['stock_take_counts'].insert_one({'stock_take_id': str(old), 'med_name': n, 'counted': 1})
db['stock_take_counts'].insert_one({'stock_take_id': str(part), 'med_name': 'A', 'counted': 1})

k = A._meeting_kpis(db, 'pharmaceutical', today=today)
check('the period is the year to date', k['label'] == f'1 January to 15 August {today.year}', k['label'])
names = sorted(s['med_name'] for s in k['stocked_out'])
# The rate is what is out of stock TODAY, less anything out for over three
# months: C (out since early June) and K (out 88 days) count; A, F, Q and R
# ran out earlier in the year but are back in stock, so they do not.
check('stock-out counts the items out of stock today', names == ['C', 'K'], str(names))
check('items back in stock are not counted, whatever happened earlier',
      not {'A', 'F', 'Q', 'R'} & set(names), str(names))
check('stock-out rate', k['stockout_pct'] == '22.2%', k['stockout_pct'])
check('items out over three months (or never stocked) are left out, counted back from today',
      k['dormant'] == ['D', 'G', 'H', 'J'] and k['tracked'] == 9 and k['dormant_months'] == 3,
      str(k['dormant']) + str(k['tracked']))
so = {s_['med_name']: s_ for s_ in k['stocked_out']}
check('each says since when, as on the Out of Stock List',
      so['K']['out_since'] == A.to_local(today_utc - timedelta(days=88), '%d %b')
      and so['K']['months_out'] == f'{88 / 30.44:.1f}', so['K'])
check('stock-out objective is 10%', k['stockout_objective'] == '10%' and not k['stockout_met'])
check('expired cost: this year\'s write-offs, at the price on each', k['expired_value'] == 'M8.00'
      and k['expired_lines'] == 2, k['expired_value'])
check('expiry target is R2,000 a year: R8.00 so far is met, with the allowance left',
      k['expired_target'] == 'M2,000' and k['expired_met']
      and k['expired_left'] == "M1,992.00 of the year's allowance left", k['expired_left'])
db['transactions'].insert_one({'med_name': 'B', 'type': 'expiry_removal', 'quantity': -100,
                               'price': 20.0, 'timestamp': mid + timedelta(days=1)})
kx = A._meeting_kpis(db, 'pharmaceutical', today=today)
check('over R2,000 is not met, and says by how much',
      kx['expired_value'] == 'M2,008.00' and not kx['expired_met'] and kx['expired_left'] == 'M8.00 over',
      (kx['expired_value'], kx['expired_left']))
db['transactions'].delete_one({'quantity': -100})
check('a full count closed this month counts', k['st_done'] == 1 and k['st_full'][0]['reference'] == 'ST-1'
      and len(k['st_partial']) == 1, str(k['st_full']) + str(k['st_partial']))
check('last year\'s count does not', all(c['reference'] != 'ST-0' for c in k['st_full'] + k['st_partial']))
check('an open stock take is named', [c['reference'] for c in k['st_open']] == ['ST-3'], str(k['st_open']))
check('two full counts a year, one due by June', k['st_expected'] == 2 and k['st_due'] == 1
      and k['st_on_track'])

# Full counts must be at least a month apart. ST-1 closed 10 Aug counts
# (today is 15 Aug); a recount closed 2 days later does not; nor does one
# closed early in the year under a month after last December's full count
# (ST-0, 12 Dec; ST-DEC on 22 Dec is itself too soon after that).
def full_take(ref, closed):
    sid_ = db['stock_takes'].insert_one({'reference': ref, 'status': 'closed', 'closed_at': closed}).inserted_id
    for n in ('A', 'B', 'C', 'D', 'F', 'G', 'H', 'J', 'K', 'N', 'P', 'Q', 'R'):
        db['stock_take_counts'].insert_one({'stock_take_id': str(sid_), 'med_name': n, 'counted': 1})
    return sid_
dec = full_take('ST-DEC', jan - timedelta(days=10))      # 22 December last year
early = full_take('ST-JAN', jan + timedelta(days=10))    # 11 January: under a month after
recount = full_take('ST-RE', today_utc - timedelta(days=3))
kf = A._meeting_kpis(db, 'pharmaceutical', today=today)
check('full counts under a month apart: only the first counts',
      [c['reference'] for c in kf['st_full']] == ['ST-1'] and kf['st_done'] == 1, kf['st_full'])
check('the ones too soon are listed with the count they follow',
      [(c['reference'], c['after']) for c in kf['st_too_soon']]
      == [('ST-JAN', A.to_local(jan - timedelta(days=20), '%d %b')),    # after ST-0, 12 Dec
          ('ST-RE', A.to_local(today_utc - timedelta(days=5), '%d %b'))], str(kf['st_too_soon']))
db['stock_takes'].delete_many({'_id': {'$in': [dec, early, recount]}})
db['stock_take_counts'].delete_many({'stock_take_id': {'$in': [str(dec), str(early), str(recount)]}})
feb = full_take('ST-FEB', jan + timedelta(days=45))      # mid-February, alone
kf = A._meeting_kpis(db, 'pharmaceutical', today=today)
check('full counts months apart both count', [c['reference'] for c in kf['st_full']] == ['ST-FEB', 'ST-1']
      and kf['st_done'] == 2 and not kf['st_too_soon'], str(kf['st_full']))
db['stock_takes'].delete_one({'_id': feb})
db['stock_take_counts'].delete_many({'stock_take_id': str(feb)})

# The three-month line, by calendar date: out since exactly three months
# before today still counts, and in the report's "1 to 3 months" group;
# a day earlier and it is left out, and in "3 to 6 months".
edge = A._months_before(today.date(), 3)
at_noon = lambda d: datetime(d.year, d.month, d.day, 12) - timedelta(hours=A.PHARMACY_UTC_OFFSET_HOURS)
db['medications'].insert_many([{'name': 'T1', 'balance': 0, 'price': 1.0},
                               {'name': 'T2', 'balance': 0, 'price': 1.0}])
db['transactions'].insert_many([
    {'med_name': 'T1', 'type': 'receive', 'quantity': 2, 'timestamp': at_noon(edge) - timedelta(days=30)},
    {'med_name': 'T1', 'type': 'dispense', 'quantity': 2, 'timestamp': at_noon(edge)},
    {'med_name': 'T2', 'type': 'receive', 'quantity': 2, 'timestamp': at_noon(edge) - timedelta(days=30)},
    {'med_name': 'T2', 'type': 'dispense', 'quantity': 2, 'timestamp': at_noon(edge) - timedelta(days=1)},
])
k3 = A._meeting_kpis(db, 'pharmaceutical', today=today)
check('out exactly three months: counted; a day more: left out',
      'T1' in [s_['med_name'] for s_ in k3['stocked_out']] and 'T2' in k3['dormant'],
      (k3['stocked_out'], k3['dormant']))
ages = {m_['name']: m_['out_band'] for m_ in A._out_of_stock_ages(
    db['transactions'], [{'name': 'T1'}, {'name': 'T2'}], today_utc, today.date())}
check('and the report groups them the same way', ages == {'T1': '1 to 3 months', 'T2': '3 to 6 months'}, ages)
db['medications'].delete_many({'name': {'$in': ['T1', 'T2']}})

# PTO and errors via the page
day = (now - timedelta(days=0)).strftime('%Y-%m-%d')
client.post('/meeting-log', data={'action': 'add_error', 'date': day, 'error_type': 'Near-miss',
                                  'description': 'Wrong strength picked, caught at check'})
check('error saves', db['medication_errors'].count_documents({}) == 1)
k2 = A._meeting_kpis(db, 'pharmaceutical')
check('the year to date counts the error', k2['errors'] == 1)
check('no PTO left', 'pto_done' not in k2)

r = client.get('/dashboard')
body = r.get_data(as_text=True)
check('dashboard shows the panel, year to date, with no month box',
      r.status_code == 200 and '<h2>Indicators &mdash; Year to Date</h2>' in body
      and 'name="kpi_month"' not in body and 'Still open, not counted until closed' in body)
check('no PTO on the dashboard', 'PTO' not in body)
r = client.get('/meeting-log')
check('log page renders', r.status_code == 200 and 'Wrong strength' in r.get_data(as_text=True))
login('department')
check('department kept out', client.get('/meeting-log').status_code == 302)

print(f'\n{len(PASS)} passed, {len(FAIL)} failed')
raise SystemExit(1 if FAIL else 0)
