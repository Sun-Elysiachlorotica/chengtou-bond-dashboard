"""地方国企研究口径、可追溯的主体资料和本机 SQLite 工作库。"""
from __future__ import annotations

import hashlib
import io
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import pandas as pd
from filelock import FileLock

if __package__:
    from .sources import snapshot_paths
    from .storage import write_csv
else:
    from sources import snapshot_paths
    from storage import write_csv

TIERS = ("狭义城投", "广义城投", "泛城投", "地方国企")
SEEDS = Path(__file__).with_name("issuer_seeds.csv")
PUBLIC_RECORDS = SEEDS.with_name("public_records.csv")
DB = "market.sqlite"
REVIEWS = "issuer_reviews.csv"
SUPPLEMENT = "supplement.csv"
PENDING = "pending.csv"
SCHEMA = "4.0"
VERIFIED = SEEDS.with_name("verified_issues.csv")
LOCAL_CONTROL = "control_local.csv"
CONTROL = SEEDS.with_name("control.csv")
FISCAL = SEEDS.with_name("fiscal.csv")
FINANCE = "金融|融资租赁|金控|银行|保险|证券|信托|保理|担保"
PUBLIC = "地铁|轨道|高速|交通|交投|铁路|公路|机场|港口|港务|公交|水务|供水|水利|环保|公用|燃气|供热|热力|文旅|旅游|农业|乡村|能源|停车"
CORE = "城投|城建|城市建设|城市投资|市政|基础设施|土地开发|旧城改造|棚户区|安居|保障房|园区开发|开发区建设|城市开发|城市更新"
REVIEW_COLS = ["发行人", "层级", "功能", "省份", "城市", "实际控制人", "曾用名", "依据",
               "所属集团", "统一社会信用代码", "曾为平台", "转型状态", "金融类"]


def read_csv(path):
    return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")


def norm(name):
    return re.sub(r"\s+", "", str(name)).replace("（", "(").replace("）", ")")


def save_review(directory, record):
    name = record.get("发行人", "").strip()
    if not name or not record.get("依据", "").strip() or str(record.get("层级")) not in ("-1","0","1","2","3","4"):
        raise ValueError("请填写主体名称、分类层级和依据")
    path = directory / REVIEWS
    with FileLock(str(directory / ".update.lock"), timeout=2):
        prior = read_csv(path) if path.exists() else pd.DataFrame(columns=REVIEW_COLS)
        prior = prior[prior["发行人"].map(norm) != norm(name)]
        write_csv(pd.concat([prior, pd.DataFrame([record], columns=REVIEW_COLS)], ignore_index=True), path)


def save_supplement(directory, payload):
    rows = read_csv(io.BytesIO(payload))
    cols = ["发行人","债券代码","债券简称","起息日","到期日","发行规模(亿元)","数据来源","数据截止日","币种","补录依据"]
    for field in cols:
        if rows.empty or field not in rows or rows[field].str.strip().eq("").any():
            raise ValueError(f"补录文件缺少 {field}")
    dates = [pd.to_datetime(rows[c], errors="coerce", format="%Y-%m-%d") for c in ("起息日","到期日","数据截止日")]
    if any(d.isna().any() for d in dates) or (dates[0] >= dates[1]).any():
        raise ValueError("请核对起息日、到期日和截止日")
    if not rows["币种"].isin(["人民币","CNY","RMB"]).all():
        raise ValueError("请先将外币按人民币亿元折算，并在依据中注明汇率与日期")
    if not pd.to_numeric(rows["发行规模(亿元)"], errors="coerce").between(0, 1e8, inclusive="neither").all():
        raise ValueError("补录金额应为正数，单位为人民币亿元")
    allowed = set(cols + ["省份","城市","区县","债券类型","是否PPN","发行方式","票面利率(%)","回售日","实际兑付日","债券全称"])
    rows = rows[[c for c in rows if c in allowed]].copy()
    with FileLock(str(directory / ".update.lock"), timeout=2):
        dest = directory / SUPPLEMENT
        if dest.exists():
            rows = pd.concat([read_csv(dest),rows],ignore_index=True)
        write_csv(rows.drop_duplicates(["数据来源","发行人","债券代码","起息日"],keep="last"),dest)


