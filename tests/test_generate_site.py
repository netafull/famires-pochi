"""サイト生成のテスト(ネットワーク不使用)。商品の dict から HTML を作る関数を直接確かめる。"""
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401
import generate_site as G
import crawl


def setUpModule():
    """テストはネタフルの記事キャッシュ(data/netaful_reviews.json)に左右されないよう、空にしておく。"""
    global _patch
    _patch = mock.patch.object(G, "ARTICLES_BY_ID", {})
    _patch.start()
    G.REVIEWS.update({"articles": {}, "matches": {}})


def tearDownModule():
    _patch.stop()


def item(chain="dennys", pid="dessert-sweet-potato-sundae", name="蜜いものザ・サンデー～紅天使使用", **kw):
    p = crawl.base_product(chain, pid, name, "2026-11-23T07:00:00+09:00", "2026-11-23")
    crawl.set_initial_price(p, 1969, None, "2026-11-23")
    p.update({"fair": "蜜いもデザート", "price_excl_tax": 1790, "limited_kind": "フェア",
              "official_url": "https://www.dennys.jp/menu/dessert/sweet-potato-sundae/",
              "stores_note": "一部の店舗(新宿西口店・赤坂駅前店・浅草雷門店など)では、価格や取り扱いが異なります"})
    p.update(kw)
    return p


class TestPriceAndPeriod(unittest.TestCase):
    def test_price_is_tax_included(self):
        self.assertEqual(G.fmt_price(item()), "1,969円（税込）")
        self.assertEqual(G.fmt_price(item(price=None)), "")

    def test_period_uses_recording_start_when_launch_unknown(self):
        self.assertEqual(G.period_text(item()), "2026-11-23（記録開始日）〜 販売中")
        self.assertEqual(G.period_text(item(launch_date="2026-10-28")), "2026-10-28〜 販売中")

    def test_period_for_regular_ignores_launch_date(self):
        # フェアから切り替わった定番は開始日が残っているが、販売期間は記録開始日で出す
        it = item(limited_kind="定番", launch_date="2026-10-28")
        self.assertEqual(G.period_text(it), "2026-11-23（記録開始日）〜 販売中")

    def test_ended_period_says_observed(self):
        it = item(status="ended", ended_observed_at="2026-12-20")
        self.assertEqual(G.period_text(it), "2026-11-23（記録開始日）〜2026-12-20")
        self.assertIn("消えたことを確認した日", G.period_text(it, detailed=True))

    def test_end_date_note(self):
        # 終了日の公式発表が無い期間限定商品は、事実表に「いつまで」行を出す(2026-12-04のオーナー決定)
        self.assertEqual(G.end_date_note(item(launch_date="2026-10-28")), "公式発表が見当たりません")
        # 終了予定が取れている商品と終了済みの商品には出さない
        self.assertIsNone(G.end_date_note(item(planned_end_text="2026年12月20日まで")))
        self.assertIsNone(G.end_date_note(item(status="ended", ended_observed_at="2026-12-20")))
        # 販売期間の文自体には付けない(事実表の別行で出す)
        self.assertNotIn("いつまで", G.period_text(item(launch_date="2026-10-28"), detailed=True))
        self.assertEqual(G.period_text(item(launch_date="2026-10-28"), detailed=True),
                         "2026-10-28〜 販売中")

    def test_end_date_note_cocos_same_as_other_chains(self):
        # ココスは2026-12-14から記事本文の終了予定を巡回で拾うので、「公式サイトでご確認ください」の特例は無い
        self.assertEqual(G.end_date_note(item(chain="cocos")), "公式発表が見当たりません")
        self.assertIsNone(G.end_date_note(item(chain="cocos", planned_end_text="2027年1月下旬")))

    def test_period_detailed_with_planned_end_dekade_does_not_double_yotei(self):
        # 旬は日付に変換せず公式の言い方のまま。末尾の「（予定）」は「終了予定：」と重なるので外す
        it = item(launch_date="2026-12-08", planned_end_text="2027年1月下旬")
        self.assertEqual(G.period_text(it, detailed=True), "2026-12-08〜 販売中（終了予定：2027年1月下旬）")
        it = item(launch_date="2026-12-08", planned_end_text="2027年2月上旬（予定）")
        self.assertEqual(G.period_text(it, detailed=True), "2026-12-08〜 販売中（終了予定：2027年2月上旬）")

    def test_period_detailed_with_planned_end(self):
        it = item(launch_date="2026-10-28", planned_end_text="2026年12月20日まで")
        self.assertEqual(G.period_text(it, detailed=True),
                         "2026-10-28〜 販売中（終了予定：2026年12月20日まで）")

    def test_period_detailed_regular_has_no_end_note(self):
        # 定番メニューには「いつまで」を付けない(終了の概念が無い)
        it = item(limited_kind="定番", launch_date="2026-10-28")
        self.assertIsNone(G.end_date_note(it))
        self.assertNotIn("いつまで", G.period_text(it, detailed=True))


