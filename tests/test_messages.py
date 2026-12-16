"""Messages: refill reminders and promotions, sent from the pharmacy's own WhatsApp.

The app prepares every message; a person opens each one and presses Send.
Offers go only to customers who said yes to them.
"""
from _root import ROOT  # the app folder, one up from tests/
import os
os.environ['SECRET_KEY'] = 'k'
os.environ.pop('WEBSITE_URL', None)
import mongomock, pymongo
from datetime import datetime, timezone, timedelta
from urllib.parse import unquote

_f = mongomock.MongoClient()
pymongo.MongoClient = lambda *a, **k: _f
import app as A
A.get_mongo_client = lambda _client=_f: _client
A.init_db_collections()
db = _f['healing_hub']
A.SHOP_MODE = True          # the shop computer: sales never wait for the website
c = A.app.test_client()
from test_support import arm_csrf
arm_csrf(c)
PASS, FAIL = [], []


def check(label, cond, detail=''):
    (PASS if cond else FAIL).append(label)
    print(('  PASS  ' if cond else '  FAIL  ') + label
          + (('  ->  ' + str(detail)) if detail and not cond else ''))


def login(role='admin', name='Letlotlo Hlaoli'):
    with c.session_transaction() as s:
        s['user'] = {'name': name, 'login': 'a', 'role': role}
        s['last_active'] = datetime.now(timezone.utc).isoformat()


def reset():
    for col in db.list_collection_names():
        db[col].delete_many({})
    db['medications'].insert_one(
        {'name': 'Vitamin C 1000mg', 'balance': 100, 'price': 2.00, 'pack_size': 10,
         'selling_price': 4.50, 'rx_only': False, 'schedule': 'not controlled'})


def sell(**extra):
    data = {'med_names': ['Vitamin C 1000mg'], 'quantities': ['1'],
            'payment_method': 'Cash', 'amount_tendered': '10'}
    data.update(extra)
    return c.post('/sell', data=data, follow_redirects=True)


def banner(r):
    import re
    m = re.search(r'<p class="message[^"]*">(.*?)</p>', r.get_data(as_text=True), re.S)
    return m.group(1) if m else ''


def customer(phone):
    return db['customers'].find_one({'phone': phone}) or {}


today = A.local_now().date()

print('\n--- 1. The till asks, and only a yes adds the customer ---')
reset(); login(role='employee', name='Cashier Mpho')
r = sell(customer='Palesa Mokoena', offers_opt_in='on')
check('a yes with no number is refused, and nothing is sold',
      'WhatsApp number' in banner(r) and db['sales'].count_documents({}) == 0, banner(r))
r = sell(customer='Palesa Mokoena', offers_opt_in='on', offers_phone='58 111 111')
check('a yes with a number sells and says so',
      db['sales'].count_documents({}) == 1 and 'offers list' in r.get_data(as_text=True))
p = customer('26658111111')
check('the customer is kept by their full WhatsApp number', p.get('offers') is True
      and p.get('name') == 'Palesa Mokoena' and p.get('offers_source') == 'till', p)
check('and who recorded the yes', p.get('offers_by') == 'Cashier Mpho', p)
sell(customer='Thabo Lebona', offers_phone='58222222')
check('a number without the tick adds nobody', not customer('26658222222'))

print('\n--- 2. Refill reminders waiting to be sent ---')


def chronic(receipt, name, phone, sold_on, days, **more):
    db['sales'].insert_one({'receipt_no': receipt, 'status': 'completed', 'total': 50,
                            'timestamp': datetime.now(timezone.utc).replace(tzinfo=None),
                            'reminder': {'name': name, 'phone': phone, 'email': None,
                                         'days_supply': days, 'sold_on': sold_on.strftime('%Y-%m-%d'),
                                         'status': 'pending', **more}})