def control_index(edges, seeds):
    """仅沿披露的控制关系穿透。少数股权须另有控制依据，集团名称不产生控制关系。"""
    parents = {}
    via = {}
    for edge in edges.to_dict("records"):
        name, owner = norm(edge["主体"]), edge["控制方"].strip()
        if not name or not owner or not edge["依据"].strip() or name in parents:
            raise ValueError(f"控制关系缺失或重复，请复核 {name}")
        via[name] = edge.get("披露中间层", "")
        parents[name] = (owner, edge["披露持股(%)"], edge["依据"])
    for row in seeds.to_dict("records"):
        if row["实际控制人"]:
            parents.setdefault(norm(row["发行人"]), (row["实际控制人"], "", row["依据"]))
    paths = {}
    for start in parents:
        seen, steps, sources = set(), [], []
        current = start
        while norm(current) in parents:
            key = norm(current)
            if key in seen:
                raise ValueError(f"控制链循环，请复核 {start}")
            seen.add(key)
            current, share, source = parents[key]
            if via.get(key):
                steps.append(via[key])
            steps.append(current + (f"〔{share}〕" if share else ""))
            sources.append(source)
        if not re.search(r".+(国资委|人民政府|管委会|财政局|财政厅|国有资产监督管理委员会|国有资产管理局)$", current) or current.startswith(("国务院","中央")):
            continue
        paths[start] = (current, " → ".join(steps), " ".join(dict.fromkeys(sources)))
    return paths


def combined_edges(local=None):
    base = read_csv(CONTROL)
    if local is None:
        return base
    required = ["主体", "控制方", "省份", "层级", "功能", "依据"]
    if local.empty or any(k not in local or local[k].str.strip().eq("").any() for k in required):
        raise ValueError("请按模板填写主体、控制方、省份、层级、功能和依据")
    if not local["层级"].isin(["1","2","3","4"]).all() or not local["省份"].isin(fiscal_data()["省份"]).all():
        raise ValueError("层级应为 1 至 4，省份请填写省级行政区全称")
    if "金融类" in local and not local["金融类"].isin(["是","否",""]).all():
        raise ValueError("金融类只允许是、否或空白")
    prior = base[~base["主体"].map(norm).isin(local["主体"].map(norm))]
    combined = pd.concat([prior,local.reindex(columns=base.columns)],ignore_index=True).fillna("")
    paths = control_index(combined, read_csv(SEEDS))
    if not local["主体"].map(norm).isin(paths).all():
        raise ValueError("控制链未到达已知地方国资委、政府、管委会或财政部门，请补齐中间关系")
    return combined


def save_controls(directory, payload):
    records = read_csv(io.BytesIO(payload))
    combined_edges(records)
    with FileLock(str(directory / ".update.lock"), timeout=2):
        write_csv(records.reindex(columns=read_csv(CONTROL).columns), directory / LOCAL_CONTROL)


def fiscal_data():
    frame = pd.read_csv(FISCAL)
    if (frame.duplicated(["省份","年度"]).any() or frame.isna().any().any()
            or not frame[["一般公共预算收入","GDP"]].gt(0).all().all()):
        raise ValueError("财政数据缺失、重复或分母非正")
    return frame


def pressure(df, asof):
    # 所有分子均由当前筛选计算。历史净融资与 GDP 同年。
    base = fiscal_data()
    base = base[base["年度"] < asof.year]
    if base.empty:
        return pd.DataFrame()
    year = int(base["年度"].max())
    base = base[base["年度"] == year]
    flows = (df["value_date"].dt.year.eq(year).astype(int)
             - df["repay_date"].dt.year.eq(year).astype(int)) * df["issue_amount"]
    amounts = df.assign(年度净融资=flows).groupby("province").agg(
        估算存量=("outstanding_asof","sum"), 未来一年到期=("future_12m_amount","sum"),
        年度净融资=("年度净融资","sum"))
    result = base.merge(amounts, left_on="省份", right_index=True)
    for field, denominator in [("估算存量","一般公共预算收入"),("未来一年到期","一般公共预算收入"),("年度净融资","GDP")]:
        result[field + ("/GDP(%)" if denominator == "GDP" else "/收入(%)")] = 100 * result[field] / result[denominator]
    return result.sort_values("估算存量/收入(%)", ascending=False)