class TestPeriodSupplements(unittest.TestCase):
    def write(self, data):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        f = Path(d.name) / "period_supplements.json"
        f.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return f

    def sp(self, **kw):
        base = {"chain": "dennys", "fair_contains": "蜜いも", "start_date": "2026-10-28",
                "end_text": "2027年1月12日まで", "source_url": "https://example.com/pr", "checked": "2026-12-14"}
        base.update(kw)
        return base

    def test_repo_file_exists_and_is_valid(self):
        # 実データ(マルが後で記入する)が壊れていないことの確認。件数は問わない
        self.assertTrue(G.PERIOD_SUPPLEMENTS_PATH.exists())
        self.assertIsInstance(G.load_period_supplements(), list)

    def test_missing_file_is_empty(self):
        self.assertEqual(G.load_period_supplements(Path("/nonexistent/period_supplements.json")), [])

    def test_valid_file_loads(self):
        f = self.write({"_comment": "x", "supplements": [self.sp(note="メモ")]})
        self.assertEqual(len(G.load_period_supplements(f)), 1)

    def test_broken_files_raise(self):
        bad = [
            "{ not json",
            {"supplements": "x"},
            {"supplements": ["x"]},
            {"supplements": [self.sp(chain="nosuch")]},
            {"supplements": [self.sp(start_date="2026/10/28")]},
            {"supplements": [self.sp(start_date="2026-13-01")]},
            {"supplements": [self.sp(checked="昨日")]},
            {"supplements": [self.sp(source_url="ftp://x")]},
            {"supplements": [self.sp(source_url="www.example.com")]},
            {"supplements": [{k: v for k, v in self.sp().items() if k != "end_text"}]},
            {"supplements": [self.sp(fair_contains="")]},
            {"supplements": [self.sp(end_text=None)]},
        ]
        for data in bad:
            with self.subTest(data=data):
                with self.assertRaises(ValueError):
                    G.load_period_supplements(self.write(data))

    def test_applies_within_seven_days_only(self):
        sps = [self.sp()]
        near = item(launch_date="2026-11-04")   # +7日: 当たる
        far = item(launch_date="2026-11-05")    # +8日: 当たらない
        before = item(launch_date="2026-10-21")  # -7日: 当たる
        unknown = item()                         # launch_date なし・記録開始日(11-23)が+26日: 当たらない
        self.assertEqual(G.apply_period_supplements([near, far, before, unknown], sps), 2)
        self.assertEqual(near["planned_end_text"], "2027年1月12日まで")
        self.assertEqual(near["planned_end_source"], "period_supplement")
        self.assertIsNone(far["planned_end_text"])
        self.assertEqual(before["planned_end_text"], "2027年1月12日まで")
        self.assertIsNone(unknown["planned_end_text"])

    def test_without_launch_date_uses_recording_start(self):
        # 2026-12-15から: launch_date が無い商品は記録上の開始日(初めて見つけた日)で比べる
        # (ビッグボーイ・ジョナサンはフェア商品の開始日がほぼ取れないため)
        sps = [self.sp(start_date="2026-12-08")]
        seen_next_day = item(first_seen_at="2026-12-09T07:00:00+09:00")       # +1日: 当たる
        seen_late = item(pid="late", first_seen_at="2026-12-16T07:00:00+09:00")  # +8日: 当たらない
        self.assertEqual(G.apply_period_supplements([seen_next_day, seen_late], sps), 1)
        self.assertEqual(seen_next_day["planned_end_text"], "2027年1月12日まで")
        self.assertIsNone(seen_late["planned_end_text"])

    def test_launch_date_wins_over_recording_start(self):
        # launch_date があればそちらで比べる(記録開始日が近くても、公式の開始日が離れていれば当てない)
        sps = [self.sp(start_date="2026-12-08")]
        it = item(launch_date="2026-10-28", first_seen_at="2026-12-09T07:00:00+09:00")
        self.assertEqual(G.apply_period_supplements([it], sps), 0)

    def test_relaunched_item_uses_reappeared_date(self):
        # 再登場した商品は、再登場を確認した日(今季の起点)で比べる。昨季の初回観測日では当てない
        sps = [self.sp(start_date="2026-12-08")]
        back = item(first_seen_at="2025-12-09T07:00:00+09:00",
                    relaunches=[{"ended_observed_at": "2026-01-20", "reappeared_at": "2026-12-10"}])
        old = item(pid="old", first_seen_at="2025-12-09T07:00:00+09:00")
        self.assertEqual(G.apply_period_supplements([back, old], sps), 1)
        self.assertIsNone(old["planned_end_text"])

    def test_matches_fair_or_name_nfkc_and_chain(self):
        sps = [self.sp(fair_contains="ＡＢＣフェア")]  # 全角で書いても半角の商品名に当たる
        by_fair = item(launch_date="2026-10-28", fair="ABCフェア開催中", name="何か")
        by_name = item(pid="b", launch_date="2026-10-28", fair="別", name="ABCフェア限定パフェ")
        other = item(pid="c", launch_date="2026-10-28", fair="別", name="別の商品")
        other_chain = item(chain="cocos", pid="d", launch_date="2026-10-28", fair="ABCフェア")
        G.apply_period_supplements([by_fair, by_name, other, other_chain], sps)
        self.assertTrue(by_fair["planned_end_text"] and by_name["planned_end_text"])
        self.assertIsNone(other["planned_end_text"])
        self.assertIsNone(other_chain["planned_end_text"])

    def test_crawled_value_wins_and_regular_and_ended_are_skipped(self):
        sps = [self.sp()]
        crawled = item(launch_date="2026-10-28", planned_end_text="2026年12月20日まで")
        regular = item(pid="r", launch_date="2026-10-28", limited_kind="定番")
        ended = item(pid="e", launch_date="2026-10-28", status="ended", ended_observed_at="2026-12-01")
        self.assertEqual(G.apply_period_supplements([crawled, regular, ended], sps), 0)
        self.assertEqual(crawled["planned_end_text"], "2026年12月20日まで")
        self.assertIsNone(regular["planned_end_text"])
        self.assertIsNone(ended["planned_end_text"])

    def test_applied_item_shows_end_in_period_and_drops_note(self):
        it = item(launch_date="2026-10-28")
        self.assertEqual(G.end_date_note(it), "公式発表が見当たりません")
        G.apply_period_supplements([it], [self.sp(end_text="2027年2月上旬（予定）")])
        self.assertIsNone(G.end_date_note(it))
        self.assertEqual(G.period_text(it, detailed=True), "2026-10-28〜 販売中（終了予定：2027年2月上旬）")
        h = G.render_item_page(it)
        self.assertNotIn("<th>いつまで</th>", h)
        self.assertIn("（終了予定：2027年2月上旬）", h)


