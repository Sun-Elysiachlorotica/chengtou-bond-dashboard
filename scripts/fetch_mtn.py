"""抓取银行间市场中票（MTN），补充交易所数据缺失的银行间品种。

数据来源：中国货币网（中国外汇交易中心）债券信息查询与债券详情公开接口。
范围：中票、短融和超短融，按名称和行政区划做初筛标记，未命中也保留，
      仅保留到期日在 2016-01-01 之后的债券。
不含：PPN（定向工具）、资产支持票据等。

用法：
    python scripts/fetch_mtn.py                      # 增量抓取中票（有缓存则续跑）
    python scripts/fetch_mtn.py --refresh            # 忽略缓存重新抓取列表
    python scripts/fetch_mtn.py --year 2026 --asof 2026-12-06  # 只补抓指定发行年份，按指定截止日重建
    python scripts/fetch_mtn.py --type scp           # 抓取超短期融资券，输出 data/bonds_scp.csv
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import requests

if __package__:
    from .storage import APP_HOME, write_csv, details_needed, merge_history, CACHE_DIR
else:
    from storage import APP_HOME, write_csv, details_needed, merge_history, CACHE_DIR

BASE_DIR = APP_HOME
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_exchange_bonds import (  # noqa: E402
    AS_OF,
    MIN_MATURITY,
    GeoIndex,
    GEO_PATH,
    locate_issuer,
    parse_date,
    parse_float,
)



LIST_URL = "https://www.chinamoney.com.cn/ags/ms/cm-u-bond-md/BondMarketInfoList2"
DETAIL_URL = "https://www.chinamoney.com.cn/ags/ms/cm-u-bond-md/BondDetailInfo"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/109.0.0.0 Safari/537.36",
    "Referer": "https://www.chinamoney.com.cn/chinese/scsjzqxx/",
    "Origin": "https://www.chinamoney.com.cn",
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
}
MTN_TYPE = "100010"
PAGE_SIZE = 15
EARLIEST_ISSUE = "2014-01-01"

# 各品种的列表查询参数与输出位置
BOND_TYPES = {
    "mtn": {
        "label": "中票",
        "bond_type": "中期票据",
        "bond_type_code": MTN_TYPE,
        "name_filter": "",
        "output": "bonds_mtn.csv",
        "detail_cache": "mtn_detail.json",
    },
    "scp": {
        "label": "超短融",
        "bond_type": "超短期融资券",
        # 中国货币网官方品种代码：超短期融资券=100029（原用 bondName=SCP 已失效，返回 0 条）
        "bond_type_code": "100029",
        "name_filter": "",
        "output": "bonds_scp.csv",
        "detail_cache": "scp_detail.json",
    },
    "cp": {
        "label": "短融",
        "bond_type": "短期融资券",
        "bond_type_code": "100006",
        "name_filter": "",
        "output": "bonds_cp.csv",
        "detail_cache": "cp_detail.json",
    },
}


def post_json(
    session: requests.Session,
    url: str,
    payload: dict,
    tries: int = 5,
    wait_seconds: int = 0,
) -> dict | None:
    """POST 并解析 JSON。wait_seconds>0 时遇到限流会长时间等待后重试。"""
    attempt = 0
    deadline = time.time() + wait_seconds
    while True:
        try:
            response = session.post(url, data=payload, headers=HEADERS, timeout=30)
            if response.status_code == 421:
                # 中国货币网按 IP 限流
                if time.time() < deadline:
                    time.sleep(120)
                    continue
                time.sleep(20 + attempt * 10)
                attempt += 1
                if attempt >= tries:
                    return None
                continue
            if response.text.strip().startswith("{"):
                return response.json()
        except Exception:  # noqa: BLE001
            pass
        attempt += 1
        if attempt >= tries:
            return None
        time.sleep(2 * attempt)


def wait_for_api(session: requests.Session, spec: dict, max_wait_minutes: int = 90) -> bool:
    """启动前等待接口解封，避免整批任务因限流直接失败。"""
    print(f"检查中国货币网接口可用性（最长等待 {max_wait_minutes} 分钟）...")
    payload = {
        "pageNo": "1", "pageSize": "15", "bondName": spec["name_filter"], "bondCode": "",
        "issueEnty": "", "bondType": spec["bond_type_code"], "bondSpclPrjctVrty": "", "couponType": "",
        "issueYear": "", "entyDefinedCode": "", "rtngShrt": "",
    }
    deadline = time.time() + max_wait_minutes * 60
    while time.time() < deadline:
        body = post_json(session, LIST_URL, payload, tries=1)
        if body:
            print("接口已可用，开始抓取")
            return True
        print("  仍被限流，5 分钟后重试")
        time.sleep(300)
    return False


def load_list_cache(cache_path: Path) -> tuple[dict[int, list[dict]], int]:
    pages: dict[int, list[dict]] = {}
    total_pages = 0
    if cache_path.exists():
        with cache_path.open(encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                item = json.loads(line)
                pages[int(item["page"])] = item["rows"]
                total_pages = max(total_pages, int(item["page_total"]))
    return pages, total_pages


def fetch_list(
    session: requests.Session, refresh: bool, cache_path: Path, spec: dict, year: str = ""
) -> list[dict]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    # 列表随新券发行每天变化，非当日缓存直接作废，避免混入过期页
    if cache_path.exists() and date.fromtimestamp(cache_path.stat().st_mtime) != date.today():
        cache_path.unlink()
        refresh = True
    if refresh:
        cache_path.unlink(missing_ok=True)
    pages, known_total = ({}, 0) if refresh else load_list_cache(cache_path)

    def base_payload(page_no: int) -> dict:
        return {
            "pageNo": str(page_no), "pageSize": str(PAGE_SIZE), "bondName": spec["name_filter"],
            "bondCode": "", "issueEnty": "", "bondType": spec["bond_type_code"], "bondSpclPrjctVrty": "",
            "couponType": "", "issueYear": year, "entyDefinedCode": "", "rtngShrt": "",
        }

    probe = post_json(session, LIST_URL, base_payload(1))
    if probe is None:
        raise SystemExit(
            "中国货币网列表接口不可用（多为 IP 限流），缓存已保留，请等待几分钟后重跑脚本续抓"
        )
    meta = probe["data"]
    page_total = int(meta["pageTotal"])
    print(f"{spec['label']}列表：{meta['total']} 条，{page_total} 页（每页 {PAGE_SIZE} 条）")
    known_total = page_total

    if 1 not in pages:
        pages[1] = meta["resultList"]
        with cache_path.open("a", encoding="utf-8") as cache:
            cache.write(json.dumps({"page": 1, "page_total": page_total, "rows": pages[1]}, ensure_ascii=False) + "\n")

    missing = [page_no for page_no in range(2, page_total + 1) if page_no not in pages]
    print(f"待抓取 {len(missing)} 页（已有缓存 {len(pages)} 页）")

    def page_payload(page_no: int) -> dict:
        return base_payload(page_no)

    # 单线程 + 限速抓取：并发请求会触发中国货币网的连接数限制
    failed: list[int] = []
    consecutive_fail = 0
    for index, page_no in enumerate(missing, start=1):
        body = None
        for attempt in range(3):
            body = post_json(session, LIST_URL, page_payload(page_no), tries=1)
            if body:
                break
            time.sleep(8 * (attempt + 1))
        if body is None:
            failed.append(page_no)
            consecutive_fail += 1
            if consecutive_fail >= 5:
                print("  连续 5 页失败，判断为限流，停止本次抓取（进度已缓存）")
                break
            continue
        consecutive_fail = 0
        rows = body["data"]["resultList"]
        pages[page_no] = rows
        with cache_path.open("a", encoding="utf-8") as cache:
            cache.write(
                json.dumps({"page": page_no, "page_total": page_total, "rows": rows}, ensure_ascii=False) + "\n"
            )
        if index % 100 == 0:
            print(f"  已抓取 {index}/{len(missing)} 页")
        time.sleep(0.4)
    if failed:
        print(f"  有 {len(failed)} 页失败，重跑脚本可续抓（示例页：{failed[:5]}）")

    if len(pages) < page_total:
        raise SystemExit(
            f"列表尚未抓全（{len(pages)}/{page_total} 页），为避免写出不完整数据，本次不生成 CSV；"
            "请稍后重跑脚本续抓。"
        )

    result: list[dict] = []
    for page_no in sorted(pages):
        result.extend(pages[page_no])
    print(f"列表缓存共 {len(result)} 条（总页数 {known_total}）")
    return result


def clean_issuer(name: str) -> str:
    return re.split(r"[（(]原[:：]", str(name or ""))[0].strip()


def load_detail_cache(cache_path: Path) -> dict[str, dict]:
    if cache_path.exists():
        return json.loads(cache_path.read_text(encoding="utf-8"))
    return {}


def save_detail_cache(cache, cache_path):
    temp = cache_path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    temp.replace(cache_path)


def fetch_details(codes: list[str], cache: dict[str, dict], cache_path: Path, workers: int = 6) -> None:
    pending = [code for code in codes if code not in cache]
    if not pending:
        return
    print(f"需补详情 {len(pending)} 只（已有缓存 {len(cache)} 只）")

    def worker(code: str) -> tuple[str, dict | None]:
        session = requests.Session()
        body = post_json(session, DETAIL_URL, {"bondDefinedCode": code}, tries=2, wait_seconds=180)
        time.sleep(0.4)
        if body and body.get("data", {}).get("bondBaseInfo"):
            return code, body["data"]["bondBaseInfo"]
        return code, None

    finished = 0
    failed_streak = 0
    abandoned = False
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(worker, code) for code in pending]
        for future in as_completed(futures):
            code, info = future.result()
            if info:
                info['_observed'] = date.today().isoformat()
                cache[code] = info
                failed_streak = 0
            else:
                failed_streak += 1
            finished += 1
            if failed_streak >= 30:
                abandoned = True
                print("  连续 30 只详情失败，判断为限流，停止本轮（已取到的详情已缓存）")
                for pending_future in futures:
                    pending_future.cancel()
                break
            if finished % 200 == 0:
                save_detail_cache(cache, cache_path)
                print(f"  详情 {finished}/{len(pending)}")
    save_detail_cache(cache, cache_path)
    if abandoned:
        raise SystemExit("详情抓取被限流中断，请稍后重跑脚本续补（缓存会保留）")


def to_app_row(record: dict, info: dict, geo: GeoIndex, bond_type: str = "中期票据") -> dict | None:
    issuer = clean_issuer(info.get("entyFullName") or record.get("entyFullName"))
    if not issuer:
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
        "名单来源": "银行间发行人名称关键词 + 行政区划初筛（需复核）",
        "债券类型": bond_type,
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
        "状态": "已到期" if maturity.date() <= AS_OF else "存续",
        "数据来源": "中国货币网（银行间市场）；主承销商、评级、募集用途未采集",
        "数据截止日": AS_OF.strftime("%Y-%m-%d"),
    }


def main() -> None:
    global AS_OF
    parser = argparse.ArgumentParser()
    parser.add_argument("--refresh", action="store_true", help="重新获取所选范围的列表和详情")
    parser.add_argument("--wait", type=int, default=0, metavar="MINUTES", help="接口被限流时最多等待的分钟数")
    parser.add_argument("--from-cache", action="store_true", help="仅用已缓存的详情重建 CSV，不访问网络")
    parser.add_argument("--asof", default=None, metavar="YYYY-MM-DD", help="数据截止日，默认今天")
    parser.add_argument("--year", default="", metavar="YYYY", help="仅抓取指定发行年份的列表（增量更新）")
    parser.add_argument("--type", default="mtn", choices=sorted(BOND_TYPES), help="债券品种：mtn 中票 / scp 超短融")
    parser.add_argument("--output", default=None, help="输出 CSV 路径，默认 data/bonds_mtn.csv 或 data/bonds_scp.csv")
    args = parser.parse_args()

    if args.asof:
        AS_OF = datetime.strptime(args.asof, "%Y-%m-%d").date()

    spec = BOND_TYPES[args.type]
    output_path = Path(args.output) if args.output else BASE_DIR / "data" / spec["output"]
    detail_cache_path = CACHE_DIR / spec["detail_cache"]

    if not GEO_PATH.exists():
        raise SystemExit(f"缺少行政区划数据：{GEO_PATH}")
    geo = GeoIndex(GEO_PATH)

    rows: list[dict] = []
    if args.from_cache:
        cache = load_detail_cache(detail_cache_path)
        for info in cache.values():
            row = to_app_row({}, info, geo, spec["bond_type"])
            if row:
                rows.append(row)
        print(f"从缓存重建：详情 {len(cache)} 只，命中 {len(rows)} 只")
    else:
        session = requests.Session()
        if args.wait and not wait_for_api(session, spec, max_wait_minutes=args.wait):
            raise SystemExit("等待超时，接口仍被限流，请稍后重跑（缓存会保留）")
        cache_path = CACHE_DIR / f"{args.type}_list_{args.year or 'all'}.jsonl"
        records = fetch_list(session, refresh=args.refresh, cache_path=cache_path, spec=spec, year=args.year)

        candidates: list[dict] = []
        seen_codes = set()
        for record in records:
            code = str(record.get("bondDefinedCode") or "")
            if not code or code in seen_codes:
                continue
            # 按名称检索时可能混入其他品种（如 CRMW），用列表里的品种名称精确过滤
            if str(record.get("bondType") or "").strip() != spec["bond_type"]:
                continue
            issue_start = str(record.get("issueStartDate") or "")
            if issue_start and issue_start < EARLIEST_ISSUE:
                continue
            # 截止日之后才发行的债券不计入该时点快照
            if issue_start and issue_start > AS_OF.isoformat():
                continue
            seen_codes.add(code)
            candidates.append(record)
        print(f"全市场候选 {len(candidates)} 只债券")

        cache = load_detail_cache(detail_cache_path)
        candidates = details_needed(candidates, output_path, args.refresh)
        codes = [str(r["bondDefinedCode"]) for r in candidates]
        if args.refresh:
            for code in codes:
                cache.pop(code, None)
        fetch_details(codes, cache, detail_cache_path)

        missing_detail = [r for r in candidates if str(r["bondDefinedCode"]) not in cache]
        if missing_detail:
            raise SystemExit(f"有 {len(missing_detail)} 只债券详情未取到，保留旧快照，请续抓")

        # 用全部详情缓存重建，保证增量抓取年份时不会丢掉历史存量债券
        for info in cache.values():
            row = to_app_row({}, info, geo, spec["bond_type"])
            if row:
                rows.append(row)
        print(f"详情缓存 {len(cache)} 只，命中 {len(rows)} 只")

    output = pd.DataFrame(rows)
    if output.empty and args.year and not args.from_cache and output_path.exists():
        # 低频品种当年可能没有发行，此时沿用既有历史。
        output = pd.read_csv(output_path, encoding="utf-8-sig", dtype=str, keep_default_na=False)
        print("当年无新增记录，沿用已有快照并按截止日更新状态")
    if output.empty:
        raise SystemExit(f"没有筛选到符合条件的{spec['label']}，请检查缓存或筛选条件。")
    output = merge_history(output, output_path, AS_OF)
    output = output.sort_values(["省份", "城市", "发行人", "起息日", "到期日"]).reset_index(drop=True)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    write_csv(output, output_path)

    amounts = pd.to_numeric(output["发行规模(亿元)"], errors="coerce")
    print(f"\n已写入 {output_path}")
    print(
        f"{spec['label']} {len(output)} 只，发行人 {output['发行人'].nunique()} 家，"
        f"存续 {(output['状态'] == '存续').sum()} 只"
    )
    print(f"规模缺失 {int(amounts.isna().sum())} 只，合计规模 {amounts.sum():,.0f} 亿元")
    print(output["省份"].value_counts().head(12).to_string())


if __name__ == "__main__":
    main()
