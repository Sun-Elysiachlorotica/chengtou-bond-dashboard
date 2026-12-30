"""从上海证券交易所债券信息平台抓取浙江城投/类城投债券，输出为应用使用的 CSV。

数据范围：
- 上交所公开发行公司债券（含企业债券）
- 上交所非公开发行公司债券（含企业债券）
- 发行人名称关键词初筛，仅作研究起点，需人工复核城投名单
- 不包含银行间中期票据、短期融资券、PPN，也不包含深交所债券

用法：
    python scripts/fetch_sse_zhejiang.py
"""

from __future__ import annotations

import re
import time
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import requests

if __package__:
    from .storage import APP_HOME, write_csv
else:
    from storage import APP_HOME, write_csv

BASE_DIR = APP_HOME
OUTPUT_PATH = BASE_DIR / "data" / "bonds_zhejiang_sse.csv"

API_URL = "https://query.sse.com.cn/sseQuery/commonSoaQuery.do"
HEADERS = {
    "Referer": "https://bond.sse.com.cn/disclosure/info/fgkfxzq/",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
}
BOND_TYPES = ["公司债券,企业债券,新企业债券", "非公开发行公司债券"]
PAGE_SIZE = 2000
AS_OF = date.today()
MIN_MATURITY = pd.Timestamp("2016-01-01")

