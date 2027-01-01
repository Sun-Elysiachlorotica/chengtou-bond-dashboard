"""抓取上交所 + 深交所公开披露的公司债券 / 企业债券，按发行人名称识别城投，输出全国数据。

数据范围：
- 上交所：公开发行公司债券（含企业债券）、非公开发行公司债券，保留未匹配主体
- 深交所：公司债券（含企业债券）产品信息、非公开发行公司债券产品信息
- 不含银行间中票、短融、超短融、PPN，也不含美元债等境外品种
- 城投名单按发行人名称关键词 + 行政区划初筛，仅作研究起点，需人工复核

用法：
    python scripts/fetch_exchange_bonds.py
"""

from __future__ import annotations

import argparse
from functools import lru_cache
import json
import re
import time
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import requests

if __package__:
    from .storage import APP_HOME, write_csv, retain_history
else:
    from storage import APP_HOME, write_csv, retain_history

BASE_DIR = APP_HOME
OUTPUT_PATH = BASE_DIR / "data" / "bonds_exchange_all.csv"
GEO_PATH = Path(__file__).resolve().parent / "pca-code.json"

AS_OF = date.today()
MIN_MATURITY = pd.Timestamp("2016-01-01")

SSE_URL = "https://query.sse.com.cn/sseQuery/commonSoaQuery.do"
SSE_HEADERS = {
    "Referer": "https://bond.sse.com.cn/disclosure/info/fgkfxzq/",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
}
SSE_BOND_TYPES = ["公司债券,企业债券,新企业债券", "非公开发行公司债券"]
SSE_PAGE_SIZE = 2000

SZSE_HOSTS = ("www.szse.cn", "bond.szse.cn")
SZSE_CATALOGS = [("1907_gsz", "公募"), ("1900_ints", "私募")]

STRONG_KEYWORDS = [
    "城投", "城市建设", "城市发展", "城市投资", "城市开发", "城市运营", "城市产业", "城市更新",
    "城市服务", "城市资源", "城市资产", "智慧城市", "数字城市",
    "国有资产", "国有资本", "国资", "国控", "国投", "公共资产", "资产经营", "资本运营",
    "交通投资", "交通建设", "交通发展", "交通控股", "轨道交通", "交投", "铁投",
    "高速", "公路", "桥梁", "港务", "港口", "机场",
    "水务", "水利", "水资源", "供水", "排水", "污水处理", "环境投资", "环保投资",
    "公用事业", "基础设施", "燃气", "供热", "热力", "公交", "停车", "市政", "园林",
    "产业投资", "产业发展", "产业开发", "产投", "建投", "城发", "城建",
    "新区", "开发区", "高新区", "经开区", "工业园区", "园区", "科技城", "新城", "临港",
    "开发投资", "建设投资", "投资发展", "投资控股", "建设发展", "发展投资", "投资建设",
    "开发集团", "发展集团", "建设开发", "建设集团", "投资集团", "控股集团",
    "保障房", "保障性住房", "安居", "棚户区",
    "文旅", "文化旅游", "旅游发展", "旅游投资", "农业发展", "乡村振兴", "城乡",
]
NEGATIVE_KEYWORDS = [
    "钢铁", "吉利", "小商品城", "商贸", "贸易", "金融", "融资租赁", "银行", "证券", "保险",
    "基金", "科创", "创新投资", "创业投资", "实业投资", "新能源",
    "电子", "医药", "汽车", "化工", "建材", "纺织", "服装", "食品", "酒业", "地产", "置业",
    "房地产", "商业", "物流", "港股份", "海运", "远洋", "运输", "建工", "建筑", "工程",
    "装饰", "安装", "幕墙", "钢构", "设备", "制造", "机械", "矿业", "有色", "铝业", "煤业",
]
CENTRAL_SOE_MARKERS = [
    "中交", "中铁", "中建", "中冶", "中电建", "中能建", "国家电投", "华能", "大唐", "华电",
    "三峡", "中石油", "中石化", "中海油", "中化", "中粮", "招商局", "华润", "保利", "中信",
    "中船", "中航", "航天", "中核", "中广核", "国家电网", "南方电网", "国网", "中煤", "五矿",
]
ZONE_KEYWORDS = ["经济技术开发区", "经济开发区", "高新技术产业开发区", "高新区", "开发区", "新区",
                 "工业园区", "产业园", "科技城", "新城", "保税区", "商务区", "临港"]

