"""K value of the stretch with fixed settings after the turning point (FUGO CAFFÈ customisation)."""
import math
from artisanlib.fugo_kvalue import LOG_HEAD, LOG_NAME, STAGE_KEYS, fire_type, first_change, halves, phases, rebuild_log, three_stages, k_pair, k_text, k_value, log_row, turning_point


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


def test_first_crack_to_drop_goes_into_the_list_and_older_lists_get_the_new_head(tmp_path:object) -> None:
    import csv
    import os
    times, et, bt = roast(0.17)
    marks = phases(times, bt, [0, 0, 300, 0, 0, 0, 390, 0])
    assert marks['fc'] == 300 and marks['drop'] == 390 and marks['dev'] == 90
    assert phases(times, bt, [0, 0, 0, 0, 0, 0, 390, 0])['dev'] is None       # first crack not marked
    full = phases(times, bt, [0, 0, 300, 0, 0, 0, 390, 0], et)
    assert math.isclose(full['dev_rise'], bt[390] - bt[300]) and math.isclose(full['dev_rate'], (bt[390] - bt[300]) / 1.5)
    assert math.isclose(full['dev_bt_mean'], sum(bt[300:391]) / 91, rel_tol=0.001) and bt[300] < full['dev_bt_mean'] < bt[390]
    assert math.isclose(full['dev_et_area'], full['dev_et_mean'] * 1.5) and marks['dev_et_area'] is None
    path = os.path.join(str(tmp_path), LOG_NAME)
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:              # a list of the version before
        f.write(','.join(LOG_HEAD[:18]) + '\r\n' + ','.join(['x']*18) + '\r\n')
    a = k_value(times, et, bt, 0)
    assert a
    log_row(str(tmp_path), '2026-12-26', '10:00', '#641', '花魁', a, None, '', full)
    with open(path, encoding='utf-8-sig', newline='') as f:
        rows = list(csv.reader(f))
    assert rows[0] == list(LOG_HEAD) and len(rows) == 3 and rows[1] == ['x']*18
    named = dict(zip(rows[0], rows[2], strict=True))
    assert float(named['一爆後升溫率(度/分)']) > 0 and float(named['一爆後風溫積分']) > float(named['一爆後豆溫積分']) > 0
    assert named['一爆到下豆(秒)'] == '90' and named['一爆(入豆後秒)'] == '300' and float(named['升溫率(度/分)']) > 0


def test_the_list_is_worked_out_anew_from_the_roast_records(tmp_path:object) -> None:
    import csv
    times, et, bt = roast(0.17)
    profiles = {
        'a.alog': {'timex': times, 'temp1': et, 'temp2': bt, 'timeindex': [0, 0, 300, 0, 0, 0, 390, 0], 'title': '花魁',
            'roastbatchnr': 626, 'roastbatchprefix': '#', 'roastepoch': 1798182000},
        'b.alog': {'timex': times, 'temp1': et, 'temp2': bt, 'timeindex': [0, 0, 0, 0, 0, 0, 0, 0], 'roastepoch': 1798182900},   # no DROP
        'c.alog': {'timex': times, 'temp1': et, 'temp2': bt, 'timeindex': [0, 0, 280, 0, 0, 0, 380, 0], 'title': '潤如玉',
            'roastbatchnr': 625, 'roastbatchprefix': '#', 'roastepoch': 1798181000}}
    import os
    for name in profiles:
        open(os.path.join(str(tmp_path), name), 'w').close()
    path, count = rebuild_log(str(tmp_path), lambda p: profiles[os.path.basename(p)])
    assert count == 2
    with open(path, encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    assert [r['批次'] for r in rows] == ['#625', '#626']                      # in the order they were roasted
    assert rows[0]['一爆到下豆(秒)'] == '100' and rows[1]['一爆到下豆(秒)'] == '90' and rows[1]['檔名'] == 'a'


def test_the_roast_in_three_stages() -> None:
    assert fire_type(['風量', '滾筒', 'Damper', '火電']) == 3 and fire_type(['Burner', 'Air']) == 0 and fire_type(None) == 3
    # 一段 60..240 s at 18 degrees/min, small fire to 300 s at 6, big fire to first crack at 480 s rising faster and
    # faster, then 6 degrees/min easing off to DROP at 600 s
    times = [float(i) for i in range(601)]
    bt = [150.0 - i for i in range(61)]
    for i in range(61, 601):
        rate = 18 if i <= 240 else 6 if i <= 300 else 10 + (i - 300) / 30 if i <= 480 else 8 - (i - 480) / 30
        bt.append(bt[-1] + rate / 60)
    et = [b + 60 for b in bt]
    events = [(0, 3, 11.0), (0, 0, 7.5), (240, 3, 4.0), (300, 3, 9.0), (480, 3, 5.0)]
    marks = [0, 0, 480, 0, 0, 0, 600, 0]
    roast = k_value(times, et, bt, 0, 600, events)
    assert roast and round(roast['end']) == 240
    s = three_stages(times, et, bt, marks, events, 3, roast, {'dev_time': 110, 'end_temp': bt[600] - 0.5})
    assert set(s) == set(STAGE_KEYS)
    assert math.isclose(s['s1_curve'], 0, abs_tol=0.01) and math.isclose(s['s1_first'], 18, abs_tol=0.01)
    assert s['low_seconds'] == 60 and s['refire'] == 300 and math.isclose(s['refire_bt'], bt[300]) and s['s2_seconds'] == 180
    assert s['s2_second'] > s['s2_first'] and s['s2_curve'] > 2 and s['s2_first'] < s['s2_rate'] < s['s2_second']
    assert s['s3_curve'] < -1 and s['dev_error'] == 10 and math.isclose(s['end_error'], 0.5)
    assert halves(times, bt, 300, 310) is None
    # the fire never turned up again: no second stage, the third one still told
    s = three_stages(times, et, bt, marks, [(0, 3, 11.0), (240, 3, 4.0)], 3, roast)
    assert s['refire'] is None and s['s2_rate'] is None and s['s3_curve'] < -1 and s['dev_error'] is None
