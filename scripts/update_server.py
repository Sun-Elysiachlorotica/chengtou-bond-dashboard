"""城投债看板 - 本地一键更新服务。

启动：python scripts/update_server.py
浏览器会自动打开 http://127.0.0.1:8765/

提供接口：
  GET  /             -> 托管 城投债看板.html（内嵌的按钮可同源调用下面的接口）
  GET  /api/status   -> 当前更新任务状态、进度、实时日志、数据快照
  POST /api/update   -> 触发一键更新（抓全品种 + 重建看板），立即返回

一键更新串行执行：交易所 -> 中票 MTN -> 超短融 SCP -> 短融 CP -> ABN -> 绿债 -> 项目收益债 -> 交易所企业ABS -> 浙江上交所 -> 重建看板。
每步输出实时写入内存日志，前端轮询展示；单步失败只记录告警，不中断后续步骤。
"""

from __future__ import annotations

import threading
import time
import webbrowser
from datetime import datetime
from pathlib import Path

import pandas as pd
import uvicorn
from fastapi import FastAPI, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

SCRIPT_DIR = Path(__file__).resolve().parent
BASE_DIR = SCRIPT_DIR.parent
HTML_PATH = BASE_DIR / "城投债看板.html"
DATA_DIR = BASE_DIR / "data"

PORT = 8765
MAX_LOG_LINES = 800
if __package__:
    from .sources import NATIONAL
    from .update_all import run
else:
    from sources import NATIONAL
    from update_all import run

SNAPSHOT_FILES = tuple(NATIONAL)

app = FastAPI(title="城投债看板更新服务")
# 允许 file:// 直接打开的看板也能调用本机接口（origin 为 null）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["null", f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"],
    allow_methods=["GET", "POST"],
    allow_headers=["X-Bond-Update"],
)

_state = {
    "status": "idle",          # idle | running | done | error
    "current_step": "",
    "step_index": 0,
    "total_steps": 0,
    "logs": [],
    "warnings": [],
    "error": None,
    "started_at": None,
    "finished_at": None,
}
_lock = threading.Lock()
_snapshot_cache: dict = {"key": None, "value": None}


def log(msg: str) -> None:
    line = f"[{datetime.now():%H:%M:%S}] {msg}"
    with _lock:
        _state["logs"].append(line)
        if len(_state["logs"]) > MAX_LOG_LINES:
            _state["logs"] = _state["logs"][-MAX_LOG_LINES:]
    print(line, flush=True)


def data_snapshot() -> dict:
    """统计数据文件当前债券数与截止日；文件未变时命中缓存，避免频繁读盘。"""
    paths = [DATA_DIR / name for name in SNAPSHOT_FILES if (DATA_DIR / name).exists()]
    try:
        key = tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in paths)
    except OSError:
        key = None
    if _snapshot_cache["key"] == key and key is not None:
        return _snapshot_cache["value"]

    total, asof = 0, ""
    for p in paths:
        try:
            df = pd.read_csv(p, encoding="utf-8-sig", usecols=lambda c: c in ("数据截止日", "债券代码"))
            total += len(df)
            if "数据截止日" in df.columns and len(df):
                m = str(df["数据截止日"].astype(str).max())
                if m > asof:
                    asof = m
        except Exception:
            continue
    value = {"bond_count": total, "asof": asof}
    _snapshot_cache["key"] = key
    _snapshot_cache["value"] = value
    return value


def run_update() -> None:
    def progress(index, total, label):
        with _lock:
            _state.update(step_index=index, total_steps=total, current_step=label)

    try:
        code = run(DATA_DIR, log=log, progress=progress)
        with _lock:
            _state.update(status="done" if not code else "error", finished_at=datetime.now().isoformat(timespec="seconds"),
                          error=None if not code else "更新未全部完成，详见日志及各品种截止日。")
    except Exception as exc:
        with _lock:
            _state.update(status="error", error=str(exc), finished_at=datetime.now().isoformat(timespec="seconds"))
        log(f"✗ {exc}")


@app.get("/")
def index():
    if not HTML_PATH.exists():
        return JSONResponse({"error": "看板文件不存在，请先运行 scripts/export_html.py"}, status_code=404)
    return FileResponse(HTML_PATH, media_type="text/html; charset=utf-8")


@app.get("/api/status")
def status():
    with _lock:
        s = dict(_state)
        s["logs"] = list(_state["logs"])
        s["warnings"] = list(_state["warnings"])
    s["data"] = data_snapshot()
    s["server_now"] = datetime.now().isoformat(timespec="seconds")
    return s


@app.post("/api/update")
def update(x_bond_update: str = Header(default="")):
    if x_bond_update != "1":
        return JSONResponse({"ok": False, "msg": "请从本地新版看板发起更新"}, status_code=403)
    with _lock:
        if _state["status"] == "running":
            return JSONResponse({"ok": False, "msg": "更新正在进行中，请稍候"}, status_code=409)
        _state.update(status="running", step_index=0, total_steps=0, logs=[], warnings=[], error=None,
                      started_at=datetime.now().isoformat(timespec="seconds"), finished_at=None, current_step="准备中")
    threading.Thread(target=run_update, daemon=True).start()
    return {"ok": True, "msg": "已开始更新"}


def _open_browser() -> None:
    time.sleep(1.5)
    webbrowser.open(f"http://127.0.0.1:{PORT}/")


if __name__ == "__main__":
    print("=" * 60)
    print(f"城投债看板更新服务已启动： http://127.0.0.1:{PORT}/")
    print("浏览器将自动打开；在看板右上角点击【一键更新】即可抓取全部品种。")
    print("按 Ctrl+C 停止服务。")
    print("=" * 60, flush=True)
    threading.Thread(target=_open_browser, daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
