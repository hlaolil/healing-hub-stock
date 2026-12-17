"""Correcting a receive line.

Asked: "why is it that edit receive has schedule instead of pack size?" The
edit form had been left behind when receiving moved to deliveries. Beyond the
schedule box it re-dated the receipt to the day of the edit, took the old
quantity off the shelf before checking the form, created a new medication
from a mistyped name, let a line's supplier and invoice drift from its
delivery, and kept no audit record. These checks hold it to the add-line rules.
"""
from _root import ROOT  # the app folder, one up from tests/
import os
os.environ['SECRET_KEY'] = 'k'
os.environ['MONGO_URI'] = 'mongodb://localhost:27017'
import mongomock, pymongo
from datetime import datetime, timezone

_f = mongomock.MongoClient()
pymongo.MongoClient = lambda *a, **k: _f
import app as A
A.get_mongo_client = lambda _client=_f: _client
A.init_db_collections()
from test_support import arm_csrf
db = _f['healing_hub']
meds, txs, dels, audit = db['medications'], db['transactions'], db['deliveries'], db['audit_log']
c = A.app.test_client()
arm_csrf(c)
PASS, FAIL = [], []


def check(label, cond, detail=''):
    (PASS if cond else FAIL).append(label)
    print(('  PASS  ' if cond else '  FAIL  ') + label
          + (('  ->  ' + detail) if detail and not cond else ''))


with c.session_transaction() as s:
    s['user'] = {'name': 'Letlotlo Hlaoli', 'login': 'admin', 'role': 'admin'}
    s['last_active'] = datetime.now(timezone.utc).isoformat()

SEPT = datetime(2026, 9, 14, 9, 30)


def reset():
    for col in ('medications', 'transactions', 'deliveries', 'audit_log'):
        db[col].delete_many({})
    meds.insert_many([
        {'name': 'Amoxicillin caps, 500 mg', 'balance': 300, 'schedule': 'not controlled',
         'price': 0.5, 'pack_size': 100, 'pack_price': 50.0, 'batch': 'A1', 'expiry_date': '2028-01-31'},
        {'name': 'Morphine tabs, 10mg', 'balance': 40, 'schedule': 'controlled',
         'price': 2.0, 'pack_size': 10, 'pack_price': 20.0, 'batch': 'M1', 'expiry_date': '2027-06-30'},
    ])
    d = dels.insert_one({'reference': 'DEL-0914', 'supplier': 'NDSO', 'order_number': 'PO-77',
                         'invoice_number': 'INV-9', 'invoice_total': 50.0, 'order_total': 50.0,
                         'stock_receiver': 'L. Hlaoli', 'status': 'closed',
                         'opened_at': SEPT, 'received_by': 'L. Hlaoli'}).inserted_id
    rid = txs.insert_one({'type': 'receive', 'med_name': 'Amoxicillin caps, 500 mg', 'quantity': 100,
                          'batch': 'A1', 'price': 0.5, 'pack_size': 100, 'pack_price': 50.0,
                          'line_value': 50.0, 'expiry_date': '2028-01-31', 'schedule': 'not controlled',
                          'stock_receiver': 'L. Hlaoli', 'order_number': 'PO-77', 'supplier': 'NDSO',
                          'invoice_number': 'INV-9', 'delivery_id': str(d),
                          'delivery_reference': 'DEL-0914', 'user': 'L. Hlaoli',
                          'timestamp': SEPT}).inserted_id
    return str(rid)


def bal(n):
    return meds.find_one({'name': n})['balance']


def save(rid, **kw):
    data = {'med_name': 'Amoxicillin caps, 500 mg', 'quantity': '100', 'pack_size': '100',
            'pack_price': '50.00', 'batch': 'A1', 'expiry_date': '2028-01-31'}
    data.update({k: str(v) for k, v in kw.items()})
    return c.post(f'/edit-receive/{rid}', data=data, follow_redirects=True)


print('\n--- 1. The form matches Add a Line ---')
rid = reset()
page = c.get(f'/edit-receive/{rid}').data.decode()
form = page[page.index('Correct a Receive Line'):page.index('</form>', page.index('Correct a Receive Line'))]
check('it asks for pack size and price per pack', 'name="pack_size"' in form and 'name="pack_price"' in form)
check('filled in from the line', 'value="100" required' in form and 'value="50.00"' in form)
check('it no longer asks for a schedule', 'name="schedule"' not in form)
check('nor for a price per unit', 'name="price"' not in form)
check("a delivery line shows its delivery's details instead of boxes for them",
      'DEL-0914' in page and 'name="supplier"' not in form and 'name="invoice_number"' not in form)

