"""Stock kept by batch, used first-expiry-first-out (the shop: sales take the
earliest batch).

Asked for as the better answer to "keep the earliest expiry": that rule left
a stale date once the earliest batch was used up. Now each item keeps its
batches; stock going out comes off the batch that expires first (good stock
before expired); and the item's expiry is always its earliest batch on hand,
so it moves forward by itself when a batch runs out.
"""
from _root import ROOT  # the app folder, one up from tests/
import os
os.environ['SECRET_KEY'] = 'k'
os.environ['MONGO_URI'] = 'mongodb://localhost:27017'
import io, re, csv, html as _html
import mongomock, pymongo
from datetime import date, datetime, timezone, timedelta
from uuid import uuid4

_f = mongomock.MongoClient()
pymongo.MongoClient = lambda *a, **k: _f
import app as A
import batches as B
A.get_mongo_client = lambda _client=_f: _client
A.init_db_collections()
from test_support import arm_csrf
db = _f['healing_hub']
meds = db['medications']
txs = db['transactions']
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
         'category': 'Pharmaceutical', 'selling_price': 2.0, 'rx_only': False}
    d.update(kw)
    meds.insert_one(d)


def new_delivery(ref):
    return str(db['deliveries'].insert_one({
        'reference': ref, 'supplier': 'NDSO', 'order_number': 'PO-1', 'invoices': [{'number': ref, 'total': 100}],
        'invoice_number': ref, 'invoice_total': 100.0, 'order_total': 100.0, 'stock_receiver': 'L. Hlaoli',
        'status': 'open', 'opened_at': datetime.utcnow(), 'received_by': 'L. Hlaoli'}).inserted_id)


def receive(did, name, qty, batch, exp):
    return c.post('/receive', data={'action': 'line', 'delivery_id': did, 'med_name': name, 'quantity': str(qty),
                                    'pack_size': '1', 'pack_price': '1', 'batch': batch, 'expiry_date': exp},
                  follow_redirects=True)


def dispense(name, qty):
    """A sale at the till: the shop's way stock goes out."""
    return c.post('/sell', data={'med_names': [name], 'quantities': [str(qty)],
                                 'payment_method': 'Cash', 'amount_tendered': '1000',
                                 'submission_key': uuid4().hex}, follow_redirects=True)


def on_hand(name):
    return {(b['batch'], b['expiry']): b['qty'] for b in B.live(meds.find_one({'name': name}).get('batches') or [])}


item = lambda n: meds.find_one({'name': n})
login()
TODAY = date(2026, 12, 2)

print('\n== The rules, on their own ==')
bl = [{'batch': 'OLD', 'expiry': '2027-01-31', 'qty': 10}, {'batch': 'NEW', 'expiry': '2028-01-31', 'qty': 100},
      {'batch': 'GONE', 'expiry': '2026-01-31', 'qty': 5}]
B.reconcile(bl, 110, TODAY)
check('stock going out comes off the earliest GOOD batch first, not the expired one',
      {b['batch']: b['qty'] for b in bl} == {'OLD': 5, 'NEW': 100, 'GONE': 5}, bl)
B.reconcile(bl, 95, TODAY)
check('a batch used up is kept at zero, and the next one is used', {b['batch']: b['qty'] for b in bl}
      == {'OLD': 0, 'NEW': 90, 'GONE': 5} and bl[0].get('emptied'), bl)
check('the item then shows its earliest batch on hand - here the expired one, until it is written off',
      B.shown(bl) == {'expiry_date': '2026-01-31', 'batch': 'GONE'}, B.shown(bl))
B.reconcile(bl, 0, TODAY)
check('expired stock goes out last', all(b['qty'] == 0 for b in bl), bl)
B.reconcile(bl, 3, TODAY)
check('stock put back with every batch empty goes to the one emptied last', sum(b['qty'] for b in bl) == 3, bl)
bl = [{'batch': 'A', 'expiry': '2027-01-31', 'qty': 2}, {'batch': 'B', 'expiry': '2028-01-31', 'qty': 5}]
B.reconcile(bl, 9, TODAY)
check('stock put back goes to the batch in use', bl[0]['qty'] == 4, bl)
bl = [{'batch': f'X{i}', 'expiry': f'202{7 + i % 3}-01-31', 'qty': 1} for i in range(6)]
B.reconcile(bl, 0, TODAY)
check('only a few empty batches are kept', len(bl) == B.KEEP_EMPTIED, bl)
bl = [{'batch': 'A', 'expiry': '2027-01-31', 'qty': 2}, {'batch': 'B', 'expiry': '2027-01-31', 'qty': 5}]
check('two batches with the same earliest expiry are both named', B.shown(bl)['batch'] == 'A, B')
check('an item with no batch list starts with one: what is on file',
      B.batches_of({'balance': 7, 'batch': 'Q', 'expiry_date': '2027-02-28T00:00:00'})
      == [{'batch': 'Q', 'expiry': '2027-02-28', 'qty': 7}])
