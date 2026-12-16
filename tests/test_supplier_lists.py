"""Loading a supplier's whole product list, matched to our items, at once.

Asked for, with two suppliers' price lists: their names and item codes for
our items are worked out once and checked in a spreadsheet; loading it here
means their invoices are matched from the first one.
"""
from _root import ROOT  # the app folder, one up from tests/
import os
os.environ['SECRET_KEY'] = 'k'
os.environ['MONGO_URI'] = 'mongodb://localhost:27017'
import io, re, base64, html as _html
import mongomock, pymongo, openpyxl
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


with c.session_transaction() as s:
    s['user'] = {'name': 'Letlotlo Hlaoli', 'login': 'admin', 'role': 'admin'}
    s['last_active'] = datetime.now(timezone.utc).isoformat()
for n in ('Amlodipine tablets, 10 mg', 'Metformin tablets, 500 mg', 'Diclofenac injection, 75 mg'):
    meds.insert_one({'name': n, 'balance': 10, 'schedule': 'not controlled', 'pack_size': 1, 'pack_price': 1.0,
                     'price': 1.0, 'batch': 'B1', 'expiry_date': '2029-01-31', 'category': 'Pharmaceutical'})


def banner(page):
    m = re.search(r'<p class="message[^"]*"[^>]*>(.*?)</p>', page, re.S)
    return _html.unescape(m.group(1)).strip() if m else ''


def workbook():
    wb = openpyxl.Workbook()
    wb.active.title = 'How to check'
    wb.active.append(['Read me first'])
    heads = ['Supplier', 'Supplier code', "Supplier's name", 'Pack', 'Price', 'Our item', 'Use', 'How sure', 'Why']
    ws = wb.create_sheet('Pharma Beyond'); ws.append(heads)
    ws.append(['Pharma Beyond', 'AMLOC10', 'AMLOC TABS 10MG 30', '', 50, 'Amlodipine tablets, 10 mg', 'yes', 'sure', ''])
    ws.append(['Pharma Beyond', 'GLUC05', 'GLUCOPHAGE 500MG TABS 90', '', 80, 'Metformin tablets, 500 mg', 'yes', 'sure', ''])
    ws.append(['Pharma Beyond', 'XX1', 'SOMETHING ELSE', '', 1, 'Metformin tablets, 500 mg', '', 'check', ''])   # not ticked
    ws.append(['Pharma Beyond', 'YY1', 'NOT OURS', '', 1, 'Unknown tablets, 5 mg', 'yes', '', ''])             # not on our list
    ws2 = wb.create_sheet('NDSO'); ws2.append(heads)
    ws2.append(['NDSO', 'DIC004-AMP002-10', 'Diclofenac 75mg/3ml Ampoule 10', '10', 14.24, 'Diclofenac injection, 75 mg', 'yes', 'sure', ''])
    b = io.BytesIO(); wb.save(b)
    return b.getvalue()


print('\n== Load a checked list ==')
data = workbook()
r = c.post('/supplier-lists', data={'action': 'read_list', 'sheet_b64': base64.b64encode(data).decode(),
                                    'sheet_name': 'supplier-matches.xlsx'}, follow_redirects=True)
check('the list is read: only ticked rows on our list', 'Read 3 product(s)' in banner(r.text), banner(r.text))
check('a row naming an item we do not have is shown, not loaded', 'Unknown tablets, 5 mg' in r.text
      and 'is not on our medication list' in r.text)
check('nothing is saved before Save', not meds.find_one({'supplier_codes': {'$exists': True}}))
r = c.post('/supplier-lists', data={'action': 'save_list'}, follow_redirects=True)
check('saved', 'Saved: 3 item code(s) and 3 invoice name(s)' in banner(r.text), banner(r.text))
am = meds.find_one({'name': 'Amlodipine tablets, 10 mg'})
check('the code is kept with the supplier, the name too',
      am['supplier_codes'] == ['PHARMA BEYOND|AMLOC10'] and am['supplier_names'] == ['AMLOC TABS 10MG 30'], am)
check('the page says what is remembered', 'PHARMA BEYOND' in r.text and 'NDSO' in r.text)
check('the Receiving page links here', 'Supplier\nproduct lists' in c.get('/receive').text
      or 'Supplier product lists' in c.get('/receive').text.replace('\n', ' '))

print('\n== Then the invoices match by themselves ==')
did = str(db['deliveries'].insert_one({
    'reference': 'DEL-1', 'supplier': 'Pharma Beyond (Pty) Ltd', 'order_number': 'PO-1', 'invoices': [{'number': 'I1', 'total': 1}],
    'invoice_number': 'I1', 'invoice_total': 1.0, 'order_total': 1.0, 'stock_receiver': 'L. Hlaoli',
    'status': 'open', 'opened_at': datetime.utcnow(), 'received_by': 'L. Hlaoli'}).inserted_id)
inv = ('Item code,Description,Qty,Unit price\n'
       'AMLOC10,AMLOC 10MG TABLETS 30S (NEW PACK),2,50\n'
       ',GLUCOPHAGE 500MG TABS 90,1,80\n')
c.post('/receive', data={'action': 'upload_lines', 'delivery_id': did, 'qty_mode': 'packs',
                         'sheet': (io.BytesIO(inv.encode()), 'inv.csv')}, content_type='multipart/form-data', follow_redirects=True)
rows = (A._draft_get(db, 'admin', 'receive', str(db['deliveries'].find_one({'reference': 'DEL-1'})['_id'])) or {})['rows']
check('by the code, though the supplier is written "(Pty) Ltd" on the delivery and the name changed',
      rows[0]['name'] == 'Amlodipine tablets, 10 mg' and rows[0]['matched'] and not rows[0]['guessed'], rows[0])
check('by the name, with no code on the line', rows[1]['name'] == 'Metformin tablets, 500 mg' and rows[1]['matched'], rows[1])
r = c.post('/supplier-lists', data={'action': 'read_list', 'sheet_b64': base64.b64encode(b'a,b\n1,2\n').decode(),
                                    'sheet_name': 'x.csv'}, follow_redirects=True)
check('a sheet that is not a list of matches says so', 'could not be read' in banner(r.text), banner(r.text))

print(f"\n=========  {len(PASS)} passed, {len(FAIL)} failed  =========")
if FAIL:
    for f in FAIL:
        print('  FAILED:', f)
    raise SystemExit(1)
