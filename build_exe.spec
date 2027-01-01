# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
    copy_metadata,
)

datas = [
    ("app.py", "."),
    ("data/bonds_exchange_all.csv", "data"),
    ("data/bonds_mtn.csv", "data"),
    ("data/bonds_scp.csv", "data"),
    ("data/bonds_cp.csv", "data"),
    ("data/bonds_abn.csv", "data"),
    ("data/bonds_abs.csv", "data"),
    ("data/disclosures.json", "data"),
    ("data/pending.csv", "data"),
    ("scripts/control.csv", "scripts"),
    ("scripts/fiscal.csv", "scripts"),
    ("scripts/issuer_seeds.csv", "scripts"),
    ("scripts/public_records.csv", "scripts"),
    ("scripts/verified_issues.csv", "scripts"),
    ("data/bonds_green.csv", "data"),
    ("data/bonds_prbond.csv", "data"),
    ("data/bonds_abs_exchange.csv", "data"),
    ("data/bonds_zhejiang_sse.csv", "data"),
    ("data/bonds_sample.csv", "data"),
    ("城投债看板.html", "."),
]

# 一键更新按钮依赖的抓取脚本与行政区划数据（桌面版在独立子进程运行采集器）
import glob as _glob
for _py in _glob.glob("scripts/*.py"):
    datas.append((_py, "scripts"))
for asset in ("pca-code.json", "dashboard_template.html", "echarts.min.js"):
    datas.append((f"scripts/{asset}", "scripts"))

# 只取运行必需的静态资源，避免把测试数据打进包里
datas += collect_data_files("pypdfium2") + collect_data_files("pypdfium2_raw") + collect_data_files("pdfminer")
datas += collect_data_files("streamlit")
datas += collect_data_files("plotly")
datas += collect_data_files("altair")
for pkg in ("streamlit", "plotly", "altair", "pandas", "numpy", "pyarrow", "packaging"):
    try:
        datas += copy_metadata(pkg)
    except Exception:
        pass

binaries = collect_dynamic_libs("pypdfium2_raw") + collect_dynamic_libs("pyarrow") + collect_dynamic_libs("streamlit")

def _skip_tests(name: str) -> bool:
    return ".tests" not in name and ".test" not in name


hiddenimports = collect_submodules("streamlit", filter=_skip_tests)
hiddenimports += collect_submodules("pyarrow", filter=_skip_tests)
hiddenimports += [
    "scripts.fetch_disclosures", "scripts.public_research", "scripts.prospectus", "pdfplumber", "pypdfium2", "pypdfium2_raw",
    "bond_core", "scripts.sources", "scripts.update_all", "scripts.universe", "sqlite3", "filelock", "requests",
    "plotly.express",
    "plotly.graph_objects",
    "pandas",
    "numpy",
    "streamlit.web.cli",
    "streamlit.runtime.scriptrunner.magic_funcs",
    "streamlit.runtime.scriptrunner_utils.script_run_context",
]

a = Analysis(
    ["scripts/launcher.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "matplotlib",
        "scipy",
        "sklearn",
        "notebook",
        "IPython",
        "tkinter",
        "pytest",
        "pyarrow.tests",
        "pandas.tests",
        "numpy.tests",
        "plotly.tests",
        "altair.tests",
        "streamlit.testing",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="城投债观察",
    version="scripts/version_info.txt",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