check('...and with none when nothing is on hand', B.batches_of({'balance': 0, 'batch': 'Q'}) == [])

print('\n== Receiving builds the batches ==')
med('Paracetamol tabs, 500 mg', batch='P-OLD', expiry_date='2027-03-31', balance=40)
d = new_delivery('INV-1')
receive(d, 'Paracetamol tabs, 500 mg', 100, 'P-NEW', '2028-06-30')
p = item('Paracetamol tabs, 500 mg')
check('a later batch received: the item still shows its earlier one',
      p['expiry_date'] == '2027-03-31' and p['batch'] == 'P-OLD' and p['balance'] == 140, p)
check('both batches are on hand, each with its own quantity',
      on_hand('Paracetamol tabs, 500 mg') == {('P-OLD', '2027-03-31'): 40, ('P-NEW', '2028-06-30'): 100},
      on_hand('Paracetamol tabs, 500 mg'))
receive(d, 'Paracetamol tabs, 500 mg', 20, 'P-NEW', '2028-06-30')
check('the same batch again adds to it', on_hand('Paracetamol tabs, 500 mg')[('P-NEW', '2028-06-30')] == 120)

print('\n== The date moves on by itself, sale by sale ==')
dispense('Paracetamol tabs, 500 mg', 30)
check('a sale takes from the earliest batch', on_hand('Paracetamol tabs, 500 mg')
      == {('P-OLD', '2027-03-31'): 10, ('P-NEW', '2028-06-30'): 120}, on_hand('Paracetamol tabs, 500 mg'))
dispense('Paracetamol tabs, 500 mg', 15)
p = item('Paracetamol tabs, 500 mg')
check('when the earliest batch runs out, the item shows the next one - no correction by hand',
      p['expiry_date'] == '2028-06-30' and p['batch'] == 'P-NEW' and p['balance'] == 115, p)
check('...and the rest came off the next batch', on_hand('Paracetamol tabs, 500 mg') == {('P-NEW', '2028-06-30'): 115})
last = db['sales'].find_one({}, sort=[('_id', -1)])
c.post('/sales/void', data={'receipt_no': last['receipt_no'], 'reason': 'rung up twice'}, follow_redirects=True)
check('a sale voided puts the stock back on the batch in use; the total is exact', item('Paracetamol tabs, 500 mg')['balance'] == 130)
receive(d, 'Paracetamol tabs, 500 mg', 10, 'P-SHORT', '2026-12-31')
p = item('Paracetamol tabs, 500 mg')
check('an earlier batch received: the item shows it', p['expiry_date'] == '2026-12-31' and p['batch'] == 'P-SHORT', p)

print('\n== Receiving, corrected and deleted ==')
med('Zinc tabs, 20 mg', batch='Z-OLD', expiry_date='2026-01-31', balance=0)
receive(d, 'Zinc tabs, 20 mg', 30, 'Z-NEW', '2028-01-31')
z = item('Zinc tabs, 20 mg')
check('an item with no stock takes the new batch', z['expiry_date'] == '2028-01-31' and z['batch'] == 'Z-NEW'
      and on_hand('Zinc tabs, 20 mg') == {('Z-NEW', '2028-01-31'): 30}, z)
zl = txs.find_one({'type': 'receive', 'med_name': 'Zinc tabs, 20 mg'})
c.post(f"/edit-receive/{zl['_id']}", data={'med_name': 'Zinc tabs, 20 mg', 'quantity': '25', 'pack_size': '1',
                                           'pack_price': '1', 'batch': 'Z-NEW2', 'expiry_date': '2028-03-31'},
       follow_redirects=True)
check('a corrected line moves its batch with it', on_hand('Zinc tabs, 20 mg') == {('Z-NEW2', '2028-03-31'): 25}
      and item('Zinc tabs, 20 mg')['expiry_date'] == '2028-03-31', on_hand('Zinc tabs, 20 mg'))