STRONG_KEYWORDS = [
    "城投", "城市建设", "城市发展", "城市投资", "城市开发", "城市运营", "城市产业", "城市更新",
    "城市服务", "城市资源", "城市资产", "智慧城市", "数字城市",
    "国有资产", "国有资本", "国有", "国资", "国控", "国投", "公共资产", "资产经营", "资本运营",
    "交通投资", "交通建设", "交通发展", "交通控股", "轨道交通", "交投",
    "水务", "水利", "水资源", "环境投资", "环保投资", "公用事业", "基础设施",
    "产业投资", "产业发展", "产业开发", "产投", "建投",
    "新区", "开发区", "高新区", "经开区", "工业园区", "园区", "科技城", "新城", "临港",
    "开发投资", "建设投资", "投资发展", "投资控股", "建设发展", "发展投资", "投资建设",
    "开发集团", "发展集团", "建设开发",
    "保障房", "保障性住房", "安居", "棚户区",
    "文旅", "文化旅游", "文化城", "旅游发展", "旅游投资",
    "港口", "机场", "海洋投资", "农业发展", "乡村振兴", "城乡",
    "城建", "市政", "园林", "供热", "燃气", "公交", "停车",
]
NEGATIVE_KEYWORDS = [
    "钢铁", "吉利", "小商品城", "商贸", "贸易", "金融", "融资租赁", "银行", "证券", "保险",
    "基金", "资产管理", "科创", "创新投资", "创业投资", "实业投资", "能源", "电力", "新能源",
    "电子", "医药", "汽车", "化工", "建材", "纺织", "服装", "食品", "酒业", "地产", "置业",
    "房地产", "商业", "市场", "物流", "港股份", "海运", "远洋", "运输", "建工", "建筑", "工程",
    "装饰", "安装", "幕墙", "钢构", "设备", "制造", "机械",
]
NON_ZHEJIANG_MARKERS = [
    "北京", "天津", "上海", "重庆", "河北", "山西", "内蒙古", "辽宁", "吉林", "黑龙江", "江苏",
    "安徽", "福建", "江西", "山东", "河南", "湖北", "湖南", "广东", "广西", "海南", "四川",
    "贵州", "云南", "西藏", "陕西", "甘肃", "青海", "宁夏", "新疆", "香港", "澳门", "台湾",
    "南京", "苏州", "无锡", "常州", "镇江", "扬州", "泰州", "南通", "盐城", "淮安", "连云港",
    "宿迁", "徐州", "常熟", "靖江", "张家港", "昆山", "太仓", "江阴", "宜兴", "溧阳", "如皋",
    "启东", "海安", "海门", "泰兴", "兴化", "东台", "高邮", "仪征", "丹阳", "句容", "扬中",
    "合肥", "芜湖", "马鞍山", "安庆", "蚌埠", "淮南", "淮北", "铜陵", "黄山",
    "滁州", "阜阳", "宿州", "六安", "亳州", "池州", "宣城", "厦门", "福州", "泉州", "漳州",
    "莆田", "三明", "南平", "龙岩", "宁德", "郑州", "洛阳", "开封", "新乡", "焦作", "安阳",
    "南阳", "许昌", "平顶山", "信阳", "周口", "商丘", "驻马店", "三门峡", "孝感", "武汉",
    "宜昌", "襄阳", "荆州", "黄石", "十堰", "荆门", "鄂州", "黄冈", "咸宁", "随州", "长沙",
    "株洲", "湘潭", "衡阳", "岳阳", "常德", "益阳", "郴州", "永州", "怀化", "娄底", "邵阳",
    "张家界", "南宁", "柳州", "桂林", "梧州", "北海", "防城港", "钦州", "贵港", "玉林",
    "百色", "贺州", "河池", "来宾", "崇左", "海口", "三亚", "成都", "绵阳", "德阳", "自贡",
    "泸州", "内江", "乐山", "南充", "宜宾", "广安", "达州", "眉山", "雅安", "巴中", "资阳",
    "贵阳", "遵义", "昆明", "曲靖", "玉溪", "保山", "昭通", "丽江", "普洱", "临沧", "拉萨",
    "西安", "宝鸡", "咸阳", "渭南", "延安", "汉中", "榆林", "安康", "商洛", "兰州", "嘉峪关",
    "金昌", "白银", "天水", "武威", "张掖", "平凉", "酒泉", "庆阳", "定西", "陇南", "西宁",
    "银川", "石嘴山", "吴忠", "固原", "中卫", "乌鲁木齐", "克拉玛依", "呼和浩特", "包头",
    "乌海", "赤峰", "通辽", "鄂尔多斯", "呼伦贝尔", "巴彦淖尔", "乌兰察布", "沈阳", "大连",
    "鞍山", "抚顺", "本溪", "丹东", "锦州", "营口", "阜新", "辽阳", "盘锦", "铁岭", "朝阳",
    "葫芦岛", "长春", "吉林", "四平", "辽源", "通化", "白山", "松原", "白城", "哈尔滨",
    "齐齐哈尔", "鸡西", "鹤岗", "双鸭山", "大庆", "伊春", "佳木斯", "七台河", "牡丹江",
    "黑河", "绥化",
]
CITY_NAMES = ["杭州", "宁波", "温州", "绍兴", "嘉兴", "湖州", "金华", "衢州", "舟山", "台州", "丽水"]
SHORT_COUNTIES = {
    "上城": ("杭州市", "上城区"), "拱墅": ("杭州市", "拱墅区"), "西湖": ("杭州市", "西湖区"),
    "滨江": ("杭州市", "滨江区"), "萧山": ("杭州市", "萧山区"), "余杭": ("杭州市", "余杭区"),
    "临平": ("杭州市", "临平区"), "钱塘": ("杭州市", "钱塘区"), "富阳": ("杭州市", "富阳区"),
    "临安": ("杭州市", "临安区"), "桐庐": ("杭州市", "桐庐县"), "淳安": ("杭州市", "淳安县"),
    "建德": ("杭州市", "建德市"),
    "海曙": ("宁波市", "海曙区"), "江北": ("宁波市", "江北区"), "北仑": ("宁波市", "北仑区"),
    "镇海": ("宁波市", "镇海区"), "鄞州": ("宁波市", "鄞州区"), "奉化": ("宁波市", "奉化区"),
    "余姚": ("宁波市", "余姚市"), "慈溪": ("宁波市", "慈溪市"), "象山": ("宁波市", "象山县"),
    "宁海": ("宁波市", "宁海县"),
    "鹿城": ("温州市", "鹿城区"), "龙湾": ("温州市", "龙湾区"), "瓯海": ("温州市", "瓯海区"),
    "洞头": ("温州市", "洞头区"), "瑞安": ("温州市", "瑞安市"), "乐清": ("温州市", "乐清市"),
    "龙港": ("温州市", "龙港市"), "永嘉": ("温州市", "永嘉县"), "平阳": ("温州市", "平阳县"),
    "苍南": ("温州市", "苍南县"), "文成": ("温州市", "文成县"), "泰顺": ("温州市", "泰顺县"),
    "越城": ("绍兴市", "越城区"), "柯桥": ("绍兴市", "柯桥区"), "上虞": ("绍兴市", "上虞区"),
    "诸暨": ("绍兴市", "诸暨市"), "嵊州": ("绍兴市", "嵊州市"), "新昌": ("绍兴市", "新昌县"),
    "南湖": ("嘉兴市", "南湖区"), "秀洲": ("嘉兴市", "秀洲区"), "海宁": ("嘉兴市", "海宁市"),
    "平湖": ("嘉兴市", "平湖市"), "桐乡": ("嘉兴市", "桐乡市"), "嘉善": ("嘉兴市", "嘉善县"),
    "海盐": ("嘉兴市", "海盐县"),
    "吴兴": ("湖州市", "吴兴区"), "南浔": ("湖州市", "南浔区"), "德清": ("湖州市", "德清县"),
    "长兴": ("湖州市", "长兴县"), "安吉": ("湖州市", "安吉县"),
    "婺城": ("金华市", "婺城区"), "金东": ("金华市", "金东区"), "兰溪": ("金华市", "兰溪市"),
    "义乌": ("金华市", "义乌市"), "东阳": ("金华市", "东阳市"), "永康": ("金华市", "永康市"),
    "武义": ("金华市", "武义县"), "浦江": ("金华市", "浦江县"), "磐安": ("金华市", "磐安县"),
    "柯城": ("衢州市", "柯城区"), "衢江": ("衢州市", "衢江区"), "龙游": ("衢州市", "龙游县"),
    "江山": ("衢州市", "江山市"), "常山": ("衢州市", "常山县"), "开化": ("衢州市", "开化县"),
    "定海": ("舟山市", "定海区"), "普陀": ("舟山市", "普陀区"), "岱山": ("舟山市", "岱山县"),
    "嵊泗": ("舟山市", "嵊泗县"),
    "椒江": ("台州市", "椒江区"), "黄岩": ("台州市", "黄岩区"), "路桥": ("台州市", "路桥区"),
    "临海": ("台州市", "临海市"), "温岭": ("台州市", "温岭市"), "玉环": ("台州市", "玉环市"),
    "三门": ("台州市", "三门县"), "天台": ("台州市", "天台县"), "仙居": ("台州市", "仙居县"),
    "莲都": ("丽水市", "莲都区"), "龙泉": ("丽水市", "龙泉市"), "青田": ("丽水市", "青田县"),
    "缙云": ("丽水市", "缙云县"), "遂昌": ("丽水市", "遂昌县"), "松阳": ("丽水市", "松阳县"),
    "云和": ("丽水市", "云和县"), "庆元": ("丽水市", "庆元县"), "景宁": ("丽水市", "景宁畲族自治县"),
}


