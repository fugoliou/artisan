#
# ABOUT
# FUGO CAFFE modification of Artisan (Coffed 5kg):
#   requirement 4  bean catalogue and file naming scheme of the file manager (no GUI code in here)
#
# File names of background curves:   國家_豆名_公斤kg[_版本].alog
#   瓜地馬拉_花神 經典款_5kg.alog          the standard curve of a bean
#   瓜地馬拉_花神 經典款_5kg_#556.alog     the version modified while roasting batch #556
# FUGO sorts by country only: the region of the bean list is kept as data but is neither shown nor part of the name.
#
# LICENSE
# This program or module is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.

import re
from dataclasses import dataclass
from typing import Final

SEPARATOR: Final[str] = '_'
NO_REGION: Final[str] = '未分區'

@dataclass(frozen=True)
class Bean:
    name:str        # FUGO's own name of the bean
    english:str     # country, region, estate, variety, process
    country:str
    region:str

# FUGO CAFFE bean list (as given by FUGO, December 2026), in the order countries and regions are offered
CATALOGUE: Final[tuple[Bean, ...]] = (
    Bean('花魁', 'Ethiopia Guji Hambella Buku Abel Natural', '衣索比亞', '谷吉'),
    Bean('耶家雪啡 撫子', 'Ethiopia Yirgacheffe Aricha Washed G1', '衣索比亞', '耶家雪啡'),
    Bean('耶家雪啡 丹桂', 'Ethiopia Yirgacheffe Aricha Natural G1', '衣索比亞', '耶家雪啡'),
    Bean('冰山美梨', 'Ethiopia Sidama Bensa Shantawene Buncho Washed G1', '衣索比亞', '西達摩'),
    Bean('班莎 野莓瑰', 'Ethiopia Sidama Bensa Hamasho Tadisa Natural Slow Dry G1', '衣索比亞', '西達摩'),
    Bean('谷吉 烏拉嘎鎮 紅蜜', 'Ethiopia Guji Uraga Solomo Red Honey G1', '衣索比亞', '谷吉'),
    Bean('波特酒王', 'Ethiopia Banko Lalisa Winey Natural G1', '衣索比亞', NO_REGION),
    Bean('醉貴妃', 'Ethiopia Sidamo Winey Natural G1', '衣索比亞', '西達摩'),
    Bean('覆莓香頌', 'Ethiopia Guji Uraga Gogogu Washed G1', '衣索比亞', '谷吉'),
    Bean('歌姬藝伎 在欉紫', 'Ethiopia Bench Maji Gori Gesha Natural G1', '衣索比亞', '班奇馬吉'),
    Bean('歌姬藝伎 潤如玉', 'Ethiopia Bench Maji Gori Gesha Washed G1', '衣索比亞', '班奇馬吉'),
    Bean('歌姬藝伎 醉美人', 'Ethiopia Bench Maji Gori Gesha Anaerobic Natural G1', '衣索比亞', '班奇馬吉'),
    Bean('歌姬藝伎 花吹雪', 'Ethiopia Bench Maji Gori Gesha Honey G1', '衣索比亞', '班奇馬吉'),
    Bean('帝娃藝伎 金曜', 'Ethiopia Yirgacheffe Banko Gotiti Gesha Natural G1', '衣索比亞', '耶家雪啡'),
    Bean('帝娃藝伎 金裳', 'Ethiopia Banko Gotiti Gesha Fully Washed', '衣索比亞', '耶家雪啡'),
    Bean('帝娃藝伎 紅裳', 'Ethiopia Guji Hambella Buku Abel Gesha Fully Washed', '衣索比亞', '谷吉'),
    Bean('肯亞 糖莓心珍珠', 'Kenya Kiambu Wamuguma Washed PB', '肯亞', '奇安布'),
    Bean('肯亞 雪岩甜莓', 'Kenya Kirinyaga Mutero Estate Washed AA', '肯亞', '奇林雅加'),
    Bean('肯亞 熔岩甜莓', 'Kenya Kiambu Red Volcanic Natural Slow-Dried G1', '肯亞', '奇安布'),
    Bean('葉門 摩卡 大漠奇蹟', 'Yemen Mocca Haraz Natural', '葉門', '哈拉茲'),
    Bean('葉門 摩卡 陽光批次', 'Yemen Mocca Haraz "Shams" Natural', '葉門', '哈拉茲'),
    Bean('花神 經典款', 'Guatemala Antigua La Flor del Café Washed', '瓜地馬拉', '安提瓜'),
    Bean('花神 珍珠豆限定款', 'Guatemala Antigua La Flor del Café Peaberry Washed', '瓜地馬拉', '安提瓜'),
    Bean('花神 藝伎', 'Guatemala Antigua Bella Carmona Geisha Washed', '瓜地馬拉', '安提瓜'),
    Bean('茵赫特', 'Guatemala Huehuetenango El Injerto Catuai Washed G1', '瓜地馬拉', '薇薇特南果'),
    Bean('ROSMA 蜜藏藝伎', 'Guatemala Huehuetenango ROSMA Geisha Honey', '瓜地馬拉', '薇薇特南果'),
    Bean('ROSMA 香水藝伎', 'Guatemala Huehuetenango ROSMA Geisha Washed', '瓜地馬拉', '薇薇特南果'),
    Bean('綠標藝伎 水洗', 'Panama Boquete Esmeralda Jaramillo Geisha Washed', '巴拿馬', '波奎特'),
    Bean('綠標藝伎 日曬（Jaramillo）', 'Panama Boquete Esmeralda Jaramillo Geisha Natural', '巴拿馬', '波奎特'),
    Bean('綠標藝伎 日曬（El Velo）', 'Panama Boquete Esmeralda El Velo Geisha Natural', '巴拿馬', '波奎特'),
    Bean('紅標 León 藝伎 厭氧日曬', 'Panama Boquete Esmeralda Cañas Verdes León Geisha Anaerobic Natural', '巴拿馬', '波奎特'),
    Bean('紅標 Portón 藝伎 水洗', 'Panama Boquete Esmeralda El Velo Portón Geisha Washed', '巴拿馬', '波奎特'),
    Bean('百花亂舞', 'Costa Rica Brunca Chirripo Rivense La Guaca Passion Honey', '哥斯大黎加', '布倫卡'),
    Bean('無極黑蜜 歸心莊園', 'Costa Rica Brunca Chirripo Rivense El Renacer Wush Wush Black Honey', '哥斯大黎加', '布倫卡'),
    Bean('黑蜜 歸心莊園 仙后座', 'Costa Rica El Renacer Casiopea Black Honey', '哥斯大黎加', '布倫卡'),
    Bean('奇里波 美景莊園 藝伎', 'Costa Rica Brunca Chirripo Rivense Vista El Chirripo Geisha Washed', '哥斯大黎加', '布倫卡'),
    Bean('塔拉珠 藝伎', 'Costa Rica Tarrazú San Isidro Geisha Washed', '哥斯大黎加', '塔拉珠'),
    Bean('黑釜', 'Colombia Huila Supremo Washed', '哥倫比亞', '薇拉'),
    Bean('精品低因咖啡', 'Colombia Antioquia Ambera Labs Decaf Blend Washed (EA)', '哥倫比亞', '安蒂奧基亞'),
    Bean('辣椒波旁 精緻原生發酵', 'Colombia Huila Rio Negro Jhon Rodriguez Aji Bourbon Co-Fermentation Washed G1', '哥倫比亞', '薇拉'),
    Bean('辣椒波旁 日曬', 'Colombia Huila Pitalito La Guaca Aji Bourbon Natural', '哥倫比亞', '薇拉'),
    Bean('發現莊園 粉紅波旁', 'Colombia Huila Bio-Craft Series El Diviso Pink Bourbon Washed', '哥倫比亞', '薇拉'),
    Bean('巴西 嚴家莊園 新世界', 'Brazil South of Minas Mundo Novo Capim Santo Co-fermentation G1', '巴西', '南米納斯'),
    Bean('雪莉女王 72酒香雙旬慢曬', 'Honduras Parainema 72H Winey Slow-Dried Natural', '宏都拉斯', NO_REGION),
    Bean('泰國 清邁 尤斯莊園', 'Thailand Chiang Mai Yosniyom Farm Anaerobic Natural', '泰國', '清邁'),
    Bean('虎皇特規 黃金曼特寧', 'Indonesia Sumatra Aceh Gayo Wet-Hulled', '印尼', '蘇門答臘'),
    Bean('蘇門答臘 巧克心珍珠', 'Indonesia Sumatra Gayo Peaberry Wet-Hulled', '印尼', '蘇門答臘'),
    Bean('亞齊省 曼特寧三次手選', 'Indonesia Sumatra Aceh Mandheling Triple-Picked', '印尼', '蘇門答臘'),
    Bean('蘇門答臘 綠寶石 19目', 'Indonesia Sumatra Lintong Wet-Hulled Screen 19', '印尼', '蘇門答臘'),
)