def classify(frame, directory):
    facts = read_csv(SEEDS)
    local = directory / LOCAL_CONTROL
    edges = combined_edges(read_csv(local) if local.exists() else None)
    paths = control_index(edges, facts)
    extra = edges[edges["主体"].map(norm).isin(paths)].rename(columns={"主体":"发行人"})
    facts = pd.concat([facts, extra], ignore_index=True).fillna("")
    facts["证据"] = "公开资料"
    if local.exists():
        facts.loc[facts["发行人"].map(norm).isin(read_csv(local)["主体"].map(norm)), "证据"] = "人工复核"
    if (directory / REVIEWS).exists():
        manual = read_csv(directory / REVIEWS)
        manual["证据"] = "人工复核"
        facts = pd.concat([facts, manual], ignore_index=True)
    facts = facts.fillna("")
    lookup = {}
    for record in facts.to_dict("records"):
        for name in [record["发行人"], *record.get("曾用名", "").split("|")]:
            if name.strip():
                lookup[norm(name)] = record
    data = frame.copy()
    for col in ("所属集团","统一社会信用代码","省份","城市","行政层级","区县","是否城投"):
        if col not in data:
            data[col] = ""
    unresolved = data["发行人"].isin(["", "-", "--", "---"])
    if "债券全称" in data:
        title = data["债券全称"].str.extract(r"^(.+?公司)(?:公开发行|非公开发行|[12]\d{3}年)", expand=False)
        data.loc[unresolved, "发行人"] = title.fillna("未披露主体 · " + data["债券代码"])[unresolved]
    data["原发行人"] = data["发行人"]
    data["_key"] = data["发行人"].map(norm)
    data["发行人"] = data["_key"].map(lambda n: lookup.get(n, {}).get("发行人", n))
    tagged = set(data.loc[data["是否城投"].eq("是"), "发行人"])
    issuers = []
    for name in data["发行人"].unique():
        fact = lookup.get(norm(name))
        if fact:
            row = dict(fact)
        else:
            tier, role = 0, "待复核"
            if name in tagged and not re.search("专项计划|资产支持证券|未披露主体|[；;、]", name):
                if re.search(PUBLIC, name):
                    tier, role = 2, "公共服务与交通"
                elif re.search(CORE, name):
                    tier, role = 1, "城市建设"
                else:
                    tier, role = 3, "综合投资与开发"
            row = {"发行人":name, "层级":tier, "功能":role, "证据":"规则初筛" if tier else "待复核",
                   "依据":"名称及行政区划初筛，产权未验证" if tier else "缺少足以纳入的主体证据"}
        row["层级"] = int(row["层级"])
        row["金融类"] = row.get("金融类") or ("是" if re.search(FINANCE, name) else "否")
        chain = paths.get(norm(name))
        if row["证据"] == "人工复核" and not row.get("控制方"):
            controller = row.get("实际控制人")
            chain = (controller, controller, row["依据"]) if controller else None
        if chain:
            row["实际控制人"], row["控制链"], row["穿透依据"] = chain
            if " → " in row["控制链"] and not row.get("所属集团"):
                row["所属集团"] = row["控制链"].split(" → ")[-2].split("〔")[0]
        issuers.append(row)
    registry = pd.DataFrame(issuers).set_index("发行人")
    for col in ["省份", "城市", "所属集团", "统一社会信用代码", "实际控制人", "曾用名", "曾为平台", "转型状态",
                "功能", "依据", "证据", "金融类", "层级", "控制链", "穿透依据"]:
        values = registry[col] if col in registry else pd.Series(dtype=str)
        mapped = data["发行人"].map(values)
        if col in data:
            mapped = mapped.where(mapped.fillna("").ne(""), data[col])
        data[col] = mapped.fillna("")
    data["层级"] = data["层级"].astype(int)
    data["是否城投"] = data["层级"].between(1, 3).map({True:"是", False:"否"})
    data["所属集团"] = data["所属集团"].mask(data["所属集团"].eq(data["原发行人"]), data["发行人"])
    data.loc[data["城市"].str.endswith("省本级"), ["行政层级", "区县"]] = ["省级", "省本级"]
    data["是否永续"] = (data["债券简称"] + data.get("债券全称", "")).str.contains("永续|可续期").map({True:"是", False:"未标明"})
    data = data.drop(columns="_key")
    # 同市场、同代码、同起息日、同主体才合并。跨市场保留待复核。
    data["_market"] = data["数据来源"].str.extract("(上海证券交易所|深圳证券交易所|中国货币网)", expand=False).fillna(data["数据来源"])
    keys = ["_market","债券代码","起息日","发行人"]
    repeated = data.duplicated(keys, keep=False)
    if repeated.any():
        block = data.loc[repeated].copy()
        for col in block.columns.difference(keys):
            block[col] = block[col].mask(block[col].eq("")).groupby([block[k] for k in keys]).ffill().fillna("")
        data.loc[repeated] = block
    data = data.drop_duplicates(keys,keep="last").drop(columns="_market")
    return data.reset_index(drop=True)


