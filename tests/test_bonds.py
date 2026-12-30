import json
import shutil
import subprocess
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd

import bond_core as core
from scripts import update_all as update
from scripts.export_html import DATA_FILES
from scripts.storage import merge_history, write_csv


def row(code="001", issuer="杭州(甲)", amount=10, start="2024-01-01", end="2025-01-31"):
    return {"债券代码": code, "债券简称": "示例" + code, "发行人": issuer, "起息日": start, "到期日": end,
            "城市": "杭州", "省份": "浙江", "发行规模(亿元)": amount, "状态": "存续",
            "数据截止日": "2024-02-29", "票面利率(%)": 3.0, "数据来源": "上海证券交易所"}


def load(rows):
    return core.load_bonds(pd.DataFrame(rows).to_csv(index=False).encode("utf-8-sig"))


def metrics(raw, asof="2024-02-29", basis="到期日"):
    return core.prepare_metrics(raw, pd.Timestamp(asof), basis, "发行人")


class Calculations(unittest.TestCase):
    def test_keywords_are_literal_and_codes_are_strings(self):
        df = load([row(), row("002", "南京")])
        for text in ["(", "001", "杭州("]:
            out = core.apply_scope(df, True, False, True, False, [], [], [], [], [], text)
            self.assertEqual(out.bond_code.tolist(), ["001"])

    def test_calendar_and_kpi_use_same_bounds(self):
        df = metrics(load([row(end="2025-02-28"), row("002", end="2025-03-01"),
                           row("003", end="2024-02-29"), row("004", start="2024-03-01")]))
        cutoff = pd.Timestamp("2024-02-29")
        matrix, labels = core.city_maturity_matrix(df, cutoff, 12)
        self.assertEqual(labels[-1], "2025-02")
        self.assertEqual(df.future_12m_amount.sum(), 10)
        self.assertEqual(matrix["合计"].sum(), 10)
        self.assertEqual(core.maturity_calendar(df, cutoff)["到期金额"].sum(), 10)

    def test_partial_month_is_not_actual(self):
        df = metrics(load([row(end="2024-02-22"), row("002", end="2024-02-12")]), "2024-02-15")
        flows = core.monthly_flows(df, pd.Timestamp("2024-01-01"), pd.Timestamp("2024-03-31"), pd.Timestamp("2024-02-15"))
        self.assertEqual(flows["净融资"].sum(), 10)
        self.assertEqual(flows["待到期"].sum(), 10)
        self.assertTrue(pd.isna(flows.iloc[-1]["净融资"]))

    def test_coupon_and_city_identity(self):
        rows = [row(), row("002"), row("003")]
        rows[1]["票面利率(%)"] = None
        rows[2]["省份"] = "另一省"
        df = metrics(load(rows))
        self.assertEqual(core.weighted_coupon(df), 3)
        self.assertTrue(pd.isna(core.weighted_coupon(df.iloc[1:2])))
        self.assertEqual(core.summarize_by(df, "city")["加权票面"].tolist(), [3, 3])

    def test_cross_market_review_preserves_records(self):
        rows = [row(), row()]
        rows[1]["数据来源"] = "中国货币网"
        df = load(rows)
        self.assertEqual(df.bond_id.nunique(), 2)
        self.assertEqual(len(core.cross_market_candidates(df)), 2)

    def test_put_and_actual_payment(self):
        rows = [row(), row("002")]
        for r in rows:
            r["回售日"] = "2024-03-05"
        rows[0]["实际兑付日"] = "2024-02-20"
        df = metrics(load(rows), basis="回售行权日")
        self.assertEqual(df.future_3m_amount.sum(), 10)
        self.assertEqual(df.outstanding_asof.sum(), 10)

    @unittest.skipUnless(shutil.which("node"), "JS comparison requires Node")
    def test_dashboard_matches_python(self):
        raw = core.load_bonds(None, DATA_FILES[0], DATA_FILES[1:])
        cutoff = raw.data_asof.max()
        for private in [True, False]:
            df = core.apply_scope(raw, True, False, private, False, [], [], [], [], [], "")
            df = metrics(df, cutoff)
            df = df[df.is_issued]
            js = subprocess.check_output(["node", "tests/metrics.js", str(int(private))], encoding="utf-8")
            values = json.loads(js)
            self.assertEqual(values["outN"], int(df.is_outstanding.sum()))
            for key, field in [("bal", "outstanding_asof"), ("f3", "future_3m_amount"),
                               ("f6", "future_6m_amount"), ("f12", "future_12m_amount"),
                               ("yn", "ytd_new_amount"), ("ym", "ytd_mat_amount")]:
                self.assertAlmostEqual(values[key], float(df[field].sum()), places=5)
            matrix, _ = core.city_maturity_matrix(df, cutoff, 12)
            self.assertAlmostEqual(values["calendar"], matrix["合计"].sum(), places=5)
            flows = core.monthly_flows(df, cutoff.replace(month=1, day=1), cutoff + pd.DateOffset(years=1), cutoff)
            self.assertAlmostEqual(flows["净融资"].sum(), values["yn"] - values["ym"], places=5)


