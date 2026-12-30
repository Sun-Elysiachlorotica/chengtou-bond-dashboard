"""抓取上交所 + 深交所企业资产支持证券（企业 ABS），按发起人/原始权益人识别城投。

企业 ABS 按发起人标记研究候选，未匹配者仍保留。

数据源：
- 上交所：query.sse.com.cn commonSoaQuery.do，sqlId=CP_ZQ_ZQLB，
  BOND_TYPE=证券公司资产支持证券（即企业 ABS，BOND_FULL 均为"XX资产支持专项计划"）。
  ISSUE_OWNER=发起人/原始权益人，BOND_FULL=产品全称。
- 深交所：bond.szse.cn api/report/ShowReport/data，CATALOGID=gscpxq，
  一次性返回全量证券基本信息，筛 cplx=企业资产支持证券。
  fxrmc=发起人/原始权益人，zqcc=产品全称。

城投识别：
- 优先用发起人（ISSUE_OWNER / fxrmc）判定；
- 发起人为信托/SPV/资管/保理/租赁等非城投主体时，改用产品全称判定
  （产品全称常含城投主体名，如"青岛即墨城投供应链2期资产支持专项计划"）。
- 复用 fetch_exchange_bonds 的 GeoIndex / is_platform_issuer / 关键词表。

用法：
    python scripts/fetch_exchange_abs.py
    python scripts/fetch_exchange_abs.py --asof 2026-12-19
"""
from __future__ import annotations

import argparse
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
OUTPUT_PATH = BASE_DIR / "data" / "bonds_abs_exchange.csv"

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_exchange_bonds import (  # noqa: E402
    GeoIndex,
    GEO_PATH,
    MIN_MATURITY,
    clean_underwriters,
    is_platform_issuer,
    parse_date,
    parse_float,
)

AS_OF = date.today()

SSE_URL = "https://query.sse.com.cn/sseQuery/commonSoaQuery.do"
SSE_HEADERS = {
    "Referer": "https://bond.sse.com.cn/disclosure/info/fgkfxzq/",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
}
SSE_BOND_TYPE = "证券公司资产支持证券"
SSE_PAGE_SIZE = 2000

SZSE_URL = "https://bond.szse.cn/api/report/ShowReport/data"
SZSE_HEADERS = {
    "Referer": "https://bond.szse.cn/",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
}
SZSE_CATALOG = "gscpxq"

# 发起人为这些主体时视为 SPV/通道，改用产品全称判定城投
SPV_MARKERS = [
    "信托", "资管", "资产管理", "证券", "保理", "融资租赁", "租赁", "基金管理",
    "基金", "财富", "资本管理", "投资管理", "财务管理", "商业保理",
]


def clean_html(value) -> str:
    return re.sub(r"<[^>]+>", "", str(value or "")).replace("&nbsp;", " ").strip()


def is_spv(name: str) -> bool:
    return any(marker in name for marker in SPV_MARKERS)


