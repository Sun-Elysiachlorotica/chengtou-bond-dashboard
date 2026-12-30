"""城投债快照的规范化、筛选与计算。所有金额单位为亿元。"""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pandas as pd


COLUMN_MAP = {
    "债券代码": "bond_code",
    "债券简称": "bond_name",
    "发行人": "issuer",
    "统一社会信用代码": "uscc",
    "所属集团": "group_name",
    "省份": "province",
    "城市": "city",
    "区县": "district",
    "行政层级": "level",
    "是否城投": "is_urban",
    "名单来源": "list_source",
    "债券类型": "bond_type",
    "发行方式": "issue_method",
    "是否PPN": "is_ppn",
    "币种": "currency",
    "发行规模(亿元)": "issue_amount",
    "当前余额(亿元)": "current_balance",
    "票面利率(%)": "coupon",
    "发行日": "issue_date",
    "起息日": "value_date",
    "到期日": "maturity_date",
    "回售日": "put_date",
    "实际兑付日": "actual_repayment_date",
    "主承销商": "lead_underwriter",
    "联席承销商": "joint_underwriter",
    "担保人": "guarantor",
    "主体评级": "issuer_rating",
    "债项评级": "bond_rating",
    "募集用途": "use_of_proceeds",
    "状态": "status",
    "数据来源": "data_source",
    "数据截止日": "data_asof",
    "原发行人": "original_issuer",
    "层级": "tier",
    "证据": "evidence",
    "金融类": "financial",
    "功能": "role",
    "依据": "reference",
    "实际控制人": "controller",
    "曾用名": "aliases",
    "是否永续": "perpetual",
    "最后观测日": "last_seen",
    "补录依据": "supplement_source",
}

REQUIRED_COLUMNS = ["bond_code", "issuer", "city", "issue_amount", "value_date", "maturity_date"]

def load_bonds(
    file_bytes: bytes | None = None,
    builtin_path: str | None = None,
    extra_paths: tuple[str, ...] = (),
    frame: pd.DataFrame | None = None,
) -> pd.DataFrame:
    if frame is not None:
        raw = frame.copy()
    elif file_bytes is not None:
        raw = pd.read_csv(io.BytesIO(file_bytes), encoding="utf-8-sig", dtype={"债券代码": str, "bond_code": str, "统一社会信用代码": str})
    else:
        paths = [Path(builtin_path) if builtin_path else Path(__file__).parent / "data/bonds_sample.csv"]
        paths += [Path(path) for path in extra_paths]
        frames = [pd.read_csv(path, encoding="utf-8-sig", dtype={"债券代码": str, "bond_code": str, "统一社会信用代码": str}) for path in paths if path.exists()]
        if not frames:
            raise ValueError("内置数据文件不存在")
        raw = pd.concat(frames, ignore_index=True) if len(frames) > 1 else frames[0]

    if raw.empty:
        raise ValueError("CSV 中没有数据行")
    raw.columns = [str(c).strip() for c in raw.columns]
    raw = raw.rename(columns=COLUMN_MAP)

    missing = [c for c in REQUIRED_COLUMNS if c not in raw.columns]
    if missing:
        raise ValueError(f"缺少必要字段：{', '.join(missing)}")

    for col in ("bond_code", "issuer", "city"):
        raw[col] = raw[col].fillna("").astype(str).str.strip()
    string_defaults = {
        "bond_name": raw["bond_code"],
        "uscc": "",
        "group_name": raw["issuer"],
        "province": "",
        "district": "",
        "level": "",
        "is_urban": "是",
        "list_source": "",
        "bond_type": "",
        "issue_method": "",
        "is_ppn": "",
        "currency": "人民币",
        "lead_underwriter": "",
        "joint_underwriter": "",
        "guarantor": "",
        "issuer_rating": "",
        "bond_rating": "",
        "use_of_proceeds": "",
        "status": "",
        "data_source": "未标注",
    }
    for col, default in string_defaults.items():
        if col not in raw.columns:
            raw[col] = default
        raw[col] = raw[col].fillna("").astype(str).str.strip()
        raw[col] = raw[col].replace({"nan": "", "None": ""})

    for col in ["issue_date", "value_date", "maturity_date", "put_date", "actual_repayment_date", "data_asof"]:
        if col not in raw.columns:
            raw[col] = pd.NaT
        raw[col] = pd.to_datetime(raw[col], errors="coerce")

    for col in ["issue_amount", "coupon"]:
        if col not in raw.columns:
            raw[col] = np.nan
        raw[col] = pd.to_numeric(raw[col], errors="coerce")

    if "current_balance" not in raw.columns:
        raw["current_balance"] = raw["issue_amount"]
    else:
        raw["current_balance"] = pd.to_numeric(raw["current_balance"], errors="coerce").fillna(raw["issue_amount"])

    raw["value_date"] = raw["value_date"].fillna(raw["issue_date"])

    fallback_asof = raw["data_asof"].max()
    if pd.isna(fallback_asof):
        fallback_asof = pd.Timestamp.today().normalize()
    raw["data_asof"] = raw["data_asof"].fillna(fallback_asof)

    raw["is_ppn_flag"] = (
        raw["is_ppn"].str.lower().isin(["是", "y", "1", "true"])
        | raw["bond_type"].str.contains("定向工具|PPN", case=False, na=False)
        | raw["bond_name"].str.contains("PPN", case=False, na=False)
        | raw["issue_method"].str.contains("定向", na=False)
    )
    raw["is_private_flag"] = raw["issue_method"].str.contains("私募|非公开", na=False)
    raw["is_urban_flag"] = raw["is_urban"].str.lower().isin(["是", "y", "1", "true"])
    raw["is_cny_flag"] = raw["currency"].str.upper().isin(["人民币", "CNY", "RMB"])

    # 市场代码可能复用。相同代码的不同发行人或起息日各自保留。
    raw["market"] = raw["data_source"].str.extract(r"(上海证券交易所|深圳证券交易所|中国货币网)", expand=False).fillna(raw["data_source"])
    raw["bond_id"] = raw.groupby(["market", "bond_code", "issuer", "value_date"], dropna=False).ngroup()
    return raw