class Updates(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.data = self.home / "data"
        self.path = self.data / "bonds_mtn.csv"
        write_csv(pd.DataFrame([row()]), self.path)
        self.original = self.path.read_bytes()

    def test_empty_cache_merge_is_idempotent(self):
        fresh = pd.DataFrame([row("002", start="2026-01-01", end="2027-01-01")])
        for _ in range(2):
            merged = merge_history(fresh, self.path, date(2026, 12, 19))
            write_csv(merged, self.path)
        self.assertEqual(set(merged["债券代码"]), {"001", "002"})
        self.assertEqual(merged.loc[merged["债券代码"].eq("001"), "状态"].item(), "已到期")

    def test_invalid_empty_or_shrinking_snapshots(self):
        with self.assertRaises(ValueError):
            write_csv(pd.DataFrame(), self.path)
        file = self.home / "check.csv"
        write_csv(pd.DataFrame([row()]), file)
        write_csv(pd.DataFrame([row(), row("002")]), self.path)
        with self.assertRaises(ValueError):
            update.validate(file, self.path, date(2024, 2, 29))

    def test_html_failure_does_not_publish(self):
        def fake(args, stage, cache, log):
            if args[0] == "fetch_mtn.py" and "mtn" in args:
                write_csv(pd.DataFrame([row("002") | {"数据截止日": date.today().isoformat()}]),
                          stage / "data" / self.path.name)
                return 0
            return 1

        with patch.object(update, "execute", side_effect=fake):
            self.assertEqual(update.run(self.data, log=lambda line: None), 1)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_partial_update_preserves_failed_source(self):
        def fake(args, stage, cache, log):
            if args[0] == "export_html.py":
                self.assertEqual((stage / "data" / self.path.name).read_bytes(), self.original)
                (stage / update.HTML).write_text("const D = {};", encoding="utf-8")
                return 0
            if "cp" in args:
                write_csv(pd.DataFrame([row("002") | {"数据截止日": date.today().isoformat()}]),
                          stage / "data/bonds_cp.csv")
                return 0
            return 1
        with patch.object(update, "execute", side_effect=fake):
            self.assertEqual(update.run(self.data, log=lambda line: None), 1)
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertTrue((self.data / "bonds_cp.csv").exists())

    def test_publication_rollback_and_lock(self):
        staged = self.home / "staged.csv"
        staged.write_bytes(b"new")
        with self.assertRaises(FileNotFoundError):
            update.publish([(staged, self.path), (self.home / "missing", self.home / "end")], self.data)
        self.assertEqual(self.path.read_bytes(), self.original)
        with update.FileLock(str(self.data / ".update.lock")):
            self.assertEqual(update.run(self.data, log=lambda line: None), 2)

    def test_all_steps_have_unique_outputs(self):
        names = [name for _, name, _ in update.build_steps()]
        self.assertEqual(names, [*(Path(f).name for f in DATA_FILES), update.ZHEJIANG, update.HTML])
        self.assertEqual(len(set(names)), len(names))


if __name__ == "__main__":
    unittest.main()
