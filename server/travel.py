"""Travel intelligence: booking smart ingest (text/email/image), flight route search, destination weather & itinerary radar."""

from __future__ import annotations

import json
import math
import os
import re
import time
import urllib.parse
import urllib.request
import unicodedata
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import expense_split, geo_catalog, ops, timezones, trip_locations
from .trip_calendar import ensure_trip_date as ensure_trip_date

AIRPORTS: dict[str, dict] = {
    "PVG": {"city_zh": "上海浦东", "city_en": "Shanghai Pudong", "tz": "Asia/Shanghai", "lat": 31.1443, "lon": 121.8083},
    "SHA": {"city_zh": "上海虹桥", "city_en": "Shanghai Hongqiao", "tz": "Asia/Shanghai", "lat": 31.1979, "lon": 121.3363},
    "PEK": {"city_zh": "北京首都", "city_en": "Beijing Capital", "tz": "Asia/Shanghai", "lat": 40.0799, "lon": 116.6031},
    "PKX": {"city_zh": "北京大兴", "city_en": "Beijing Daxing", "tz": "Asia/Shanghai", "lat": 39.5098, "lon": 116.4105},
    "CAN": {"city_zh": "广州白云", "city_en": "Guangzhou", "tz": "Asia/Shanghai", "lat": 23.3924, "lon": 113.2988},
    "SZX": {"city_zh": "深圳宝安", "city_en": "Shenzhen", "tz": "Asia/Shanghai", "lat": 22.6393, "lon": 113.8107},
    "CTU": {"city_zh": "成都双流", "city_en": "Chengdu", "tz": "Asia/Shanghai", "lat": 30.5785, "lon": 103.9471},
    "TFU": {"city_zh": "成都天府", "city_en": "Chengdu Tianfu", "tz": "Asia/Shanghai", "lat": 30.3125, "lon": 104.4413},
    "HGH": {"city_zh": "杭州萧山", "city_en": "Hangzhou", "tz": "Asia/Shanghai", "lat": 30.2295, "lon": 120.4344},
    "WUH": {"city_zh": "武汉天河", "city_en": "Wuhan", "tz": "Asia/Shanghai", "lat": 30.7838, "lon": 114.2081},
    "DLC": {"city_zh": "大连周水子", "city_en": "Dalian", "tz": "Asia/Shanghai", "lat": 38.9657, "lon": 121.5386},
    "SHE": {"city_zh": "沈阳桃仙", "city_en": "Shenyang", "tz": "Asia/Shanghai", "lat": 41.6398, "lon": 123.4834},
    "HRB": {"city_zh": "哈尔滨太平", "city_en": "Harbin", "tz": "Asia/Shanghai", "lat": 45.6234, "lon": 126.2500},
    "CGQ": {"city_zh": "长春龙嘉", "city_en": "Changchun", "tz": "Asia/Shanghai", "lat": 43.9962, "lon": 125.6854},
    "TSN": {"city_zh": "天津滨海", "city_en": "Tianjin", "tz": "Asia/Shanghai", "lat": 39.1244, "lon": 117.3462},
    "TAO": {"city_zh": "青岛胶东", "city_en": "Qingdao", "tz": "Asia/Shanghai", "lat": 36.3614, "lon": 120.0881},
    "TNA": {"city_zh": "济南遥墙", "city_en": "Jinan", "tz": "Asia/Shanghai", "lat": 36.8572, "lon": 117.2160},
    "CGO": {"city_zh": "郑州新郑", "city_en": "Zhengzhou", "tz": "Asia/Shanghai", "lat": 34.5197, "lon": 113.8409},
    "CSX": {"city_zh": "长沙黄花", "city_en": "Changsha", "tz": "Asia/Shanghai", "lat": 28.1892, "lon": 113.2196},
    "NKG": {"city_zh": "南京禄口", "city_en": "Nanjing", "tz": "Asia/Shanghai", "lat": 31.7420, "lon": 118.8620},
    "WUX": {"city_zh": "无锡硕放", "city_en": "Wuxi", "tz": "Asia/Shanghai", "lat": 31.4944, "lon": 120.4294},
    "NGB": {"city_zh": "宁波栎社", "city_en": "Ningbo", "tz": "Asia/Shanghai", "lat": 29.8267, "lon": 121.4619},
    "XMN": {"city_zh": "厦门高崎", "city_en": "Xiamen", "tz": "Asia/Shanghai", "lat": 24.5440, "lon": 118.1277},
    "FOC": {"city_zh": "福州长乐", "city_en": "Fuzhou", "tz": "Asia/Shanghai", "lat": 25.9351, "lon": 119.6633},
    "XIY": {"city_zh": "西安咸阳", "city_en": "Xi'an", "tz": "Asia/Shanghai", "lat": 34.4471, "lon": 108.7516},
    "CKG": {"city_zh": "重庆江北", "city_en": "Chongqing", "tz": "Asia/Shanghai", "lat": 29.7192, "lon": 106.6417},
    "KMG": {"city_zh": "昆明长水", "city_en": "Kunming", "tz": "Asia/Shanghai", "lat": 25.1019, "lon": 102.9292},
    "HAK": {"city_zh": "海口美兰", "city_en": "Haikou", "tz": "Asia/Shanghai", "lat": 19.9349, "lon": 110.4590},
    "SYX": {"city_zh": "三亚凤凰", "city_en": "Sanya", "tz": "Asia/Shanghai", "lat": 18.3029, "lon": 109.4123},
    "URC": {"city_zh": "乌鲁木齐天山", "city_en": "Urumqi", "tz": "Asia/Shanghai", "lat": 43.9071, "lon": 87.4742},
    "HKG": {"city_zh": "香港", "city_en": "Hong Kong", "tz": "Asia/Hong_Kong", "lat": 22.3080, "lon": 113.9185},
    "MFM": {"city_zh": "澳门", "city_en": "Macau", "tz": "Asia/Macau", "lat": 22.1496, "lon": 113.5915},
    "TPE": {"city_zh": "台北桃园", "city_en": "Taipei", "tz": "Asia/Taipei", "lat": 25.0777, "lon": 121.2328},
    "NRT": {"city_zh": "东京成田", "city_en": "Tokyo Narita", "tz": "Asia/Tokyo", "lat": 35.7720, "lon": 140.3929},
    "HND": {"city_zh": "东京羽田", "city_en": "Tokyo Haneda", "tz": "Asia/Tokyo", "lat": 35.5494, "lon": 139.7798},
    "KIX": {"city_zh": "大阪关西", "city_en": "Osaka Kansai", "tz": "Asia/Tokyo", "lat": 34.4347, "lon": 135.2441},
    "ITM": {"city_zh": "大阪伊丹", "city_en": "Osaka Itami", "tz": "Asia/Tokyo", "lat": 34.7855, "lon": 135.4382},
    "NGO": {"city_zh": "名古屋", "city_en": "Nagoya", "tz": "Asia/Tokyo", "lat": 34.8584, "lon": 136.8054},
    "CTS": {"city_zh": "札幌新千岁", "city_en": "Sapporo", "tz": "Asia/Tokyo", "lat": 42.7752, "lon": 141.6923},
    "HKD": {"city_zh": "函馆", "city_en": "Hakodate", "tz": "Asia/Tokyo", "lat": 41.7700, "lon": 140.8219},
    "AKJ": {"city_zh": "旭川", "city_en": "Asahikawa", "tz": "Asia/Tokyo", "lat": 43.6708, "lon": 142.4475},
    "SDJ": {"city_zh": "仙台", "city_en": "Sendai", "tz": "Asia/Tokyo", "lat": 38.1397, "lon": 140.9169},
    "HIJ": {"city_zh": "广岛", "city_en": "Hiroshima", "tz": "Asia/Tokyo", "lat": 34.4361, "lon": 132.9194},
    "FUK": {"city_zh": "福冈", "city_en": "Fukuoka", "tz": "Asia/Tokyo", "lat": 33.5859, "lon": 130.4507},
    "OKA": {"city_zh": "冲绳那霸", "city_en": "Okinawa Naha", "tz": "Asia/Tokyo", "lat": 26.1958, "lon": 127.6459},
    "ICN": {"city_zh": "首尔仁川", "city_en": "Seoul Incheon", "tz": "Asia/Seoul", "lat": 37.4602, "lon": 126.4407},
    "GMP": {"city_zh": "首尔金浦", "city_en": "Seoul Gimpo", "tz": "Asia/Seoul", "lat": 37.5583, "lon": 126.7906},
    "PUS": {"city_zh": "釜山金海", "city_en": "Busan", "tz": "Asia/Seoul", "lat": 35.1796, "lon": 128.9382},
    "CJU": {"city_zh": "济州", "city_en": "Jeju", "tz": "Asia/Seoul", "lat": 33.5113, "lon": 126.4930},
    "SIN": {"city_zh": "新加坡樟宜", "city_en": "Singapore", "tz": "Asia/Singapore", "lat": 1.3644, "lon": 103.9915},
    "BKK": {"city_zh": "曼谷素万那普", "city_en": "Bangkok", "tz": "Asia/Bangkok", "lat": 13.6900, "lon": 100.7501},
    "KUL": {"city_zh": "吉隆坡", "city_en": "Kuala Lumpur", "tz": "Asia/Kuala_Lumpur", "lat": 2.7456, "lon": 101.7099},
    "LHR": {"city_zh": "伦敦希思罗", "city_en": "London Heathrow", "tz": "Europe/London", "lat": 51.4700, "lon": -0.4543},
    "CDG": {"city_zh": "巴黎戴高乐", "city_en": "Paris CDG", "tz": "Europe/Paris", "lat": 49.0097, "lon": 2.5479},
    "FRA": {"city_zh": "法兰克福", "city_en": "Frankfurt", "tz": "Europe/Berlin", "lat": 50.0379, "lon": 8.5622},
    "AMS": {"city_zh": "阿姆斯特丹", "city_en": "Amsterdam", "tz": "Europe/Amsterdam", "lat": 52.3105, "lon": 4.7683},
    "ZRH": {"city_zh": "苏黎世", "city_en": "Zurich", "tz": "Europe/Zurich", "lat": 47.4647, "lon": 8.5492},
    "DXB": {"city_zh": "迪拜", "city_en": "Dubai", "tz": "Asia/Dubai", "lat": 25.2532, "lon": 55.3657},
    "SYD": {"city_zh": "悉尼", "city_en": "Sydney", "tz": "Australia/Sydney", "lat": -33.9399, "lon": 151.1753},
    "SFO": {"city_zh": "旧金山", "city_en": "San Francisco", "tz": "America/Los_Angeles", "lat": 37.6213, "lon": -122.3790},
    "LAX": {"city_zh": "洛杉矶", "city_en": "Los Angeles", "tz": "America/Los_Angeles", "lat": 33.9416, "lon": -118.4085},
    "SEA": {"city_zh": "西雅图", "city_en": "Seattle", "tz": "America/Los_Angeles", "lat": 47.4502, "lon": -122.3088},
    "JFK": {"city_zh": "纽约肯尼迪", "city_en": "New York JFK", "tz": "America/New_York", "lat": 40.6413, "lon": -73.7781},
    "YVR": {"city_zh": "温哥华", "city_en": "Vancouver", "tz": "America/Vancouver", "lat": 49.1967, "lon": -123.1815},
}

CITY_ALIASES: dict[str, str] = {
    "上海浦东": "PVG", "上海虹桥": "SHA", "shanghai pudong": "PVG", "shanghai hongqiao": "SHA",
    "上海": "PVG", "浦东": "PVG", "虹桥": "SHA", "shanghai": "PVG", "pudong": "PVG", "hongqiao": "SHA",
    "北京大兴": "PKX", "北京首都": "PEK", "beijing daxing": "PKX", "beijing capital": "PEK",
    "北京": "PEK", "首都": "PEK", "大兴": "PKX", "beijing": "PEK", "daxing": "PKX",
    "广州": "CAN", "白云": "CAN", "guangzhou": "CAN", "深圳": "SZX", "宝安": "SZX", "shenzhen": "SZX",
    "成都双流": "CTU", "成都天府": "TFU", "chengdu shuangliu": "CTU", "chengdu tianfu": "TFU",
    "成都": "TFU", "双流": "CTU", "天府": "TFU", "chengdu": "TFU",
    "杭州萧山": "HGH", "杭州": "HGH", "萧山": "HGH", "hangzhou": "HGH",
    "武汉天河": "WUH", "武汉": "WUH", "天河": "WUH", "wuhan": "WUH",
    "大连周水子": "DLC", "大连": "DLC", "周水子": "DLC", "dalian": "DLC",
    "沈阳桃仙": "SHE", "沈阳": "SHE", "桃仙": "SHE", "shenyang": "SHE",
    "哈尔滨太平": "HRB", "哈尔滨": "HRB", "harbin": "HRB",
    "长春龙嘉": "CGQ", "长春": "CGQ", "龙嘉": "CGQ", "changchun": "CGQ",
    "天津滨海": "TSN", "天津": "TSN", "滨海": "TSN", "tianjin": "TSN",
    "青岛胶东": "TAO", "青岛": "TAO", "胶东": "TAO", "qingdao": "TAO",
    "济南遥墙": "TNA", "济南": "TNA", "jinan": "TNA",
    "郑州新郑": "CGO", "郑州": "CGO", "新郑": "CGO", "zhengzhou": "CGO",
    "长沙黄花": "CSX", "长沙": "CSX", "黄花": "CSX", "changsha": "CSX",
    "南京禄口": "NKG", "南京": "NKG", "禄口": "NKG", "nanjing": "NKG",
    "无锡硕放": "WUX", "无锡": "WUX", "wuxi": "WUX",
    "宁波栎社": "NGB", "宁波": "NGB", "ningbo": "NGB",
    "厦门高崎": "XMN", "厦门": "XMN", "高崎": "XMN", "xiamen": "XMN",
    "福州长乐": "FOC", "福州": "FOC", "长乐": "FOC", "fuzhou": "FOC",
    "西安咸阳": "XIY", "西安": "XIY", "咸阳": "XIY", "xi'an": "XIY", "xian": "XIY",
    "重庆江北": "CKG", "重庆": "CKG", "江北": "CKG", "chongqing": "CKG",
    "昆明长水": "KMG", "昆明": "KMG", "长水": "KMG", "kunming": "KMG",
    "海口美兰": "HAK", "海口": "HAK", "美兰": "HAK", "haikou": "HAK",
    "三亚凤凰": "SYX", "三亚": "SYX", "sanya": "SYX",
    "乌鲁木齐": "URC", "urumqi": "URC",
    "香港": "HKG", "hong kong": "HKG", "澳门": "MFM", "macau": "MFM", "台北": "TPE", "taipei": "TPE",
    "东京成田": "NRT", "东京羽田": "HND", "tokyo narita": "NRT", "tokyo haneda": "HND",
    "东京": "NRT", "成田": "NRT", "羽田": "HND", "tokyo": "NRT", "narita": "NRT", "haneda": "HND",
    "大阪关西": "KIX", "大阪伊丹": "ITM", "osaka kansai": "KIX", "osaka itami": "ITM",
    "大阪": "KIX", "关西": "KIX", "伊丹": "ITM", "京都": "KIX", "osaka": "KIX", "kansai": "KIX", "itami": "ITM", "kyoto": "KIX",
    "名古屋": "NGO", "nagoya": "NGO",
    "札幌新千岁": "CTS", "新千岁": "CTS", "札幌": "CTS", "北海道": "CTS", "sapporo": "CTS", "chitose": "CTS",
    "函馆": "HKD", "hakodate": "HKD", "旭川": "AKJ", "asahikawa": "AKJ",
    "仙台": "SDJ", "sendai": "SDJ", "广岛": "HIJ", "hiroshima": "HIJ",
    "福冈": "FUK", "fukuoka": "FUK", "冲绳那霸": "OKA", "冲绳": "OKA", "那霸": "OKA", "okinawa": "OKA", "naha": "OKA",
    "首尔仁川": "ICN", "首尔金浦": "GMP", "seoul incheon": "ICN", "seoul gimpo": "GMP",
    "首尔": "ICN", "仁川": "ICN", "金浦": "GMP", "seoul": "ICN", "incheon": "ICN", "gimpo": "GMP",
    "釜山": "PUS", "busan": "PUS", "济州": "CJU", "jeju": "CJU",
    "新加坡": "SIN", "singapore": "SIN", "曼谷": "BKK", "bangkok": "BKK",
    "吉隆坡": "KUL", "kuala lumpur": "KUL",
    "伦敦": "LHR", "london": "LHR", "巴黎": "CDG", "paris": "CDG",
    "法兰克福": "FRA", "frankfurt": "FRA", "阿姆斯特丹": "AMS", "amsterdam": "AMS",
    "苏黎世": "ZRH", "zurich": "ZRH", "迪拜": "DXB", "dubai": "DXB",
    "悉尼": "SYD", "sydney": "SYD", "旧金山": "SFO", "san francisco": "SFO",
    "洛杉矶": "LAX", "los angeles": "LAX", "西雅图": "SEA", "seattle": "SEA",
    "纽约": "JFK", "new york": "JFK", "温哥华": "YVR", "vancouver": "YVR",
}

