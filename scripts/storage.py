"""采集器共用的路径、历史快照合并和单文件原子写入。"""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import pandas as pd

APP_HOME = Path(os.environ.get("BOND_APP_HOME") or Path(__file__).resolve().parent.parent)
CACHE_DIR = Path(os.environ.get("BOND_CACHE_DIR") or APP_HOME / "scripts" / ".cache")


def merge_history(fresh: pd.DataFrame, path: Path, asof) -> pd.DataFrame:
    """保留未在本轮返回的历史券。缺失真实代码时按同一主体和简称关联临时代码。"""
    keys = ["债券代码", "发行人", "起息日"]
    frames = [fresh]
    if path.is_file():
        prior = pd.read_csv(path, encoding="utf-8-sig", dtype=str, keep_default_na=False)
        if prior["数据截止日"].max() > asof.isoformat():
            raise ValueError("已有数据更新，请用 --output 指定另一份历史快照")
        frames.append(prior)
    combined = pd.concat(frames, ignore_index=True)
    for col in keys:
        combined[col] = combined[col].fillna("").astype(str).str.strip()
    for column in ("发行规模(亿元)", "票面利率(%)"):
        if column in combined:
            field = combined[column].replace("", pd.NA)
            combined[column] = field.groupby([combined[k] for k in keys]).bfill()
    combined = combined.drop_duplicates(keys).copy()
    temporary = combined["债券代码"].str.startswith("CM")
    if temporary.any() and "债券简称" in combined:
        same_bond = ["发行人", "债券简称", "起息日", "到期日"]
        has_code = (~temporary).groupby([combined[c] for c in same_bond], dropna=False).transform("any")
        combined = combined[~(temporary & has_code)].copy()
    if "最后观测日" not in combined:
        combined["最后观测日"] = ""
    combined["最后观测日"] = combined["最后观测日"].replace("", pd.NA).fillna(combined["数据截止日"])
    combined["数据截止日"] = asof.isoformat()
    ordinary = combined["状态"].isin(["存续", "已到期"])
    expired = combined["到期日"].between("1900-01-01", asof.isoformat())
    combined.loc[ordinary, "状态"] = expired[ordinary].map({True: "已到期", False: "存续"})
    return combined


def write_csv(df: pd.DataFrame, path: Path) -> None:
    if df.empty:
        raise ValueError("空数据不能覆盖已有快照")
    path.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
    try:
        df.to_csv(temp, index=False, encoding="utf-8-sig")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def retain_history(fresh, path, asof):
    """交易所挂牌列表缺少的历史券继续保留，标记最后观测日期。"""
    if not path.exists():
        return fresh
    prior = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    if prior["数据截止日"].max() > asof.isoformat():
        raise ValueError("禁止倒退快照日期")
    all_rows = pd.concat([fresh, prior], ignore_index=True)
    all_rows["_venue"] = all_rows["数据来源"].str[:2]
    keys = ["_venue", "债券代码", "起息日", "发行人"]
    all_rows["发行规模(亿元)"] = all_rows["发行规模(亿元)"].replace("", pd.NA)
    all_rows["发行规模(亿元)"] = all_rows.groupby(keys, dropna=False)["发行规模(亿元)"].bfill()
    all_rows = all_rows.drop_duplicates(keys).drop(columns="_venue").copy()
    col = "最后观测日"
    if col not in all_rows:
        all_rows[col] = ""
    all_rows[col] = all_rows[col].fillna("").where(all_rows[col].fillna("").ne(""), all_rows["数据截止日"])
    all_rows["数据截止日"] = asof.isoformat()
    all_rows.loc[all_rows["状态"].eq("存续") & all_rows["到期日"].le(asof.isoformat()), "状态"] = "已到期"
    return all_rows


def details_needed(records, output_path, refresh=False):
    """已随快照分发的完整详情可直接复用，缺代码或规模的记录继续请求。"""
    if refresh or not output_path.exists():
        return records
    prior = pd.read_csv(output_path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    if "来源编号" not in prior:
        return records
    known = prior["债券代码"].ne("") & ~prior["债券代码"].str.startswith("CM")
    known &= pd.to_numeric(prior["发行规模(亿元)"], errors="coerce").gt(0)
    seen = set(prior.loc[known, "来源编号"])
    return [r for r in records if str(r["bondDefinedCode"]) not in seen]
