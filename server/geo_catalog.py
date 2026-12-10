"""Extended global commercial airport catalog & SQLite-cached geocoding fallback."""

from __future__ import annotations

import json
import math
import os
import re
import time
import urllib.parse
import urllib.request
import unicodedata

from . import db as db_mod

EXTRA_AIRPORTS: dict[str, dict] = {
    # Mainland China regional & tourism hubs
    "LJG": {"city_zh": "丽江三义", "city_en": "Lijiang", "tz": "Asia/Shanghai", "lat": 26.6792, "lon": 100.2459},
    "DLU": {"city_zh": "大理凤仪", "city_en": "Dali", "tz": "Asia/Shanghai", "lat": 25.6494, "lon": 100.3194},
    "JHG": {"city_zh": "西双版纳嘎洒", "city_en": "Xishuangbanna", "tz": "Asia/Shanghai", "lat": 21.9739, "lon": 100.7596},
    "KWL": {"city_zh": "桂林两江", "city_en": "Guilin", "tz": "Asia/Shanghai", "lat": 25.2181, "lon": 110.0392},
    "KWE": {"city_zh": "贵阳龙洞堡", "city_en": "Guiyang", "tz": "Asia/Shanghai", "lat": 26.5385, "lon": 106.8007},
    "LHW": {"city_zh": "兰州中川", "city_en": "Lanzhou", "tz": "Asia/Shanghai", "lat": 36.5152, "lon": 103.6205},
    "XNN": {"city_zh": "西宁曹家堡", "city_en": "Xining", "tz": "Asia/Shanghai", "lat": 36.5275, "lon": 102.0431},
    "INC": {"city_zh": "银川河东", "city_en": "Yinchuan", "tz": "Asia/Shanghai", "lat": 38.3217, "lon": 106.3925},
    "HET": {"city_zh": "呼和浩特白塔", "city_en": "Hohhot", "tz": "Asia/Shanghai", "lat": 40.8514, "lon": 111.8241},
    "HLD": {"city_zh": "海拉尔东山", "city_en": "Hailar", "tz": "Asia/Shanghai", "lat": 49.2050, "lon": 119.8250},
    "TYN": {"city_zh": "太原武宿", "city_en": "Taiyuan", "tz": "Asia/Shanghai", "lat": 37.7469, "lon": 112.6284},
    "SJW": {"city_zh": "石家庄正定", "city_en": "Shijiazhuang", "tz": "Asia/Shanghai", "lat": 38.2807, "lon": 114.6973},
    "KHN": {"city_zh": "南昌昌北", "city_en": "Nanchang", "tz": "Asia/Shanghai", "lat": 28.8650, "lon": 115.9000},
    "HFE": {"city_zh": "合肥新桥", "city_en": "Hefei", "tz": "Asia/Shanghai", "lat": 31.9872, "lon": 116.9758},
    "NNG": {"city_zh": "南宁吴圩", "city_en": "Nanning", "tz": "Asia/Shanghai", "lat": 22.6083, "lon": 108.1724},
    "BHY": {"city_zh": "北海福成", "city_en": "Beihai", "tz": "Asia/Shanghai", "lat": 21.5394, "lon": 109.2938},
    "ZUH": {"city_zh": "珠海金湾", "city_en": "Zhuhai", "tz": "Asia/Shanghai", "lat": 22.0064, "lon": 113.3761},
    "SWA": {"city_zh": "揭阳潮汕", "city_en": "Jieyang Chaoshan", "tz": "Asia/Shanghai", "lat": 23.5520, "lon": 116.5033},
    "JJN": {"city_zh": "泉州晋江", "city_en": "Quanzhou", "tz": "Asia/Shanghai", "lat": 24.7964, "lon": 118.5897},
    "WNZ": {"city_zh": "温州龙湾", "city_en": "Wenzhou", "tz": "Asia/Shanghai", "lat": 27.9122, "lon": 120.8519},
    "YNT": {"city_zh": "烟台蓬莱", "city_en": "Yantai", "tz": "Asia/Shanghai", "lat": 37.6596, "lon": 120.9855},
    "WEH": {"city_zh": "威海大水泊", "city_en": "Weihai", "tz": "Asia/Shanghai", "lat": 37.1871, "lon": 122.2288},
    "NTG": {"city_zh": "南通兴东", "city_en": "Nantong", "tz": "Asia/Shanghai", "lat": 32.0708, "lon": 120.9756},
    "CZX": {"city_zh": "常州奔牛", "city_en": "Changzhou", "tz": "Asia/Shanghai", "lat": 31.9197, "lon": 119.7789},
    "YTY": {"city_zh": "扬州泰州", "city_en": "Yangzhou", "tz": "Asia/Shanghai", "lat": 32.5633, "lon": 119.7197},
    "AAT": {"city_zh": "阿勒泰雪都", "city_en": "Altay", "tz": "Asia/Shanghai", "lat": 47.7504, "lon": 88.0862},
    "YIN": {"city_zh": "伊宁", "city_en": "Yining", "tz": "Asia/Shanghai", "lat": 43.9558, "lon": 81.3303},
    "KHG": {"city_zh": "喀什徕宁", "city_en": "Kashgar", "tz": "Asia/Shanghai", "lat": 39.5429, "lon": 76.0200},
    "LXA": {"city_zh": "拉萨贡嘎", "city_en": "Lhasa", "tz": "Asia/Shanghai", "lat": 29.2978, "lon": 90.9119},
    "NBS": {"city_zh": "长白山", "city_en": "Changbaishan", "tz": "Asia/Shanghai", "lat": 42.0669, "lon": 127.6061},
    "YNJ": {"city_zh": "延吉朝阳川", "city_en": "Yanji", "tz": "Asia/Shanghai", "lat": 42.8828, "lon": 129.4513},
    "DYG": {"city_zh": "张家界荷花", "city_en": "Zhangjiajie", "tz": "Asia/Shanghai", "lat": 29.1028, "lon": 110.4431},
    "ZHA": {"city_zh": "湛江吴川", "city_en": "Zhanjiang", "tz": "Asia/Shanghai", "lat": 21.3853, "lon": 110.6775},
    "MIG": {"city_zh": "绵阳南郊", "city_en": "Mianyang", "tz": "Asia/Shanghai", "lat": 31.4281, "lon": 104.7411},
    # Taiwan extras
    "TSA": {"city_zh": "台北松山", "city_en": "Taipei Songshan", "tz": "Asia/Taipei", "lat": 25.0694, "lon": 121.5525},
    "KHH": {"city_zh": "高雄小港", "city_en": "Kaohsiung", "tz": "Asia/Taipei", "lat": 22.5771, "lon": 120.3500},
    "RMQ": {"city_zh": "台中清泉岗", "city_en": "Taichung", "tz": "Asia/Taipei", "lat": 24.2647, "lon": 120.6206},
    # Japan & Korea regional
    "ISG": {"city_zh": "石垣岛", "city_en": "Ishigaki", "tz": "Asia/Tokyo", "lat": 24.3964, "lon": 124.2450},
    "MMY": {"city_zh": "宫古岛", "city_en": "Miyako", "tz": "Asia/Tokyo", "lat": 24.7828, "lon": 125.2951},
    "KOJ": {"city_zh": "鹿儿岛", "city_en": "Kagoshima", "tz": "Asia/Tokyo", "lat": 31.8034, "lon": 130.7194},
    "KMJ": {"city_zh": "熊本", "city_en": "Kumamoto", "tz": "Asia/Tokyo", "lat": 32.8373, "lon": 130.8551},
    "NGS": {"city_zh": "长崎", "city_en": "Nagasaki", "tz": "Asia/Tokyo", "lat": 32.9169, "lon": 129.9136},
    "OIT": {"city_zh": "大分", "city_en": "Oita", "tz": "Asia/Tokyo", "lat": 33.4794, "lon": 131.7372},
    "MYJ": {"city_zh": "松山", "city_en": "Matsuyama", "tz": "Asia/Tokyo", "lat": 33.8272, "lon": 132.6997},
    "TAK": {"city_zh": "高松", "city_en": "Takamatsu", "tz": "Asia/Tokyo", "lat": 34.2142, "lon": 134.0156},
    "OKJ": {"city_zh": "冈山", "city_en": "Okayama", "tz": "Asia/Tokyo", "lat": 34.7570, "lon": 133.8553},
    "TOY": {"city_zh": "富山", "city_en": "Toyama", "tz": "Asia/Tokyo", "lat": 36.6483, "lon": 137.1875},
    "KMQ": {"city_zh": "小松", "city_en": "Komatsu", "tz": "Asia/Tokyo", "lat": 36.3946, "lon": 136.4065},
    "KIJ": {"city_zh": "新潟", "city_en": "Niigata", "tz": "Asia/Tokyo", "lat": 37.9558, "lon": 139.1114},
    "AOJ": {"city_zh": "青森", "city_en": "Aomori", "tz": "Asia/Tokyo", "lat": 40.7347, "lon": 140.6908},
    "KUH": {"city_zh": "钏路", "city_en": "Kushiro", "tz": "Asia/Tokyo", "lat": 43.0410, "lon": 144.1930},
    "MMB": {"city_zh": "女满别", "city_en": "Memanbetsu", "tz": "Asia/Tokyo", "lat": 43.8806, "lon": 144.1641},
    "OBO": {"city_zh": "带广", "city_en": "Obihiro", "tz": "Asia/Tokyo", "lat": 42.7333, "lon": 143.2172},
    "WKJ": {"city_zh": "稚内", "city_en": "Wakkanai", "tz": "Asia/Tokyo", "lat": 45.4042, "lon": 141.8008},
    "FSZ": {"city_zh": "静冈", "city_en": "Shizuoka", "tz": "Asia/Tokyo", "lat": 34.7961, "lon": 138.1894},
    "TAE": {"city_zh": "大邱", "city_en": "Daegu", "tz": "Asia/Seoul", "lat": 35.8941, "lon": 128.6589},
    "CJJ": {"city_zh": "清州", "city_en": "Cheongju", "tz": "Asia/Seoul", "lat": 36.7166, "lon": 127.4991},
    # SE Asia, South Asia, Middle East, Africa
    "DMK": {"city_zh": "曼谷廊曼", "city_en": "Bangkok Don Mueang", "tz": "Asia/Bangkok", "lat": 13.9126, "lon": 100.6067},
    "CNX": {"city_zh": "清迈", "city_en": "Chiang Mai", "tz": "Asia/Bangkok", "lat": 18.7668, "lon": 98.9626},
    "HKT": {"city_zh": "普吉岛", "city_en": "Phuket", "tz": "Asia/Bangkok", "lat": 8.1132, "lon": 98.3169},
    "KBV": {"city_zh": "甲米", "city_en": "Krabi", "tz": "Asia/Bangkok", "lat": 8.0991, "lon": 98.9862},
    "USM": {"city_zh": "苏梅岛", "city_en": "Koh Samui", "tz": "Asia/Bangkok", "lat": 9.5478, "lon": 100.0623},
    "HAN": {"city_zh": "河内内排", "city_en": "Hanoi", "tz": "Asia/Ho_Chi_Minh", "lat": 21.2212, "lon": 105.8072},
    "SGN": {"city_zh": "胡志明市新山一", "city_en": "Ho Chi Minh City", "tz": "Asia/Ho_Chi_Minh", "lat": 10.8188, "lon": 106.6519},
    "DAD": {"city_zh": "岘港", "city_en": "Da Nang", "tz": "Asia/Ho_Chi_Minh", "lat": 16.0439, "lon": 108.1994},
    "CXR": {"city_zh": "芽庄金兰", "city_en": "Nha Trang", "tz": "Asia/Ho_Chi_Minh", "lat": 11.9982, "lon": 109.2194},
    "PQC": {"city_zh": "富国岛", "city_en": "Phu Quoc", "tz": "Asia/Ho_Chi_Minh", "lat": 10.1698, "lon": 103.9931},
    "REP": {"city_zh": "暹粒", "city_en": "Siem Reap", "tz": "Asia/Phnom_Penh", "lat": 13.4107, "lon": 103.8128},
    "PNH": {"city_zh": "金边", "city_en": "Phnom Penh", "tz": "Asia/Phnom_Penh", "lat": 11.5466, "lon": 104.8441},
    "VTE": {"city_zh": "万象", "city_en": "Vientiane", "tz": "Asia/Vientiane", "lat": 17.9883, "lon": 102.5633},
    "LPQ": {"city_zh": "琅勃拉邦", "city_en": "Luang Prabang", "tz": "Asia/Vientiane", "lat": 19.8973, "lon": 102.1609},
    "RGN": {"city_zh": "仰光", "city_en": "Yangon", "tz": "Asia/Yangon", "lat": 16.9073, "lon": 96.1332},
    "PEN": {"city_zh": "槟城", "city_en": "Penang", "tz": "Asia/Kuala_Lumpur", "lat": 5.2971, "lon": 100.2769},
    "BKI": {"city_zh": "亚庇", "city_en": "Kota Kinabalu", "tz": "Asia/Kuala_Lumpur", "lat": 5.9372, "lon": 116.0512},
    "KCH": {"city_zh": "古晋", "city_en": "Kuching", "tz": "Asia/Kuala_Lumpur", "lat": 1.4847, "lon": 110.3469},
    "LGK": {"city_zh": "兰卡威", "city_en": "Langkawi", "tz": "Asia/Kuala_Lumpur", "lat": 6.3297, "lon": 99.7287},
    "CGK": {"city_zh": "雅加达苏加诺", "city_en": "Jakarta", "tz": "Asia/Jakarta", "lat": -6.1256, "lon": 106.6559},
    "DPS": {"city_zh": "巴厘岛登巴萨", "city_en": "Bali Denpasar", "tz": "Asia/Makassar", "lat": -8.7482, "lon": 115.1672},
    "SUB": {"city_zh": "泗水", "city_en": "Surabaya", "tz": "Asia/Jakarta", "lat": -7.3798, "lon": 112.7869},
    "MNL": {"city_zh": "马尼拉", "city_en": "Manila", "tz": "Asia/Manila", "lat": 14.5086, "lon": 121.0194},
    "CEB": {"city_zh": "宿务", "city_en": "Cebu", "tz": "Asia/Manila", "lat": 10.3075, "lon": 123.9794},
    "MPH": {"city_zh": "长滩岛卡迪克兰", "city_en": "Boracay Caticlan", "tz": "Asia/Manila", "lat": 11.9245, "lon": 121.9540},
    "MLE": {"city_zh": "马尔代夫马累", "city_en": "Male Maldives", "tz": "Indian/Maldives", "lat": 4.1918, "lon": 73.5291},
    "CMB": {"city_zh": "科伦坡", "city_en": "Colombo", "tz": "Asia/Colombo", "lat": 7.1808, "lon": 79.8841},
    "KTM": {"city_zh": "加德满都", "city_en": "Kathmandu", "tz": "Asia/Kathmandu", "lat": 27.6966, "lon": 85.3591},
    "DEL": {"city_zh": "新德里", "city_en": "New Delhi", "tz": "Asia/Kolkata", "lat": 28.5562, "lon": 77.1000},
    "BOM": {"city_zh": "孟买", "city_en": "Mumbai", "tz": "Asia/Kolkata", "lat": 19.0896, "lon": 72.8656},
    "BLR": {"city_zh": "班加罗尔", "city_en": "Bengaluru", "tz": "Asia/Kolkata", "lat": 13.1986, "lon": 77.7066},
    "DOH": {"city_zh": "多哈哈马德", "city_en": "Doha", "tz": "Asia/Qatar", "lat": 25.2731, "lon": 51.6081},
    "AUH": {"city_zh": "阿布扎比", "city_en": "Abu Dhabi", "tz": "Asia/Dubai", "lat": 24.4330, "lon": 54.6511},
    "RUH": {"city_zh": "利雅得", "city_en": "Riyadh", "tz": "Asia/Riyadh", "lat": 24.9576, "lon": 46.6988},
    "JED": {"city_zh": "吉达", "city_en": "Jeddah", "tz": "Asia/Riyadh", "lat": 21.6796, "lon": 39.1565},
    "IST": {"city_zh": "伊斯坦布尔", "city_en": "Istanbul", "tz": "Europe/Istanbul", "lat": 41.2753, "lon": 28.7519},
    "SAW": {"city_zh": "伊斯坦布尔萨比哈", "city_en": "Istanbul Sabiha", "tz": "Europe/Istanbul", "lat": 40.8986, "lon": 29.3092},
    "TLV": {"city_zh": "特拉维夫", "city_en": "Tel Aviv", "tz": "Asia/Jerusalem", "lat": 32.0114, "lon": 34.8867},
    "CAI": {"city_zh": "开罗", "city_en": "Cairo", "tz": "Africa/Cairo", "lat": 30.1219, "lon": 31.4056},
    "CMN": {"city_zh": "卡萨布兰卡", "city_en": "Casablanca", "tz": "Africa/Casablanca", "lat": 33.3675, "lon": -7.5899},
    "RAK": {"city_zh": "马拉喀什", "city_en": "Marrakech", "tz": "Africa/Casablanca", "lat": 31.6069, "lon": -8.0363},
    "NBO": {"city_zh": "内罗毕", "city_en": "Nairobi", "tz": "Africa/Nairobi", "lat": -1.3192, "lon": 36.9278},
    "JNB": {"city_zh": "约翰内斯堡", "city_en": "Johannesburg", "tz": "Africa/Johannesburg", "lat": -26.1392, "lon": 28.2460},
    "CPT": {"city_zh": "开普敦", "city_en": "Cape Town", "tz": "Africa/Johannesburg", "lat": -33.9648, "lon": 18.6017},
    "MRU": {"city_zh": "毛里求斯", "city_en": "Mauritius", "tz": "Indian/Mauritius", "lat": -20.4302, "lon": 57.6836},
    # Europe
    "LGW": {"city_zh": "伦敦盖特威克", "city_en": "London Gatwick", "tz": "Europe/London", "lat": 51.1537, "lon": -0.1821},
    "STN": {"city_zh": "伦敦斯坦斯特德", "city_en": "London Stansted", "tz": "Europe/London", "lat": 51.8850, "lon": 0.2350},
    "MAN": {"city_zh": "曼彻斯特", "city_en": "Manchester", "tz": "Europe/London", "lat": 53.3537, "lon": -2.2750},
    "EDI": {"city_zh": "爱丁堡", "city_en": "Edinburgh", "tz": "Europe/London", "lat": 55.9500, "lon": -3.3725},
    "DUB": {"city_zh": "都柏林", "city_en": "Dublin", "tz": "Europe/Dublin", "lat": 53.4213, "lon": -6.2701},
    "ORY": {"city_zh": "巴黎奥利", "city_en": "Paris Orly", "tz": "Europe/Paris", "lat": 48.7262, "lon": 2.3652},
    "NCE": {"city_zh": "尼斯", "city_en": "Nice", "tz": "Europe/Paris", "lat": 43.6584, "lon": 7.2159},
    "LYS": {"city_zh": "里昂", "city_en": "Lyon", "tz": "Europe/Paris", "lat": 45.7256, "lon": 5.0811},
    "MRS": {"city_zh": "马赛", "city_en": "Marseille", "tz": "Europe/Paris", "lat": 43.4393, "lon": 5.2214},
    "BRU": {"city_zh": "布鲁塞尔", "city_en": "Brussels", "tz": "Europe/Brussels", "lat": 50.9014, "lon": 4.4844},
    "MUC": {"city_zh": "慕尼黑", "city_en": "Munich", "tz": "Europe/Berlin", "lat": 48.3538, "lon": 11.7861},
    "BER": {"city_zh": "柏林勃兰登堡", "city_en": "Berlin", "tz": "Europe/Berlin", "lat": 52.3667, "lon": 13.5033},
    "DUS": {"city_zh": "杜塞尔多夫", "city_en": "Dusseldorf", "tz": "Europe/Berlin", "lat": 51.2895, "lon": 6.7668},
    "HAM": {"city_zh": "汉堡", "city_en": "Hamburg", "tz": "Europe/Berlin", "lat": 53.6304, "lon": 9.9882},
    "GVA": {"city_zh": "日内瓦", "city_en": "Geneva", "tz": "Europe/Zurich", "lat": 46.2381, "lon": 6.1090},
    "VIE": {"city_zh": "维也纳", "city_en": "Vienna", "tz": "Europe/Vienna", "lat": 48.1103, "lon": 16.5697},
    "SZG": {"city_zh": "萨尔茨堡", "city_en": "Salzburg", "tz": "Europe/Vienna", "lat": 47.7933, "lon": 13.0043},
    "PRG": {"city_zh": "布拉格", "city_en": "Prague", "tz": "Europe/Prague", "lat": 50.1008, "lon": 14.2600},
    "BUD": {"city_zh": "布达佩斯", "city_en": "Budapest", "tz": "Europe/Budapest", "lat": 47.4369, "lon": 19.2556},
    "WAW": {"city_zh": "华沙", "city_en": "Warsaw", "tz": "Europe/Warsaw", "lat": 52.1657, "lon": 20.9671},
    "MXP": {"city_zh": "米兰马尔彭萨", "city_en": "Milan Malpensa", "tz": "Europe/Rome", "lat": 45.6306, "lon": 8.7281},
    "LIN": {"city_zh": "米兰利纳特", "city_en": "Milan Linate", "tz": "Europe/Rome", "lat": 45.4451, "lon": 9.2767},
    "FCO": {"city_zh": "罗马菲乌米奇诺", "city_en": "Rome Fiumicino", "tz": "Europe/Rome", "lat": 41.8003, "lon": 12.2389},
    "VCE": {"city_zh": "威尼斯", "city_en": "Venice", "tz": "Europe/Rome", "lat": 45.5053, "lon": 12.3519},
    "NAP": {"city_zh": "那不勒斯", "city_en": "Naples", "tz": "Europe/Rome", "lat": 40.8860, "lon": 14.2908},
    "FLR": {"city_zh": "佛罗伦萨", "city_en": "Florence", "tz": "Europe/Rome", "lat": 43.8100, "lon": 11.2051},
    "MAD": {"city_zh": "马德里", "city_en": "Madrid", "tz": "Europe/Madrid", "lat": 40.4983, "lon": -3.5676},
    "BCN": {"city_zh": "巴塞罗那", "city_en": "Barcelona", "tz": "Europe/Madrid", "lat": 41.2974, "lon": 2.0833},
    "LIS": {"city_zh": "里斯本", "city_en": "Lisbon", "tz": "Europe/Lisbon", "lat": 38.7813, "lon": -9.1359},
    "OPO": {"city_zh": "波尔图", "city_en": "Porto", "tz": "Europe/Lisbon", "lat": 41.2481, "lon": -8.6814},
    "ATH": {"city_zh": "雅典", "city_en": "Athens", "tz": "Europe/Athens", "lat": 37.9364, "lon": 23.9445},
    "JTR": {"city_zh": "圣托里尼", "city_en": "Santorini", "tz": "Europe/Athens", "lat": 36.3992, "lon": 25.4793},
    "CPH": {"city_zh": "哥本哈根", "city_en": "Copenhagen", "tz": "Europe/Copenhagen", "lat": 55.6180, "lon": 12.6508},
    "ARN": {"city_zh": "斯德哥尔摩", "city_en": "Stockholm", "tz": "Europe/Stockholm", "lat": 59.6519, "lon": 17.9186},
    "OSL": {"city_zh": "奥斯陆", "city_en": "Oslo", "tz": "Europe/Oslo", "lat": 60.1976, "lon": 11.1004},
    "BGO": {"city_zh": "卑尔根", "city_en": "Bergen", "tz": "Europe/Oslo", "lat": 60.2934, "lon": 5.2181},
    "TOS": {"city_zh": "特罗姆瑟", "city_en": "Tromso", "tz": "Europe/Oslo", "lat": 69.6833, "lon": 18.9189},
    "HEL": {"city_zh": "赫尔辛基", "city_en": "Helsinki", "tz": "Europe/Helsinki", "lat": 60.3172, "lon": 24.9633},
    "RVN": {"city_zh": "罗瓦涅米", "city_en": "Rovaniemi", "tz": "Europe/Helsinki", "lat": 66.5648, "lon": 25.8304},
    "KEF": {"city_zh": "冰岛凯夫拉维克", "city_en": "Reykjavik Keflavik", "tz": "Atlantic/Reykjavik", "lat": 63.9850, "lon": -22.6056},
    "SVO": {"city_zh": "莫斯科谢列梅捷沃", "city_en": "Moscow Sheremetyevo", "tz": "Europe/Moscow", "lat": 55.9726, "lon": 37.4146},
    "LED": {"city_zh": "圣彼得堡", "city_en": "Saint Petersburg", "tz": "Europe/Moscow", "lat": 59.8003, "lon": 30.2625},
    # Oceania & Americas
    "MEL": {"city_zh": "墨尔本", "city_en": "Melbourne", "tz": "Australia/Melbourne", "lat": -37.6733, "lon": 144.8433},
    "BNE": {"city_zh": "布里斯班", "city_en": "Brisbane", "tz": "Australia/Brisbane", "lat": -27.3842, "lon": 153.1175},
    "PER": {"city_zh": "珀斯", "city_en": "Perth", "tz": "Australia/Perth", "lat": -31.9403, "lon": 115.9672},
    "ADL": {"city_zh": "阿德莱德", "city_en": "Adelaide", "tz": "Australia/Adelaide", "lat": -34.9450, "lon": 138.5306},
    "CNS": {"city_zh": "凯恩斯", "city_en": "Cairns", "tz": "Australia/Brisbane", "lat": -16.8858, "lon": 145.7553},
    "OOL": {"city_zh": "黄金海岸", "city_en": "Gold Coast", "tz": "Australia/Brisbane", "lat": -28.1644, "lon": 153.5047},
    "AKL": {"city_zh": "奥克兰", "city_en": "Auckland", "tz": "Pacific/Auckland", "lat": -37.0082, "lon": 174.7850},
    "WLG": {"city_zh": "惠灵顿", "city_en": "Wellington", "tz": "Pacific/Auckland", "lat": -41.3272, "lon": 174.8053},
    "CHC": {"city_zh": "基督城", "city_en": "Christchurch", "tz": "Pacific/Auckland", "lat": -43.4894, "lon": 172.5322},
    "ZQN": {"city_zh": "皇后镇", "city_en": "Queenstown", "tz": "Pacific/Auckland", "lat": -45.0211, "lon": 168.7392},
    "NAN": {"city_zh": "斐济楠迪", "city_en": "Fiji Nadi", "tz": "Pacific/Fiji", "lat": -17.7554, "lon": 177.4431},
    "PPT": {"city_zh": "大溪地帕皮提", "city_en": "Tahiti Papeete", "tz": "Pacific/Tahiti", "lat": -17.5537, "lon": -149.6070},
    "HNL": {"city_zh": "夏威夷檀香山", "city_en": "Honolulu", "tz": "Pacific/Honolulu", "lat": 21.3187, "lon": -157.9225},
    "GUM": {"city_zh": "关岛", "city_en": "Guam", "tz": "Pacific/Guam", "lat": 13.4834, "lon": 144.7960},
    "SPN": {"city_zh": "塞班岛", "city_en": "Saipan", "tz": "Pacific/Saipan", "lat": 15.1190, "lon": 145.7294},
    "EWR": {"city_zh": "纽约纽瓦克", "city_en": "Newark", "tz": "America/New_York", "lat": 40.6895, "lon": -74.1745},
    "LGA": {"city_zh": "纽约拉瓜迪亚", "city_en": "New York LaGuardia", "tz": "America/New_York", "lat": 40.7769, "lon": -73.8740},
    "BOS": {"city_zh": "波士顿", "city_en": "Boston", "tz": "America/New_York", "lat": 42.3656, "lon": -71.0096},
    "IAD": {"city_zh": "华盛顿杜勒斯", "city_en": "Washington Dulles", "tz": "America/New_York", "lat": 38.9531, "lon": -77.4565},
    "DCA": {"city_zh": "华盛顿里根", "city_en": "Washington Reagan", "tz": "America/New_York", "lat": 38.8512, "lon": -77.0402},
    "ORD": {"city_zh": "芝加哥奥黑尔", "city_en": "Chicago O'Hare", "tz": "America/Chicago", "lat": 41.9742, "lon": -87.9073},
    "ATL": {"city_zh": "亚特兰大", "city_en": "Atlanta", "tz": "America/New_York", "lat": 33.6407, "lon": -84.4277},
    "MIA": {"city_zh": "迈阿密", "city_en": "Miami", "tz": "America/New_York", "lat": 25.7959, "lon": -80.2870},
    "MCO": {"city_zh": "奥兰多", "city_en": "Orlando", "tz": "America/New_York", "lat": 28.4312, "lon": -81.3081},
    "DFW": {"city_zh": "达拉斯", "city_en": "Dallas", "tz": "America/Chicago", "lat": 32.8998, "lon": -97.0403},
    "IAH": {"city_zh": "休斯敦", "city_en": "Houston", "tz": "America/Chicago", "lat": 29.9902, "lon": -95.3368},
    "DEN": {"city_zh": "丹佛", "city_en": "Denver", "tz": "America/Denver", "lat": 39.8561, "lon": -104.6737},
    "PHX": {"city_zh": "凤凰城", "city_en": "Phoenix", "tz": "America/Phoenix", "lat": 33.4342, "lon": -112.0116},
    "LAS": {"city_zh": "拉斯维加斯", "city_en": "Las Vegas", "tz": "America/Los_Angeles", "lat": 36.0840, "lon": -115.1537},
    "SAN": {"city_zh": "圣迭戈", "city_en": "San Diego", "tz": "America/Los_Angeles", "lat": 32.7338, "lon": -117.1933},
    "PDX": {"city_zh": "波特兰", "city_en": "Portland", "tz": "America/Los_Angeles", "lat": 45.5898, "lon": -122.5951},
    "ANC": {"city_zh": "安克雷奇", "city_en": "Anchorage", "tz": "America/Anchorage", "lat": 61.1743, "lon": -149.9962},
    "YYZ": {"city_zh": "多伦多皮尔逊", "city_en": "Toronto Pearson", "tz": "America/Toronto", "lat": 43.6777, "lon": -79.6248},
    "YUL": {"city_zh": "蒙特利尔", "city_en": "Montreal", "tz": "America/Toronto", "lat": 45.4706, "lon": -73.7408},
    "YYC": {"city_zh": "卡尔加里", "city_en": "Calgary", "tz": "America/Edmonton", "lat": 51.1215, "lon": -114.0076},
    "MEX": {"city_zh": "墨西哥城", "city_en": "Mexico City", "tz": "America/Mexico_City", "lat": 19.4363, "lon": -99.0721},
    "CUN": {"city_zh": "坎昆", "city_en": "Cancun", "tz": "America/Cancun", "lat": 21.0365, "lon": -86.8771},
    "LIM": {"city_zh": "利马", "city_en": "Lima", "tz": "America/Lima", "lat": -12.0219, "lon": -77.1143},
    "SCL": {"city_zh": "圣地亚哥", "city_en": "Santiago", "tz": "America/Santiago", "lat": -33.3930, "lon": -70.7858},
    "GRU": {"city_zh": "圣保罗", "city_en": "Sao Paulo", "tz": "America/Sao_Paulo", "lat": -23.4356, "lon": -46.4731},
    "GIG": {"city_zh": "里约热内卢", "city_en": "Rio de Janeiro", "tz": "America/Sao_Paulo", "lat": -22.8099, "lon": -43.2505},
    "EZE": {"city_zh": "布宜诺斯艾利斯", "city_en": "Buenos Aires", "tz": "America/Argentina/Buenos_Aires", "lat": -34.8222, "lon": -58.5358},
}