PROVINCE_SUFFIXES = [
    ("维吾尔自治区", ""), ("壮族自治区", ""), ("回族自治区", ""), ("自治区", ""),
    ("特别行政区", ""), ("省", ""), ("市", ""),
]
CITY_SUFFIXES = [
    ("哈萨克自治州", ""), ("蒙古自治州", ""), ("藏族自治州", ""), ("彝族自治州", ""),
    ("苗族自治州", ""), ("傣族自治州", ""), ("白族自治州", ""), ("景颇族自治州", ""),
    ("傈僳族自治州", ""), ("朝鲜族自治州", ""), ("土家族自治州", ""), ("布依族自治州", ""),
    ("自治州", ""), ("地区", ""), ("盟", ""), ("市", ""),
]
DISTRICT_SUFFIXES = [
    ("自治县", ""), ("自治旗", ""), ("林区", ""), ("特区", ""), ("新区", ""), ("区", ""),
    ("县", ""), ("市", ""), ("旗", ""),
]


def strip_suffix(name: str, table: list[tuple[str, str]]) -> str:
    for suffix, _ in table:
        if name.endswith(suffix) and len(name) > len(suffix):
            return name[: -len(suffix)]
    return name


class GeoIndex:
    def __init__(self, path: Path) -> None:
        data = json.loads(path.read_text(encoding="utf-8"))
        self.province_short: dict[str, str] = {}
        self.city_full: dict[str, list[tuple[str, str]]] = {}
        self.district_full: dict[str, list[tuple[str, str, str]]] = {}
        city_short_hits: dict[str, set[tuple[str, str]]] = {}
        district_short_hits: dict[str, set[tuple[str, str, str]]] = {}

        for prov in data:
            p_full = prov["name"]
            p_short = strip_suffix(p_full, PROVINCE_SUFFIXES)
            self.province_short[p_short] = p_full

            for city in prov["children"]:
                c_full = city["name"]
                districts = city.get("children") or []

                if c_full == "市辖区":
                    # 直辖市：市级即省，区县在其下
                    self.city_full.setdefault(p_full, []).append((p_full, p_full))
                    city_short_hits.setdefault(p_short, set()).add((p_full, p_full))
                    for dist in districts:
                        d_full = dist["name"]
                        self.district_full.setdefault(d_full, []).append((p_full, p_full, d_full))
                        d_short = strip_suffix(d_full, DISTRICT_SUFFIXES)
                        if len(d_short) >= 2 and d_short != d_full:
                            district_short_hits.setdefault(d_short, set()).add((p_full, p_full, d_full))
                    continue

                if "直辖县级行政区划" in c_full:
                    # 省直辖县级单位，直接提升为地级单位
                    for dist in districts:
                        d_full = dist["name"]
                        d_short = strip_suffix(d_full, CITY_SUFFIXES)
                        self.city_full.setdefault(d_full, []).append((p_full, d_full))
                        city_short_hits.setdefault(d_short, set()).add((p_full, d_full))
                    continue

                c_short = strip_suffix(c_full, CITY_SUFFIXES)
                self.city_full.setdefault(c_full, []).append((p_full, c_full))
                if c_short != c_full:
                    city_short_hits.setdefault(c_short, set()).add((p_full, c_full))

                for dist in districts:
                    d_full = dist["name"]
                    if d_full in {"市辖区"}:
                        continue
                    self.district_full.setdefault(d_full, []).append((p_full, c_full, d_full))
                    d_short = strip_suffix(d_full, DISTRICT_SUFFIXES)
                    if len(d_short) >= 2 and d_short != d_full:
                        district_short_hits.setdefault(d_short, set()).add((p_full, c_full, d_full))

        self.city_short = {k: next(iter(v)) for k, v in city_short_hits.items() if len(v) == 1}
        self.district_short = {k: next(iter(v)) for k, v in district_short_hits.items() if len(v) == 1}
        self.city_full_by_len = sorted(self.city_full, key=len, reverse=True)
        self.district_full_by_len = sorted(self.district_full, key=len, reverse=True)
        self.city_short_by_len = sorted(self.city_short, key=len, reverse=True)
        self.district_short_by_len = sorted(self.district_short, key=len, reverse=True)
        self.province_keys_by_len = sorted(
            list(self.province_short.items()), key=lambda kv: len(kv[0]), reverse=True
        )

    @staticmethod
    def _pick(candidates: list[tuple], name: str, province: str) -> tuple | None:
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]

        scored = []
        for item in candidates:
            score = 0
            if province and item[0] != province:
                continue
            if item[0] in name or strip_suffix(item[0], PROVINCE_SUFFIXES) in name:
                score += 2
            if len(item) > 1 and (item[1] in name or strip_suffix(item[1], CITY_SUFFIXES) in name):
                score += 2
            scored.append((score, item))
        if not scored:
            return candidates[0]
        scored.sort(key=lambda x: x[0], reverse=True)
        if len(scored) > 1 and scored[0][0] == scored[1][0]:
            return None
        return scored[0][1]

    @staticmethod
    def _extract_zone(name: str, city: str, province: str) -> str:
        for keyword in sorted(ZONE_KEYWORDS, key=len, reverse=True):
            index = name.find(keyword)
            if index < 0:
                continue
            prefix = name[max(0, index - 8):index]
            for token in [city, strip_suffix(city, CITY_SUFFIXES),
                          province, strip_suffix(province, PROVINCE_SUFFIXES)]:
                if not token:
                    continue
                if prefix.endswith(token):
                    prefix = prefix[: -len(token)]
                elif prefix.startswith(token):
                    prefix = prefix[len(token):]
            return f"{prefix}{keyword}"
        return ""

    @lru_cache(maxsize=60000)
    def resolve(self, name: str) -> tuple[str, str, str, str] | None:
        """返回 (省份, 城市, 区县, 行政层级)；无法识别返回 None。"""
        province = city = district = ""

        # 1) 地级市全称（如“盐城市”“吉林市”），可避免省名与市名混淆
        for key in self.city_full_by_len:
            if key in name:
                hit = self._pick(self.city_full[key], name, province)
                if hit:
                    province, city = hit
                break

        # 2) 区县全称（如“上虞区”“郁南县”）
        for key in self.district_full_by_len:
            if key in name:
                hit = self._pick(self.district_full[key], name, province)
                if hit:
                    province, city, district = hit
                break

        # 3) 省份全称 / 简称
        if not province:
            for key, full in self.province_keys_by_len:
                if key in name:
                    province = full
                    break

        # 4) 名称开头的区县简称优先于地级市简称（如“海盐杭州湾”“余杭城市发展”）
        if not district:
            matches = []
            for key, hit in self.district_short.items():
                if name.find(key) != 0:
                    continue
                if province and hit[0] != province:
                    continue
                matches.append((-len(key), hit))
            if matches:
                matches.sort()
                province, city, district = matches[0][1]

        # 5) 地级市简称，取名称中最靠左的一个
        if not city:
            matches = []
            for key, hit in self.city_short.items():
                index = name.find(key)
                if index >= 0 and (not province or hit[0] == province):
                    matches.append((index, -len(key), hit))
            if matches:
                matches.sort()
                province, city = matches[0][2]

        # 6) 区县简称：须与已识别省市一致；没有省市线索时只认名称开头
        if not district:
            matches = []
            for key, hit in self.district_short.items():
                index = name.find(key)
                if index < 0:
                    continue
                if province and hit[0] != province:
                    continue
                if city and hit[1] != city:
                    continue
                if not city and not province and index != 0:
                    continue
                matches.append((index, -len(key), hit))
            if matches:
                matches.sort()
                province, city, district = matches[0][2]

        if not province and not city:
            return None

        level = ""
        if not city:
            city = f"{province}本级"
            district = "省本级"
            level = "省级"
        elif not district:
            district = "市本级"
            level = "省级" if city == province else "地级市"

        if any(k in name for k in ZONE_KEYWORDS) and (level != "省级" or city == province):
            zone = self._extract_zone(name, city, province)
            if zone:
                district = zone
                level = "园区"
        elif not level:
            level = "园区" if any(k in district for k in ZONE_KEYWORDS) else "区县级"

        return province, city, district, level


