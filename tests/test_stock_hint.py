"""The balance shown under the medication box as an item is typed, on
Write-offs and Receiving (a line, a receipt being edited, and the lines of
an uploaded invoice). From HealthRecords."""
from _root import ROOT  # noqa: F401
import os
os.environ['SECRET_KEY'] = 'k'
os.environ['MONGO_URI'] = 'mongodb://localhost:27017'
import re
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
c = A.app.test_client()
arm_csrf(c)
PASS, FAIL = [], []


def check(label, cond, detail=''):
    (PASS if cond else FAIL).append(label)
    print(('  PASS  ' if cond else '  FAIL  ') + label + (('  ->  ' + str(detail)) if detail and not cond else ''))


with c.session_transaction() as s:
    s['user'] = {'name': 'Letlotlo Hlaoli', 'login': 'admin', 'role': 'admin'}
    s['last_active'] = datetime.now(timezone.utc).isoformat()
db['medications'].insert_one({'name': 'Panacod tabs', 'balance': 40, 'expiry_date': '2030-01-31',
                              'schedule': 'not controlled', 'pack_size': 1, 'price': 1.0})

j = c.get('/api/stock?name=Panacod%20tabs').get_json()
check('the balance comes from /api/stock', j['found'] and j['balance'] == 40, j)

page = c.get('/write-off').get_data(as_text=True)
check('Write-offs has the balance helper', 'input[data-stock]' in page and 'data-stock="out"' in page)

did = str(db['deliveries'].insert_one({
    'reference': 'DEL-1', 'supplier': 'NDSO', 'order_number': 'PO-1', 'invoices': [{'number': 'I1', 'total': 100}],
    'invoice_number': 'I1', 'invoice_total': 100.0, 'order_total': 100.0, 'stock_receiver': 'L. Hlaoli',
    'status': 'open', 'opened_at': datetime.utcnow(), 'received_by': 'L. Hlaoli'}).inserted_id)
page = c.get(f'/receive?delivery_id={did}').get_data(as_text=True)
check('Receive has the balance helper on its line', 'data-stock="in"' in page and 'input[data-stock]' in page)

print(f'\n{len(PASS)} passed, {len(FAIL)} failed')
raise SystemExit(1 if FAIL else 0)
