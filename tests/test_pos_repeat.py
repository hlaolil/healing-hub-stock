"""The same sale sent more than once is rung up once.

Brought over from HealthRecords, where one dispensing form sent again and
again while the page loaded was saved 98 times. Every Point of Sale form now
carries a one-time key, claimed atomically just before the sale is written.
"""
from _root import ROOT  # noqa: F401
import os
os.environ['SECRET_KEY'] = 'k'
os.environ['MONGO_URI'] = 'mongodb://localhost:27017'
import re
import threading
import mongomock
import pymongo
from datetime import datetime, timezone

_f = mongomock.MongoClient()
pymongo.MongoClient = lambda *a, **k: _f
import app as A
A.get_mongo_client = lambda _client=_f: _client
A.init_db_collections()
from test_support import arm_csrf

db = _f[A.DB_NAME]
meds, sales = db['medications'], db['sales']
PASS, FAIL = [], []


def check(label, cond, detail=''):
    (PASS if cond else FAIL).append(label)
    print(('  PASS  ' if cond else '  FAIL  ') + label + (('  ->  ' + str(detail)) if detail and not cond else ''))


def client():
    c = A.app.test_client()
    arm_csrf(c)
    with c.session_transaction() as s:
        s['user'] = {'name': 'Cashier', 'login': 'cash', 'role': 'admin'}
        s['last_active'] = datetime.now(timezone.utc).isoformat()
    return c


meds.insert_one({'name': 'Paracetamol 500mg tabs', 'balance': 1000, 'price': 0.20, 'pack_size': 100,
                 'selling_price': 0.50, 'rx_only': False, 'schedule': 'not controlled'})


def bal():
    return meds.find_one({'name': 'Paracetamol 500mg tabs'})['balance']


c = client()
page = c.get('/sell').get_data(as_text=True)
key = re.search(r'name="submission_key" value="([0-9a-f]{32})"', page)
check('the sale form carries a one-time key', key is not None)
check('a fresh one each time the page is drawn',
      key and key.group(1) not in c.get('/sell').get_data(as_text=True))
key = key.group(1)


def sale(k, cl=None):
    return (cl or c).post('/sell', data={'med_names': ['Paracetamol 500mg tabs'], 'quantities': ['10'],
                                         'payment_method': 'Cash', 'amount_tendered': '10',
                                         'submission_key': k})


r = sale(key)
check('the first send is sold', r.status_code == 302 and sales.count_documents({}) == 1 and bal() == 990)
receipt = sales.find_one()['receipt_no']
for _ in range(4):
    r = sale(key)
check('sent again, nothing more is sold', sales.count_documents({}) == 1 and bal() == 990, bal())
check('the repeat goes to the receipt already made', receipt in r.headers.get('Location', ''),
      r.headers.get('Location'))
check('and is logged', db['app_warnings'].count_documents({'warning_type': 'repeat_submission'}) == 4)
r = c.post('/sell', data={'med_names': ['Paracetamol 500mg tabs'], 'quantities': ['10'],
                          'payment_method': 'Cash', 'amount_tendered': '10', 'submission_key': key},
           follow_redirects=True)
check('the receipt it lands on says the repeat was ignored', 'Already saved' in r.get_data(as_text=True))

k2 = 'ab' * 16
results = []
threads = [threading.Thread(target=lambda: results.append(sale(k2, client()).status_code)) for _ in range(30)]
for t in threads:
    t.start()
for t in threads:
    t.join()
check('30 sends at the same moment: one sale', sales.count_documents({}) == 2 and bal() == 980,
      (sales.count_documents({}), bal()))

r = c.post('/sell', data={'med_names': ['Paracetamol 500mg tabs'], 'quantities': ['5000'],
                          'payment_method': 'Cash', 'submission_key': 'cd' * 16})
check('a refused sale (not enough stock) leaves its key free', r.status_code == 422
      and db['form_submissions'].find_one({'_id': 'sale:' + 'cd' * 16}) is None)
r = c.post('/sell', data={'med_names': ['Paracetamol 500mg tabs'], 'quantities': ['5'],
                          'payment_method': 'Cash', 'amount_tendered': '5', 'submission_key': 'cd' * 16})
check('so the corrected basket can still be sold', r.status_code == 302 and bal() == 975, bal())
r = c.post('/sell', data={'med_names': ['Paracetamol 500mg tabs'], 'quantities': ['1'],
                          'payment_method': 'Cash', 'amount_tendered': '1'})
check('a page with no key (opened before this change) still sells', r.status_code == 302 and bal() == 974)
check('the keys expire on their own', any('expireAfterSeconds' in v
                                          for v in db['form_submissions'].index_information().values()))

print(f'\n{len(PASS)} passed, {len(FAIL)} failed')
raise SystemExit(1 if FAIL else 0)
