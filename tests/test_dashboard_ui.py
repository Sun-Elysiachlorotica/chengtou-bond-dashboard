"""Exercise the main dashboard flow, including filter state across views."""
import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest


class DashboardUI(unittest.TestCase):
    def test_filters_and_views(self):
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=120)

        def refresh():
            app.run()
            self.assertFalse(app.exception, [e.message for e in app.exception])
            self.assertFalse(app.error, [e.value for e in app.error])

        refresh()
        baseline = [m.value for m in app.metric[:4]]
        self.assertEqual(len(baseline), 4)
        self.assertEqual(app.session_state["views"], "市场总览")
        app.checkbox(key="filter_ppn").check()
        refresh()
        self.assertNotEqual(app.metric[0].value, baseline[0])
        app.text_input(key="filter_keyword").input("无匹配记录测试_XYZ")
        refresh()
        self.assertFalse(app.metric)
        next(b for b in app.button if b.label == "清除筛选").click()
        refresh()
        self.assertEqual([m.value for m in app.metric[:4]], baseline)
        app.session_state["views"] = "数据管理"
        refresh()
        self.assertFalse(app.checkbox(key="filter_ppn").value)
        self.assertTrue(any("募集说明书解析" in e.label for e in app.expander))
        self.assertEqual([m.value for m in app.metric[:4]], baseline)