def inputs(directory):
    return snapshot_paths(directory) + [p for p in (SEEDS, directory / LOCAL_CONTROL, directory / REVIEWS, directory / SUPPLEMENT,
                                                   directory / PENDING) if p.exists()]


def signature(directory):
    # 桌面版每次解包时间不同，内置资料按内容判定。
    assets = hashlib.sha256(SEEDS.read_bytes() + PUBLIC_RECORDS.read_bytes() + CONTROL.read_bytes() + VERIFIED.read_bytes()).hexdigest()
    return repr((SCHEMA, assets,
                 [(p.name,p.stat().st_size,p.stat().st_mtime_ns) for p in inputs(directory) if p != SEEDS]))


def apply_verified(full, checks):
    """只处理五项身份一致的上交所空金额行。新行情和手工值优先。"""
    keys = ["债券代码", "债券简称", "发行人", "起息日", "到期日"]
    missing = full["发行规模(亿元)"].isin(["", "0", "0.0"])
    scope = missing & full["数据来源"].str.startswith("上海证券交易所")
    if not scope.any():
        return full
    check = checks.set_index(keys, verify_integrity=True)
    matched = check.reindex(pd.MultiIndex.from_frame(full.loc[scope, keys]))
    matched.index = full.index[scope]
    add = matched[matched["结论"].eq("补金额")]
    for field in ["发行规模(亿元)", "补录依据"]:
        full.loc[add.index, field] = add[field]
    return full.drop(index=matched.index[matched["结论"].eq("未发行")])