EXTRA_CITY_ALIASES: dict[str, str] = {
    "丽江": "LJG", "大理": "DLU", "西双版纳": "JHG", "桂林": "KWL", "贵阳": "KWE",
    "兰州": "LHW", "西宁": "XNN", "银川": "INC", "呼和浩特": "HET", "海拉尔": "HLD", "呼伦贝尔": "HLD",
    "太原": "TYN", "石家庄": "SJW", "南昌": "KHN", "合肥": "HFE", "南宁": "NNG", "北海": "BHY",
    "珠海": "ZUH", "潮汕": "SWA", "揭阳": "SWA", "泉州": "JJN", "温州": "WNZ", "烟台": "YNT",
    "威海": "WEH", "南通": "NTG", "常州": "CZX", "扬州": "YTY", "阿勒泰": "AAT", "伊宁": "YIN",
    "喀什": "KHG", "拉萨": "LXA", "长白山": "NBS", "延吉": "YNJ", "张家界": "DYG", "湛江": "ZHA",
    "高雄": "KHH", "台中": "RMQ", "台北松山": "TSA",
    "石垣": "ISG", "宫古": "MMY", "鹿儿岛": "KOJ", "熊本": "KMJ", "长崎": "NGS",
    "大分": "OIT", "高松": "TAK", "冈山": "OKJ", "富山": "TOY", "小松": "KMQ", "金泽": "KMQ",
    "新潟": "KIJ", "青森": "AOJ", "钏路": "KUH", "女满别": "MMB", "带广": "OBO", "稚内": "WKJ", "静冈": "FSZ",
    "清迈": "CNX", "chiang mai": "CNX", "普吉": "HKT", "普吉岛": "HKT", "phuket": "HKT",
    "甲米": "KBV", "苏梅": "USM", "苏梅岛": "USM", "廊曼": "DMK",
    "河内": "HAN", "hanoi": "HAN", "胡志明": "SGN", "岘港": "DAD", "芽庄": "CXR", "富国岛": "PQC",
    "暹粒": "REP", "金边": "PNH", "万象": "VTE", "琅勃拉邦": "LPQ", "仰光": "RGN",
    "槟城": "PEN", "亚庇": "BKI", "沙巴": "BKI", "古晋": "KCH", "兰卡威": "LGK",
    "雅加达": "CGK", "jakarta": "CGK", "巴厘岛": "DPS", "巴厘": "DPS", "bali": "DPS", "denpasar": "DPS",
    "马尼拉": "MNL", "宿务": "CEB", "长滩岛": "MPH", "马尔代夫": "MLE", "马累": "MLE", "maldives": "MLE",
    "科伦坡": "CMB", "加德满都": "KTM", "新德里": "DEL", "孟买": "BOM", "班加罗尔": "BLR",
    "多哈": "DOH", "doha": "DOH", "阿布扎比": "AUH", "利雅得": "RUH", "吉达": "JED",
    "伊斯坦布尔": "IST", "istanbul": "IST", "特拉维夫": "TLV", "开罗": "CAI", "cairo": "CAI",
    "卡萨布兰卡": "CMN", "马拉喀什": "RAK", "内罗毕": "NBO", "约翰内斯堡": "JNB", "开普敦": "CPT", "毛里求斯": "MRU",
    "盖特威克": "LGW", "曼彻斯特": "MAN", "爱丁堡": "EDI", "都柏林": "DUB",
    "巴黎奥利": "ORY", "尼斯": "NCE", "里昂": "LYS", "马赛": "MRS", "布鲁塞尔": "BRU",
    "慕尼黑": "MUC", "munich": "MUC", "柏林": "BER", "berlin": "BER", "杜塞尔多夫": "DUS", "汉堡": "HAM",
    "日内瓦": "GVA", "维也纳": "VIE", "vienna": "VIE", "萨尔茨堡": "SZG",
    "布拉格": "PRG", "prague": "PRG", "布达佩斯": "BUD", "华沙": "WAW",
    "米兰": "MXP", "milan": "MXP", "马尔彭萨": "MXP", "利纳特": "LIN",
    "罗马": "FCO", "rome": "FCO", "威尼斯": "VCE", "venice": "VCE", "那不勒斯": "NAP", "佛罗伦萨": "FLR",
    "马德里": "MAD", "madrid": "MAD", "巴塞罗那": "BCN", "barcelona": "BCN", "里斯本": "LIS", "波尔图": "OPO",
    "雅典": "ATH", "athens": "ATH", "圣托里尼": "JTR",
    "哥本哈根": "CPH", "斯德哥尔摩": "ARN", "奥斯陆": "OSL", "卑尔根": "BGO", "特罗姆瑟": "TOS",
    "赫尔辛基": "HEL", "罗瓦涅米": "RVN", "冰岛": "KEF", "雷克雅未克": "KEF", "reykjavik": "KEF", "iceland": "KEF",
    "莫斯科": "SVO", "moscow": "SVO", "圣彼得堡": "LED",
    "墨尔本": "MEL", "melbourne": "MEL", "布里斯班": "BNE", "珀斯": "PER", "阿德莱德": "ADL", "凯恩斯": "CNS", "黄金海岸": "OOL",
    "奥克兰": "AKL", "auckland": "AKL", "惠灵顿": "WLG", "基督城": "CHC", "皇后镇": "ZQN",
    "斐济": "NAN", "大溪地": "PPT", "夏威夷": "HNL", "檀香山": "HNL", "honolulu": "HNL", "关岛": "GUM", "塞班": "SPN",
    "纽瓦克": "EWR", "拉瓜迪亚": "LGA", "波士顿": "BOS", "boston": "BOS",
    "华盛顿": "IAD", "washington": "IAD", "芝加哥": "ORD", "chicago": "ORD",
    "亚特兰大": "ATL", "迈阿密": "MIA", "miami": "MIA", "奥兰多": "MCO", "达拉斯": "DFW", "休斯敦": "IAH",
    "丹佛": "DEN", "凤凰城": "PHX", "拉斯维加斯": "LAS", "圣迭戈": "SAN", "波特兰": "PDX", "安克雷奇": "ANC",
    "多伦多": "YYZ", "toronto": "YYZ", "蒙特利尔": "YUL", "卡尔加里": "YYC",
    "墨西哥城": "MEX", "坎昆": "CUN", "利马": "LIM", "圣保罗": "GRU", "里约": "GIG", "布宜诺斯艾利斯": "EZE",
}

