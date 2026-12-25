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
    area = et_sum = bt_sum = seconds = 0.0
    for i in range(start, limit):
        a, b = (et[i], bt[i]), (et[i + 1], bt[i + 1])
        if any(v is None or v == -1 for v in (*a, *b)):
            continue
        dt = timex[i + 1] - timex[i]
        area += ((a[0] - a[1]) + (b[0] - b[1])) / 2 * dt
        et_sum += (a[0] + b[0]) / 2 * dt
        bt_sum += (a[1] + b[1]) / 2 * dt
        seconds += dt
    if seconds < MIN_SECONDS or area <= 0:
        return None
    # bt_area and et_area: the integrals of bean and exhaust temperature over the stretch (degrees x minutes),
    # each on its own; minutes: the length they were taken over
    return {'k': (bt[limit] - bt[start]) / (area / 60.0), 'et_mean': et_sum / seconds, 'gap_mean': area / seconds,
        'bt_area': bt_sum / 60.0, 'et_area': et_sum / 60.0, 'bt_mean': bt_sum / seconds, 'minutes': seconds / 60.0,
        'bt_start': float(bt[start]), 'bt_end': float(bt[limit]),
        'start': timex[start] - timex[charge], 'end': timex[limit] - timex[charge], 'complete': complete}


def k_text(roast:dict[str, Any]|None, background:dict[str, Any]|None) -> str:
    """Two lines for the panel: the integral of the bean temperature and that of the exhaust temperature over
    the stretch, each on its own, against those of the background."""
    if roast is None and background is None:
        return ''
    if roast is None:
        assert background is not None
        return f"豆溫積分 背景 {background['bt_area']:.1f}\n風溫積分 背景 {background['et_area']:.1f}"
    lines = []
    for name, key in (('豆溫積分', 'bt_area'), ('風溫積分', 'et_area')):
        text = f'{name} {roast[key]:.1f}'
        if background is not None and background[key] > 0:
            text += f"　背景 {background[key]:.1f}（{(roast[key] / background[key] - 1) * 100:+.1f}%）"
        lines.append(text)
    return '\n'.join(lines) + ('' if roast['complete'] else '\n（計算中）')


LOG_NAME: Final[str] = 'FUGO_積分紀錄.csv'
LOG_ALL_NAME: Final[str] = 'FUGO_積分紀錄_全部.csv'
LOG_HEAD: Final[tuple[str, ...]] = ('日期', '結束時間', '批次', '豆名', '起點(入豆後秒)', '終點(入豆後秒)', '長度(分)',
    '豆溫積分', '風溫積分', '豆溫平均', '風溫平均', '起點豆溫', '終點豆溫', 'K值',
    '背景豆溫積分', '背景風溫積分', '背景K值', '背景檔',
    # (added later, at the end, so that lists begun earlier keep their columns)
    '升溫率(度/分)', '一爆(入豆後秒)', '下豆(入豆後秒)', '一爆到下豆(秒)', '一爆豆溫', '下豆溫',
    # the stretch from first crack to DROP, to be set against the stretch after the turning point
    '一爆後升溫(度)', '一爆後升溫率(度/分)', '一爆後豆溫積分', '一爆後風溫積分', '一爆後豆溫平均', '一爆後風溫平均')


def _plain(text:Any) -> str:
    """A text of a profile file as it reads (Artisan escapes the characters beyond ASCII: \\u82b1 for 花)."""
    text = str(text or '')
    if '\\' in text and text.isascii():
        try:
            return text.encode('ascii').decode('unicode_escape')
        except Exception: # pylint: disable=broad-except
            return text
    return text


def phases(timex:Sequence[float], bt:Sequence[float], timeindex:Sequence[int], et:Sequence[float]|None = None) -> dict[str, Any]:
    """First crack and DROP of a roast: seconds after CHARGE, the time between them and the bean temperatures;
    and of the stretch between them the rise of the bean temperature, its rate, and the integrals and means
    of bean and (if given) exhaust temperature. A value is None if a mark is missing."""
    marks = list(timeindex) + [0]*8
    n = min(len(timex), len(bt))
    charge, fc, drop = int(marks[0]), int(marks[2]), int(marks[6])
    def at(i:int) -> float|None:
        return timex[i] - timex[charge] if 0 <= charge < n and 0 < i < n else None
    fc_t, drop_t = at(fc), at(drop)
    result:dict[str, Any] = {'fc': fc_t, 'drop': drop_t,
        'dev': (drop_t - fc_t) if fc_t is not None and drop_t is not None and drop_t > fc_t else None,
        'fc_bt': float(bt[fc]) if fc_t is not None else None, 'drop_bt': float(bt[drop]) if drop_t is not None else None,
        'dev_rise': None, 'dev_rate': None, 'dev_bt_area': None, 'dev_et_area': None, 'dev_bt_mean': None, 'dev_et_mean': None}
    if result['dev'] is not None and result['dev'] > 0:
        minutes = result['dev'] / 60.0
        result['dev_rise'] = float(bt[drop]) - float(bt[fc])
        result['dev_rate'] = result['dev_rise'] / minutes
        def area(series:Sequence[float]) -> float|None:
            total = 0.0
            for i in range(fc, drop):
                a, b = series[i], series[i + 1]
                if a is None or b is None or a == -1 or b == -1:
                    return None
                total += (a + b) / 2 * (timex[i + 1] - timex[i])
            return total / 60.0
        result['dev_bt_area'] = area(bt)
        if et is not None and len(et) >= n:
            result['dev_et_area'] = area(et)
        for name in ('bt', 'et'):
            if result[f'dev_{name}_area'] is not None:
                result[f'dev_{name}_mean'] = result[f'dev_{name}_area'] / minutes
    return result


