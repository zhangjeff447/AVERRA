"""Re-evaluate frozen R124 on its held-out sessions. No fitting."""
import csv
from hashlib import sha256
import json
from math import log, sqrt
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/"candidate"))
from tail_context import MODEL, probability


def measure(source):
    total=alerts=actual=hit=up=0
    first=last=None
    with source.open(newline="") as file:
        for row in csv.DictReader(file):
            day=row["day"]
            if not row["clear"] or not row["rv_m"] or not row["day_ret"] or day < "2023-01-01":
                continue
            x=dict(lrange=log(float(row["range"])/float(row["range_m"])),absday=abs(float(row["day_ret"])),
                   rvr=float(row["rv15"])/float(row["rv_m"]),fomc=int(row["ev_fomc"]),
                   me=int(row["ev_month_end"]),opex=int(row["ev_opex"]),msci=int(row["ev_msci"]))
            alarm=probability(x)>=MODEL["high_threshold_prob"]
            move=row["clear"]=="True"
            total+=1
            alerts+=alarm
            actual+=move
            hit+=alarm and move
            up+=alarm and move and float(row["R_tail"])>0
            first=first or day
            last=day
    p=hit/alerts
    z=1.96
    scale=1+z*z/alerts
    center=(p+z*z/(2*alerts))/scale
    margin=z*sqrt(p*(1-p)/alerts+z*z/(4*alerts*alerts))/scale
    return dict(first=first,last=last,total=total,alerts=alerts,actual_big_moves=actual,
                alert_hits=hit,up_hits=up,down_hits=hit-up,precision=p,recall=hit/actual,
                no_alert_move_rate=(actual-hit)/(total-alerts),base_rate=actual/total,
                accuracy=(hit+total-alerts-actual+hit)/total,precision_wilson_95=[center-margin,center+margin],
                threshold=MODEL["high_threshold_prob"],source_sha256=sha256(source.read_bytes()).hexdigest())


if __name__=="__main__":
    print(json.dumps(measure(Path(sys.argv[1])),indent=2))
