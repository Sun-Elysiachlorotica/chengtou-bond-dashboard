"""Public SSE issuer disclosures. Keep each document separate, never sum snapshots."""

import argparse
import calendar
from datetime import date, timedelta
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import time

import pdfplumber
import pypdfium2 as pdfium

if __package__:
    from .fetch_disclosures import download, query
else:
    from fetch_disclosures import download, query

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "data/disclosures.json"
CACHE = ROOT / "scripts/.cache/disclosures"
HOST = "https://static.sse.com.cn"
KINDS = ("募集说明书", "年度报告", "半年度报告")
NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
UNIT = r"(亿元|万元|元)"
ANNUAL = re.compile(
    rf"报告期初和报告期末[，,]发行人合并报表范围内公司有息债务余额分别为{NUMBER}亿元[和、及]({NUMBER})亿元"
)
DATE = r"(20\d\d)年(\d{1,2})月(?:末|(\d{1,2})日)"
TOTAL = re.compile(
    DATE
    + rf"[，,]?(发行人|本公司|公司)(合并口径|合并范围内|合并报表范围内)?(?:的)?有息(?:债务|负债)(?:余额|总额|总计|规模|合计)?(?:为|共计|达|共)?({NUMBER})"
    + UNIT
)


def compact(s):
    return re.sub(r"\s+", "", s or "").replace("，", ",")


def amount(s, unit):
    if not re.fullmatch(NUMBER, s):
        return None
    value = (
        Decimal(s.replace(",", "")) / {"亿元": 1, "万元": 10000, "元": 100000000}[unit]
    )
    if 0 < value < 100000:
        return float(value)


def day(match):
    y, m, d = match.groups()[:3]
    try:
        return date(
            int(y), int(m), int(d or calendar.monthrange(int(y), int(m))[1])
        ).isoformat()
    except ValueError:
        return ""


def totals(texts, title, published):
    seen = {}
    years = set(re.findall(r"20\d{2}", title))
    for page, s in enumerate(texts, 1):
        matches = []
        if "年度报告" in title and len(years) == 1:
            end = next(iter(years)) + ("-06-30" if "半年度" in title else "-12-31")
            for m in ANNUAL.finditer(s):
                matches.append((end, "合并", amount(m[1], "亿元")))
        if "募集说明书" in title:
            normalized = re.sub(r"(20\d\d)年末", r"\1年12月末", s)
            for m in TOTAL.finditer(normalized):
                matches.append(
                    (day(m), "合并" if m[5] else "原文未明示合并", amount(m[6], m[7]))
                )
        for end, scope, value in matches:
            if end and end <= published and value:
                seen.setdefault(
                    (end, scope, value),
                    dict(period=end, scope=scope, value=value, page=page),
                )
    return list(seen.values())


def details(texts, tables):
    previous = None
    for page, blocks in sorted(tables.items(), key=lambda item: int(item[0])):
        page = int(page)
        text = texts[page - 1]
        for table in blocks:
            if not table:
                continue
            h = [compact(x) for x in table[0]]

            def col(pattern):
                return next(
                    (i for i, name in enumerate(h) if re.search(pattern, name)), None
                )

            kind = col("非标融资.*类型")
            who = col("融资主体")
            money = col("余额|融资金额|^金额")
            due = col("偿付日|到期日")
            lender = col("资金提供|资金来源|资金方")
            rate = col("成本|利率")
            if None in (kind, who, money, due):
                continue
            head = text.split("非标融资具体类型")[0][-170:]
            if (
                page > 1
                and len(text.split("非标融资具体类型")[0]) < 95
                and not re.search("单位|非标融资情况", head)
            ):
                prior = texts[page - 2][-120:]
                if re.search(r"单位[:：]?(?:人民币)?(?:万|亿)?元[,、%]*$", prior):
                    head = prior
            units = re.findall(UNIT, h[money]) or re.findall(
                r"单位[:：]?(?:人民币)?" + UNIT + r"(?=、|,|%|序号|非标|融资主体|$)",
                head[-48:],
            )
            dates = list(re.finditer(DATE + r"[^。]{0,32}非标融资", head))
            period = day(dates[-1]) if dates else ""
            year = re.search(r"(20\d\d)年末[^。]{0,30}非标融资", head)
            if year and not period:
                period = year[1] + "-12-31"
            unit = units[-1] if units else ""
            if previous and previous[0] + 1 == page and previous[1] == h:
                unit = unit or previous[2]
                period = period or previous[3]
            previous = (page, h, unit, period)
            for index, row in enumerate(table[1:], 1):

                def cell(i):
                    return compact(row[i]) if i is not None and i < len(row) else ""

                raw = cell(money)
                if not re.fullmatch(NUMBER, raw) or not cell(kind):
                    continue
                if re.search("合计|小计|总计", "".join(map(compact, row))):
                    continue
                # Some filings label a table in billions of RMB but print values in ten-thousands.
                # Keep the published unit and raw string even if conversion is unsafe.
                converted = amount(raw, unit) if unit else None
                if unit == "亿元" and any(
                    (amount(compact(r[money]), unit) or 0) > 1000
                    or re.fullmatch(r"[0-9]{1,3},[0-9]{3}.*", compact(r[money]))
                    for r in table[1:]
                    if len(r) > money
                ):
                    converted = None
                yield dict(
                    page=page,
                    row=index,
                    kind=cell(kind),
                    borrower=cell(who),
                    lender=cell(lender),
                    cost=cell(rate),
                    due=cell(due),
                    period=period,
                    metric="余额" if "余额" in h[money] else "金额",
                    raw=raw,
                    unit=unit,
                    value=converted,
                )