_MEM_GEO_CACHE: dict[str, tuple[float, dict | None]] = {}
_NOISE_RE = re.compile(
    r"(?:入住|退房|确认号|订单号|航班|高铁|动车|新干线|列车|机场|国际机场|火车站|车站|"
    r"check-in|check-out|booking|flight|hotel|station|terminal\s*t?\d+|t[1-4]|#[a-z0-9-]+|"
    r"\b[gdztk]\d{1,5}\b|\b[a-z]{2}\d{2,4}\b|\d{1,2}:\d{2}|day\s*\d+|第\s*\d+\s*天)",
    re.IGNORECASE,
)


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def clean_place_query(raw: str) -> str:
    cleaned = _NOISE_RE.sub(" ", raw or "")
    cleaned = re.sub(r"[()（）\[\]【】·|/,:：;；—–\-]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:64]


def _db_geo_get(query_key: str, *, since: int = 0) -> dict | None:
    try:
        with db_mod.get_db() as conn:
            row = conn.execute(
                "SELECT lat, lon, name_zh, name_en, address, tz, source FROM geo_cache WHERE query_key=? AND updated_at>=?",
                (query_key, since),
            ).fetchone()
        if not row:
            return None
        return {
            "lat": float(row["lat"]),
            "lon": float(row["lon"]),
            "name_zh": row["name_zh"],
            "name_en": row["name_en"],
            "address": row["address"],
            "tz": row["tz"],
            "source": row["source"],
        }
    except Exception:
        return None


def _db_geo_put(query_key: str, data: dict) -> None:
    try:
        with db_mod.get_db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO geo_cache (query_key, lat, lon, name_zh, name_en, address, tz, source, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    query_key,
                    float(data["lat"]),
                    float(data["lon"]),
                    str(data.get("name_zh") or "")[:120],
                    str(data.get("name_en") or "")[:120],
                    str(data.get("address") or "")[:200],
                    str(data.get("tz") or "")[:64],
                    str(data.get("source") or "open-meteo")[:32],
                    int(time.time()),
                ),
            )
    except Exception:
        pass


