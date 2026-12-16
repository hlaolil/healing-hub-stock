"""Out of Stock List, grouped by how long each item has been out.

Asked for: "in report stock out list categorize by number of months stock
out". Each item on the list says when it last went to zero and how many
months ago that was, and the list is grouped: under 1 month, 1 to 3, 3 to
6, 6 to 12, over 12 months, and never in stock on record.
"""
from _root import ROOT  # noqa: F401
import os
os.environ['SECRET_KEY'] = 'test-secret-key'
import re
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
    print(('  PASS  ' if cond else '  FAIL  ') + label + (('  ->  ' + str(detail)) if detail and not cond else ''))


with client.session_transaction() as s:
    s['user'] = {'name': 'Admin User', 'login': 'x', 'role': 'admin'}
    s['last_activity'] = datetime.now(timezone.utc).isoformat()

now = datetime.utcnow()
ago = lambda d: now - timedelta(days=d)
med = lambda n, b=0: {'name': n, 'balance': b, 'price': 1.0, 'category': 'Pharmaceutical',
                      'batch': 'B1', 'expiry_date': '2030-01-01'}
db['medications'].insert_many([med('W'), med('X'), med('Y'), med('Z'), med('V'), med('U'),
                               med('Stocked', 5)])
tx = lambda n, kind, q, d: {'med_name': n, 'type': kind, 'quantity': q, 'timestamp': ago(d)}
db['transactions'].insert_many([
    tx('W', 'receive', 10, 400), tx('W', 'dispense', 10, 20),          # out 20 days
    tx('X', 'opening_balance', 4, 300), tx('X', 'dispense', 4, 60),    # out 2 months
    tx('Y', 'receive', 3, 300), tx('Y', 'internal_issue', 3, 200),     # out ~6.6 months
    tx('Z', 'receive', 2, 700), tx('Z', 'expiry_removal', -2, 500),    # out over a year
    # U ran out, was restocked, and ran out again 45 days ago: counted from then
    tx('U', 'receive', 5, 200), tx('U', 'dispense', 5, 100), tx('U', 'receive', 5, 90),
    tx('U', 'dispense', 5, 45),
    # V: nothing ever received - never in stock on record
    tx('Stocked', 'receive', 5, 30),
])

today = A.to_local(now, '%Y-%m-%d')
items = A._out_of_stock_ages(db['transactions'],
                             [dict(m) for m in db['medications'].find({'balance': 0}, {'_id': 0})],
                             now, datetime.strptime(today, '%Y-%m-%d').date())
by = {m['name']: m for m in items}
check('each item says when it last went to zero', by['W']['out_since'] == A.to_local(ago(20), '%Y-%m-%d'),
      by['W'])
check('and how many months that is', by['X']['months_out'] == f'{60 / 30.44:.1f}', by['X'])
check('grouped by months out', {n: m['out_band'] for n, m in by.items()} == {
    'W': 'Under 1 month', 'X': '1 to 3 months', 'U': '1 to 3 months',
    'Y': '6 to 12 months', 'Z': 'Over 12 months', 'V': 'Never in stock on record'},
      {n: m['out_band'] for n, m in by.items()})
check('an item restocked and out again counts from the last time', by['U']['out_since']
      == A.to_local(ago(45), '%Y-%m-%d'), by['U'])
check('in group order, longest out first within a group',
      [m['name'] for m in items] == ['W', 'X', 'U', 'Y', 'Z', 'V'], [m['name'] for m in items])

r = client.post('/reports', data={'report_type': 'out_of_stock_list', 'end_date': today,
                                  'category': 'pharmaceutical'})
page = r.get_data(as_text=True)
check('the report shows the groups with their counts',
      r.status_code == 200 and 'Under 1 month &mdash; 1 item(s)' in page
      and '1 to 3 months &mdash; 2 item(s)' in page and 'Never in stock on record &mdash; 1 item(s)' in page,
      re.findall(r'class="oos-band"><th[^>]*>([^<]*)', page))
check('a summary line counts each group', '<strong>6 to 12 months:</strong> 1' in page)
check('and the table has Out Since and Months Out', '<th>Out Since</th><th>Months Out</th>' in page)
check('an item in stock is not on the list', '<td>Stocked</td>' not in page)
r = client.post('/reports', data={'report_type': 'out_of_stock_list', 'end_date': today,
                                  'category': 'pharmaceutical', 'export': 'csv'})
body = r.get_data(as_text=True)
check('the download carries the group, date and months',
      'Out of Stock For' in body and 'Months Out' in body and 'Over 12 months' in body, body[:200])

print(f'\n{len(PASS)} passed, {len(FAIL)} failed')
raise SystemExit(1 if FAIL else 0)
