# FUGO: tests of the bean catalogue and the file naming scheme (requirement 4)

from artisanlib.fugo_beans import (NO_REGION, build_name, countries, group_key, match_beans, parse_name, regions, split_version,
    suggest_fields)


def test_catalogue() -> None:
    assert countries()[:3] == ['衣索比亞', '肯亞', '葉門']
    assert regions('瓜地馬拉') == ['安提瓜', '薇薇特南果']
    assert '印尼' in countries() and regions('印尼') == ['蘇門答臘']

def test_build_and_parse() -> None:
    name = build_name('瓜地馬拉', '安提瓜', '花神 經典款', 5)
    assert name == '瓜地馬拉_安提瓜_花神 經典款_5kg'
    assert parse_name(name) == {'country': '瓜地馬拉', 'region': '安提瓜', 'bean': '花神 經典款', 'kg': 5.0, 'version': ''}
    v = build_name('瓜地馬拉', '安提瓜', '花神 經典款', 5, '#556')
    assert v == '瓜地馬拉_安提瓜_花神 經典款_5kg_#556' and parse_name(v)['version'] == '#556' # type: ignore[index]
    assert parse_name('瓜地馬拉_安提瓜_花神_4.5kg_#556_2') == {'country': '瓜地馬拉', 'region': '安提瓜', 'bean': '花神', 'kg': 4.5, 'version': '#556_2'}
    assert build_name('宏都拉斯', '', '雪莉女王', 3) == f'宏都拉斯_{NO_REGION}_雪莉女王_3kg'
    assert build_name('葉門', '哈拉茲', '摩卡 "Shams"/陽光', 2) == '葉門_哈拉茲_摩卡  Shams  陽光_2kg'   # no forbidden characters
    assert build_name('', '安提瓜', '花神', 5) == '' and build_name('瓜地馬拉', '安提瓜', '花神', None) == ''
    assert parse_name('瓜地馬拉-綜合') is None and parse_name('#545_26-12-16_1651') is None

def test_match_beans() -> None:
    assert [b.name for b in match_beans('丹桂')] == ['耶家雪啡 丹桂']
    assert [b.name for b in match_beans('冰山')] == ['冰山美梨']   # a short form of the name
    assert [b.name for b in match_beans('在叢紫-5KG')] == ['歌姬藝伎 在欉紫']   # 叢 / 欉 are the same bean
    assert len(match_beans('花神')) == 3
    assert {b.name for b in match_beans('ROSMA 水洗藝伎4kg')} == {'ROSMA 蜜藏藝伎', 'ROSMA 香水藝伎'}

def test_suggest_fields_for_existing_names() -> None:
    assert suggest_fields('丹桂') == {'country': '衣索比亞', 'region': '耶家雪啡', 'bean': '丹桂', 'kg': None, 'version': ''}
    assert suggest_fields('在叢紫-5KG') == {'country': '衣索比亞', 'region': '班奇馬吉', 'bean': '歌姬藝伎 在欉紫', 'kg': 5.0, 'version': ''}
    # two ROSMA beans: country and region are certain, the bean name stays as written
    assert suggest_fields('ROSMA 水洗藝伎4kg') == {'country': '瓜地馬拉', 'region': '薇薇特南果', 'bean': 'ROSMA 水洗藝伎', 'kg': 4.0, 'version': ''}
    assert suggest_fields('瓜地馬拉-綜合', 5) == {'country': '瓜地馬拉', 'region': NO_REGION, 'bean': '瓜地馬拉-綜合', 'kg': 5, 'version': ''}
    assert suggest_fields('冰山_#556', 5) == {'country': '衣索比亞', 'region': '西達摩', 'bean': '冰山美梨', 'kg': 5, 'version': '#556'}
    assert suggest_fields('神秘豆') == {'country': '', 'region': '', 'bean': '神秘豆', 'kg': None, 'version': ''}
    # the weight of the profile wins over the file name
    assert suggest_fields('在叢紫-5KG', 4.0)['kg'] == 4.0
    # a name already following the scheme is kept
    assert suggest_fields('肯亞_奇安布_糖莓心珍珠_5kg_#560')['version'] == '#560'

def test_versions() -> None:
    assert split_version('冰山_#556') == ('冰山', '#556')
    assert split_version('冰山_modified') == ('冰山', 'modified')
    assert split_version('冰山') == ('冰山', '')
    names = ['肯亞_奇安布_糖莓心珍珠_5kg_#540', '肯亞_奇安布_糖莓心珍珠_5kg', '肯亞_奇安布_糖莓心珍珠_5kg_#556', '冰山_#556', '冰山']
    assert sorted(names, key=group_key) == ['冰山', '冰山_#556', '肯亞_奇安布_糖莓心珍珠_5kg', '肯亞_奇安布_糖莓心珍珠_5kg_#556',
        '肯亞_奇安布_糖莓心珍珠_5kg_#540']

def test_short_names_drop_country_and_region() -> None:
    assert suggest_fields('肯亞 糖莓心珍珠')['bean'] == '糖莓心珍珠'
    assert suggest_fields('泰國 清邁 尤斯莊園')['bean'] == '尤斯莊園'
    assert suggest_fields('花魁')['bean'] == '花魁'
