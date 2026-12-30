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
    combined = combined.drop_duplicates(keys).copy()
    temporary = combined["债券代码"].str.startswith("CM")
    if temporary.any() and "债券简称" in combined:
        same_bond = ["发行人", "债券简称", "起息日", "到期日"]
        has_code = (~temporary).groupby([combined[c] for c in same_bond], dropna=False).transform("any")
        combined = combined[~(temporary & has_code)].copy()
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