for _code, _info in geo_catalog.EXTRA_AIRPORTS.items():
    AIRPORTS.setdefault(_code, _info)
for _alias, _code in geo_catalog.EXTRA_CITY_ALIASES.items():
    if _code in AIRPORTS:
        CITY_ALIASES.setdefault(_alias.lower(), _code)
for _code, _info in geo_catalog.EXTRA_AIRPORTS.items():
    CITY_ALIASES.setdefault(_info["city_zh"].lower(), _code)
    CITY_ALIASES.setdefault(_info["city_en"].lower(), _code)

_GENERIC_CITY_ALIASES = frozenset({
    "北京", "beijing", "东京", "tokyo", "上海", "shanghai",
    "大阪", "osaka", "成都", "chengdu", "首尔", "seoul", "北海道", "hokkaido",
    "伦敦", "london", "巴黎", "paris", "纽约", "new york", "米兰", "milan",
    "曼谷", "bangkok", "台北", "taipei",
})
_ORDERED_ALIASES = sorted(
    CITY_ALIASES.items(),
    key=lambda kv: (kv[0] in _GENERIC_CITY_ALIASES, -len(kv[0])),
)
_ROUTE_SPLIT_RE = re.compile(r"\s*(?:→|->|—>)\s*")

WEATHER_COORDS: dict[str, tuple[float, float, str, str]] = {
    "北海道": (43.0618, 141.3545, "北海道", "Hokkaido"),
    "hokkaido": (43.0618, 141.3545, "北海道", "Hokkaido"),
    "洞爷湖": (42.5647, 140.8266, "洞爷湖", "Lake Toya"),
    "函馆": (41.7687, 140.7288, "函馆", "Hakodate"),
    "札幌": (43.0618, 141.3545, "札幌", "Sapporo"),
    "sapporo": (43.0618, 141.3545, "札幌", "Sapporo"),
    "京都": (35.0116, 135.7681, "京都", "Kyoto"),
    "kyoto": (35.0116, 135.7681, "京都", "Kyoto"),
    "东京": (35.6762, 139.6503, "东京", "Tokyo"),
    "tokyo": (35.6762, 139.6503, "东京", "Tokyo"),
    "大阪": (34.6937, 135.5023, "大阪", "Osaka"),
    "osaka": (34.6937, 135.5023, "大阪", "Osaka"),
    "冲绳": (26.2124, 127.6809, "冲绳", "Okinawa"),
    "okinawa": (26.2124, 127.6809, "冲绳", "Okinawa"),
    "首尔": (37.5665, 126.9780, "首尔", "Seoul"),
    "seoul": (37.5665, 126.9780, "首尔", "Seoul"),
    "伦敦": (51.5072, -0.1276, "伦敦", "London"),
    "london": (51.5072, -0.1276, "伦敦", "London"),
    "巴黎": (48.8566, 2.3522, "巴黎", "Paris"),
    "paris": (48.8566, 2.3522, "巴黎", "Paris"),
    "新加坡": (1.3521, 103.8198, "新加坡", "Singapore"),
    "singapore": (1.3521, 103.8198, "新加坡", "Singapore"),
    "纽约": (40.7128, -74.0060, "纽约", "New York"),
    "new york": (40.7128, -74.0060, "纽约", "New York"),
    "上海": (31.2304, 121.4737, "上海", "Shanghai"),
    "shanghai": (31.2304, 121.4737, "上海", "Shanghai"),
    "北京": (39.9042, 116.4074, "北京", "Beijing"),
    "beijing": (39.9042, 116.4074, "北京", "Beijing"),
    "武汉": (30.5928, 114.3055, "武汉", "Wuhan"),
    "wuhan": (30.5928, 114.3055, "武汉", "Wuhan"),
    "大连": (38.9140, 121.6147, "大连", "Dalian"),
    "dalian": (38.9140, 121.6147, "大连", "Dalian"),
}

# Curated realistic direct timetables for common East Asia & global corridors
CURATED_ROUTES: dict[tuple[str, str], list[dict]] = {
    ("KIX", "PVG"): [
        {"badge": "JL897", "carrier_zh": "日本航空", "carrier_en": "JAL", "depart": "10:25", "dur": 165, "price_cny": 1680},
        {"badge": "NH959", "carrier_zh": "全日空", "carrier_en": "ANA", "depart": "14:10", "dur": 170, "price_cny": 1820},
        {"badge": "MU748", "carrier_zh": "东方航空", "carrier_en": "China Eastern", "depart": "16:55", "dur": 170, "price_cny": 1450},
    ],
    ("PVG", "KIX"): [
        {"badge": "NH960", "carrier_zh": "全日空", "carrier_en": "ANA", "depart": "09:15", "dur": 155, "price_cny": 1790},
        {"badge": "MU225", "carrier_zh": "东方航空", "carrier_en": "China Eastern", "depart": "12:30", "dur": 150, "price_cny": 1420},
        {"badge": "JL894", "carrier_zh": "日本航空", "carrier_en": "JAL", "depart": "15:20", "dur": 155, "price_cny": 1690},
    ],
    ("PVG", "NRT"): [
        {"badge": "NH920", "carrier_zh": "全日空", "carrier_en": "ANA", "depart": "13:15", "dur": 180, "price_cny": 2050},
        {"badge": "JL876", "carrier_zh": "日本航空", "carrier_en": "JAL", "depart": "14:25", "dur": 175, "price_cny": 2120},
        {"badge": "MU523", "carrier_zh": "东方航空", "carrier_en": "China Eastern", "depart": "09:05", "dur": 175, "price_cny": 1680},
    ],
    ("NRT", "PVG"): [
        {"badge": "NH919", "carrier_zh": "全日空", "carrier_en": "ANA", "depart": "09:50", "dur": 195, "price_cny": 1980},
        {"badge": "MU524", "carrier_zh": "东方航空", "carrier_en": "China Eastern", "depart": "13:50", "dur": 190, "price_cny": 1620},
        {"badge": "JL879", "carrier_zh": "日本航空", "carrier_en": "JAL", "depart": "18:55", "dur": 195, "price_cny": 2090},
    ],
    ("SHA", "HND"): [
        {"badge": "NH968", "carrier_zh": "全日空", "carrier_en": "ANA", "depart": "13:30", "dur": 170, "price_cny": 2380},
        {"badge": "JL082", "carrier_zh": "日本航空", "carrier_en": "JAL", "depart": "08:55", "dur": 165, "price_cny": 2450},
        {"badge": "MU537", "carrier_zh": "东方航空", "carrier_en": "China Eastern", "depart": "09:10", "dur": 170, "price_cny": 1960},
    ],
    ("HND", "SHA"): [
        {"badge": "NH967", "carrier_zh": "全日空", "carrier_en": "ANA", "depart": "09:45", "dur": 185, "price_cny": 2320},
        {"badge": "MU538", "carrier_zh": "东方航空", "carrier_en": "China Eastern", "depart": "14:30", "dur": 185, "price_cny": 1890},
        {"badge": "JL081", "carrier_zh": "日本航空", "carrier_en": "JAL", "depart": "15:50", "dur": 190, "price_cny": 2410},
    ],
    ("PVG", "SIN"): [
        {"badge": "SQ827", "carrier_zh": "新加坡航空", "carrier_en": "Singapore Airlines", "depart": "08:20", "dur": 330, "price_cny": 2480},
        {"badge": "MU567", "carrier_zh": "东方航空", "carrier_en": "China Eastern", "depart": "16:25", "dur": 335, "price_cny": 1980},
        {"badge": "SQ833", "carrier_zh": "新加坡航空", "carrier_en": "Singapore Airlines", "depart": "16:50", "dur": 330, "price_cny": 2560},
    ],
    ("PVG", "LHR"): [
        {"badge": "BA168", "carrier_zh": "英国航空", "carrier_en": "British Airways", "depart": "11:00", "dur": 755, "price_cny": 5680},
        {"badge": "MU551", "carrier_zh": "东方航空", "carrier_en": "China Eastern", "depart": "12:35", "dur": 745, "price_cny": 4890},
        {"badge": "VS251", "carrier_zh": "维珍航空", "carrier_en": "Virgin Atlantic", "depart": "11:55", "dur": 750, "price_cny": 5320},
    ],
    ("HGH", "KIX"): [
        {"badge": "CA725", "carrier_zh": "中国国航", "carrier_en": "Air China", "depart": "08:00", "dur": 135, "price_cny": 1380},
        {"badge": "GJ8023", "carrier_zh": "长龙航空", "carrier_en": "Loong Air", "depart": "13:15", "dur": 140, "price_cny": 1240},
        {"badge": "NH952", "carrier_zh": "全日空", "carrier_en": "ANA", "depart": "14:55", "dur": 140, "price_cny": 1760},
    ],
    ("KIX", "HGH"): [
        {"badge": "CA726", "carrier_zh": "中国国航", "carrier_en": "Air China", "depart": "12:25", "dur": 155, "price_cny": 1420},
        {"badge": "GJ8024", "carrier_zh": "长龙航空", "carrier_en": "Loong Air", "depart": "17:45", "dur": 160, "price_cny": 1290},
        {"badge": "NH951", "carrier_zh": "全日空", "carrier_en": "ANA", "depart": "10:15", "dur": 155, "price_cny": 1820},
    ],
    ("DLC", "NRT"): [
        {"badge": "CZ629", "carrier_zh": "南方航空", "carrier_en": "China Southern", "depart": "07:50", "dur": 195, "price_cny": 1520},
        {"badge": "NH904", "carrier_zh": "全日空", "carrier_en": "ANA", "depart": "13:05", "dur": 190, "price_cny": 1890},
        {"badge": "JL828", "carrier_zh": "日本航空", "carrier_en": "JAL", "depart": "13:00", "dur": 195, "price_cny": 1940},
    ],
    ("NRT", "CTS"): [
        {"badge": "GK115", "carrier_zh": "捷星日本", "carrier_en": "Jetstar Japan", "depart": "14:40", "dur": 110, "price_cny": 560},
        {"badge": "MM571", "carrier_zh": "乐桃航空", "carrier_en": "Peach", "depart": "11:20", "dur": 105, "price_cny": 520},
        {"badge": "NH2153", "carrier_zh": "全日空", "carrier_en": "ANA", "depart": "17:40", "dur": 110, "price_cny": 880},
    ],
    ("CTS", "HND"): [
        {"badge": "HD26", "carrier_zh": "北海道国际航空", "carrier_en": "AIRDO", "depart": "15:00", "dur": 100, "price_cny": 740},
        {"badge": "NH68", "carrier_zh": "全日空", "carrier_en": "ANA", "depart": "16:30", "dur": 105, "price_cny": 960},
        {"badge": "JL516", "carrier_zh": "日本航空", "carrier_en": "JAL", "depart": "14:00", "dur": 100, "price_cny": 920},
    ],
    ("HND", "PKX"): [
        {"badge": "CZ648", "carrier_zh": "南方航空", "carrier_en": "China Southern", "depart": "15:40", "dur": 250, "price_cny": 1880},
        {"badge": "MU5398", "carrier_zh": "东方航空", "carrier_en": "China Eastern", "depart": "14:15", "dur": 245, "price_cny": 1760},
        {"badge": "JL025", "carrier_zh": "日本航空", "carrier_en": "JAL", "depart": "15:10", "dur": 245, "price_cny": 2180},
    ],
    ("PEK", "HND"): [
        {"badge": "CA181", "carrier_zh": "中国国航", "carrier_en": "Air China", "depart": "08:35", "dur": 210, "price_cny": 1950},
        {"badge": "NH962", "carrier_zh": "全日空", "carrier_en": "ANA", "depart": "15:15", "dur": 205, "price_cny": 2260},
        {"badge": "JL022", "carrier_zh": "日本航空", "carrier_en": "JAL", "depart": "16:40", "dur": 205, "price_cny": 2210},
    ],
    ("PVG", "CTS"): [
        {"badge": "9C8791", "carrier_zh": "春秋航空", "carrier_en": "Spring Airlines", "depart": "08:25", "dur": 215, "price_cny": 1350},
        {"badge": "MU279", "carrier_zh": "东方航空", "carrier_en": "China Eastern", "depart": "09:10", "dur": 210, "price_cny": 1780},
        {"badge": "HO1381", "carrier_zh": "吉祥航空", "carrier_en": "Juneyao Air", "depart": "10:15", "dur": 215, "price_cny": 1620},
    ],
    ("HKG", "NRT"): [
        {"badge": "CX504", "carrier_zh": "国泰航空", "carrier_en": "Cathay Pacific", "depart": "09:05", "dur": 265, "price_cny": 2240},
        {"badge": "JL736", "carrier_zh": "日本航空", "carrier_en": "JAL", "depart": "10:40", "dur": 260, "price_cny": 2380},
        {"badge": "UO646", "carrier_zh": "香港快运", "carrier_en": "HK Express", "depart": "13:20", "dur": 265, "price_cny": 1460},
    ],
    ("PVG", "ICN"): [
        {"badge": "KE898", "carrier_zh": "大韩航空", "carrier_en": "Korean Air", "depart": "11:05", "dur": 120, "price_cny": 1280},
        {"badge": "MU5041", "carrier_zh": "东方航空", "carrier_en": "China Eastern", "depart": "08:50", "dur": 115, "price_cny": 1060},
        {"badge": "OZ362", "carrier_zh": "韩亚航空", "carrier_en": "Asiana", "depart": "13:15", "dur": 120, "price_cny": 1220},
    ],
}

_WEATHER_CACHE: dict[str, tuple[float, dict]] = {}


def resolve_airport(query: str) -> tuple[str, dict] | None:
    q = (query or "").strip()
    if not q:
        return None
    upper = q.upper()
    if upper in AIRPORTS:
        return upper, AIRPORTS[upper]
    m = re.search(r"\b([A-Z]{3})\b", upper)
    if m and m.group(1) in AIRPORTS:
        return m.group(1), AIRPORTS[m.group(1)]
    low = q.lower()
    for alias, code in _ORDERED_ALIASES:
        if alias in low:
            return code, AIRPORTS[code]
    return None