def apply_scope(
    df: pd.DataFrame,
    only_urban: bool,
    include_ppn: bool,
    include_private: bool,
    include_non_cny: bool,
    provinces: list[str],
    cities: list[str],
    levels: list[str],
    types: list[str],
    ratings: list[str],
    keyword: str,
) -> pd.DataFrame:
    out = df.copy()
    if only_urban:
        out = out[out["is_urban_flag"]]
    if not include_ppn:
        out = out[~out["is_ppn_flag"]]
    if not include_private:
        out = out[~out["is_private_flag"]]
    if not include_non_cny:
        out = out[out["is_cny_flag"]]
    if provinces:
        out = out[out["province"].isin(provinces)]
    if cities:
        out = out[out["city"].isin(cities)]
    if levels:
        out = out[out["level"].isin(levels)]
    if types:
        out = out[out["bond_type"].isin(types)]
    if ratings:
        out = out[out["issuer_rating"].isin(ratings)]
    if keyword:
        mask = pd.Series(False, index=out.index)
        for field in ("issuer", "group_name", "bond_code", "bond_name", "original_issuer", "aliases"):
            if field not in out:
                continue
            mask |= out[field].str.contains(keyword.strip(), case=False, na=False, regex=False)
        out = out[mask]
    return out


def prepare_metrics(df: pd.DataFrame, asof: pd.Timestamp, basis: str, entity_mode: str) -> pd.DataFrame:
    out = df.copy()

    if basis.startswith("回售"):
        out["effective_maturity"] = out["put_date"].where(out["put_date"].notna(), out["maturity_date"])
    else:
        out["effective_maturity"] = out["maturity_date"]
    out["repay_date"] = out["actual_repayment_date"].where(
        out["actual_repayment_date"].notna(), out["effective_maturity"]
    )

    out["entity"] = out["group_name"].where(
        out["group_name"].ne(""), out["issuer"]
    ) if entity_mode == "集团合并" else out["issuer"]

    for col in ["city", "district", "level", "issuer_rating", "entity"]:
        out[col] = out[col].replace("", "未分类")

    ytd_start = pd.Timestamp(year=asof.year, month=1, day=1)
    next_12m = asof + pd.DateOffset(months=12)

    out["is_issued"] = out["value_date"].notna() & (out["value_date"] <= asof)
    out["is_outstanding"] = (
        out["is_issued"] & out["repay_date"].notna() & (out["repay_date"] > asof)
    )
    out["outstanding_asof"] = np.where(out["is_outstanding"], out["issue_amount"], 0.0)
    out["future_12m_amount"] = np.where(
        out["is_issued"]
        & out["repay_date"].notna()
        & (out["repay_date"] > asof)
        & (out["repay_date"] <= next_12m),
        out["issue_amount"],
        0.0,
    )
    out["ytd_new_amount"] = np.where(
        out["value_date"].notna() & (out["value_date"] >= ytd_start) & (out["value_date"] <= asof),
        out["issue_amount"],
        0.0,
    )
    out["ytd_mat_amount"] = np.where(
        out["repay_date"].notna() & (out["repay_date"] >= ytd_start) & (out["repay_date"] <= asof),
        out["issue_amount"],
        0.0,
    )

    out["status_display"] = np.select(
        [~out["is_issued"], out["status"].isin(["提前兑付", "已回售"]) & (out["repay_date"] <= asof),
         out["repay_date"] <= asof, out["status"].isin(["违约", "展期"])],
        ["未起息", out["status"].to_numpy(dtype=str), "已到期", out["status"].to_numpy(dtype=str)],
        default="存续",
    )
    for months in (3, 6):
        due = out["is_outstanding"] & (out["repay_date"] <= asof + pd.DateOffset(months=months))
        out[f"future_{months}m_amount"] = out["issue_amount"].where(due, 0.0)
    out["coupon_weight"] = out["outstanding_asof"].where(out["coupon"].notna(), 0.0)
    out["coupon_value"] = out["coupon_weight"] * out["coupon"]
    return out