def parse_date(value) -> pd.Timestamp | None:
    text = str(value or "").strip()
    if text in {"", "无", "nan", "None", "--"}:
        return None
    for fmt in ("%Y%m%d", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return pd.Timestamp(datetime.strptime(text, fmt))
        except ValueError:
            continue
    return None


def parse_float(value) -> float:
    text = str(value if value is not None else "").replace(",", "").replace("%", "").strip()
    if text in {"", "无", "nan", "None", "--"}:
        return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


def clean_underwriters(value: str) -> str:
    parts = [p.strip() for p in re.split(r"[,，、;；/]", value or "") if p.strip()]
    cleaned = []
    for part in parts:
        part = part.replace("股份有限公司", "").replace("有限责任公司", "").replace("有限公司", "")
        if part:
            cleaned.append(part)
    return "、".join(cleaned)


def extract_issuer(bond_full: str) -> str:
    text = re.split(r"(?:19|20)\d{2}年|面向|非公开|公开|发行", bond_full or "")[0]
    return text.strip()


def is_central_soe(name: str) -> bool:
    if name.startswith("中国") and "雄安" not in name:
        return True
    return any(marker in name for marker in CENTRAL_SOE_MARKERS)


def is_platform_issuer(name: str, geo: GeoIndex) -> tuple[bool, tuple[str, str, str, str] | None]:
    if not name or is_central_soe(name):
        return False, None
    if any(k in name for k in NEGATIVE_KEYWORDS):
        return False, None
    if not any(k in name for k in STRONG_KEYWORDS):
        return False, None
    location = geo.resolve(name)
    if location is None:
        return False, None
    return True, location


def locate_issuer(name, geo):
    # 保留全市场，旧版信号只做研究初筛，不作采集门槛。
    ok, location = is_platform_issuer(name, geo)
    return ok, location or geo.resolve(name) or ("", "", "", "")


def fetch_sse_page(session: requests.Session, bond_type: str, page_no: int) -> dict:
    params = {
        "jsonCallBack": "",
        "isPagination": "true",
        "sqlId": "CP_ZQ_ZQLB",
        "pageHelp.pageSize": str(SSE_PAGE_SIZE),
        "pageHelp.pageNo": str(page_no),
        "BOND_TYPE": bond_type,
        "BOND_CODE": "",
        "_": str(int(time.time() * 1000)),
    }
    last_error = None
    for _ in range(3):
        try:
            response = session.get(SSE_URL, params=params, headers=SSE_HEADERS, timeout=60)
            response.raise_for_status()
            return response.json()["pageHelp"]
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            time.sleep(1)
    raise RuntimeError(f"上交所请求失败 {bond_type} 第 {page_no} 页：{last_error}")


def fetch_sse_all() -> list[dict]:
    session = requests.Session()
    rows: list[dict] = []
    for bond_type in SSE_BOND_TYPES:
        first = fetch_sse_page(session, bond_type, 1)
        page_count = int(first["pageCount"])
        part = list(first.get("data", []))
        print(f"上交所 {bond_type}: {first['total']} 条，{page_count} 页")
        for page_no in range(2, page_count + 1):
            part.extend(fetch_sse_page(session, bond_type, page_no).get("data", []))
            time.sleep(0.2)
        print(f"  完成 {len(part)} 条")
        for row in part:
            row["_MARKET"] = "SSE"
            row["_METHOD"] = "私募" if "非公开" in bond_type else "公募"
        rows.extend(part)
    return rows


def szse_report(session, catalog_id, page_no=1):
    """Try both official report endpoints and reuse the working host for later pages."""
    params = {"SHOWTYPE": "JSON", "CATALOGID": catalog_id, "TABKEY": "tab1",
              "PAGENO": str(page_no), "PAGESIZE": "15"}
    start = getattr(session, "_szse_index", 0)
    for attempt in range(4):
        index = (start + attempt) % len(SZSE_HOSTS)
        base = "https://" + SZSE_HOSTS[index]
        try:
            response = session.get(
                base + "/api/report/ShowReport/data", params=params,
                headers={"Referer": base + "/", "User-Agent": SSE_HEADERS["User-Agent"]},
                timeout=(8, 90 if catalog_id == "gscpxq" else 30),
            )
            response.raise_for_status()
            report = response.json()[0]
            rows = report["data"]
            if not isinstance(rows, list) or not rows or "zqdm" not in rows[0]:
                raise ValueError("空页或字段缺失")
            if catalog_id == "gscpxq":
                if not any("资产支持证券" in str(r.get("cplx")) for r in rows):
                    raise ValueError("未找到企业 ABS")
            elif int(report["metadata"]["pagecount"]) < page_no:
                raise ValueError("页数异常")
            if page_no == 1 or attempt:
                print(f"深交所 {catalog_id} 第 {page_no} 页来源 {base}")
            session._szse_index = index
            return report
        except (requests.RequestException, ValueError, TypeError, IndexError, KeyError) as exc:
            print(f"{base} {catalog_id} 第 {page_no} 页失败: {exc}")
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)


