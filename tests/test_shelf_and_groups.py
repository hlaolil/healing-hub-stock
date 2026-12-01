"""Shelf locations and counting some groups at a time.

Brought over from the testing copy (HealthRecords-with-Android), without the
phone: an item can have a shelf location; the count sheet comes in shelf
order with a Location column; a Location filled in on an uploaded sheet is
saved when the counts are posted; and a stock take can be opened for some
of the groups only, with the start page saying when each was last counted.
"""
from _root import ROOT  # noqa: F401
import os
os.environ['SECRET_KEY'] = 'k'
os.environ['MONGO_URI'] = 'mongodb://localhost:27017'
import io
import re
import csv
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
meds = db['medications']
c = A.app.test_client()
arm_csrf(c)
PASS, FAIL = [], []


def check(label, cond, detail=''):
    (PASS if cond else FAIL).append(label)
    print(('  PASS  ' if cond else '  FAIL  ') + label + (('  ->  ' + str(detail)) if detail and not cond else ''))


with c.session_transaction() as s:
    s['user'] = {'name': 'Letlotlo Hlaoli', 'login': 'admin', 'role': 'admin'}
    s['last_active'] = datetime.now(timezone.utc).isoformat()


def med(name, **kw):
    d = {'name': name, 'balance': 10, 'schedule': 'not controlled', 'pack_size': 1, 'pack_price': 1.0,
         'price': 1.0, 'batch': 'B1', 'expiry_date': '2029-01-31', 'category': 'Pharmaceutical'}
    d.update(kw)
    meds.insert_one(d)


med('Amoxicillin caps, 500 mg', location='A10')
med('Paracetamol tabs, 500 mg', location='A2')
med('Zinc tabs, 20 mg')
med('Morphine inj, 10 mg', schedule='controlled', location='C1')

print('\n== Shelf order and the Location column ==')
_ctx = A.app.test_request_context(); _ctx.push()
check('a location is tidied', A._clean_location(' b3 ') == 'B3' and A._clean_location('-') == '')
check('shelf order: A2 before A10, no location last',
      [m['name'] for m in sorted(meds.find({'schedule': 'not controlled'}), key=A._shelf_key)]
      == ['Paracetamol tabs, 500 mg', 'Amoxicillin caps, 500 mg', 'Zinc tabs, 20 mg'])
_ctx.pop()

r = c.post('/stock-take', data={'action': 'open', 'groups_shown': '1', 'groups': ['pharm']},
           follow_redirects=True)
st = db['stock_takes'].find_one({'status': 'open'})
check('a stock take can be opened for some groups only', st and st.get('groups') == ['pharm'], st)
check('and says so', 'opened for pharmaceuticals' in r.get_data(as_text=True).lower()
      or 'opened for' in r.get_data(as_text=True), re.findall(r'opened for[^<.]*', r.get_data(as_text=True)))
sid = str(st['_id'])
page = c.get(f'/stock-take?stock_take_id={sid}').get_data(as_text=True)
check('the page names what is being counted', 'Counting:</strong>' in page)
check('the controlled drug is not on this sheet', 'Morphine' not in page.split('Counting:')[1].split('</form>')[0]
      if 'Counting:' in page else False)
check('the location shows beside the item', 'st-loc">A2<' in page)

r = c.get(f'/stock-take?stock_take_id={sid}&download=sheet&format=csv')
rows = list(csv.reader(io.StringIO(r.data.decode('utf-8-sig'))))
check('the CSV sheet has a Location column', rows[0][-1] == 'Location', rows[0])
check('in shelf order, only the groups counted', [x[1] for x in rows[1:]]
      == ['Paracetamol tabs, 500 mg', 'Amoxicillin caps, 500 mg', 'Zinc tabs, 20 mg'], rows)
r = c.get(f'/stock-take?stock_take_id={sid}&download=sheet')
check('the Excel sheet downloads too', r.status_code == 200 and r.data[:2] == b'PK')

print('\n== An uploaded sheet with locations ==')
sheet = ('Medication,Physical count,Location\n'
         'Zinc tabs 20 mg,10,b7\n'
         '"Paracetamol tabs, 500 mg",,A2\n'
         '"Amoxicillin caps, 500 mg",,A11\n'
         '"Morphine inj, 10 mg",5,C1\n')
r = c.post('/stock-take', data={'action': 'upload_counts', 'stock_take_id': sid,
                                'sheet': (io.BytesIO(sheet.encode()), 'counts.csv')},
           content_type='multipart/form-data', follow_redirects=True)
text = r.get_data(as_text=True)
check('a row from a group not being counted is left out, and said',
      'Not in the groups this stock take covers' in text and 'Morphine' in text, text[:300])
d = A._draft_get(db, 'admin', 'stock_take', sid)
by = {x['name']: x for x in d['rows']}
check('a location on file sent back unchanged is not an entry', 'Paracetamol tabs, 500 mg' not in by, by.keys())
check('a changed location alone is an entry', by.get('Amoxicillin caps, 500 mg', {}).get('location') == 'A11', by)
r = c.post('/stock-take', data={'action': 'post_uploaded', 'stock_take_id': sid}, follow_redirects=True)
text = r.get_data(as_text=True)
check('posting saves the locations', meds.find_one({'name': 'Zinc tabs, 20 mg'}).get('location') == 'B7'
      and meds.find_one({'name': 'Amoxicillin caps, 500 mg'}).get('location') == 'A11', text[:400])
check('and says so', 'Shelf location saved for 2 item(s)' in text)
check('the count was posted', db['stock_take_counts'].find_one({'med_name': 'Zinc tabs, 20 mg'})['counted'] == 10)
check('the controlled drug was not touched', meds.find_one({'name': 'Morphine inj, 10 mg'})['balance'] == 10)

print('\n== The start page ==')
c.post('/stock-take', data={'action': 'close', 'stock_take_id': sid}, follow_redirects=True)
page = c.get('/stock-take').get_data(as_text=True)
check('each group says when it was last counted', 'last counted' in page and 'never counted' in page)
check('the list of stock takes shows the groups', '<td>Pharmaceuticals</td>' in page
      or re.search(r'<td>[^<]*Pharm[^<]*</td>', page) is not None)

print('\n== Edit Medication ==')
page = c.get('/edit-medication?med_name=Zinc+tabs%2C+20+mg').get_data(as_text=True)
check('the edit page has a Shelf Location box', 'name="location"' in page)

print(f'\n{len(PASS)} passed, {len(FAIL)} failed')
raise SystemExit(1 if FAIL else 0)