class TestItemPage(unittest.TestCase):
    def test_item_page_says_end_not_announced(self):
        h = G.render_item_page(item(launch_date="2026-10-28"))
        self.assertIn("<tr><th>いつまで</th><td>公式発表が見当たりません</td></tr>", h)
        # 終了予定が取れている商品と、定番の商品ページには出ない
        h2 = G.render_item_page(item(launch_date="2026-10-28", planned_end_text="2026年12月20日まで"))
        self.assertIn("（終了予定：2026年12月20日まで）", h2)
        self.assertNotIn("<th>いつまで</th>", h2)
        h3 = G.render_item_page(item(limited_kind="定番", launch_date="2026-10-28"))
        self.assertNotIn("<th>いつまで</th>", h3)
        # ココスも他チェーンと同じ文言(2026-12-14に特例を外した)
        h4 = G.render_item_page(item(chain="cocos", launch_date="2026-10-28"))
        self.assertIn("<tr><th>いつまで</th><td>公式発表が見当たりません</td></tr>", h4)
        self.assertNotIn("公式サイトでご確認ください</td>", h4)

    def test_facts_only_and_source_link(self):
        h = G.render_item_page(item(launch_date="2026-10-28"))
        self.assertIn("蜜いものザ・サンデー～紅天使使用", h)
        self.assertIn("1,969円（税込）", h)
        self.assertIn("税抜価格", h)
        self.assertIn("1,790円", h)
        self.assertIn("蜜いもデザート", h)
        self.assertIn("2026-10-28〜 販売中", h)
        self.assertIn("出典：デニーズ公式サイト（2026年11月23日時点）", h)
        self.assertIn('href="https://www.dennys.jp/menu/dessert/sweet-potato-sundae/"', h)
        self.assertIn("一部の店舗", h)

    def test_no_description_nutrition_allergen_or_images(self):
        h = re.sub(r"<style>.*?</style>", "", G.render_item_page(item()), flags=re.S)
        for word in ("栄養成分", "アレルゲン", "kcal", "カロリー", "blockquote"):
            self.assertNotIn(word, h)
        self.assertNotRegex(h, r"<img[^>]+src=\"(?!/assets/)")  # サイトのアイコン以外の画像は無い

    def test_allergy_notice_links_to_official_page(self):
        h = G.render_item_page(item())
        url = G.CHAIN_OFFICIAL["dennys"]["allergy_url"]
        label = G.CHAIN_OFFICIAL["dennys"]["allergy_label"]
        # ページ生成後にaタグへ data-google-vignette が足されるので、リンクの中身は正規表現で見る
        m = re.search(r"<p class='note'>アレルギー情報は公式サイトでご確認ください：<a ([^>]*)>([^<]*)</a></p>", h)
        self.assertIsNotNone(m)
        self.assertIn(f'href="{url}" target="_blank" rel="noopener"', m[1])
        self.assertEqual(m[2], label)
        self.assertLess(h.index("出典："), h.index("アレルギー情報は公式サイト"))

    def test_allergy_notice_every_chain_has_url(self):
        for chain in G.CHAIN_NAME:
            off = G.CHAIN_OFFICIAL[chain]
            self.assertTrue(off.get("allergy_url", "").startswith("https://"), chain)
            self.assertTrue(off.get("allergy_label"), chain)

    def test_allergy_notice_without_url_has_no_link(self):
        saved = dict(G.CHAIN_OFFICIAL["dennys"])
        try:
            G.CHAIN_OFFICIAL["dennys"].pop("allergy_url")
            h = G.render_allergy_note(item())
        finally:
            G.CHAIN_OFFICIAL["dennys"].clear()
            G.CHAIN_OFFICIAL["dennys"].update(saved)
        self.assertEqual(h, "<p class='note'>アレルギー情報は公式サイトでご確認ください。</p>")

    def test_allergy_notice_escapes_config_values(self):
        saved = dict(G.CHAIN_OFFICIAL["dennys"])
        try:
            G.CHAIN_OFFICIAL["dennys"]["allergy_url"] = 'https://x.example/?a=1&b="2"'
            G.CHAIN_OFFICIAL["dennys"]["allergy_label"] = "<b>ラベル</b>"
            h = G.render_allergy_note(item())
        finally:
            G.CHAIN_OFFICIAL["dennys"].clear()
            G.CHAIN_OFFICIAL["dennys"].update(saved)
        self.assertIn("a=1&amp;b=&quot;2&quot;", h)
        self.assertIn("&lt;b&gt;ラベル&lt;/b&gt;", h)
        self.assertNotIn("<b>", h)

    def test_launch_unknown_note(self):
        self.assertIn("発売日は不明のため、記録を始めた日から表示しています", G.render_item_page(item()))
        self.assertNotIn("発売日は不明", G.render_item_page(item(launch_date="2026-10-28")))

    def test_launch_source_note_only_for_indirect_matches(self):
        direct = G.render_item_page(item(launch_date="2026-10-28", launch_date_source="official_news"))
        fair = G.render_item_page(item(launch_date="2026-10-28", launch_date_source="official_news_fair"))
        self.assertNotIn("ずれることがあります", direct)
        self.assertIn("ずれることがあります", fair)

    def test_ended_note_and_relaunch(self):
        h = G.render_item_page(item(status="ended", ended_observed_at="2026-12-20"))
        self.assertIn("店頭ではまだ販売していることもあります", h)
        self.assertIn("販売終了", h)

    def test_price_history_only_when_changed(self):
        it = item()
        self.assertNotIn("価格の履歴", G.render_item_page(it))
        crawl.record_price(it, 2000, None, "2026-12-01")
        self.assertIn("価格の履歴", G.render_item_page(it))

    def test_single_h1_and_title(self):
        h = G.render_item_page(item())
        self.assertEqual(len(re.findall(r"<h1[ >]", h)), 1)
        self.assertIn("<title>デニーズ「蜜いものザ・サンデー～紅天使使用」の価格・販売期間｜ファミレスポチ</title>", h)

    def test_jonathan_item(self):
        it = item(chain="jonathan", pid="fair-abc", name="炙り鮭はらすといくらの出汁茶漬け膳", fair="秋のよくばりマルシェ",
                  official_url="https://www.skylark.co.jp/jonathan/menu/fair/index.html")
        h = G.render_item_page(it)
        self.assertIn("出典：ジョナサン公式サイト", h)
        self.assertIn("秋のよくばりマルシェ", h)

    def test_joyfull_item(self):
        it = item(chain="joyfull", pid="527", name="「幻のコショウのチキン竜田」", fair="世界の山ちゃんフェア",
                  official_url="https://www.joyfull.co.jp/menu/527",
                  stores_note="関東エリア店舗(東京都・埼玉県・千葉県・群馬県・栃木県・茨城県・福島県)では、メニューや価格が異なる場合があります")
        h = G.render_item_page(it)
        self.assertIn("出典：ジョイフル公式サイト", h)
        self.assertIn("世界の山ちゃんフェア", h)
        self.assertIn("関東エリア店舗", h)
        self.assertIn('href="https://www.joyfull.co.jp/menu/527"', h)

    def test_cocos_item(self):
        it = item(chain="cocos", pid="limited_sweets-roasted_sweet_potato_crepe2611", name="勤労感謝の芋栗かぼちゃクレープ",
                  fair="ココスの期間限定スイーツ",
                  official_url="https://www.cocos-jpn.co.jp/menu/fair/limited_sweets/roasted_sweet_potato_crepe2611.html",
                  launch_date="2026-11-19", launch_date_source="official_news")
        h = G.render_item_page(it)
        self.assertIn("出典：ココス公式サイト", h)
        self.assertIn("ココスの期間限定スイーツ", h)
        self.assertIn("2026-11-19〜 販売中", h)
        self.assertIn("<title>ココス「勤労感謝の芋栗かぼちゃクレープ」の価格・販売期間｜ファミレスポチ</title>", h)

    def test_steakdon_item_with_size_variants(self):
        it = item(chain="steakdon", pid="1636", name="黒毛和牛ステーキ", fair="フェアメニュー",
                  price=3278, price_max=4818, price_excl_tax=2980,
                  price_variants=[{"label": "100g", "price": 3278}, {"label": "150g", "price": 3938},
                                  {"label": "200g", "price": 4818}],
                  official_url="https://www.steak-don.jp/fmenu_detail.html?fmenu_item_id=1636",
                  stores_note="※店舗限定")
        h = G.render_item_page(it)
        self.assertIn("出典：ステーキのどん公式サイト", h)
        self.assertIn("フェアメニュー", h)
        self.assertIn("100g", h)
        self.assertIn("4,818円（税込）", h)
        self.assertIn("※店舗限定", h)