# words too common to tell a bean, country or region from
_GENERIC: Final[frozenset[str]] = frozenset({'藝伎', '水洗', '日曬', '摩卡', '黑蜜', '紅蜜', '綜合', '莊園', 'g1', 'washed', 'natural',
    'geisha', 'gesha', 'honey', 'estate', 'el', 'la', 'del', 'of'})
# characters written in more than one way in existing file names
_VARIANTS: Final[dict[str, str]] = {'叢': '欉', '加': '家', '菲': '啡', '臺': '台', '芸': '伎', '妓': '伎'}
_KG_PART: Final[re.Pattern[str]] = re.compile(r'^(\d+(?:\.\d+)?)\s*kg$', re.IGNORECASE)
_VERSION_TAIL: Final[re.Pattern[str]] = re.compile(r'[_\-\s](#?\d+(?:_\d+)?|modified(?:_\d+)?|v\d+)$', re.IGNORECASE)
_KG_ANYWHERE: Final[re.Pattern[str]] = re.compile(r'[\s_\-]*(\d+(?:\.\d+)?)\s*(?:kg|公斤)', re.IGNORECASE)
_ILLEGAL: Final[str] = '\\/:*?"<>|'


def _fold(text:str) -> str:
    text = text.lower()
    for a, b in _VARIANTS.items():
        text = text.replace(a, b)
    return text