def fetch_page(session: requests.Session, bond_type: str, page_no: int) -> dict:
    params = {
        "jsonCallBack": "",
        "isPagination": "true",
        "sqlId": "CP_ZQ_ZQLB",
        "pageHelp.pageSize": str(PAGE_SIZE),
        "pageHelp.pageNo": str(page_no),
        "BOND_TYPE": bond_type,
        "BOND_CODE": "",
        "_": str(int(time.time() * 1000)),
    }
    last_error = None
    for _ in range(3):
        try:
            response = session.get(API_URL, params=params, headers=HEADERS, timeout=60)
            response.raise_for_status()
            return response.json()["pageHelp"]
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            time.sleep(1)
    raise RuntimeError(f"请求失败：{bond_type} 第 {page_no} 页：{last_error}")


def fetch_all(bond_type: str) -> list[dict]:
    session = requests.Session()
    first = fetch_page(session, bond_type, 1)
    page_count = int(first["pageCount"])
    rows = list(first.get("data", []))
    print(f"{bond_type}: 共 {first['total']} 条，{page_count} 页")
    for page_no in range(2, page_count + 1):
        page = fetch_page(session, bond_type, page_no)
        rows.extend(page.get("data", []))
        print(f"  已抓取 {page_no}/{page_count} 页")
        time.sleep(0.2)
    for row in rows:
        row["_QUERY_TYPE"] = bond_type
    return rows


