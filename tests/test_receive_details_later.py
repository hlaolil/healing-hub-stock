"""Receiving without waiting for the batch and expiry.

Asked for: the items and quantities can be generated at once, so they must
go through, "with a flag that expiry dates and batches are yet to be
entered ... just like we did with the not found, only to be resolved later
by the upload of a sheet with more of the info". So:
  - a line with no batch or expiry is received (stock goes on the shelf) and
    flagged, whether added by hand or from an uploaded sheet;
  - the item keeps the batch and expiry it had until the new ones come;
  - a count beside Receiving says how many lines are waiting;
  - uploading a sheet with the batches and expiry dates fills them in and
    clears the flag, even after the delivery is closed.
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

print('\n== An invoice with only items and quantities ==')
d1 = new_delivery('INV-1')
r = upload(d1, 'Medication,Quantity,Price per pack\n'
               '"Paracetamol tabs, 500 mg",100,0.50\n'
               '"Amoxicillin caps, 500 mg",50,1.00\n'
               '"Cetirizine tabs, 10 mg",30,0.20\n')
rows = (A._draft_get(db, 'admin', 'receive', d1) or {}).get('rows') or []
check('read, with no line marked as a problem for lacking batch or expiry',
      len(rows) == 3 and not any(x['problem'] for x in rows), [x['problem'] for x in rows])
check('each says its batch and expiry are to come', all('flagged until' in x['note'] for x in rows))
check('and the page shows it as a note, not an error', 'class="up-later"' in r.text and 'class="up-bad"' not in r.text)
r = add_lines(d1, rows)
check('the lines go through: the stock is on the shelf', bal('Paracetamol tabs, 500 mg') == 110
      and bal('Amoxicillin caps, 500 mg') == 60 and bal('Cetirizine tabs, 10 mg') == 40, banner(r.text))
check('the page says they still need their batch and expiry', '3 still need their batch or expiry' in banner(r.text))
lines = list(txs.find({'type': 'receive', 'delivery_id': d1}))
check('each line is flagged', all(set(l.get('details_pending') or []) == {'batch', 'expiry'} for l in lines))
check('and the item keeps the batch and expiry it had', meds.find_one({'name': 'Paracetamol tabs, 500 mg'})['batch'] == 'B1'
      and meds.find_one({'name': 'Paracetamol tabs, 500 mg'})['expiry_date'] == '2029-01-31')

print('\n== By hand, and the count beside Receiving ==')
r = c.post('/receive', data={'action': 'line', 'delivery_id': d1, 'med_name': 'Cetirizine tabs, 10 mg',
                             'quantity': '10', 'pack_size': '1', 'pack_price': '0.2', 'batch': 'C77',
                             'expiry_date': ''}, follow_redirects=True)
check('a line by hand with a batch but no expiry is received', bal('Cetirizine tabs, 10 mg') == 50, banner(r.text))
check('and says its expiry is still to come', 'expiry is still to come' in banner(r.text))
check('flagged for the expiry only', txs.find_one({'batch': 'C77'})['details_pending'] == ['expiry'])
check('the item keeps the batch of its earliest expiry until this one\'s expiry is known',
      meds.find_one({'name': 'Cetirizine tabs, 10 mg'})['batch'] == 'B1'
      and meds.find_one({'name': 'Cetirizine tabs, 10 mg'})['expiry_date'] == '2029-01-31')
r = c.post('/receive', data={'action': 'line', 'delivery_id': d1, 'med_name': 'Cetirizine tabs, 10 mg',
                             'quantity': '10', 'pack_size': '1', 'pack_price': '0.2', 'batch': '',
                             'expiry_date': '31/02/2028'}, follow_redirects=True)
check('an expiry that is not a date is still refused', bal('Cetirizine tabs, 10 mg') == 50 and 'not a date' in banner(r.text))
page = c.get('/dashboard').get_data(as_text=True)
check('the menu shows the count beside Receiving', 'Receiving <strong>(4)</strong>' in page)
check('leading to them', 'href="/receive?details=pending"' in page)
page = c.get('/receive?details=pending').get_data(as_text=True)
check('the Receiving page lists the delivery with lines waiting',
      'Waiting for batch and expiry (4)' in page and 'INV-1' in page)
page = c.get(f'/receive?delivery_id={d1}').get_data(as_text=True)
check('the delivery shows them, with the upload box', 'name="action" value="upload_details"' in page
      and page.count('class="details-due"') == 7)

print('\n== Closing, then the sheet with the details ==')
c.post('/receive', data={'action': 'close', 'delivery_id': d1}, follow_redirects=True)
check('the delivery closes with details still to come', db['deliveries'].find_one({'reference': 'INV-1'})['status'] != 'open')
r = details(d1, 'Description,Batch No,Expiry\n'
                '"Paracetamol tabs, 500 mg",P-221,30/06/2028\n'
                'MED-0002,,\n'
                '"Cetirizine tabs, 10 mg",C-9,03/2028\n'
                '"Cetirizine tabs, 10 mg",C-10,01/2028\n'
                'Mystery cream 20g,Q1,01/2029\n')
pa = txs.find_one({'delivery_id': d1, 'med_name': 'Paracetamol tabs, 500 mg'})
check('a closed delivery still takes the details', 'now have their batch and expiry' in banner(r.text), banner(r.text))
check('the line is filled in and no longer flagged', pa['batch'] == 'P-221' and pa['expiry_date'] == '2028-06-30'
      and 'details_pending' not in pa, pa)
check('and the item now carries them (its latest receipt)',
      meds.find_one({'name': 'Paracetamol tabs, 500 mg'})['batch'] == 'P-221'
      and meds.find_one({'name': 'Paracetamol tabs, 500 mg'})['expiry_date'] == '2028-06-30')
ce = txs.find_one({'delivery_id': d1, 'med_name': 'Cetirizine tabs, 10 mg', 'quantity': 30})
check('two batches for one line: both kept, with the earlier expiry',
      ce['batch'] == 'C-9, C-10' and ce['expiry_date'] == '2028-01-31' and 'details_pending' not in ce, ce)
c77 = txs.find_one({'batch': 'C77'})
check('a line that had its batch keeps it and gets the expiry',
      c77['batch'] == 'C77' and c77['expiry_date'] == '2028-01-31' and 'details_pending' not in c77, c77)
am = txs.find_one({'delivery_id': d1, 'med_name': 'Amoxicillin caps, 500 mg'})
check('a row with nothing to add leaves its line waiting', am.get('details_pending') == ['batch', 'expiry'])
check('and the page says which are still waiting, and which rows matched nothing',
      'Still waiting: Amoxicillin' in banner(r.text) and 'Mystery cream' in banner(r.text), banner(r.text))
check('the menu count is down to what is left', 'Receiving <strong>(1)</strong>' in c.get('/dashboard').get_data(as_text=True))
check('a correction is recorded on the line', pa['corrections'][-1]['source'] == 'details sheet')
check('and audited', any('batch and expiry added from a sheet' in str(a) for a in db['audit_log'].find({'target_type': 'receive'})))
r = details(d1, 'Item,Batch,Expiry\n"Amoxicillin caps, 500 mg",AM-1,2027-12-31\n')
check('the last one cleared by a second sheet', 'Receiving <strong>' not in c.get('/dashboard').get_data(as_text=True)
      and txs.count_documents(A.DETAILS_PENDING) == 0)
r = details(d1, 'Item,Batch,Expiry\n"Amoxicillin caps, 500 mg",AM-2,2027-12-31\n')
check('nothing waiting: says so, changes nothing', 'No line on INV-1 is waiting' in banner(r.text)
      and txs.find_one({'delivery_id': d1, 'med_name': 'Amoxicillin caps, 500 mg'})['batch'] == 'AM-1')

print('\n== Editing a line ==')
d2 = new_delivery('INV-2')
c.post('/receive', data={'action': 'line', 'delivery_id': d2, 'med_name': 'Amoxicillin caps, 500 mg',
                         'quantity': '5', 'pack_size': '1', 'pack_price': '1', 'batch': '', 'expiry_date': ''})
rx = txs.find_one({'delivery_id': d2})
r = c.post(f"/edit-receive/{rx['_id']}", data={'med_name': 'Amoxicillin caps, 500 mg', 'quantity': '5', 'pack_size': '1',
                                                'pack_price': '1', 'batch': 'AM-5', 'expiry_date': '2027-06-30'},
           follow_redirects=True)
rx = txs.find_one({'_id': rx['_id']})
check('filling in both by editing clears the flag', rx['batch'] == 'AM-5' and 'details_pending' not in rx, rx)

print(f'\n{len(PASS)} passed, {len(FAIL)} failed')
raise SystemExit(1 if FAIL else 0)