def _tokens(text:str) -> list[str]:
    return [t for t in re.split(r'[\s_\-（）()／/、,，]+', _fold(text)) if len(t) >= 2 and t not in _GENERIC]

def countries() -> list[str]:
    return list(dict.fromkeys(b.country for b in CATALOGUE))

def regions(country:str|None = None) -> list[str]:
    return list(dict.fromkeys(b.region for b in CATALOGUE if country is None or b.country == country))

def match_beans(text:str) -> list[Bean]:
    """Catalogue beans the text (a file name, title, ...) may refer to, best matches only."""
    hay = _fold(text)
    words = _tokens(text)
    scored:list[tuple[int, Bean]] = []
    for bean in CATALOGUE:
        own = _tokens(bean.name)
        score = sum(len(t) for t in own if t in hay)
        # a short form of a name: 冰山 for 冰山美梨
        score += sum(len(w) for w in words if any(w in t and w != t for t in own))
        if score:
            scored.append((score, bean))
    if not scored:
        return []
    best = max(s for s, _ in scored)
    return [b for s, b in scored if s == best]

def match_place(text:str) -> tuple[str, str]:
    """(country, region) named in the text itself, '' where not found."""
    hay = _fold(text)
    country = next((c for c in countries() if _fold(c) in hay), '')
    if not country:
        country = next((b.country for b in CATALOGUE if b.english.split()[0].lower() in hay.split()), '')
    region = next((r for r in regions(country or None) if r != NO_REGION and _fold(r) in hay), '')
    if region and not country:
        country = next(b.country for b in CATALOGUE if b.region == region)
    return country, region

