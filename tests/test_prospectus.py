import tempfile
import unittest
from pathlib import Path

import pandas as pd

from scripts.prospectus import review, selected_csv, table_rows
from scripts.universe import save_supplement, SUPPLEMENT, PUBLIC_RECORDS, national_frame


class ProspectusTest(unittest.TestCase):
    def setUp(self):
        self.raw = pd.DataFrame([dict(issuer="甲公司", bond_code="001", bond_name="25甲01",
            value_date=pd.Timestamp("2025-01-01"), maturity_date=pd.Timestamp("2028-01-01"),
            issue_amount=None, data_source="交易所", province="浙江省", city="杭州市")])
        self.header = ["证券简称", "发行金额（万元）", "起息日", "到期日", "债券代码"]
        self.cells = ["25甲01","35,000","2025年1月1日","2028.1.1","001.SH"]

    def row(self):
        return next(table_rows([self.header, self.cells], 12, source="甲.pdf"))

    def check_rows(self, *rows):
        return review(rows, self.raw, "甲公司").to_dict("records")

    def test_roundtrip(self):
        row = self.row()
        self.assertEqual(row["发行规模(亿元)"], "3.5")
        self.assertEqual(row["依据"], "甲.pdf#page=12")
        new = dict(row, 债券简称="25甲PPN001", 债券代码="")
        selected = self.check_rows(row, row, new)
        self.assertEqual([r["建议"] for r in selected], ["补金额","新增PPN"])
        with tempfile.TemporaryDirectory() as folder:
            payload = selected_csv(selected, self.raw, "甲公司", "2026-12-30")
            save_supplement(Path(folder), payload)
            saved = pd.read_csv(Path(folder)/SUPPLEMENT, dtype=str)
            self.assertEqual(saved["债券代码"].tolist(), ["001","资料-25甲PPN001"])

    def test_unverified(self):
        for field in ["注册额度", "债券余额"]:
            self.header[1] = field
            self.assertFalse(list(table_rows([self.header, self.cells], 12)))
        self.header[1] = "发行规模"
        self.assertEqual(self.row()["发行规模(亿元)"], "")
        self.header[1] = "发行规模(亿元)"
        self.cells[1] = "5亿美元"
        self.assertEqual(self.check_rows(self.row())[0]["建议"], "待复核")

    def test_conflicts(self):
        row = self.row()
        for change in [dict(起息日="2025-01-02"), dict(债券代码="002"), dict(主体原文="乙公司"),
                       dict(到期日="2029-01-01"), dict(债券简称="25甲PPN001", 起息日="")]:
            other = dict(row, **change)
            with self.assertRaises(ValueError):
                selected_csv(self.check_rows(other), self.raw, "甲公司", "2026-12-30")
        self.assertEqual(self.check_rows(row, dict(row, 债券代码="002"))[0]["建议"], "待复核")
        self.raw = pd.concat([self.raw, self.raw])
        self.assertEqual(self.check_rows(row)[0]["建议"], "待复核")

    def test_formal_code_replaces_provisional_record_with_issue_date(self):
        public = pd.read_csv(PUBLIC_RECORDS, dtype=str, keep_default_na=False)
        official = public.loc[public["起息日"].eq("")].iloc[[0]].copy()
        official["债券代码"] = "00001"
        official["起息日"] = (pd.to_datetime(official["发行日"]) + pd.Timedelta(days=1)).dt.strftime("%Y-%m-%d")
        official["数据来源"] = "示例"
        official["数据截止日"] = "2026-12-30"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            official.to_csv(path/"bonds_exchange_all.csv", index=False, encoding="utf-8-sig")
            updated = national_frame(path)
            same = updated[updated["债券简称"].eq(official["债券简称"].item())]
            self.assertEqual(same["债券代码"].tolist(), ["00001"])