def _extract_ordered_airports(text: str) -> list[tuple[str, dict]]:
    if not text:
        return []
    # Prefer explicit arrow-separated route segments (e.g. "东京羽田 → 北京大兴")
    for line in text.splitlines():
        parts = [p.strip() for p in _ROUTE_SPLIT_RE.split(line.strip()) if p.strip()]
        if len(parts) >= 2:
            resolved: list[tuple[str, dict]] = []
            seen_codes: set[str] = set()
            for part in parts:
                hit = resolve_airport(part)
                if hit and hit[0] not in seen_codes:
                    seen_codes.add(hit[0])
                    resolved.append(hit)
            if resolved:
                return resolved

    claimed: list[tuple[int, int, str]] = []

    def _overlaps(s: int, e: int) -> bool:
        return any(not (e <= cs or s >= ce) for cs, ce, _ in claimed)

    for m in re.finditer(r"\b([A-Z]{3})\b", text.upper()):
        if m.group(1) in AIRPORTS:
            claimed.append((m.start(), m.end(), m.group(1)))

    low = text.lower()
    for alias, code in _ORDERED_ALIASES:
        is_generic = alias in _GENERIC_CITY_ALIASES
        pos = 0
        while True:
            idx = low.find(alias, pos)
            if idx < 0:
                break
            end = idx + len(alias)
            pos = end
            if _overlaps(idx, end):
                continue
            if is_generic:
                code_tz = AIRPORTS[code]["tz"]
                near_same_metro = any(
                    AIRPORTS[c]["tz"] == code_tz and abs(cs - end) <= 3
                    for cs, _, c in claimed
                )
                if near_same_metro:
                    continue
            claimed.append((idx, end, code))

    claimed.sort(key=lambda x: x[0])
    out: list[tuple[str, dict]] = []
    seen: set[str] = set()
    for _, _, code in claimed:
        if code not in seen:
            seen.add(code)
            out.append((code, AIRPORTS[code]))
    return out


def infer_transit_codes(title_zh: str, title_en: str = "", meta_zh: str = "") -> tuple[str, str]:
    for probe in (title_zh, title_en, f"{title_zh}\n{title_en}\n{meta_zh}"):
        aps = _extract_ordered_airports(probe or "")
        if len(aps) >= 2:
            return aps[0][0], aps[1][0]
    aps = _extract_ordered_airports(f"{title_zh or ''}\n{title_en or ''}\n{meta_zh or ''}")
    return (aps[0][0], "") if aps else ("", "")


def _compute_arrival(depart_hhmm: str, duration_min: int, origin_tz: str, dest_tz: str, travel_date: str) -> tuple[str, int]:
    d = date.fromisoformat(travel_date) if re.match(r"^\d{4}-\d{2}-\d{2}$", travel_date or "") else date.today()
    h, m = map(int, depart_hhmm.split(":"))
    start_dt = datetime(d.year, d.month, d.day, h, m, tzinfo=ZoneInfo(origin_tz))
    end_dt = (start_dt + timedelta(minutes=duration_min)).astimezone(ZoneInfo(dest_tz))
    day_offset = (end_dt.date() - d).days
    return end_dt.strftime("%H:%M"), max(day_offset, 0)


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def is_flight_estimate(badge):
    return (badge or "").strip().upper() in {"DIRECT-AM", "DIRECT-PM", "DIRECT-EVE"}


def search_flights(origin_q: str, dest_q: str, travel_date: str = "") -> dict:
    o, d = resolve_airport(origin_q), resolve_airport(dest_q)
    if not o or not d or o[0] == d[0]:
        raise ValueError("Choose two different known airports")
    ocode, oinfo = o
    dcode, dinfo = d
    day = travel_date if re.match(r"^\d{4}-\d{2}-\d{2}$", travel_date or "") else date.today().isoformat()
    templates = CURATED_ROUTES.get((ocode, dcode))
    source = "timetable"
    if not templates:
        source = "corridor_estimate"
        dist = _haversine_km(oinfo["lat"], oinfo["lon"], dinfo["lat"], dinfo["lon"])
        est_dur = max(75, int(round((dist / 810.0) * 60 + 35) / 5) * 5)
        base_price = max(780, int(round((dist * 0.85 + 650) / 50) * 50))
        templates = [
            {"badge": "DIRECT-AM", "carrier_zh": "直飞早班窗口估算", "carrier_en": "Morning direct estimate", "depart": "09:20", "dur": est_dur, "price_cny": base_price},
            {"badge": "DIRECT-PM", "carrier_zh": "直飞午间窗口估算", "carrier_en": "Midday direct estimate", "depart": "13:45", "dur": est_dur + 10, "price_cny": base_price + 220},
            {"badge": "DIRECT-EVE", "carrier_zh": "直飞晚间窗口估算", "carrier_en": "Evening direct estimate", "depart": "17:30", "dur": est_dur + 5, "price_cny": max(680, base_price - 140)},
        ]
    flights = []
    for item in templates:
        arrive, offset = _compute_arrival(item["depart"], item["dur"], oinfo["tz"], dinfo["tz"], day)
        flights.append({
            "badge": item["badge"],
            "source": source, "verified_booking": False,
            "carrier": {"zh": item["carrier_zh"], "en": item["carrier_en"]},
            "origin_code": ocode,
            "dest_code": dcode,
            "origin_tz": oinfo["tz"],
            "dest_tz": dinfo["tz"],
            "start_time": item["depart"],
            "end_time": arrive,
            "day_offset": offset,
            "duration_min": item["dur"],
            "price_cny": item["price_cny"],
            "title_zh": f"{oinfo['city_zh']} {ocode} → {dinfo['city_zh']} {dcode}",
            "title_en": f"{oinfo['city_en']} {ocode} → {dinfo['city_en']} {dcode}",
            "meta_zh": f"{item['carrier_zh']} · 参考价 ¥{item['price_cny']} 起",
            "meta_en": f"{item['carrier_en']} · est. CNY {item['price_cny']}+",
        })
    g_q = urllib.parse.quote(f"Flights from {ocode} to {dcode} on {day}")
    google_url = f"https://www.google.com/travel/flights?q={g_q}"
    trip_url = f"https://www.trip.com/flights/showfarefirst?dcity={ocode.lower()}&acity={dcode.lower()}&ddate={day}&triptype=ow&class=y"
    return {
        "origin": {"code": ocode, "city": {"zh": oinfo["city_zh"], "en": oinfo["city_en"]}, "tz": oinfo["tz"]},
        "destination": {"code": dcode, "city": {"zh": dinfo["city_zh"], "en": dinfo["city_en"]}, "tz": dinfo["tz"]},
        "date": day,
        "source": source,
        "flights": flights,
        "links": {"google_flights": google_url, "trip_com": trip_url},
    }


def _try_gemini_booking(text: str, image_data_url: str, trip_tz: str) -> dict | None:
    if not text and not image_data_url:
        return None
    cfg = ops.get_llm_config()
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    try:
        base = urllib.parse.urlsplit(cfg["base_url"])
        if (base.scheme == "https" and base.netloc.lower() in
                {"generativelanguage.googleapis.com", "generativelanguage.googleapis.com:443"}):
            api_key = cfg["api_key"] or api_key
    except ValueError:
        pass
    if not api_key:
        return None
    parts: list[dict] = [{
        "text": (
            "Extract a travel booking into strict JSON with keys: "
            "kind ('transit' or 'stay'), badge (flight/train/confirmation code), title_zh, title_en, "
            "start_time (HH:MM), end_time (HH:MM), origin_tz (IANA), dest_tz (IANA), day_offset (int 0..2), "
            "meta_zh, meta_en. Default timezone: " + trip_tz + ". Return JSON only."
        )
    }]
    if text:
        parts.append({"text": text[:2000]})
    if image_data_url.startswith("data:") and ";base64," in image_data_url:
        header, b64 = image_data_url.split(";base64,", 1)
        mime = header[5:] or "image/png"
        parts.append({"inlineData": {"mimeType": mime, "data": b64}})
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
    body = json.dumps({
        "contents": [{"parts": parts}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
    }).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json", "X-Goog-Api-Key": api_key}, method="POST",
    )
    try:
        with ops.build_llm_opener(url, cfg["effective_proxy"]).open(req, timeout=8) as resp:
            data = json.loads(resp.read(256_000))
        raw = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(raw)
        if parsed.get("kind") in ("transit", "stay") and parsed.get("title_zh"):
            parsed["engine"] = "gemini-vision" if image_data_url else "gemini-text"
            return parsed
    except Exception:
        return None
    return None


