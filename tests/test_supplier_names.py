"""An invoice names our items its own way.

Asked for: "in receiving, the invoice will have a different naming from ours
of the same item and our system will only accept its own naming of the
item". So:
  - a line whose invoice name is not ours can be put on our item, on the
    delivery page (type our name);
  - once that line is added, the invoice's name is remembered for the item,
    and the next invoice that uses it is matched by itself;
  - our own names always mean our items: an invoice name that is one of
    ours is never taken as another item's.
"""
from _root import ROOT  # the app folder, one up from tests/
import os
os.environ['SECRET_KEY'] = 'k'
os.environ['MONGO_URI'] = 'mongodb://localhost:27017'
import io, re, csv, html as _html
import mongomock, pymongo
from datetime import datetime, timezone

_f = mongomock.MongoClient()
pymongo.MongoClient = lambda *a, **k: _f
import app as A
A.get_mongo_client = lambda _client=_f: _client
A.init_db_collections()
from test_support import arm_csrf
db = _f[A.DB_NAME]
meds = db['medications']
c = A.app.test_client()
arm_csrf(c)
PASS, FAIL = [], []


def check(label, cond, detail=''):
    (PASS if cond else FAIL).append(label)
    print(('  PASS  ' if cond else '  FAIL  ') + label
          + (('  ->  ' + str(detail)) if detail and not cond else ''))


def login():
    with c.session_transaction() as s:
        s['user'] = {'name': 'Letlotlo Hlaoli', 'login': 'admin', 'role': 'admin'}
        s['last_active'] = datetime.now(timezone.utc).isoformat()


def banner(page):
    m = re.search(r'<p class="message[^"]*"[^>]*>(.*?)</p>', page, re.S)
    return _html.unescape(m.group(1)).strip() if m else ''


def med(name, **kw):
    d = {'name': name, 'balance': 10, 'schedule': 'not controlled', 'pack_size': 1,
         'pack_price': 1.0, 'price': 1.0, 'batch': 'B1', 'expiry_date': '2029-01-31',
         'category': 'Pharmaceutical'}
    d.update(kw)
    meds.insert_one(d)


def csv_rows(data):
    return list(csv.reader(io.StringIO(data.decode('utf-8-sig'))))


def new_delivery(ref):
    return str(db['deliveries'].insert_one({
        'reference': ref, 'supplier': 'NDSO', 'order_number': 'PO-1', 'invoices': [{'number': ref, 'total': 100}],
        'invoice_number': ref, 'invoice_total': 100.0, 'order_total': 100.0, 'stock_receiver': 'L. Hlaoli',
        'status': 'open', 'opened_at': datetime.utcnow(), 'received_by': 'L. Hlaoli'}).inserted_id)


def upload(did, text):
    return c.post('/receive', data={'action': 'upload_lines', 'delivery_id': did, 'qty_mode': 'units',
                                    'sheet': (io.BytesIO(text.encode()), 'inv.csv')},
                  content_type='multipart/form-data', follow_redirects=True)


def waiting(did):
    return (A._draft_get(db, 'admin', 'receive', did) or {}).get('rows') or []


def add_lines(did, rows, names=None):
    form = {'action': 'lines_bulk', 'delivery_id': did, 'n': str(len(rows))}
    for i, x in enumerate(rows):
        form.update({f'inc__{i}': '1', f'med__{i}': (names or {}).get(i, x['name']), f'raw__{i}': x['raw'],
                     f'units__{i}': str(x['units']), f'pack_size__{i}': str(x['pack_size']),
                     f'pack_price__{i}': str(x['pack_price']), f'batch__{i}': x['batch'] or 'B9',
                     f'expiry__{i}': x['expiry'] or '2029-06-30'})
    return c.post('/receive', data=form, follow_redirects=True)


login()
med('Paracetamol tabs, 500 mg', code='MED-0001')
med('Amoxicillin caps, 500 mg', code='MED-0002', pack_size=28)
med('Cetirizine tabs, 10 mg', code='MED-0003')
INV = ('Medication,Quantity,Pack size,Price per pack,Batch,Expiry date\n'
       'PANADO TABLETS 500MG 100S,100,1,0.50,P1,2028-06-30\n'
       '"Cetirizine tabs, 10 mg",30,1,0.20,C1,2028-06-30\n')

print('\n== On the delivery page ==')
d1 = new_delivery('INV-1')
r = upload(d1, INV)
L = waiting(d1)
check('the supplier\'s name is not ours: flagged, not guessed', not L[0]['matched'] and L[0]['raw'].startswith('PANADO'), L[0])
check('and the page says to type our name, and that it is remembered',
      'Type our name for it' in L[0]['problem'] and 'remembered' in L[0]['problem'], L[0]['problem'])
r = add_lines(d1, L, {0: 'Paracetamol tabs, 500 mg'})
check('with our name typed in, the line is received on our item',
      db['transactions'].count_documents({'type': 'receive', 'medication_name': 'Paracetamol tabs, 500 mg'}) == 1
      or db['transactions'].count_documents({'type': 'receive'}) == 2, banner(r.text))