receive(d, 'Zinc tabs, 20 mg', 10, 'Z-3', '2029-01-31')
zl3 = txs.find_one({'type': 'receive', 'med_name': 'Zinc tabs, 20 mg', 'batch': 'Z-3'})
c.post('/delete-receive', data={'receive_id': str(zl3['_id'])}, follow_redirects=True)
check('a line deleted takes its own batch off', on_hand('Zinc tabs, 20 mg') == {('Z-NEW2', '2028-03-31'): 25},
      on_hand('Zinc tabs, 20 mg'))

print('\n== Batch and expiry to come ==')
med('Amoxicillin caps, 500 mg', code='MED-0002', batch='A-1', expiry_date='2027-01-31', balance=5)
d2 = new_delivery('INV-2')
receive(d2, 'Amoxicillin caps, 500 mg', 50, '', '')
a = item('Amoxicillin caps, 500 mg')
check('a line without its details is a batch of its own, still to come',
      any(b.get('pending') and b['qty'] == 50 for b in a['batches']) and a['expiry_date'] == '2027-01-31', a)
r = c.post('/receive', data={'action': 'upload_details', 'delivery_id': d2,
                             'sheet': (io.BytesIO(b'Description,Batch No,Expiry\nMED-0002,A-2,31/08/2028\n'), 'd.csv')},
           content_type='multipart/form-data', follow_redirects=True)
check('the details sheet fills that batch in', on_hand('Amoxicillin caps, 500 mg')
      == {('A-1', '2027-01-31'): 5, ('A-2', '2028-08-31'): 50}, on_hand('Amoxicillin caps, 500 mg'))
dispense('Amoxicillin caps, 500 mg', 5)
check('...and once A-1 is used, the item shows A-2', item('Amoxicillin caps, 500 mg')['expiry_date'] == '2028-08-31')

print('\n== Expired stock ==')
med('Ibuprofen tabs, 400 mg', batch='I-OLD', expiry_date='2025-06-30', balance=8)
receive(d, 'Ibuprofen tabs, 400 mg', 20, 'I-NEW', '2028-02-29')
page = c.get('/reports?report_type=expired_list&end_date=' + date.today().isoformat()).get_data(as_text=True)
check('the expired list offers only the expired batch for writing off',
      re.search(r'name="qty__Ibuprofen tabs, 400 mg"[^>]*value="8"', page) is not None)
check('...and shows the batches on hand', 'I-NEW exp 2028-02-29: 20' in page)
dispense('Ibuprofen tabs, 400 mg', 4)
check('a sale leaves the expired batch alone', on_hand('Ibuprofen tabs, 400 mg')
      == {('I-OLD', '2025-06-30'): 8, ('I-NEW', '2028-02-29'): 16}, on_hand('Ibuprofen tabs, 400 mg'))
c.post('/remove-expired', data={'med_name': 'Ibuprofen tabs, 400 mg', 'quantity': '8',
                                'report_type': 'expired_list'}, follow_redirects=True)
i = item('Ibuprofen tabs, 400 mg')
check('writing it off takes the expired batch, and the item shows the good one',
      on_hand('Ibuprofen tabs, 400 mg') == {('I-NEW', '2028-02-29'): 16} and i['expiry_date'] == '2028-02-29'
      and i['balance'] == 16, i)

print('\n== Correcting a date by hand ==')
c.post('/correct-expiry', data={'med_name': 'Zinc tabs, 20 mg', 'expiry_date': '2028-04-30',
                                'report_type': 'expired_list'}, follow_redirects=True)
check('Correct expiry corrects the earliest batch', on_hand('Zinc tabs, 20 mg') == {('Z-NEW2', '2028-04-30'): 25}
      and item('Zinc tabs, 20 mg')['expiry_date'] == '2028-04-30')
page = c.get('/edit-medication?med_name=' + 'Paracetamol tabs, 500 mg').get_data(as_text=True)
check('Edit Medication lists the batches on hand', 'Batches on hand' in page and 'P-SHORT' in page and 'P-NEW' in page)

print('\n== Counting ==')
med('Cetirizine tabs, 10 mg', batch='C-OLD', expiry_date='2027-05-31', balance=0)
med('Metformin tabs, 500 mg', batch='M-OLD', expiry_date='2027-05-31', balance=50, code='MED-0909')
c.post('/stock-take', data={'action': 'open', 'note': 'check'}, follow_redirects=True)
sid = str(db['stock_takes'].find_one({'status': 'open'})['_id'])


