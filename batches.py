"""Stock kept by batch, used first-expiry-first-out (FEFO).

Each item carries a short list of the batches on its shelf:

    {'batch': 'P123', 'expiry': '2027-06-30', 'qty': 40}

The item's balance stays the one true total - every screen and report still
reads it - and the batch list is kept in step with it. Stock going out
(dispensing, issues, losses, a count that comes up short) is taken from the
batch that expires first; good stock goes out before stock already expired,
because nobody hands out an expired pack while a good one is on the shelf.
The item's expiry date and batch are then always those of the earliest batch
still on hand, so when the oldest batch runs out the date moves forward on
its own.

Nobody picks a batch while dispensing. That is the assumption: the oldest
goes first. Where staff took from a newer box, the split between batches
drifts until the next stock take puts it right. The total never drifts.

A batch that runs out is kept for a while at zero (marked 'emptied'), so a
dispense deleted soon after can go back where it came from.

An item that has never had a batch list starts with one batch: its balance,
batch and expiry as they are on file. Nothing has to be migrated up front.

The functions here are pure - they take and return lists - except sync(),
which reads and writes one item.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Callable

Batch = dict[str, Any]
Batches = list[Batch]

KEEP_EMPTIED = 3            # batches kept at zero, for a reversal soon after


def parse_expiry(raw: Any) -> date | None:
    if not raw:
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    try:
        return datetime.strptime(str(raw).split('T')[0].strip(), '%Y-%m-%d').date()
    except (ValueError, TypeError):
        return None


def iso(raw: Any) -> str:
    d = parse_expiry(raw)
    return d.isoformat() if d else ''


def clean_batch(raw: Any) -> str:
    return ' '.join(str(raw or '').split())


def _same_batch(a: Any, b: Any) -> bool:
    return clean_batch(a).upper() == clean_batch(b).upper()


def _num(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _int_if_whole(v: float) -> Any:
    return int(v) if float(v).is_integer() else v


def live(batches: Batches) -> Batches:
    """The batches with stock on the shelf."""
    return [b for b in batches if _num(b.get('qty')) > 0]


def batches_of(med: dict[str, Any], moved: float = 0) -> Batches:
    """An item's batch list. One that has none yet starts with one batch:
    what is on file. moved: a change already made to the balance in this same
    request (a delivery just added), which is not part of the old stock."""
    if isinstance(med.get('batches'), list):
        return [dict(b) for b in med['batches']]
    qty = _num(med.get('balance')) - _num(moved)
    if qty <= 0:
        return []
    return [{'batch': clean_batch(med.get('batch')), 'expiry': iso(med.get('expiry_date')),
             'qty': _int_if_whole(qty)}]


def use_order(b: Batch, today: date) -> tuple[int, date]:
    """Which batch goes out first: good stock, earliest expiry first; then a
    batch whose expiry is not known yet; expired stock last."""
    d = parse_expiry(b.get('expiry'))
    if d is None:
        return (1, date.max)
    if d < today:
        return (2, d)
    return (0, d)


def _empty(b: Batch, now: datetime) -> None:
    b['qty'] = 0
    b['emptied'] = now


def _prune(batches: Batches) -> Batches:
    """Drop the oldest emptied batches beyond the few kept for reversals."""
    emptied = [b for b in batches if _num(b.get('qty')) <= 0]
    if len(emptied) <= KEEP_EMPTIED:
        return batches
    emptied.sort(key=lambda b: b.get('emptied') or datetime.min, reverse=True)
    keep = {id(b) for b in emptied[:KEEP_EMPTIED]}
    return [b for b in batches if _num(b.get('qty')) > 0 or id(b) in keep]


def consume(batches: Batches, qty: float, today: date, now: datetime | None = None,
            order: Callable[[Batch], Any] | None = None) -> float:
    """Take qty off the shelf, first-expiry-first-out. Returns what could not
    be taken (more went out than the batches hold)."""
    now = now or datetime.utcnow()
    left = _num(qty)
    for b in sorted(live(batches), key=order or (lambda x: use_order(x, today))):
        if left <= 0:
            break
        have = _num(b.get('qty'))
        take = min(have, left)
        left -= take
        if have - take <= 0:
            _empty(b, now)
        else:
            b['qty'] = _int_if_whole(have - take)
    return left


def put_back(batches: Batches, qty: float, today: date,
             fallback: Batch | None = None) -> None:
    """Return qty to the shelf that did not come in as a delivery (a dispense
    deleted, a count that came up over). It goes to the batch now being used
    - the one FEFO takes from - or, if every batch is empty, the one emptied
    last."""
    qty = _num(qty)
    if qty <= 0:
        return
    on_shelf = sorted(live(batches), key=lambda x: use_order(x, today))
    if on_shelf:
        target = on_shelf[0]
    else:
        emptied = sorted((b for b in batches if _num(b.get('qty')) <= 0),
                         key=lambda b: b.get('emptied') or datetime.min, reverse=True)
        if emptied:
            target = emptied[0]
        else:
            target = dict(fallback or {'batch': '', 'expiry': ''})
            target['qty'] = 0
            batches.append(target)
    target['qty'] = _int_if_whole(_num(target.get('qty')) + qty)
    target.pop('emptied', None)


def reconcile(batches: Batches, balance: Any, today: date,
              fallback: Batch | None = None, now: datetime | None = None) -> Batches:
    """Bring the batches into line with the balance, the true total."""
    total = sum(_num(b.get('qty')) for b in live(batches))
    diff = _num(balance) - total
    if diff < 0:
        consume(batches, -diff, today, now)
    elif diff > 0:
        put_back(batches, diff, today, fallback)
    for b in batches:
        if _num(b.get('qty')) < 0:
            _empty(b, now or datetime.utcnow())
    batches[:] = _prune(batches)
    return batches


def add(batches: Batches, batch: Any, expiry: Any, qty: float,
        pending: str | None = None) -> Batches:
    """A delivery onto the shelf. The same batch with the same expiry adds to
    what is there; a line whose batch or expiry is still to come is its own
    entry, marked with the receiving line it came from, until the details
    arrive."""
    batch, exp = clean_batch(batch), iso(expiry)
    if not pending:
        for b in batches:
            if not b.get('pending') and _same_batch(b.get('batch'), batch) and b.get('expiry') == exp:
                b['qty'] = _int_if_whole(max(0.0, _num(b.get('qty'))) + _num(qty))
                b.pop('emptied', None)
                return batches
    entry: Batch = {'batch': batch, 'expiry': exp, 'qty': _int_if_whole(_num(qty))}
    if pending:
        entry['pending'] = pending
    batches.append(entry)
    return batches


def take_from(batches: Batches, batch: Any, expiry: Any, qty: float,
              pending: str | None = None) -> float:
    """Take qty off one particular batch (a delivery corrected or deleted).
    Returns what that batch did not have - it had already gone out."""
    exp = iso(expiry)
    left = _num(qty)
    for b in live(batches):
        if left <= 0:
            break
        if pending and b.get('pending') != pending:
            continue
        if not pending and not (_same_batch(b.get('batch'), batch) and b.get('expiry') == exp):
            continue
        have = _num(b.get('qty'))
        take = min(have, left)
        left -= take
        if have - take <= 0:
            _empty(b, datetime.utcnow())
        else:
            b['qty'] = _int_if_whole(have - take)
    return left


def merge_same(batches: Batches) -> Batches:
    """Two entries for the same batch and expiry become one."""
    out: Batches = []
    for b in batches:
        twin = next((o for o in out if not o.get('pending') and not b.get('pending')
                     and _same_batch(o.get('batch'), b.get('batch'))
                     and o.get('expiry') == b.get('expiry')), None)
        if twin is None:
            out.append(b)
            continue
        twin['qty'] = _int_if_whole(max(0.0, _num(twin.get('qty'))) + max(0.0, _num(b.get('qty'))))
        if _num(twin['qty']) > 0:
            twin.pop('emptied', None)
    return out


def fill_pending(batches: Batches, pending: str, batch: Any, expiry: Any) -> bool:
    """The batch and expiry of a delivery line, arrived later. True if the
    line's entry was found."""
    found = False
    for b in batches:
        if b.get('pending') == pending:
            if clean_batch(batch):
                b['batch'] = clean_batch(batch)
            if iso(expiry):
                b['expiry'] = iso(expiry)
            if b.get('batch') and b.get('expiry'):
                b.pop('pending', None)
            found = True
    if found:
        batches[:] = merge_same(batches)
    return found