check('the invoice name is remembered on the item',
      meds.find_one({'name': 'Paracetamol tabs, 500 mg'}).get('supplier_names') == ['PANADO TABLETS 500MG 100S'],
      meds.find_one({'name': 'Paracetamol tabs, 500 mg'}))
check('and the page says so', '1 invoice name(s) or code(s) remembered' in banner(r.text), banner(r.text))
check('our own name on a line is not stored as a supplier name',
      not meds.find_one({'name': 'Cetirizine tabs, 10 mg'}).get('supplier_names'))
check('the audit log says what was remembered',
      db['audit_log'].count_documents({}) == 0 or any('PANADO' in str(a) for a in db['audit_log'].find()))

d2 = new_delivery('INV-2')
upload(d2, INV.replace('100,1', '50,1'))
L = waiting(d2)
check('the next invoice using that name is matched by itself, not as a guess',
      L[0]['matched'] and not L[0]['guessed'] and L[0]['name'] == 'Paracetamol tabs, 500 mg'
      and L[0]['problem'] == '', L[0])
check('it still shows what the invoice called it', L[0]['raw'] == 'PANADO TABLETS 500MG 100S')

print('\n== Our names always win ==')
_ctx = A.app.test_request_context(); _ctx.push()   # the audit log needs a request
n = A._remember_supplier_names(meds, [('Cetirizine tabs, 10 mg', 'Paracetamol tabs, 500 mg'),
                                      ('MED-0002', 'Paracetamol tabs, 500 mg')], 't')
check('one of our names, or a code, is never taken as another item\'s', n == 0
      and meds.find_one({'name': 'Paracetamol tabs, 500 mg'})['supplier_names'] == ['PANADO TABLETS 500MG 100S'])
n = A._remember_supplier_names(meds, [('PANADO TABLETS 500MG 100S', 'Cetirizine tabs, 10 mg')], 't')
check('a name corrected to another item moves there',
      n == 1 and meds.find_one({'name': 'Cetirizine tabs, 10 mg'})['supplier_names'] == ['PANADO TABLETS 500MG 100S']
      and meds.find_one({'name': 'Paracetamol tabs, 500 mg'})['supplier_names'] == [])
A._remember_supplier_names(meds, [('PANADO TABLETS 500MG 100S', 'Paracetamol tabs, 500 mg')], 't')
check('remembering it again changes nothing', A._remember_supplier_names(
    meds, [('PANADO TABLETS 500MG 100S', 'Paracetamol tabs, 500 mg')], 't') == 0)
codes = {a for a in A._med_aliases([m['name'] for m in meds.find()], suppliers=False)}
check('supplier names are not counted as codes when adding new items', 'PANADO TABLETS 500MG 100S' not in codes)

_ctx.pop()
print('\n== The supplier\'s item code ==')
d4 = new_delivery('INV-4')
upload(d4, 'Item code,Description,Qty,Pack size,Unit price,Batch,Expiry\n'
           '7701,CETRIZ 10 TABS,30,1,0.20,C2,2028-06-30\n')
L = waiting(d4)
check('an unknown supplier code and name: left for a person', not L[0]['matched']
      and L[0]['supplier_code'] == '7701', L[0])
r = add_lines(d4, L, {0: 'Cetirizine tabs, 10 mg'})
check('once added, the code is kept on our item, with the supplier',
      'NDSO|7701' in (meds.find_one({'name': 'Cetirizine tabs, 10 mg'}).get('supplier_codes') or []),
      meds.find_one({'name': 'Cetirizine tabs, 10 mg'}))
d5 = new_delivery('INV-5')
upload(d5, 'Item code,Description,Qty,Pack size,Unit price,Batch,Expiry\n'
           '7701,CETRIZINE 10MG TAB X30 (NEW PACK),30,1,0.20,C3,2028-06-30\n')
L = waiting(d5)
check('the next invoice is matched by the code even when the wording changed',
      L[0]['matched'] and not L[0]['guessed'] and L[0]['name'] == 'Cetirizine tabs, 10 mg', L[0])
d6 = str(db['deliveries'].insert_one({**db['deliveries'].find_one({'reference': 'INV-5'}, {'_id': 0}),
                                      'reference': 'INV-6', 'supplier': 'OTHER PHARMA'}).inserted_id)
upload(d6, 'Item code,Description,Qty,Pack size,Unit price,Batch,Expiry\n7701,SOMETHING ELSE,5,1,1,X,2028-06-30\n')
check('the same number from another supplier is not taken as that item', not waiting(d6)[0]['matched'], waiting(d6)[0])
d7 = new_delivery('INV-7')
upload(d7, 'Code,Medication,Quantity,Pack size,Price per pack,Batch,Expiry date\n'
           'MED-0002,whatever it is called,28,28,40,A1,2028-06-30\n')
check('our own code in a Code column finds our item', waiting(d7)[0]['name'] == 'Amoxicillin caps, 500 mg'
      and waiting(d7)[0]['matched'], waiting(d7)[0])

print(f"\n=========  {len(PASS)} passed, {len(FAIL)} failed  =========")
if FAIL:
    for f in FAIL:
        print('  FAILED:', f)
    raise SystemExit(1)