chronic('R1', 'Lineo Ramoso', '58333333', today - timedelta(days=28), 30)
chronic('R2', 'Kabelo Sello', '58444444', today - timedelta(days=40), 30,
        whatsapp_at=datetime.utcnow(), whatsapp_by='Cashier Mpho')
chronic('R3', 'Nthabiseng', '', today - timedelta(days=29), 30)
page = c.get('/messages').get_data(as_text=True)
check('staff can open Messages, and it is in the navigation',
      'Refill reminders ready to send (1)' in page and 'href="/messages"' in page)
check('a reminder not yet sent is ready', 'Lineo Ramoso' in page)
check('one already sent is not', 'Kabelo Sello' not in page)
check('nor one with no number, which needs a phone call', 'Nthabiseng' not in page)
resp = c.post('/refills/whatsapp', data={'receipt_no': 'R1'})
check('Send opens WhatsApp with the reminder', resp.headers['Location'].startswith('https://wa.me/26658333333'))
check('and it leaves the list', 'Lineo Ramoso' not in c.get('/messages').get_data(as_text=True))

print('\n--- 3. Preparing a promotion ---')
r = c.post('/messages', data={'action': 'prepare', 'title': 'Vitamins', 'body': 'x'}, follow_redirects=True)
check('staff who are not admins cannot prepare one',
      'Only an admin' in banner(r) and db['promotions'].count_documents({}) == 0, banner(r))
login()
r = c.post('/messages', data={'action': 'add_customer', 'name': 'Mpho', 'phone': '58555555'},
           follow_redirects=True)
check('a customer is not added without their yes', not customer('26658555555') and 'agreed' in banner(r))
c.post('/messages', data={'action': 'add_customer', 'name': 'Mpho Nkosi', 'phone': '+266 5855 5555',
                          'agreed': 'on'}, follow_redirects=True)
check('with it, an admin can add one', customer('26658555555').get('offers') is True
      and customer('26658555555').get('offers_source') == 'staff')
r = c.post('/messages', data={'action': 'add_customer', 'phone': '123', 'agreed': 'on'}, follow_redirects=True)
check('a number that is not a phone number is refused', 'does not look right' in banner(r), banner(r))
r = c.post('/messages', data={'action': 'prepare', 'title': '', 'body': 'Hello'}, follow_redirects=True)
check('a promotion needs a title', db['promotions'].count_documents({}) == 0 and 'title' in banner(r))
r = c.post('/messages', data={'action': 'prepare', 'title': 'Long', 'body': 'x' * 701}, follow_redirects=True)
check('and a message of sensible length', db['promotions'].count_documents({}) == 0 and '700' in banner(r))
r = c.post('/messages', data={'action': 'prepare', 'title': 'December vitamins',
                              'body': 'Dumela {name}, all vitamins are 10% off this week!'},
           follow_redirects=True)
pr = db['promotions'].find_one()
check('one message is prepared per customer who said yes',
      pr and sorted(x['phone'] for x in pr['recipients']) == ['26658111111', '26658555555'], pr)
check('and nothing is sent', all(x['sent_at'] is None for x in pr['recipients'])
      and 'Nothing has been sent' in banner(r), banner(r))
page = c.get('/messages').get_data(as_text=True)
check('the page shows the message as a customer will read it',
      'Dumela Mpho, all vitamins are 10% off this week!' in page or
      'Dumela Palesa, all vitamins are 10% off this week!' in page)
check('with the way to stop', A.PROMO_FOOTER in page)
check('and a Send button for each customer', page.count('action="/messages/send"') == 2)

print('\n--- 4. Sending, one by one ---')
login(role='employee', name='Cashier Mpho')
resp = c.post('/messages/send', data={'promo_id': str(pr['_id']), 'phone': '26658111111'})
loc = resp.headers.get('Location', '')
text = unquote(loc.split('text=', 1)[-1])
check('Send opens WhatsApp for that customer', loc.startswith('https://wa.me/26658111111?text='), loc)
check('with their first name in it', text.startswith('Dumela Palesa, all vitamins'), text)
check('and the way to stop at the end', text.endswith(A.PROMO_FOOTER), text)
rec = {x['phone']: x for x in db['promotions'].find_one()['recipients']}
check('it is marked sent, and by whom',
      rec['26658111111']['sent_at'] and rec['26658111111']['sent_by'] == 'Cashier Mpho')