def build_database(directory, stamp):
    frames = []
    for path in snapshot_paths(directory):
        df = read_csv(path)
        df["来源文件"] = path.name
        frames.append(df)
    if not frames:
        raise ValueError("没有全国数据文件")
    if (directory / "bonds_exchange_all.csv").exists():
        public = read_csv(PUBLIC_RECORDS)
        public["数据截止日"] = max(df["数据截止日"].max() for df in frames)
        public["来源文件"] = PUBLIC_RECORDS.name
        frames.append(public)
    if (directory / SUPPLEMENT).exists():
        extra = read_csv(directory / SUPPLEMENT)
        for col in ["发行人","债券代码","债券简称","起息日","到期日","发行规模(亿元)","数据来源","数据截止日","币种"]:
            if col not in extra or extra[col].eq("").any():
                raise ValueError(f"补录文件缺少 {col}")
        if not extra["币种"].isin(["人民币","CNY","RMB"]).all():
            raise ValueError("请先把境外债金额折算为人民币亿元并标记币种为人民币")
        extra["来源文件"] = SUPPLEMENT
        extra["是否城投"] = "待核"
        frames.append(extra)
    full = pd.concat(frames, ignore_index=True).fillna("")
    for field in ("债券类型", "发行方式", "债券简称"):
        if field not in full:
            full[field] = ""
    if "补录依据" not in full:
        full["补录依据"] = ""
    correction = (full["债券代码"].eq("102280765") & full["发行人"].eq("江苏高科技投资集团有限公司")
                  & full["起息日"].eq("2022-04-13") & full["发行规模(亿元)"].isin(["","0","0.0"]))
    full.loc[correction, "发行规模(亿元)"] = "5"
    full.loc[correction, "补录依据"] = "https://static.sse.com.cn/bond/bridge2/disclosure/announcement/c/202407/046038_20240701_3BUR.pdf#page=65"
    reported = full["来源文件"].eq(PUBLIC_RECORDS.name)
    # 有些募集说明书仅披露发行日。正式来源出现后按发行人和年度简称替换临时记录。
    names = full["债券简称"].map(norm).str.upper().str.replace(r"\((绿色|科创票据)\)$","",regex=True)
    ppn_keys = [full["发行人"].map(norm), names]
    full = full[~(reported & (~reported).groupby(ppn_keys).transform("any"))].copy()
    if "是否PPN" not in full:
        full["是否PPN"] = ""
    ppn = (full["是否PPN"].str.lower().isin(["是","y","1","true"])
           | full["债券类型"].str.contains("PPN|定向工具", case=False)
           | full["债券简称"].str.contains("PPN", case=False)
           | full["发行方式"].str.contains("定向"))
    full["是否PPN"] = ppn.map({True:"是", False:"否"})
    data = apply_verified(classify(full, directory), read_csv(VERIFIED))
    data["金额依据"] = "市场快照"
    data.loc[data["来源文件"].eq(SUPPLEMENT), "金额依据"] = "人工补录"
    data.loc[data["来源文件"].eq(PUBLIC_RECORDS.name), "金额依据"] = "披露文件"
    data.loc[data["补录依据"].ne("") & ~data["来源文件"].isin([SUPPLEMENT, PUBLIC_RECORDS.name]), "金额依据"] = "逐券核对"
    data.loc[~pd.to_numeric(data["发行规模(亿元)"], errors="coerce").gt(0), "金额依据"] = "金额待核"
    data["产权依据"] = data["证据"].replace({"公开资料":"主体资料"})
    data.loc[data["控制链"].ne("") & data["证据"].eq("公开资料"), "产权依据"] = "已披露实控人"
    issuer_fields = ["发行人","层级","功能","金融类","证据","依据","实际控制人","所属集团","统一社会信用代码",
                     "曾用名","曾为平台","转型状态","省份","城市","行政层级"]
    issuer_fields.extend(["控制链","穿透依据"])
    issuers = data[issuer_fields].drop_duplicates("发行人")
    pending = read_csv(directory / PENDING) if (directory / PENDING).exists() else pd.DataFrame(columns=["来源编号","发行人","品种"])
    if "来源编号" in data:
        pending = pending[~pending["来源编号"].isin(data["来源编号"])]
    with tempfile.NamedTemporaryFile(dir=directory, suffix=".sqlite", delete=False) as tmp:
        dest = Path(tmp.name)
    try:
        with closing(sqlite3.connect(dest)) as db:
            data.to_sql("bonds", db, index=False, chunksize=2000)
            issuers.to_sql("issuers", db, index=False)
            pending.to_sql("pending", db, index=False)
            db.executescript("CREATE UNIQUE INDEX issuer_key ON issuers(发行人); CREATE INDEX bond_name ON bonds(发行人);"
                             "CREATE INDEX bond_code ON bonds(债券代码); CREATE INDEX scopes ON bonds(层级,金融类);"
                             "CREATE TABLE metadata(stamp TEXT);")
            db.execute("INSERT INTO metadata VALUES (?)", (stamp,))
            db.commit()
        if stamp != signature(directory):
            raise RuntimeError("数据正在更新，请刷新重试")
        dest.replace(directory / DB)
    finally:
        dest.unlink(missing_ok=True)


def database(directory):
    directory = Path(directory)
    path = directory / DB
    with FileLock(str(directory / ".market.lock"), timeout=120):
        stamp = signature(directory)
        if path.exists():
            try:
                with closing(sqlite3.connect(path)) as db:
                    if db.execute("SELECT stamp FROM metadata").fetchone() == (stamp,):
                        return path
            except sqlite3.DatabaseError:
                pass
        build_database(directory, stamp)
    return path


def national_frame(directory, all_rows=True):
    with closing(sqlite3.connect(database(directory))) as db:
        query = "SELECT * FROM bonds" + ("" if all_rows else " WHERE 层级 BETWEEN 1 AND 4")
        return pd.read_sql_query(query, db)


def comparison(df):
    rows = []
    for n, label in enumerate(TIERS, 1):
        pool = df[df["tier"].between(1,n)]
        delta = pool[pool["tier"].eq(n)]
        rows.append({"口径":label, "主体数":pool["issuer"].nunique(), "新增主体":delta["issuer"].nunique(),
                     "存续主体":pool.loc[pool["is_outstanding"], "issuer"].nunique(),
                     "估算存量":pool["outstanding_asof"].sum(), "新增存量":delta["outstanding_asof"].sum(),
                     "未来12个月到期":pool["future_12m_amount"].sum(), "新增到期":delta["future_12m_amount"].sum(),
                     "年内净融资":pool["ytd_new_amount"].sum()-pool["ytd_mat_amount"].sum(),
                     "新增加权票面(%)":delta["coupon_value"].sum()/delta["coupon_weight"].sum()
                     if delta["coupon_weight"].sum()>0 else None})
    return pd.DataFrame(rows)