def fetch_sse_page(session: requests.Session, page_no: int) -> dict:
    params = {
        "jsonCallBack": "",
        "isPagination": "true",
        "sqlId": "CP_ZQ_ZQLB",
        "pageHelp.pageSize": str(SSE_PAGE_SIZE),
        "pageHelp.pageNo": str(page_no),
        "BOND_TYPE": SSE_BOND_TYPE,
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
    raise RuntimeError(f"上交所 ABS 第 {page_no} 页请求失败：{last_error}")


def fetch_sse_all() -> list[dict]:
    session = requests.Session()
    first = fetch_sse_page(session, 1)
    page_count = int(first["pageCount"])
    rows = list(first.get("data", []))
    print(f"上交所企业 ABS: {first['total']} 条，{page_count} 页")
    for page_no in range(2, page_count + 1):
        rows.extend(fetch_sse_page(session, page_no).get("data", []))
        if page_no % 5 == 0:
            print(f"  上交所 {page_no}/{page_count} 页")
        time.sleep(0.2)
    for row in rows:
        row["_MARKET"] = "SSE"
    return rows


def fetch_szse_all() -> list[dict]:
    session = requests.Session()
    response = session.get(
        SZSE_URL,
        params={"SHOWTYPE": "JSON", "CATALOGID": SZSE_CATALOG, "TABKEY": "tab1", "PAGENO": "1", "PAGESIZE": "15"},
        headers=SZSE_HEADERS,
        timeout=90,
    )
    response.raise_for_status()
    rows = response.json()[0].get("data", [])
    print(f"深交所证券基本信息全量: {len(rows)} 条")
    abs_rows = [r for r in rows if "资产支持证券" in str(r.get("cplx") or "")]
    print(f"深交所企业 ABS: {len(abs_rows)} 条")
    for row in abs_rows:
        row["_MARKET"] = "SZSE"
    return abs_rows


def resolve_platform(sponsor: str, product: str, geo: GeoIndex):
    """返回 (是否城投, 发起人主体, 行政区划, 命中依据)。"""
    sponsor = clean_issuer(sponsor)
    product = clean_issuer(product)
    if sponsor and not is_spv(sponsor):
        ok, location = is_platform_issuer(sponsor, geo)
        if ok:
            return True, sponsor, location, "发起人"
    # 发起人为 SPV/信托，或无法判定，用产品全称再判一次
    for candidate in (product, sponsor):
        if not candidate:
            continue
        ok, location = is_platform_issuer(candidate, geo)
        if ok:
            return True, candidate, location, "产品全称"
    name = sponsor or product
    return False, name, geo.resolve(name) or ("", "", "", ""), "待核"


def clean_issuer(value) -> str:
    text = clean_html(value)
    text = re.sub(r"[（(].*?[）)]", "", text)
    return text.strip()


def base_row(code, abbr, issuer, province, city, district, level, product, source_note) -> dict:
    return {
        "债券代码": code,
        "债券简称": abbr,
        "发行人": issuer,
        "统一社会信用代码": "",
        "所属集团": issuer,
        "省份": province,
        "城市": city,
        "区县": district,
        "行政层级": level,
        "是否城投": "是",
        "名单来源": "交易所企业ABS发起人/原始权益人名称关键词 + 行政区划初筛（需复核）",
        "债券类型": "资产支持证券(ABS)",
        "发行方式": "公募",
        "是否PPN": "否",
        "币种": "人民币",
        "发行规模(亿元)": "",
        "当前余额(亿元)": "",
        "票面利率(%)": "",
        "发行日": "",
        "起息日": "",
        "到期日": "",
        "回售日": "",
        "实际兑付日": "",
        "主承销商": "",
        "联席承销商": "",
        "担保人": "",
        "主体评级": "",
        "债项评级": "",
        "募集用途": product,
        "状态": "存续",
        "数据来源": source_note,
        "数据截止日": AS_OF.strftime("%Y-%m-%d"),
    }


def sse_to_row(record: dict, geo: GeoIndex) -> dict | None:
    code = str(record.get("BOND_CODE") or "").strip()
    if not code:
        return None
    product = str(record.get("BOND_FULL") or "").strip()
    ok, issuer, location, _ = resolve_platform(record.get("ISSUE_OWNER"), product, geo)
    if not issuer:
        return None
    province, city, district, level = location

    maturity = parse_date(record.get("END_DATE"))
    if maturity is None or maturity < MIN_MATURITY:
        return None

    row = base_row(
        code, str(record.get("BOND_ABBR") or code).strip(), issuer,
        province, city, district, level, product,
        "上海证券交易所债券信息平台（企业资产支持证券）；发行人为发起人/原始权益人（发起人为信托SPV时取产品全称主体），需复核",
    )
    amount = parse_float(record.get("ISSUE_VALUE_HM"))
    if amount <= 0:
        amount = parse_float(record.get("ISSUE_VALUE")) / 1e8
    row["是否城投"] = "是" if ok else "待核"
    row["债券全称"] = product
    row["发行方式"] = "私募" if record.get("issm") == "1" else "未披露"
    row["发行规模(亿元)"] = round(amount, 4) if amount > 0 else ""
    row["当前余额(亿元)"] = round(amount, 4) if amount > 0 else ""
    coupon = parse_float(record.get("FACE_RATE"))
    row["票面利率(%)"] = round(coupon, 4) if coupon > 0 else ""
    value_date = parse_date(record.get("START_DATE"))
    issue_date = parse_date(record.get("ONLINE_START_DATE"))
    row["起息日"] = value_date.strftime("%Y-%m-%d") if value_date else ""
    row["发行日"] = issue_date.strftime("%Y-%m-%d") if issue_date else ""
    row["到期日"] = maturity.strftime("%Y-%m-%d")
    row["主承销商"] = clean_underwriters(str(record.get("MAIN_DEALER") or ""))
    credit = str(record.get("CREDIT_LEVEL") or "").strip()
    row["债项评级"] = "" if credit in {"无", "nan", "None", "--"} else credit
    row["状态"] = "已到期" if maturity.date() <= AS_OF else "存续"
    return row


def szse_to_row(record: dict, geo: GeoIndex) -> dict | None:
    code = clean_html(record.get("zqdm"))
    if not re.fullmatch(r"\d{6}", code):
        return None
    product = clean_html(record.get("zqcc"))
    ok, issuer, location, _ = resolve_platform(record.get("fxrmc"), product, geo)
    if not issuer:
        return None
    province, city, district, level = location

    maturity = parse_date(record.get("dqrq"))
    if maturity is None or maturity < MIN_MATURITY:
        return None

    row = base_row(
        code, clean_html(record.get("zqjc")), issuer,
        province, city, district, level, product,
        "深圳证券交易所固定收益信息平台（企业资产支持证券）；发行人为发起人/原始权益人（发起人为信托SPV时取产品全称主体），需复核",
    )
    amount = parse_float(record.get("fxlnew"))
    row["是否城投"] = "是" if ok else "待核"
    row["债券全称"] = product
    row["发行方式"] = "私募" if record.get("issm") == "1" else "未披露"
    row["发行规模(亿元)"] = round(amount, 4) if amount > 0 else ""
    row["当前余额(亿元)"] = round(amount, 4) if amount > 0 else ""
    coupon = parse_float(record.get("pmll"))
    row["票面利率(%)"] = round(coupon, 4) if coupon > 0 else ""
    value_date = parse_date(record.get("qxrq"))
    issue_date = parse_date(record.get("fxqsr"))
    row["起息日"] = value_date.strftime("%Y-%m-%d") if value_date else ""
    row["发行日"] = issue_date.strftime("%Y-%m-%d") if issue_date else ""
    row["到期日"] = maturity.strftime("%Y-%m-%d")
    rating = clean_html(record.get("zxzqpj"))
    row["债项评级"] = "" if rating in {"-", "无", "nan", "None", "--"} else rating
    row["状态"] = "已到期" if maturity.date() <= AS_OF else "存续"
    return row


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
        row = sse_to_row(record, geo)
        if row:
            rows.append(row)
    for record in fetch_szse_all():
        row = szse_to_row(record, geo)
        if row:
            rows.append(row)

    # 截止日之后才起息的不计入该时点快照
    rows = [r for r in rows if not r["起息日"] or r["起息日"] <= AS_OF.isoformat()]

    output = pd.DataFrame(rows)
    if output.empty:
        raise SystemExit("没有筛选到符合条件的城投企业 ABS，请检查接口或筛选条件。")

    output = output.drop_duplicates(subset=["数据来源", "债券代码", "发行人", "起息日"])
    output = retain_history(output, OUTPUT_PATH, AS_OF)
    output = output.sort_values(["省份", "城市", "发行人", "起息日", "到期日"]).reset_index(drop=True)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    write_csv(output, OUTPUT_PATH)

    outstanding = (output["状态"] == "存续").sum()
    print(f"\n已写入 {OUTPUT_PATH}")
    print(f"城投企业 ABS {len(output)} 只，发起人主体 {output['发行人'].nunique()} 家，存续 {outstanding} 只")
    print(f"上交所 {(output['数据来源'].str.contains('上海')).sum()} 只，深交所 {(output['数据来源'].str.contains('深圳')).sum()} 只")
    print("省份分布：")
    print(output["省份"].value_counts().head(20).to_string())


if __name__ == "__main__":
    main()
