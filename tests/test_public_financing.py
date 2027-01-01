import json
import unittest
from scripts import disclosures as d


class DisclosureTest(unittest.TestCase):
    def test_parent_and_group(self):
        s = (
            "报告期初和报告期末，发行人口径有息债务余额分别为5亿元和6亿元。"
            "报告期初和报告期末，发行人合并报表范围内公司有息债务余额分别为11亿元和12亿元"
        )
        rows = d.totals([d.compact(s)], "2025年年度报告", "2026-04-12")
        self.assertEqual(
            [(x["period"], x["scope"], x["value"]) for x in rows],
            [("2025-12-31", "合并", 12)],
        )
        self.assertFalse(d.totals([d.compact(s)], "2026年年度报告", "2026-04-12"))

    def test_explicit_only(self):
        text = "截至2025年6月末,发行人有息负债余额为82,500万元"
        (row,) = d.totals([text, text], "募集说明书", "2026-04-12")
        self.assertEqual(
            (row["value"], row["period"], row["page"]), (8.25, "2025-06-30", 1)
        )
        self.assertFalse(d.totals(["偿还有息负债3亿元"], "募集说明书", "2026-04-12"))

    def test_units_and_continuation(self):
        h = ["非标融资具体类型", "融资主体", "资金提供方", "融资金额", "偿付日"]
        row = ["信托", "甲", "乙", "25,000.00", "2027/2/1"]
        table = [h, row, ["合计", "", "", "25000", ""]]
        pages = [
            "截至2025年9月末非标融资明细单位：万元非标融资具体类型",
            "非标融资具体类型",
        ]
        rows = list(d.details(pages, {1: [table], 2: [table]}))
        self.assertEqual([r["value"] for r in rows], [2.5, 2.5])
        self.assertEqual(rows[1]["period"], "2025-09-30")
        self.assertEqual(rows[0]["metric"], "金额")
        for prefix in ["", "单位：亿元"]:
            (item,) = d.details([prefix + "非标融资具体类型"], {1: [table]})
            self.assertIsNone(item["value"])

    def test_sources(self):
        store = json.loads(d.STORE.read_text("utf8"))
        self.assertTrue(store["documents"])
        self.assertFalse(set(store["queue"]) & set(store["done"]))
        for k, doc in store["documents"].items():
            self.assertEqual(k, d.key(doc))
            self.assertTrue(doc["url"].startswith(d.HOST + "/disclosure/"))
            for r in doc["items"] + doc["totals"]:
                self.assertGreater(r["page"], 0)
                self.assertLessEqual(r["period"], doc["published"])
        sh = store["documents"]["b243b2252c7a6094d4423642"]
        self.assertTrue(
            any(
                r["page"] == 115 and r["value"] == 8 and r["lender"] == "交银信托"
                for r in sh["items"]
            )
        )
