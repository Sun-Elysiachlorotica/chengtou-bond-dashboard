"""Streamlit、桌面版、命令行和 HTML 服务共用的分阶段更新。"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
from filelock import FileLock, Timeout

if __package__:
    from .sources import NATIONAL
else:
    from sources import NATIONAL

SCRIPT_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "scripts"
HTML = "城投债看板.html"
ZHEJIANG = "bonds_zhejiang_sse.csv"


def build_steps(today=None):
    today = today or date.today()
    steps = []
    for filename, label in NATIONAL.items():
        key = filename.removeprefix("bonds_").removesuffix(".csv")
        if key in ("exchange_all", "abs_exchange"):
            script = "fetch_exchange_bonds.py" if key == "exchange_all" else "fetch_exchange_abs.py"
            args = []
        else:
            script = "fetch_mtn.py" if key in ("mtn", "scp", "cp") else "fetch_standard_bonds.py"
            args = ["--type", key, "--year", str(today.year), "--wait", "20"]
        steps.append((label, filename, [script, *args, "--asof", today.isoformat()]))
    return steps + [("浙江上交所", ZHEJIANG, ["fetch_sse_zhejiang.py"]),
                    ("重建离线看板", HTML, ["export_html.py"])]


def execute(args, stage, cache, log):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", BOND_APP_HOME=str(stage), BOND_CACHE_DIR=str(cache))
    if getattr(sys, "frozen", False):
        # windowed 模式没有控制台，子进程将日志写回临时目录。
        log_path = stage / "worker.log"
        log_path.write_text("", encoding="utf-8")
        cmd = [sys.executable, "--bond-task", *args]
        with subprocess.Popen(cmd, cwd=stage, env=env) as proc, log_path.open(encoding="utf-8", errors="replace") as stream:
            while True:
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    pass
                for line in stream:
                    log(line.rstrip())
                if proc.returncode is not None:
                    return proc.returncode
    cmd = [sys.executable, "-u", str(SCRIPT_DIR / args[0]), *args[1:]]
    with subprocess.Popen(cmd, cwd=stage, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace") as proc:
        for line in proc.stdout:
            log(line.rstrip())
        return proc.wait()


def validate(candidate, previous, today):
    if candidate.name == HTML:
        content = candidate.read_text(encoding="utf-8")
        if "const D = {" not in content or "__DATA__" in content or "/*__ECHARTS__*/" in content:
            raise ValueError("看板未完整生成")
        return
    df = pd.read_csv(candidate, dtype=str, encoding="utf-8-sig")
    for col in ("债券代码", "发行人", "到期日", "数据截止日"):
        if df.empty or df[col].isna().any():
            raise ValueError(f"{col} 缺失")
    if not df["数据截止日"].eq(today.isoformat()).all():
        raise ValueError("截止日不匹配")
    if pd.to_datetime(df["到期日"], errors="coerce").isna().any():
        raise ValueError("无效到期日")
    if previous.exists():
        prior = pd.read_csv(previous, usecols=["债券代码", "数据截止日"], dtype=str, encoding="utf-8-sig")
        if len(df) < 0.9 * len(prior) or prior["数据截止日"].max() > today.isoformat():
            raise ValueError("记录数下降超过 10% 或截止日倒退")


def publish(changes, target):
    backup = target / datetime.now().strftime("_backup_%Y%m%d_%H%M%S_%f")
    backup.mkdir()
    for _, original in changes:
        if original.exists():
            shutil.copy2(original, backup / original.name)
    written = []
    try:
        for new, original in changes:
            new.replace(original)
            written.append(original)
    except Exception:
        for original in reversed(written):
            old = backup / original.name
            if old.exists():
                shutil.copy2(old, original)
            else:
                original.unlink(missing_ok=True)
        raise
    return backup


def run(data_dir=None, log=print, progress=None, since_year=None):
    base = Path(os.environ.get("BOND_APP_HOME") or SCRIPT_DIR.parent)
    target = Path(data_dir or base / "data").resolve()
    target.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(target / ".update.lock"), timeout=0), TemporaryDirectory(dir=target, prefix=".update-") as folder:
            return run_locked(target, Path(folder), log, progress, since_year)
    except Timeout:
        log("已有另一个更新任务正在运行。")
        return 2


def run_locked(target, stage, log, progress, since_year=None):
    today = date.today()
    if since_year is not None and not 2014 <= since_year <= today.year:
        raise ValueError("历史补抓起始年份应在 2014 年至当年之间")
    steps = build_steps(today)
    staged = stage / "data"
    staged.mkdir()
    cache = target.parent / "scripts" / ".cache"
    for name in ("issuer_reviews.csv", "control_local.csv", "supplement.csv", "pending.csv"):
        if (target / name).is_file():
            shutil.copy2(target / name, staged / name)
    changed, failed = [], []
    for i, (label, name, args) in enumerate(steps, 1):
        if progress:
            progress(i, len(steps), label)
        log(f"[{i}/{len(steps)}] {label}")
        original = target.parent / name if name == HTML else target / name
        candidate = stage / name if name == HTML else staged / name
        if name != HTML and original.exists():
            shutil.copy2(original, candidate)
        try:
            if since_year and "--year" in args:
                for year in range(since_year, today.year + 1):
                    year_args = args.copy()
                    year_args[args.index("--year") + 1] = str(year)
                    log(f"补抓 {label} {year} 年")
                    if execute(year_args, stage, cache, log) != 0:
                        raise ValueError(f"{year} 年采集未完成")
            elif execute(args, stage, cache, log) != 0:
                raise ValueError("子进程未完成")
            validate(candidate, original, today)
            changed.append((candidate, original))
        except Exception as exc:
            log(f"⚠ {label} 失败，保留旧版。{exc}")
            if name == HTML:
                log("看板未生成，本次所有正式文件保持原样。")
                return 1
            failed.append(label)
            if original.exists():
                shutil.copy2(original, candidate)
            else:
                candidate.unlink(missing_ok=True)
    if len(changed) == 1 and failed:
        log("没有任何来源更新成功，保留原快照。")
        return 1
    backup = publish(changed, target)
    log(f"已提交 {len(changed)-1} 个来源，备份目录 {backup}")
    if failed:
        log("本次未更新 " + "、".join(failed))
        return 1
    log("全部完成，看板已重建。")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="更新全国债券快照及离线看板")
    parser.add_argument("--since-year", type=int, help="银行间品种逐年补抓至当年，默认只更新当年")
    sys.exit(run(since_year=parser.parse_args().since_year))
