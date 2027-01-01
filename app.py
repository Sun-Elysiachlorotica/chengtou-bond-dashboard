from __future__ import annotations

import shutil
import sys
from html import escape
import threading
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from bond_core import (
    COLUMN_MAP, apply_scope, city_maturity_matrix, cross_market_candidates,
    load_bonds, maturity_calendar, monthly_flows, prepare_metrics, summarize_by,
    underwriter_ranking, weighted_coupon,
)
from scripts.sources import NATIONAL, snapshot_paths
from scripts.universe import TIERS, PENDING, comparison, pressure, save_controls, CONTROL, LOCAL_CONTROL, national_frame, signature, save_review, read_csv, save_supplement


# 打包成 exe 后，__file__ 指向临时解压目录（_MEIPASS），数据写在那里退出即丢失。
# 因此 exe 模式改用 exe 所在目录作为真实工作目录，保证“一键更新”写入的数据持久化。
_BASE = Path(__file__).resolve().parent
if getattr(sys, "frozen", False):
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", _BASE))
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    RESOURCE_DIR = BASE_DIR = _BASE

# 只补齐缺少的快照，保留用户已有版本。
if RESOURCE_DIR != BASE_DIR:
    (BASE_DIR / "data").mkdir(exist_ok=True)
    for seed in (RESOURCE_DIR / "data").glob("*.csv"):
        target = BASE_DIR / "data" / seed.name
        if not target.exists():
            shutil.copy2(seed, target)

DATA_PATH = BASE_DIR / "data" / "bonds_sample.csv"
REAL_DATA_PATH = BASE_DIR / "data" / "bonds_zhejiang_sse.csv"

BLUE = "#138477"
ORANGE = "#e68d44"
GREEN = "#168376"
GRAY = "#6B7280"