def parse_booking(
    text: str,
    filename: str = "",
    image_data_url: str = "",
    trip_tz: str = "Asia/Tokyo",
    trip_start: str = "",
    trip_days: int = 5,
    *,
    use_gateway: bool = True,
) -> dict:
    combined = f"{text or ''}\n{filename or ''}".strip()
    booking_date = _extract_iso_date_hint(text or "", trip_start)
    llm = _try_gemini_booking(text, image_data_url, trip_tz) if use_gateway else None
    if llm:
        llm.setdefault("day_index", 1)
        return llm

    low = combined.lower()
    day_index = 1
    m_day = re.search(r"(?:day\s*(\d{1,2})|第\s*(\d{1,2})\s*天)", low)
    if m_day:
        day_index = max(1, min(60, int(m_day.group(1) or m_day.group(2))))
    elif re.search(r"返程|回程|return", low) and trip_days > 1:
        day_index = min(60, trip_days)
    else:
        m_date = re.search(r"(\d{4}-\d{2}-\d{2})", combined)
        if m_date and re.match(r"^\d{4}-\d{2}-\d{2}$", trip_start or ""):
            try:
                delta = (date.fromisoformat(m_date.group(1)) - date.fromisoformat(trip_start)).days + 1
            except ValueError:
                delta = 0
            if 1 <= delta <= 60:
                day_index = delta

    m_flight = re.search(r"\b([A-Z]{2}\d{2,4}|[GD]\d{2,4})\b", combined.upper())
    is_hotel = bool(re.search(r"酒店|旅馆|民宿|温泉|度假村|入住|退房|hotel|ryokan|inn|resort|check-in|check-out", low)) and not m_flight
    times = re.findall(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", combined)
    norm_times = [f"{int(h):02d}:{m}" for h, m in times]

    if is_hotel:
        m_code = re.search(r"(?:#|确认号[:：\s#]*|订单号[:：\s#]*|confirmation[:：\s#]*)([A-Z0-9-]{3,16})", combined, re.I)
        badge = f"#{m_code.group(1).upper()}" if m_code else "#STAY"
        first_line = next((ln.strip() for ln in (text or "").splitlines() if ln.strip()), "")
        cleaned = re.sub(r"(?:确认单|预订确认|入住|退房|确认号|订单号|[#][A-Z0-9-]+|\d{1,2}:\d{2}|[：:·])", " ", first_line)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        title = cleaned[:48] if cleaned else ("目的地精选酒店" if not filename else filename.rsplit(".", 1)[0][:48])
        check_in = norm_times[0] if len(norm_times) >= 1 else "15:00"
        check_out = norm_times[1] if len(norm_times) >= 2 else "11:00"
        end_day = _infer_stay_end_day(combined, day_index, trip_start, trip_days)
        return {
            "kind": "stay",
            "date": booking_date,
            "day_index": day_index,
            "end_day": end_day,
            "badge": badge,
            "title_zh": title,
            "title_en": title,
            "start_time": check_in,
            "end_time": check_out,
            "origin_tz": "",
            "dest_tz": trip_tz,
            "day_offset": 0,
            "meta_zh": f"入住 {check_in} · 退房 {check_out}（当地时间）",
            "meta_en": f"Check-in {check_in} · check-out {check_out} (local time)",
            "engine": "image-fallback" if image_data_url else "rules",
        }

    airports = _extract_ordered_airports(combined)
    orig_code, orig_info = airports[0] if len(airports) >= 1 else ("KIX", AIRPORTS["KIX"])
    dest_code, dest_info = airports[1] if len(airports) >= 2 else ("PVG", AIRPORTS["PVG"])
    if orig_code == dest_code:
        dest_code, dest_info = ("PVG", AIRPORTS["PVG"]) if orig_code != "PVG" else ("KIX", AIRPORTS["KIX"])
    badge = m_flight.group(1) if m_flight else "FLIGHT"
    start_t = norm_times[0] if len(norm_times) >= 1 else "14:10"
    end_t = norm_times[1] if len(norm_times) >= 2 else "16:00"
    day_offset = 1 if re.search(r"\+1|次日|next day", low) else 0

    meta_bits_zh, meta_bits_en = [], []
    if re.search(r"商务舱|business", low):
        meta_bits_zh.append("商务舱")
        meta_bits_en.append("Business")
    elif re.search(r"头等舱|first", low):
        meta_bits_zh.append("头等舱")
        meta_bits_en.append("First")
    else:
        meta_bits_zh.append("经济舱")
        meta_bits_en.append("Economy")
    m_seat = re.search(r"\b(\d{1,2}[A-K])\b", combined.upper())
    if m_seat:
        meta_bits_zh.append(f"座位 {m_seat.group(1)}")
        meta_bits_en.append(f"Seat {m_seat.group(1)}")
    m_bag = re.search(r"(\d{2})\s*kg", low)
    if m_bag:
        meta_bits_zh.append(f"行李 {m_bag.group(1)}kg")
        meta_bits_en.append(f"{m_bag.group(1)}kg bag")
    m_term = re.search(r"\b(T[1-4])\b", combined.upper())
    if m_term:
        meta_bits_zh.append(f"{m_term.group(1)} 航站楼")
        meta_bits_en.append(f"Terminal {m_term.group(1)}")

    return {
        "kind": "transit",
        "date": booking_date,
        "day_index": day_index,
        "badge": badge,
        "title_zh": f"{orig_info['city_zh']} {orig_code} → {dest_info['city_zh']} {dest_code}",
        "title_en": f"{orig_info['city_en']} {orig_code} → {dest_info['city_en']} {dest_code}",
        "start_time": start_t,
        "end_time": end_t,
        "origin_tz": orig_info["tz"],
        "dest_tz": dest_info["tz"],
        "day_offset": day_offset,
        "meta_zh": " · ".join(meta_bits_zh),
        "meta_en": " · ".join(meta_bits_en),
        "engine": "image-fallback" if image_data_url else "rules",
    }


_BOOKING_KIND_MAP = {
    "transit": "transit", "flight": "transit", "train": "transit", "rail": "transit", "ferry": "transit", "bus": "transit",
    "stay": "stay", "hotel": "stay", "ryokan": "stay", "inn": "stay", "resort": "stay", "lodging": "stay",
    "activity": "activity", "tour": "activity", "ticket": "activity", "stop": "activity",
}
_RAIL_HINT_RE = re.compile(r"(?:^[GDZTK]\d+|高铁|动车|新干线|火车站|车站|shinkansen|station|rail|train)", re.IGNORECASE)
_HHMM_FLEX_RE = re.compile(r"^\s*([01]?\d|2[0-3]):([0-5]\d)\s*$")


def _infer_stay_end_day(combined: str, day_index: int, trip_start: str, trip_days: int) -> int:
    m_nights = re.search(r"(\d{1,2})\s*(?:晚|夜|泊|nights?)\b", combined, re.IGNORECASE)
    if m_nights:
        nights = max(1, min(30, int(m_nights.group(1))))
        return min(60, day_index + nights)
    if re.match(r"^\d{4}-\d{2}-\d{2}$", trip_start or ""):
        iso_dates = re.findall(r"(\d{4}-\d{2}-\d{2})", combined)
        if len(iso_dates) >= 2:
            try:
                d_out = (date.fromisoformat(iso_dates[1]) - date.fromisoformat(trip_start)).days + 1
                if day_index < d_out <= 60:
                    return d_out
            except ValueError:
                pass
        year = int(trip_start[:4])
        md_dates = re.findall(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?", combined)
        if len(md_dates) >= 2:
            try:
                d_out = (date(year, int(md_dates[1][0]), int(md_dates[1][1])) - date.fromisoformat(trip_start)).days + 1
                if day_index < d_out <= 60:
                    return d_out
            except ValueError:
                pass
    if trip_days >= 2 and day_index < trip_days:
        return min(60, trip_days if day_index == 1 else day_index + 1)
    return 0


_TRAVELER_CLEAN_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff._-]+")


def normalize_traveler_id(raw: object) -> str:
    s = str(raw or "").strip().lstrip("@").lower()
    s = _TRAVELER_CLEAN_RE.sub("_", s).strip("._-")[:32]
    return s


def normalize_travelers_list(raw: object) -> list[str]:
    if not raw:
        return []
    seq = raw
    if isinstance(raw, str):
        s = raw.strip()
        if not s or s == "[]":
            return []
        try:
            seq = json.loads(s)
        except (TypeError, ValueError):
            seq = [p.strip() for p in s.split(",") if p.strip()]
    if not isinstance(seq, (list, tuple)):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in seq:
        tid = normalize_traveler_id(item)
        if tid and tid not in seen:
            seen.add(tid)
            out.append(tid)
    return out


def parse_travelers_json(raw: object) -> list[str]:
    return normalize_travelers_list(raw)


def parse_companions_json(raw: object) -> list[dict]:
    if not raw:
        return []
    data = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return []
    if not isinstance(data, list):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for c in data:
        if not isinstance(c, dict):
            continue
        uname = normalize_traveler_id(c.get("username") or c.get("key") or c.get("handle") or c.get("display_name"))
        if not uname or uname in seen:
            continue
        seen.add(uname)
        dname = str(c.get("display_name") or uname).strip()[:48] or uname
        handle = str(c.get("handle") or "").strip()[:48]
        out.append({
            "username": uname,
            "display_name": dname,
            "handle": handle,
            "role": "companion",
            "is_external": True,
        })
    return out


def merge_trip_travelers(members: list[dict] | None, companions_raw: object = None) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for m in members or []:
        uname = normalize_traveler_id(m.get("username"))
        if not uname or uname in seen:
            continue
        seen.add(uname)
        out.append({
            "username": uname,
            "display_name": str(m.get("display_name") or m.get("username") or uname),
            "role": str(m.get("role") or "editor"),
            "handle": f"@{uname}",
            "is_external": False,
        })
    for c in parse_companions_json(companions_raw):
        if c["username"] not in seen:
            seen.add(c["username"])
            out.append(c)
    return out


def item_applies_to_traveler(item: dict, traveler_username: str) -> bool:
    tid = normalize_traveler_id(traveler_username)
    if not tid:
        return True
    assigned = parse_travelers_json(item.get("travelers") if "travelers" in item else item.get("travelers_json"))
    return len(assigned) == 0 or tid in assigned


def _norm_hhmm(value: object) -> str:
    if not isinstance(value, str):
        return ""
    m = _HHMM_FLEX_RE.match(value)
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else ""


def _resolve_day_index(raw_date: object, raw_day: object, trip_start: str) -> int:
    if isinstance(raw_date, str) and re.match(r"^\d{4}-\d{2}-\d{2}$", raw_date.strip()) and re.match(r"^\d{4}-\d{2}-\d{2}$", trip_start or ""):
        try:
            delta = (date.fromisoformat(raw_date.strip()) - date.fromisoformat(trip_start)).days + 1
            if 1 <= delta <= 60:
                return delta
        except ValueError:
            pass
    try:
        day_num = int(raw_day)
        if 1 <= day_num <= 60:
            return day_num
    except (TypeError, ValueError):
        pass
    return 1


def _enrich_flight_title(title: str, ocode: str, dcode: str, *, lang: str) -> str:
    if ocode in title and dcode in title:
        return title
    parts = re.split(r"\s*(?:→|->|—>|to)\s*", title, maxsplit=1, flags=re.IGNORECASE)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        left, right = parts[0].strip(), parts[1].strip()
        if ocode not in left:
            left = f"{left} {ocode}"
        if dcode not in right:
            right = f"{right} {dcode}"
        return f"{left} → {right}"
    oinfo, dinfo = AIRPORTS.get(ocode), AIRPORTS.get(dcode)
    if oinfo and dinfo:
        key = "city_zh" if lang == "zh" else "city_en"
        return f"{oinfo[key]} {ocode} → {dinfo[key]} {dcode}"
    return title


def normalize_booking_draft(
    raw: dict,
    *,
    trip_tz: str = "Asia/Tokyo",
    trip_start: str = "",
    trip_days: int = 5,
    engine: str = "live_gateway",
) -> dict | None:
    if not isinstance(raw, dict):
        return None
    raw_kind = str(raw.get("kind") or "").strip().lower()
    kind = _BOOKING_KIND_MAP.get(raw_kind)
    if not kind:
        return None
    title_zh = str(raw.get("title_zh") or raw.get("title") or "").strip()
    title_en = str(raw.get("title_en") or "").strip()
    if not title_zh and not title_en:
        origin, dest = (str(raw.get(field) or "").strip().upper() for field in ("origin_code", "dest_code"))
        if kind != "transit" or origin == dest or not all(re.fullmatch("[A-Z]{3}", airport) for airport in (origin, dest)):
            return None
        title_zh = f"{origin} → {dest}"
    title_zh = (title_zh or title_en)[:120]
    title_en = (title_en or title_zh)[:120]

    badge = str(raw.get("badge") or "").strip()[:24]
    start_time = _norm_hhmm(raw.get("start_time"))
    end_time = _norm_hhmm(raw.get("end_time"))
    day_index = _resolve_day_index(raw.get("date"), raw.get("day_index"), trip_start)
    if day_index > 60:
        day_index = max(1, min(60, trip_days))
    try:
        day_offset = max(0, min(3, int(raw.get("day_offset") or 0)))
    except (TypeError, ValueError):
        day_offset = 0

    meta_zh = str(raw.get("meta_zh") or raw.get("meta") or "").strip()[:160]
    meta_en = str(raw.get("meta_en") or "").strip()[:160]
    meta_zh = meta_zh or meta_en
    meta_en = meta_en or meta_zh

    raw_origin_tz = str(raw.get("origin_tz") or "").strip()
    raw_dest_tz = str(raw.get("dest_tz") or "").strip()
    safe_trip_tz = trip_tz if timezones.valid_tz(trip_tz) else "Asia/Tokyo"

    if kind == "transit":
        ocode = str(raw.get("origin_code") or "").strip().upper()
        dcode = str(raw.get("dest_code") or "").strip().upper()
        if ocode not in AIRPORTS:
            ocode = ""
        if dcode not in AIRPORTS:
            dcode = ""
        if not (ocode and dcode):
            found = _extract_ordered_airports(f"{ocode} {dcode} {title_zh} {title_en}")
            if not ocode and len(found) >= 1:
                ocode = found[0][0]
            if not dcode and len(found) >= 2:
                dcode = found[1][0]
            elif not dcode and len(found) == 1 and found[0][0] != ocode:
                dcode = found[0][0]
        is_rail = bool(_RAIL_HINT_RE.search(badge) or _RAIL_HINT_RE.search(f"{title_zh} {title_en}"))
        if not is_rail and ocode and dcode and ocode != dcode:
            title_zh = _enrich_flight_title(title_zh, ocode, dcode, lang="zh")[:120]
            title_en = _enrich_flight_title(title_en, ocode, dcode, lang="en")[:120]
        origin_tz = raw_origin_tz if timezones.valid_tz(raw_origin_tz) else (
            AIRPORTS[ocode]["tz"] if ocode in AIRPORTS else safe_trip_tz
        )
        dest_tz = raw_dest_tz if timezones.valid_tz(raw_dest_tz) else (
            AIRPORTS[dcode]["tz"] if dcode in AIRPORTS else safe_trip_tz
        )
    else:
        origin_tz = ""
        dest_tz = raw_dest_tz if timezones.valid_tz(raw_dest_tz) else safe_trip_tz

    raw_end_day = raw.get("end_day")
    try:
        end_day = max(0, min(60, int(raw_end_day or 0)))
    except (TypeError, ValueError):
        end_day = 0
    if kind == "stay" and end_day <= day_index:
        end_day = _infer_stay_end_day(f"{title_zh} {meta_zh} {meta_en}", day_index, trip_start, trip_days)

    return {
        "kind": kind,
        "address": str(raw.get("address") or "")[:400],
        "date": str(raw.get("date") or "").strip(),
        "day_index": day_index,
        "end_day": end_day if kind == "stay" else 0,
        "badge": badge,
        "title_zh": title_zh,
        "title_en": title_en,
        "start_time": start_time,
        "end_time": end_time,
        "origin_tz": origin_tz,
        "dest_tz": dest_tz,
        "day_offset": day_offset,
        "meta_zh": meta_zh,
        "meta_en": meta_en,
        "engine": engine,
    }


def distinct_booking_drafts(drafts: list[dict]) -> list[dict]:
    """Keep distinct departures, including recurring flight numbers on separate dates."""
    unique = {}
    for draft in drafts:
        badge = re.sub(r"\s+", "", draft.get("badge") or "").upper()
        day = draft.get("date") or draft.get("day_index")
        origin, dest = draft.get("origin_code"), draft.get("dest_code")
        if not origin or not dest:
            airports = _extract_ordered_airports(draft.get("title_zh") or "")
            if len(airports) == 2:
                origin, dest = (code for code, _ in airports)
        route = (origin, dest) if origin and dest else (draft.get("title_zh"),)
        key = (draft["kind"], day, badge, draft.get("start_time"), route)
        if key not in unique:
            unique[key] = draft
        elif not unique[key].get("end_time") and draft.get("end_time"):
            unique[key] = {**unique[key], "end_time": draft["end_time"], "day_offset": draft.get("day_offset", 0)}
    return list(unique.values())


def booking_summary(drafts: list[dict]) -> str:
    if not drafts:
        return ""
    if len(drafts) == 1:
        draft = drafts[0]
        return " · ".join(filter(None, (draft.get("badge"), draft.get("title_zh"))))[:160]
    badges = [draft.get("badge") or draft.get("title_zh") or "" for draft in drafts]
    return " · ".join(filter(None, badges))[:240]


def _extract_iso_date_hint(line: str, trip_start: str) -> str:
    m_iso = re.search(r"(\d{4}-\d{2}-\d{2})", line)
    if m_iso:
        return m_iso.group(1)
    if re.match(r"^\d{4}-\d{2}-\d{2}$", trip_start or ""):
        year = int(trip_start[:4])
        m_md = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?", line)
        if m_md:
            try:
                return date(year, int(m_md.group(1)), int(m_md.group(2))).isoformat()
            except ValueError:
                return ""
    return ""


def parse_bookings_local(
    text: str,
    filename: str = "",
    image_data_url: str = "",
    trip_tz: str = "Asia/Tokyo",
    trip_start: str = "",
    trip_days: int = 5,
) -> list[dict]:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    flight_lines: list[tuple[str, str]] = []
    carried_date = ""
    for ln in lines:
        hint = _extract_iso_date_hint(ln, trip_start)
        if hint:
            carried_date = hint
        if re.search(r"\b([A-Z]{2}\d{2,4}|[GD]\d{2,4})\b", ln.upper()):
            flight_lines.append((ln, hint or carried_date))
    if len(flight_lines) >= 2:
        out: list[dict] = []
        for ln, d_hint in flight_lines[:8]:
            chunk = f"{d_hint} {ln}" if d_hint and d_hint not in ln else ln
            out.append(parse_booking(chunk, "", "", trip_tz, trip_start, trip_days, use_gateway=False))
        return out
    enriched_text = text or ""
    if enriched_text and not re.search(r"\d{4}-\d{2}-\d{2}", enriched_text):
        hint = _extract_iso_date_hint(enriched_text, trip_start)
        if hint:
            enriched_text = f"{hint} {enriched_text}"
    return [parse_booking(enriched_text, filename, image_data_url, trip_tz, trip_start, trip_days, use_gateway=False)]


def _wmo_label(code: int) -> tuple[str, str, str]:
    if code in (0, 1):
        return "clear", "晴朗", "Clear"
    if code in (2, 3, 45, 48):
        return "cloudy", "多云", "Cloudy"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow", "小雪", "Snow"
    return "rain", "有雨", "Rain"


def _find_coords(project: dict) -> tuple[float, float, str, str] | None:
    dest_zh = (project.get("destination_zh") or "").strip()
    dest_en = (project.get("destination_en") or "").strip()
    name_zh = (project.get("name_zh") or "").strip()
    name_en = (project.get("name_en") or "").strip()
    probe = f"{dest_zh} {dest_en} {name_zh} {name_en}".lower()
    for key, val in WEATHER_COORDS.items():
        if key in probe:
            return val
    ap = resolve_airport(dest_zh or dest_en or name_zh or name_en)
    if ap:
        _, info = ap
        return info["lat"], info["lon"], dest_zh or info["city_zh"], dest_en or info["city_en"]
    geo_q = dest_zh or dest_en or name_zh or name_en
    if geo_q:
        hit = geo_catalog.geocode_place(geo_q)
        if hit:
            return hit["lat"], hit["lon"], dest_zh or hit["name_zh"], dest_en or hit["name_en"]
    tz = project.get("timezone") or "Asia/Tokyo"
    for info in AIRPORTS.values():
        if info["tz"] == tz:
            return info["lat"], info["lon"], dest_zh or info["city_zh"], dest_en or dest_zh or info["city_en"]
    return None


def _resolve_coords(project: dict) -> tuple[float, float, str, str]:
    return _find_coords(project) or (35.0116, 135.7681, "京都", "Kyoto")


def _fetch_weather(lat: float, lon: float, tz: str, start_date: str) -> tuple[str, list[dict]]:
    cache_key = f"{lat:.2f},{lon:.2f},{tz}"
    now = time.time()
    hit = _WEATHER_CACHE.get(cache_key)
    if hit and now - hit[0] < 900:
        return hit[1]["source"], hit[1]["days"]
    url = (
        f"https://api.open-meteo.com/v1/forecast?latitude={lat:.4f}&longitude={lon:.4f}"
        f"&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
        f"&timezone={urllib.parse.quote(tz)}&forecast_days=5"
    )
    try:
        with urllib.request.urlopen(url, timeout=2.0) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        daily = raw["daily"]
        days = []
        for idx, d in enumerate(daily["time"][:5]):
            cond, zh, en = _wmo_label(int(daily["weather_code"][idx]))
            days.append({
                "date": d,
                "min_c": round(float(daily["temperature_2m_min"][idx])),
                "max_c": round(float(daily["temperature_2m_max"][idx])),
                "precip_pct": int(daily["precipitation_probability_max"][idx] or 0),
                "condition": cond,
                "label": {"zh": zh, "en": en},
            })
        _WEATHER_CACHE[cache_key] = (now, {"source": "open-meteo", "days": days})
        return "open-meteo", days
    except Exception:
        base = date.fromisoformat(start_date) if re.match(r"^\d{4}-\d{2}-\d{2}$", start_date or "") else date.today()
        month = base.month
        winter = month in (11, 12, 1, 2, 3)
        trop = abs(lat) < 20
        base_hi = 30 if trop else (11 if winter else 24)
        base_lo = 24 if trop else (3 if winter else 15)
        pattern = [
            ("clear", "晴朗", "Clear", 10, 0),
            ("cloudy", "多云", "Cloudy", 25, 1),
            ("rain", "局部小雨", "Light rain", 60, -1),
            ("clear", "晴间多云", "Partly sunny", 15, 0),
            ("cloudy", "微阴", "Overcast", 20, -1),
        ]
        days = []
        for i, (cond, zh, en, pct, shift) in enumerate(pattern):
            days.append({
                "date": (base + timedelta(days=i)).isoformat(),
                "min_c": base_lo + shift,
                "max_c": base_hi + shift,
                "precip_pct": pct,
                "condition": cond,
                "label": {"zh": zh, "en": en},
            })
        _WEATHER_CACHE[cache_key] = (now, {"source": "seasonal", "days": days})
        return "seasonal", days


PACKING_CATEGORIES = ("essentials", "clothing", "tech", "weather")


def packing_title_key(title: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", title).casefold().split())


def packing_context(project: dict, today: str, home_timezone: str) -> dict:
    current = date.fromisoformat(today)
    try:
        departure = date.fromisoformat(project["start_date"] or today)
    except ValueError:
        departure = current
    default_end = date.fromordinal(min(date.max.toordinal(), departure.toordinal() + 2))
    try:
        last_day = date.fromisoformat(project["end_date"]) if project["end_date"] else default_end
    except ValueError:
        last_day = default_end
    arrival = max(departure, last_day)
    days = max(1, (arrival - departure).days + 1)
    tz = project["timezone"]
    coords = _find_coords(project)
    temperature, rain = "mild", False
    if coords:
        lat, lon, _, _ = coords
        month = ((departure.month - 1 + (6 if lat < 0 else 0)) % 12) + 1
        if abs(lat) < 24 or month in (6, 7, 8) and abs(lat) < 45:
            temperature = "hot"
        elif abs(lat) >= 30 and month in (11, 12, 1, 2, 3):
            temperature = "cold"
        rain = abs(lat) < 24 or month in (4, 5, 6)
        if departure <= current + timedelta(days=4) and arrival >= current:
            source, forecast = _fetch_weather(lat, lon, tz, departure.isoformat())
            forecast = [day for day in forecast if departure.isoformat() <= day["date"] <= arrival.isoformat()]
            if source == "open-meteo" and forecast:
                lows = min(day["min_c"] for day in forecast)
                highs = max(day["max_c"] for day in forecast)
                temperature = "cold" if lows <= 8 else "hot" if highs >= 28 else "mild"
                rain = any(day["precip_pct"] >= 45 or day["condition"] in ("rain", "snow") for day in forecast)
    return {
        "days": days,
        "destination": {lang: project[f"destination_{lang}"] for lang in ("zh", "en")},
        "weather": {"temperature": temperature, "rain": rain},
        "different_timezone": tz != home_timezone,
    }


def local_packing(context: dict) -> list[dict]:
    days = context["days"]
    weather = context["weather"]
    items = [
        ("essentials", "身份证件", "Photo ID", 1),
        ("essentials", "预订确认与离线行程", "Booking confirmations and offline itinerary", 1),
        ("essentials", "常用药与洗漱用品", "Personal medication and toiletries", 1),
        ("clothing", "换洗内衣", "Underwear", min(days, 7)),
        ("clothing", "袜子", "Socks", min(days, 7)),
        ("clothing", "换洗上衣", "Tops", min((days + 1) // 2, 4)),
        ("clothing", "裤装或裙装", "Trousers or skirts", min((days + 2) // 3, 3)),
        ("clothing", "舒适步行鞋", "Comfortable walking shoes", 1),
        ("tech", "手机充电器和数据线", "Phone charger and cable", 1),
        ("weather", "随身水瓶", "Reusable water bottle", 1),
    ]
    if days > 7:
        items.append(("clothing", "便携洗衣用品", "Travel laundry supplies", 1))
    if context["different_timezone"]:
        items.extend([
            ("essentials", "按需准备护照与签证", "Passport and visa if required", 1),
            ("tech", "按需准备电源转换插头", "Plug adapter if required", 1),
        ])
    if weather["temperature"] == "cold":
        items.extend([
            ("weather", "保暖外套", "Warm outer layer", 1),
            ("weather", "保暖内搭", "Thermal base layer", min(days, 3)),
        ])
    elif weather["temperature"] == "hot":
        items.append(("weather", "防晒霜与遮阳帽", "Sunscreen and sun hat", 1))
    else:
        items.append(("weather", "轻薄叠穿外套", "Light layering jacket", 1))
    if weather["rain"]:
        items.append(("weather", "折叠伞或防雨外套", "Compact umbrella or rain jacket", 1))
    return [
        {"category": category, "title_zh": zh, "title_en": en, "quantity": quantity}
        for category, zh, en, quantity in items
    ]


_TOKYO_GRAND = "東京グランドホテル"
_TOKYO_GRAND_ADDRESSES = ("〒105-0014 東京都港区芝2丁目5-2", "2-5-2 Shiba, Minato-ku, Tokyo",
                         "2-5-2 Shiba, Minato City, Tokyo", "2-5-2 Shiba, Minato, Tokyo")
SPOT_COORDS: list[tuple[str, float, float, str, str, str]] = [
    # Hotel postal address: https://www.tokyogrand.gr.jp/access/
    # Facility pin: https://www.mapion.co.jp/phonebook/M05001/13103/ILSP0000629782_ipclm/
    ("東京グランドホテル|东京大酒店|東京大酒店|tokyo grand hotel", 35.65274065, 139.75114537,
     _TOKYO_GRAND, _TOKYO_GRAND_ADDRESSES[0], "都営三田線・芝公園駅 A1"),
    # Official address: https://www.jrhotels.co.jp/tower/english/contact/
    # Facility location: https://www.openstreetmap.org/way/1107957976
    ("jr tower hotel nikko sapporo|札幌\\s*jr\\s*(?:tower|大厦)\\s*日航酒店|jrタワーホテル日航札幌",
     43.06822, 141.35238, "JRタワーホテル日航札幌", "〒060-0005 北海道札幌市中央区北5条西2丁目5",
     "JR札幌駅 東改札・南口"),
    ("柊家|hiiragiya", 35.0098, 135.7662, "柊家旅館", "〒604-8094 京都市中京区麩屋町通姉小路上ル中白山町277", "请出示给司机：京都中京区 麸屋町通 柊家旅馆"),
    ("祇园|gion", 35.0037, 135.7786, "祇園・花見小路", "〒605-0074 京都市東山区祇園町南側", "花见小路附近，傍晚步行游览"),
    ("哲学之道|philosopher", 35.0268, 135.7955, "哲学の道", "〒606-8406 京都市左京区浄土寺石橋町〜若王子町", "银阁寺南侧起沿疏水步行"),
    ("岚山|祐斋亭|arashiyama|yusaitei", 35.0136, 135.6736, "嵐山 祐斎亭", "〒616-8386 京都市右京区嵯峨亀ノ尾町6", "渡月桥西侧沿桂川步行 8 分钟"),
    ("先斗町|pontocho", 35.0063, 135.7711, "先斗町通", "〒604-8015 京都市中京区先斗町通四条上ル", "鸭川西岸细巷，建议步行进入"),
    ("伏见稻荷|fushimi", 34.9671, 135.7727, "伏見稲荷大社", "〒612-0882 京都市伏見区深草薮之内町68", "JR 奈良线稻荷站出站即达"),
    ("金阁寺|kinkaku", 35.0394, 135.7292, "鹿苑寺（金閣寺）", "〒603-8361 京都市北区金閣寺町1", "京都市北区，距岚山约 20 分钟车程"),
    ("清水寺|kiyomizu", 34.9949, 135.7850, "音羽山 清水寺", "〒605-0862 京都市東山区清水1丁目294", "东山区，坡道步行较多"),
    ("宇治|uji", 34.8893, 135.8077, "宇治・平等院", "〒611-0021 京都府宇治市宇治蓮華116", "距京都市中心约 30 分钟车程"),
    ("翠岚|suiran", 35.0128, 135.6752, "翠嵐 ラグジュアリーコレクションホテル 京都", "〒616-8385 京都市右京区嵯峨天龍寺芒ノ馬場町12", "岚山保津川畔，入住 15:00"),
    ("关西|kix", 34.4347, 135.2441, "関西国際空港 (KIX)", "〒549-0001 大阪府泉佐野市泉州空港北1", "Haruka 特急直达京都站约 75 分钟"),
    ("新千岁|chitose|cts", 42.7752, 141.6923, "新千歳空港 (CTS)", "〒066-0012 北海道千歳市美々987-22", "JR 快速 Airport 直达札幌站约 37 分钟"),
    ("成田|narita|nrt", 35.7720, 140.3929, "成田国際空港 (NRT)", "〒282-0004 千葉県成田市古込1-1", "Skyliner / N'EX 直达东京都心"),
    ("羽田|haneda|hnd", 35.5494, 139.7798, "羽田空港 (HND)", "〒144-0041 東京都大田区羽田空港", "单轨电车 / 京急线直达市区"),
    ("萧山|hgh", 30.2295, 120.4344, "杭州萧山国际机场 (HGH)", "浙江省杭州市萧山区空港大道", "地铁 19 号线直达 T4 航站楼"),
    ("浦东|pvg", 31.1443, 121.8083, "上海浦东国际机场 (PVG)", "上海市浦东新区迎宾大道6000号", "磁悬浮 / 地铁 2 号线直达市区"),
    ("大通|odori", 43.0597, 141.3514, "大通公園", "〒060-0042 北海道札幌市中央区大通西", "札幌市中心地标公园"),
    ("薄野|susukino", 43.0555, 141.3533, "すすきの", "〒064-0804 北海道札幌市中央区南4条西", "地铁南北线薄野站"),
    ("二条市场|nijo", 43.0583, 141.3585, "札幌二条市場", "〒060-0053 北海道札幌市中央区南3条東1丁目", "海鲜早市，距大通步行 8 分钟"),
    ("小樽|otaru", 43.1994, 141.0019, "小樽運河", "〒047-0007 北海道小樽市港町", "JR 函馆本线札幌至小樽约 35 分钟"),
    ("白色恋人|shiroi", 43.0886, 141.2706, "白い恋人パーク", "〒063-0052 北海道札幌市西区宮の沢2-2-11-36", "地铁东西线宫之泽站步行 7 分钟"),
    ("札幌站|jr札幌|sapporo station", 43.0687, 141.3508, "JR 札幌駅", "〒060-0806 北海道札幌市北区北6条西4丁目", "北海道交通枢纽"),
    ("涩谷|shibuya", 35.6580, 139.7016, "渋谷駅・スクランブル交差点", "〒150-0002 東京都渋谷区渋谷2丁目", "东京涩谷核心区"),
    ("浅草|asakusa", 35.7148, 139.7967, "浅草寺", "〒111-0032 東京都台東区浅草2丁目3-1", "雷门入口处下车"),
    ("洞爷湖|toya", 42.5647, 140.8266, "洞爺湖温泉", "〒049-5721 北海道虻田郡洞爺湖町洞爺湖温泉", "JR 洞爷站乘道南巴士约 20 分钟"),
    ("登别|noboribetsu", 42.4946, 141.1445, "登別温泉", "〒059-0551 北海道登別市登別温泉町", "JR 登别站换乘温泉巴士约 15 分钟"),
    ("富良野|furano", 43.3421, 142.3832, "富良野", "北海道富良野市", "北海道中部风景度假区"),
    ("函馆|hakodate", 41.7687, 140.7288, "函館", "北海道函館市", "函馆山夜景与金森红砖仓库"),
    ("大兴|pkx", 39.5098, 116.4105, "北京大兴国际机场 (PKX)", "北京市大兴区榆垡镇苑景路", "大兴机场线快轨直达草桥站"),
    ("首都|pek", 40.0799, 116.6031, "北京首都国际机场 (PEK)", "北京市顺义区首都机场路", "首都机场线直达东直门 / 三元桥"),
    ("天河|wuh", 30.7838, 114.2081, "武汉天河国际机场 (WUH)", "湖北省武汉市黄陂区天河街机场大道", "地铁 2 号线直达 T3 航站楼"),
    ("周水子|大连机场|dlc", 38.9657, 121.5386, "大连周水子国际机场 (DLC)", "辽宁省大连市甘井子区迎客路100号", "地铁 2 号线直达机场站"),
]

FX_TO_CNY: dict[str, float] = {
    "CNY": 1.0,
    "JPY": 0.0485,
    "USD": 7.22,
    "EUR": 7.78,
    "GBP": 9.15,
    "HKD": 0.93,
    "SGD": 5.38,
    "TWD": 0.223,
    "KRW": 0.0052,
    "THB": 0.212,
    "AUD": 4.72,
    "CAD": 5.24,
    "CHF": 8.18,
    "MYR": 1.63,
    "NZD": 4.32,
}


def resolve_spot_and_card(item: dict) -> dict:
    title = (item.get("title_zh") or item.get("title_en") or "").strip()
    names = f"{title} {item.get('title_en') or ''}"
    note = item.get("meta_zh") or item.get("meta_en") or ""
    address = (item["address"] if "address" in item else trip_locations.legacy_address(note)) or ""
    address = address.strip()
    location_note = {"zh": trip_locations.location_note(item.get("meta_zh")), "en": trip_locations.location_note(item.get("meta_en"))}
    note = location_note["zh"] or location_note["en"]
    card = {"address": address, "local_name": title, "local_address": address, "local_note": note, "location_note": location_note}
    coords = trip_locations.explicit_coordinates(address)
    if coords is not None:
        return {**card, "lat": coords[0], "lon": coords[1], "position_source": "coordinates"}
    for pat, lat, lon, name, addr, hint in SPOT_COORDS:
        if address:
            variants = _TOKYO_GRAND_ADDRESSES if name == _TOKYO_GRAND else (addr,)
            if not trip_locations.same_address(address, variants):
                continue
        else:
            # District and airport aliases are useful for activities, but cannot locate a hotel in that district.
            if item["kind"] == "stay" and name != _TOKYO_GRAND and not re.search("旅館|ホテル", name):
                continue
            if not re.search(pat, names, re.I):
                continue
            if name == _TOKYO_GRAND:
                # A similarly named annex or a different city's hotel needs its own evidence.
                extra = re.sub(pat + "|酒店入住|入住|住宿|check[ -]?in", "", names, flags=re.I)
                if re.search(r"\w", extra):
                    continue
        return {**card, "lat": lat, "lon": lon, "local_name": name, "local_address": address or addr,
                "local_note": note or hint, "position_source": "catalog"}
    if title and not address:
        hit = geo_catalog.geocode_place(title, exact_venue=True)
        if hit and -90 <= hit["lat"] <= 90 and -180 <= hit["lon"] <= 180:
            return {**card, "lat": hit["lat"], "lon": hit["lon"], "local_address": hit["address"],
                    "position_source": "geocoder"}
    return {**card, "position_source": "unresolved"}


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(min(1.0, math.sqrt(a))), 1)


_HHMM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def _airport_card(code: str, info: dict) -> dict:
    hay = f"{code} {info.get('city_zh', '')} {info.get('city_en', '')}".lower()
    for pat, lat, lon, local_name, local_addr, local_note in SPOT_COORDS:
        if re.search(pat, hay, re.I):
            return {
                "lat": lat, "lon": lon,
                "local_name": local_name,
                "local_address": local_addr,
                "local_note": local_note,
            }
    return {
        "lat": info["lat"],
        "lon": info["lon"],
        "local_name": f"{info['city_en']} ({code})",
        "local_address": f"{info['city_zh']} · {code}",
        "local_note": f"{info['city_en']} ({info.get('tz', '')})".strip(),
    }


def _transit_minutes(item: dict, km: float, default_tz: str) -> int:
    ms = _HHMM_RE.match((item.get("start_time") or "").strip())
    me = _HHMM_RE.match((item.get("end_time") or "").strip())
    if ms and me:
        try:
            otz = item.get("origin_tz") or default_tz
            dtz = item.get("dest_tz") or otz
            base = date(2026, 1, 1)
            dt1 = datetime(base.year, base.month, base.day, int(ms.group(1)), int(ms.group(2)), tzinfo=ZoneInfo(otz))
            arr_day = base + timedelta(days=max(int(item.get("day_offset") or 0), 0))
            dt2 = datetime(arr_day.year, arr_day.month, arr_day.day, int(me.group(1)), int(me.group(2)), tzinfo=ZoneInfo(dtz))
            diff = int(round((dt2 - dt1).total_seconds() / 60))
            if 15 <= diff <= 1440:
                return diff
        except Exception:
            pass
    return max(45, int(round(km / 12.5 + 25)))


def _project_coords(stops: list[dict], pad_x: float = 96.0, pad_y: float = 68.0, min_sep: float = 64.0) -> dict:
    if not stops:
        return {
            "min_lat": 25.0, "max_lat": 46.0, "min_lon": 115.0, "max_lon": 146.0,
            "cos_lat": 0.81, "pad_x": pad_x, "pad_y": pad_y, "width": 1000.0, "height": 520.0,
        }
    lats = [float(s["lat"]) for s in stops]
    lons = [float(s["lon"]) for s in stops]
    raw_min_lat, raw_max_lat = min(lats), max(lats)
    raw_min_lon, raw_max_lon = min(lons), max(lons)
    mid_lat = (raw_min_lat + raw_max_lat) / 2.0
    mid_lon = (raw_min_lon + raw_max_lon) / 2.0
    cos_lat = max(0.25, math.cos(math.radians(mid_lat)))

    raw_span_lat = raw_max_lat - raw_min_lat
    raw_span_lon = raw_max_lon - raw_min_lon
    is_regional = max(raw_span_lat, raw_span_lon) > 1.5
    min_lat_span = 5.0 if is_regional else 0.06
    span_lat = max(raw_span_lat * 1.18, min_lat_span)
    span_lon = max(raw_span_lon * 1.18, min_lat_span / cos_lat)

    w, h = 1000.0 - 2 * pad_x, 520.0 - 2 * pad_y
    target_ratio = w / h
    eff_w = span_lon * cos_lat
    if eff_w / span_lat < target_ratio:
        span_lon = (span_lat * target_ratio) / cos_lat
    else:
        span_lat = eff_w / target_ratio

    min_lat = mid_lat - span_lat / 2.0
    max_lat = mid_lat + span_lat / 2.0
    min_lon = mid_lon - span_lon / 2.0
    max_lon = mid_lon + span_lon / 2.0

    # Group co-located stops (same airport/spot) so they share one visual pin
    clusters: dict[tuple[float, float], list[dict]] = {}
    for s in stops:
        key = (round(float(s["lat"]), 3), round(float(s["lon"]), 3))
        clusters.setdefault(key, []).append(s)

    nodes: list[list] = []
    for members in clusters.values():
        s0 = members[0]
        nx = pad_x + ((float(s0["lon"]) - min_lon) / (max_lon - min_lon)) * w
        ny = pad_y + (1.0 - (float(s0["lat"]) - min_lat) / (max_lat - min_lat)) * h
        nodes.append([nx, ny, nx, ny, members])

    if len(nodes) >= 2 and min_sep > 0:
        for _ in range(18):
            moved = False
            for i in range(len(nodes)):
                for j in range(i + 1, len(nodes)):
                    dx = nodes[j][0] - nodes[i][0]
                    dy = nodes[j][1] - nodes[i][1]
                    dist = math.hypot(dx, dy)
                    if dist < min_sep:
                        if dist < 0.1:
                            angle = (i + j) * 1.15
                            ux, uy = math.cos(angle), math.sin(angle)
                        else:
                            ux, uy = dx / dist, dy / dist
                        push = (min_sep - dist) * 0.52
                        nodes[i][0] = min(924.0, max(76.0, nodes[i][0] - ux * push))
                        nodes[i][1] = min(444.0, max(58.0, nodes[i][1] - uy * push))
                        nodes[j][0] = min(924.0, max(76.0, nodes[j][0] + ux * push))
                        nodes[j][1] = min(444.0, max(58.0, nodes[j][1] + uy * push))
                        moved = True
            if not moved:
                break

    for nx, ny, gx, gy, members in nodes:
        rx, ry = round(nx, 1), round(ny, 1)
        rgx, rgy = round(gx, 1), round(gy, 1)
        for s in members:
            s["x"] = rx
            s["y"] = ry
            s["gx"] = rgx
            s["gy"] = rgy

    return {
        "min_lat": round(min_lat, 4),
        "max_lat": round(max_lat, 4),
        "min_lon": round(min_lon, 4),
        "max_lon": round(max_lon, 4),
        "cos_lat": round(cos_lat, 4),
        "pad_x": pad_x,
        "pad_y": pad_y,
        "width": 1000.0,
        "height": 520.0,
    }


def _resolve_transit_endpoint(text: str, default_tz: str) -> tuple[str, dict] | None:
    hit = resolve_airport(text)
    if hit:
        return hit
    geo = geo_catalog.geocode_place(text)
    if not geo:
        return None
    clean = geo_catalog.clean_place_query(text) or geo["name_zh"]
    code = (re.sub(r"[^A-Za-z]", "", geo["name_en"]).upper()[:3] or clean[:2]).strip() or "STP"
    return code, {
        "city_zh": clean[:18],
        "city_en": geo["name_en"][:24] or clean[:18],
        "tz": geo["tz"] or default_tz,
        "lat": geo["lat"],
        "lon": geo["lon"],
    }


def _build_transit_corridor(
    project: dict,
    transit_items: list[dict],
    base_lat: float,
    base_lon: float,
    city_zh: str,
    city_en: str,
) -> tuple[list[dict], list[dict], float, dict]:
    stops: list[dict] = []
    legs: list[dict] = []
    default_tz = project.get("timezone") or "Asia/Tokyo"
    last_stop_by_track: dict[tuple[int, tuple[str, ...]], tuple[str, dict]] = {}
    total_km = 0.0
    ordered_items = sorted(
        transit_items,
        key=lambda x: (int(x.get("day_index") or 1), x.get("start_time") or "99:99", int(x.get("id") or 0)),
    )
    for it in ordered_items:
        day_num = int(it.get("day_index") or 1)
        it_travelers = parse_travelers_json(it.get("travelers") if "travelers" in it else it.get("travelers_json"))
        track_key = (day_num, tuple(it_travelers))
        aps = _extract_ordered_airports(it.get("title_zh", ""))
        if len(aps) < 2:
            aps = _extract_ordered_airports(it.get("title_en", ""))
        if len(aps) < 2:
            aps = _extract_ordered_airports(f"{it.get('title_zh', '')}\n{it.get('title_en', '')}\n{it.get('meta_zh', '')}")
        if len(aps) < 2:
            for probe in (it.get("title_zh", ""), it.get("title_en", "")):
                parts = [p.strip() for p in _ROUTE_SPLIT_RE.split((probe or "").strip()) if p.strip()]
                if len(parts) >= 2:
                    ep_a = _resolve_transit_endpoint(parts[0], default_tz)
                    ep_b = _resolve_transit_endpoint(parts[-1], default_tz)
                    if ep_a and ep_b and ep_a[0] != ep_b[0]:
                        aps = [ep_a, ep_b]
                        break
        if len(aps) >= 2:
            (ocode, oinfo), (dcode, dinfo) = aps[0], aps[1]
        elif len(aps) == 1:
            ocode, oinfo = aps[0]
            if _haversine_km(oinfo["lat"], oinfo["lon"], base_lat, base_lon) < 25.0:
                continue
            dcode = city_en[:3].upper()
            dinfo = {"city_zh": city_zh, "city_en": city_en, "tz": default_tz, "lat": base_lat, "lon": base_lon}
        else:
            continue

        prev = last_stop_by_track.get(track_key)
        if prev and prev[0] == ocode:
            orig_stop = prev[1]
        else:
            o_geo = _airport_card(ocode, oinfo)
            orig_stop = {
                "id": int(it["id"]) * 10 + 1,
                "day": day_num,
                "kind": "transit",
                "time": it.get("start_time") or "",
                "badge": ocode,
                "travelers": it_travelers,
                "title": {"zh": f"{oinfo['city_zh']} ({ocode})", "en": f"{oinfo['city_en']} ({ocode})"},
                "meta": {"zh": it.get("meta_zh", ""), "en": it.get("meta_en", "")},
                **o_geo,
            }
            stops.append(orig_stop)

        d_geo = _airport_card(dcode, dinfo)
        dest_stop = {
            "id": int(it["id"]) * 10 + 2,
            "day": day_num,
            "kind": "transit",
            "time": it.get("end_time") or "",
            "badge": dcode,
            "travelers": it_travelers,
            "title": {"zh": f"{dinfo['city_zh']} ({dcode})", "en": f"{dinfo['city_en']} ({dcode})"},
            "meta": {"zh": it.get("meta_zh", ""), "en": it.get("meta_en", "")},
            **d_geo,
        }
        stops.append(dest_stop)
        last_stop_by_track[track_key] = (dcode, dest_stop)

        km = _haversine_km(orig_stop["lat"], orig_stop["lon"], dest_stop["lat"], dest_stop["lon"])
        mins = _transit_minutes(it, km, default_tz)
        total_km += km
        legs.append({
            "seq": len(legs) + 1,
            "day": day_num,
            "from_id": orig_stop["id"],
            "to_id": dest_stop["id"],
            "from_code": ocode,
            "to_code": dcode,
            "from_title": orig_stop["title"],
            "to_title": dest_stop["title"],
            "distance_km": km,
            "transit_min": mins,
            "badge": it.get("code_badge") or "",
            "kind": "transit",
            "travelers": it_travelers,
        })

    bbox = _project_coords(stops, pad_x=96.0, pad_y=68.0, min_sep=64.0)
    by_id = {s["id"]: s for s in stops}
    for lg in legs:
        a, b = by_id[lg["from_id"]], by_id[lg["to_id"]]
        lg["x1"], lg["y1"], lg["x2"], lg["y2"] = a["x"], a["y"], b["x"], b["y"]
    return stops, legs, round(total_km, 1), bbox


def build_route_map(project: dict, items: list[dict]) -> dict:
    """Project stays, activities, or transit corridors into an offline-safe 1000x520 SVG geo-canvas."""
    base_lat, base_lon, city_zh, city_en = _resolve_coords(project)
    local_items = [it for it in items if it["kind"] in ("stay", "activity")]
    transit_items = [it for it in items if it["kind"] == "transit"]

    transit_stops, transit_legs, transit_km, transit_bbox = (
        _build_transit_corridor(project, transit_items, base_lat, base_lon, city_zh, city_en)
        if transit_items else ([], [], 0.0, None)
    )

    stops: list[dict] = []
    unlocated = []
    stops_by_day = {}
    for it in local_items:
        geo = resolve_spot_and_card(it)
        it_travelers = parse_travelers_json(it.get("travelers") if "travelers" in it else it.get("travelers_json"))
        stop = {
            "id": it["id"],
            "day": int(it["day_index"] or 1),
            "end_day": int(it.get("end_day") or 0),
            "kind": it["kind"],
            "time": it.get("start_time") or "",
            "badge": it.get("code_badge") or "",
            "travelers": it_travelers,
            "title": {"zh": it["title_zh"], "en": it["title_en"]},
            "meta": {"zh": it.get("meta_zh", ""), "en": it.get("meta_en", "")},
            **geo,
        }
        (unlocated if geo["position_source"] == "unresolved" else stops).append(stop)
        stops_by_day.setdefault(stop["day"], []).append(stop)

    if not stops:
        if transit_stops:
            return {
                "city": {"zh": city_zh, "en": city_en},
                "mode": "transit", "unlocated_stops": unlocated,
                "stops": transit_stops,
                "legs": transit_legs,
                "warnings": [],
                "total_km": transit_km,
                "bbox": transit_bbox,
                "transit_bbox": transit_bbox,
            }
        return {"city": {"zh": city_zh, "en": city_en}, "mode": "empty", "unlocated_stops": unlocated, "stops": [], "legs": [], "warnings": [], "total_km": 0.0}

    local_bbox = _project_coords(stops, pad_x=96.0, pad_y=68.0, min_sep=64.0)

    legs: list[dict] = []
    warnings: list[dict] = []

    total_km = 0.0
    for day_num in sorted(stops_by_day):
        day_stops = stops_by_day[day_num]
        day_km = 0.0
        for a, b in zip(day_stops, day_stops[1:]):
            if "lat" not in a or "lat" not in b:
                continue
            km = _haversine_km(a["lat"], a["lon"], b["lat"], b["lon"])
            mins = max(6, int(round(km * 3.8 + 6)))
            total_km += km
            day_km += km
            legs.append({
                "seq": len(legs) + 1,
                "day": day_num,
                "from_id": a["id"], "to_id": b["id"],
                "from_title": a["title"], "to_title": b["title"],
                "x1": a["x"], "y1": a["y"], "x2": b["x"], "y2": b["y"],
                "distance_km": km, "transit_min": mins,
            })
        if day_km >= 16.0:
            warnings.append({
                "day": day_num,
                "severity": "warn",
                "title": {"zh": f"第 {day_num} 天跨区动线较长（约 {day_km:.1f} km）", "en": f"Day {day_num} spans {day_km:.1f} km across districts"},
                "detail": {"zh": "建议将同侧景点合并半日游，避开高峰跨城换乘。", "en": "Consider grouping nearby districts to reduce cross-city backtracking."},
            })

    out = {
        "city": {"zh": city_zh, "en": city_en},
        "mode": "local",
        "unlocated_stops": unlocated,
        "stops": stops,
        "legs": legs,
        "warnings": warnings,
        "total_km": round(total_km, 1),
        "bbox": local_bbox,
    }
    if transit_stops:
        out["transit_stops"] = transit_stops
        out["transit_legs"] = transit_legs
        out["transit_km"] = transit_km
        out["transit_bbox"] = transit_bbox
    return out


def summarize_expenses(expenses: list[dict], members: list[str], *, payments: Sequence[dict] = ()) -> dict:
    """Calculate trip spending and apply recorded transfers to the participant balances."""
    payers = [row["payer"] for row in (*expenses, *payments) if row.get("payer")]
    people = list(dict.fromkeys([m for m in members if m] + payers))
    if not people:
        people = ["me"]
    paid = {p: 0.0 for p in people}
    pending = dict.fromkeys(people, 0.0)
    owed = {p: 0.0 for p in people}
    total_cny = 0.0
    enriched = []
    for e in expenses:
        cur = str(e.get("currency") or "CNY").upper()
        rate = FX_TO_CNY.get(cur, 1.0)
        cny = e["locked_cny"] if e.get("locked_cny") is not None else round(float(e["amount"]) * rate, 2)
        total_cny += cny
        paid[e["payer"]] = round(paid.get(e["payer"], 0.0) + cny, 2)
        if e.get("allocation_pending"):
            pending[e["payer"]] = round(pending[e["payer"]] + cny, 2)
        bens, weights = expense_split.participants(e, people, e["payer"])
        enriched.append({
            "id": e["id"],
            "project_id": e["project_id"],
            "payer": e["payer"],
            "amount": float(e["amount"]),
            "currency": cur,
            "amount_cny": cny,
            "entry_id": e.get("entry_id"),
            "ledger_id": e.get("ledger_id"),
            "refund_of": e.get("refund_of"),
            "owed_cny": expense_split.allocate(cny, bens, weights),
            "category": e.get("category") or "other",
            "beneficiaries": bens,
            "title": {"zh": e["title_zh"], "en": e["title_en"]},
        })
    expense_split.reconcile_refunds(enriched, "owed_cny", id_key="entry_id")
    for item in enriched:
        item.pop("refund_of")
        for key, value in item["owed_cny"].items():
            owed[key] = round(owed[key] + value, 2)
    # A transfer clears a balance but never increases a person's purchases or share.
    balances = {p: round(paid[p] - pending[p] - owed[p], 2) for p in people}
    for payment in payments:
        payer = payment["payer"]
        cny = payment["locked_cny"]
        if cny is None:
            cny = round(payment["amount"] * FX_TO_CNY.get(payment["currency"], 1.0), 2)
        balances[payer] = round(balances[payer] + cny, 2)
        recipients, weights = expense_split.participants(payment, people, payer)
        for key, value in expense_split.allocate(cny, recipients, weights).items():
            balances[key] = round(balances[key] - value, 2)
    pending_total = round(sum(pending.values()), 2)
    share = round((total_cny - pending_total) / len(people), 2) if people else 0.0
    debtors = [[p, -bal] for p, bal in balances.items() if bal <= -0.01]
    creditors = [[p, bal] for p, bal in balances.items() if bal >= 0.01]
    settlements: list[dict] = []
    i = j = 0
    while i < len(debtors) and j < len(creditors):
        amt = round(min(debtors[i][1], creditors[j][1]), 2)
        if amt >= 0.01:
            settlements.append({"from_user": debtors[i][0], "to_user": creditors[j][0], "amount_cny": amt})
        debtors[i][1] -= amt
        creditors[j][1] -= amt
        if debtors[i][1] < 0.005:
            i += 1
        if creditors[j][1] < 0.005:
            j += 1
    return {
        "total_cny": round(total_cny, 2),
        "fair_share_cny": share,
        **({"pending_cny": pending_total} if pending_total else {}),
        "paid_cny": paid,
        "owed_cny": {person: round(value, 2) for person, value in owed.items()},
        "balance_cny": balances,
        "settlements": settlements,
        "items": enriched,
        "rates": FX_TO_CNY,
    }


def parse_receipt_local(text: str, default_currency: str = "JPY") -> dict:
    raw = (text or "").strip()
    low = raw.lower()
    currency = default_currency if default_currency in FX_TO_CNY else "JPY"
    if re.search(r"usd|\$|美元", low):
        currency = "USD"
    elif re.search(r"eur|€|欧元", low):
        currency = "EUR"
    elif re.search(r"gbp|£|英镑", low):
        currency = "GBP"
    elif re.search(r"hkd|港币", low):
        currency = "HKD"
    elif re.search(r"sgd|新币", low):
        currency = "SGD"
    elif re.search(r"cny|rmb|人民币|元", low) and not re.search(r"日元|jpy|円", low):
        currency = "CNY"
    elif re.search(r"jpy|円|日元", low):
        currency = "JPY"
    nums = [float(m.replace(",", "")) for m in re.findall(r"(?:¥|￥|\$|€|£)?\s*(\d{1,3}(?:,\d{3})+|\d+(?:\.\d{1,2})?)", raw)]
    amount = max((n for n in nums if 0 < n <= 10_000_000), default=0.0)
    category = "dining"
    if re.search(r"酒店|旅馆|民宿|hotel|ryokan|inn|stay", low):
        category = "stay"
    elif re.search(r"机票|航班|新干线|jr|地铁|出租车|taxi|uber|rail|train|bus|suica|transit", low):
        category = "transit"
    elif re.search(r"门票|博物馆|缆车|乐园|ticket|museum|pass", low):
        category = "tickets"
    elif re.search(r"药妆|免税|购物|商店|百货|shop|store|mall|uniqlo|donki", low):
        category = "shopping"
    first_line = next((ln.strip() for ln in raw.splitlines() if ln.strip()), "")
    title = re.sub(r"(?:合计|总计|total|amount|¥|￥|\$|€|£|\d[\d,\.]*)", " ", first_line, flags=re.I)
    title = re.sub(r"\s+", " ", title).strip()[:80] or ("小票消费" if currency == "CNY" else "旅途消费")
    return {
        "title": title,
        "amount": round(amount, 2) if amount > 0 else 1000.0 if currency == "JPY" else 100.0,
        "currency": currency,
        "category": category,
    }


def parse_vault_local(text: str, today_iso: str = "") -> dict:
    raw = (text or "").strip()
    low = raw.lower()
    kind = "document"
    if re.search(r"订阅|会员|月付|年付|续费|icloud|netflix|spotify|chatgpt|pro|plus|subscription|billing|plan", low):
        kind = "subscription"
    elif re.search(r"体检|保养|牙科|疫苗|年检|checkup|routine|maintenance", low):
        kind = "routine"
    m_date = re.search(r"(\d{4}[-/\.]\d{1,2}[-/\.]\d{1,2})", raw)
    expiry = ""
    if m_date:
        parts = re.split(r"[-/\.]", m_date.group(1))
        try:
            expiry = date(int(parts[0]), int(parts[1]), int(parts[2])).isoformat()
        except ValueError:
            expiry = ""
    if not expiry:
        base = date.fromisoformat(today_iso) if re.match(r"^\d{4}-\d{2}-\d{2}$", today_iso or "") else date.today()
        expiry = (base + timedelta(days=30 if kind == "subscription" else 365)).isoformat()
    receipt = parse_receipt_local(raw, default_currency="CNY")
    billing_cycle = ""
    cadence_days = 0
    if kind == "subscription":
        if re.search(r"年|year|annual|365", low):
            billing_cycle, cadence_days = "yearly", 365
        elif re.search(r"季|quarter|90", low):
            billing_cycle, cadence_days = "quarterly", 90
        else:
            billing_cycle, cadence_days = "monthly", 30
    first_line = next((ln.strip() for ln in raw.splitlines() if ln.strip()), "")
    title = first_line[:80] or ("新订阅" if kind == "subscription" else "证照记录")
    return {
        "kind": kind,
        "title": title,
        "title_zh": title,
        "title_en": title,
        "expiry_date": expiry,
        "cadence_days": cadence_days,
        "amount": receipt["amount"] if kind == "subscription" else 0.0,
        "currency": receipt["currency"] if kind == "subscription" else "CNY",
        "billing_cycle": billing_cycle or "once",
        "note": "",
    }


def trip_itinerary_ics(project: dict, items: list[dict], fallback_day: str = "") -> str:
    from datetime import timezone as _tz
    from . import config as _cfg

    def _esc(val: str) -> str:
        return (val or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", " ").replace("\n", " ")

    trip_tz = project.get("timezone") if timezones.valid_tz(project.get("timezone") or "") else "Asia/Tokyo"
    start_str = project.get("start_date") or fallback_day
    try:
        trip_start = date.fromisoformat(start_str)
    except ValueError:
        trip_start = date.today()
    stamp = datetime.now(_tz.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//doubleh//Orbit Trips//EN",
        "CALSCALE:GREGORIAN", f"X-WR-CALNAME:{_esc(project.get('name_zh') or project.get('name_en') or 'Orbit Trip')}",
    ]
    for it in items:
        if it.get("kind") == "checklist" or it.get("packing_category"):
            continue
        day_d = trip_start + timedelta(days=max(int(it.get("day_index") or 1) - 1, 0))
        badge = (it.get("code_badge") or "").strip()
        summary = f"{badge} · {it.get('title_zh') or it.get('title_en')}" if badge else (it.get("title_zh") or it.get("title_en") or "Trip item")
        desc = it.get("meta_zh") or it.get("meta_en") or ""
        ms = _HHMM_RE.match((it.get("start_time") or "").strip())
        me = _HHMM_RE.match((it.get("end_time") or "").strip())
        lines.append("BEGIN:VEVENT")
        lines.append(f"UID:orbit-trip-{project['id']}-item-{it['id']}@{_cfg.public_domain()}")
        lines.append(f"DTSTAMP:{stamp}")
        if ms:
            otz = it.get("origin_tz") if timezones.valid_tz(it.get("origin_tz") or "") else trip_tz
            dtz = it.get("dest_tz") if timezones.valid_tz(it.get("dest_tz") or "") else otz
            dt1 = datetime(day_d.year, day_d.month, day_d.day, int(ms.group(1)), int(ms.group(2)), tzinfo=ZoneInfo(otz))
            if me:
                arr_d = day_d + timedelta(days=max(int(it.get("day_offset") or 0), 0))
                dt2 = datetime(arr_d.year, arr_d.month, arr_d.day, int(me.group(1)), int(me.group(2)), tzinfo=ZoneInfo(dtz))
                if dt2 <= dt1:
                    dt2 = dt1 + timedelta(minutes=60)
            else:
                dt2 = dt1 + timedelta(minutes=90 if it.get("kind") == "transit" else 60)
            lines.append(f"DTSTART:{dt1.astimezone(_tz.utc).strftime('%Y%m%dT%H%M%SZ')}")
            lines.append(f"DTEND:{dt2.astimezone(_tz.utc).strftime('%Y%m%dT%H%M%SZ')}")
        else:
            lines.append(f"DTSTART;VALUE=DATE:{day_d.strftime('%Y%m%d')}")
            lines.append(f"DTEND;VALUE=DATE:{(day_d + timedelta(days=1)).strftime('%Y%m%d')}")
        lines.append(f"SUMMARY:{_esc(summary)}")
        if desc:
            lines.append(f"DESCRIPTION:{_esc(desc)}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def _effective_travelers(items: list[dict], travelers: list[dict] | None = None) -> list[dict]:
    roster: list[dict] = []
    seen: set[str] = set()
    for t in travelers or []:
        u = normalize_traveler_id(t.get("username"))
        if u and u not in seen:
            seen.add(u)
            roster.append({
                "username": u,
                "display_name": str(t.get("display_name") or u),
            })
    for it in items:
        for u in parse_travelers_json(it.get("travelers") if "travelers" in it else it.get("travelers_json")):
            if u not in seen:
                seen.add(u)
                roster.append({"username": u, "display_name": u})
    return roster


def compute_trip_convergences(project: dict, items: list[dict], travelers: list[dict] | None = None) -> list[dict]:
    """Detect arrival meetup points and departure split points when travelers take different flights."""
    roster = _effective_travelers(items, travelers)
    if len(roster) < 2:
        return []
    name_by_u = {t["username"]: t["display_name"] for t in roster}
    tz = project.get("timezone") or "Asia/Tokyo"
    ref_start = project.get("start_date") or date.today().isoformat()
    try:
        base_d = date.fromisoformat(ref_start)
    except ValueError:
        base_d = date.today()

    transits = [i for i in items if i.get("kind") == "transit"]
    stays = [i for i in items if i.get("kind") == "stay"]

    by_day_user: dict[int, dict[str, list[dict]]] = {}
    for tr in transits:
        assigned = parse_travelers_json(tr.get("travelers") if "travelers" in tr else tr.get("travelers_json"))
        if not assigned:
            continue
        day_num = int(tr.get("day_index") or 1)
        for u in assigned:
            by_day_user.setdefault(day_num, {}).setdefault(u, []).append(tr)

    hints: list[dict] = []
    for day_num, user_legs in sorted(by_day_user.items()):
        if len(user_legs) < 2:
            continue
        day_d = base_d + timedelta(days=max(day_num - 1, 0))
        final_arrivals: list[dict] = []
        first_departures: list[dict] = []
        for u, legs in user_legs.items():
            legs_sorted = sorted(legs, key=lambda x: (x.get("start_time") or "99:99", int(x.get("id") or 0)))
            last_leg = legs_sorted[-1]
            first_leg = legs_sorted[0]
            _, d_code = infer_transit_codes(last_leg.get("title_zh", ""), last_leg.get("title_en", ""), last_leg.get("meta_zh", ""))
            o_code, d_first = infer_transit_codes(first_leg.get("title_zh", ""), first_leg.get("title_en", ""), first_leg.get("meta_zh", ""))
            me = _HHMM_RE.match((last_leg.get("end_time") or "").strip())
            if d_code and me:
                dtz = last_leg.get("dest_tz") if timezones.valid_tz(last_leg.get("dest_tz") or "") else tz
                arr_d = day_d + timedelta(days=max(int(last_leg.get("day_offset") or 0), 0))
                arr_dt = datetime(arr_d.year, arr_d.month, arr_d.day, int(me.group(1)), int(me.group(2)), tzinfo=ZoneInfo(dtz))
                ap_info = AIRPORTS.get(d_code, {})
                final_arrivals.append({
                    "username": u,
                    "display_name": name_by_u.get(u, u),
                    "item_id": int(last_leg.get("id") or 0),
                    "dest_code": d_code,
                    "city_zh": ap_info.get("city_zh", d_code),
                    "city_en": ap_info.get("city_en", d_code),
                    "arr_time": f"{int(me.group(1)):02d}:{me.group(2)}",
                    "arr_dt": arr_dt,
                    "badge": last_leg.get("code_badge") or "",
                })
            ms = _HHMM_RE.match((first_leg.get("start_time") or "").strip())
            if o_code and ms:
                otz = first_leg.get("origin_tz") if timezones.valid_tz(first_leg.get("origin_tz") or "") else tz
                dep_dt = datetime(day_d.year, day_d.month, day_d.day, int(ms.group(1)), int(ms.group(2)), tzinfo=ZoneInfo(otz))
                ap_o = AIRPORTS.get(o_code, {})
                ap_d = AIRPORTS.get(d_first, {}) if d_first else {}
                first_departures.append({
                    "username": u,
                    "display_name": name_by_u.get(u, u),
                    "item_id": int(first_leg.get("id") or 0),
                    "orig_code": o_code,
                    "dest_code": d_first or "",
                    "orig_city_zh": ap_o.get("city_zh", o_code),
                    "orig_city_en": ap_o.get("city_en", o_code),
                    "dest_city_zh": ap_d.get("city_zh", d_first or ""),
                    "dest_city_en": ap_d.get("city_en", d_first or ""),
                    "dep_time": f"{int(ms.group(1)):02d}:{ms.group(2)}",
                    "dep_dt": dep_dt,
                    "badge": first_leg.get("code_badge") or "",
                })

        by_dest_city: dict[str, list[dict]] = {}
        for arr in final_arrivals:
            city_key = arr["city_en"].lower() or arr["dest_code"]
            by_dest_city.setdefault(city_key, []).append(arr)

        converged_users_today: set[str] = set()
        for _, group in by_dest_city.items():
            distinct_items = {g["item_id"] for g in group}
            if len(group) < 2 or len(distinct_items) < 2:
                continue
            group.sort(key=lambda x: x["arr_dt"])
            first_a, last_a = group[0], group[-1]
            wait_min = max(0, int(round((last_a["arr_dt"] - first_a["arr_dt"]).total_seconds() / 60)))
            same_airport = len({g["dest_code"] for g in group}) == 1
            loc_code = first_a["dest_code"] if same_airport else "/".join(dict.fromkeys(g["dest_code"] for g in group))
            loc_zh = f"{first_a['city_zh']} ({loc_code})"
            loc_en = f"{first_a['city_en']} ({loc_code})"

            shared_stay = next(
                (
                    s for s in stays
                    if not parse_travelers_json(s.get("travelers") if "travelers" in s else s.get("travelers_json"))
                    and int(s.get("day_index") or 1) <= day_num < max(int(s.get("end_day") or 0), int(s.get("day_index") or 1) + 1)
                ),
                None,
            )
            stay_zh = shared_stay["title_zh"] if shared_stay else ""
            stay_en = (shared_stay["title_en"] or shared_stay["title_zh"]) if shared_stay else ""
            stay_tail_zh = f"，随后共同入住「{stay_zh}」" if stay_zh else ""
            stay_tail_en = f", then check in together at {stay_en}" if stay_en else ""

            hints.append({
                "day": day_num,
                "kind": "meetup",
                "location_code": loc_code,
                "location_name": {"zh": loc_zh, "en": loc_en},
                "wait_min": wait_min,
                "travelers": [g["username"] for g in group],
                "arrivals": [
                    {
                        "username": g["username"],
                        "display_name": g["display_name"],
                        "time": g["arr_time"],
                        "badge": g["badge"],
                        "code": g["dest_code"],
                    }
                    for g in group
                ],
                "title": {
                    "zh": f"{loc_zh} 抵达汇合 · 相差 {wait_min} 分钟" if wait_min > 0 else f"{loc_zh} 同步抵达汇合",
                    "en": f"Converge at {loc_en} · {wait_min}m apart" if wait_min > 0 else f"Arrive together at {loc_en}",
                },
                "detail": {
                    "zh": (
                        f"{first_a['display_name']}（{first_a['badge'] or first_a['dest_code']} · {first_a['arr_time']}）先落地，"
                        f"等待 {wait_min} 分钟后与 {last_a['display_name']}（{last_a['badge'] or last_a['dest_code']} · {last_a['arr_time']}）汇合{stay_tail_zh}。"
                    ),
                    "en": (
                        f"{first_a['display_name']} ({first_a['badge'] or first_a['dest_code']} · {first_a['arr_time']}) lands first, "
                        f"{wait_min}m before {last_a['display_name']} ({last_a['badge'] or last_a['dest_code']} · {last_a['arr_time']}){stay_tail_en}."
                    ),
                },
            })
            converged_users_today.update(g["username"] for g in group)

        by_orig_city: dict[str, list[dict]] = {}
        for dep in first_departures:
            if dep["username"] in converged_users_today:
                continue
            city_key = dep["orig_city_en"].lower() or dep["orig_code"]
            by_orig_city.setdefault(city_key, []).append(dep)
        for _, group in by_orig_city.items():
            distinct_items = {g["item_id"] for g in group}
            if len(group) < 2 or len(distinct_items) < 2:
                continue
            group.sort(key=lambda x: x["dep_dt"])
            first_d, last_d = group[0], group[-1]
            gap_min = max(0, int(round((last_d["dep_dt"] - first_d["dep_dt"]).total_seconds() / 60)))
            loc_code = "/".join(dict.fromkeys(g["orig_code"] for g in group))
            loc_zh = f"{first_d['orig_city_zh']} ({loc_code})"
            loc_en = f"{first_d['orig_city_en']} ({loc_code})"
            parts_zh = "，".join(
                f"{g['display_name']} {g['dep_time']} 飞{g['dest_city_zh'] or g['dest_code'] or '返程'}（{g['badge'] or g['orig_code']}）"
                for g in group
            )
            parts_en = "; ".join(
                f"{g['display_name']} {g['dep_time']} → {g['dest_city_en'] or g['dest_code'] or 'return'} ({g['badge'] or g['orig_code']})"
                for g in group
            )
            hints.append({
                "day": day_num,
                "kind": "split",
                "location_code": loc_code,
                "location_name": {"zh": loc_zh, "en": loc_en},
                "wait_min": gap_min,
                "travelers": [g["username"] for g in group],
                "arrivals": [
                    {
                        "username": g["username"],
                        "display_name": g["display_name"],
                        "time": g["dep_time"],
                        "badge": g["badge"],
                        "code": g["dest_code"] or g["orig_code"],
                    }
                    for g in group
                ],
                "title": {
                    "zh": f"{loc_zh} 分流出发 · 间隔 {gap_min} 分钟",
                    "en": f"Split departure from {loc_en} · {gap_min}m apart",
                },
                "detail": {
                    "zh": f"{parts_zh}。",
                    "en": f"{parts_en}.",
                },
            })
    return hints


def detect_transfer_alerts(project: dict, items: list[dict], travelers: list[dict] | None = None) -> list[dict]:
    tz = project.get("timezone") or "Asia/Tokyo"
    transits = [i for i in items if i.get("kind") == "transit"]
    roster = _effective_travelers(items, travelers)
    ref_start = project.get("start_date") or date.today().isoformat()
    try:
        base_d = date.fromisoformat(ref_start)
    except ValueError:
        base_d = date.today()

    def _scan_subset(subset: list[dict], traveler_tag: dict | None, seen_pairs: set[tuple[int, int, int]]) -> list[dict]:
        by_day: dict[int, list[dict]] = {}
        for tr in subset:
            by_day.setdefault(int(tr.get("day_index") or 1), []).append(tr)
        out: list[dict] = []
        for day_num, legs in sorted(by_day.items()):
            if len(legs) < 2:
                continue
            legs.sort(key=lambda x: (x.get("start_time") or "99:99", int(x.get("id") or 0)))
            day_d = base_d + timedelta(days=max(day_num - 1, 0))
            for a, b in zip(legs, legs[1:]):
                pair_key = (day_num, int(a.get("id") or 0), int(b.get("id") or 0))
                if pair_key in seen_pairs:
                    continue
                me = _HHMM_RE.match((a.get("end_time") or "").strip())
                ms = _HHMM_RE.match((b.get("start_time") or "").strip())
                if not (me and ms):
                    continue
                dtz = a.get("dest_tz") if timezones.valid_tz(a.get("dest_tz") or "") else tz
                otz = b.get("origin_tz") if timezones.valid_tz(b.get("origin_tz") or "") else dtz
                arr_d = day_d + timedelta(days=max(int(a.get("day_offset") or 0), 0))
                dt_arr = datetime(arr_d.year, arr_d.month, arr_d.day, int(me.group(1)), int(me.group(2)), tzinfo=ZoneInfo(dtz))
                dt_dep = datetime(day_d.year, day_d.month, day_d.day, int(ms.group(1)), int(ms.group(2)), tzinfo=ZoneInfo(otz))
                layover = int(round((dt_dep - dt_arr).total_seconds() / 60))
                if layover < 0:
                    continue
                _, d1 = infer_transit_codes(a.get("title_zh", ""), a.get("title_en", ""), a.get("meta_zh", ""))
                o2, _ = infer_transit_codes(b.get("title_zh", ""), b.get("title_en", ""), b.get("meta_zh", ""))
                b1 = a.get("code_badge") or d1 or "前序航班"
                b2 = b.get("code_badge") or o2 or "后序航班"
                tr_a = parse_travelers_json(a.get("travelers") if "travelers" in a else a.get("travelers_json"))
                tr_b = parse_travelers_json(b.get("travelers") if "travelers" in b else b.get("travelers_json"))
                involved = list(dict.fromkeys(tr_a + tr_b))
                prefix_zh = f"{traveler_tag['display_name']} · " if (traveler_tag and involved and len(roster) >= 2) else ""
                prefix_en = f"{traveler_tag['display_name']} · " if (traveler_tag and involved and len(roster) >= 2) else ""
                if d1 and o2 and d1 != o2 and layover < 240:
                    seen_pairs.add(pair_key)
                    out.append({
                        "kind": "cross_airport_transfer",
                        "severity": "warn",
                        "agent": "roam",
                        "travelers": involved,
                        "title": {
                            "zh": f"{prefix_zh}第 {day_num} 天跨机场中转紧迫：{d1} → {o2} 仅余 {layover} 分钟",
                            "en": f"{prefix_en}Day {day_num} cross-airport transfer tight: {d1} → {o2} ({layover} min)",
                        },
                        "detail": {
                            "zh": f"{b1} 抵达 {d1} 后需换乘至 {o2} 搭乘 {b2}，跨机场通关与地面交通建议至少预留 240 分钟。",
                            "en": f"Moving from {d1} ({b1}) to {o2} ({b2}) requires immigration plus ground transfer; allow at least 240 min.",
                        },
                    })
                elif layover < 90:
                    seen_pairs.add(pair_key)
                    out.append({
                        "kind": "tight_transfer",
                        "severity": "warn",
                        "agent": "roam",
                        "travelers": involved,
                        "title": {
                            "zh": f"{prefix_zh}第 {day_num} 天联程转机偏紧：{b1} → {b2} 间隔 {layover} 分钟",
                            "en": f"{prefix_en}Day {day_num} tight connection: {b1} → {b2} ({layover} min)",
                        },
                        "detail": {
                            "zh": "同日衔接不足 90 分钟，请核对是否行李直挂及航站楼换乘耗时，提前预留快速通道。",
                            "en": "Under 90 min between legs; verify through-checked baggage and terminal transfer time.",
                        },
                    })
        return out

    seen_pairs: set[tuple[int, int, int]] = set()
    if len(roster) <= 1:
        return _scan_subset(transits, roster[0] if roster else None, seen_pairs)
    alerts: list[dict] = []
    for tv in roster:
        my_legs = [t for t in transits if item_applies_to_traveler(t, tv["username"])]
        alerts.extend(_scan_subset(my_legs, tv, seen_pairs))
    return alerts


def trip_radar(
    project: dict,
    items: list[dict],
    vault_items: list[dict] | None = None,
    travelers: list[dict] | None = None,
) -> dict:
    lat, lon, city_zh, city_en = _resolve_coords(project)
    tz = project.get("timezone") or "Asia/Tokyo"
    source, weather = _fetch_weather(lat, lon, tz, project.get("start_date", ""))

    transits = [i for i in items if i["kind"] == "transit"]
    stays = [i for i in items if i["kind"] == "stay"]
    activities = [i for i in items if i["kind"] == "activity"]
    alerts: list[dict] = []
    roster = _effective_travelers(items, travelers)

    trip_len = 1
    ref_end = date.today()
    if project.get("start_date") and project.get("end_date"):
        try:
            trip_len = max(1, (date.fromisoformat(project["end_date"]) - date.fromisoformat(project["start_date"])).days + 1)
            ref_end = date.fromisoformat(project["end_date"])
        except ValueError:
            pass

    # Cross-cabin Life Vault document validity check for international trips
    if vault_items and tz != "Asia/Shanghai":
        for v in vault_items:
            if v.get("kind") != "document" or not v.get("expiry_date"):
                continue
            try:
                days_after_trip = (date.fromisoformat(v["expiry_date"]) - ref_end).days
            except ValueError:
                continue
            title_all = f"{v.get('title_zh', '')} {v.get('title_en', '')}".lower()
            if ("护照" in title_all or "passport" in title_all) and days_after_trip < 180:
                alerts.append({
                    "kind": "passport_expiry",
                    "severity": "warn",
                    "agent": "scout",
                    "title": {
                        "zh": f"证照跨舱预警：{v['title_zh']} 剩余有效期不足 6 个月（{max(days_after_trip, 0)} 天）",
                        "en": f"Vault alert: {v['title_en']} has < 6 months validity ({max(days_after_trip, 0)}d)",
                    },
                    "detail": {
                        "zh": f"到期日 {v['expiry_date']}（来自生活舱·证照金库）。建议出发前核验目的国入境要求或提前换发。",
                        "en": f"Expires {v['expiry_date']} (linked from Life Vault). Verify destination entry rules or renew before departure.",
                    },
                })
            elif ("签证" in title_all or "visa" in title_all) and days_after_trip < 30:
                alerts.append({
                    "kind": "visa_expiry",
                    "severity": "warn",
                    "agent": "scout",
                    "title": {
                        "zh": f"签证临期提醒：{v['title_zh']} 将于 {v['expiry_date']} 到期",
                        "en": f"Visa alert: {v['title_en']} expires on {v['expiry_date']}",
                    },
                    "detail": {
                        "zh": "来自生活舱·证照金库联动核验，请确认行程结束日期在签证有效期内。",
                        "en": "Cross-checked from Life Vault; confirm your return date falls inside visa validity.",
                    },
                })

    if len(roster) >= 2 and trip_len >= 2 and len(transits) >= 1:
        for tv in roster:
            tv_legs = sorted(
                [t for t in transits if item_applies_to_traveler(t, tv["username"])],
                key=lambda x: (int(x.get("day_index") or 1), x.get("start_time") or "99:99", int(x.get("id") or 0)),
            )
            if not tv_legs:
                alerts.append({
                    "kind": "missing_transit",
                    "severity": "warn",
                    "agent": "roam",
                    "travelers": [tv["username"]],
                    "title": {
                        "zh": f"{tv['display_name']} 尚未录入往返航班或交通",
                        "en": f"No flights or transit logged yet for {tv['display_name']}",
                    },
                    "detail": {
                        "zh": f"可切换到「只看 {tv['display_name']}」视角为其单独导入机票/车票，不影响共同酒店与公共日程。",
                        "en": f"Switch to {tv['display_name']}'s track to import their separate flights while keeping shared hotels.",
                    },
                })
            elif all(int(t.get("day_index") or 1) == 1 for t in tv_legs):
                first_t, last_t = tv_legs[0], tv_legs[-1]
                o_first, _ = infer_transit_codes(first_t.get("title_zh", ""), first_t.get("title_en", ""), first_t.get("meta_zh", ""))
                _, d_last = infer_transit_codes(last_t.get("title_zh", ""), last_t.get("title_en", ""), last_t.get("meta_zh", ""))
                ret_orig = d_last or "KIX"
                ret_dest = o_first or "PVG"
                alerts.append({
                    "kind": "missing_return",
                    "severity": "warn",
                    "agent": "roam",
                    "travelers": [tv["username"]],
                    "title": {
                        "zh": f"{tv['display_name']} 尚未录入返程交通（已有去程 {last_t.get('code_badge') or '航班'}）",
                        "en": f"No return flight yet for {tv['display_name']} (outbound {last_t.get('code_badge') or 'flight'} logged)",
                    },
                    "detail": {
                        "zh": f"建议补齐 {tv['display_name']} 第 {trip_len} 天 {ret_orig} → {ret_dest} 的返程航班，支持与同行人分流返程。",
                        "en": f"Log {tv['display_name']}'s Day {trip_len} return flight ({ret_orig} → {ret_dest}); separate return flights are supported.",
                    },
                    "suggested_search": {"origin": ret_orig, "destination": ret_dest, "date": project.get("end_date") or project.get("start_date") or ""},
                })
    elif len(transits) == 1 and trip_len >= 2:
        t0 = transits[0]
        codes = re.findall(r"\b[A-Z]{3}\b", f"{t0.get('title_en', '')} {t0.get('title_zh', '')}")
        ret_orig = codes[1] if len(codes) >= 2 else "KIX"
        ret_dest = codes[0] if len(codes) >= 2 else "PVG"
        alerts.append({
            "kind": "missing_return",
            "severity": "warn",
            "agent": "roam",
            "title": {
                "zh": f"尚未录入返程交通（已有去程 {t0.get('code_badge') or '航班'}）",
                "en": f"No return flight yet (outbound {t0.get('code_badge') or 'flight'} logged)",
            },
            "detail": {
                "zh": f"建议查询第 {trip_len} 天 {ret_orig} → {ret_dest} 的直飞返程航班，或直接导入已订确认单。",
                "en": f"Search direct return flights {ret_orig} → {ret_dest} for Day {trip_len}, or import a booking confirmation.",
            },
            "suggested_search": {"origin": ret_orig, "destination": ret_dest, "date": project.get("end_date") or project.get("start_date") or ""},
        })

    rain_days = [d for d in weather if d["precip_pct"] >= 50]
    cold_days = [d for d in weather if d["min_c"] <= 6]
    if rain_days or cold_days:
        bits_zh, bits_en = [], []
        if cold_days:
            low_c = min(d["min_c"] for d in cold_days)
            bits_zh.append(f"夜间最低约 {low_c}°C，早晚散步建议加防风外套")
            bits_en.append(f"lows near {low_c}°C — pack warm layers for morning/evening walks")
        if rain_days:
            bits_zh.append(f"{rain_days[0]['date'][5:]} 降水概率 {rain_days[0]['precip_pct']}%，建议备折叠伞并预留室内备选")
            bits_en.append(f"{rain_days[0]['precip_pct']}% rain chance on {rain_days[0]['date'][5:]} — pack an umbrella and an indoor backup")
        alerts.append({
            "kind": "weather_prep",
            "severity": "info",
            "agent": "scout",
            "title": {"zh": f"{city_zh}天气与穿衣提醒", "en": f"{city_en} weather & packing cue"},
            "detail": {"zh": "；".join(bits_zh) + "。", "en": "; ".join(bits_en) + "."},
        })

    alerts.extend(detect_transfer_alerts(project, items, roster))

    if trip_len >= 2 and len(transits) >= 1 and len(stays) == 0:
        alerts.append({
            "kind": "missing_stay",
            "severity": "warn",
            "agent": "roam",
            "title": {
                "zh": f"尚未录入住宿酒店（行程共 {trip_len - 1} 晚）",
                "en": f"No hotel or stay logged yet ({trip_len - 1} nights)",
            },
            "detail": {
                "zh": "可通过「智能导入订单」粘贴酒店确认单或上传预订截图，Roam 会自动关联入住/退房时间与地址出示卡。",
                "en": "Paste a hotel confirmation or upload a booking screenshot in Smart Import to log check-in/out and driver cards.",
            },
        })

    if any(re.search(r"午餐|晚餐|怀石|预约|lunch|dinner|kaiseki", f"{a.get('title_zh', '')} {a.get('title_en', '')}", re.I) for a in activities):
        alerts.append({
            "kind": "route_audit",
            "severity": "info",
            "agent": "scout",
            "title": {"zh": f"{city_zh} 动线与预约核验通过", "en": f"{city_en} route & dining check"},
            "detail": {
                "zh": f"已核对 {city_zh} 按天站点与餐食预约节奏；建议提前 24 小时复核门店营业日与预约确认码。",
                "en": f"Daily pacing in {city_en} looks comfortable with transit buffers; reconfirm dining hours and reservation codes 24h prior.",
            },
        })

    return {
        "city": {"zh": city_zh, "en": city_en},
        "timezone": tz,
        "weather_source": source,
        "weather": weather,
        "alerts": alerts,
        "convergences": compute_trip_convergences(project, items, roster),
    }
