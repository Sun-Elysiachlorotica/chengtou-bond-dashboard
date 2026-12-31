"""解析带文本层的债券披露表。输出供复核的候选，禁止按注册额度或余额推算发行规模。"""
import io
import re
import threading
from datetime import date
from decimal import Decimal

import pandas as pd

_pdf_lock = threading.Lock()
FIELDS = {
    "债券简称": ("债券简称", "证券简称", "债项简称", "债务融资工具简称"),
    "主体原文": ("发行主体", "发行人", "发债主体", "发行人名称"),
    "债券代码": ("债券代码", "证券代码"),
    "起息日": ("起息日", "起息日期"),
    "发行日": ("发行日期", "发行日", "发行时间"),
    "到期日": ("到期日", "到期日期", "兑付日"),
    "回售日": ("回售日期", "回售日", "行权日"),
    "发行规模(亿元)": ("发行规模", "发行金额", "实际发行规模", "实际发行金额", "发行总额"),
    "票面利率(%)": ("票面利率", "发行利率", "票面利率%", "发行利率%"),
}


def clean(value):
    return re.sub(r"\s+", "", value or "").replace("（", "(").replace("）", ")")


def parse_date(text):
    m = re.fullmatch(r"(\d{4})[年/.-](\d{1,2})[月/.-](\d{1,2})日?", text)
    if m:
        try:
            return date(*map(int, m.groups())).isoformat()
        except ValueError:
            pass
    return ""


def number(text):
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", text):
        return ""
    value = Decimal(text.replace(",", ""))
    return str(value) if value > 0 else ""


def table_rows(rows, page, unit="", source=""):
    header = None
    for row in rows:
        cells = list(map(clean, row))
        keys = [re.sub(r"\((?:人民币)?(?:亿元|万元|元|%)\)$", "", c) for c in cells]
        cols = {k: keys.index(alias) for k, aliases in FIELDS.items() for alias in aliases if alias in keys}
        if "债券简称" in cols:
            header = cols if "发行规模(亿元)" in cols and "到期日" in cols else None
            if header:
                label = cells[cols["发行规模(亿元)"]]
                local_unit = next((u for u in ("亿元","万元","元") if u in label), unit)
                width = len(cells)
            continue
        if not header or width != len(cells):
            continue
        item = {key: cells[header[key]] if key in header else "" for key in FIELDS}
        name = item["债券简称"]
        if not name or re.search("合计|小计|总计|尚未发行",name):
            continue
        notes = []
        for field in ("发行日","起息日","到期日","回售日"):
            original = item[field]
            item[field] = parse_date(original)
            if original.strip("-—/") and not item[field]:
                notes.append(field+"格式待核")
        start = item["起息日"] or item["发行日"]
        if not start or not item["到期日"] or start >= item["到期日"]:
            notes.append("日期不完整或倒挂")
        if item["回售日"] and not start < item["回售日"] <= item["到期日"]:
            notes.append("回售日异常")
        amount = number(item["发行规模(亿元)"])
        divisor = {"亿元":1, "万元":10000, "元":100000000}.get(local_unit)
        if not amount or not divisor or re.search(r"美元|港元|欧元|USD|HKD|境外", "".join(cells), re.I):
            notes.append("币种、单位或金额待核")
            item["发行规模(亿元)"] = ""
        else:
            item["发行规模(亿元)"] = format(Decimal(amount)/divisor, "f")
        item["票面利率(%)"] = number(item["票面利率(%)"].rstrip("%"))
        item.update(页码=page, 依据=f"{source}#page={page}", 核对提示="、".join(notes), 原文=" | ".join(cells))
        yield item


def extract_pdf(payload, source, unit=""):
    import pdfplumber
    import pypdfium2 as pdfium
    found, result = set(), []
    with _pdf_lock:
        with pdfium.PdfDocument(payload) as pdf:
            for i, page in enumerate(pdf):
                text = page.get_textpage()
                try:
                    value = clean(text.get_text_bounded())
                    if re.search("PPN|债券简称|证券简称|债项简称|债务融资工具简称", value, re.I):
                        found.add(i+1)
                finally:
                    text.close()
                    page.close()
        if not found:
            return []
        with pdfplumber.open(io.BytesIO(payload), pages=sorted(found)) as pdf:
            for page in pdf.pages:
                for rows in page.extract_tables():
                    result.extend(table_rows(rows, page.page_number, unit, source))
                page.close()
    return result


