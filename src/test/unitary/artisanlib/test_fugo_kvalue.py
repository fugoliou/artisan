"""K value of the stretch with fixed settings after the turning point (FUGO CAFFÈ customisation)."""
import math
from artisanlib.fugo_kvalue import LOG_NAME, first_change, k_pair, k_text, k_value, log_row, turning_point


def roast(k:float, et_level:float = 200.0, n:int = 400) -> tuple[list[float], list[float], list[float]]:
    """A roast sampled every second: BT falls to 70C at 45s, from then on dBT/dt = k (ET - BT) per minute."""
    times = [float(i) for i in range(n)]
    et = [et_level + 0.02*i for i in range(n)]
    bt = [150.0 - (80/45)*i for i in range(46)]
    for i in range(46, n):
        bt.append(bt[-1] + k/60.0 * (et[i - 1] - bt[-1]))
    return times, et, bt


def test_the_k_put_in_is_the_k_found() -> None:
    times, et, bt = roast(0.17)
    r = k_value(times, et, bt, 0)
    assert r is not None and math.isclose(r['k'], 0.17, rel_tol=0.01)
    assert r['complete'] and math.isclose(r['end'] - r['start'], 300, abs_tol=1)   # capped at five minutes
    assert math.isclose(r['start'], 45 + 45, abs_tol=1)                           # 45s after the turning point


def test_a_batch_that_takes_up_less_heat_has_a_lower_k_and_a_weak_burner_a_lower_et() -> None:
    a = k_value(*roast(0.17), 0)
    b = k_value(*roast(0.14), 0)
    c = k_value(*roast(0.17, et_level=185.0), 0)
    assert a and b and c
    assert b['k'] < a['k'] and math.isclose(c['k'], a['k'], rel_tol=0.01)   # K does not depend on the burner
    assert c['et_mean'] < a['et_mean'] - 10
    # bean and exhaust temperature are told apart: each has its own integral, in degrees x minutes
    assert math.isclose(a['bt_area'], a['bt_mean'] * a['minutes']) and math.isclose(a['et_area'], a['et_mean'] * a['minutes'])
    assert b['bt_area'] < a['bt_area'] and math.isclose(b['et_area'], a['et_area'])   # the bean warmed less, the air was the same
    assert c['et_area'] < a['et_area']                                                 # the weak burner: less in the air
    lines = k_text(b, a).split('\n')
    assert lines[0].startswith('豆溫積分') and '（-' in lines[0] and lines[1].startswith('風溫積分') and '（+0.0%）' in lines[1]


def test_the_stretch_ends_where_fire_or_air_change() -> None:
    times, et, bt = roast(0.17)
    events = [(0, 3, 11.0), (0, 0, 7.5), (120, 3, 11.0), (200, 3, 3.0), (260, 0, 6.0)]   # fire to 20% at 200s
    assert first_change(events, 90) == 200
    r = k_value(times, et, bt, 0, events=events)
    assert r is not None and math.isclose(r['end'], 200, abs_tol=1) and r['complete']
    assert math.isclose(r['k'], 0.17, rel_tol=0.01)


def test_nothing_before_the_turn_and_a_running_value_while_roasting() -> None:
    times, et, bt = roast(0.17)
    assert turning_point(times[:40], bt[:40], 0) is None
    assert k_value(times[:40], et[:40], bt[:40], 0) is None
    assert k_value(times[:120], et[:120], bt[:120], 0) is None            # not a minute of it yet
    r = k_value(times[:200], et[:200], bt[:200], 0)
    assert r is not None and not r['complete'] and '計算中' in k_text(r, None)
    assert k_value(times, et, bt, -1) is None                              # no CHARGE


def test_roast_and_background_are_compared_over_the_same_stretch() -> None:
    times, et, bt = roast(0.17)
    events = [(0, 3, 11.0), (200, 3, 3.0)]                      # the background changed its fire at 200s
    r, b = k_pair((times, et, bt, 0, 0, []), (times, et, bt, 0, 0, events))
    assert r is not None and b is not None
    assert math.isclose(r['end'], 200, abs_tol=1) and math.isclose(b['end'], 200, abs_tol=1)
    assert math.isclose(r['k'], b['k'], rel_tol=1e-6)           # the same curve over the same stretch: the same K
    assert k_pair(None, None) == (None, None)


def test_every_roast_is_added_to_the_list(tmp_path:object) -> None:
    import csv
    import os
    a = k_value(*roast(0.17), 0)
    b = k_value(*roast(0.14), 0)
    assert a and b
    path = log_row(str(tmp_path), '2026-12-25', '14:20', '#623', '花魁', b, a, '衣索比亞_花魁_5kg')
    log_row(str(tmp_path), '2026-12-25', '14:40', '#624', '花魁', a, None)
    assert os.path.basename(path) == LOG_NAME
    with open(path, encoding='utf-8-sig', newline='') as f:
        rows = list(csv.reader(f))
    assert len(rows) == 3 and rows[0][7:9] == ['豆溫積分', '風溫積分']
    assert rows[1][2:4] == ['#623', '花魁'] and float(rows[1][7]) == round(b['bt_area'], 1) and float(rows[1][14]) == round(a['bt_area'], 1)
    assert rows[2][14] == ''
