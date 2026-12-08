#!/usr/bin/env python3
"""离线单测：只依赖 fixtures/（已脱敏）。python3 -m unittest discover -s tests"""

import os
import re
import unittest

import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hibor_client import (mask, normalize, parse_terminal_detail,
                          parse_terminal_list, parse_web_content,
                          parse_web_search, parse_web_shell)

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def load(name, encoding="utf-8"):
    with open(os.path.join(FIX, name), encoding=encoding) as f:
        return f.read()


class TerminalListTest(unittest.TestCase):
    def setUp(self):
        self.rows = parse_terminal_list(load("terminal_list_page.html"))

    def test_50_rows(self):
        self.assertEqual(len(self.rows), 50)

    def test_first_row_fields(self):
        r = self.rows[0]
        self.assertEqual(r["did"], "5298782")
        self.assertEqual(r["category"], "公司调研")
        self.assertEqual(r["industry"], "公司研究")
        self.assertTrue(r["authors"].startswith("黄帅斌"), r["authors"])
        self.assertTrue(r["share_time"].startswith("2026-12-07"), r["share_time"])
        self.assertEqual(r["pages"], "37")
        # %26keyy 不得读成 26K
        self.assertTrue(r["size_kb"].startswith("1731"), r["size_kb"])

    def test_title_from_attr_not_truncated(self):
        self.assertIn("光大证券", self.rows[0]["title"])
        self.assertNotIn("...", self.rows[0]["title"])


class TerminalDetailTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = parse_terminal_detail(load("terminal_doc_detail.html"))

    def test_fields(self):
        self.assertEqual(self.d["broker"], "光大证券")
        self.assertEqual(self.d["rating"], "增持（首次）")
        self.assertEqual(self.d["pages"], "37")
        self.assertEqual(self.d["stock_name"], "宇树科技")
        self.assertEqual(self.d["stock_code"], "688836")

    def test_web_bridge(self):
        self.assertTrue(
            self.d["web_hex"] == "c6c545e36aeeb3b311db93c6b82292a6",
            self.d["web_hex"])

    def test_abstract(self):
        a = self.d["abstract"]
        self.assertEqual(a.count("\n") + 1, 5)          # 5 段
        self.assertNotIn("慧博投研资讯", a)               # 水印已剔除
        self.assertIn("增持", a)
        self.assertGreater(len(a), 500)


class WebSearchTest(unittest.TestCase):
    def setUp(self):
        self.rows, self.total = parse_web_search(load("web_search_fragment.html"))

    def test_10_rows_and_total(self):
        self.assertEqual(len(self.rows), 10)
        self.assertGreaterEqual(self.total, 15)          # 基线 21

    def test_first_row_fields(self):
        r = self.rows[0]
        self.assertEqual(r["stock_code"], "688836")
        self.assertEqual(r["stock_name"], "宇树科技")
        self.assertEqual(r["broker"], "光大证券")
        self.assertEqual(r["date"], "2026-12-07")
        self.assertEqual(r["rating"], "增持（首次）")
        self.assertEqual(r["size_kb"], "1731")
        self.assertEqual(r["pages"], "37")


class WebDetailTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ncid = parse_web_shell(load("web_shell.html"))
        cls.wd, cls.truncated = parse_web_content(load("web_content_fragment.html"))
        cls.td = parse_terminal_detail(load("terminal_doc_detail.html"))

    def test_ncid_present(self):
        self.assertTrue(self.ncid)

    def test_not_truncated(self):
        self.assertFalse(self.truncated)

    def test_fields(self):
        self.assertTrue(self.wd["share_time"].startswith("2026-12-07"))
        self.assertEqual(self.wd["rating"], "增持（首次）")
        self.assertIn("宇树科技", self.wd["title"])

    def test_abstract_identical_with_terminal(self):
        """同一报告：官网摘要与终端摘要逐字一致（doc §7.3 实测结论）"""
        self.assertEqual(self.wd["abstract"], self.td["abstract"])


class NormalizeTest(unittest.TestCase):
    def test_cross_backend_consistency(self):
        t_rows = parse_terminal_list(load("terminal_list_page.html"))
        t_det = parse_terminal_detail(load("terminal_doc_detail.html"))
        w_rows, _ = parse_web_search(load("web_search_fragment.html"))
        w_det, _ = parse_web_content(load("web_content_fragment.html"))
        t = normalize(t_rows[0], t_det, "terminal")
        w = normalize(w_rows[0], w_det, "web")
        for k in ("broker", "date", "rating", "pages", "web_url", "abstract"):
            self.assertEqual(t[k], w[k], f"字段 {k} 跨后端不一致")


class MaskTest(unittest.TestCase):
    def test_mask_tokens(self):
        s = "http://sys.hibor.com.cn/x?abc=AbCdEf123456&def=XyZ987654321&keyy=Kk12345678"
        m = mask(s)
        self.assertNotIn("AbCdEf123456", m)
        self.assertIn("abc=<x>", m)
        self.assertIn("def=<x>", m)
        self.assertIn("keyy=<x>", m)

    def test_mask_account(self):
        m = mask("indexqx/indexview_zn.asp?fromname=HW808009973")
        self.assertNotIn("HW808009973", m)
        self.assertIn("fromname=<user>", m)

    def test_fixtures_have_no_tokens(self):
        for name in ("terminal_list_page.html", "terminal_doc_detail.html",
                     "terminal_watchlist_gbk.html"):
            text = load(name)
            for m in re.finditer(r"(abc|def|xyz|keyy)=([A-Za-z0-9]+)", text):
                self.assertEqual(m.group(2), "TOKEN",
                                 f"{name} 残留未脱敏令牌 {m.group(0)[:12]}…")


class WatchlistTest(unittest.TestCase):
    def test_labcodes_gbk(self):
        text = load("terminal_watchlist_gbk.html")  # 采集时已解码转存UTF-8
        m = re.search(r'id="labcodes"[^>]*>([^<]*)<', text)
        codes = [c for c in m.group(1).strip("|").split("|") if c]
        self.assertIn("688836", codes)
        self.assertTrue(all(re.fullmatch(r"\d{6}", c) for c in codes))


if __name__ == "__main__":
    unittest.main(verbosity=2)