def fetch_szse_catalog(session: requests.Session, catalog_id: str, page_count: int) -> list[dict]:
    rows = []
    for page_no in range(1, page_count + 1):
        rows.extend(szse_report(session, catalog_id, page_no)["data"])
        if page_no % 20 == 0:
            print(f"  深交所 {catalog_id}: {page_no}/{page_count} 页")
        time.sleep(0.1)
    return rows


def szse_workbook(session, catalog_id, count):
    import io
    import openpyxl

    fields = {"证券代码":"zqdm", "证券简称":"zqjc", "债券全称":"zqcc",
              "发行量(亿元)":"fxlyy", "票面利率（%）":"pmll",
              "起息日期":"qxrq", "到期日期":"dqrq"}
    for host in SZSE_HOSTS:
        try:
            response = session.get(
                f"https://{host}/api/report/ShowReport",
                params={"SHOWTYPE":"xlsx", "CATALOGID":catalog_id, "TABKEY":"tab1"},
                headers={"Referer":f"https://{host}/"}, timeout=(8,45))
            response.raise_for_status()
            book = openpyxl.load_workbook(io.BytesIO(response.content), read_only=True)
            try:
                book.active.reset_dimensions()  # SZSE exports may declare only A1
                values = book.active.values
                header = next(values)
                positions = {key:header.index(name) for name,key in fields.items()}
                rows = [{key:r[i] for key,i in positions.items()} for r in values]
            finally:
                book.close()
            if not rows or len(rows) != count or len({r["zqdm"] for r in rows}) != count:
                raise ValueError("整表记录数或代码不符")
            print(f"深交所 {catalog_id} 整表校验通过 {host} {len(rows)} 条")
            return rows
        except Exception as exc:
            print(f"深交所整表 {host} 不可用: {exc}")
    return None


