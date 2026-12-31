"""上交所公开公告和逐券信息核对。批量抓取只生成候选，不直接改动行情。"""

import argparse
import calendar
import concurrent.futures as cf
from datetime import date
import hashlib
import json
import re
import time

import pandas as pd
import requests
from filelock import FileLock

if __package__:
    from .storage import APP_HOME, CACHE_DIR, write_csv
    from .universe import national_frame
    from .prospectus import table_rows, _pdf_lock
else:
    from storage import APP_HOME, CACHE_DIR, write_csv
    from universe import national_frame
    from prospectus import table_rows, _pdf_lock


U = "https://query.sse.com.cn/commonSoaQuery.do"
H = {
    "Referer": "https://www.sse.com.cn/disclosure/bond/announcement/company/",
    "User-Agent": "Mozilla/5.0",
}


def query(title, day, end, p=1, size=500):
    params = {
        "jsonCallBack": "",
        "sqlId": "BS_ZQ_GGLL",
        "sseDate": day + " 00:00:00",
        "sseDateEnd": end + " 00:00:00",
        "securityCode": "",
        "title": title,
        "orgBulletinType": "",
        "bondType": "CORPORATE_BOND_BULLETIN,COMPANY_BOND_BULLETIN",
        "order": "sseDate|desc,securityCode|asc,bulletinId|asc",
        "isPagination": "true",
        "pageHelp.pageSize": size,
        "pageHelp.pageNo": p,
    }
    r = requests.get(U, params=params, headers=H, timeout=25)
    r.raise_for_status()
    return r.json()["pageHelp"]


def catalog(root, year, month, title, cutoff):
    last = month + 2
    day = f"{year}-{month:02}-01"
    end = min(cutoff, f"{year}-{last:02}-{calendar.monthrange(year, last)[1]}")
    dest = root / f"{day}_{end}_{title}.json"
    if dest.exists():
        json.loads(dest.read_text("utf8"))
        return dest
    rows = []
    for page in range(1, 100):
        time.sleep(0.32)
        a = query(title, day, end, page, 1500)
        rows.extend(a["data"] or [])
        if len(rows) >= a["total"]:
            break
        if not a["data"]:
            raise ValueError("公告分页不完整")
    if len(rows) != a["total"]:
        raise ValueError("公告数量不匹配")
    temp = dest.with_suffix(".part")
    temp.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf8")
    temp.replace(dest)
    return dest


def norm(s):
    return re.sub(r"\s+", "", s).replace("（", "(").replace("）", ")").upper()


def plan(rows, docs, depth=1):
    issuers = {}
    for row in rows:
        issuers.setdefault(norm(row["发行人"]), []).append(row)
    chosen = {}
    for owner, group in issuers.items():
        bytype = {}
        codes = {r["债券代码"] for r in group}
        for d in docs:
            if (
                owner not in d["normalized"] and d["securityCode"] not in codes
            ) or "摘要" in d["title"]:
                continue
            exact = d["securityCode"] in codes
            tag = d["kind"]
            if tag in ("发行结果", "取消发行") and not exact:
                continue
            wanted = [
                r
                for r in group
                if r["起息日"] <= d["sseDate"][:10]
                or d["securityCode"] == r["债券代码"]
            ]
            if not wanted:
                continue
            if tag in ("发行结果", "取消发行"):
                wanted = [r for r in group if d["securityCode"] == r["债券代码"]]
            else:
                if bytype.get(tag, 0) >= depth:
                    continue
                bytype[tag] = bytype.get(tag, 0) + 1
            chosen.setdefault(d["url"], (d, []))[1].extend(wanted)
    return list(chosen.values())


def collect(files):
    docs = []
    for file in files:
        for d in json.loads(file.read_text("utf8")):
            d["normalized"] = norm(d["title"])
            d["kind"] = file.stem.split("_")[-1]
            if (
                re.fullmatch(r"/[\w./-]+\.pdf", d["url"] or "", re.I)
                and ".." not in d["url"]
            ):
                docs.append(d)
    return sorted(docs, key=lambda d: d["sseDate"], reverse=True)