def has_zhejiang_marker(name: str) -> bool:
    if "浙江" in name:
        return True
    if any(city in name for city in CITY_NAMES):
        return True
    return any(short in name for short in SHORT_COUNTIES)


def is_platform_issuer(name: str) -> bool:
    if any(keyword in name for keyword in NON_ZHEJIANG_MARKERS):
        return False
    if any(keyword in name for keyword in NEGATIVE_KEYWORDS):
        return False
    if not has_zhejiang_marker(name):
        return False
    return any(keyword in name for keyword in STRONG_KEYWORDS)


def parse_date(value) -> pd.Timestamp | None:
    if value is None or str(value).strip() in {"", "无", "nan", "None"}:
        return None
    text = str(value).strip()
    for fmt in ("%Y%m%d", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return pd.Timestamp(datetime.strptime(text, fmt))
        except ValueError:
            continue
    return None


def parse_float(value) -> float:
    if value is None:
        return 0.0
    text = str(value).replace(",", "").replace("%", "").strip()
    if text in {"", "无", "nan", "None", "--"}:
        return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


def clean_underwriters(value: str) -> str:
    parts = [part.strip() for part in re.split(r"[,，、;；/]", value or "") if part.strip()]
    cleaned = []
    for part in parts:
        part = part.replace("股份有限公司", "").replace("有限责任公司", "").replace("有限公司", "")
        if part:
            cleaned.append(part)
    return "、".join(cleaned)


SPECIAL_ZONES = [
    ("南太湖", "湖州市", "南太湖新区", "园区"),
    ("杭海", "嘉兴市", "海宁市", "区县级"),
    ("洋山", "舟山市", "嵊泗县", "区县级"),
    ("镜湖", "绍兴市", "镜湖新区", "园区"),
    ("莫干山", "湖州市", "莫干山高新区", "园区"),
]


def infer_location(name: str) -> tuple[str, str, str]:
    city = ""
    city_matches = [(name.find(city_name), city_name) for city_name in CITY_NAMES if city_name in name]
    if city_matches:
        _, city_name = min(city_matches)
        city = city_name + "市"

    if not city:
        for key, zone_city, zone_district, zone_level in SPECIAL_ZONES:
            if key in name:
                return zone_city, zone_district, zone_level

    county = ""
    county_matches = []
    for short_name, (county_city, full_name) in SHORT_COUNTIES.items():
        index = name.find(short_name)
        if index >= 0:
            county_matches.append((index, short_name, county_city, full_name))
    if county_matches:
        if city:
            matching = [item for item in county_matches if item[2] == city]
            if matching:
                county_matches = matching
        county_matches.sort()
        _, _, county_city, county = county_matches[0]
        if not city or county_city == city:
            city = county_city

    if county:
        level = "园区" if any(key in county for key in ["开发区", "园区", "新区", "科技城", "新城"]) else "区县级"
        return city, county, level

    if city:
        if "南太湖" in name and city == "湖州市":
            return city, "南太湖新区", "园区"
        if "杭海" in name and city == "嘉兴市":
            return city, "海宁市", "区县级"
        if "洋山" in name and city == "舟山市":
            return city, "嵊泗县", "区县级"
        if "杭州湾" in name and city == "宁波市":
            return city, "杭州湾新区", "园区"
        if "镜湖" in name and city == "绍兴市":
            return city, "镜湖新区", "园区"
        if "滨海" in name and city == "嘉兴市":
            return city, "滨海新区", "园区"
        if "莫干山" in name and city == "湖州市":
            return city, "莫干山高新区", "园区"
        for key, label in [
            ("经济技术开发区", "经济技术开发区"),
            ("高新技术产业开发区", "高新区"),
            ("高新区", "高新区"),
            ("经济开发区", "经济开发区"),
            ("工业园区", "工业园区"),
            ("科技城", "科技城"),
            ("新城", "新城"),
        ]:
            if key in name:
                return city, label, "园区"
        return city, "市本级", "地级市"

    if "浙江省" in name:
        return "浙江省本级", "省本级", "省级"
    return "未分类", "未分类", "未分类"


def to_app_row(row: dict, as_of: date) -> dict:
    name = str(row.get("ISSUE_OWNER") or "").strip()
    bond_full = str(row.get("BOND_FULL") or "").strip()
    bond_code = str(row.get("BOND_CODE") or "").strip()
    city, district, level = infer_location(name)

    issue_amount = parse_float(row.get("ISSUE_VALUE_HM"))
    if issue_amount <= 0:
        issue_amount = parse_float(row.get("ISSUE_VALUE")) / 100_000_000

    face_rate = parse_float(row.get("FACE_RATE"))
    issue_date = parse_date(row.get("ONLINE_START_DATE"))
    value_date = parse_date(row.get("START_DATE")) or issue_date
    maturity_date = parse_date(row.get("END_DATE"))
    credit_level = str(row.get("CREDIT_LEVEL") or "").strip()
    if credit_level in {"无", "nan", "None", "--"}:
        credit_level = ""
    amount_display = round(issue_amount, 4) if issue_amount > 0 else ""

    if "项目收益" in bond_full:
        bond_type = "项目收益债"
    elif "企业债" in bond_full:
        bond_type = "企业债"
    else:
        bond_type = "公司债"
    issue_method = "私募" if "非公开" in bond_full or "非公开发行" in str(row.get("_QUERY_TYPE") or "") else "公募"
    status = "已到期" if maturity_date is not None and maturity_date.date() <= as_of else "存续"

    return {
        "债券代码": bond_code,
        "债券简称": str(row.get("BOND_ABBR") or bond_code).strip(),
        "发行人": name,
        "统一社会信用代码": "",
        "所属集团": name,
        "城市": city,
        "区县": district,
        "行政层级": level,
        "是否城投": "是",
        "名单来源": "上交所发行人名称关键词初筛（需复核）",
        "债券类型": bond_type,
        "发行方式": issue_method,
        "是否PPN": "否",
        "币种": "人民币",
        "发行规模(亿元)": amount_display,
        "当前余额(亿元)": amount_display,
        "票面利率(%)": round(face_rate, 4) if face_rate > 0 else "",
        "发行日": issue_date.strftime("%Y-%m-%d") if issue_date is not None else "",
        "起息日": value_date.strftime("%Y-%m-%d") if value_date is not None else "",
        "到期日": maturity_date.strftime("%Y-%m-%d") if maturity_date is not None else "",
        "回售日": "",
        "实际兑付日": "",
        "主承销商": clean_underwriters(str(row.get("MAIN_DEALER") or "")),
        "联席承销商": "",
        "担保人": "",
        "主体评级": "",
        "债项评级": credit_level,
        "募集用途": "",
        "状态": status,
        "数据来源": "上海证券交易所债券信息平台；部分私募债未披露发行规模（金额留空）；评级为债项评级，主体评级未采集",
        "数据截止日": as_of.strftime("%Y-%m-%d"),
    }


def main() -> None:
    records = []
    for bond_type in BOND_TYPES:
        records.extend(fetch_all(bond_type))

    seen = set()
    rows = []
    for record in records:
        bond_code = str(record.get("BOND_CODE") or "").strip()
        if not bond_code or bond_code in seen:
            continue
        name = str(record.get("ISSUE_OWNER") or "").strip()
        if not is_platform_issuer(name):
            continue
        maturity_date = parse_date(record.get("END_DATE"))
        if maturity_date is None or maturity_date < MIN_MATURITY:
            continue
        seen.add(bond_code)
        rows.append(to_app_row(record, AS_OF))

    output = pd.DataFrame(rows)
    if output.empty:
        raise SystemExit("没有筛选到符合条件的债券，请检查接口或筛选条件。")
    output = output.sort_values(["城市", "发行人", "起息日", "到期日"]).reset_index(drop=True)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    write_csv(output, OUTPUT_PATH)

    outstanding = (output["状态"] == "存续").sum()
    print(f"已写入 {OUTPUT_PATH}")
    print(f"债券 {len(output)} 只，发行人 {output['发行人'].nunique()} 家，存续 {outstanding} 只")
    print("城市分布：")
    print(output["城市"].value_counts().to_string())


if __name__ == "__main__":
    main()