print('\n--- 2. A correction ---')
r = save(rid, quantity=200, pack_price='48.00', batch='A2')
t = txs.find_one({'type': 'receive'})
check('the quantity is corrected and the shelf follows', t['quantity'] == 200 and bal('Amoxicillin caps, 500 mg') == 400)
check('the unit price is worked out from the pack', abs(t['price'] - 0.48) < 1e-9 and abs(t['line_value'] - 96.0) < 1e-9)
check('the date received is kept, not moved to today', t['timestamp'] == SEPT, str(t['timestamp']))
check('who received it is kept', t['user'] == 'L. Hlaoli' and t['edited_by'] == 'Letlotlo Hlaoli')
check('the old values are kept with the line',
      t['corrections'][-1]['changes']['quantity'] == {'from': 100, 'to': 200}
      and t['corrections'][-1]['changes']['batch'] == {'from': 'A1', 'to': 'A2'})
check('and it is in the audit log', audit.find_one({'target_id': 'DEL-0914', 'action': 'UPDATE'}) is not None)
check('the page says it was saved', 'corrected successfully' in r.data.decode())
check('the delivery details are unchanged', t['supplier'] == 'NDSO' and t['invoice_number'] == 'INV-9')
m = meds.find_one({'name': 'Amoxicillin caps, 500 mg'})
# By batch: the 200 of A1 not on this line stay on hand, with the same expiry,
# so both batches are named.
check("as the item's latest receipt, its batch and price on file follow", m['batch'] == 'A1, A2' and m['pack_price'] == 48.0,
      m.get('batch'))
check('the schedule stays as the medication has it', t['schedule'] == 'not controlled')

print('\n--- 3. Nothing moves when the form is wrong ---')
rid = reset()
for bad, why in [({'quantity': ''}, 'blank quantity'), ({'quantity': 'ten'}, 'quantity in words'),
                 ({'pack_price': ''}, 'no pack price'), ({'expiry_date': '31/06/2027'}, 'bad date'),
                 ({'med_name': 'Amoxicilin caps'}, 'mistyped medication')]:
    r = save(rid, **bad)
    check(f'{why}: refused, and the shelf is untouched',
          bal('Amoxicillin caps, 500 mg') == 300 and txs.find_one({'type': 'receive'})['quantity'] == 100
          and 'Nothing was changed' in r.data.decode(), why)
check('a mistyped name never creates a medication', meds.count_documents({}) == 2)

print('\n--- 4. Moving a line to the right item ---')
rid = reset()
save(rid, med_name='Morphine tabs, 10mg', quantity=100, pack_size=10, pack_price='20.00')
check('the stock leaves the wrong item and lands on the right one',
      bal('Amoxicillin caps, 500 mg') == 200 and bal('Morphine tabs, 10mg') == 140)
check("the line takes the right item's schedule", txs.find_one({'type': 'receive'})['schedule'] == 'controlled')
rid = reset()
meds.update_one({'name': 'Amoxicillin caps, 500 mg'}, {'$set': {'balance': 30}})
r = save(rid, quantity=10)
check('a correction cannot take the shelf below zero',
      bal('Amoxicillin caps, 500 mg') == 30 and 'Nothing was changed' in r.data.decode())

print('\n--- 5. An older line ---')
rid = reset()
txs.insert_one({'type': 'receive', 'med_name': 'Amoxicillin caps, 500 mg', 'quantity': 50, 'batch': 'A9',
                'price': 0.6, 'pack_size': 100, 'pack_price': 60.0, 'expiry_date': '2029-01-31',
                'timestamp': datetime(2026, 10, 20)})
meds.update_one({'name': 'Amoxicillin caps, 500 mg'}, {'$set': {'batch': 'A9', 'pack_price': 60.0}})
save(rid, batch='A1-corrected')
m = meds.find_one({'name': 'Amoxicillin caps, 500 mg'})
check('correcting an old receipt does not put its batch back on file as current',
      m['batch'].split(', ')[0] == 'A9', m.get('batch'))

print('\n--- 6. A line from before deliveries ---')
reset()
lid = str(txs.insert_one({'type': 'receive', 'med_name': 'Morphine tabs, 10mg', 'quantity': 20,
                          'batch': 'M0', 'price': 2.0, 'expiry_date': '2027-01-31', 'schedule': 'controlled',
                          'stock_receiver': 'X', 'order_number': 'O1', 'supplier': 'S1',
                          'invoice_number': 'I1', 'timestamp': datetime(2025, 3, 1)}).inserted_id)
page = c.get(f'/edit-receive/{lid}').data.decode()
check('it keeps its own supplier and invoice boxes', 'name="supplier"' in page and 'name="invoice_number"' in page)
check('its price per pack is worked out from the old unit price', 'value="2.00"' in page)
c.post(f'/edit-receive/{lid}', data={'med_name': 'Morphine tabs, 10mg', 'quantity': '20', 'pack_size': '1',
       'pack_price': '2.00', 'batch': 'M0', 'expiry_date': '2027-01-31', 'stock_receiver': 'X',
       'order_number': 'O1', 'supplier': 'S2', 'invoice_number': 'I1'})