def parse(path, meta):
    texts = []
    with pdfium.PdfDocument(str(path)) as doc:
        for p in doc:
            t = p.get_textpage()
            texts.append(compact(t.get_text_bounded()))
            t.close()
            p.close()
    pages = [i + 1 for i, s in enumerate(texts) if "非标" in s and "融资主体" in s]
    tables = {}
    if pages:
        with pdfplumber.open(path, pages=pages) as doc:
            for p in doc.pages:
                tables[p.page_number] = p.extract_tables()
                p.close()
    if not any(texts):
        raise ValueError("empty PDF")
    return records(meta, texts, tables)


def records(meta, texts, tables):
    return {
        **meta,
        "totals": totals(texts, meta["title"], meta["published"]),
        "items": list(details(texts, tables)),
    }


def issuer_list():
    html = (ROOT / "城投债看板.html").read_text("utf8")
    data = json.loads(html.split("const D = ", 1)[1].split(";\nconst ASOF", 1)[0])
    return sorted(
        {data["issuer"][r[2]] for r in data["b"] if r[20] and not r[21]},
        key=len,
        reverse=True,
    )


def candidates(docs, names):
    for d in docs:
        title = compact(d["title"])
        path = d["url"] or ""
        if not re.fullmatch(r"/disclosure/[\w./-]+\.pdf", path, re.I) or ".." in path:
            continue
        if not any(k in title for k in KINDS) or re.search(
            "摘要|受托|代理|公告|评级|意见|英文|法律", title
        ):
            continue
        issuer = next((n for n in names if title.startswith(n)), None)
        if issuer:
            yield dict(
                issuer=issuer, published=d["sseDate"][:10], title=title, url=HOST + path
            )


def key(meta):
    return hashlib.sha256(meta["url"].encode()).hexdigest()[:24]


def write(store):
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(store, ensure_ascii=False, sort_keys=True, indent=1) + "\n", "utf8"
    )
    tmp.replace(STORE)


def recent():
    today = date.today()
    for kind in KINDS:
        try:
            for page in range(1, 11):
                time.sleep(0.6)
                batch = query(
                    kind,
                    (today - timedelta(days=21)).isoformat(),
                    today.isoformat(),
                    page,
                    500,
                )
                yield from batch["data"] or []
                if page * 500 >= batch["total"]:
                    break
        except Exception as e:
            print(f"::warning::SSE {kind}: {e}")


def update(limit):
    CACHE.mkdir(exist_ok=True, parents=True)
    store = json.loads(STORE.read_text("utf8"))
    names = issuer_list()
    if not 1 <= limit <= 150:
        raise ValueError("Choose 1 to 150 documents per run")
    new = list(candidates(recent(), names))
    print("catalog matches", len(new))
    queue = store["queue"]
    for m in new:
        if key(m) not in store["done"]:
            queue[key(m)] = m
    # Reserve slots for older disclosures during annual-report season.
    ordered = sorted(
        queue,
        key=lambda k: (
            queue[k].get("attempts", 0),
            -int(queue[k]["published"].replace("-", "")),
        ),
    )
    backlog = [
        k
        for k in ordered
        if queue[k]["published"] < (date.today() - timedelta(days=21)).isoformat()
    ]
    ordered = list(dict.fromkeys(ordered[: limit - limit // 3] + backlog + ordered))
    success = 0
    for k in ordered[:limit]:
        meta = queue[k]
        try:
            if (
                not re.fullmatch(
                    r"https://static\.sse\.com\.cn/disclosure/[\w./-]+\.pdf",
                    meta["url"],
                    re.I,
                )
                or ".." in meta["url"]
            ):
                raise ValueError("unexpected source")
            path = download({"url": meta["url"][len(HOST) :]}, CACHE)
            doc = parse(path, meta)
            if doc["items"] or doc["totals"]:
                store["documents"][k] = doc
            store["done"][k] = True
            del queue[k]
            success += 1
        except Exception as e:
            print(f"::warning::{k}: {e}")
            meta["attempts"] = meta.get("attempts", 0) + 1
    if ordered and not success:
        raise SystemExit("No documents processed, keeping previous snapshot")
    print("processed", success, "pending", len(queue))
    write(store)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=36)
    update(parser.parse_args().limit)