def download(d, root):
    url = "https://static.sse.com.cn" + d["url"]
    path = root / (hashlib.sha256(url.encode()).hexdigest()[:24] + ".pdf")
    if not path.exists():
        time.sleep(0.3)
        with requests.get(
            url, timeout=(6, 30), stream=True, allow_redirects=False
        ) as r:
            r.raise_for_status()
            body = bytearray()
            for chunk in r.iter_content(131072):
                body.extend(chunk)
                if len(body) > 60 * 1024 * 1024:
                    raise ValueError("文件超过60MB")
            if not body.startswith(b"%PDF"):
                raise ValueError("响应不是PDF")
            tmp = path.with_suffix(".part")
            tmp.write_bytes(body)
            tmp.replace(path)
    return path


def detail(code, root):
    if not re.fullmatch("[0-9]{6}", code):
        raise ValueError("非交易所代码")
    path = root / ("info-" + code + ".txt")
    if path.exists() and time.time() - path.stat().st_mtime < 86400:
        return json.loads(path.read_text("utf8"))
    time.sleep(0.32)
    r = requests.get(
        "https://query.sse.com.cn/commonQuery.do",
        params=dict(
            jsonCallBack="jsonpCallback123",
            sqlId="COMMON_BOND_BASIC_ZQJBYS_L",
            BONDCODE=code,
            isPagination="false",
        ),
        headers={
            "Referer": "https://bond.sse.com.cn/disclosure/info/index.shtml?BONDCODE="
            + code,
            "User-Agent": "Mozilla/5.0",
        },
        timeout=12,
    )
    r.raise_for_status()
    items = json.loads(r.text.split("(", 1)[1].rsplit(")", 1)[0])["result"]
    item = next(i for i in items if i["BOND_CODE"] == code)
    path.write_text(json.dumps(item, ensure_ascii=False), encoding="utf8")
    return item


def scan(path, group, kind):
    import pypdfium2 as pdfium

    hits = []
    with pdfium.PdfDocument(str(path)) as doc:
        for i, page in enumerate(doc):
            text = page.get_textpage()
            try:
                s = norm(text.get_text_bounded())
                for r in group:
                    name = norm(r["债券简称"])
                    pos = s.find(name)
                    if pos >= 0 or kind in ("发行结果", "取消发行"):
                        hits.append((r["债券代码"], i + 1, s))
            finally:
                text.close()
                page.close()
    return hits


def identity(row, item):
    return (
        norm(item.get("ISSUE_OWNER") or "") == norm(row["发行人"])
        and item.get("BOND_CODE") == row["债券代码"]
        and norm(item.get("BOND_ABBR") or "") == norm(row["债券简称"])
        and item.get("START_DATE") == row["起息日"]
        and item.get("END_DATE") == row["到期日"]
    )


def outcome(row, d, s):
    if (
        row["债券代码"] != d["securityCode"]
        or (d["securityAbbr"] and norm(row["债券简称"]) != norm(d["securityAbbr"]))
        or norm(row["发行人"]) not in d["normalized"]
        or not -14
        <= (
            date.fromisoformat(d["sseDate"][:10]) - date.fromisoformat(row["起息日"])
        ).days
        <= 14
    ):
        return ""
    if d["kind"] == "取消发行":
        m = re.search(
            r"(?:决定|现|协商一致，)取消(?:本期债券的?发行|本次发行|发行本期债券|[^。；]{1,75}的发行工作)",
            s,
        )
        if m and "品种" not in s:
            return m.group()
    if "发行结果" not in d["title"]:
        return ""
    tranche = re.search(r"品种([一二三四五])", norm(row["债券全称"]))
    if not tranche:
        return ""
    tag = tranche.group()
    clause = (
        tag
        + r"(?:的|债券|发行)?(?:\([^()]{1,75}\)|“[^”]{1,20}”)?[，,:：]?(?:本期债券)?"
    )
    negative = r"(?:最终)?(?:(?:实际|本次)?未(?:进行|实际|成功|予以|能)?发行|取消(?:本次)?发行|无实际发行规模|(?:实际)?不(?:再|予)?发行|(?:实际)?发行(?:规模|金额|总额)(?:为|：)?(?:人民币)?0(?:\.0+)?(?:亿元|元|(?=[。；，]))|(?:发行规模|额度)?(?:全部|全额)回拨[至到]品种[一二三四五])"
    m = re.search(clause + negative, s)
    if m and not re.search(
        r"如果|若|可以|可能|有权", s[max(0, m.start() - 12) : m.start()]
    ):
        return m.group()
    m = re.search(r"取消(?:本期债券)?(?:发行" + tag + "|" + tag + "的?发行)", s)
    if m:
        return m.group()
    for m in re.finditer(
        r"(?:仅发行|只发行本期债券的|本期债券(?:最终)?全部回拨至)品种[一二三四五](?:和品种[一二三四五])?(?=[，；。(])",
        s,
    ):
        if tag not in m.group() and "结束" in s[: m.start()]:
            return m.group()
    return ""