class TestBigboyPage(unittest.TestCase):
    def test_item_page_source_and_price_range(self):
        p = item(chain="bigboy", pid="grand-1", name="牡蠣フライ＆大俵ハンバーグ", price=1639, price_max=2035,
                 price_excl_tax=1490, fair="期間限定メニュー",
                 price_variants=[{"label": "大俵150g", "price": 1639}, {"label": "大俵250g", "price": 2035}],
                 source_list=["www.bigboyjapan.co.jp/menu/grand/"],
                 official_url="https://www.bigboyjapan.co.jp/menu/grand/")
        h = G.render_item_page(p, [p])
        self.assertIn("出典：ビッグボーイ公式サイト", h)
        self.assertIn("1,639〜2,035円（税込）", h)
        self.assertIn("<th>大俵150g</th><td>1,639円（税込）</td>", h)


class TestSameName(unittest.TestCase):
    def test_same_name_gets_a_qualifier(self):
        a = item(pid="a", name="おいもプリン", launch_date="2026-10-28")
        b = item(pid="b", name="おいもプリン", launch_date="2027-10-27")
        q = G.name_qualifiers([a, b])
        self.assertEqual(q[("dennys", "a")], "2026年10月発売")
        self.assertNotEqual(q[("dennys", "a")], q[("dennys", "b")])
        self.assertIn("同じ名前の商品", G.render_item_page(a, [a, b]))


