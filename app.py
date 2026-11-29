from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
DATA_PATH = BASE_DIR / "data" / "bonds_sample.csv"
REAL_DATA_PATH = BASE_DIR / "data" / "bonds_zhejiang_sse.csv"
NATIONAL_DATA_PATH = BASE_DIR / "data" / "bonds_exchange_all.csv"
MTN_DATA_PATH = BASE_DIR / "data" / "bonds_mtn.csv"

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
}

REQUIRED_COLUMNS = ["bond_code", "issuer", "city", "issue_amount", "value_date", "maturity_date"]

BLUE = "#2F6BFF"
ORANGE = "#F2994A"
GREEN = "#27AE60"
GRAY = "#6B7280"

st.set_page_config(page_title="城投债观察", layout="wide", initial_sidebar_state="expanded")
st.markdown(
    """
    <style>
    .block-container {padding-top: 1.6rem; padding-bottom: 2rem;}
    div[data-testid="stMetric"] {
        background: #F7F9FC;
        border: 1px solid #E5EAF2;
        border-radius: 12px;
        padding: 12px 16px;
    }
    div[data-testid="stMetric"] label,
    div[data-testid="stMetric"] [data-testid="stMetricLabel"],
    div[data-testid="stMetric"] [data-testid="stMetricValue"],
    div[data-testid="stMetric"] [data-testid="stMetricDelta"] {
        color: #1F2937 !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_data(show_spinner=False)
def load_bonds(
    file_bytes: bytes | None = None,
    builtin_path: str | None = None,
    extra_paths: tuple[str, ...] = (),
) -> pd.DataFrame:
    if file_bytes:
        raw = pd.read_csv(io.BytesIO(file_bytes), encoding="utf-8-sig")
    else:
        paths = [Path(builtin_path) if builtin_path else DATA_PATH]
        paths += [Path(path) for path in extra_paths]
        frames = [pd.read_csv(path, encoding="utf-8-sig") for path in paths if path.exists()]
        if not frames:
            raise ValueError("内置数据文件不存在")
        raw = pd.concat(frames, ignore_index=True) if len(frames) > 1 else frames[0]

    raw.columns = [str(c).strip() for c in raw.columns]
    raw = raw.rename(columns=COLUMN_MAP)

    missing = [c for c in REQUIRED_COLUMNS if c not in raw.columns]
    if missing:
        raise ValueError(f"缺少必要字段：{', '.join(missing)}")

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
            raw[col] = 0.0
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
        | raw["bond_type"].str.contains("定向工具", na=False)
        | raw["issue_method"].str.contains("定向", na=False)
    )
    raw["is_private_flag"] = raw["issue_method"].str.contains("私募", na=False)
    raw["is_urban_flag"] = raw["is_urban"].str.lower().isin(["是", "y", "1", "true"])
    raw["is_cny_flag"] = raw["currency"].str.upper().isin(["人民币", "CNY", "RMB"])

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
        mask = out["issuer"].str.contains(keyword, case=False, na=False) | out["group_name"].str.contains(
            keyword, case=False, na=False
        )
        out = out[mask]
    return out


def status_asof(row: pd.Series, asof: pd.Timestamp, basis: str) -> str:
    status = str(row.get("status", "")).strip()
    repay_date = row.get("repay_date")
    if pd.notna(repay_date) and repay_date <= asof:
        if status in {"提前兑付", "已回售"}:
            return status
        return "已到期"
    if status in {"违约", "展期"}:
        return status
    put_date = row.get("put_date")
    if basis.startswith("回售") and pd.notna(put_date) and put_date <= asof:
        return "已回售"
    return "存续"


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

    out["status_display"] = out.apply(lambda row: status_asof(row, asof, basis), axis=1)
    return out


def mode_or_first(series: pd.Series) -> str:
    values = series.dropna().astype(str)
    values = values[values.ne("")]
    if values.empty:
        return "未分类"
    mode = values.mode()
    return mode.iat[0] if not mode.empty else values.iat[0]


def summarize_by(
    df: pd.DataFrame,
    key_col: str,
    extra_cols: tuple[str, ...] = (),
) -> pd.DataFrame:
    rows: list[dict] = []
    for key, group in df.groupby(key_col, dropna=False):
        outstanding = float(group["outstanding_asof"].sum())
        coupon = (
            float((group["coupon"] * group["outstanding_asof"]).sum() / outstanding)
            if outstanding > 0
            else 0.0
        )
        row = {
            key_col: key if pd.notna(key) and str(key).strip() else "未分类",
            "发行人数": int(group["issuer"].nunique()),
            "存续债券只数": int(group["is_outstanding"].sum()),
            "存量余额": outstanding,
            "未来12个月到期": float(group["future_12m_amount"].sum()),
            "年初至今新发": float(group["ytd_new_amount"].sum()),
            "年初至今到期": float(group["ytd_mat_amount"].sum()),
            "年初至今净融资": float(group["ytd_new_amount"].sum() - group["ytd_mat_amount"].sum()),
            "加权票面": coupon,
        }
        for col in extra_cols:
            row[col] = mode_or_first(group[col])
        rows.append(row)

    if not rows:
        return pd.DataFrame()
    out = pd.DataFrame(rows)
    out["发行人数"] = out["发行人数"].astype(int)
    out["存续债券只数"] = out["存续债券只数"].astype(int)
    return out.sort_values("存量余额", ascending=False)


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
        df[df["repay_date"].notna() & (df["repay_date"] >= start) & (df["repay_date"] <= end)]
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
    out["净融资"] = out["新发"] - out["到期"]
    out.loc[out["月份"] > asof, "净融资"] = np.nan
    return out


def maturity_calendar(df: pd.DataFrame, asof: pd.Timestamp, months: int = 12) -> pd.DataFrame:
    end = asof + pd.DateOffset(months=months)
    periods = pd.period_range(asof.to_period("M"), end.to_period("M"), freq="M")
    matured = (
        df[df["repay_date"].notna() & (df["repay_date"] > asof) & (df["repay_date"] <= end)]
        .assign(_month=lambda x: x["repay_date"].dt.to_period("M"))
        .groupby("_month")["issue_amount"]
        .sum()
        .reindex(periods, fill_value=0)
    )
    return pd.DataFrame({"月份": periods.to_timestamp(), "到期金额": matured.values})


def city_maturity_matrix(df: pd.DataFrame, asof: pd.Timestamp, months: int) -> tuple[pd.DataFrame, list[str]]:
    periods = pd.period_range(asof.to_period("M"), periods=months, freq="M")
    labels = [str(period) for period in periods]
    end = periods[-1].end_time.normalize()
    subset = df[df["repay_date"].notna() & (df["repay_date"] > asof) & (df["repay_date"] <= end)].copy()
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


def style_fig(fig: go.Figure, height: int = 380, title: str | None = None) -> go.Figure:
    fig.update_layout(
        height=height,
        title=title,
        margin=dict(l=10, r=10, t=50 if title else 20, b=10),
        font=dict(family="Microsoft YaHei, SimHei, sans-serif", size=12, color="#1F2937"),
        title_font=dict(color="#1F2937", size=15),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, font=dict(color="#1F2937")),
        plot_bgcolor="white",
        paper_bgcolor="white",
        hovermode="x unified",
        hoverlabel=dict(font=dict(color="#1F2937"), bgcolor="white", bordercolor="#E5EAF2"),
    )
    fig.update_xaxes(showgrid=False, tickfont=dict(color="#1F2937"), title_font=dict(color="#1F2937"))
    fig.update_yaxes(
        gridcolor="#E8ECF2", zeroline=False, tickfont=dict(color="#1F2937"), title_font=dict(color="#1F2937")
    )
    return fig


def flow_chart(flows: pd.DataFrame, asof: pd.Timestamp, title: str) -> go.Figure:
    fig = go.Figure()
    fig.add_trace(go.Bar(x=flows["月份"], y=flows["新发"], name="新发", marker_color=BLUE))
    fig.add_trace(go.Bar(x=flows["月份"], y=flows["到期"], name="到期", marker_color=ORANGE))
    fig.add_trace(
        go.Scatter(
            x=flows["月份"],
            y=flows["净融资"],
            name="净融资",
            mode="lines+markers",
            line=dict(color="#1F2937", width=2),
            marker=dict(size=4),
            connectgaps=False,
        )
    )
    fig.add_vline(x=asof, line_dash="dash", line_color="#9CA3AF")
    fig.add_annotation(
        x=asof,
        y=1,
        yref="paper",
        text="数据截止日",
        showarrow=False,
        font=dict(size=11, color=GRAY),
        xanchor="left",
    )
    fig.update_layout(barmode="group")
    fig.update_xaxes(tickformat="%Y-%m", tickangle=-45)
    fig.update_yaxes(title_text="亿元")
    return style_fig(fig, height=400, title=title)


def calendar_chart(calendar: pd.DataFrame, title: str) -> go.Figure:
    fig = go.Figure(
        go.Bar(
            x=calendar["月份"],
            y=calendar["到期金额"],
            marker_color=ORANGE,
            text=calendar["到期金额"],
            texttemplate="%{text:.1f}",
            textposition="outside",
        )
    )
    fig.update_xaxes(tickformat="%Y-%m", tickangle=-45)
    fig.update_yaxes(title_text="亿元")
    return style_fig(fig, height=340, title=title)


def underwriter_ranking(df: pd.DataFrame, split_mode: str) -> pd.DataFrame:
    lead = df[["bond_code", "issue_amount", "lead_underwriter"]].copy()
    lead["承销商"] = lead["lead_underwriter"].fillna("").str.split(r"[、,，;；/]")
    lead = lead.explode("承销商")
    lead["承销商"] = lead["承销商"].str.strip()
    lead = lead[~lead["承销商"].isin(["", "无", "nan"])]
    lead = lead.drop_duplicates(["bond_code", "承销商"])
    lead["n_lead"] = lead.groupby("bond_code")["承销商"].transform("nunique")
    lead["计入金额"] = lead["issue_amount"] / lead["n_lead"] if split_mode == "按家数均分" else lead["issue_amount"]
    lead_agg = (
        lead.groupby("承销商")
        .agg(主承债券只数=("bond_code", "nunique"), 主承金额=("计入金额", "sum"))
        .reset_index()
    )

    joint = df[["bond_code", "joint_underwriter"]].copy()
    joint["承销商"] = joint["joint_underwriter"].fillna("").str.split(r"[、,，;；/]")
    joint = joint.explode("承销商")
    joint["承销商"] = joint["承销商"].str.strip()
    joint = joint[~joint["承销商"].isin(["", "无", "nan"])]
    joint = joint.drop_duplicates(["bond_code", "承销商"])
    joint_agg = joint.groupby("承销商").agg(联席参与只数=("bond_code", "nunique")).reset_index()

    out = lead_agg.merge(joint_agg, on="承销商", how="outer").fillna(0)
    out["主承债券只数"] = out["主承债券只数"].astype(int)
    out["联席参与只数"] = out["联席参与只数"].astype(int)
    return out.sort_values(["主承金额", "主承债券只数"], ascending=False)


def number_col(label: str, fmt: str = "%.1f"):
    return st.column_config.NumberColumn(label, format=fmt)


def text_col(label: str):
    return st.column_config.TextColumn(label)


def date_col(label: str):
    return st.column_config.DateColumn(label, format="YYYY-MM-DD")


st.sidebar.title("数据与口径")
HAS_MTN = MTN_DATA_PATH.exists() and MTN_DATA_PATH.stat().st_size > 1000
data_options = []
if NATIONAL_DATA_PATH.exists():
    data_options.append("全国数据（交易所 + 银行间中票）" if HAS_MTN else "全国交易所债券（上交所+深交所）")
if REAL_DATA_PATH.exists():
    data_options.append("浙江真实数据（上交所）")
data_options.append("内置示例（虚构）")
data_choice = st.sidebar.radio("内置数据源", data_options, index=0)
if data_choice.startswith("全国") and NATIONAL_DATA_PATH.exists():
    builtin_path = NATIONAL_DATA_PATH
elif data_choice.startswith("浙江") and REAL_DATA_PATH.exists():
    builtin_path = REAL_DATA_PATH
else:
    builtin_path = DATA_PATH

uploaded = st.sidebar.file_uploader("上传债券 CSV", type=["csv"], help="列名可参考“数据说明”页的模板；上传后优先生效")
try:
    file_bytes = uploaded.getvalue() if uploaded else None
    extra_paths = (str(MTN_DATA_PATH),) if (not uploaded and builtin_path == NATIONAL_DATA_PATH and HAS_MTN) else ()
    raw = load_bonds(file_bytes, str(builtin_path), extra_paths)
except Exception as exc:
    st.error(f"数据读取失败：{exc}")
    st.stop()

is_sample = raw["data_source"].str.contains("示例", na=False).any()
is_real = bool(raw["data_source"].str.contains("证券交易所", na=False).any())
is_national = bool(raw["data_source"].str.contains("深圳证券交易所|中国货币网", na=False, regex=True).any())

if uploaded:
    st.sidebar.caption(f"当前数据：{uploaded.name}")
else:
    st.sidebar.caption(f"当前数据：{data_choice}")

all_dates = pd.concat([raw["value_date"], raw["maturity_date"], raw["actual_repayment_date"]]).dropna()
min_asof = all_dates.min().date() if not all_dates.empty else pd.Timestamp("2020-01-01").date()
max_asof = raw["data_asof"].max().date()
if max_asof < min_asof:
    max_asof = min_asof

asof_date = st.sidebar.date_input("数据截止日", value=max_asof, min_value=min_asof, max_value=max_asof)
asof = pd.Timestamp(asof_date)

st.sidebar.divider()
st.sidebar.subheader("标债口径")
only_urban = st.sidebar.checkbox("仅城投主体", value=True)
include_ppn = st.sidebar.checkbox("包含 PPN / 定向工具", value=False)
include_private = st.sidebar.checkbox("包含私募公司债", value=False)
include_non_cny = st.sidebar.checkbox("包含非人民币债券", value=False)
st.sidebar.caption("默认按公开标债口径，PPN 与私募单列；非人民币债券需自行折算为亿元。")

st.sidebar.divider()
st.sidebar.subheader("分析口径")
basis = st.sidebar.radio("到期口径", ["到期日", "回售行权日（保守）"], index=0)
entity_mode = st.sidebar.radio("主体汇总口径", ["发行人", "集团合并"], index=0)

st.sidebar.divider()
st.sidebar.subheader("筛选")
province_options = sorted(raw.loc[raw["province"].ne(""), "province"].unique().tolist())
selected_provinces = st.sidebar.multiselect("省份", province_options, default=[], help="不选表示全部")
city_pool = raw if not selected_provinces else raw[raw["province"].isin(selected_provinces)]
city_options = sorted(city_pool.loc[city_pool["city"].ne(""), "city"].unique().tolist())
level_options = sorted(raw.loc[raw["level"].ne(""), "level"].unique().tolist())
type_options = sorted(raw.loc[raw["bond_type"].ne(""), "bond_type"].unique().tolist())
rating_options = sorted(raw.loc[raw["issuer_rating"].ne(""), "issuer_rating"].unique().tolist())

selected_cities = st.sidebar.multiselect("城市", city_options, default=[], help="不选表示全部")
selected_levels = st.sidebar.multiselect("行政层级", level_options, default=[], help="不选表示全部")
selected_types = st.sidebar.multiselect("债券类型", type_options, default=[], help="不选表示全部")
selected_ratings = st.sidebar.multiselect("主体评级", rating_options, default=[], help="不选表示全部")
keyword = st.sidebar.text_input("主体名称包含", placeholder="如：杭州")

st.sidebar.divider()
st.sidebar.caption("城投债观察 · 制作 孙海天 · sunhaitian@zju.edu.cn")

scoped = apply_scope(
    raw,
    only_urban=only_urban,
    include_ppn=include_ppn,
    include_private=include_private,
    include_non_cny=include_non_cny,
    provinces=selected_provinces,
    cities=selected_cities,
    levels=selected_levels,
    types=selected_types,
    ratings=selected_ratings,
    keyword=keyword,
)

st.title("城投债观察")
data_label = "上传数据" if uploaded else data_choice
st.caption(
    f"本地离线分析工具 · {data_label} · 城市 / 主体 / 发行承销三视图 · "
    f"数据截止日 {asof:%Y-%m-%d}"
)

if is_sample:
    st.warning(
        "当前加载的是示例数据（发行人名称、债券代码、承销金额均为虚构），仅用于验证页面和口径，"
        "不代表真实债券。请在左侧切换为真实数据或上传自己的 CSV。"
    )
if is_national:
    if HAS_MTN:
        st.info(
            "当前为全国真实数据：上交所、深交所公司债/企业债 + 银行间中期票据（MTN），"
            "按发行人名称关键词 + 注册地行政区划初筛城投，需人工复核。不含短融、超短融、PPN（定向工具）与境外债。"
            "深交所仅含当前挂牌债券；深交所与中票不披露主承销商和评级，所以承销排行与评级仅覆盖上交所。"
        )
    else:
        st.info(
            "当前为全国交易所真实数据：上交所（公开发行 + 非公开发行公司债/企业债）与深交所（挂牌公司债，含私募），"
            "按发行人名称关键词 + 注册地行政区划初筛城投，需人工复核。不含银行间中票、短融、PPN，也不含境外债。"
            "深交所列表仅含当前挂牌债券，且不披露主承销商与评级，因此承销排行与评级覆盖偏向上交所。"
        )
    st.caption(
        "提示：交易所数据中约七成是私募公司债，默认口径未纳入；中票均为公募。"
        "部分债券未披露发行规模，金额按空值处理，只计入只数、不计入金额。"
    )
elif is_real:
    st.info(
        "当前为浙江真实数据：来自上海证券交易所债券信息平台公开披露，覆盖在上交所发行/挂牌的"
        "公司债券与企业债券（含私募）。不含银行间中票、短融、PPN，也不含深交所债券。"
        "城投名单按发行人名称关键词初筛，需人工复核；主体评级未采集，表中的评级为债项评级；"
        "约 180 只债券未披露发行规模，金额按空值处理。"
    )
    st.caption(
        "提示：真实数据中约八成是私募公司债，默认口径未纳入；勾选左侧“包含私募公司债”可查看全量。"
    )

if scoped.empty:
    st.info("当前筛选条件下没有债券，请调整侧边栏筛选或上传数据。")
    st.stop()

df = prepare_metrics(scoped, asof, basis, entity_mode)
df = df[df["is_issued"]].copy()

if df.empty:
    st.info("截止日之前没有已起息债券，请调整数据截止日或上传数据。")
    st.stop()

total_outstanding = float(df["outstanding_asof"].sum())
total_future_12m = float(df["future_12m_amount"].sum())
total_ytd_new = float(df["ytd_new_amount"].sum())
total_ytd_mat = float(df["ytd_mat_amount"].sum())
total_ytd_net = total_ytd_new - total_ytd_mat

k1, k2, k3, k4 = st.columns(4)
k1.metric("存量余额", f"{total_outstanding:,.1f} 亿元")
k2.metric("未来 12 个月到期", f"{total_future_12m:,.1f} 亿元")
k3.metric("年初至今净融资", f"{total_ytd_net:,.1f} 亿元")
k4.metric("覆盖主体", f"{df['issuer'].nunique()} 家")

st.caption(
    f"筛选后：债券 {len(df)} 只 · 发行主体 {df['issuer'].nunique()} 家 · "
    f"省份 {df['province'].nunique()} 个 · 城市 {df['city'].nunique()} 个 · "
    f"年初至今新发 {total_ytd_new:,.1f} 亿元 / 到期 {total_ytd_mat:,.1f} 亿元"
)
st.caption("默认口径已剔除 PPN 与私募公司债，可在左侧勾选纳入。")

tab_city, tab_maturity, tab_issuer, tab_issue, tab_data = st.tabs(
    ["城市全景", "到期日历", "主体全景", "发行与承销", "数据说明"]
)

with tab_city:
    st.subheader("城市全景")
    st.caption("按发行人注册地归集；点击表头可排序。")

    city_summary = summarize_by(df, "city", extra_cols=("province",)).rename(
        columns={"city": "城市", "province": "省份", "发行人数": "主体数"}
    )
    city_columns = ["省份", "城市", "主体数", "存续债券只数", "存量余额", "未来12个月到期", "年初至今新发", "年初至今到期", "年初至今净融资", "加权票面"]
    city_summary = city_summary[city_columns]

    left, right = st.columns([1.15, 1])
    with left:
        st.dataframe(
            city_summary,
            width="stretch",
            hide_index=True,
            height=min(560, 38 * len(city_summary) + 40),
            column_config={
                "省份": text_col("省份"),
                "城市": text_col("城市"),
                "主体数": number_col("主体数", "%d"),
                "存续债券只数": number_col("存续债券只数", "%d"),
                "存量余额": number_col("存量余额(亿元)"),
                "未来12个月到期": number_col("未来12个月到期(亿元)"),
                "年初至今新发": number_col("年初至今新发(亿元)"),
                "年初至今到期": number_col("年初至今到期(亿元)"),
                "年初至今净融资": number_col("年初至今净融资(亿元)"),
                "加权票面": number_col("加权票面(%)", "%.2f"),
            },
        )
    with right:
        top = city_summary.head(10).sort_values("存量余额")
        fig = go.Figure()
        fig.add_trace(go.Bar(y=top["城市"], x=top["存量余额"], name="存量余额", orientation="h", marker_color=BLUE))
        fig.add_trace(
            go.Bar(y=top["城市"], x=top["未来12个月到期"], name="未来12个月到期", orientation="h", marker_color=ORANGE)
        )
        fig.update_layout(barmode="group")
        fig.update_xaxes(title_text="亿元")
        st.plotly_chart(style_fig(fig, height=420, title="城市存量与未来 12 个月到期"), width="stretch")

    st.divider()
    selected_city = st.selectbox("下钻城市", city_summary["城市"].tolist(), key="city_drill")
    city_df = df[df["city"] == selected_city]

    district_summary = summarize_by(city_df, "district").rename(columns={"district": "区县", "发行人数": "主体数"})
    if not district_summary.empty:
        district_summary = district_summary[["区县", "主体数", "存续债券只数", "存量余额", "未来12个月到期", "年初至今净融资", "加权票面"]]

    left, right = st.columns([1, 1.2])
    with left:
        st.markdown(f"**{selected_city} 区县分布**")
        if district_summary.empty:
            st.info("该城市暂无区县数据。")
        else:
            st.dataframe(
                district_summary,
                width="stretch",
                hide_index=True,
                height=min(420, 38 * len(district_summary) + 40),
                column_config={
                    "区县": text_col("区县"),
                    "主体数": number_col("主体数", "%d"),
                    "存续债券只数": number_col("存续债券只数", "%d"),
                    "存量余额": number_col("存量余额(亿元)"),
                    "未来12个月到期": number_col("未来12个月到期(亿元)"),
                    "年初至今净融资": number_col("年初至今净融资(亿元)"),
                    "加权票面": number_col("加权票面(%)", "%.2f"),
                },
            )
    with right:
        city_start = max(df["value_date"].min(), asof - pd.DateOffset(months=24))
        if pd.isna(city_start):
            city_start = asof - pd.DateOffset(months=24)
        flows = monthly_flows(city_df, city_start, asof + pd.DateOffset(months=12), asof)
        st.plotly_chart(flow_chart(flows, asof, f"{selected_city} 月度新发与到期"), width="stretch")

    calendar = maturity_calendar(city_df, asof)
    st.plotly_chart(calendar_chart(calendar, f"{selected_city} 未来 12 个月到期日历"), width="stretch")

with tab_maturity:
    st.subheader("城市 × 月度到期日历")
    st.caption(
        "按发行人注册地归集，金额为到期规模（按发行规模近似，到期一次性还本）；"
        "口径与左侧“到期口径”一致，切换为回售行权日会重新归月。"
        "默认剔除私募公司债，需要全量请在左侧勾选“包含私募公司债”。"
    )
    span_label = st.radio(
        "时间区间", ["未来 12 个月", "未来 24 个月", "未来 36 个月"], index=1, horizontal=True, key="maturity_span"
    )
    span_months = {"未来 12 个月": 12, "未来 24 个月": 24, "未来 36 个月": 36}[span_label]

    matrix, month_labels = city_maturity_matrix(df, asof, span_months)
    if matrix.empty:
        st.info("所选区间内没有到期债券。")
    else:
        for column in month_labels + ["合计"]:
            matrix[column] = pd.to_numeric(matrix[column], errors="coerce").fillna(0.0)
        total_row = {column: matrix[column].sum() for column in month_labels + ["合计"]}
        total_row.update({"省份": "合计", "城市": ""})
        display = pd.concat([matrix, pd.DataFrame([total_row])], ignore_index=True)

        st.dataframe(
            display,
            width="stretch",
            hide_index=True,
            height=min(620, 38 * len(display) + 40),
            column_config={
                "省份": text_col("省份"),
                "城市": text_col("城市"),
                **{label: number_col(label) for label in month_labels},
                "合计": number_col("合计"),
            },
        )
        st.caption(
            f"共 {len(matrix)} 个城市 · {span_label}到期合计 {matrix['合计'].sum():,.1f} 亿元；"
            "空白/0 表示该月无到期。表格可直接按列排序，也可下载后做透视。"
        )
        st.download_button(
            "下载到期日历 CSV",
            data=matrix.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"城市月度到期日历_{asof:%Y%m%d}_sunhaitian.csv",
            mime="text/csv",
        )

        st.divider()
        top = matrix.head(30)
        heat = go.Figure(
            go.Heatmap(
                z=top[month_labels].to_numpy(),
                x=month_labels,
                y=top["城市"],
                colorscale="Blues",
                hovertemplate="%{y}<br>%{x}<br>%{z:,.1f} 亿元<extra></extra>",
                colorbar=dict(
                    title=dict(text="亿元", font=dict(color="#1F2937")),
                    tickfont=dict(color="#1F2937"),
                ),
                textfont=dict(color="#1F2937"),
            )
        )
        heat.update_layout(yaxis=dict(autorange="reversed"))
        heat.update_xaxes(tickangle=-60)
        st.plotly_chart(
            style_fig(heat, height=max(460, 24 * len(top)), title="到期热力图（金额前 30 城市）"), width="stretch"
        )

with tab_issuer:
    st.subheader("主体全景")
    if entity_mode == "集团合并":
        st.caption("集团口径：按“所属集团”合并，城市/层级/评级取集团内出现次数最多的值。")
    else:
        st.caption("发行人口径：按债券发行人逐家汇总；点击表头可排序。")

    entity_summary = summarize_by(df, "entity", extra_cols=("city", "district", "level", "issuer_rating")).rename(
        columns={
            "entity": "主体",
            "city": "城市",
            "district": "区县",
            "level": "行政层级",
            "issuer_rating": "主体评级",
        }
    )
    entity_columns = [
        "主体",
        "城市",
        "区县",
        "行政层级",
        "主体评级",
    ]
    if entity_mode == "集团合并":
        entity_columns.append("发行人数")
    entity_columns += [
        "存续债券只数",
        "存量余额",
        "未来12个月到期",
        "年初至今新发",
        "年初至今到期",
        "年初至今净融资",
        "加权票面",
    ]
    entity_summary = entity_summary[entity_columns]

    st.dataframe(
        entity_summary,
        width="stretch",
        hide_index=True,
        height=min(600, 38 * len(entity_summary) + 40),
        column_config={
            "主体": text_col("主体"),
            "城市": text_col("城市"),
            "区县": text_col("区县"),
            "行政层级": text_col("行政层级"),
            "主体评级": text_col("主体评级"),
            "发行人数": number_col("发行人数", "%d"),
            "存续债券只数": number_col("存续债券只数", "%d"),
            "存量余额": number_col("存量余额(亿元)"),
            "未来12个月到期": number_col("未来12个月到期(亿元)"),
            "年初至今新发": number_col("年初至今新发(亿元)"),
            "年初至今到期": number_col("年初至今到期(亿元)"),
            "年初至今净融资": number_col("年初至今净融资(亿元)"),
            "加权票面": number_col("加权票面(%)", "%.2f"),
        },
    )

    st.divider()
    selected_entity = st.selectbox("选择主体查看债券明细", entity_summary["主体"].tolist(), key="entity_select")
    detail = df[df["entity"] == selected_entity].copy()
    detail = detail.sort_values(["repay_date", "maturity_date"], na_position="last")

    detail_outstanding = float(detail["outstanding_asof"].sum())
    detail_future = float(detail["future_12m_amount"].sum())
    detail_net = float(detail["ytd_new_amount"].sum() - detail["ytd_mat_amount"].sum())
    detail_coupon = (
        float((detail["coupon"] * detail["outstanding_asof"]).sum() / detail_outstanding)
        if detail_outstanding > 0
        else 0.0
    )

    d1, d2, d3, d4 = st.columns(4)
    d1.metric("存量余额", f"{detail_outstanding:,.1f} 亿元")
    d2.metric("未来 12 个月到期", f"{detail_future:,.1f} 亿元")
    d3.metric("年初至今净融资", f"{detail_net:,.1f} 亿元")
    d4.metric("加权票面", f"{detail_coupon:.2f}%")

    if entity_mode == "集团合并" and detail["issuer"].nunique() > 1:
        st.caption("集团内发行人：" + "、".join(sorted(detail["issuer"].unique())))

    detail_view = detail[
        [
            "bond_name",
            "issuer",
            "city",
            "district",
            "bond_type",
            "issue_method",
            "issue_amount",
            "outstanding_asof",
            "coupon",
            "value_date",
            "maturity_date",
            "put_date",
            "lead_underwriter",
            "joint_underwriter",
            "guarantor",
            "issuer_rating",
            "bond_rating",
            "status_display",
        ]
    ].rename(
        columns={
            "bond_name": "债券简称",
            "issuer": "发行人",
            "city": "城市",
            "district": "区县",
            "bond_type": "债券类型",
            "issue_method": "发行方式",
            "issue_amount": "发行规模(亿元)",
            "outstanding_asof": "存量余额(亿元)",
            "coupon": "票面利率(%)",
            "value_date": "起息日",
            "maturity_date": "到期日",
            "put_date": "回售日",
            "lead_underwriter": "主承销商",
            "joint_underwriter": "联席承销商",
            "guarantor": "担保人",
            "issuer_rating": "主体评级",
            "bond_rating": "债项评级",
            "status_display": "状态",
        }
    )

    st.dataframe(
        detail_view,
        width="stretch",
        hide_index=True,
        height=min(520, 38 * len(detail_view) + 40),
        column_config={
            "发行规模(亿元)": number_col("发行规模(亿元)"),
            "存量余额(亿元)": number_col("存量余额(亿元)"),
            "票面利率(%)": number_col("票面利率(%)", "%.2f"),
            "起息日": date_col("起息日"),
            "到期日": date_col("到期日"),
            "回售日": date_col("回售日"),
        },
    )

    calendar = maturity_calendar(detail, asof)
    st.plotly_chart(calendar_chart(calendar, f"{selected_entity} 未来 12 个月到期日历"), width="stretch")

with tab_issue:
    st.subheader("发行与承销")
    range_option = st.radio(
        "统计区间",
        ["近 12 个月", "近 24 个月", "年初至今", "全部"],
        index=1,
        horizontal=True,
        key="issue_range",
    )
    if range_option == "近 12 个月":
        range_start = asof - pd.DateOffset(months=12)
    elif range_option == "近 24 个月":
        range_start = asof - pd.DateOffset(months=24)
    elif range_option == "年初至今":
        range_start = pd.Timestamp(year=asof.year, month=1, day=1)
    else:
        candidates = pd.concat([df["value_date"], df["repay_date"]]).dropna()
        range_start = candidates.min() if not candidates.empty else asof - pd.DateOffset(years=3)

    flows = monthly_flows(df, range_start, asof + pd.DateOffset(months=12), asof)
    st.plotly_chart(flow_chart(flows, asof, "月度新发、到期与净融资"), width="stretch")

    actual = flows[flows["月份"] <= asof].copy()
    if not actual.empty:
        actual["累计净融资"] = actual["净融资"].cumsum()
        fig = go.Figure(
            go.Scatter(
                x=actual["月份"],
                y=actual["累计净融资"],
                mode="lines",
                line=dict(color=GREEN, width=2.5),
                fill="tozeroy",
                fillcolor="rgba(39, 174, 96, 0.12)",
                name="累计净融资",
            )
        )
        fig.update_xaxes(tickformat="%Y-%m", tickangle=-45)
        fig.update_yaxes(title_text="亿元")
        st.plotly_chart(style_fig(fig, height=320, title="区间累计净融资"), width="stretch")

    calendar = maturity_calendar(df, asof)
    st.plotly_chart(calendar_chart(calendar, "未来 12 个月到期日历"), width="stretch")

    st.subheader("未来 12 个月到期明细")
    st.caption("到期/行权日按当前到期口径；存在实际兑付日的，优先显示实际兑付日。")
    future_detail = df[
        (df["repay_date"] > asof) & (df["repay_date"] <= asof + pd.DateOffset(months=12))
    ].copy()
    if future_detail.empty:
        st.info("未来 12 个月没有到期债券。")
    else:
        future_detail["月份"] = future_detail["repay_date"].dt.to_period("M").astype(str)
        future_view = future_detail[
            [
                "月份",
                "bond_name",
                "issuer",
                "city",
                "bond_type",
                "repay_date",
                "outstanding_asof",
                "coupon",
                "lead_underwriter",
                "status_display",
            ]
        ].rename(
            columns={
                "bond_name": "债券简称",
                "issuer": "发行人",
                "city": "城市",
                "bond_type": "债券类型",
                "repay_date": "到期/行权日",
                "outstanding_asof": "存量余额(亿元)",
                "coupon": "票面利率(%)",
                "lead_underwriter": "主承销商",
                "status_display": "状态",
            }
        )
        st.dataframe(
            future_view.sort_values(["到期/行权日", "发行人"]),
            width="stretch",
            hide_index=True,
            height=min(420, 38 * len(future_view) + 40),
            column_config={
                "到期/行权日": date_col("到期/行权日"),
                "存量余额(亿元)": number_col("存量余额(亿元)"),
                "票面利率(%)": number_col("票面利率(%)", "%.2f"),
            },
        )

    st.divider()
    st.subheader("承销商排行")
    uw_range = st.radio(
        "承销统计区间",
        ["近 12 个月", "年初至今", "全部"],
        index=0,
        horizontal=True,
        key="uw_range",
    )
    if uw_range == "近 12 个月":
        uw_start = asof - pd.DateOffset(months=12)
    elif uw_range == "年初至今":
        uw_start = pd.Timestamp(year=asof.year, month=1, day=1)
    else:
        uw_start = df["value_date"].min() if df["value_date"].notna().any() else asof - pd.DateOffset(years=3)

    uw_df = df[(df["value_date"] >= uw_start) & (df["value_date"] <= asof)]
    if uw_df.empty:
        st.info("该区间没有新发债券。")
    else:
        split_mode = st.radio(
            "联合主承金额口径",
            ["全额计入每家", "按家数均分"],
            horizontal=True,
            key="uw_split",
        )
        st.caption("主承金额按发行规模统计；全额计入每家时，联合主承会导致金额重复。联席承销只统计参与只数。")
        ranking = underwriter_ranking(uw_df, split_mode)
        left, right = st.columns([1, 1.25])
        with left:
            st.dataframe(
                ranking.head(20),
                width="stretch",
                hide_index=True,
                height=min(520, 38 * min(len(ranking), 20) + 40),
                column_config={
                    "承销商": text_col("承销商"),
                    "主承债券只数": number_col("主承债券只数", "%d"),
                    "主承金额": number_col("主承金额(亿元)"),
                    "联席参与只数": number_col("联席参与只数", "%d"),
                },
            )
        with right:
            chart_df = ranking.head(15).sort_values("主承金额")
            fig = go.Figure(
                go.Bar(
                    y=chart_df["承销商"],
                    x=chart_df["主承金额"],
                    orientation="h",
                    marker_color=BLUE,
                    text=chart_df["主承金额"],
                    texttemplate="%{text:.1f}",
                    textposition="outside",
                )
            )
            fig.update_xaxes(title_text="亿元")
            st.plotly_chart(style_fig(fig, height=480, title="主承销商金额排行"), width="stretch")

    st.divider()
    st.subheader("发行结构")
    st.caption(f"按承销统计区间：{uw_range}")
    type_df = uw_df if not uw_df.empty else df[df["value_date"] <= asof]
    left, right = st.columns(2)
    with left:
        if type_df.empty:
            st.info("暂无可统计的新发债券。")
        else:
            type_summary = (
                type_df.groupby("bond_type")
                .agg(发行只数=("bond_code", "nunique"), 发行规模=("issue_amount", "sum"))
                .reset_index()
                .sort_values("发行规模", ascending=False)
            )
            fig = px.pie(
                type_summary,
                names="bond_type",
                values="发行规模",
                hole=0.45,
                color_discrete_sequence=[BLUE, ORANGE, GREEN, "#9B51E0", "#56CCF2", "#F2C94C", "#BDBDBD"],
            )
            fig.update_traces(textinfo="percent+label")
            st.plotly_chart(style_fig(fig, height=380, title="债券类型发行规模占比"), width="stretch")
    with right:
        outstanding = df[df["outstanding_asof"] > 0]
        if outstanding.empty:
            st.info("暂无存量债券。")
        else:
            fig = px.histogram(
                outstanding,
                x="coupon",
                nbins=12,
                color_discrete_sequence=[BLUE],
                labels={"coupon": "票面利率(%)", "count": "只数"},
            )
            fig.update_yaxes(title_text="只数")
            st.plotly_chart(style_fig(fig, height=380, title="存量债券票面利率分布"), width="stretch")

    st.divider()
    st.subheader("区间新发明细")
    new_detail = df[(df["value_date"] >= range_start) & (df["value_date"] <= asof)].copy()
    if new_detail.empty:
        st.info("该区间没有新发债券。")
    else:
        new_detail["月份"] = new_detail["value_date"].dt.to_period("M").astype(str)
        new_view = new_detail[
            [
                "月份",
                "bond_name",
                "issuer",
                "city",
                "bond_type",
                "issue_amount",
                "coupon",
                "value_date",
                "maturity_date",
                "lead_underwriter",
                "joint_underwriter",
                "status_display",
            ]
        ].rename(
            columns={
                "bond_name": "债券简称",
                "issuer": "发行人",
                "city": "城市",
                "bond_type": "债券类型",
                "issue_amount": "发行规模(亿元)",
                "coupon": "票面利率(%)",
                "value_date": "起息日",
                "maturity_date": "到期日",
                "lead_underwriter": "主承销商",
                "joint_underwriter": "联席承销商",
                "status_display": "状态",
            }
        )
        st.dataframe(
            new_view.sort_values(["起息日", "发行人"]),
            width="stretch",
            hide_index=True,
            height=min(480, 38 * len(new_view) + 40),
            column_config={
                "发行规模(亿元)": number_col("发行规模(亿元)"),
                "票面利率(%)": number_col("票面利率(%)", "%.2f"),
                "起息日": date_col("起息日"),
                "到期日": date_col("到期日"),
            },
        )

with tab_data:
    st.subheader("数据说明与口径")
    st.markdown(
        "这一页用于检查数据质量和统一计算口径。正式使用前，建议先用模板整理数据，再上传替换内置数据。"
    )

    if is_national and HAS_MTN:
        st.markdown(
            """
**当前数据源：上交所 + 深交所 + 中国货币网（银行间中票）**

- 覆盖范围：上交所公开发行、非公开发行公司债券（含企业债券）；深交所挂牌公司债券；银行间中期票据（MTN，2016 年以来到期）。
- 未覆盖：银行间短期融资券、超短融、PPN（定向工具）、资产支持票据；美元债等境外品种。
- 去重：交易所跨市场托管按发行人 + 起息日 + 到期日 + 规模近似去重；中票与交易所债代码体系不同，按代码分别保留。
- 城投名单：按发行人名称关键词 + 注册地行政区划初筛，并排除央企与产业类关键词，**仍需人工复核**；名单外平台不会被纳入。
- 字段缺口：深交所与中票不披露主承销商；深交所不披露评级；中票评级、募集用途未采集；主体评级均未采集，评级列为债项评级。
- 深交所仅含当前挂牌债券，历史已到期品种缺失，年初至今到期可能低估。
- 中票明细来自中国货币网列表快照，最近一周新发品种可能滞后；历史覆盖自 2017 年到期起。
- 刷新方式：`python scripts/fetch_exchange_bonds.py` 生成交易所数据；`python scripts/fetch_mtn.py` 生成中票数据（支持断点续抓）。
            """
        )
        st.divider()
    elif is_national:
        st.markdown(
            """
**当前数据源：上交所 + 深交所债券信息平台（公开披露）**

- 覆盖范围：上交所公开发行、非公开发行公司债券（含企业债券）；深交所挂牌公司债券（含非公开发行）。
- 未覆盖：银行间中期票据、短期融资券、超短融、PPN；美元债等境外品种。
- 城投名单：按发行人名称关键词 + 注册地行政区划初筛，并排除央企与产业类关键词，**仍需人工复核**。
- 字段缺口：深交所不披露主承销商与评级，且仅含当前挂牌债券，历史已到期品种缺失。
- 中票数据准备中：运行 `python scripts/fetch_mtn.py` 后会并入“全国数据”。
            """
        )
        st.divider()
    elif is_real:
        st.markdown(
            """
**当前数据源：上海证券交易所债券信息平台（公开披露）**

- 覆盖范围：在上交所发行/挂牌的浙江城投类公司债券、企业债券，含非公开发行（私募）品种。
- 未覆盖：银行间中期票据、短期融资券、超短融、PPN，深交所债券，以及美元债等境外品种。
- 城投名单：按发行人名称关键词初筛（城投、城建、国资、交投、水务、新区等），并排除外地名称与产业类关键词，**仍需人工复核**。
- 字段缺口：主体评级未采集，评级列为债项评级；约 180 只债券未披露发行规模；回售日、实际兑付日、担保人、募集用途暂未采集。
- 刷新方式：在项目目录运行 `python scripts/fetch_sse_zhejiang.py`，重新生成 `data/bonds_zhejiang_sse.csv`。
            """
        )
        st.divider()

    duplicate_mask = raw["bond_code"].duplicated(keep=False)
    missing_city = raw["city"].eq("")
    missing_issuer = raw["issuer"].eq("")
    missing_maturity = raw["maturity_date"].isna()
    date_error = (
        raw["maturity_date"].notna()
        & raw["value_date"].notna()
        & (raw["maturity_date"] <= raw["value_date"])
    ) | (
        raw["put_date"].notna()
        & raw["maturity_date"].notna()
        & (raw["put_date"] > raw["maturity_date"])
    )
    amount_missing = raw["issue_amount"].isna() | (raw["issue_amount"] <= 0)
    amount_error = raw["current_balance"] > raw["issue_amount"] + 1e-6

    q1, q2, q3, q4, q5 = st.columns(5)
    q1.metric("记录数", f"{len(raw)}")
    q2.metric("债券只数", f"{raw['bond_code'].nunique()}")
    q3.metric("重复代码", f"{int(duplicate_mask.sum())}")
    q4.metric("缺失城市", f"{int(missing_city.sum())}")
    q5.metric("金额缺失", f"{int(amount_missing.sum())}")

    if amount_missing.any():
        st.caption(
            f"有 {int(amount_missing.sum())} 只债券没有发行规模，已从金额统计中剔除，但仍计入只数。"
            "上交所对部分私募债不披露发行规模，属正常情况。"
        )

    problems = raw.loc[
        duplicate_mask | missing_city | missing_issuer | missing_maturity | date_error | amount_error,
        ["bond_code", "bond_name", "issuer", "city", "issue_amount", "current_balance", "value_date", "maturity_date", "status"],
    ].rename(
        columns={
            "bond_code": "债券代码",
            "bond_name": "债券简称",
            "issuer": "发行人",
            "city": "城市",
            "issue_amount": "发行规模(亿元)",
            "current_balance": "当前余额(亿元)",
            "value_date": "起息日",
            "maturity_date": "到期日",
            "status": "状态",
        }
    )
    if problems.empty:
        st.success("基础检查未发现重复代码、缺失城市、日期倒挂或金额异常。")
    else:
        st.warning(f"发现 {len(problems)} 条需要核对的数据。")
        st.dataframe(
            problems,
            width="stretch",
            hide_index=True,
            height=min(360, 38 * len(problems) + 40),
            column_config={
                "发行规模(亿元)": number_col("发行规模(亿元)"),
                "当前余额(亿元)": number_col("当前余额(亿元)"),
                "起息日": date_col("起息日"),
                "到期日": date_col("到期日"),
            },
        )

    st.divider()
    st.subheader("模板与导出")
    reverse_map = {v: k for k, v in COLUMN_MAP.items()}
    template_source = raw[raw["status"].eq("存续")].head(1) if raw["status"].eq("存续").any() else raw.head(1)
    template = template_source.rename(columns=reverse_map)
    template_columns = [c for c in COLUMN_MAP.keys() if c in template.columns]
    template_csv = template[template_columns].to_csv(index=False).encode("utf-8-sig")

    export = df.rename(columns=reverse_map)
    export_columns = [c for c in COLUMN_MAP.keys() if c in export.columns]
    export_csv = export[export_columns].to_csv(index=False).encode("utf-8-sig")

    c1, c2 = st.columns(2)
    with c1:
        st.download_button(
            "下载 CSV 数据模板",
            data=template_csv,
            file_name="城投债数据模板.csv",
            mime="text/csv",
            width="stretch",
        )
        st.caption("模板保留一行示例值，字段说明见下方。")
    with c2:
        st.download_button(
            "导出当前筛选结果",
            data=export_csv,
            file_name=f"城投债筛选结果_{asof:%Y%m%d}_sunhaitian.csv",
            mime="text/csv",
            width="stretch",
        )
        st.caption("导出范围受侧边栏口径与筛选条件影响。")

    st.divider()
    st.subheader("字段说明")
    field_doc = pd.DataFrame(
        [
            ["债券代码", "债券唯一标识", "跨市场同一只债可能有多个代码，建议同时保留债券全称"],
            ["债券简称", "债券市场简称", "用于展示"],
            ["发行人", "发行主体全称", "主体视图按此字段归集"],
            ["统一社会信用代码", "发行人唯一社会信用代码", "用于识别同一主体，避免名称变更导致重复"],
            ["所属集团", "母公司或集团名称", "“集团合并”口径按此字段合并；为空时回退到发行人"],
            ["省份", "发行人注册地所在省级行政区", "省份与城市联动筛选；旧数据或上传文件可为空"],
            ["城市", "发行人注册地所在城市", "城市视图按此字段归集，不按募投项目所在地"],
            ["区县", "区县或园区", "市级平台填“市本级”"],
            ["行政层级", "省级 / 地级市 / 区县级 / 园区", "用于分层筛选"],
            ["是否城投", "是 / 否", "建议维护自己的城投名单，并记录名单来源"],
            ["名单来源", "城投名单来源", "如 Wind、YY、内部名单；名单会变化，应记录版本"],
            ["债券类型", "企业债 / 公司债 / 中期票据 / 短融 / 超短融 / 定向工具等", "不同类型不混算时可用于筛选"],
            ["发行方式", "公募 / 私募 / 定向", "私募公司债默认不纳入公开标债口径"],
            ["是否PPN", "是 / 否", "PPN 为定向工具，默认不纳入"],
            ["币种", "人民币 / 美元等", "非人民币债券需折算为亿元后再统计"],
            ["发行规模(亿元)", "计划或实际发行规模", "建议统一用实际发行量"],
            ["当前余额(亿元)", "数据截止日的存量余额", "用于核对；当前版本按发行规模近似存量，假设到期一次性还本"],
            ["票面利率(%)", "票面利率", "加权票面按存量余额加权"],
            ["发行日", "发行公告日", "展示用"],
            ["起息日", "计息起始日", "新发统计按起息日归月"],
            ["到期日", "名义到期日", "到期口径可选到期日或回售行权日"],
            ["回售日", "投资人回售行权日", "含权债建议同时保留，并做保守口径测算"],
            ["实际兑付日", "实际还本或提前兑付日", "有值时优先按实际兑付日统计到期"],
            ["主承销商", "主承销商", "多个用顿号分隔；排行默认全额计入每家"],
            ["联席承销商", "联席承销商", "多个用顿号分隔；排行只统计参与只数"],
            ["担保人", "担保或增信机构", "无担保填“无”"],
            ["主体评级", "发行人评级", "建议记录评级机构与评级日期"],
            ["债项评级", "债券评级", "有担保时可能与主体评级不同"],
            ["募集用途", "借新还旧 / 项目建设 / 补充流动资金等", "用于分析再融资压力"],
            ["状态", "存续 / 已到期 / 已回售 / 提前兑付 / 违约 / 展期", "页面会按截止日重新推导常规状态"],
            ["数据来源", "数据来源说明", "示例数据会触发页面提示"],
            ["数据截止日", "该行数据的时点", "用于时点回看和数据质量检查"],
        ],
        columns=["字段", "含义", "口径 / 备注"],
    )
    st.dataframe(field_doc, width="stretch", hide_index=True, height=560)

    st.divider()
    st.subheader("计算口径")
    st.markdown(
        """
- **存量余额**：起息日不晚于截止日，且到期/兑付日晚于截止日的债券，按发行规模加总。
- **未来 12 个月到期**：截止日之后、截止日加 12 个月以内的到期/兑付规模。
- **年初至今净融资**：年初至截止日的新发规模减去到期/兑付规模。
- **到期口径**：可选“到期日”或“回售行权日（保守）”；存在实际兑付日的，优先按实际兑付日。
- **承销排行**：联合主承默认全额计入每家，可切换按家数均分；联席承销只统计参与只数，不拆分金额。
- **当前版本假设**：债券到期一次性还本，未建模分期摊还、部分提前兑付和跨境双重托管去重。
        """
    )

    st.divider()
    st.subheader("切换与替换数据")
    st.markdown(
        """
1. 左侧“内置数据源”可在全国数据、浙江数据和虚构示例之间切换；上传 CSV 后以上传文件为准。
2. 若自行整理数据：下载模板，按字段说明填写，日期统一为 `YYYY-MM-DD`，金额统一为亿元。
3. 需要更新真实数据时：交易所运行 `python scripts/fetch_exchange_bonds.py`，银行间中票运行 `python scripts/fetch_mtn.py`，仅浙江运行 `python scripts/fetch_sse_zhejiang.py`。
4. 替换后先检查本页的重复代码、缺失城市、日期倒挂和金额缺失，再开始分析。
        """
    )

st.divider()
st.caption("© 2026 孙海天 · sunhaitian@zju.edu.cn · 数据来源于上交所、深交所、中国货币网公开披露，仅供研究参考，不构成投资建议")