def targets(directory, cutoff):
    frame = national_frame(directory, False)
    amount = pd.to_numeric(frame["发行规模(亿元)"], errors="coerce").fillna(0)
    return (
        frame.loc[
            (amount == 0)
            & (frame["金融类"] == "否")
            & (frame["是否PPN"] == "否")
            & frame["数据来源"].str.startswith("上海证券交易所")
            & frame["起息日"].between("1900", cutoff)
            & (frame["实际兑付日"].replace("", pd.NA).fillna(frame["到期日"]) > cutoff)
            & (frame["币种"] == "人民币")
        ]
        .sort_values("到期日")
        .to_dict("records")
    )


def evidence(r, status, reason, url="", amount=""):
    return {k: r[k] for k in ["债券代码", "债券简称", "发行人", "起息日", "到期日"]} | {
        "发行规模(亿元)": amount,
        "结论": status,
        "核对原文": reason,
        "补录依据": url,
    }


def check_info(r, root):
    code = r["债券代码"]
    url = "https://bond.sse.com.cn/disclosure/info/index.shtml?BONDCODE=" + code
    try:
        item = detail(code, root)
        if not identity(r, item):
            return evidence(r, "身份冲突", "逐券资料与快照不一致", url)
        amount = str(item["ISSUE_VALUE"])
        if re.fullmatch(r"\d+(?:\.\d+)?", amount) and float(amount) > 0:
            return evidence(
                r, "补金额", "上交所债券信息·发行量(亿元) " + amount, url, amount
            )
        return evidence(
            r, "待核", "交易所发行量字段 " + amount + "，不能据此判断是否发行", url
        )
    except Exception as exc:
        return evidence(r, "查询失败", str(exc)[:150], url)


def inspect_pdf(d, group, path):
    url = "https://static.sse.com.cn" + d["url"]
    with _pdf_lock:
        hits = scan(path, group, d["kind"])
    if not hits:
        return
    bycode = {r["债券代码"]: r for r in group}
    if d["kind"] in ("发行结果", "取消发行"):
        for idx, (code, page, s) in enumerate(hits):
            r = bycode[code]
            if not s:
                continue
            proof = outcome(
                r, d, s + (hits[idx + 1][2][:110] if idx + 1 < len(hits) else "")
            )
            if proof and (not re.search(r"\d{6}", proof) or code in proof):
                yield evidence(r, "未发行候选", proof, url + f"#page={page}")
                return
        yield evidence(group[0], "公告待核", d["title"], url)
        return
    import pdfplumber

    with pdfplumber.open(path, pages=sorted({page for _, page, _ in hits})) as pdf:
        for page in pdf.pages:
            link = url + f"#page={page.page_number}"
            found = set()
            for table in page.extract_tables():
                for row in table_rows(table, page.page_number, "", url):
                    for code, r in bycode.items():
                        if norm(row["债券简称"]) != norm(r["债券简称"]):
                            continue
                        found.add(code)
                        ok = (
                            not row["核对提示"]
                            and norm(r["发行人"]) in d["normalized"]
                            and row["到期日"] == r["到期日"]
                            and (
                                not row["主体原文"]
                                or norm(row["主体原文"]) == norm(r["发行人"])
                            )
                            and (not row["起息日"] or row["起息日"] == r["起息日"])
                            and (
                                not row["债券代码"]
                                or row["债券代码"].split(".")[0] == code
                            )
                        )
                        yield evidence(
                            r,
                            "金额候选" if ok else "表格待核",
                            row["原文"],
                            link,
                            row["发行规模(亿元)"] if ok else "",
                        )
            for code, num, s in hits:
                if num == page.page_number and code not in found:
                    r = bycode[code]
                    i = s.find(norm(r["债券简称"]))
                    yield evidence(r, "同名待核", s[max(0, i - 20) : i + 130], link)
            page.close()


