"""从公开披露生成 PPN、控制人复核清单，原件仅保留在本机。"""

import argparse
import re
import time
import requests
import hashlib
from datetime import date
import pandas as pd
import pdfplumber
import pypdfium2 as pdfium

if __package__:
    from .fetch_disclosures import catalog, collect, norm
    from .prospectus import table_rows, _pdf_lock
    from .storage import CACHE_DIR, write_csv
else:
    from fetch_disclosures import catalog, collect, norm
    from prospectus import table_rows, _pdf_lock
    from storage import CACHE_DIR, write_csv


def cninfo(year, end):
    for page in range(1, 101):
        time.sleep(0.6)
        r = requests.post(
            "https://www.cninfo.com.cn/new/hisAnnouncement/query",
            data=dict(
                pageNum=page,
                pageSize=30,
                column="bond",
                tabName="fulltext",
                searchkey="募集说明书",
                seDate=f"{year}-01-01~{end}",
                isHLtitle="true",
            ),
            headers={
                "Referer": "https://www.cninfo.com.cn/",
                "User-Agent": "Mozilla/5.0",
            },
            timeout=20,
        )
        r.raise_for_status()
        response = r.json()
        for item in response["announcements"] or []:
            title = re.sub("<[^>]*>", "", item["announcementTitle"])
            path = item["adjunctUrl"]
            if "摘要" not in title and re.fullmatch(
                r"finalpage/[\d-]+/\d+\.PDF", path, re.I
            ):
                yield title, "https://static.cninfo.com.cn/" + path
        if page * 30 >= response["totalAnnouncement"]:
            break


def extract(path, url, title):
    pages = []
    with _pdf_lock, pdfium.PdfDocument(str(path)) as doc:
        for i, page in enumerate(doc):
            text = page.get_textpage()
            try:
                s = norm(text.get_text_bounded())
                for m in re.finditer(
                    r"(?:发行人|本公司)(?:的)?实际控制人(?:均)?[为是：]([^，。、；：()]{2,35})",
                    s,
                ):
                    yield dict(
                        类型="实控人",
                        文件=title,
                        核对原文=m.group(),
                        依据=url + f"#page={i + 1}",
                    )
                if re.search(r"PPN\d{3}", s):
                    pages.append(i + 1)
            finally:
                text.close()
                page.close()
    if pages:
        with pdfplumber.open(path, pages=pages) as pdf:
            for p in pdf.pages:
                count = 0
                for table in p.extract_tables():
                    for row in table_rows(table, p.page_number, "", url):
                        if "PPN" in row["债券简称"].upper():
                            count += 1
                            yield dict(类型="PPN", 文件=title, **row)
                if not count:
                    yield dict(
                        类型="PPN线索",
                        文件=title,
                        依据=url + f"#page={p.page_number}",
                        核对原文="表头或单位需人工核查",
                    )
                p.close()


def sources(root, end, issuer, log=print):
    for m in range(1, end.month + 1, 3):
        try:
            for d in collect(
                [catalog(root, end.year, m, "募集说明书", end.isoformat())]
            ):
                if norm(issuer) in d["normalized"]:
                    yield d["title"], "https://static.sse.com.cn" + d["url"]
        except Exception as exc:
            log(f"上交所 {m} 月起季度检索失败 {exc}")
    try:
        for title, url in cninfo(end.year, end.isoformat()):
            if norm(issuer) in norm(title):
                yield title, url
    except Exception as exc:
        log(f"巨潮资讯检索失败 {exc}")


def run(issuer, end, limit, cache=CACHE_DIR, log=print):
    root = cache / "disclosures"
    root.mkdir(parents=True, exist_ok=True)
    rows = []
    seen = set()
    for title, url in sources(root, end, issuer, log):
        host = url.split("/")[2]
        if url in seen or sum(u.split("/")[2] == host for u in seen) >= limit:
            continue
        seen.add(url)
        key = hashlib.sha256(url.encode()).hexdigest()[:24]
        path = root / (key + ".pdf")
        try:
            if not path.exists():
                time.sleep(0.6)
                with requests.get(
                    url, stream=True, timeout=30, allow_redirects=False
                ) as response:
                    response.raise_for_status()
                    body = bytearray()
                    for chunk in response.iter_content(131072):
                        body.extend(chunk)
                        if len(body) > 60 * 1024 * 1024:
                            raise ValueError("文件超过60MB")
                    if not body.startswith(b"%PDF"):
                        raise ValueError("非PDF响应")
                    path.write_bytes(body)
            rows.extend(extract(path, url, title))
        except Exception as exc:
            log(f"{url} 解析失败 {exc}")
    if not rows:
        raise ValueError("未找到可读取的披露，旧清单保留")
    output = root / (
        "research-" + hashlib.sha256(issuer.encode()).hexdigest()[:12] + f"-{end}.csv"
    )
    write_csv(pd.DataFrame(rows).drop_duplicates(), output)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--issuer", required=True)
    parser.add_argument("--asof", type=date.fromisoformat, default=date.today())
    parser.add_argument("--limit", type=int, default=3)
    args = parser.parse_args()
    if not args.issuer.strip() or args.limit < 1:
        parser.error("请指定发行人、每个来源的正整数下载上限")
    print(run(args.issuer, args.asof, args.limit))
