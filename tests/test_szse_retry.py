import unittest
from unittest.mock import Mock, patch
import requests
from scripts.fetch_exchange_bonds import szse_report


class ShenzhenTest(unittest.TestCase):
    @patch("scripts.fetch_exchange_bonds.time.sleep")
    def test_remember_reachable_site(self, sleep):
        session = requests.Session()
        ok = Mock()
        ok.json.return_value = [{"metadata":{"pagecount":2},"data":[{"zqdm":"001"}]}]
        session.get = Mock(side_effect=[requests.ConnectionError(), ok, ok])
        for page in [1,2]:
            szse_report(session,"1907_gsz",page)
        hosts = [c.args[0].split("/")[2] for c in session.get.call_args_list]
        self.assertEqual(hosts, ["www.szse.cn","bond.szse.cn","bond.szse.cn"])

    @patch("scripts.fetch_exchange_bonds.time.sleep")
    def test_empty_abs_not_accepted(self, sleep):
        session = requests.Session()
        session.get = Mock()
        session.get.return_value.json.return_value = [{"data":[{"zqdm":"001"}]}]
        with self.assertRaises(ValueError):
            szse_report(session,"gscpxq")
        self.assertEqual(session.get.call_count,4)
