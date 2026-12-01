"""'Not found' warnings: counted beside the Audit Log link until resolved.

Asked for: "when there was a not found, show the number in brackets beside
audit log link and have a way to indicate resolved, and resolved should
clear the notifications".
"""
from _root import ROOT  # noqa: F401
import os
os.environ['SECRET_KEY'] = 'test-secret-key'
import mongomock
import pymongo
from datetime import datetime, timezone

_fake = mongomock.MongoClient()
pymongo.MongoClient = lambda *a, **k: _fake
import app as A
A.get_mongo_client = lambda _client=_fake: _client
A.init_db_collections()
from test_support import arm_csrf

db = _fake[A.DB_NAME]
client = A.app.test_client()
arm_csrf(client)
PASS, FAIL = [], []


def check(label, cond, detail=''):
    (PASS if cond else FAIL).append(label)
    print(('  PASS  ' if cond else '  FAIL  ') + label + (('  ->  ' + str(detail)) if detail and not cond else ''))


def login(role='admin', name='Admin User'):
    with client.session_transaction() as s:
        s['user'] = {'name': name, 'login': name.lower(), 'role': role}
        s['last_activity'] = datetime.now(timezone.utc).isoformat()


def warn(kind, msg):
    return db['app_warnings'].insert_one({'timestamp': datetime.utcnow(), 'warning_type': kind,
                                          'message': msg, 'context': {}, 'user': 'Nurse',
                                          'path': '/dispense'}).inserted_id


login()
page = client.get('/dashboard').get_data(as_text=True)
check('with nothing open, the link is plain', '>Audit Log</a>' in page and 'Audit Log <strong>' not in page)
w1 = warn('medication_not_found', 'Medication "Amoxil" not found')
w2 = warn('medication_not_found', 'Medication "Panado" not found')
w3 = warn('transaction_not_found', 'Transaction not found')
warn('insufficient_stock', 'Not enough stock')          # not a "not found": not counted
page = client.get('/dashboard').get_data(as_text=True)
check('the open "not found" warnings show in brackets beside Audit Log',
      'Audit Log <strong>(3)</strong></a>' in page)
check('and the link goes straight to them', 'href="/audit?view=warnings&amp;only=unresolved"' in page)
login('user', 'Nurse')
page = client.get('/dashboard').get_data(as_text=True)
check('non-admins do not see the Audit Log link at all', 'href="/audit' not in page)
login()

page = client.get('/audit?view=warnings&only=unresolved').get_data(as_text=True)
check('the open ones are listed, with a box to tick each',
      page.count('name="warning_id"') == 3 and 'Not enough stock' not in page
      and '3 "not found" warning(s) not yet resolved' in page)
page = client.get('/audit?view=warnings').get_data(as_text=True)
check('all warnings still shows the others', 'Not enough stock' in page and page.count('name="warning_id"') == 3)
check('no Unmark button while nothing is resolved', 'value="unresolve_selected"' not in page)

r = client.post('/audit/resolve', data={'action': 'resolve_selected', 'warning_id': [str(w1)],
                                        'note': 'renamed to Amoxicillin'}, follow_redirects=True)
w = db['app_warnings'].find_one({'_id': w1})
check('ticking one and resolving marks it, with who, when and the note',
      w['resolved'] and w['resolved_by'] == 'Admin User' and w['resolved_at']
      and w['resolution_note'] == 'renamed to Amoxicillin')
body = r.get_data(as_text=True)
check('the count beside the link drops', 'Audit Log <strong>(2)</strong></a>' in body
      and '1 warning(s) marked resolved. 2 still open.' in body)
page = client.get('/audit?view=warnings').get_data(as_text=True)
check('a resolved warning stays on the log, marked', '&#10003; Admin User' in page
      and 'renamed to Amoxicillin' in page)
check('the change is in the audit trail',
      db['audit_log'].count_documents({'target_type': 'app_warning'}) == 1)
r = client.post('/audit/resolve', data={'action': 'resolve_selected'}, follow_redirects=True)
check('resolving with nothing ticked says so', 'Tick the warnings' in r.get_data(as_text=True))
r = client.post('/audit/resolve', data={'action': 'resolve_all'}, follow_redirects=True)
body = r.get_data(as_text=True)
check('Mark All Resolved clears the rest', A._unresolved_not_found_count() == 0
      and 'None left open' in body)
check('and the link is plain again', '>Audit Log</a>' in body and 'Audit Log <strong>' not in body)
check('the insufficient-stock warning is left alone',
      not db['app_warnings'].find_one({'warning_type': 'insufficient_stock'}).get('resolved'))
page = client.get('/audit?view=warnings').get_data(as_text=True)
check('resolved warnings can be ticked, with an Unmark button',
      page.count('name="warning_id"') == 3 and 'value="unresolve_selected"' in page)
r = client.post('/audit/resolve', data={'action': 'unresolve_selected', 'warning_id': [str(w1), str(w2)]},
                follow_redirects=True)
body = r.get_data(as_text=True)
w = db['app_warnings'].find_one({'_id': w1})
check('unmarking reopens them: they count again', A._unresolved_not_found_count() == 2
      and 'Audit Log <strong>(2)</strong></a>' in body and '2 warning(s) reopened' in body)
check('the resolution is cleared, who reopened it kept',
      w['resolved'] is False and 'resolved_by' not in w and 'resolution_note' not in w
      and w['reopened_by'] == 'Admin User')
check('unmarking is in the audit trail', db['audit_log'].count_documents(
    {'target_type': 'app_warning', 'changes': {'$regex': 'unmarked'}}) == 1)
r = client.post('/audit/resolve', data={'action': 'unresolve_selected', 'warning_id': [str(w1)]},
                follow_redirects=True)
check('unmarking an open one does nothing, and says so',
      'Tick resolved warnings to unmark' in r.get_data(as_text=True) and A._unresolved_not_found_count() == 2)
client.post('/audit/resolve', data={'action': 'resolve_all'})
check('and they can be resolved again', A._unresolved_not_found_count() == 0
      and db['app_warnings'].find_one({'_id': w1})['resolved_by'] == 'Admin User')
warn('medication_not_found', 'Medication "New" not found')
check('a new one counts again', 'Audit Log <strong>(1)</strong></a>'
      in client.get('/dashboard').get_data(as_text=True))
login('user', 'Nurse')
r = client.post('/audit/resolve', data={'action': 'resolve_all'})
check('only admins can resolve', A._unresolved_not_found_count() == 1)

print(f'\n{len(PASS)} passed, {len(FAIL)} failed')
raise SystemExit(1 if FAIL else 0)
