"""桌面启动器：双击 exe 后启动 Streamlit 服务并自动打开浏览器。

打包命令（在项目根目录）：
    python -m PyInstaller build_exe.spec --noconfirm
"""

from __future__ import annotations

import os
import runpy
import traceback
import socket
import sys
import tempfile
import urllib.request
import webbrowser
from pathlib import Path

MARKER = Path(tempfile.gettempdir()) / "chengtou_bond_app_v31.port"


def resource_dir() -> Path:
    """PyInstaller 解包目录或源码目录。"""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def is_serving(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=1) as response:
            return response.read().strip() == b"ok"
    except Exception:  # noqa: BLE001
        return False


def pick_port(start: int = 8501, tries: int = 20) -> int:
    for port in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return start


def reuse_running_instance() -> bool:
    """已有实例在跑时，直接打开浏览器，避免重复起服务。"""
    if not MARKER.exists():
        return False
    try:
        port = int(MARKER.read_text().strip())
    except Exception:  # noqa: BLE001
        return False
    if is_serving(port):
        webbrowser.open(f"http://127.0.0.1:{port}")
        return True
    return False


def main() -> None:
    base = resource_dir()
    if getattr(sys, "frozen", False) and sys.argv[1:2] == ["--bond-task"]:
        allowed = {"fetch_disclosures.py", "prospectus.py", "fetch_mtn.py", "fetch_standard_bonds.py", "fetch_exchange_bonds.py",
                   "fetch_exchange_abs.py", "fetch_sse_zhejiang.py", "export_html.py"}
        if len(sys.argv) < 3 or sys.argv[2] not in allowed:
            raise SystemExit(2)
        script = base / "scripts" / sys.argv[2]
        sys.path.insert(0, str(script.parent))
        sys.argv = [str(script), *sys.argv[3:]]
        with (Path(os.environ["BOND_APP_HOME"]) / "worker.log").open("a", encoding="utf-8", buffering=1) as log:
            sys.stdout = sys.stderr = log
            try:
                runpy.run_path(str(script), run_name="__main__")
            except SystemExit as exc:
                if exc.code:
                    print(exc)
                    raise SystemExit(1)
            except Exception:
                traceback.print_exc()
                raise SystemExit(1)
        return
    app_path = base / "app.py"
    if not app_path.exists():
        raise SystemExit(f"找不到应用文件：{app_path}")

    if reuse_running_instance():
        return

    port = pick_port()
    MARKER.write_text(str(port), encoding="utf-8")
    headless = "true" if os.environ.get("BOND_APP_HEADLESS") == "1" else "false"

    sys.argv = [
        "streamlit",
        "run",
        str(app_path),
        "--server.port",
        str(port),
        "--server.address",
        "127.0.0.1",
        "--server.headless",
        headless,
        "--server.fileWatcherType",
        "none",
        "--global.developmentMode",
        "false",
        "--browser.gatherUsageStats",
        "false",
        "--theme.base",
        "light",
        "--theme.primaryColor",
        "#2F6BFF",
        "--theme.backgroundColor",
        "#FFFFFF",
        "--theme.secondaryBackgroundColor",
        "#F7F9FC",
        "--theme.textColor",
        "#1F2937",
    ]

    from streamlit.web import cli as stcli

    sys.exit(stcli.main())


if __name__ == "__main__":
    main()