def fetch_szse_all() -> list[dict]:
    session = requests.Session()
    rows: list[dict] = []
    for catalog_id, method in SZSE_CATALOGS:
        probe = szse_report(session, catalog_id)["metadata"]
        page_count = int(probe["pagecount"])
        print(f"深交所 {probe['name']}: {probe['recordcount']} 条，{page_count} 页")
        part = szse_workbook(session, catalog_id, int(probe["recordcount"]))
        if part is None:
            part = fetch_szse_catalog(session, catalog_id, page_count)
            if len(part) != int(probe["recordcount"]):
                raise ValueError("深交所分页记录数不符")
        print(f"  完成 {len(part)} 条")
        for row in part:
            row["_MARKET"] = "SZSE"
            row["_METHOD"] = method
            row["_CATALOG"] = probe["name"]
        rows.extend(part)
    return rows


def sse_to_app_row(record: dict, geo: GeoIndex) -> dict | None:
    code = str(record.get("BOND_CODE") or "").strip()
    name = str(record.get("ISSUE_OWNER") or "").strip()
    if name in {"", "-", "--", "---"}:
        name = extract_issuer(str(record.get("BOND_FULL") or ""))
    if not code or not name:
        return None

    ok, location = locate_issuer(name, geo)
    province, city, district, level = location

    bond_full = str(record.get("BOND_FULL") or "")
    maturity = parse_date(record.get("END_DATE"))
    if maturity is None or maturity < MIN_MATURITY:
        return None
    value_date = parse_date(record.get("START_DATE"))
    issue_date = parse_date(record.get("ONLINE_START_DATE"))

    amount = parse_float(record.get("ISSUE_VALUE_HM"))
    if amount <= 0:
        amount = parse_float(record.get("ISSUE_VALUE")) / 1e8
    coupon = parse_float(record.get("FACE_RATE"))
    credit_level = str(record.get("CREDIT_LEVEL") or "").strip()
    if credit_level in {"无", "nan", "None", "--"}:
        credit_level = ""

    if "项目收益" in bond_full:
        bond_type = "项目收益债"
    elif "企业债" in bond_full:
        bond_type = "企业债"
    else:
        bond_type = "公司债"
    method = record.get("_METHOD", "公募")

    return {
        "债券代码": code,
        "债券简称": str(record.get("BOND_ABBR") or code).strip(),
        "发行人": name,
        "统一社会信用代码": "",
        "所属集团": name,
        "省份": province,
        "城市": city,
        "区县": district,
        "行政层级": level,
        "是否城投": "是" if ok else "待核",
        "债券全称": bond_full,
        "名单来源": "交易所发行人名称关键词 + 行政区划初筛（需复核）",
        "债券类型": bond_type,
        "发行方式": method,
        "是否PPN": "否",
        "币种": "人民币",
        "发行规模(亿元)": round(amount, 4) if amount > 0 else "",
        "当前余额(亿元)": round(amount, 4) if amount > 0 else "",
        "票面利率(%)": round(coupon, 4) if coupon > 0 else "",
        "发行日": issue_date.strftime("%Y-%m-%d") if issue_date is not None else "",
        "起息日": value_date.strftime("%Y-%m-%d") if value_date is not None else "",
        "到期日": maturity.strftime("%Y-%m-%d"),
        "回售日": "",
        "实际兑付日": "",
        "主承销商": clean_underwriters(str(record.get("MAIN_DEALER") or "")),
        "联席承销商": "",
        "担保人": "",
        "主体评级": "",
        "债项评级": credit_level,
        "募集用途": "",
        "状态": "已到期" if maturity.date() <= AS_OF else "存续",
        "数据来源": "上海证券交易所债券信息平台；部分私募债未披露发行规模（金额留空）；评级为债项评级，主体评级未采集",
        "数据截止日": AS_OF.strftime("%Y-%m-%d"),
        "_method": method,
    }


