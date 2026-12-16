"""What the changes brought over from HealthRecords need from the shop's
sync with the online copy: a "not found" warning resolved at the shop is
resolved online too, and the Point of Sale's one-time keys stay local."""
from _root import ROOT  # noqa: F401
import os
os.environ['SECRET_KEY'] = 'k'
os.environ.pop('WEBSITE_URL', None)
import mongomock
import pymongo
from datetime import datetime

_f = mongomock.MongoClient()
pymongo.MongoClient = lambda *a, **k: _f
import app as A
A.get_mongo_client = lambda _client=_f: _client
A.init_db_collections()
db = _f[A.DB_NAME]
cloud = mongomock.MongoClient()[A.DB_NAME]
A._cloud_db = lambda: cloud
os.environ['CLOUD_MONGODB_URI'] = 'mongodb://cloud.example'
A.SHOP_MODE = True
PASS, FAIL = [], []


def check(label, cond, detail=''):
    (PASS if cond else FAIL).append(label)
    print(('  PASS  ' if cond else '  FAIL  ') + label + (('  ->  ' + str(detail)) if detail and not cond else ''))


db['medications'].insert_one({'name': 'Item', 'balance': 1, 'price': 1.0})
wid = db['app_warnings'].insert_one({'warning_type': 'medication_not_found', 'message': 'x',
                                     'timestamp': datetime.utcnow()}).inserted_id
db['form_submissions'].insert_one({'_id': 'sale:' + 'ab' * 16, 'at': datetime.utcnow()})
A.upload_to_cloud(db, 'Owner')
check('the open warning reaches the online copy', cloud['app_warnings'].count_documents(A.NOT_FOUND_OPEN) == 1)
check('the sale keys stay on the shop computer', cloud['form_submissions'].count_documents({}) == 0)

db['app_warnings'].update_one({'_id': wid}, {'$set': {'resolved': True, 'resolved_by': 'Owner'}})
A.upload_to_cloud(db, 'Owner')
check('resolved at the shop, resolved online too', cloud['app_warnings'].count_documents(A.NOT_FOUND_OPEN) == 0
      and cloud['app_warnings'].find_one({'_id': wid}).get('resolved') is True)

print(f'\n{len(PASS)} passed, {len(FAIL)} failed')
raise SystemExit(1 if FAIL else 0)
