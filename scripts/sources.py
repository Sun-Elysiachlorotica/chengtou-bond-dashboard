"""全国快照唯一清单。浙江子集和虚构样例不计入全国。"""
from pathlib import Path

NATIONAL = {
    "bonds_exchange_all.csv": "沪深交易所",
    "bonds_mtn.csv": "中票",
    "bonds_scp.csv": "超短融",
    "bonds_cp.csv": "短融",
    "bonds_abn.csv": "ABN",
    "bonds_green.csv": "绿债",
    "bonds_prbond.csv": "项目收益债",
    "bonds_abs.csv": "银行间 ABS",
    "bonds_abs_exchange.csv": "交易所企业 ABS",
}


def snapshot_paths(directory: Path) -> list[Path]:
    return [directory / name for name in NATIONAL if (directory / name).is_file()]