st.set_page_config(page_title="城投债观察", layout="wide", initial_sidebar_state="expanded")
st.markdown(
    """
    <style>
    :root{--pine:#075c54;--muted:#5d716f;--line:#dce6e3}
    .stApp{background:#f3f6f5;color:#152e31;font-family:"Segoe UI","Microsoft YaHei",sans-serif}
    [data-testid=stHeader]{background:transparent;height:2.75rem}
    [data-testid=stMainBlockContainer]{padding:3.2rem clamp(1rem,3vw,3.6rem) 2rem;max-width:1570px}
    [data-testid=stSidebar]{background:white;border-right:1px solid var(--line)}
    [data-testid=stSidebarUserContent]{padding:0 4px 24px}
    [data-testid=stSidebarHeader]{height:45px;padding:6px 12px}
    [data-testid=stSidebar] [data-testid=stVerticalBlock]{gap:12px}
    [data-testid=stSidebar] label p{font-size:13px}
    [data-testid=stSidebar] [data-baseweb=select]>div,[data-testid=stSidebar] [data-baseweb=base-input]{background:#f4f7f6}
    [data-testid=stSidebar] summary{padding:9px 12px}
    .brand{display:flex;align-items:center;gap:11px;font-weight:700;font-size:20px;letter-spacing:1px;margin-bottom:12px}
    .brand i{display:block;width:35px;height:35px;border-radius:10px;background:linear-gradient(#dcf9ec,#dcf9ec) 8px 17px/4px 10px no-repeat,linear-gradient(#dcf9ec,#dcf9ec) 16px 12px/4px 15px no-repeat,linear-gradient(#8ee2c3,#8ee2c3) 24px 7px/4px 20px no-repeat,#075c54}
    .report-head{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:6px}
    .report-head strong{font-size:clamp(21px,2.1vw,29px);letter-spacing:.5px}
    .report-head span{font-size:13px;color:#516965}
    .report-head b{color:#075c54;font-weight:600;font-variant-numeric:tabular-nums}
    [data-testid=stMain] [data-testid=stExpander], [data-testid=stVerticalBlockBorderWrapper]:has(>.st-key-chart),[data-testid=stMain] [data-testid=stDataFrame]{background:white;border-radius:12px}
    [data-testid=stExpander] details{border-color:var(--line)}
    [data-testid=stMetric]{background:white;border:1px solid var(--line);border-radius:14px;padding:17px 18px;overflow:hidden}
    [data-testid=stMetricLabel] p{font-size:14px;color:var(--muted)}
    [data-testid=stMetricValue]{font:650 clamp(18px,1.84vw,32px)/1.55 "Segoe UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums;color:#183338}
    .st-key-summary [data-testid=stColumn]:first-child [data-testid=stMetric]{background:#07574f;border-color:#07574f}
    .st-key-summary [data-testid=stColumn]:first-child [data-testid=stMetric] *{color:white}
    .st-key-summary [data-testid=stColumn]:nth-child(3) [data-testid=stMetricValue]{color:#087a6a}
    [data-testid=stTabs] [role=tablist]{gap:24px;background:transparent}
    [data-testid=stTabs] [role=tab] p{font-size:15px;font-weight:550}
    [data-testid=stTabs] [role=tab][aria-selected=true] p{color:#066356;font-weight:700}
    [data-testid=stTabs] [role=tabpanel]{padding-top:16px}
    [data-testid=stCaptionContainer] p{color:#596e6b;font-size:13px;line-height:1.65}
    .st-key-calendar_view,.st-key-region_view{background:white;border-radius:14px;border:1px solid var(--line);padding:16px 18px 8px}
    .chart-head{display:flex;justify-content:space-between;align-items:center;font-size:16px;font-weight:650;gap:6px;flex-wrap:wrap}
    .chart-head small{color:var(--muted);font-size:12px;font-weight:400}
    .strip{display:flex;flex-wrap:wrap;gap:10px 24px;font-size:13px;color:#526964}
    .strip b{color:#1d3a39;font-size:14px;margin-left:6px}
    .barrow{display:grid;grid-template-columns:minmax(50px,auto) 1fr 63px;align-items:center;gap:12px;font-size:13px;height:34px;font-variant-numeric:tabular-nums}
    .barrow em{height:7px;border-radius:5px;background:#edf3f2;overflow:hidden}
    .barrow i{display:block;height:100%;background:#5ba99a;border-radius:5px}
    .barrow:first-child i{background:#087669}
    .barrow b{text-align:right;font-weight:600}
    .barrow span{min-width:68px}
    .st-key-region_view{padding-bottom:24px}
    [data-testid=stAppDeployButton],.stDeployButton{display:none}
    [data-testid=stMetricValue] div{font-variant-numeric:tabular-nums}
    .st-key-summary [data-testid=stMetric]{container-type:inline-size;width:100%}
    .st-key-summary [data-testid=stMetricValue]{font-size:clamp(15px,12cqi,32px)}
    [data-testid=stCaptionContainer] p{color:#526965!important}
    [data-testid=stSidebar] [data-testid=stButton] button{color:#075c54;border-color:#cbded9}
    @media(min-width:761px) and (max-width:990px){
        .st-key-summary [data-testid=stHorizontalBlock]{flex-wrap:wrap}
        .st-key-summary [data-testid=stColumn]{flex:1 1 45%!important;min-width:45%!important}
        .st-key-calendar_view,.st-key-region_view{padding:12px}
    }
    @media(max-width:1100px){[data-testid=stMetric]{padding:12px 10px}[data-testid=stMetricValue]{font-size:16px}}
    @media(max-width:760px){
      .st-key-summary [data-testid=stHorizontalBlock]{gap:10px;flex-wrap:wrap}
      .st-key-summary [data-testid=stColumn]{flex:1 1 43%!important;min-width:43%!important}
      [data-testid=stMetricLabel] p{font-size:12px}
      [data-testid=stTabs] [role=tablist]{gap:16px}
      .strip{gap:6px 12px;font-size:12px}
    }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_data(show_spinner=False)
def cached_bonds(file_bytes, builtin_path, extra_paths, signatures):
    # 文件时间和大小进入缓存键，外部更新后无需重启。
    return load_bonds(file_bytes, builtin_path, extra_paths)


@st.cache_resource(show_spinner="正在载入本机主体库…", max_entries=1)
def cached_market(directory, stamp):
    # 共享只读全国快照。应用筛选使用独立副本，上传文件走单独缓存。
    return load_bonds(frame=national_frame(directory))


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
    fig.add_trace(go.Bar(x=flows["月份"], y=flows["新发"], name="新发", marker_color=BLUE, offsetgroup="issue"))
    fig.add_trace(go.Bar(x=flows["月份"], y=flows["到期"], name="已到期", marker_color=ORANGE, offsetgroup="repay"))
    fig.add_trace(go.Bar(x=flows["月份"], y=flows["待到期"], name="待到期", marker_color="#F9D498", offsetgroup="repay"))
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
    fig.update_layout(barmode="stack")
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


def number_col(label: str, fmt: str = "%.1f"):
    return st.column_config.NumberColumn(label, format=fmt)


def text_col(label: str):
    return st.column_config.TextColumn(label)


def date_col(label: str):
    return st.column_config.DateColumn(label, format="YYYY-MM-DD")


# ---------- 一键更新：后台线程跑抓取，侧边栏显示进度 ----------
def _update_worker(state: dict) -> None:
    from scripts.update_all import run

    def progress(line):
        state["lines"].append(line)
        del state["lines"][:-400]

    try:
        state["rc"] = run(BASE_DIR / "data", log=progress)
    except Exception as exc:
        progress(f"更新异常：{exc}")
        state["rc"] = -1
    finally:
        state["running"] = False


if "upd" not in st.session_state:
    st.session_state.upd = {"running": False, "lines": [], "rc": None, "reloaded": False}


@st.fragment(run_every="2s")
def _update_panel():
    """侧边栏更新面板：定时轮询线程状态，完成后刷新全页重新加载数据。"""
    upd = st.session_state.upd
    st.caption("更新全国与浙江数据并重建看板。受接口限流影响，可能需要较长时间。")
    if not upd["running"]:
        if st.button("立即更新", key="btn_update", use_container_width=True):
            st.session_state.upd = {"running": True, "lines": [], "rc": None, "reloaded": False}
            threading.Thread(target=_update_worker, args=(st.session_state.upd,), daemon=True).start()
            st.rerun(scope="fragment")
    else:
        st.info("正在抓取…每 2 秒自动刷新进度，请勿关闭页面。")
        with st.container(height=150):
            for line in upd["lines"][-30:]:
                st.text(line)

    if upd["rc"] is not None:
        if upd["rc"] == 0:
            st.success("更新完成，已重新加载快照。")
        else:
            st.warning(f"更新结束（退出码 {upd['rc']}），请检查日志及各品种截止日。")
        with st.container(height=110):
            for line in upd["lines"][-20:]:
                st.text(line)
        if not upd["reloaded"]:
            st.session_state.upd["reloaded"] = True
            cached_bonds.clear()
            st.rerun(scope="app")


st.sidebar.markdown('<div class="brand"><i></i>城投债观察</div>',unsafe_allow_html=True)
quick = st.sidebar.container()
instruments = st.sidebar.container()
analysis = st.sidebar.expander("分析口径与更多筛选")
source = st.sidebar.expander("数据源与 CSV 导入")
with st.sidebar.expander("更新市场数据"):
    _update_panel()

national_files = snapshot_paths(BASE_DIR / "data")
data_options = []
if national_files:
    data_options.append(f"全国数据（{len(national_files)} 个来源文件）")
if REAL_DATA_PATH.exists():
    data_options.append("浙江真实数据（上交所）")
data_options.append("内置示例（虚构）")
data_choice = source.radio("内置数据源", data_options, index=0)
if data_choice.startswith("全国"):
    builtin_path = national_files[0]
elif data_choice.startswith("浙江") and REAL_DATA_PATH.exists():
    builtin_path = REAL_DATA_PATH
else:
    builtin_path = DATA_PATH

uploaded = source.file_uploader("上传债券 CSV", type=["csv"], help="列名可参考“数据说明”页的模板；上传后优先生效")
try:
    file_bytes = uploaded.getvalue() if uploaded else None
    is_national = not uploaded and data_choice.startswith("全国")
    extra_paths = tuple(map(str, national_files[1:])) if is_national else ()
    paths = [] if uploaded else [builtin_path, *map(Path, extra_paths)]
    signatures = signature(BASE_DIR / "data") if is_national else tuple((p.stat().st_mtime_ns, p.stat().st_size) for p in paths)
    raw = cached_market(BASE_DIR / "data", signatures) if is_national else cached_bonds(file_bytes, str(builtin_path), extra_paths, signatures)
except Exception as exc:
    st.error(f"数据读取失败：{exc}")
    st.stop()

is_sample = raw["data_source"].str.contains("示例", na=False).any()
is_real = not uploaded and builtin_path == REAL_DATA_PATH

if uploaded:
    source.caption(f"当前数据：{uploaded.name}")
else:
    source.caption(f"当前数据：{data_choice}")

all_dates = pd.concat([raw["value_date"], raw["maturity_date"], raw["actual_repayment_date"]]).dropna()
min_asof = all_dates.min().date() if not all_dates.empty else pd.Timestamp("2020-01-01").date()
max_asof = raw["data_asof"].max().date()
if max_asof < min_asof:
    max_asof = min_asof

def reset_filters():
    # Set widget values explicitly so the browser also clears its prior selection.
    defaults = dict(keyword="", scope=TIERS[3], finance=False, checked=False,
                    perpetual=False, urban=True, ppn=False, private=True, currency=False,
                    basis="到期日", entity="发行人", province=[], city=[], level=[],
                    type=[], rating=[], controller=False)
    for name, value in defaults.items():
        key = "filter_" + name
        if key in st.session_state:
            st.session_state[key] = value


keyword = quick.text_input("搜索债券或主体", placeholder="代码、简称、发行人或集团", key="filter_keyword")
asof_date = quick.date_input("数据截止日", value=max_asof, min_value=min_asof, max_value=max_asof)
asof = pd.Timestamp(asof_date)


only_urban = False
if is_national:
    scope = instruments.selectbox("主体范围", [*TIERS, "全部已采集主体"], index=3, key="filter_scope",
                             help="四层逐级包含。全部已采集主体另含央企、民企和未核实主体。")
    include_finance = analysis.checkbox("包含金融类主体", value=False, key="filter_finance")
    checked_only = analysis.checkbox("仅限有公开资料或人工复核的主体", value=False, key="filter_checked")
    perpetual_only = analysis.checkbox("仅看永续或可续期标识", key="filter_perpetual")
else:
    only_urban = instruments.checkbox("仅城投主体", value=True, key="filter_urban")
include_ppn = instruments.checkbox("包含 PPN / 定向工具", value=False, key="filter_ppn")
include_private = instruments.checkbox("包含私募公司债", value=True, key="filter_private")
include_non_cny = analysis.checkbox("包含非人民币债券", value=False, key="filter_currency")
analysis.caption("PPN 目前仅覆盖部分公开资料及本机补录。外币金额须折算为人民币亿元。永续识别依赖债券名称。")


has_put = raw["put_date"].notna().any()
has_groups = (raw["group_name"].ne("") & raw["group_name"].ne(raw["issuer"])).any()
basis = analysis.radio("到期口径", ["到期日", "回售行权日（保守）"], disabled=not has_put, key="filter_basis")
entity_mode = analysis.radio("主体汇总口径", ["发行人", "集团合并"], disabled=not has_groups, key="filter_entity")
if not has_put or not has_groups:
    missing_dims = [k for k, ok in [("回售日", has_put), ("集团映射", has_groups)] if not ok]
    analysis.caption("当前数据缺少" + "、".join(missing_dims) + "，对应切换已停用。")


province_options = sorted(raw.loc[raw["province"].ne(""), "province"].unique().tolist())
selected_provinces = quick.multiselect("省份", province_options, placeholder="全部省份", default=[], help="不选表示全部", key="filter_province")
city_pool = raw if not selected_provinces else raw[raw["province"].isin(selected_provinces)]
city_options = sorted(city_pool.loc[city_pool["city"].ne(""), "city"].unique().tolist())
level_options = sorted(raw.loc[raw["level"].ne(""), "level"].unique().tolist())
type_options = sorted(raw.loc[raw["bond_type"].ne(""), "bond_type"].unique().tolist())
rating_options = sorted(raw.loc[raw["issuer_rating"].ne(""), "issuer_rating"].unique().tolist())

if any(city not in city_options for city in st.session_state.get("filter_city", [])):
    st.session_state["filter_city"] = [city for city in st.session_state["filter_city"] if city in city_options]
selected_cities = quick.multiselect("城市", city_options, placeholder="全部城市", default=[], help="不选表示全部", key="filter_city")
selected_levels = analysis.multiselect("行政层级", level_options, default=[], help="不选表示全部", key="filter_level")
selected_types = analysis.multiselect("债券类型", type_options, default=[], help="不选表示全部", key="filter_type")
selected_ratings = analysis.multiselect("主体评级", rating_options, key="filter_rating") if rating_options else []


instruments.button("清除筛选",on_click=reset_filters,width="stretch",help="恢复地区、品种和分析口径，保留截止日与数据源")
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

label = scope if is_national else ("上传数据" if uploaded else "示例数据" if is_sample else "浙江数据")
st.markdown(f'<div class="report-head"><strong>地方国企债务观察</strong><span><b>{label}</b>　 /　{basis}　 /　截至 {asof:%Y-%m-%d}</span></div>',unsafe_allow_html=True)
summary_slot = st.container(key="summary")
notices = st.container()
tabs = st.tabs(["市场总览", "城市全景", "区域对比", "到期日历", "主体全景", "发行与承销", "数据说明"] +
               (["数据管理"] if is_national else []), key="views",on_change="rerun")
tab_overview,tab_city,tab_compare,tab_maturity,tab_issuer,tab_issue,tab_data = tabs[:7]
if is_national:
    names = {"issuer":"发行人","role":"功能","financial":"金融类","controller":"实际控制人","province":"省份","city":"城市",
             "evidence":"证据","reference":"依据","aliases":"曾用名","group_name":"所属集团","uscc":"统一社会信用代码"}
    with tabs[7]:
        st.subheader("数据管理")
        with st.expander("自动抓取 · 上交所募集说明书、发行结果与缺失规模核查"):
            from scripts.universe import VERIFIED
            st.caption("按全国地方国企默认口径核查上交所缺规模记录，按到期日排序，不受当前页面筛选影响。首次全量下载可能耗时较长，文件保存在本机。")
            st.download_button("下载内置逐券核对依据", VERIFIED.read_bytes(), "逐券核对依据.csv")
            batch = st.selectbox("本次核查范围", [25,100,0], format_func=lambda n: f"最早到期的 {n} 条" if n else "全部待核记录")
            cutoff = str(raw.data_asof.max())[:10]
            if st.button("自动检索并解析公告"):
                from scripts.fetch_disclosures import run as audit_sse
                status = st.empty()
                messages = []
                def report_scan(msg):
                    messages.append(msg)
                    status.text(msg)
                st.session_state.pop("sse_review", None)
                try:
                    result = audit_sse(BASE_DIR/"data", BASE_DIR/"scripts"/".cache", cutoff, batch, log=report_scan)
                    st.session_state.sse_review = (signatures, result, messages)
                except Exception as exc:
                    st.error(f"本次核查未完成，已下载的文件可复用。{exc}")
            if st.session_state.get("sse_review", (None,))[0] == signatures:
                _, result, messages = st.session_state.sse_review
                st.caption("同一债券可对应多份文件。仅生成候选，复核后可按补录模板导入。发行量为零或空白不足以证明取消发行。")
                st.text("\n".join(m for m in messages if "失败" in m))
                st.dataframe(result,hide_index=True,width="stretch")
                st.download_button("下载本次逐券核查表", result.to_csv(index=False).encode("utf-8-sig"), "上交所披露核查.csv")
        with st.expander("募集说明书解析 · PDF 批量核对发行规模和 PPN"):
            st.caption("一次选择同一发行人的多份文字版 PDF。勾选前请核对合并报表中的空白主体栏，确认币种为人民币。解析仅在本机进行。请确认表头单位、发行主体和原文，尤其是集团合并披露的子公司。")
            issuer_pdf = st.selectbox("本次核对发行人", sorted(raw["issuer"].unique()), index=None, key="pdf_owner")
            st.caption("按所选发行人检索快照当年的上交所与巨潮资讯募集说明书，每来源最多 3 份。结果含历史券及子公司线索，核实单位和主体后再补录。")
            if st.button("在线检索 PPN 和实控人", disabled=not issuer_pdf):
                from scripts.public_research import run as research
                st.session_state.pop("public_hits", None)
                try:
                    with st.spinner("正在核对公开募集说明书"):
                        output = research(issuer_pdf, raw.data_asof.max().date(), 3, BASE_DIR/"scripts"/".cache", st.warning)
                        st.session_state.public_hits = (issuer_pdf, read_csv(output))
                except Exception as exc:
                    st.warning(str(exc))
            if issuer_pdf and st.session_state.get("public_hits", (None,))[0] == issuer_pdf:
                hits = st.session_state.public_hits[1]
                st.dataframe(hits, hide_index=True, width="stretch")
                st.download_button("下载公开披露线索",hits.to_csv(index=False).encode("utf-8-sig"),"公开披露线索.csv")
            pdfs = st.file_uploader("选择募集说明书或定期报告",type=["pdf"],accept_multiple_files=True)
            unit = st.selectbox("表头未标单位时使用", ["待核实","亿元","万元","元"])
            token = (issuer_pdf,unit,tuple(f.file_id for f in pdfs),signatures)
            if st.button("解析并比对", disabled=not issuer_pdf or not pdfs):
                from scripts.prospectus import extract_pdf, review
                rows_pdf = []
                for doc in pdfs:
                    try:
                        with st.spinner("正在解析 " + doc.name):
                            rows_pdf.extend(extract_pdf(doc.getvalue(), doc.name, unit))
                    except Exception as exc:
                        st.error(f"{doc.name} 无法解析，{exc}")
                st.session_state.pdf_result = (token, review(rows_pdf, raw, issuer_pdf))
            if st.session_state.get("pdf_result", (None,))[0] == token:
                candidates_pdf = st.session_state.pdf_result[1]
                if candidates_pdf.empty:
                    st.info("未找到带简称、发行规模和到期日的可读表格。扫描件请先做文字识别。")
                else:
                    st.caption("仅支持勾选补齐已匹配债券的缺失金额、或起息日明确的新增 PPN。其他候选请导出复核，发行日与起息日分列。")
                    grid = candidates_pdf.copy()
                    grid.insert(0,"写入",False)
                    grid = grid[["写入","建议","债券简称","主体原文","发行规模(亿元)","到期日","依据","核对提示"] +
                                [k for k in grid if k not in ["写入","建议","债券简称","主体原文","发行规模(亿元)","到期日","依据","核对提示"]]]
                    edited = st.data_editor(grid,disabled=list(grid.columns[1:]),hide_index=True,width="stretch")
                    st.download_button("导出全部解析候选",candidates_pdf.to_csv(index=False).encode("utf-8-sig"),"募集说明书候选.csv")
                    chosen_pdf = edited[edited["写入"]]
                    if st.button(f"确认写入 {len(chosen_pdf)} 条本机补录",disabled=chosen_pdf.empty):
                        from scripts.prospectus import selected_csv
                        try:
                            payload = selected_csv(chosen_pdf.to_dict("records"), raw, issuer_pdf, raw.data_asof.max())
                            save_supplement(BASE_DIR/"data",payload)
                            del st.session_state.pdf_result
                            st.rerun()
                        except (OSError,ValueError,TimeoutError) as exc:
                            st.error(str(exc))
        registry_panel = st.expander("主体库与人工复核 · 按发行人、曾用名或债券代码查询", on_change="rerun", key="registry_panel")
        if registry_panel.open:
            with registry_panel:
                st.caption("此处展示全部已入库主体，与上方口径独立。人工复核资料仅保存在本机，覆盖自动分类。")
                st.caption("支持搜索上级控制方。控制链由发行人指向最终控制方，括号中为披露的持股百分比。仅披露实控人时省略中间层。")
                query = st.text_input("检索主体库", placeholder="例如 广州地铁、常高新、蜀道")
                pool = raw
                if query.strip():
                    matched = pd.Series(False, index=raw.index)
                    for field in ["issuer","aliases","original_issuer","bond_code","bond_name","控制链"]:
                        matched |= raw[field].str.contains(query.strip(), case=False, regex=False, na=False)
                    pool = raw[matched]
                if st.checkbox("只列待复核主体"):
                    pool = pool[pool["tier"].eq(0)]
                info = pool.drop_duplicates("issuer").copy()
                tier_names = dict(enumerate(TIERS, 1)) | {0:"待复核", -1:"人工排除"}
                info["纳入起点"] = info["tier"].map(tier_names)
                info["参考链接"] = info["reference"].where(info["reference"].str.startswith(("http://","https://")), "")
                output = info[["issuer","纳入起点","role","financial","province","city","evidence","参考链接","reference",
                               "controller","控制链","穿透依据","group_name","uscc","aliases","曾为平台","转型状态"]].rename(columns=names)
                st.caption(f"匹配 {len(output):,} 家主体、{len(pool):,} 条记录。层级属于研究分类，不能视作官方平台认定。")
                st.dataframe(output, hide_index=True, height=260, width="stretch",
                             column_config={"参考链接":st.column_config.LinkColumn("资料", display_text="查看")})
                st.download_button("导出主体库筛选结果",output.to_csv(index=False).encode("utf-8-sig"),"主体库.csv")
                if len(info):
                    selected = st.selectbox("选择要复核的主体", sorted(info["issuer"].tolist()), index=None, placeholder="输入名称查找")
                    if selected:
                        line = info[info["issuer"].eq(selected)].iloc[0]
                        with st.form("review_"+selected):
                            left, right = st.columns(2)
                            choice = left.selectbox("纳入起点", list(tier_names), index=list(tier_names).index(line["tier"]),
                                                    format_func=tier_names.get)
                            decision = {"发行人":selected, "层级":choice, "金融类":right.selectbox("金融类",["否","是"],index=int(line["financial"]=="是"))}
                            for i, field in enumerate(["role","controller","province","city","group_name","uscc","aliases","曾为平台","转型状态"]):
                                label = names.get(field,field)
                                decision[label] = (left if i%2==0 else right).text_input(label, value=str(line[field]))
                            decision["依据"] = st.text_input("复核依据（必填，曾用名之间用 | 分隔）")
                            if st.form_submit_button("保存并重算"):
                                try:
                                    save_review(BASE_DIR/"data", decision)
                                    st.rerun()
                                except (ValueError, OSError, TimeoutError) as exc:
                                    st.error(str(exc))
                st.divider()
                st.markdown("**维护股权穿透关系**")
                st.caption("每行一条经核实的控制关系。仅限已确认地方控制的主体，普通参股不填。逐级填写至地方国资委等最终控制方。"
                           "上传将整体替换本机关系表，个别主体的人工复核优先。本机关系也会写入导出的离线看板。")
                local_path = BASE_DIR/"data"/LOCAL_CONTROL
                template = local_path if local_path.exists() else CONTROL
                st.download_button("下载本机关系表或公开示例", read_csv(template).to_csv(index=False).encode("utf-8-sig"), "控制关系.csv")
                controls = st.file_uploader("地方控制关系 CSV", type=["csv"], key="controls_file")
                if controls and st.button("校验并替换本机关系表"):
                    try:
                        save_controls(BASE_DIR/"data", controls.getvalue())
                        st.rerun()
                    except (ValueError, OSError, TimeoutError) as exc:
                        st.error(str(exc))
                st.markdown("**补录债券及已核实金额**")
                st.caption("重建离线看板会包含本机补录和复核后的分类，分享前请检查数据范围。")
                st.caption("用于 PPN、折算后的境外债及历史补录。同来源、代码、起息日、发行人一致时，填写的非空字段覆盖该券。请注明资料依据。")
                extra = st.file_uploader("追加补录 CSV", type=["csv"], key="additional_bonds")
                if extra and st.button("校验并保存补录"):
                    try:
                        save_supplement(BASE_DIR/"data", extra.getvalue())
                        st.rerun()
                    except (ValueError, OSError, TimeoutError) as exc:
                        st.error(str(exc))
                st.download_button("下载补录模板", "债券代码,债券简称,发行人,省份,城市,债券类型,发行方式,是否PPN,币种,发行规模(亿元),票面利率(%),起息日,到期日,数据来源,数据截止日,补录依据\n".encode("utf-8-sig"), "债券补录模板.csv")
    if analysis.checkbox("仅看有实控人记录的主体", key="filter_controller"):
        scoped = scoped[scoped["控制链"].ne("")]
    if perpetual_only:
        scoped = scoped[scoped["perpetual"].eq("是")]
    if not include_finance:
        scoped = scoped[scoped["financial"].ne("是")]
    if checked_only:
        scoped = scoped[scoped["evidence"].isin(["公开资料","人工复核"])]
    base = scoped[scoped["value_date"].le(asof)]
    layered = prepare_metrics(base[base["tier"].between(1,4)], asof, basis, entity_mode)
    if scope in TIERS:
        scoped = layered[layered["tier"].le(TIERS.index(scope)+1)]
    else:
        scoped = base
        notices.warning("全部已采集主体含央企、民企、待复核与人工排除主体，不能按地方国企债务解读。")

data_label = uploaded.name if uploaded else data_choice
with tab_data:
    st.caption(f"{data_label}  ·  截至 {asof:%Y-%m-%d}  ·  {basis}  ·  {'含私募' if include_private else '不含私募'}  ·  金额单位为亿元")
if raw["data_asof"].nunique() > 1:
    notices.warning(f"来源截止日不一致，最早为 {raw['data_asof'].min():%Y-%m-%d}。请在数据说明中核对各来源。")

if is_sample:
    notices.warning(
        "当前加载的是示例数据（发行人名称、债券代码、承销金额均为虚构），仅用于验证页面和口径，"
        "不代表真实债券。请在左侧切换为真实数据或上传自己的 CSV。"
    )
if is_national:
    if include_ppn:
        notices.caption("PPN 非全量。部分资料只列发行日，按发行日代计并在来源标明。以「资料-」开头的是本地索引，非交易代码，详情及依据可在数据说明查看。")
    with tab_data:
        st.caption("已加载 " + " / ".join(NATIONAL[p.name] for p in national_files)
                   + "。公开来源存在缺口，切换范围后请核对数据覆盖。")

if scoped.empty:
    notices.info("当前筛选条件下没有债券，请调整侧边栏筛选或上传数据。")
    st.stop()

df = scoped.copy() if is_national and scope in TIERS else prepare_metrics(scoped, asof, basis, entity_mode)
df = df[df["is_issued"]].copy()

if df.empty:
    notices.info("截止日之前没有已起息债券，请调整数据截止日或上传数据。")
    st.stop()

total_outstanding = float(df["outstanding_asof"].sum())
total_future_12m = float(df["future_12m_amount"].sum())
total_ytd_new = float(df["ytd_new_amount"].sum())
total_ytd_mat = float(df["ytd_mat_amount"].sum())
total_ytd_net = total_ytd_new - total_ytd_mat

with summary_slot:
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("估算存量余额", f"{total_outstanding:,.1f} 亿元")
    k2.metric("未来 12 个月到期", f"{total_future_12m:,.1f} 亿元")
    k3.metric("年初至今净融资", f"{total_ytd_net:,.1f} 亿元")
    k4.metric("覆盖主体", f"{df['issuer'].nunique():,} 家")

with tab_data:
    st.caption(
        f"筛选后：债券 {len(df)} 只 · 发行主体 {df['issuer'].nunique()} 家 · "
        f"省份 {df['province'].nunique()} 个 · 城市 {df['city'].nunique()} 个 · "
        f"年初至今新发 {total_ytd_new:,.1f} 亿元 / 到期 {total_ytd_mat:,.1f} 亿元"
    )
live = df[df["is_outstanding"]]
amount_count = int(live["issue_amount"].gt(0).sum())
coverage = f"{amount_count / len(live):.1%}" if len(live) else "—"
summary_slot.markdown(
    f'<div class="strip"><span>存续债券<b>{len(live):,} 只</b></span><span>存续主体<b>{live.issuer.nunique():,} 家</b></span>'
    f'<span>规模披露率<b>{coverage}</b></span><span>未来 3 个月到期<b>{df["future_3m_amount"].sum():,.1f} 亿</b></span></div>',
    unsafe_allow_html=True)
if tab_overview.open:
    with tab_overview:
        a, b = st.columns([1.6, 1])
        with a, st.container(key="calendar_view"):
            series = maturity_calendar(df, asof, 24)
            peak = series["到期金额"].idxmax()
            peak_amount = series.loc[peak, "到期金额"]
            peak_label = (f"峰值  {series.loc[peak, '月份']:%Y.%m}  ·  {peak_amount:,.1f} 亿元"
                          if peak_amount > 0 else "暂无已知到期金额")
            st.markdown(f'<div class="chart-head">未来 24 个月到期分布<small>{peak_label}</small></div>', unsafe_allow_html=True)
            bars = go.Bar(x=series["月份"].dt.strftime("%Y-%m"), y=series["到期金额"],
                          marker_color=[ORANGE if i == peak else BLUE for i in series.index],
                          hovertemplate="%{x}<br>%{y:,.1f} 亿元<extra></extra>")
            fig = go.Figure(bars)
            fig.update_layout(height=272, margin=dict(l=0,r=12,t=15,b=10), bargap=.32,
                              plot_bgcolor="white", paper_bgcolor="white", font=dict(color=GRAY, size=11))
            fig.update_xaxes(type="category", tickmode="array",tickvals=series["月份"].dt.strftime("%Y-%m")[::6],tickangle=0,showgrid=False)
            fig.update_yaxes(gridcolor="#e3ece9", tickformat=",.0f",rangemode="tozero",zeroline=False)
            st.plotly_chart(fig,width="stretch",config={"displayModeBar":False})
        with b, st.container(key="region_view"):
            st.markdown('<div class="chart-head">省级存量排名<small>前 8 位 · 亿元</small></div>',unsafe_allow_html=True)
            ranked = live.groupby("province")["outstanding_asof"].sum().nlargest(8)
            scale = max(ranked.max(), 1)
            items = "".join(
                f'<div class="barrow"><span>{escape(str(name) or "未分类")}</span><em><i style="width:{value/scale*100:.3f}%"></i></em><b>{value:,.1f}</b></div>'
                for name,value in ranked.items())
            st.markdown("<div>"+(items or "暂无存续记录")+"</div>",unsafe_allow_html=True)
        st.caption(f"存续券中 {len(live)-amount_count:,} 只缺少金额，仅计入只数。余额按发行规模估算，假设到期一次还本。首尾月按实际天数截取。")
    if is_national:
        with tab_overview:
            with st.expander("口径对比 · 查看每一层新增的主体与债务", expanded=False):
                summary = comparison(layered)
                st.dataframe(summary, hide_index=True, width="stretch",column_config={
                    col:number_col(col, "%.2f") for col in summary.columns[4:]})
                st.caption("狭义城投以城市建设为主，广义加入交通与公用事业，泛城投再加产业投资及国资运营，地方国企全口径另含已识别的地方产业类及控股子公司，尚未覆盖全部地方国企。"
                           "主体数含历史到期记录，存续主体只统计仍有存续债券的发行人。规则初筛计入口径，待复核主体仅在全部已采集主体中展示。")
                delta_choice = st.selectbox("查看某一层新增主体", ["选择层级", *TIERS])
                if delta_choice in TIERS:
                    delta = layered[layered["tier"].eq(TIERS.index(delta_choice)+1)]
                    details = delta.groupby(["issuer","province","city","role","evidence"],dropna=False).agg(
                        存量=("outstanding_asof","sum"),未来一年到期=("future_12m_amount","sum"),存续只数=("is_outstanding","sum")).reset_index()
                    details = details.rename(columns=names).sort_values("存量",ascending=False)
                    st.dataframe(details,hide_index=True,width="stretch")
                    st.download_button("导出增量主体",details.to_csv(index=False).encode("utf-8-sig"),delta_choice+"_新增主体.csv")
            with st.expander("数据可信度 · 存续券金额来源、股权穿透与逐券依据"):
                st.caption("金额和产权分别核对。市场快照只说明来源，不能证明当前未偿余额。控制链可省略未披露的中间层，不能据此推断直接持股或政府担保。")
                quality = live[["issuer","bond_name","bond_code","issue_amount","金额依据","产权依据","控制链","穿透依据","reference","data_source","supplement_source"]].copy()
                quality.columns=["发行人","债券简称","债券代码","发行规模(亿元)","金额依据","产权依据","控制链","穿透依据","主体资料","数据来源","逐券依据"]
                st.dataframe(pd.crosstab(quality["金额依据"],quality["产权依据"]),width="stretch")
                query_quality=st.text_input("查找发行人、债券或控制方")
                if query_quality:
                    quality=quality[quality[["发行人","债券简称","债券代码","控制链"]].apply(lambda col:col.str.contains(query_quality,regex=False,na=False)).any(axis=1)]
                st.dataframe(quality.head(300),hide_index=True,width="stretch")
                st.download_button("导出匹配的全部逐券依据",quality.to_csv(index=False).encode("utf-8-sig"),"数据可信度.csv")
            with st.expander("省级财政压力 · 存量、到期与年度净融资", expanded=False):
                if scope == "全部已采集主体":
                    st.info("含央企及民企，暂停计算。请选择地方国企或城投范围。")
                else:
                    table = pressure(df, asof)
                    if table.empty:
                        st.info("当前地区或截止日缺少可匹配的完整年度数据。")
                    else:
                        year = table["年度"].iloc[0]
                        st.caption(f"按当前筛选汇总至省级，分母为 {year} 年全省一般公共预算收入和 GDP，年度净融资也取 {year} 年。"
                                   "市县或单一主体筛选后仅代表其占全省的比例。未识别省份不计，缺金额可能低估。仅作比较，不代表政府债务率。")
                        st.dataframe(table.round(3), hide_index=True, width="stretch", height=255)
                        st.download_button("下载省级财政压力表",table.to_csv(index=False).encode("utf-8-sig"),"财政压力.csv")
                        st.caption("[预算收入汇总](https://lecondata.com/ML6/Sheet1_2025%E5%B9%B431%E4%B8%AA%E7%9C%81%E5%9F%9F%E5%9C%B0%E6%96%B9%E8%B4%A2%E6%94%BF%E4%B8%80%E8%88%AC%E5%85%AC%E5%85%B1%E9%A2%84%E7%AE%97%E6%94%B6%E5%85%A5%28%E4%BA%BF%E5%85%83%29_lecondata.html) · [对外经贸大学 GDP 统计表](https://delab.uibe.edu.cn/docs/2026-04/abbba6bbe4fa433d8d5f3dc85f7a9206.pdf#page=2)")

cities = summarize_by(df, "city").rename(columns={"city": "城市", "province": "省份", "发行人数": "主体数"})
cities["地区"] = cities["省份"] + " · " + cities["城市"]
choices = cities["地区"].tolist()
if tab_compare.open:
    with tab_compare:
        st.subheader("区域到期压力对比")
        st.caption("默认展示估算存量最大的五个地区，可改选最多八个。区间从截止日次日算起，3、6、12 个月为累计值。")
        chosen = st.multiselect("选择对比地区", choices, default=choices[:5], max_selections=8)
        area_comparison = cities[cities["地区"].isin(chosen)].copy()
        if not area_comparison.empty:
            columns = ["地区", "存量余额", "未来3个月到期", "未来6个月到期", "未来12个月到期",
                       "一年内到期占比", "年初至今净融资", "加权票面"]
            fig = go.Figure()
            previous = 0
            for months, label, color in [(3, "3个月内", "#174F9A"), (6, "第4至6个月", "#4082DB"), (12, "第7至12个月", "#9DC6F6")]:
                cumulative = area_comparison[f"未来{months}个月到期"]
                fig.add_bar(y=area_comparison["地区"], x=cumulative - previous, name=label, orientation="h",
                            marker_color=color, hovertemplate="%{y}<br>%{x:,.2f} 亿元<extra>%{fullData.name}</extra>")
                previous = cumulative
            fig.update_layout(barmode="stack")
            fig.update_yaxes(autorange="reversed")
            st.plotly_chart(style_fig(fig, height=250 + 30 * len(area_comparison), title="未来一年到期分布（亿元）"), width="stretch")
            st.dataframe(area_comparison[columns], hide_index=True, width="stretch", column_config={
                **{col: number_col(col) for col in columns[1:]},
                "一年内到期占比": st.column_config.ProgressColumn("一年内到期占比", min_value=0, max_value=100, format="%.1f%%"),
                "加权票面": number_col("加权票面(%)", "%.2f"),
            })
            st.download_button("导出区域对比", area_comparison[columns].to_csv(index=False).encode("utf-8-sig"),
                               file_name=f"区域对比_{asof:%Y%m%d}.csv", mime="text/csv")
        else:
            st.info("请选择需要对比的地区。")

if tab_city.open:
    with tab_city:
        st.subheader("城市全景")
        st.caption("地区根据主体资料或发行人名称推断，省级主体可单列。点击表头可排序。")

        city_summary = cities.copy()
        city_columns = ["省份", "城市", "主体数", "存续债券只数", "存量余额", "未来12个月到期", "年初至今新发", "年初至今到期", "年初至今净融资", "加权票面"]
        city_summary = city_summary[city_columns]

        with st.container():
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
        with st.expander("城市存量与到期排名"):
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
        selected_city = st.selectbox("下钻城市", choices, key="city_drill")
        city_df = df[(df["province"] + " · " + df["city"]) == selected_city]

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

if tab_maturity.open:
    with tab_maturity:
        st.subheader("城市 × 月度到期日历")
        st.caption(
            "按发行人注册地归集，金额为到期规模（按发行规模近似，到期一次性还本）；"
            "口径与左侧“到期口径”一致，切换为回售行权日会重新归月。"
            "默认纳入私募公司债（广义标债口径），仅需公开品种可在左侧取消勾选。"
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
                "首尾月按日截取，合计截止到对应月份同日。缺失规模不计入金额。"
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

if tab_issuer.open:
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
        detail_coupon = weighted_coupon(detail)

        d1, d2, d3, d4 = st.columns(4)
        d1.metric("存量余额", f"{detail_outstanding:,.1f} 亿元")
        d2.metric("未来 12 个月到期", f"{detail_future:,.1f} 亿元")
        d3.metric("年初至今净融资", f"{detail_net:,.1f} 亿元")
        d4.metric("加权票面", f"{detail_coupon:.2f}%" if pd.notna(detail_coupon) else "—")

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

if tab_issue.open:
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
                    .agg(发行只数=("bond_id", "nunique"), 发行规模=("issue_amount", "sum"))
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

if tab_data.open:
    with tab_data:
        st.subheader("数据说明与口径")
        st.markdown(
            "这一页用于检查数据质量和统一计算口径。正式使用前，建议先用模板整理数据，再上传替换内置数据。"
        )

        if is_national:
            st.info("PPN 仅部分覆盖，资料编号不是交易代码。境外债需补录。深交所历史挂牌、短融和超短融的早期记录可能缺失，"
                    "当年到期可能低估。ABS 和 ABN 按发起人或原始权益人初筛。")
        if is_national and (BASE_DIR/"data"/PENDING).exists():
            pending = read_csv(BASE_DIR/"data"/PENDING)
            if "来源编号" in raw:
                pending = pending[~pending["来源编号"].isin(raw["来源编号"])]
            st.caption(f"银行间列表中还有 {len(pending):,} 条缺少详情，未计入任何口径。")
            st.download_button("导出待补详情清单", pending.to_csv(index=False).encode("utf-8-sig"), "待补详情.csv")
        if is_national:
            extras = raw[raw["supplement_source"].ne("")]
            if len(extras):
                with st.expander(f"公开资料及本机补录 · {len(extras)} 条"):
                    st.dataframe(extras[["bond_code","bond_name","issuer","issue_amount","supplement_source"]].rename(
                        columns={v:k for k,v in COLUMN_MAP.items()}), hide_index=True, width="stretch")
        st.subheader("来源覆盖")
        st.caption("截止日为快照计算日期。交易所保留已摘牌历史记录，银行间沿用已采集的详情缓存。")
        overview = raw.groupby(["market", "bond_type"], dropna=False).agg(
            记录数=("bond_id", "size"), 最早起息=("value_date", "min"), 最新起息=("value_date", "max"),
            最早截止日=("data_asof", "min"), 最新截止日=("data_asof", "max"),
            规模披露=("issue_amount", "count"), 票面披露=("coupon", "count"), 回售日披露=("put_date", "count"),
        ).reset_index().rename(columns={"market": "来源", "bond_type": "品种"})
        for col in ("最早起息", "最新起息", "最早截止日", "最新截止日"):
            overview[col] = overview[col].dt.strftime("%Y-%m-%d")
        st.dataframe(overview, hide_index=True, width="stretch")
        candidates = cross_market_candidates(raw)
        if not candidates.empty:
            with st.expander(f"跨市场待复核 · {len(candidates)} 条记录"):
                st.caption("发行人、起息日、到期日及金额相同，来源市场不同。可能是同券跨市场挂牌，汇总保留原记录，未自动扣减。")
                review = candidates.rename(columns={**{v: k for k, v in COLUMN_MAP.items()}, "market": "市场"})
                st.dataframe(review, hide_index=True, width="stretch")
                st.download_button("导出复核清单", review.to_csv(index=False).encode("utf-8-sig"), "跨市场待复核.csv")
        st.caption("同一代码可能由不同市场或主体使用。按市场、代码、发行人和起息日识别重复记录。")
        duplicate_mask = raw["bond_id"].duplicated(keep=False)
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
        q2.metric("债券只数", f"{raw['bond_id'].nunique()}")
        q3.metric("重复记录", f"{int(duplicate_mask.sum())}")
        q4.metric("缺失城市", f"{int(missing_city.sum())}")
        q5.metric("金额缺失", f"{int(amount_missing.sum())}")

        if amount_missing.any():
            st.caption(
                f"有 {int(amount_missing.sum())} 只债券没有发行规模，已从金额统计中剔除，但仍计入只数。"
                "上交所对部分私募债不披露发行规模，属正常情况。"
            )

        problems = raw.loc[
            duplicate_mask | amount_missing | missing_city | missing_issuer | missing_maturity | date_error | amount_error,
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
                ["发行方式", "公募 / 私募 / 定向", "默认按广义标债口径纳入私募公司债，可取消勾选"],
                ["是否PPN", "是 / 否", "PPN 为定向工具，默认不纳入"],
                ["币种", "人民币 / 美元等", "非人民币债券需折算为亿元后再统计"],
                ["发行规模(亿元)", "实际发行规模", "未披露时留空，避免填入计划上限"],
                ["当前余额(亿元)", "数据截止日的存量余额", "用于核对；当前版本按发行规模近似存量，假设到期一次性还本"],
                ["票面利率(%)", "票面利率", "仅按已披露票面的存量余额加权"],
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
    3. 使用侧栏一键更新，或执行 `python scripts/update_all.py`。只想重新生成离线看板时执行 `python scripts/export_html.py`。
    4. 替换后先检查本页的重复代码、缺失城市、日期倒挂和金额缺失，再开始分析。
            """
        )

st.divider()
st.caption("© 2026 孙海天 · sunhaitian@zju.edu.cn · 数据来源于上交所、深交所、中国货币网公开披露，仅供研究参考，不构成投资建议")