class TestLists(unittest.TestCase):
    def setUp(self):
        self.items = [item(), item(pid="p2", name="おいもプリン", price=None),
                      item(chain="jonathan", pid="fair-1", name="とろサーモン＆いくら丼", fair="秋のよくばりマルシェ"),
                      item(chain="joyfull", pid="527", name="「幻のコショウのチキン竜田」", fair="世界の山ちゃんフェア",
                           official_url="https://www.joyfull.co.jp/menu/527")]

    def test_top_groups_by_chain_and_has_no_kcal_sort(self):
        h = G.render_top(self.items)
        self.assertIn("デニーズ (", h)
        self.assertIn("ジョナサン (", h)
        self.assertIn("ジョイフル (", h)
        self.assertNotIn("カロリー順", h)
        self.assertEqual(len(re.findall(r"<h1[ >]", h)), 1)
        self.assertIn('"name": "ファミレスポチ"', h)
        self.assertIn("<title>ファミレスポチ｜デニーズ・ジョナサン・ココス・ビッグボーイ・ジョイフル・ステーキのどん・ジョリーパスタの期間限定メニュー記録</title>", h)

    def test_card_has_no_image_besides_category_icon(self):
        for m in re.finditer(r"<img[^>]+>", G.render_card(self.items[0])):
            self.assertIn("/assets/icons/cat/", m.group(0))

    def test_chain_seo_mentions_price_not_nutrition(self):
        title, desc = G.chain_seo(G.CHAINS[0], self.items[:2])
        self.assertIn("デニーズの期間限定メニュー一覧", title)
        self.assertIn("価格を掲載", desc)
        self.assertNotIn("カロリー", desc)

    def test_archive_empty_and_with_months(self):
        self.assertIn("まだ販売が終わったメニューはありません", G.render_archive_index(self.items))
        ended = item(status="ended", ended_observed_at="2026-12-20", launch_date="2026-10-28")
        h = G.render_archive_index([ended])
        self.assertIn("/archive/2026-10/", h)

    def test_search_index(self):
        idx = G.build_search_index(self.items)
        self.assertEqual({i["c"] for i in idx}, {"dennys", "jonathan", "joyfull"})


