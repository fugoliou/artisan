#
# ABOUT
# FUGO CAFFÈ customisation for Artisan (Coffed 5kg): the K value of a roast.
#
# From the turning point on every roast runs for a while with the same fire and air, whatever the bean. In that
# stretch the bean is heated by the air alone, about in proportion to how much warmer the air is:
#
#     dBT/dt = K x (ET - BT)        =>        K = (BT_end - BT_start) / integral of (ET - BT) dt
#
# K (per minute) tells how readily this batch takes up heat: a larger, wetter or denser batch has a lower K.
# The exhaust temperature reached with the fixed settings tells what the burner delivers: lower gas pressure
# or a colder room show as a lower mean ET. Both together compare one batch with another.
#
# This file is part of Artisan and is distributed under the terms of the GNU General Public License v3
# (see LICENSE.txt). Pure functions, no Qt.
#
# AUTHOR
# FUGO CAFFÈ, 2026

from collections.abc import Sequence
from typing import Any, Final

SETTLE_SECONDS: Final[float] = 45.0    # after the turning point the probe still catches up: left out
MAX_SECONDS: Final[float] = 300.0      # the stretch looked at is never longer than this
MIN_SECONDS: Final[float] = 60.0       # below that there is not enough of a curve to tell


def turning_point(timex:Sequence[float], bt:Sequence[float], charge:int, drop:int = 0) -> int|None:
    """Sample of the lowest bean temperature within the first four minutes after CHARGE; None while the
    temperature is still falling (or there is no CHARGE)."""
    n = min(len(timex), len(bt))
    if charge < 0 or charge >= n:
        return None
    end = charge
    while end + 1 < n and timex[end + 1] - timex[charge] <= 240 and (drop <= 0 or end + 1 <= drop):
        end += 1
    valid = [i for i in range(charge, end + 1) if bt[i] is not None and bt[i] != -1]
    if len(valid) < 3:
        return None
    tp = min(valid, key=lambda i: bt[i])
    later = [i for i in valid if timex[i] - timex[tp] >= 10]
    if tp == charge or not later or bt[later[-1]] - bt[tp] < 1.0:
        return None   # not turned yet
    return tp


def first_change(events:Sequence[tuple[int, int, float]], after:int) -> int|None:
    """Sample of the first event after a sample that sets fire, air or drum to another value than it had."""
    current:dict[int, float] = {}
    for idx, etype, value in sorted(events):
        if idx > after and etype in current and abs(current[etype] - value) > 1e-6:
            return idx
        current[etype] = value
    return None


def k_value(timex:Sequence[float], et:Sequence[float], bt:Sequence[float], charge:int, drop:int = 0,
        events:Sequence[tuple[int, int, float]] = (), until:float|None = None) -> dict[str, Any]|None:
    """The K value of the stretch with fixed settings after the turning point, or None if there is none (yet).
    Returns k (per minute), et_mean, gap_mean (mean of ET - BT), bt_start, bt_end, start and end (seconds after
    CHARGE), and complete (False while the stretch is still running to its end)."""
    n = min(len(timex), len(et), len(bt))
    tp = turning_point(timex, bt, charge, drop)
    if tp is None:
        return None
    start = next((i for i in range(tp, n) if timex[i] - timex[tp] >= SETTLE_SECONDS), None)
    if start is None:
        return None
    limit = n - 1
    if drop > 0:
        limit = min(limit, drop)
    change = first_change(events, start)
    complete = False
    if change is not None and change <= limit:
        limit, complete = change, True
    capped = next((i for i in range(start, limit + 1) if timex[i] - timex[start] >= MAX_SECONDS), None)
    if capped is not None:
        limit, complete = capped, True
    if until is not None:   # two roasts are compared over the same stretch: this one ends there at the latest
        cut = next((i for i in range(start, limit + 1) if timex[i] - timex[charge] >= until), None)
        if cut is not None:
            limit, complete = cut, True
    if drop > 0 and limit >= drop:
        complete = True
    if limit <= start or timex[limit] - timex[start] < MIN_SECONDS:
        return None
    area = et_sum = seconds = 0.0
    for i in range(start, limit):
        a, b = (et[i], bt[i]), (et[i + 1], bt[i + 1])
        if any(v is None or v == -1 for v in (*a, *b)):
            continue
        dt = timex[i + 1] - timex[i]
        area += ((a[0] - a[1]) + (b[0] - b[1])) / 2 * dt
        et_sum += (a[0] + b[0]) / 2 * dt
        seconds += dt
    if seconds < MIN_SECONDS or area <= 0:
        return None
    return {'k': (bt[limit] - bt[start]) / (area / 60.0), 'et_mean': et_sum / seconds, 'gap_mean': area / seconds,
        'bt_start': float(bt[start]), 'bt_end': float(bt[limit]),
        'start': timex[start] - timex[charge], 'end': timex[limit] - timex[charge], 'complete': complete}


def k_text(roast:dict[str, Any]|None, background:dict[str, Any]|None) -> str:
    """One line for the panel: K of this roast against that of the background, and the mean exhaust temperatures."""
    if roast is None and background is None:
        return ''
    if roast is None:
        assert background is not None
        return f"K值　背景 {background['k']:.3f}　出風均溫 {background['et_mean']:.0f}°"
    text = f"K值 {roast['k']:.3f}" + ('' if roast['complete'] else '（計算中）')
    if background is not None and background['k'] > 0:
        change = (roast['k'] / background['k'] - 1) * 100
        text += f"　背景 {background['k']:.3f}（{change:+.0f}%）"
    text += f"\n出風均溫 {roast['et_mean']:.0f}°"
    if background is not None:
        text += f"　背景 {background['et_mean']:.0f}°（{roast['et_mean'] - background['et_mean']:+.0f}°）"
    return text


def k_pair(roast_args:tuple[Any, ...]|None, background_args:tuple[Any, ...]|None) -> tuple[dict[str, Any]|None, dict[str, Any]|None]:
    """K of the roast and of its background over the same stretch (the shorter of the two), so that they compare.
    Each argument is (timex, et, bt, charge, drop, events) or None."""
    roast = k_value(*roast_args) if roast_args is not None else None
    background = k_value(*background_args) if background_args is not None else None
    if roast is not None and background is not None and roast_args is not None and background_args is not None:
        until = min(roast['end'], background['end'])
        if abs(roast['end'] - background['end']) > 2:
            shorter_r = k_value(*roast_args, until=until)
            shorter_b = k_value(*background_args, until=until)
            if shorter_r is not None and shorter_b is not None:
                shorter_r['complete'] = roast['complete'] or roast['end'] > until
                return shorter_r, shorter_b
    return roast, background