page = c.get('/messages').get_data(as_text=True)
check('it leaves the list, and the count moves on', '1 of 2 sent' in page
      and page.count('action="/messages/send"') == 1)
check('a message without {name} still greets the customer by name',
      A.promo_text('Flu season: see us.', 'Lerato Mo') == 'Dumela Lerato, Flu season: see us.\n\n' + A.PROMO_FOOTER)
check('and with no name on file it reads cleanly',
      A.promo_text('Dumela {name}, hi.', '').startswith('Dumela, hi.'))

print('\n--- 5. Asked to stop ---')
c.post('/messages', data={'action': 'stop', 'phone': '58555555'}, follow_redirects=True)
check('the customer is off the offers list', customer('26658555555').get('offers') is False
      and customer('26658555555').get('opted_out_by') == 'Cashier Mpho')
rec = {x['phone']: x for x in db['promotions'].find_one()['recipients']}
check('their waiting message is taken off', rec['26658555555']['stopped'] is True)
check('the one already sent is left as it was', not rec['26658111111'].get('stopped'))
resp = c.post('/messages/send', data={'promo_id': str(pr['_id']), 'phone': '26658555555'},
              follow_redirects=True)
check('and it cannot be sent any more', 'no longer waiting' in banner(resp), banner(resp))
login()
c.post('/messages', data={'action': 'prepare', 'title': 'January', 'body': 'New year offers.'})
jan = db['promotions'].find_one({'title': 'January'})
check('the next promotion leaves them out', [x['phone'] for x in jan['recipients']] == ['26658111111'])
sell(customer='Mpho Nkosi', offers_opt_in='on', offers_phone='58555555')
check('saying yes again at the till puts them back',
      customer('26658555555').get('offers') is True and 'opted_out_at' not in customer('26658555555'))

print('\n--- 6. Closing a promotion ---')
login(role='employee', name='Cashier Mpho')
c.post('/messages', data={'action': 'close', 'promo_id': str(jan['_id'])}, follow_redirects=True)
check('only an admin can close one', db['promotions'].find_one({'_id': jan['_id']})['status'] == 'open')
login()
c.post('/messages', data={'action': 'close', 'promo_id': str(jan['_id'])}, follow_redirects=True)
check('an admin can', db['promotions'].find_one({'_id': jan['_id']})['status'] == 'closed')
resp = c.post('/messages/send', data={'promo_id': str(jan['_id']), 'phone': '26658111111'},
              follow_redirects=True)
check('and what was not sent stays unsent', 'no longer waiting' in banner(resp)
      and 'January' not in c.get('/messages').get_data(as_text=True))

print('\n--- 7. The online copy, while the shop is in charge ---')
A.READ_ONLY = True
check('nothing can be marked sent', c.post('/messages/send', data={'promo_id': str(pr['_id']),
                                                                   'phone': '26658111111'}).status_code == 403)
check('nor a customer added', c.post('/messages', data={'action': 'add_customer', 'phone': '58666666',
                                                        'agreed': 'on'}).status_code == 403
      and not customer('26658666666'))
check('but the page can still be read', c.get('/messages').status_code == 200)
A.READ_ONLY = False
check('customers and promotions go up with the rest of the shop\'s records',
      'customers' not in A.NOT_COPIED and 'promotions' not in A.NOT_COPIED)

print(f'\n=========  {len(PASS)} passed, {len(FAIL)} failed  =========')
for f in FAIL:
    print('  FAILED: ' + f)
raise SystemExit(1 if FAIL else 0)
