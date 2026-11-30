"""Use only prior-session observations for new-entry restrictions."""
import csv
from datetime import datetime
import math


def load_overlays(root, days, cal, vix_line=30., vxn_line=35.):
    closes = {}
    for name in ('VIX', 'VXN'):
        values = {}
        with (root/'data'/f'{name}.csv').open(newline='') as stream:
            for row in csv.DictReader(stream):
                day = datetime.strptime(row['DATE'], '%m/%d/%Y').date().isoformat()
                value = float(row['CLOSE'])
                if day in values or not math.isfinite(value) or value <= 0:
                    raise ValueError(f'invalid_index_close:{name}:{day}')
                values[day] = value
        closes[name] = values
    vol_days = {}
    for day in days:
        prior = str(cal.previous_session(day).date())
        vix, vxn = (closes[name].get(prior) for name in ('VIX','VXN'))
        if vix is None or vxn is None:
            raise ValueError(f'missing_prior_index_close:{prior}')
        if vix >= vix_line or vxn >= vxn_line:
            vol_days[day] = dict(prior_session=prior,VIX=vix,VXN=vxn)
    return vol_days
