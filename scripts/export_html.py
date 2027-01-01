"""把抓取到的债券数据导出为单文件离线看板（HTML），便于分享。

用法：
    python scripts/export_html.py
输出：
    城投债看板.html
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

if __package__:
    from .sources import NATIONAL
    from .storage import APP_HOME
    from .universe import national_frame, fiscal_data
else:
    from sources import NATIONAL
    from storage import APP_HOME
    from universe import national_frame, fiscal_data

BASE_DIR = APP_HOME
SCRIPT_DIR = Path(__file__).resolve().parent
TEMPLATE = SCRIPT_DIR / "dashboard_template.html"
ECHARTS = SCRIPT_DIR / "echarts.min.js"
OUTPUT = BASE_DIR / "城投债看板.html"

DATA_FILES = [f"data/{name}" for name in NATIONAL]


def to_int_date(series: pd.Series) -> list[int]:
    dt = pd.to_datetime(series, errors="coerce")
    return [0 if pd.isna(v) else int(v.year) * 10000 + int(v.month) * 100 + int(v.day) for v in dt]


def pack(values: list[str]) -> tuple[list[str], dict[str, int], list[int]]:
    uniq: list[str] = []
    index: dict[str, int] = {}
    for value in values:
        if value not in index:
            index[value] = len(uniq)
            uniq.append(value)
    return uniq, index, [index[v] for v in values]


def load() -> pd.DataFrame:
    df = national_frame(BASE_DIR / "data")
    df = df[df["币种"].str.upper().isin(["人民币","CNY","RMB"])]
    return df.reset_index(drop=True)


def build_payload(df: pd.DataFrame) -> dict:
    issuer_names = df["发行人"].fillna("").astype(str).str.strip().tolist()

    # 城市按（省份, 城市）唯一化，避免重名
    prov_of_city: dict[tuple[str, str], int] = {}
    city_names: list[str] = []
    city_prov: list[int] = []
    provs: list[str] = []
    prov_idx: dict[str, int] = {}
    city_idx_list: list[int] = []

    prov_values = df["省份"].fillna("").astype(str).str.strip().tolist()
    city_values = df["城市"].fillna("").astype(str).str.strip().tolist()

    for prov, city in zip(prov_values, city_values):
        if prov not in prov_idx:
            prov_idx[prov] = len(provs)
            provs.append(prov)
        key = (prov, city)
        if key not in prov_of_city:
            prov_of_city[key] = len(city_names)
            city_names.append(city)
            city_prov.append(prov_idx[prov])
        city_idx_list.append(prov_of_city[key])

    level_vals, level_idx, level_row = pack(df["行政层级"].fillna("").astype(str).str.strip().tolist())
    method_raw = df["发行方式"].fillna("").astype(str).str.strip().tolist()
    method_vals, method_idx, method_row = pack(method_raw)
    rating_vals, rating_idx, rating_row = pack(df["债项评级"].fillna("").astype(str).str.strip().tolist())
    src_vals, src_idx, src_row = pack(df["数据来源"].fillna("").astype(str).str.strip().tolist())
    st_vals, st_idx, st_row = pack(df["状态"].fillna("").astype(str).str.strip().tolist())

    bond_type_raw = df["债券类型"].fillna("").astype(str).str.strip().tolist()
    types = []
    for bt, method in zip(bond_type_raw, method_raw):
        if "私募" in method or "非公开" in method or "私募" in bt:
            types.append("私募公司债")
        elif bt == "":
            types.append("其他")
        else:
            types.append(bt)
    type_vals, type_idx, type_row = pack(types)

    _, issuer_map, issuer_row = pack(issuer_names)
    issuer_vals = [""] * len(issuer_map)
    for name, idx in issuer_map.items():
        issuer_vals[idx] = name

    amounts = pd.to_numeric(df["发行规模(亿元)"], errors="coerce")
    coupons = pd.to_numeric(df["票面利率(%)"], errors="coerce")
    vdate = to_int_date(df["起息日"].replace("", pd.NA).fillna(df["发行日"]))
    mdate = to_int_date(df["到期日"])
    put = to_int_date(df["回售日"])
    repay = to_int_date(df["实际兑付日"])

    bond_codes = df["债券代码"].fillna("").astype(str).str.strip().tolist()
    bond_names = df["债券简称"].fillna("").astype(str).str.strip().tolist()
    districts = df["区县"].fillna("").astype(str).str.strip().tolist()
    private_flag = df["发行方式"].fillna("").astype(str).str.contains("私募|非公开").astype(int).tolist()

    tiers = df["层级"].astype(int).tolist()
    finance = df["金融类"].eq("是").astype(int).tolist()
    checked = df["证据"].isin(["公开资料","人工复核"]).astype(int).tolist()
    ppn = df["是否PPN"].eq("是").astype(int).tolist()
    proofs, _, proof_row = pack(df["金额依据"].tolist())
    rows = []
    for i in range(len(df)):
        amount = None if pd.isna(amounts.iat[i]) else float(amounts.iat[i])
        coupon = None if pd.isna(coupons.iat[i]) else float(coupons.iat[i])
        rows.append([
            bond_codes[i], bond_names[i], issuer_row[i], prov_idx[prov_values[i]], city_idx_list[i],
            districts[i], level_row[i], type_row[i], amount, coupon,
            vdate[i], mdate[i], put[i], private_flag[i], ppn[i],
            rating_row[i], src_row[i], st_row[i], repay[i], method_row[i], tiers[i], finance[i], checked[i], proof_row[i],
        ])

    asof_dt = pd.to_datetime(df["数据截止日"], errors="coerce").max()
    asof = int(asof_dt.year) * 10000 + int(asof_dt.month) * 100 + int(asof_dt.day) if pd.notna(asof_dt) else 0

    return {
        "asof": asof,
        "fiscal": fiscal_data().to_dict("records"),
        "proofs": proofs,
        "links": {str(i):v for i,v in enumerate(df["补录依据"]) if v},
        "chains": {name:[chain, source] for name, chain, source in
                   df[["发行人","控制链","穿透依据"]].drop_duplicates().values if chain},
        "oldest": min((day for day in to_int_date(df["数据截止日"]) if day), default=asof),
        "prov": provs,
        "city": city_names,
        "cityProv": city_prov,
        "issuer": issuer_vals,
        "level": level_vals,
        "type": type_vals,
        "method": method_vals,
        "rating": rating_vals,
        "src": src_vals,
        "st": st_vals,
        "b": rows,
    }


def main() -> None:
    if not TEMPLATE.exists():
        raise SystemExit(f"缺少模板：{TEMPLATE}")
    if not ECHARTS.exists():
        raise SystemExit(f"缺少 ECharts：{ECHARTS}")

    df = load()
    payload = build_payload(df)
    store = SCRIPT_DIR.parent / "data/disclosures.json"
    if store.exists():
        payload["disclosures"] = list(json.loads(store.read_text("utf8"))["documents"].values())
    data_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

    html = TEMPLATE.read_text(encoding="utf-8")
    html = html.replace("/*__ECHARTS__*/", ECHARTS.read_text(encoding="utf-8"))
    html = html.replace("__DATA__", data_json)
    OUTPUT.write_text(html, encoding="utf-8")

    size_mb = OUTPUT.stat().st_size / 1024 / 1024
    print(f"已生成 {OUTPUT.name}：{len(payload['b']):,} 只债券，{size_mb:.1f} MB")
    print(f"省份 {len(payload['prov'])} 个，城市 {len(payload['city'])} 个，主体 {len(payload['issuer']):,} 家")


if __name__ == "__main__":
    main()
