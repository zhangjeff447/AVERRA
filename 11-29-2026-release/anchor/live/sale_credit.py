"""One calculation shared by the strategy planner and the final order guard."""
from decimal import Decimal

from paper_forward import cents, identity, shares


def settled_order_cap(books, broker):
    return max(0, int(shares(broker['funds']['safe_settled_cash'])*100)-cents(books.get('unallocated_cash_cents', 0)))


def sale_credit_proof(books, broker, regime, day):
    if regime != 'STRONG_BULL' or cents(books.get('unallocated_cash_cents', 0)):
        return None
    sales = [r for r in books.get('same_day_quant_sales', ())
             if (r['book'], r['session'], r['status']) == ('QUANT', day, 'FILLED_UNSETTLED')]
    if not sales:
        return None
    ids = [identity(r['fill_id']) for r in sales]
    if len(ids) != len(set(ids)):
        raise ValueError('duplicate_sale_credit')
    allowance = sum(max(0, min(cents(r['remaining_cents']), cents(r['net_cents'])//4 - cents(r['spent_cents'])))
                    for r in sales)
    funds = broker['funds']
    # Use only excess non-leveraged buying power above the separately verified
    # settled cap, and only if the broker itself reports unsettled proceeds.
    full = max(Decimal(0), min(shares(funds['cash']), shares(funds['unleveraged'])) - Decimal('.25'))
    extra = max(0, int((full - shares(funds['safe_settled_cash']))*100))
    cap = min(allowance, extra, int(shares(funds['unsettled'])*100))
    if not cap:
        return None
    return dict(regime=regime, session=day, sale_ids=sorted(ids), broker_credit=str(Decimal(cap)/100))
