import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from scripts import fetch_disclosures as f
from scripts.universe import apply_verified


class DisclosureChecks(unittest.TestCase):
    def setUp(self):
        self.row = dict(
            债券代码="123456",
            发行人="甲(控股)有限公司",
            债券简称="25甲02",
            起息日="2025-01-06",
            到期日="2030-01-06",
            债券全称="甲债券（品种二）",
            数据来源="上海证券交易所",
        )
        self.row["发行规模(亿元)"] = ""
        self.info = dict(
            BOND_CODE="123456",
            BOND_ABBR="25甲02",
            ISSUE_OWNER="甲（控股）有限公司",
            START_DATE="2025-01-06",
            END_DATE="2030-01-06",
            ISSUE_VALUE="6",
        )
        self.doc = dict(
            title="甲（控股）有限公司发行结果公告",
            securityCode="123456",
            securityAbbr="25甲02",
            sseDate="2025-01-06 00:00:00",
            kind="发行结果",
            url="/example.pdf",
        )
        self.doc["normalized"] = f.norm(self.doc["title"])

    def test_negative_requires_correct_tranche_and_identity(self):
        for text in [
            "品种二未实际发行",
            "品种二实际发行规模为0亿元",
            "发行工作结束，实际仅发行品种一。",
            "品种二全额回拨至品种一",
        ]:
            self.assertTrue(f.outcome(self.row, self.doc, text))
        for text in [
            "品种一取消发行",
            "品种二实际发行规模0.8亿元",
            "若品种二取消发行",
            "品种二发行规模不超过10亿元",
        ]:
            self.assertFalse(f.outcome(self.row, self.doc, text))
        for change in [
            dict(securityCode="654321"),
            dict(securityAbbr="25甲03"),
            dict(sseDate="2026-01-06"),
            dict(normalized="乙集团"),
        ]:
            self.assertFalse(f.outcome(self.row, self.doc | change, "品种二未发行"))

    def test_amount_and_newer_quotes(self):
        with patch.object(f, "detail", return_value=self.info):
            result = f.check_info(self.row, None)
            self.assertEqual(result["发行规模(亿元)"], "6")
            self.assertEqual(
                f.check_info(self.row | dict(起息日="2025-01-07"), None)["结论"],
                "身份冲突",
            )
        for amt in ["0", "-", ""]:
            with patch.object(
                f, "detail", return_value=self.info | dict(ISSUE_VALUE=amt)
            ):
                self.assertEqual(f.check_info(self.row, None)["结论"], "待核")
        frame = pd.DataFrame(
            [
                self.row,
                self.row | {"发行规模(亿元)": "7"},
                self.row | dict(到期日="2029-01-06"),
            ]
        )
        filled = apply_verified(frame.copy(), pd.DataFrame([result]))
        self.assertEqual(filled["发行规模(亿元)"].tolist(), ["6", "7", ""])
        remaining = apply_verified(frame, pd.DataFrame([result | dict(结论="未发行")]))
        self.assertEqual(remaining.index.tolist(), [1, 2])

    def test_index_and_cache(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(f, "query") as query:
            root = Path(folder)
            query.side_effect = [
                dict(total=2, data=[self.doc]),
                dict(
                    total=2, data=[self.doc | dict(url="https://other.example/a.pdf")]
                ),
            ]
            file = f.catalog(root, 2025, 1, "发行结果", "2025-03-05")
            self.assertEqual(len(json.loads(file.read_text("utf8"))), 2)
            self.assertEqual(f.catalog(root, 2025, 1, "发行结果", "2025-03-05"), file)
            self.assertEqual(query.call_count, 2)
            jobs = f.plan([self.row], f.collect([file]))
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0][0]["url"], "/example.pdf")

    def test_table_candidates_only_with_explicit_unit(self):
        table = [
            ["债券简称", "发行规模(亿元)", "起息日", "到期日"],
            ["25甲02", "6", "2025-01-06", "2030-01-06"],
        ]
        doc = self.doc | dict(kind="募集说明书")
        with (
            patch.object(f, "scan", return_value=[("123456", 9, "25甲02")]),
            patch("pdfplumber.open") as pdf,
        ):
            page = (
                pdf.return_value.__enter__.return_value.pages.__getitem__.return_value
            )
            page.page_number = 9
            page.extract_tables.return_value = [table]
            pdf.return_value.__enter__.return_value.pages = [page]
            record = next(f.inspect_pdf(doc, [self.row], "unused"))
            self.assertEqual(record["结论"], "金额候选")
            self.assertTrue(record["补录依据"].endswith("#page=9"))
            table[0][1] = "发行规模"
            record = next(f.inspect_pdf(doc, [self.row], "unused"))
            self.assertEqual(record["发行规模(亿元)"], "")
