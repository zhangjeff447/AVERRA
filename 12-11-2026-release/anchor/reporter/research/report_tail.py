"""Render sealed tail evidence for report, Helm and local observer."""
from datetime import datetime, time
import json
from pathlib import Path

import exchange_calendars as xc
from research.tail_context import ET, display_lines

CAL = xc.get_calendar("XNYS")


def tail_lines(reporter, day, now=None, *, include_short=True):
    try:
        config = json.loads((reporter / "config/tail-context.json").read_text())
    except (OSError, ValueError):
        return []
    if not CAL.is_session(day) or CAL.session_close(day).tz_convert(ET).time() != time(16):
        return []
    if not include_short:
        config["show_short"] = False
    as_of = now or datetime.now(ET)
    prior = CAL.previous_session(day).date().isoformat()
    return display_lines(reporter / "state", day, config, prior=prior, as_of=as_of)


def attach(body, evidence):
    if not evidence:
        return body
    # Replace the 15:50 block with the after-close block on release.
    kept = [line for line in body.splitlines()
            if not line.startswith(("尾盘｜", "尾盘实际｜", "尾盘新闻｜", "尾盘板块｜", "尾盘宏观｜", "尾盘期权｜", "Gamma｜", "空头｜"))]
    for idx, line in enumerate(kept):
        if "详情" in line and "展开" in line:
            break
    else:
        idx = len(kept)
    kept[idx:idx] = evidence
    return "\n".join(kept)