def szse_to_app_row(record: dict, geo: GeoIndex) -> dict | None:
    code_match = re.search(r"(\d{5,6})", str(record.get("zqdm") or ""))
    if not code_match:
        return None
    code = code_match.group(1)
    bond_full = str(record.get("zqcc") or "").strip()
    name = str(record.get("fxrmc") or extract_issuer(bond_full)).strip()
    if not name:
        return None

    ok, location = locate_issuer(name, geo)
    province, city, district, level = location

    maturity = parse_date(record.get("dqrq"))
    if maturity is None or maturity < MIN_MATURITY:
        return None
    value_date = parse_date(record.get("qxrq"))

    amount = parse_float(record.get("fxlyy"))
    coupon = parse_float(record.get("pmll"))
    method = record.get("_METHOD", "公募")
    bond_type = "企业债" if "企业债" in bond_full else "公司债"

    return {
        "债券代码": code,
        "债券简称": str(record.get("zqjc") or code).strip(),
        "发行人": name,
        "统一社会信用代码": "",
        "所属集团": name,
        "省份": province,
        "城市": city,
        "区县": district,
        "行政层级": level,
        "是否城投": "是" if ok else "待核",
        "债券全称": bond_full,
        "名单来源": "交易所发行人名称关键词 + 行政区划初筛（需复核）",
        "债券类型": bond_type,
        "发行方式": method,
        "是否PPN": "否",
        "币种": "人民币",
        "发行规模(亿元)": round(amount, 4) if amount > 0 else "",
        "当前余额(亿元)": round(amount, 4) if amount > 0 else "",
        "票面利率(%)": round(coupon, 4) if coupon > 0 else "",
        "发行日": "",
        "起息日": value_date.strftime("%Y-%m-%d") if value_date is not None else "",
        "到期日": maturity.strftime("%Y-%m-%d"),
        "回售日": "",
        "实际兑付日": "",
        "主承销商": "",
        "联席承销商": "",
        "担保人": "",
        "主体评级": "",
        "债项评级": "",
        "募集用途": "",
        "状态": "已到期" if maturity.date() <= AS_OF else "存续",
        "数据来源": "深圳证券交易所固定收益信息平台；仅含当前挂牌债券，主承销商与评级未在列表披露",
        "数据截止日": AS_OF.strftime("%Y-%m-%d"),
        "_method": method,
    }


