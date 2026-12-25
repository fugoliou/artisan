# FUGO: tests of the file manager data layer (requirement 4)

import os
from typing import Any

import pytest

from artisanlib.fugo_fileindex import (BACKGROUND, NO_KG, NO_REGION, RECORD, UNTAGGED, FileIndex, curve_points, extract_meta, guess_kind,
    kg_from_name, kg_label, suggest_origin, weight_in_kg)


def test_suggest_origin() -> None:
    assert suggest_origin('瓜地馬拉-綜合') == '瓜地馬拉'
    assert suggest_origin('#545_26-12-16_1651', 'Ethiopia Guji G1') == '衣索比亞'
    assert suggest_origin('丹桂') == '衣索比亞'
    assert suggest_origin('神秘豆') is None

def test_weight() -> None:
    assert weight_in_kg([5000, 4300, 'g']) == 5.0
    assert weight_in_kg([4.2, 0, 'Kg']) == 4.2
    assert weight_in_kg([0, 0, 'g']) is None
    assert weight_in_kg(None) is None
    assert kg_from_name('在叢紫-5KG') == 5
    assert kg_from_name('ROSMA 水洗藝伎4kg') == 4
    assert kg_from_name('丹桂') is None
    assert kg_label(4.8) == '5kg'
    assert kg_label(5.5) == '5.5kg'   # a half kilo batch size is a group of its own
    assert kg_label(2.5) == '2.5kg'
    assert kg_label(5.0) == '5kg'
    assert kg_label(5.3) == '5kg'
    assert kg_label(3.2) == '3kg'
    assert kg_label(0.3) == '0.3kg'
    assert kg_label(None) == NO_KG

def test_guess_kind() -> None:
    assert guess_kind('#545_26-12-16_1651.alog') == RECORD
    assert guess_kind('瓜地馬拉-綜合.alog') == BACKGROUND
    assert guess_kind('冰山_#556.alog') == BACKGROUND

def test_extract_meta_and_curve() -> None:
    profile:dict[str, Any] = {'title': '冰山', 'beans': '衣索比亞 古吉\n第二行', 'weight': [5000, 4300, 'g'], 'roastbatchnr': 545,
        'roastbatchprefix': '#', 'timex': [float(i) for i in range(700)], 'temp1': [200.0]*700,
        'temp2': [180.0 - i*0.1 if i < 100 else 100 + i*0.15 for i in range(700)], 'timeindex': [10, 0, 500, 0, 0, 0, 650, 0]}
    meta = extract_meta(profile)
    assert meta['title'] == '冰山' and meta['beans'] == '衣索比亞 古吉' and meta['batch'] == '#545' and meta['kg'] == 5.0
    assert meta['charge_bt'] == 179.0 and meta['fcs'] == 490 and meta['drop_time'] == 640 and meta['dev'] == 150
    points = curve_points(profile, max_points=100)
    assert points['t'][0] == 0 and points['t'][-1] <= 640 and len(points['t']) <= 110 and len(points['bt']) == len(points['et'])

@pytest.fixture
def index(tmp_path:Any) -> FileIndex:
    return FileIndex(os.path.join(str(tmp_path), 'data', 'index.json'))

