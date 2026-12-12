"""The live Quant sleeve may submit only during its regular-session window."""
from datetime import time

from paper_forward import ET

QUANT_START = time(10)
QUANT_END = time(16)  # 用户 2026-11-28 指定：10:00–16:00；半天交易日由交易所收盘时间截止


class OutsideQuantWindow(ValueError):
    def __init__(self):
        super().__init__('outside_quant_window')


def quant_window_open(now, calendar):
    if now.utcoffset() is None:
        raise ValueError('timezone_required')
    local = now.astimezone(ET)
    session = local.date().isoformat()
    return (QUANT_START <= local.time() < QUANT_END
            and calendar.is_session(session)
            and calendar.session_open(session) <= local < calendar.session_close(session))