def main() -> None:
    global AS_OF
    parser = argparse.ArgumentParser()
    parser.add_argument("--asof", default=None, metavar="YYYY-MM-DD", help="数据截止日，默认今天")
    args = parser.parse_args()
    if args.asof:
        AS_OF = datetime.strptime(args.asof, "%Y-%m-%d").date()

    if not GEO_PATH.exists():
        raise SystemExit(f"缺少行政区划数据：{GEO_PATH}")
    geo = GeoIndex(GEO_PATH)

    rows: list[dict] = []
    for record in fetch_sse_all():
        row = sse_to_app_row(record, geo)
        if row:
            rows.append(row)
    for record in fetch_szse_all():
        row = szse_to_app_row(record, geo)
        if row:
            rows.append(row)

    # 截止日之后才发行的债券不计入该时点快照
    rows = [row for row in rows if not row["发行日"] or row["发行日"] <= AS_OF.isoformat()]

    output = pd.DataFrame(rows)
    if output.empty:
        raise SystemExit("没有筛选到符合条件的债券，请检查接口或筛选条件。")

    # 不按相同规模和日期直接删除异券，跨市场候选交由看板复核。
    output = output.drop_duplicates(["数据来源", "债券代码", "发行人", "起息日"]).drop(columns=["_method"])
    output = retain_history(output, OUTPUT_PATH, AS_OF)
    output = output.sort_values(["省份", "城市", "发行人", "起息日", "到期日"]).reset_index(drop=True)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    write_csv(output, OUTPUT_PATH)

    outstanding = (output["状态"] == "存续").sum()
    print(f"\n已写入 {OUTPUT_PATH}")
    print(f"债券 {len(output)} 只，发行人 {output['发行人'].nunique()} 家，存续 {outstanding} 只")
    print(f"深交所 {output['数据来源'].str.contains('深圳').sum()} 只")
    print("省份分布：")
    print(output["省份"].value_counts().to_string())


if __name__ == "__main__":
    main()