def touch(folder:Any, name:str) -> str:
    path = os.path.join(str(folder), name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write('{}')
    return path

def test_scan_tags_and_persistence(index:FileIndex, tmp_path:Any) -> None:
    a = touch(tmp_path, 'profiles/瓜地馬拉-綜合.alog')
    b = touch(tmp_path, 'profiles/sub/#545_26-12-16_1651.alog')
    touch(tmp_path, 'profiles/notes.txt')
    index.add_folder(os.path.join(str(tmp_path), 'profiles'))
    assert index.scan() == sorted([a, b])
    assert index.origin(a) == UNTAGGED
    index.set_origin(a, '瓜地馬拉')
    index.set_favourite(a, True)
    index.set_kg(b, 5)
    assert index.origins()[:2] == ['衣索比亞', '肯亞'] and '瓜地馬拉' in index.origins()   # the countries of the bean list
    assert index.kg(b, None) == 5 and index.kg(a, {'kg': 4.2}) == 4.2 and index.kg(a, None) is None
    assert index.kind(a) == BACKGROUND and index.kind(b) == RECORD
    index.save()
    again = FileIndex(index.path)
    assert again.origin(a) == '瓜地馬拉' and again.favourite(a) and again.kg(b, None) == 5
    assert again.region(a) == NO_REGION
    with open(a, encoding='utf-8') as f:
        assert f.read() == '{}'           # the profile itself is never written

def test_manual_order(index:FileIndex, tmp_path:Any) -> None:
    files = [touch(tmp_path, f'{n}.alog') for n in 'abcde']
    assert index.ordered(BACKGROUND, files) == files
    shown = [files[0], files[2], files[4]]             # a filtered view: a, c, e
    assert index.move(BACKGROUND, shown, files[4], -1) == [files[0], files[4], files[2]]
    full = index.ordered(BACKGROUND, files)
    assert [os.path.basename(p)[0] for p in full] == ['a', 'e', 'c', 'b', 'd']
    assert index.ordered(BACKGROUND, shown) == [files[0], files[4], files[2]]

def test_rename_move_delete_follow_the_file(index:FileIndex, tmp_path:Any) -> None:
    a = touch(tmp_path, 'x/#545_26-12-16_1651.alog')
    index.set_origin(a, '肯亞')
    index.move(RECORD, [a], a, 0)
    new = index.rename(a, '肯亞AA')
    assert os.path.basename(new) == '肯亞AA.alog' and os.path.isfile(new) and not os.path.exists(a)
    assert index.origin(new) == '肯亞' and index.kind(new) == RECORD   # stays in its tab
    with pytest.raises(ValueError):
        index.rename(new, 'a/b')
    other = touch(tmp_path, 'x/other.alog')
    with pytest.raises(FileExistsError):
        index.rename(new, 'other')
    os.makedirs(os.path.join(str(tmp_path), 'y'))
    moved = index.move_file(new, os.path.join(str(tmp_path), 'y'))
    assert os.path.isfile(moved) and index.origin(moved) == '肯亞'
    index.forget(moved)
    assert index.origin(moved) == UNTAGGED
    assert os.path.isfile(other)

def test_remove_origin_untags_files(index:FileIndex, tmp_path:Any) -> None:
    a = touch(tmp_path, 'a.alog')
    index.set_origin(a, '巴西')
    index.add_origin('寮國')
    assert index.origins()[-1] == '寮國'
    index.move_origin('寮國', -100)
    assert index.origins()[0] == '寮國'
    index.remove_origin('巴西')
    assert '巴西' not in index.origins() and index.origin(a) == UNTAGGED
    index.add_origin('巴西')
    assert '巴西' in index.origins()

def test_scheme_names_need_no_tags(index:FileIndex, tmp_path:Any) -> None:
    a = touch(tmp_path, '瓜地馬拉_花神 經典款_5kg_#556.alog')
    assert index.origin(a) == '瓜地馬拉' and index.region(a) == '安提瓜' and index.kg(a, {'kg': 4.0}) == 5.0
    assert index.kind(a) == BACKGROUND
    index.set_region(a, '薇薇特南果')        # a tag set by hand wins
    assert index.region(a) == '薇薇特南果'

def test_rename_batch_and_undo(index:FileIndex, tmp_path:Any) -> None:
    a = touch(tmp_path, '丹桂.alog')
    b = touch(tmp_path, '冰山.alog')
    touch(tmp_path, '衣索比亞_冰山美梨_5kg.alog')
    index.set_favourite(a, True)
    done, errors = index.rename_batch([(a, '衣索比亞_耶家雪啡 丹桂_5kg'), (b, '衣索比亞_冰山美梨_5kg')])
    assert len(done) == 1 and len(errors) == 1 and os.path.isfile(b)          # the name already taken is refused
    new = done[0][1]
    assert index.favourite(new) and index.origin(new) == '衣索比亞'
    undone, errors = index.undo_last_rename()
    assert errors == [] and os.path.isfile(a) and not os.path.exists(new) and index.favourite(a)
    assert index.last_rename() == []


def test_a_title_escaped_by_artisan_reads_as_the_bean() -> None:
    from artisanlib.fugo_fileindex import extract_meta, plain_text
    assert plain_text('\\u82b1\\u9b41') == '花魁'
    assert plain_text('花魁') == '花魁' and plain_text('Guji Shakiso') == 'Guji Shakiso' and plain_text(None) == ''
    assert extract_meta({'title': '\\u6f64\\u5982\\u7389'})['title'] == '潤如玉'
