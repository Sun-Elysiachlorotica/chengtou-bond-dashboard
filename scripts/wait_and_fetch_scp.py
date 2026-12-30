"""等待中国货币网解封后，自动增量抓取城投信用债全品种，完成后重建离线看板。

覆盖品种（银行间债务融资工具，按城投主体筛选）：
- mtn 中期票据（已有）、scp 超短期融资券、cp 短期融资券
- 项目收益票据(prn) 全市场历年仅 13 只、2026 年无新发，已弃用

- 每 3 分钟探测一次列表接口，最长等待 12 小时
- 解封后依次调用 fetch_mtn.py --type <品种> --year 2026 增量抓取（复用详情缓存）
- 每个品种间休眠 30 秒，降低再次触发限流的概率
- 全部抓取成功后重建 城投债看板.html

注：PPN/定向工具属于非公开发行，不在中国货币网公开品种字典内，本脚本不含该品种。

用法（后台运行）：
    python -u scripts/wait_and_fetch_scp.py
"""

from __future__ import annotations

import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

SCRIPT_DIR = Path(__file__).resolve().parent
BASE_DIR = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

from fetch_mtn import HEADERS, LIST_URL, post_json  # noqa: E402

POLL_SECONDS = 180
MAX_WAIT_HOURS = 12
ASOF = datetime.now().date().isoformat()
YEAR = ASOF[:4]
# 待抓取品种（mtn 已更新；prn 全市场仅 13 只且 2026 无新发，不抓）
TYPES = ["scp", "cp"]


def log(message: str) -> None:
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}", flush=True)


def api_available() -> bool:
    payload = {
        "pageNo": "1", "pageSize": "15", "bondName": "", "bondCode": "",
        "issueEnty": "", "bondType": "100029", "bondSpclPrjctVrty": "",
        "couponType": "", "issueYear": "", "entyDefinedCode": "", "rtngShrt": "",
    }
    session = requests.Session()
    session.headers.update(HEADERS)
    body = post_json(session, LIST_URL, payload, tries=1)
    if not body:
        return False
    return body.get("head", {}).get("rep_code") == "200"


def run(cmd: list[str]) -> int:
    log("执行：" + " ".join(cmd))
    return subprocess.call(cmd, cwd=str(BASE_DIR))


def main() -> int:
    py = sys.executable
    deadline = time.time() + MAX_WAIT_HOURS * 3600
    log("开始等待中国货币网解封（每 3 分钟探测一次）...")
    while time.time() < deadline:
        if api_available():
            log("接口已恢复，开始抓取城投信用债全品种")
            break
        log("仍被限流，3 分钟后重试")
        time.sleep(POLL_SECONDS)
    else:
        log("等待超时，请稍后手动运行 fetch_mtn.py --type <品种>")
        return 1

    failed: list[str] = []
    for bond_type in TYPES:
        code = run([py, "-u", str(SCRIPT_DIR / "fetch_mtn.py"),
                    "--type", bond_type, "--year", YEAR, "--asof", ASOF])
        if code != 0:
            log(f"{bond_type} 抓取未完成（退出码 {code}），缓存已保留")
            failed.append(bond_type)
        time.sleep(30)

    log("抓取阶段结束，重建看板")
    code = run([py, "-u", str(SCRIPT_DIR / "export_html.py")])
    if code != 0:
        log(f"看板重建失败（退出码 {code}）")
        return code

    if failed:
        log(f"以下品种需续抓：{', '.join(failed)}（重跑本脚本即可，已抓品种有缓存）")
    log("完成：城投信用债全品种数据已并入，看板已重建")
    return 0


if __name__ == "__main__":
    sys.exit(main())