def _row(when:str, clock:str, batch:str, bean:str, roast:dict[str, Any], background:dict[str, Any]|None,
        background_name:str, marks:dict[str, Any]|None) -> list[Any]:
    b = background or {}
    m = marks or {}
    def number(value:Any, digits:int = 1) -> str:
        return '' if value is None else f'{value:.{digits}f}'
    rise = (roast['bt_end'] - roast['bt_start']) / roast['minutes'] if roast['minutes'] > 0 else None
    return [when, clock, batch, bean, round(roast['start']), round(roast['end']), f"{roast['minutes']:.2f}",
        f"{roast['bt_area']:.1f}", f"{roast['et_area']:.1f}", f"{roast['bt_mean']:.1f}", f"{roast['et_mean']:.1f}",
        f"{roast['bt_start']:.1f}", f"{roast['bt_end']:.1f}", f"{roast['k']:.3f}",
        number(b.get('bt_area')), number(b.get('et_area')), number(b.get('k'), 3), background_name,
        number(rise, 2), number(m.get('fc'), 0), number(m.get('drop'), 0), number(m.get('dev'), 0),
        number(m.get('fc_bt')), number(m.get('drop_bt')),
        number(m.get('dev_rise')), number(m.get('dev_rate'), 2), number(m.get('dev_bt_area')), number(m.get('dev_et_area')),
        number(m.get('dev_bt_mean')), number(m.get('dev_et_mean'))]


def log_row(folder:str, when:str, clock:str, batch:str, bean:str, roast:dict[str, Any], background:dict[str, Any]|None,
        background_name:str = '', marks:dict[str, Any]|None = None) -> str:
    """Adds the values of a finished roast to the list kept in a folder (a table Excel opens). Returns its path."""
    import csv   # pylint: disable=import-outside-toplevel
    import os    # pylint: disable=import-outside-toplevel
    path = os.path.join(folder, LOG_NAME)
    fresh = not os.path.isfile(path)
    if not fresh:   # a list begun with fewer columns gets the head of today
        with open(path, encoding='utf-8-sig', newline='') as f:
            lines = f.read().split('\n')
        if lines and LOG_HEAD[-1] not in lines[0]:
            lines[0] = ','.join(LOG_HEAD) + ('\r' if lines[0].endswith('\r') else '')
            with open(path, 'w', encoding='utf-8-sig', newline='') as f:
                f.write('\n'.join(lines))
    with open(path, 'a', newline='', encoding='utf-8-sig' if fresh else 'utf-8') as f:
        writer = csv.writer(f)
        if fresh:
            writer.writerow(LOG_HEAD)
        writer.writerow(_row(when, clock, batch, bean, roast, background, background_name, marks))
    return path


def rebuild_log(folder:str, load:Any) -> tuple[str, int]:
    """Works out the list anew from every roast record (.alog) in a folder and the folders in it, into
    FUGO_積分紀錄_全部.csv: also the roasts done before the list was kept. load(path) reads a profile.
    Returns the path and the number of roasts listed."""
    import csv    # pylint: disable=import-outside-toplevel
    import os     # pylint: disable=import-outside-toplevel
    import time   # pylint: disable=import-outside-toplevel
    rows:list[tuple[float, list[Any]]] = []
    for root, _dirs, files in os.walk(folder):
        for name in files:
            if not name.lower().endswith('.alog'):
                continue
            try:
                p = load(os.path.join(root, name))
                timex, et, bt = p.get('timex', []), p.get('temp1', []), p.get('temp2', [])
                marks = list(p.get('timeindex', [])) + [0]*8
                if int(marks[0]) < 0 or int(marks[6]) <= 0:
                    continue   # not a finished roast
                events = list(zip([int(i) for i in p.get('specialevents', [])], [int(t) for t in p.get('specialeventstype', [])],
                    [float(v) for v in p.get('specialeventsvalue', [])], strict=False))
                roast = k_value(timex, et, bt, int(marks[0]), int(marks[6]), events)
                if roast is None:
                    continue
                epoch = float(p.get('roastepoch') or os.path.getmtime(os.path.join(root, name)))
                end = time.localtime(epoch + (timex[-1] - timex[0] if timex else 0))
                nr = int(p.get('roastbatchnr') or 0)
                batch = f"{p.get('roastbatchprefix') or ''}{nr}" if nr else ''
                rows.append((epoch, _row(time.strftime('%Y-%m-%d', end), time.strftime('%H:%M', end), batch,
                    _plain(p.get('title')), roast, None, os.path.splitext(name)[0], phases(timex, bt, marks, et))))
            except Exception:   # pylint: disable=broad-except
                continue        # a file that cannot be read is left out
    path = os.path.join(folder, LOG_ALL_NAME)
    with open(path, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        writer.writerow([x if x != '背景檔' else '檔名' for x in LOG_HEAD])
        for _epoch, row in sorted(rows, key=lambda r: r[0]):
            writer.writerow(row)
    return path, len(rows)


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
