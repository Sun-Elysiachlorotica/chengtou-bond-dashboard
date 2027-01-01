import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from scripts import public_research as public
from scripts.universe import control_index, national_frame


class PublicResearch(unittest.TestCase):
    def test_independent_sources(self):
        with (
            patch.object(public, "catalog", side_effect=ValueError("无数据")),
            patch.object(
                public,
                "cninfo",
                return_value=[("甲公司募集说明书", "a"), ("乙公司募集说明书", "b")],
            ),
        ):
            self.assertEqual(
                list(
                    public.sources(
                        Path("."), date(2026, 1, 1), "甲公司", lambda x: None
                    )
                ),
                [("甲公司募集说明书", "a")],
            )

    def test_reported_intermediary(self):
        edges = pd.DataFrame(
            [
                {
                    "主体": "甲",
                    "控制方": "杭州市人民政府",
                    "披露中间层": "乙",
                    "披露持股(%)": "",
                    "依据": "文件",
                }
            ]
        )
        root, chain, source = control_index(edges, pd.DataFrame())["甲"]
        self.assertEqual(
            (root, chain, source), ("杭州市人民政府", "乙 → 杭州市人民政府", "文件")
        )

    def test_coverage(self):
        frame = national_frame(Path("data"))
        ppn = frame[
            frame["债券代码"].str.startswith("资料-") & frame["是否PPN"].eq("是")
        ]
        self.assertTrue(ppn["补录依据"].str.contains("#page=").all())
        self.assertFalse(ppn.duplicated(["发行人", "债券简称"]).any())
        self.assertTrue(ppn["金额依据"].eq("披露文件").all())
        missing = (
            pd.to_numeric(frame["发行规模(亿元)"], errors="coerce").fillna(0).le(0)
        )
        self.assertTrue(frame.loc[missing, "金额依据"].eq("金额待核").all())
        self.assertTrue(frame.loc[frame["控制链"].ne(""), "穿透依据"].ne("").all())

    def test_offline_evidence_panel_has_unique_target(self):
        for path in ["scripts/dashboard_template.html", "城投债看板.html"]:
            html = Path(path).read_text(encoding="utf8")
            for name in ("quality", "evidence-coverage", "proofs"):
                self.assertEqual(html.count(f'id="{name}"'), 1)
                self.assertIn(f"$('#{name}')", html)