def count(name, counted, exp='', batch=''):
    return c.post('/stock-take', data={'action': 'count', 'stock_take_id': sid, 'med_name': name,
                                       'counted': str(counted), 'expiry_date': exp, 'batch': batch,
                                       'note': ''}, follow_redirects=True)


count('Metformin tabs, 500 mg', 50, '2029-01-31', 'M-NEW')
m = item('Metformin tabs, 500 mg')
check('a later expiry found on the shelf: the older batch is not there, the item moves on',
      m['expiry_date'] == '2029-01-31' and m['batch'] == 'M-NEW'
      and on_hand('Metformin tabs, 500 mg') == {('M-NEW', '2029-01-31'): 50}, m)
line = db['stock_take_counts'].find_one({'med_name': 'Metformin tabs, 500 mg'})
check('the count line records what was counted and the change', line and line.get('expiry_counted') == '2029-01-31'
      and line.get('expiry_before') == '2027-05-31' and line.get('expiry_after') == '2029-01-31', line)
count('Cetirizine tabs, 10 mg', 20, '2028-08-31', 'C-NEW')
ce = item('Cetirizine tabs, 10 mg')
check('counted where there was no stock: the batch found is the one on hand', ce['expiry_date'] == '2028-08-31'
      and ce['batch'] == 'C-NEW' and on_hand('Cetirizine tabs, 10 mg') == {('C-NEW', '2028-08-31'): 20}, ce)

print('\n== The count sheet, a row per batch ==')
med('Omeprazole caps, 20 mg', code='MED-0500', batch='O-1', expiry_date='2027-02-28', balance=10)
receive(d, 'Omeprazole caps, 20 mg', 30, 'O-2', '2028-02-29')
sheet = c.get(f'/stock-take?stock_take_id={sid}&download=sheet&format=csv').data.decode('utf-8-sig')
rows = [r for r in csv.reader(io.StringIO(sheet)) if r and r[1] == 'Omeprazole caps, 20 mg']
check('an item with two batches has a row for each, with its own quantity',
      [(r[2], r[5]) for r in rows] == [('10', 'O-1'), ('30', 'O-2')], rows)
page = c.get(f'/stock-take?stock_take_id={sid}').get_data(as_text=True)
check('the sheet on the page lists the batches under the item', 'O-1 exp 2027-02-28: 10; O-2 exp 2028-02-29: 30' in page)
up = ('Code,Medication,On system,Physical count,Expiry date,Batch\n'
      'MED-0500,"Omeprazole caps, 20 mg",10,4,28/02/2027,O-1\n'
      'MED-0500,"Omeprazole caps, 20 mg",30,25,29/02/2028,O-2\n'
      'MED-0500,"Omeprazole caps, 20 mg",,6,31/03/2029,O-3\n')
r = c.post('/stock-take', data={'action': 'upload_counts', 'stock_take_id': sid,
                                'sheet': (io.BytesIO(up.encode()), 'count.csv')},
           content_type='multipart/form-data', follow_redirects=True)
page = r.get_data(as_text=True)
check('the upload shows the batch counts and their total for checking',
      'counted by batch: O-1 exp 2027-02-28: 4' in page and 'value="35"' in page, banner(page))
r = c.post('/stock-take', data={'action': 'post_uploaded', 'stock_take_id': sid}, follow_redirects=True)
o = item('Omeprazole caps, 20 mg')
check('posted: each batch takes its count, a batch found is added, and the total is their sum',
      on_hand('Omeprazole caps, 20 mg') == {('O-1', '2027-02-28'): 4, ('O-2', '2028-02-29'): 25,
                                            ('O-3', '2029-03-31'): 6} and o['balance'] == 35, on_hand('Omeprazole caps, 20 mg'))
adj = txs.find_one({'type': 'adjustment', 'med_name': 'Omeprazole caps, 20 mg'})
check('the variance is posted to the ledger as before', adj and adj['quantity'] == -5, adj)
line = db['stock_take_counts'].find_one({'med_name': 'Omeprazole caps, 20 mg'})
check('the count line keeps the batch counts', line and len(line.get('batch_counts') or []) == 3, line)

print(f'\n{len(PASS)} passed, {len(FAIL)} failed')