def run(directory, cache, cutoff, limit=0, depth=1, log=print):
    cutoff = date.fromisoformat(cutoff).isoformat()
    root = cache / "disclosures"
    folder = root / cutoff
    folder.mkdir(parents=True, exist_ok=True)
    rows = targets(directory, cutoff)
    if limit:
        rows = rows[:limit]
    if not rows:
        raise ValueError("当前范围无待查记录")
    with FileLock(str(root / "download.lock"), timeout=1):
        log(f"核对 {len(rows)} 条交易所资料")
        with cf.ThreadPoolExecutor(3) as pool:
            results = list(pool.map(lambda r: check_info(r, folder), rows))
        files = []
        end = int(cutoff[:4])
        for title in ("发行结果", "取消发行", "募集说明书", "年度报告", "半年度报告"):
            start = min(int(r["起息日"][:4]) for r in rows)
            if title == "募集说明书":
                start = max(start, end - 2)
            if "报告" in title:
                start = end
            for y in range(end, start - 1, -1):
                for m in (1, 4, 7, 10):
                    day = f"{y}-{m:02}-01"
                    if day > cutoff:
                        continue
                    if title in ("发行结果", "取消发行") and not any(
                        abs(
                            (
                                date.fromisoformat(r["起息日"])
                                - date.fromisoformat(day)
                            ).days
                            - 45
                        )
                        <= 61
                        for r in rows
                    ):
                        continue
                    if (
                        title == "年度报告"
                        and m != 4
                        or title == "半年度报告"
                        and m != 7
                    ):
                        continue
                    try:
                        files.append(catalog(root, y, m, title, cutoff))
                    except Exception as exc:
                        log(f"{title} {day} 检索失败 {exc}")
        jobs = plan(rows, collect(files), depth)
        log(f"匹配 {len(jobs)} 份公告，正在下载并解析")

        def fetch(job):
            try:
                return download(job[0], root)
            except Exception as exc:
                return exc

        with cf.ThreadPoolExecutor(3) as pool:
            for n, ((d, group), path) in enumerate(zip(jobs, pool.map(fetch, jobs)), 1):
                if n % 10 == 0:
                    log(f"已处理 {n}/{len(jobs)}")
                try:
                    if isinstance(path, Exception):
                        raise path
                    results.extend(inspect_pdf(d, group, path))
                except Exception as exc:
                    log(f"{d['title']} 失败 {exc}")
                    for r in group:
                        results.append(
                            evidence(
                                r,
                                "解析失败",
                                str(exc)[:120],
                                "https://static.sse.com.cn" + d["url"],
                            )
                        )
        df = pd.DataFrame(results).drop_duplicates()
        write_csv(df, folder / "review.csv")
        log(str(df["结论"].value_counts().to_dict()))
        return df


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="核查默认口径缺规模的上交所债券，输出复核表"
    )
    parser.add_argument(
        "--limit", type=int, default=0, help="按到期日取前 N 条，0 为全部"
    )
    parser.add_argument(
        "--depth", type=int, default=1, help="各发行人每类募集说明书和报告的最大份数"
    )
    args = parser.parse_args()
    if args.limit < 0 or args.depth < 1:
        parser.error("参数超出范围")
    directory = APP_HOME / "data"
    cutoff = national_frame(directory)["数据截止日"].max()
    run(directory, CACHE_DIR, cutoff, args.limit, args.depth)
    print(CACHE_DIR / "disclosures" / cutoff / "review.csv")