def review(rows, raw, issuer):
    """候选与现有券核对。限定单个主体，简称歧义和跨市场同券保留人工复核。"""
    candidates = {}
    for row in rows:
        name = row["债券简称"].upper()
        key = (row["主体原文"], name)
        if key in candidates:
            prev = candidates[key]
            if any(prev[k] != row[k] for k in ("债券代码","发行日","到期日","发行规模(亿元)","起息日","回售日","票面利率(%)","核对提示")):
                prev["核对提示"] = "重复披露有冲突"
            continue
        candidates[key] = row.copy()
    records = raw[raw["issuer"].eq(issuer)]
    def comparable(name):
        return re.sub(r"\((绿色|科创票据)\)$", "", clean(name).upper())
    names = records["bond_name"].map(comparable)
    all_names = set(raw["bond_name"].map(comparable))
    codes = set(raw["bond_code"])
    for (_, name), r in candidates.items():
        match = records[names.eq(comparable(name))]
        owner = r["主体原文"]
        if owner and clean(issuer) != clean(owner):
            r["核对提示"] += " 发行主体不匹配，核对子公司"
        if r["债券代码"] and not re.fullmatch(r"[a-zA-Z0-9.\-]+", r["债券代码"]):
            r["核对提示"] += " 代码异常"
        if r["核对提示"] or len(match)>1:
            r["建议"] = "待复核"
        elif len(match):
            old = match.iloc[0]
            if (pd.isna(old["value_date"])
                    or (r["起息日"] and str(old["value_date"])[:10] != r["起息日"])
                    or str(old["maturity_date"])[:10] != r["到期日"]
                    or (r["债券代码"] and r["债券代码"].split(".")[0] != old["bond_code"])):
                r["建议"] = "身份冲突"
            elif pd.notna(old["issue_amount"]) and old["issue_amount"]>0:
                r["建议"] = "已收录" if abs(old["issue_amount"]-float(r["发行规模(亿元)"]))<0.0001 else "金额冲突"
            else:
                r.update(建议="补金额", 债券代码=old["bond_code"], 起息日=str(old["value_date"])[:10], 数据来源=old["data_source"])
        elif re.fullmatch(r"\d{2}[^|]+PPN\d{3}[A-Z]?", name) and r["起息日"]:
            if comparable(name) in all_names or (
                r["债券代码"] and r["债券代码"].split(".")[0] in codes
            ):
                r["建议"] = "跨主体或代码冲突"
                continue
            r.update(建议="新增PPN", 数据来源="募集说明书", 债券代码=r["债券代码"] or "资料-"+name)
        else:
            r["建议"] = "核实起息日或跨市场身份"
    result = pd.DataFrame(candidates.values())
    if not result.empty:
        collision = result["债券简称"].map(comparable).duplicated(keep=False)
        collision |= result["债券代码"].ne("") & result["债券代码"].str.split(".", regex=False).str[0].duplicated(keep=False)
        result.loc[collision, "建议"] = "重复或主体冲突"
        result.loc[result["核对提示"].ne(""), "建议"] = "待复核"
    return result



def selected_csv(selected, raw, issuer, cutoff):
    owner = raw[raw["issuer"].eq(issuer)].iloc[0]
    result = []
    for r in selected:
        if r["建议"] == "新增PPN" and r["起息日"] > str(cutoff)[:10]:
            raise ValueError("起息日晚于快照截止日")
        if r["建议"] not in ("补金额","新增PPN"):
            raise ValueError("存在不可直接写入的候选")
        record = {k:r[k] for k in ("债券简称","债券代码","发行规模(亿元)","起息日","到期日","数据来源")}
        record.update(发行人=issuer, 数据截止日=str(cutoff)[:10], 币种="人民币", 补录依据=r["依据"])
        if r["建议"] == "新增PPN":
            record.update(省份=owner["province"],城市=owner["city"],债券类型="定向工具（PPN）",
                          发行方式="定向", 是否PPN="是", 回售日=r["回售日"])
            record["票面利率(%)"] = r["票面利率(%)"]
        result.append(record)
    return pd.DataFrame(result).to_csv(index=False).encode("utf-8-sig")

def main():
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser(description="批量解析 PDF 表格，生成复核清单，不改动快照")
    parser.add_argument("pdf", nargs="+", type=Path)
    parser.add_argument("--unit", choices=["亿元", "万元", "元"], default="")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".csv" or args.output.exists():
        parser.error("请指定新的 CSV 路径")
    rows = []
    for path in args.pdf:
        found = extract_pdf(path.read_bytes(), path.name, args.unit)
        print(f"{path.name} 识别 {len(found)} 行")
        rows.extend(found)
    if not rows:
        raise SystemExit("未识别到带发行规模和到期日的表格")
    pd.DataFrame(rows).to_csv(args.output, index=False, encoding="utf-8-sig", mode="x")


if __name__ == "__main__":
    main()