def _venue_key(text):
    return re.sub(r"[^\w]", "", unicodedata.normalize("NFKC", text).casefold())


def geocode_place(
    query: str,
    *,
    hint_lat: float | None = None,
    hint_lon: float | None = None,
    allow_network: bool | None = None,
    exact_venue: bool = False,
) -> dict | None:
    """Resolve an arbitrary city, station, or place name to coordinates with SQLite caching."""
    cleaned = query.strip()[:160] if exact_venue else clean_place_query(query)
    if len(cleaned) < 2:
        return None
    hint_key = f"@{round(hint_lat, 1)},{round(hint_lon, 1)}" if hint_lat is not None and hint_lon is not None else ""
    cache_key = f"venue-v2:{cleaned.casefold()}" if exact_venue else f"{cleaned.lower()}{hint_key}"

    now = time.time()
    mem = _MEM_GEO_CACHE.get(cache_key)
    if mem is not None:
        ts, val = mem
        if (val is not None and (not exact_venue or now - ts < 30 * 86400)) or (val is None and now - ts < 600):
            return val

    db_hit = _db_geo_get(cache_key, since=int(now) - 30 * 86400 if exact_venue else 0)
    if db_hit is not None:
        _MEM_GEO_CACHE[cache_key] = (now, db_hit)
        return db_hit

    if allow_network is None:
        allow_network = not bool(os.environ.get("PYTEST_CURRENT_TEST"))
    if not allow_network:
        return None

    url = (
        "https://geocoding-api.open-meteo.com/v1/search"
        f"?name={urllib.parse.quote(cleaned)}&count=5&language=zh&format=json"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "OrbitGeoResolver/0.6"})
    try:
        with urllib.request.urlopen(req, timeout=1.8) as resp:
            payload = json.loads(resp.read(65536).decode("utf-8"))
        results = payload.get("results") or []
        if exact_venue:
            # A locality returned for a hotel, street or landmark cannot establish the venue's position.
            results = [r for r in results if _venue_key(str(r.get("name") or "")) == _venue_key(cleaned)
                       and r.get("feature_code") and not str(r["feature_code"]).startswith(("PPL", "ADM", "PCL"))]
            if len({(r.get("latitude"), r.get("longitude")) for r in results}) != 1:
                results = []
        if not results:
            _MEM_GEO_CACHE[cache_key] = (now, None)
            return None
        chosen = results[0]
        if hint_lat is not None and hint_lon is not None and len(results) > 1:
            ranked = sorted(
                results,
                key=lambda r: _haversine_km(hint_lat, hint_lon, float(r["latitude"]), float(r["longitude"])),
            )
            best_dist = _haversine_km(hint_lat, hint_lon, float(ranked[0]["latitude"]), float(ranked[0]["longitude"]))
            if best_dist <= 600.0:
                chosen = ranked[0]
        name = str(chosen.get("name") or cleaned)
        admin = str(chosen.get("admin1") or "")
        country = str(chosen.get("country") or "")
        addr = " · ".join(p for p in (country, admin, name) if p)
        hit = {
            "lat": round(float(chosen["latitude"]), 5),
            "lon": round(float(chosen["longitude"]), 5),
            "name_zh": name,
            "name_en": name,
            "address": addr or name,
            "tz": str(chosen.get("timezone") or ""),
            "source": "open-meteo",
        }
        _MEM_GEO_CACHE[cache_key] = (now, hit)
        _db_geo_put(cache_key, hit)
        return hit
    except Exception:
        _MEM_GEO_CACHE[cache_key] = (now, None)
        return None
