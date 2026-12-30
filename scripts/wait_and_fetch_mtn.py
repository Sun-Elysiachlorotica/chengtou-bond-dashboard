"""等待中国货币网解封后自动补抓中票数据。

- 每 5 分钟探测一次接口，最长等待 24 小时
- 解封后调用 fetch_mtn.py 补抓列表与详情（有缓存则续跑）
- 若抓取中途再次被限流，等 10 分钟后重试，最多 3 轮

用法（后台运行）：
    python -u scripts/wait_and_fetch_mtn.py
    python -u scripts/wait_and_fetch_mtn.py --type scp --asof 2026-12-06
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

SCRIPT_DIR = Path(__file__).resolve().parent
BASE_DIR = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

from fetch_mtn import BOND_TYPES, HEADERS, LIST_URL, post_json  # noqa: E402

POLL_SECONDS = 300
MAX_WAIT_HOURS = 24
MAX_ATTEMPTS = 3


def api_available(spec: dict) -> bool:
    payload = {
        "pageNo": "1",
        "pageSize": "15",
        "bondName": spec["name_filter"],
        "bondCode": "",
        "issueEnty": "",
        "bondType": spec["bond_type_code"],
        "bondSpclPrjctVrty": "",
        "couponType": "",
        "issueYear": "",
        "entyDefinedCode": "",
        "rtngShrt": "",
    }
    session = requests.Session()
    session.headers.update(HEADERS)
    return post_json(session, LIST_URL, payload, tries=1) is not None
    session = requests.Session()
    session.headers.update(HEADERS)
    return post_json(session, LIST_URL, payload, tries=1) is not None


def log(message: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {message}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--type", default="mtn", choices=sorted(BOND_TYPES), help="债券品种：mtn 中票 / scp 超短融")
    parser.add_argument("--asof", default=None, metavar="YYYY-MM-DD", help="数据截止日，默认今天")
    args = parser.parse_args()
    spec = BOND_TYPES[args.type]

    deadline = time.time() + MAX_WAIT_HOURS * 3600
    while time.time() < deadline:
        if api_available(spec):
            log("接口已恢复")
            break
        log("仍被限流，5 分钟后重试")
        time.sleep(POLL_SECONDS)
    else:
        log("等待超时，请手动运行 fetch_mtn.py")
        return 1

    for attempt in range(1, MAX_ATTEMPTS + 1):
        log(f"开始抓取{spec['label']}（第 {attempt} 轮）")
        command = [sys.executable, "-u", str(SCRIPT_DIR / "fetch_mtn.py"), "--type", args.type]
        if args.asof:
            command += ["--asof", args.asof]
        code = subprocess.call(command, cwd=str(BASE_DIR))
        if code == 0:
            log(f"抓取完成{spec['label']}")
            return 0
        log(f"抓取中断（退出码 {code}），10 分钟后重试")
        time.sleep(600)
    log("多轮尝试仍失败，请手动重跑")
    return 1


if __name__ == "__main__":
    sys.exit(main())
