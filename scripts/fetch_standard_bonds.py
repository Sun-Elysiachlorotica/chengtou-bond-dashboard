"""抓取中国货币网其他标准化债券品种，保留未匹配主体。

覆盖（城投可发行、且公开接口可查的标准化品种）：
- ABN 资产支持票据（100072）、ABS 资产支持证券（999999）：以详情 startenty（发起人/原始权益人）标记候选主体
- 绿色债务融资工具（100073）、集合票据（100025）、标准化票据（100084）、项目收益债券（100057）

说明：
- PPN/定向工具为非公开发行，不在货币网公开品种字典，公开接口无法抓取。
- 国债、地方债、政金债、同业存单、大额存单、金融类债（次级债/二级资本工具/永续债等）
  非城投发行主体，不纳入。
- 复用 fetch_mtn 的列表/详情/限流逻辑与缓存，发行人字段按品种选择。

用法：
    python scripts/fetch_standard_bonds.py --type abn           # 抓 ABN
    python scripts/fetch_standard_bonds.py --type abs --year 2026  # 只补 2026 年 ABS
    python scripts/fetch_standard_bonds.py --all                # 依次抓全部品种
    python scripts/fetch_standard_bonds.py --type abn --from-cache  # 离线用缓存重建
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import requests

if __package__:
    from .storage import APP_HOME, write_csv, details_needed, merge_history
else:
    from storage import APP_HOME, write_csv, details_needed, merge_history

BASE_DIR = APP_HOME
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_mtn import (  # noqa: E402
    AS_OF,
    CACHE_DIR,
    GeoIndex,
    GEO_PATH,
    MIN_MATURITY,
    clean_issuer,
    fetch_details,
    fetch_list,
    locate_issuer,
    load_detail_cache,
    parse_date,
    parse_float,
    post_json,
    wait_for_api,
)

LIST_URL = "https://www.chinamoney.com.cn/ags/ms/cm-u-bond-md/BondMarketInfoList2"

# 品种配置：issuer_field 指定用详情里哪个字段作为城投筛选主体
STANDARD_TYPES = {
    "abn": {
        "label": "资产支持票据", "bond_type": "资产支持票据", "bond_type_code": "100072",
        "name_filter": "", "output": "bonds_abn.csv", "detail_cache": "abn_detail.json",
        "issuer_field": "startenty", "prescreen": False,
    },
    "abs": {
        "label": "资产支持证券", "bond_type": "资产支持证券", "bond_type_code": "999999",
        "name_filter": "", "output": "bonds_abs.csv", "detail_cache": "abs_detail.json",
        "issuer_field": "startenty", "prescreen": False,
    },
    "green": {
        "label": "绿色债务融资工具", "bond_type": "绿色债务融资工具", "bond_type_code": "100073",
        "name_filter": "", "output": "bonds_green.csv", "detail_cache": "green_detail.json",
        "issuer_field": "entyFullName", "prescreen": True,
    },
    "collection": {
        "label": "集合票据", "bond_type": "集合票据", "bond_type_code": "100025",
        "name_filter": "", "output": "bonds_collection.csv", "detail_cache": "collection_detail.json",
        "issuer_field": "entyFullName", "prescreen": True,
    },
    "stdnote": {
        "label": "标准化票据", "bond_type": "标准化票据", "bond_type_code": "100084",
        "name_filter": "", "output": "bonds_stdnote.csv", "detail_cache": "stdnote_detail.json",
        "issuer_field": "entyFullName", "prescreen": True,
    },
    "prbond": {
        "label": "项目收益债券", "bond_type": "项目收益债券", "bond_type_code": "100057",
        "name_filter": "", "output": "bonds_prbond.csv", "detail_cache": "prbond_detail.json",
        "issuer_field": "entyFullName", "prescreen": True,
    },
}


def to_app_row(record: dict, info: dict, geo: GeoIndex, spec: dict, as_of: date) -> dict | None:
    issuer_raw = (
        info.get(spec["issuer_field"])
        or info.get("entyFullName")
        or record.get("entyFullName")
    )
    if issuer_raw in ("---", "--", "-"):
        issuer_raw = info.get("entyFullName")
    issuer = clean_issuer(issuer_raw)
    if not issuer or issuer in {"---", "nan", "None"}:
        return None
    ok, location = locate_issuer(issuer, geo)
    province, city, district, level = location

    maturity = parse_date(info.get("mrtyDate"))
    if maturity is None or maturity < MIN_MATURITY:
        return None
    value_date = parse_date(info.get("frstValueDate")) or parse_date(info.get("issueDate"))
    issue_date = parse_date(info.get("issueDate"))

    amount = parse_float(info.get("issueAmnt"))
    coupon = parse_float(info.get("parCouponRate"))
    bond_code = str(info.get("bondCode") or "").strip()
    if not bond_code or bond_code == "---":
        bond_code = f"CM{info.get('bondDefinedCode', '')}"

    return {
        "债券代码": bond_code,
        "债券简称": str(info.get("bondName") or record.get("bondName") or bond_code).strip(),
        "发行人": issuer,
        "统一社会信用代码": "",
        "所属集团": issuer,
        "省份": province,
        "城市": city,
        "区县": district,
        "行政层级": level,
        "是否城投": "是" if ok else "待核",
        "债券全称": info.get("bondFullName", ""),
        "来源编号": info.get("bondDefinedCode", ""),
        "最后观测日": info.get("_observed", ""),
        "原始主体名称": info.get("entyFullName", ""),
        "名单来源": "货币网发起人/发行人名称关键词 + 行政区划初筛（需复核）",
        "债券类型": spec["bond_type"],
        "发行方式": "公募",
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
        "主承销商": "",
        "联席承销商": "",
        "担保人": "",
        "主体评级": "",
        "债项评级": "",
        "募集用途": "",
        "状态": "已到期" if maturity.date() <= as_of else "存续",
        "数据来源": "中国货币网（银行间市场）；资产证券化优先按发起人识别",
        "数据截止日": as_of.strftime("%Y-%m-%d"),
    }


def run_type(type_key: str, args, geo: GeoIndex, as_of: date) -> None:
    spec = STANDARD_TYPES[type_key]
    output_path = Path(args.output) if args.output else BASE_DIR / "data" / spec["output"]
    detail_cache_path = CACHE_DIR / spec["detail_cache"]

    rows: list[dict] = []
    if args.from_cache:
        cache = load_detail_cache(detail_cache_path)
        for info in cache.values():
            row = to_app_row({}, info, geo, spec, as_of)
            if row:
                rows.append(row)
        print(f"[{type_key}] 从缓存重建：详情 {len(cache)} 只，命中 {len(rows)} 只")
    else:
        session = requests.Session()
        if args.wait and not wait_for_api(session, spec, max_wait_minutes=args.wait):
            raise SystemExit(f"[{type_key}] 等待超时，保留旧快照")
        cache_path = CACHE_DIR / f"{type_key}_list_{args.year or 'all'}.jsonl"
        records = fetch_list(session, refresh=args.refresh, cache_path=cache_path, spec=spec, year=args.year)

        candidates: list[dict] = []
        seen_codes = set()
        for record in records:
            code = str(record.get("bondDefinedCode") or "")
            if not code or code in seen_codes:
                continue
            if str(record.get("bondType") or "").strip() != spec["bond_type"]:
                continue
            issue_start = str(record.get("issueStartDate") or "")
            if issue_start and issue_start < "2014-01-01":
                continue
            if issue_start and issue_start > as_of.isoformat():
                continue
            seen_codes.add(code)
            candidates.append(record)
        print(f"[{type_key}] 全市场候选 {len(candidates)} 只债券")

        cache = load_detail_cache(detail_cache_path)
        candidates = details_needed(candidates, output_path, args.refresh)
        codes = [str(r["bondDefinedCode"]) for r in candidates]
        if args.refresh:
            for code in codes:
                cache.pop(code, None)
        fetch_details(codes, cache, detail_cache_path)
        if any(str(r["bondDefinedCode"]) not in cache for r in candidates):
            raise SystemExit(f"[{type_key}] 详情不完整，保留旧快照")
        for info in cache.values():
            row = to_app_row({}, info, geo, spec, as_of)
            if row:
                rows.append(row)
        print(f"[{type_key}] 详情缓存 {len(cache)} 只，命中 {len(rows)} 只")

    output = pd.DataFrame(rows)
    if output.empty and args.year and not args.from_cache and output_path.exists():
        # 低频品种当年可能没有发行，此时沿用既有历史。
        output = pd.read_csv(output_path, encoding="utf-8-sig", dtype=str, keep_default_na=False)
        print("当年无新增记录，沿用已有快照并按截止日更新状态")
    if output.empty:
        raise SystemExit(f"[{type_key}] 没有可用数据，保留旧快照")
    output = merge_history(output, output_path, as_of)
    output = output.sort_values(["省份", "城市", "发行人", "起息日", "到期日"]).reset_index(drop=True)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    write_csv(output, output_path)
    amounts = pd.to_numeric(output["发行规模(亿元)"], errors="coerce")
    print(
        f"[{type_key}] 已写入 {output_path.name}：{len(output)} 只，发行人 {output['发行人'].nunique()} 家，"
        f"存续 {(output['状态'] == '存续').sum()} 只，合计规模 {amounts.sum():,.0f} 亿元"
    )


def main() -> None:
    global AS_OF
    parser = argparse.ArgumentParser()
    parser.add_argument("--type", choices=sorted(STANDARD_TYPES), help="债券品种")
    parser.add_argument("--all", action="store_true", help="依次抓取全部品种")
    parser.add_argument("--refresh", action="store_true", help="重新获取所选范围的列表和详情")
    parser.add_argument("--wait", type=int, default=20, metavar="MINUTES", help="接口被限流时最多等待分钟数")
    parser.add_argument("--from-cache", action="store_true", help="仅用缓存重建，不访问网络")
    parser.add_argument("--asof", default=None, metavar="YYYY-MM-DD", help="数据截止日，默认今天")
    parser.add_argument("--year", default="", metavar="YYYY", help="仅抓取指定发行年份（增量）")
    parser.add_argument("--output", default=None, help="输出 CSV 路径（仅 --type 单品种时有效）")
    args = parser.parse_args()

    if not args.type and not args.all:
        parser.error("请指定 --type 或 --all")
    if args.asof:
        AS_OF = datetime.strptime(args.asof, "%Y-%m-%d").date()
    as_of = AS_OF

    if not GEO_PATH.exists():
        raise SystemExit(f"缺少行政区划数据：{GEO_PATH}")
    geo = GeoIndex(GEO_PATH)

    types = sorted(STANDARD_TYPES) if args.all else [args.type]
    for type_key in types:
        print(f"\n===== {type_key} · {STANDARD_TYPES[type_key]['label']} =====")
        try:
            run_type(type_key, args, geo, as_of)
        except SystemExit as exc:
            print(f"[{type_key}] 中断：{exc}")
            if args.all:
                continue
            raise


if __name__ == "__main__":
    main()