def earliest(batches: Batches) -> Batch | None:
    """The batch on hand that expires first (the one the item's date shows).
    A batch with no date yet is shown only when no batch has one."""
    on_shelf = live(batches)
    if not on_shelf:
        return None
    return min(on_shelf, key=lambda b: (parse_expiry(b.get('expiry')) or date.max,
                                        0 if b.get('batch') else 1))


def relabel_earliest(batches: Batches, batch: Any, expiry: Any) -> None:
    """A correction to the batch or expiry shown for the item (Edit
    Medication, Correct expiry): it is the earliest batch's that was wrong."""
    first = earliest(batches)
    if first is None:
        return
    if batch is not None:
        first['batch'] = clean_batch(batch)
    if expiry is not None and iso(expiry):
        first['expiry'] = iso(expiry)
    if first.get('batch') and first.get('expiry'):
        first.pop('pending', None)
    batches[:] = merge_same(batches)


def drop_before(batches: Batches, expiry: Any) -> float:
    """A stock take found nothing on the shelf older than this date: batches
    that expire before it are not there. Returns the quantity they held."""
    d = parse_expiry(expiry)
    if d is None:
        return 0
    gone = 0.0
    for b in live(batches):
        e = parse_expiry(b.get('expiry'))
        if e is not None and e < d:
            gone += _num(b.get('qty'))
            _empty(b, datetime.utcnow())
    return gone