class TestSiteFiles(unittest.TestCase):
    def test_sitemap_lastmod_and_robots(self):
        it = item()
        x = G.generate_sitemap([it], [])
        self.assertIn("https://famires.netaful.jp/items/dennys-dessert-sweet-potato-sundae.html", x)
        self.assertIn("<lastmod>2026-11-23</lastmod>", x)
        self.assertIn("https://famires.netaful.jp/chains/jonathan/", x)
        self.assertIn("https://famires.netaful.jp/chains/joyfull/", x)
        self.assertIn("Sitemap: https://famires.netaful.jp/sitemap.xml", G.generate_robots())

    def test_main_writes_everything_to_a_temp_docs(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "data" / "products" / "dennys").mkdir(parents=True)
            (base / "docs").mkdir()
            (base / "data" / "products" / "dennys" / "x.json").write_text(json.dumps(item(), ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(G, "PRODUCTS", base / "data" / "products"), mock.patch.object(G, "DOCS", base / "docs"):
                self.assertEqual(G.main(), 0)
            self.assertTrue((base / "docs" / "index.html").is_file())
            self.assertTrue((base / "docs" / "chains" / "jonathan" / "index.html").is_file())
            self.assertTrue((base / "docs" / "chains" / "cocos" / "index.html").is_file())
            self.assertEqual((base / "docs" / "CNAME").read_text(), "famires.netaful.jp\n")
            self.assertTrue((base / "docs" / "items" / "dennys-dessert-sweet-potato-sundae.html").is_file())

    def test_regular_items_are_shown_in_the_regular_section(self):
        # 定番はトップには混ぜず、チェーン別ページの「定番メニュー」の節・商品ページ・
        # 検索・サイトマップに出す(2026-11-30から。ファストフードポチと同じ方針)
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "data" / "products" / "bigboy").mkdir(parents=True)
            (base / "docs").mkdir()
            fair = item(chain="bigboy", pid="grand-fair", name="期間限定バーガー")
            reg = item(chain="bigboy", pid="grand-reg", name="定番ハンバーグ",
                       limited_kind="定番", fair="大俵ハンバーグ", launch_date="2026-10-01")
            (base / "data" / "products" / "bigboy" / "a.json").write_text(json.dumps(fair, ensure_ascii=False), encoding="utf-8")
            (base / "data" / "products" / "bigboy" / "b.json").write_text(json.dumps(reg, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(G, "PRODUCTS", base / "data" / "products"), mock.patch.object(G, "DOCS", base / "docs"):
                self.assertEqual(G.main(), 0)
            self.assertTrue((base / "docs" / "items" / "bigboy-grand-fair.html").is_file())
            self.assertTrue((base / "docs" / "items" / "bigboy-grand-reg.html").is_file())
            self.assertNotIn("定番ハンバーグ", (base / "docs" / "index.html").read_text(encoding="utf-8"))
            chain_page = (base / "docs" / "chains" / "bigboy" / "index.html").read_text(encoding="utf-8")
            self.assertIn("定番メニュー（1品）", chain_page)
            self.assertIn("定番ハンバーグ", chain_page)
            item_page = (base / "docs" / "items" / "bigboy-grand-reg.html").read_text(encoding="utf-8")
            self.assertIn("定番メニューとして記録しています", item_page)
            # 定番の商品ページでは、カテゴリ名は「フェア」の欄ではなく「カテゴリ」の欄に出す
            self.assertIn("<th>カテゴリ</th><td>大俵ハンバーグ</td>", item_page)
            self.assertNotIn("<th>フェア</th>", item_page)
            # 開始日が残っていても、販売期間は記録開始日で出す
            self.assertIn("2026-11-23（記録開始日）〜 販売中", item_page)
            self.assertNotIn("2026-10-01〜", item_page)
            self.assertIn("定番ハンバーグ", (base / "docs" / "search-index.json").read_text(encoding="utf-8"))
            self.assertIn("grand-reg", (base / "docs" / "sitemap.xml").read_text(encoding="utf-8"))


def morning_item(chain, pid, name, price, src, fair="朝食", **kw):
    return item(chain=chain, pid=pid, name=name, price=price, limited_kind="定番", fair=fair,
                source_list=[src], **kw)


class TestMorningPages(unittest.TestCase):
    """モーニングのページ(2026-12-21から)。判定は config の source_paths と商品の source_list。"""

    def setUp(self):
        self.d1 = morning_item("dennys", "morning-salmon-breakfast", "焼き鮭朝食", 682,
                               "www.dennys.jp/menu/morning/", fair="デニーズの和朝食")
        self.d2 = morning_item("dennys", "goodmorning-toast", "トースト", 253,
                               "www.dennys.jp/menu/goodmorning/", fair="人気の焼きたてトースト")
        self.d_end = morning_item("dennys", "morning-old", "終わった朝食", 600, "www.dennys.jp/menu/morning/",
                                  status="ended", ended_observed_at="2026-12-20")
        self.other = item()  # フェア商品(モーニングではない)
        self.bb = morning_item("bigboy", "morning-abc", "手ごねハンバーグ", 913, "www.bigboyjapan.co.jp/menu/morning",
                               fair="モーニング・グリル",
                               price_variants=[{"label": "サラダバー・スープバー付", "price": 913},
                                               {"label": "単品", "price": 649}])
        self.all = [self.d1, self.d2, self.d_end, self.other, self.bb]

    def test_is_morning_uses_source_paths(self):
        self.assertTrue(G.is_morning(self.d1))
        self.assertTrue(G.is_morning(self.d2))
        self.assertFalse(G.is_morning(self.other))
        self.assertTrue(G.is_morning(self.bb))
        # グランドメニューのビッグボーイはモーニングではない
        self.assertFalse(G.is_morning(morning_item("bigboy", "grand-x", "x", 1, "www.bigboyjapan.co.jp/menu/grand/")))
        # ジョナサンは guide_only で判定キーを持たない
        self.assertFalse(G.is_morning(morning_item("jonathan", "x", "x", 1, "www.skylark.co.jp/jonathan/menu/")))

    def test_chain_morning_page(self):
        c = [x for x in G.CHAINS if x["slug"] == "dennys"][0]
        h = G.render_morning_page(c, G.morning_items_of("dennys", self.all))
        self.assertIn("<title>デニーズのモーニングメニューと価格一覧｜ファミレスポチ</title>", h)
        self.assertIn("デニーズのモーニング（2品）", h)
        self.assertIn("開店〜11:00", h)
        self.assertIn("253〜682円（税込）", h)  # 価格帯は販売中だけ
        self.assertIn("デニーズの和朝食（1品）", h)
        self.assertIn("終了したモーニング（1品）", h)
        self.assertIn('<link rel="canonical" href="https://famires.netaful.jp/chains/dennys/morning/">', h)
        self.assertIn('href="/morning/"', h)
        self.assertNotIn("蜜いものザ・サンデー", h)
        self.assertEqual(len(re.findall(r"<h1[ >]", h)), 1)

    def test_cocos_title_has_choshoku(self):
        c = [x for x in G.CHAINS if x["slug"] == "cocos"][0]
        it = morning_item("cocos", "morning-premium_morning-x", "茜美人の目玉焼き朝定食", 715,
                          "www.cocos-jpn.co.jp/menu/morning/premium_morning/", fair="ココスのプレミアムモーニング")
        h = G.render_morning_page(c, [it])
        self.assertIn("<title>ココスのモーニング（朝食）メニューと価格一覧｜ファミレスポチ</title>", h)
        self.assertIn("オープン〜AM10:30", h)

    def test_bigboy_group_prefix_removed_and_variants_in_range(self):
        c = [x for x in G.CHAINS if x["slug"] == "bigboy"][0]
        h = G.render_morning_page(c, [self.bb])
        self.assertIn("<h3>グリル（1品）</h3>", h)
        self.assertIn("649〜913円（税込）", h)

    def test_joyfull_unknown_hours(self):
        self.assertIn("店舗により異なります", G.morning_hours("joyfull"))

    def test_hub_lists_chains_and_jonathan_guide_only(self):
        h = G.render_morning_hub(self.all)
        self.assertIn('href="/chains/dennys/morning/"', h)
        self.assertIn('href="/chains/bigboy/morning/"', h)
        self.assertNotIn('href="/chains/jonathan/morning/"', h)
        self.assertIn("digital-book.skylark.co.jp/library/books/", h)
        self.assertIn("価格を掲載していません", h)
        self.assertIn("ココスのモーニング（朝食）（記録の準備中）", h)
        self.assertNotIn('href="/chains/cocos/morning/"', h)

    def test_internal_links(self):
        self.assertIn('href="/chains/dennys/morning/"', G.render_morning_item_link(self.d1))
        self.assertEqual(G.render_morning_item_link(self.other), "")
        c = [x for x in G.CHAINS if x["slug"] == "dennys"][0]
        self.assertIn("デニーズのモーニング（2品・提供時間 開店〜11:00）",
                      G.render_morning_chain_link(c, G.morning_items_of("dennys", self.all)))
        self.assertEqual(G.render_morning_chain_link(c, []), "")
        # ジョナサン(guide_only)は単独ページが無いので、ハブの公式案内へつなぐ
        j = [x for x in G.CHAINS if x["slug"] == "jonathan"][0]
        jl = G.render_morning_chain_link(j, [])
        self.assertIn('href="/morning/"', jl)
        self.assertIn("ジョナサンのモーニング（公式メニューの案内）", jl)
        self.assertNotIn("/chains/jonathan/morning/", jl)
        self.assertIn('href="/chains/dennys/morning/"', G.render_item_page(self.d1, self.all))
        self.assertNotIn("/morning/", G.render_item_page(self.other, self.all))

    def test_main_writes_morning_pages_and_sitemap(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / "docs" / "chains" / "cocos" / "morning").mkdir(parents=True)  # 前回の残り(0品になった)
            for it in self.all:
                d = base / "data" / "products" / it["chain"]
                d.mkdir(parents=True, exist_ok=True)
                (d / f"{it['product_id']}.json").write_text(json.dumps(it, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(G, "PRODUCTS", base / "data" / "products"), mock.patch.object(G, "DOCS", base / "docs"):
                self.assertEqual(G.main(), 0)
            docs = base / "docs"
            self.assertTrue((docs / "chains" / "dennys" / "morning" / "index.html").is_file())
            self.assertTrue((docs / "chains" / "bigboy" / "morning" / "index.html").is_file())
            self.assertFalse((docs / "chains" / "cocos" / "morning").exists())
            self.assertFalse((docs / "chains" / "jonathan" / "morning").exists())
            self.assertTrue((docs / "morning" / "index.html").is_file())
            sm = (docs / "sitemap.xml").read_text(encoding="utf-8")
            self.assertIn("https://famires.netaful.jp/morning/</loc>", sm)
            self.assertIn("https://famires.netaful.jp/chains/dennys/morning/</loc>", sm)
            self.assertNotIn("chains/cocos/morning/", sm)
            chain = (docs / "chains" / "dennys" / "index.html").read_text(encoding="utf-8")
            self.assertIn('href="/chains/dennys/morning/"', chain)
            self.assertIn('href="/morning/"', (docs / "index.html").read_text(encoding="utf-8"))
            self.assertIn('href="/morning/"', (docs / "chains" / "index.html").read_text(encoding="utf-8"))

    def test_morning_config_is_complete(self):
        for slug in ("dennys", "joyfull", "cocos", "bigboy"):
            conf = G.morning_conf(slug)
            self.assertTrue(conf.get("source_paths"), slug)
            self.assertTrue(G.safe_http_url(conf.get("source_url")), slug)
            self.assertRegex(conf.get("checked") or "", r"^\d{4}-\d{2}-\d{2}$")
        j = G.morning_conf("jonathan")
        self.assertTrue(j.get("guide_only"))
        self.assertTrue(G.safe_http_url(j.get("book_url")))
        self.assertNotIn("source_paths", j)


class TestAdsAndAnalytics(unittest.TestCase):
    def test_ads_ga_and_disclosure_from_config(self):
        h = G.render_item_page(item())
        self.assertIn("ca-pub-2195959398357532", h)
        self.assertIn('data-ad-slot="1215675017"', h)
        self.assertIn("G-D8F2T2XB5W", h)
        self.assertIn("当サイトはGoogle AdSenseを掲載し、Googleアナリティクスを使っています。いずれもCookieを使うことがあります。", h)

    def test_item_page_has_header_ad_and_body_ad(self):
        # 商品ページはヘッダー下(トップと同じ枠)と本体側の枠で2枠になる(2026-12-04)
        h = G.render_item_page(item())
        self.assertEqual(h.count('<div class="ad-slot">'), 2)
        header_end = h.index("</header>")
        crumbs = h.index('<nav class="crumbs">')
        first_ad = h.index('<div class="ad-slot">')
        self.assertLess(header_end, first_ad)
        self.assertLess(first_ad, crumbs)

    def test_top_page_header_ad_unchanged(self):
        h = G.render_top([item()])
        header_end = h.index("</header>")
        first_ad = h.index('<div class="ad-slot">')
        self.assertLess(header_end, first_ad)
        self.assertLess(first_ad, h.index("<main>"))

    def test_disclosure_follows_actual_settings(self):
        with mock.patch.dict(G.CONFIG, {"ga_measurement_id": ""}):
            h = G.render_item_page(item())
            self.assertNotIn("アクセス解析", h)
            self.assertNotIn("googletagmanager", h)
        with mock.patch.dict(G.CONFIG, {"adsense_client_id": "", "adsense_ad_slot": "", "ga_measurement_id": ""}):
            h = G.render_item_page(item())
            self.assertNotIn("adsbygoogle", h)
            self.assertNotIn("Google AdSenseを掲載し", h)

    def test_footer_links(self):
        h = G.render_top([item()])
        self.assertIn("https://cafe.netaful.jp/", h)
        self.assertNotIn('href="https://famires.netaful.jp/">ファミレスポチ<span', h)
        self.assertIn("https://pochi.netaful.jp/", h)


class TestChainColors(unittest.TestCase):
    def test_css_has_light_and_dark_chain_colors(self):
        css = G.build_css()
        self.assertIn("--dennys: #B71C1C", css)
        self.assertIn("--jonathan: #1B5E20", css)
        self.assertIn("--cocos: #E65100", css)
        self.assertIn("--cocos: #FFB74D", css)
        self.assertIn("--joyfull: #6A1B9A", css)
        self.assertIn("--steakdon: #6D4C41", css)
        self.assertIn("--jollypasta: #00838F", css)
        self.assertIn("--jollypasta: #4DD0E1", css)
        self.assertIn("prefers-color-scheme: dark", css)


class TestSafeHttpUrl(unittest.TestCase):
    """外部URLは http(s):// のときだけリンクにする（javascript: などは出さない）。"""

    def test_unsafe_scheme_not_linked(self):
        for bad in ("javascript:alert(1)", "JavaScript:alert(1)", " javascript:alert(1)", "data:text/html,x", "/relative", "//evil.example/x", ""):
            self.assertEqual(G.safe_http_url(bad), "", bad)
            out = G.link_html("ラベル", bad)
            self.assertNotIn("<a ", out, bad)
            self.assertIn("ラベル", out)

    def test_https_linked(self):
        self.assertEqual(G.safe_http_url("https://example.com/a?b=1&c=2"), "https://example.com/a?b=1&c=2")
        out = G.link_html("ラベル", "https://example.com/a?b=1&c=2")
        self.assertIn('<a href="https://example.com/a?b=1&amp;c=2"', out)
        self.assertIn("http://example.com/", G.link_html("x", "http://example.com/"))


if __name__ == "__main__":
    unittest.main()