check('and they can be corrected', txs.find_one({'_id': A.ObjectId(lid)})['supplier'] == 'S2')

print('\n--- 7. A half-typed delivery line in the same tab ---')
# Asked: "there is something wrong with edit receive". The delivery page's
# draft code took any form with a medication box, so the line being corrected
# was filled with a half-typed line from earlier, and the correction was kept
# as a draft for the next delivery. Run the page's own script to see.
import re as _re, json as _json, subprocess as _sp, shutil as _sh
rid = reset()
page = c.get(f'/edit-receive/{rid}').data.decode()
script = next((x for x in _re.findall(r'<script>(.*?)</script>', page, _re.S)
               if 'delivery-line-draft' in x), None)
check('the edit page says it is correcting, not adding', 'var LINE_EDITING = true;' in page)
node = _sh.which('node')
if script and node:
    stub = r"""
const store = {'delivery-line-draft': JSON.stringify({med_name: 'Morphine tabs, 10mg',
  quantity: '7', pack_size: '10', pack_price: '20', batch: 'DRAFT', expiry_date: '2030-01-01'})};
global.sessionStorage = {getItem: k => (k in store ? store[k] : null),
  setItem: (k, v) => { store[k] = String(v); }, removeItem: k => { delete store[k]; }};
const listeners = [];
const form = {querySelector: s => { const m = s.match(/name="([a-z_]+)"/); return m ? (inputs[m[1]] || null) : null; },
              addEventListener: (e, f) => listeners.push(f)};
const inputs = {};
for (const [k, v] of Object.entries({med_name: 'Amoxicillin caps, 500 mg', quantity: '100',
     pack_size: '100', pack_price: '50.00', batch: 'A1', expiry_date: '2028-01-31'}))
  inputs[k] = {value: v, defaultValue: v, dataset: {}, style: {}, closest: () => form, addEventListener() {}};
let ready = null;
global.document = {getElementById: id => id === 'med_name' ? inputs.med_name
                     : id === 'med_suggestions' ? {options: [], appendChild() {}} : null,
  querySelector: s => form.querySelector(s), querySelectorAll: s => { const e = form.querySelector(s); return e ? [e] : []; },
  createElement: () => ({style: {}}), addEventListener: (e, f) => { if (e === 'DOMContentLoaded') ready = f; }};
global.getMedicationOptions = async () => [];
global.fetch = async () => ({ok: true, json: async () => ({})});
""" + script + r"""
ready().then(() => {
  inputs.quantity.value = '90';
  listeners.forEach(f => f());
  console.log(JSON.stringify({med: inputs.med_name.value, qty: inputs.quantity.value,
    batch: inputs.batch.value, draft: store['delivery-line-draft']}));
});
"""
    r = _sp.run([node, '-e', stub], capture_output=True, text=True, timeout=60)
    out = _json.loads(r.stdout.strip().splitlines()[-1]) if r.stdout.strip() else None
    check('the script runs', out is not None, r.stderr[:300])
    if out:
        check('the line keeps its own medication', out['med'] == 'Amoxicillin caps, 500 mg', str(out))
        check('and its own batch', out['batch'] == 'A1', str(out))
        check('the correction is not kept as a delivery draft',
              'DRAFT' in (out['draft'] or ''), str(out))
else:
    check('the draft script is on the page and node is available', False,
          f'script={script is not None} node={node}')
r = c.post(f'/edit-receive/{reset()}', data={
    'med_name': 'Amoxicillin caps, 500 mg', 'quantity': '100', 'pack_size': '100',
    'pack_price': '50.00', 'batch': 'A1', 'expiry_date': '2028-01-31'})
check('a delivery line goes back to its delivery', 'delivery_id=' in r.headers.get('Location', ''))
legacy = str(txs.insert_one({'type': 'receive', 'med_name': 'Amoxicillin caps, 500 mg', 'quantity': 5,
                             'batch': 'Z', 'price': 0.5, 'expiry_date': '2028-01-31', 'supplier': 'S',
                             'order_number': 'O', 'invoice_number': 'I', 'stock_receiver': 'R',
                             'user': 'x', 'timestamp': SEPT}).inserted_id)
r = c.post(f'/edit-receive/{legacy}', data={
    'med_name': 'Amoxicillin caps, 500 mg', 'quantity': '5', 'pack_size': '1', 'pack_price': '0.5',
    'batch': 'Z', 'expiry_date': '2028-01-31', 'start_date': '2026-09-01', 'search': 'Amox'})
check('saving goes back to the same filtered list',
      'start_date=2026-09-01' in r.headers.get('Location', '')
      and 'search=Amox' in r.headers.get('Location', ''), r.headers.get('Location', ''))

print(f"\n=========  {len(PASS)} passed, {len(FAIL)} failed  =========")
if FAIL:
    for f in FAIL:
        print('  FAILED:', f)