def weighted_coupon(df: pd.DataFrame) -> float:
    weight = df["coupon_weight"].sum()
    return float(df["coupon_value"].sum() / weight) if weight > 0 else float("nan")


def summarize_by(df: pd.DataFrame, key_col: str, extra_cols: tuple[str, ...] = ()) -> pd.DataFrame:
    keys = ["province", "city"] if key_col == "city" else [key_col]
    groups = df.groupby(keys, dropna=False, sort=False)
    out = groups.agg(
        发行人数=("issuer", "nunique"), 存续债券只数=("is_outstanding", "sum"),
        存量余额=("outstanding_asof", "sum"), 未来3个月到期=("future_3m_amount", "sum"),
        未来6个月到期=("future_6m_amount", "sum"), 未来12个月到期=("future_12m_amount", "sum"),
        年初至今新发=("ytd_new_amount", "sum"), 年初至今到期=("ytd_mat_amount", "sum"),
        weight=("coupon_weight", "sum"), weighted=("coupon_value", "sum"),
    )
    out["年初至今净融资"] = out["年初至今新发"] - out["年初至今到期"]
    out["一年内到期占比"] = 100 * out["未来12个月到期"] / out["存量余额"].replace(0, np.nan)
    out["加权票面"] = out.pop("weighted") / out.pop("weight").replace(0, np.nan)
    for col in extra_cols:
        if col in keys:
            continue
        # 一次性统计所有分组的众数。并列时按字段值升序选择。
        counts = df.groupby(keys + [col], dropna=False).size().reset_index(name="_n")
        top = counts.sort_values("_n", ascending=False, kind="stable").drop_duplicates(keys)
        out[col] = top.set_index(keys)[col]
    return out.reset_index().sort_values("存量余额", ascending=False, kind="stable")


def cross_market_candidates(raw: pd.DataFrame) -> pd.DataFrame:
    """同发行人、起息日、到期日和金额，且来自不同市场。仅供核对。"""
    keys = ["issuer", "value_date", "maturity_date", "issue_amount"]
    valid = raw.dropna(subset=keys)
    valid = valid[valid["issuer"].ne("") & valid["issue_amount"].gt(0)]
    candidates = valid.groupby(keys)["market"].transform("nunique").gt(1)
    return valid.loc[candidates, keys + ["market", "bond_code", "bond_name"]].sort_values(keys)


