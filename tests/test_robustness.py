"""壊れたJSONで止まること・原子的な書き込み・検索JSのエスケープのテスト(ネットワーク不使用)。"""
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers
import generate_site as G
import crawl
import fileio


class TestBrokenJsonStops(unittest.TestCase):
    def test_missing_file_returns_default(self):
        with helpers.TempData() as base:
            self.assertEqual(crawl.load_json(base / "none.json", {"a": 1}), {"a": 1})
            self.assertIsNone(crawl.load_product("dennys", "no-such-product"))
            self.assertEqual(crawl.load_chain_products("dennys"), [])
            self.assertIsNone(crawl.baseline_for("dennys"))

    def test_broken_file_raises_with_path(self):
        with helpers.TempData() as base:
            p = base / "baseline_ids.json"
            p.write_text("{broken", encoding="utf-8")
            with self.assertRaises(ValueError) as cm:
                crawl.load_json(p, {})
            self.assertIn(str(p), str(cm.exception))
            with self.assertRaises(ValueError):
                crawl.baseline_for("dennys")
            with self.assertRaises(ValueError):
                crawl.save_baseline("dennys", {"x"})
            # 壊れたファイルは上書きされずそのまま残る
            self.assertEqual(p.read_text(encoding="utf-8"), "{broken")

    def test_broken_list_state_and_pending_raise(self):
        with helpers.TempData():
            crawl.LIST_STATE_PATH.write_text("", encoding="utf-8")
            with self.assertRaises(ValueError):
                crawl.ratio_ok("dennys", 10, "2026-12-05")

    def test_broken_product_json_raises_in_crawl_side(self):
        with helpers.TempData():
            d = crawl.PRODUCTS / "dennys"
            d.mkdir(parents=True)
            f = d / "x.json"
            f.write_text('{"product_id": "x", ', encoding="utf-8")
            with self.assertRaises(ValueError) as cm:
                crawl.load_product("dennys", "x")
            self.assertIn(str(f), str(cm.exception))
            with self.assertRaises(ValueError) as cm:
                crawl.load_chain_products("dennys")
            self.assertIn(str(f), str(cm.exception))

    def test_generate_stops_on_broken_product_json(self):
        with tempfile.TemporaryDirectory() as t:
            products = Path(t) / "products"
            (products / "dennys").mkdir(parents=True)
            good = products / "dennys" / "a.json"
            good.write_text(json.dumps({"product_id": "a", "chain": "dennys", "name": "ok"}), encoding="utf-8")
            with mock.patch.object(G, "PRODUCTS", products):
                self.assertEqual(len(G.load_all_products()), 1)
                bad = products / "dennys" / "b.json"
                bad.write_text("{oops", encoding="utf-8")
                with self.assertRaises(ValueError) as cm:
                    G.load_all_products()
                self.assertIn(str(bad), str(cm.exception))


class TestAtomicWrite(unittest.TestCase):
    def test_writes_and_leaves_no_temp_files(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "sub" / "a.json"
            fileio.atomic_write_text(p, '{"a": 1}')
            self.assertEqual(p.read_text(encoding="utf-8"), '{"a": 1}')
            self.assertEqual([x.name for x in p.parent.iterdir()], ["a.json"])

    def test_uses_os_replace_from_same_directory(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "a.json"
            with mock.patch("fileio.os.replace", wraps=os.replace) as rep:
                fileio.atomic_write_text(p, "x")
            src, dst = rep.call_args[0]
            self.assertEqual(Path(src).parent, p.parent)
            self.assertEqual(Path(dst), p)
            self.assertNotEqual(Path(src), p)

    def test_failure_keeps_old_content_and_cleans_temp(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "a.json"
            p.write_text("old", encoding="utf-8")
            with mock.patch("fileio.os.replace", side_effect=OSError("boom")):
                with self.assertRaises(OSError):
                    fileio.atomic_write_text(p, "new")
            self.assertEqual(p.read_text(encoding="utf-8"), "old")
            self.assertEqual([x.name for x in Path(t).iterdir()], ["a.json"])

    def test_save_json_is_atomic(self):
        with helpers.TempData() as base:
            with mock.patch("fileio.os.replace", wraps=os.replace) as rep:
                crawl.save_json(base / "x.json", {"k": "あ"})
            self.assertTrue(rep.called)
            self.assertEqual(json.loads((base / "x.json").read_text(encoding="utf-8")), {"k": "あ"})


class TestSearchJsEscape(unittest.TestCase):
    def test_has_esc_and_safe_url(self):
        js = G.SEARCH_JS
        self.assertIn("function esc(", js)
        self.assertIn("function safeUrl(", js)
        for ch in ("&amp;", "&lt;", "&gt;", "&quot;", "&#39;"):
            self.assertIn(ch, js)

    def test_fields_are_not_put_into_innerhtml_raw(self):
        js = G.SEARCH_JS
        for raw in ("+ it.n", "+ it.c ", "+ it.u ", "+ it.cn", "+ it.d "):
            self.assertNotIn(raw, js)
        self.assertRegex(js, r"esc\(it\.n\)")
        self.assertRegex(js, r"esc\(safeUrl\(it\.u\)\)")
        self.assertRegex(js, r"esc\(it\.c\)")


if __name__ == "__main__":
    unittest.main()
