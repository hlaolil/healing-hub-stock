"""Posting some lines of an uploaded invoice and coming back for the rest.

Asked for: what happens when I upload, mark a few items and post, wanting
to come back later to post the others? So:
  - the lines left unticked stay waiting after the others are posted, with
    any corrections made to them on the page;
  - the upload is cleared only when nothing is left, or it is discarded;
  - the same sheet uploaded again marks the lines already received on that
    delivery and leaves them unticked, so they are not received twice.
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
db = _f['healing_hub']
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


def add_lines(did, rows):
    form = {'action': 'lines_bulk', 'delivery_id': did, 'n': str(len(rows))}
    for i, x in enumerate(rows):
        form.update({f'inc__{i}': '1', f'med__{i}': x['name'], f'raw__{i}': x['raw'],
                     f'units__{i}': str(x['units']), f'pack_size__{i}': str(x['pack_size']),
                     f'pack_price__{i}': str(x['pack_price']), f'batch__{i}': x['batch'],
                     f'expiry__{i}': x['expiry']})
    return c.post('/receive', data=form, follow_redirects=True)


def details(did, text, name='later.csv'):
    return c.post('/receive', data={'action': 'upload_details', 'delivery_id': did,
                                    'sheet': (io.BytesIO(text.encode()), name)},
                  content_type='multipart/form-data', follow_redirects=True)


txs = db['transactions']
login()
med('Paracetamol tabs, 500 mg', code='MED-0001')
med('Amoxicillin caps, 500 mg', code='MED-0002')
med('Cetirizine tabs, 10 mg', code='MED-0003')
bal = lambda n: meds.find_one({'name': n})['balance']
draft = lambda did: (A._draft_get(db, 'admin', 'receive', did) or {})
SHEET = ('Medication,Quantity,Price per pack,Batch,Expiry\n'
         '"Paracetamol tabs, 500 mg",100,0.50,P1,2028-06-30\n'
         '"Amoxicillin caps, 500 mg",50,1.00,A1,2028-06-30\n'
         '"Cetirizine tabs, 10 mg",30,0.20,C1,2028-06-30\n')


def post(did, ticked, change=None):
    rows = draft(did).get('rows') or []
    form = {'action': 'lines_bulk', 'delivery_id': did, 'n': str(len(rows))}
    for i, x in enumerate(rows):
        form.update({f'med__{i}': x['name'], f'raw__{i}': x['raw'], f'units__{i}': str(x['units']),
                     f'pack_size__{i}': str(x['pack_size']), f'pack_price__{i}': str(x['pack_price']),
                     f'batch__{i}': x['batch'], f'expiry__{i}': x['expiry']})
        if i in ticked:
            form[f'inc__{i}'] = '1'
    form.update(change or {})
    return c.post('/receive', data=form, follow_redirects=True)


print('\n== Post a few, come back for the rest ==')
d1 = new_delivery('INV-1')
upload(d1, SHEET)
r = post(d1, {0, 1}, {'pack_price__2': '0.25', 'batch__2': 'C1-fixed'})
check('the ticked lines are received', bal('Paracetamol tabs, 500 mg') == 110 and bal('Amoxicillin caps, 500 mg') == 60
      and bal('Cetirizine tabs, 10 mg') == 10, banner(r.text))
check('the page says the unticked one is still waiting', '1 line(s) left unticked are still waiting' in banner(r.text))
left = draft(d1).get('rows') or []
check('the unticked line is kept', len(left) == 1 and left[0]['name'] == 'Cetirizine tabs, 10 mg', left)
check('with the corrections made to it on the page', left and left[0]['pack_price'] == '0.25'
      and left[0]['batch'] == 'C1-fixed', left)
page = c.get(f'/receive?delivery_id={d1}').get_data(as_text=True)
check('coming back, the delivery shows it waiting, and how many were added',
      '2 line(s) from this upload are already added' in page and 'name="med__0" value="Cetirizine tabs, 10 mg"' in page)
r = post(d1, {0})
check('posting it later receives it, at the corrected price', bal('Cetirizine tabs, 10 mg') == 40
      and txs.find_one({'med_name': 'Cetirizine tabs, 10 mg'})['pack_price'] == 0.25, banner(r.text))
check('and then the upload is cleared', not draft(d1) and 'still waiting' not in banner(r.text))

print('\n== The same sheet uploaded again ==')
d2 = new_delivery('INV-2')
upload(d2, SHEET)
post(d2, {0, 1})
c.post('/receive', data={'action': 'discard_upload', 'delivery_id': d2})
check('discarding clears the rest', not draft(d2))
r = upload(d2, SHEET)
rows = draft(d2).get('rows') or []
check('the lines already received are recognised and unticked',
      [x.get('already', False) for x in rows] == [True, True, False]
      and [x.get('include', True) for x in rows] == [False, False, True], rows)
check('the page says so', '2 line(s) were already received on this delivery' in banner(r.text)
      and r.text.count('class="up-already"') == 2)
check('and their boxes are not ticked', 'name="inc__0" value="1"\n                       >' in r.text
      or re.search(r'name="inc__0" value="1"\s*>', r.text) is not None, re.findall(r'name="inc__\d" value="1"[^>]*>', r.text))
before = bal('Paracetamol tabs, 500 mg')
post(d2, {2})
check('posting the rest does not receive the first two again', bal('Paracetamol tabs, 500 mg') == before
      and txs.count_documents({'delivery_id': d2}) == 3)
r = upload(d2, SHEET.replace('"Paracetamol tabs, 500 mg",100', '"Paracetamol tabs, 500 mg",120'))
rows = draft(d2).get('rows') or []
check('a line with a different quantity is not taken as already received',
      rows[0].get('already') is None and rows[1].get('already') is True, [x.get('already') for x in rows])

print(f'\n{len(PASS)} passed, {len(FAIL)} failed')
raise SystemExit(1 if FAIL else 0)