def monthly_flows(df: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp, asof: pd.Timestamp) -> pd.DataFrame:
    start = pd.Timestamp(start)
    end = pd.Timestamp(end)
    months = pd.period_range(start.to_period("M"), end.to_period("M"), freq="M")

    issued = (
        df[df["value_date"].notna() & (df["value_date"] >= start) & (df["value_date"] <= min(end, asof))]
        .assign(_month=lambda x: x["value_date"].dt.to_period("M"))
        .groupby("_month")["issue_amount"]
        .sum()
        .reindex(months, fill_value=0)
    )
    matured = (
        df[df["is_issued"] & (df["repay_date"] >= start) & (df["repay_date"] <= min(end, asof))]
        .assign(_month=lambda x: x["repay_date"].dt.to_period("M"))
        .groupby("_month")["issue_amount"]
        .sum()
        .reindex(months, fill_value=0)
    )

    out = pd.DataFrame(
        {
            "月份": months.to_timestamp(),
            "新发": issued.values,
            "到期": matured.values,
        }
    )
    scheduled = (
        df[df["is_issued"] & (df["repay_date"] > asof) & df["repay_date"].between(start, end)]
        .groupby(df["repay_date"].dt.to_period("M"))["issue_amount"].sum()
    )
    out["待到期"] = scheduled.reindex(months, fill_value=0).values
    out["净融资"] = out["新发"] - out["到期"]
    out.loc[out["月份"] > asof, "净融资"] = np.nan
    return out


def maturity_calendar(df: pd.DataFrame, asof: pd.Timestamp, months: int = 12) -> pd.DataFrame:
    end = asof + pd.DateOffset(months=months)
    periods = pd.period_range(asof.to_period("M"), end.to_period("M"), freq="M")
    matured = (
        df[df["is_issued"] & (df["repay_date"] > asof) & (df["repay_date"] <= end)]
        .assign(_month=lambda x: x["repay_date"].dt.to_period("M"))
        .groupby("_month")["issue_amount"]
        .sum()
        .reindex(periods, fill_value=0)
    )
    return pd.DataFrame({"月份": periods.to_timestamp(), "到期金额": matured.values})


def city_maturity_matrix(df: pd.DataFrame, asof: pd.Timestamp, months: int) -> tuple[pd.DataFrame, list[str]]:
    periods = pd.period_range(asof.to_period("M"), (asof + pd.DateOffset(months=months)).to_period("M"), freq="M")
    labels = [str(period) for period in periods]
    end = asof + pd.DateOffset(months=months)
    subset = df[df["is_issued"] & (df["repay_date"] > asof) & (df["repay_date"] <= end)].copy()
    if subset.empty:
        return pd.DataFrame(), labels
    subset["_month"] = subset["repay_date"].dt.to_period("M").astype(str)
    pivot = (
        subset.groupby(["province", "city", "_month"])["issue_amount"]
        .sum()
        .unstack("_month", fill_value=0.0)
        .reindex(columns=labels, fill_value=0.0)
    )
    pivot["合计"] = pivot.sum(axis=1)
    table = pivot.reset_index().rename(columns={"province": "省份", "city": "城市"})
    return table.sort_values("合计", ascending=False).reset_index(drop=True), labels


def underwriter_ranking(df: pd.DataFrame, split_mode: str) -> pd.DataFrame:
    lead = df[["bond_id", "issue_amount", "lead_underwriter"]].copy()
    lead["承销商"] = lead["lead_underwriter"].fillna("").str.split(r"[、,，;；/]")
    lead = lead.explode("承销商")
    lead["承销商"] = lead["承销商"].str.strip()
    lead = lead[~lead["承销商"].isin(["", "无", "nan"])]
    lead = lead.drop_duplicates(["bond_id", "承销商"])
    lead["n_lead"] = lead.groupby("bond_id")["承销商"].transform("nunique")
    lead["计入金额"] = lead["issue_amount"] / lead["n_lead"] if split_mode == "按家数均分" else lead["issue_amount"]
    lead_agg = (
        lead.groupby("承销商")
        .agg(主承债券只数=("bond_id", "nunique"), 主承金额=("计入金额", "sum"))
        .reset_index()
    )

    joint = df[["bond_id", "joint_underwriter"]].copy()
    joint["承销商"] = joint["joint_underwriter"].fillna("").str.split(r"[、,，;；/]")
    joint = joint.explode("承销商")
    joint["承销商"] = joint["承销商"].str.strip()
    joint = joint[~joint["承销商"].isin(["", "无", "nan"])]
    joint = joint.drop_duplicates(["bond_id", "承销商"])
    joint_agg = joint.groupby("承销商").agg(联席参与只数=("bond_id", "nunique")).reset_index()

    out = lead_agg.merge(joint_agg, on="承销商", how="outer").fillna(0)
    out["主承债券只数"] = out["主承债券只数"].astype(int)
    out["联席参与只数"] = out["联席参与只数"].astype(int)
    return out.sort_values(["主承金额", "主承债券只数"], ascending=False)