def counted(batches: Batches, rows: list[dict[str, Any]]) -> Batches:
    """A stock take counted batch by batch. rows: {'batch', 'expiry', 'qty'}.
    The batches counted take their counted quantity; a batch on file but not
    on the sheet is left as it is; a batch found that is not on file is
    added."""
    for r in rows:
        exp, bt = iso(r.get('expiry')), clean_batch(r.get('batch'))
        match = next((b for b in batches if not b.get('pending') and b.get('expiry') == exp
                      and _same_batch(b.get('batch'), bt)), None)
        if match is None:
            match = next((b for b in batches if bt and _same_batch(b.get('batch'), bt)), None)
            if match is not None and exp:
                match['expiry'] = exp
        if match is None and not bt:
            match = next((b for b in batches if b.get('expiry') == exp and exp), None)
        if match is None:
            match = {'batch': bt, 'expiry': exp, 'qty': 0}
            batches.append(match)
        q = _num(r.get('qty'))
        match['qty'] = _int_if_whole(q)
        if match.get('batch') and match.get('expiry'):
            match.pop('pending', None)
        if q <= 0:
            _empty(match, datetime.utcnow())
        else:
            match.pop('emptied', None)
    return merge_same(batches)


def shown(batches: Batches) -> dict[str, Any]:
    """The item's batch and expiry, from its earliest batch on hand. Nothing
    when nothing is on hand (the last ones on file stay)."""
    first = earliest(batches)
    if first is None:
        return {}
    out: dict[str, Any] = {}
    if first.get('expiry'):
        out['expiry_date'] = first['expiry']
        same = [b for b in live(batches) if b.get('expiry') == first['expiry'] and b.get('batch')]
        names: list[str] = []
        for b in same:
            if not any(_same_batch(n, b['batch']) for n in names):
                names.append(b['batch'])
        if names:
            out['batch'] = ', '.join(names)
    elif first.get('batch'):
        out['batch'] = first['batch']
    return out


def summary_line(batches: Batches) -> str:
    """The batches on hand in a few words, earliest first: 'P1 exp 2026-12-31: 10;
    P2 exp 2028-06-30: 100'."""
    parts = []
    for b in sorted(live(batches), key=lambda x: (parse_expiry(x.get('expiry')) or date.max)):
        name = b.get('batch') or ('batch to come' if b.get('pending') else 'no batch')
        exp = b.get('expiry') or ('expiry to come' if b.get('pending') else 'no expiry')
        q = _num(b.get('qty'))
        parts.append(f"{name} exp {exp}: {_int_if_whole(q)}")
    return '; '.join(parts)


def sync(medications: Any, name: str, op: Callable[[Batches], Any] | None = None,
         moved: float = 0, today: date | None = None) -> Batches | None:
    """Apply op to one item's batches, bring them into line with its balance,
    and save them with the batch and expiry they now show.

    Called after every change to a balance. The write is made only if the
    balance is still what was read, so a dispense in between is not lost:
    it is simply read again and done again.
    """
    today = today or date.today()
    for _ in range(5):
        med = medications.find_one({'name': name}, {'balance': 1, 'batches': 1, 'batch': 1,
                                                    'expiry_date': 1})
        if not med:
            return None
        bl = batches_of(med, moved)
        if op is not None:
            op(bl)
        fallback = {'batch': clean_batch(med.get('batch')), 'expiry': iso(med.get('expiry_date'))}
        bl = reconcile(bl, med.get('balance'), today, fallback)
        fields = {'batches': bl, **shown(bl)}
        res = medications.update_one({'_id': med['_id'], 'balance': med.get('balance')},
                                     {'$set': fields})
        if res.matched_count:
            return bl
    return None


def consume_expired(batches: Batches, qty: float, today: date) -> float:
    """Expired stock written off: it comes off the expired batches first,
    earliest first, and only then (a quantity larger than what has expired)
    off the rest, first-expiry-first-out."""
    def order(b: Batch) -> tuple[int, Any]:
        d = parse_expiry(b.get('expiry'))
        if d is not None and d < today:
            return (0, d)
        return (1, use_order(b, today))
    return consume(batches, qty, today, order=order)


def expired_qty(batches: Batches, today: date) -> float:
    """How much of what is on hand has passed its expiry."""
    return sum(_num(b.get('qty')) for b in live(batches)
               if (parse_expiry(b.get('expiry')) or date.max) < today)