def short_name(bean:Bean) -> str:
    """Name of a bean without a leading country, which the file name states in a field of its own."""
    words = bean.name.split()
    if len(words) > 1 and _fold(words[0]) == _fold(bean.country):
        words = words[1:]
    return ' '.join(words)

def clean_part(text:str) -> str:
    """A name part without the characters Windows forbids in file names and without the separator."""
    return ''.join(' ' if ch in _ILLEGAL or ch == SEPARATOR else ch for ch in text).strip()

def kg_text(kg:float|None) -> str:
    return '' if kg is None or kg <= 0 else f'{kg:g}kg'

def build_name(country:str, bean:str, kg:float|None, version:str = '') -> str:
    """File name (without extension) of the naming scheme. Country, bean and kg are required."""
    parts = [clean_part(country), clean_part(bean), kg_text(kg)]
    if not all(parts):
        return ''
    if clean_part(version):
        parts.append(clean_part(version))
    return SEPARATOR.join(parts)

def parse_name(stem:str) -> dict[str, object]|None:
    """Fields of a file name following the naming scheme, None for any other name."""
    parts = stem.split(SEPARATOR)
    if len(parts) < 3:
        return None
    m = _KG_PART.match(parts[2].strip())
    if not m or not parts[0].strip() or not parts[1].strip():
        return None
    country = parts[0].strip()
    return {'country': country, 'region': next((b.region for b in match_beans(parts[1]) if b.country == country), NO_REGION),
        'bean': parts[1].strip(), 'kg': float(m.group(1)), 'version': SEPARATOR.join(parts[3:]).strip()}

def split_version(stem:str) -> tuple[str, str]:
    """(name, version) of a free form name like 冰山_#556."""
    m = _VERSION_TAIL.search(stem)
    return (stem[:m.start()], m.group(1)) if m else (stem, '')

def suggest_fields(stem:str, kg:float|None = None, *more_texts:str) -> dict[str, object]:
    """Proposed fields of the naming scheme for an existing file. Unknown fields are '' (kg: None)."""
    parsed = parse_name(stem)
    if parsed is not None:
        return parsed
    name, version = split_version(stem)
    m = _KG_ANYWHERE.search(name)
    if m:
        if kg is None:
            kg = float(m.group(1))
        name = (name[:m.start()] + ' ' + name[m.end():]).strip(' -_')
    candidates = match_beans(name) or match_beans(' '.join(more_texts))
    country, region = match_place(name + ' ' + ' '.join(more_texts))
    bean = name.strip()
    if candidates:
        if len({c.country for c in candidates}) == 1:
            country = candidates[0].country
            if len({c.region for c in candidates}) == 1:
                region = candidates[0].region
        if len(candidates) == 1:
            bean = short_name(candidates[0])
    return {'country': country, 'region': region or (NO_REGION if country else ''), 'bean': bean, 'kg': kg, 'version': version}

def group_key(stem:str) -> tuple[str, int, str]:
    """Sort key keeping the versions of one bean together: the standard curve first, then the newest version."""
    parsed = parse_name(stem)
    if parsed is not None:
        base = SEPARATOR.join([str(parsed['country']), str(parsed['bean']), kg_text(float(str(parsed['kg'])))])
        version = str(parsed['version'])
    else:
        base, version = split_version(stem)
    digits = re.sub(r'\D', '', version.split('_')[0]) if version else ''
    return (base.lower(), 0 if not version else 1, f'{10**9 - int(digits):010d}' if digits else version)
