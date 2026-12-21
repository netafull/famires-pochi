"""巡回(デニーズ・ジョナサン・ステーキのどん)と共通の仕組み(販売状況の追跡・歯止め・急減の検知・実行要約・連続日数・設定)のテスト。ネットワーク不使用。"""
import json
import re
import unittest
from unittest import mock

import helpers
from helpers import DENNYS, SKY, JOYFULL, FakeSite, TempData, run_chain, BlockedError, NotFoundError
import crawl
import synth as S

D_TOP = DENNYS + "/"
D_FUYU = DENNYS + "/menu/fuyudeni/"
D_MENU = DENNYS + "/menu/"
D_NEWS = DENNYS + "/news/"
D_OIMO = DENNYS + "/menu/oimo/"
D_COLLAB = DENNYS + "/menu/collaboration17/"
J_TOP = SKY + "/jonathan/menu/"
J_FAIR = SKY + "/jonathan/menu/fair/index.html"
J_DESSERT = SKY + "/jonathan/menu/dessert/index.html"
SD = "https://www.steak-don.jp"
SD_LIST = SD + "/fmenu_list.html?fmenu_categ_id=94"
SD_NEWS = SD + "/news.html"
SD_NEWS_ENTRIES = [("2026年09月09日", 1041, "9月17日（木）より「マロンスイーツフェア」開始")]
COCOS = "https://www.cocos-jpn.co.jp"
C_FAIR = COCOS + "/menu/fair/"
C_NEWS = COCOS + "/news/2026/menu/"

COCOS_NEWS = [
    ("/news/2026/menu/1119-122027.html", "2026-11-19",
     "本日より販売開始！ココスの期間限定スイーツ！「勤労感謝の芋栗かぼちゃクレープ」、ココウェブで200円引きクーポン配信中！"),
    ("/news/2026/menu/1105-122026.html", "2026-11-05",
     "【11月19日(木)開始】ココスの期間限定スイーツ！「勤労感謝の芋栗かぼちゃクレープ」、ココウェブで200円引きクーポンを配信します！"),
    ("/news/2026/menu/1006-115296.html", "2026-10-06",
     "【10月13日(火)開始】濃厚なチョコや甘酸っぱいカシスが上品な甘さのマロンを引き立てる！ココスが「マロンフェア」を開催！"),
]


def cocos_site(fairs=None, news=COCOS_NEWS, regulars=None):
    s = FakeSite()
    # 実サーバーは robots.txt が無く、存在しないパスに 403 でエラーページを返す
    s.set(COCOS + "/robots.txt", BlockedError("HTTP 403"))
    s.set(C_FAIR, S.cocos_fair_page(fairs) if fairs is not None else S.cocos_fair_page())
    s.set(C_NEWS, S.cocos_news(news))
    for path, name in crawl.parsers.COCOS_REGULAR_PAGES:
        title, items = (regulars or {}).get(path, (name, []))
        s.set(COCOS + path, S.cocos_menu_page(title, items))
    return s

OIMO_ITEMS = [
    ("蜜いものザ・サンデー～紅天使使用", 1790, 1969, "/menu/dessert/sweet-potato-sundae/"),
    ("蜜いものブリュレパンケーキ（パンケーキ4枚）", 980, 1078, "/menu/dessert/sweet-potato-brulee-pancakes/"),
    ("おいもプリン", 300, 330, "/menu/dessert/sweet-potato-pudding/"),
]
COLLAB_ITEMS = [("麻婆牡蠣＆豆腐", 690, 759, None), ("辛味噌らぁ麺", 1450, 1595, None)]
NEWS = [("2026/10/14", "「蜜いものザ・サンデー」&初登場「蜜いものブリュレパンケーキ」全8品10月28日（水）販売開始", "リード"),
        ("2026/10/1", "デニーズ×飯田商店 監修の新境地！ 10月14日（水）スタート", "リード")]


def dennys_site(oimo=OIMO_ITEMS, collab=COLLAB_ITEMS, news=NEWS, fairs=None, regulars=None):
    s = FakeSite()
    s.set(DENNYS + "/robots.txt", NotFoundError("404"))
    s.set(D_MENU, S.dennys_menu(fairs) if fairs else S.dennys_menu())
    s.set(D_OIMO, S.dennys_fair("蜜いもデザート", oimo))
    s.set(D_COLLAB, S.dennys_fair("飯田商店監修「味噌らぁ麺」", collab))
    s.set(D_NEWS, S.dennys_news(news))
    for path, name in crawl.parsers.DENNYS_REGULAR_PAGES:
        title, items = (regulars or {}).get(path, (name, []))
        s.set(DENNYS + path, S.dennys_grand(title, items))
    return s


def jonathan_site(fair_alt=S.JONATHAN_FAIR_ALT, dessert_alt=None, slugs=("collab", "fair", "dessert", "drink_bar")):
    s = FakeSite()
    s.set(SKY + "/robots.txt", "User-agent: *\nAllow: /\nDisallow: /company/\n")
    s.set(J_TOP, S.jonathan_top(slugs))
    s.set(J_FAIR, S.jonathan_page("秋のよくばりマルシェ", [fair_alt]))
    dessert_alt = dessert_alt or S.alt(("季節のジョナパフェ（早生みかん）", 999, 1099))
    s.set(J_DESSERT, S.jonathan_page("しあわせ早生みかん", [dessert_alt]))
    return s


def steakdon_site(items=S.STEAKDON_ITEMS, news=SD_NEWS_ENTRIES, regular=None):
    s = FakeSite()
    s.set(SD + "/robots.txt", NotFoundError("404"))
    s.set(SD_LIST, S.steakdon_fair_list(items))
    s.set(SD_NEWS, S.steakdon_news(news))
    # 定番カテゴリ: regular は {category数値: (見出し, items)}。渡されなければ全カテゴリ空。
    regular = regular or {}
    for cid in crawl.parsers.STEAKDON_REGULAR_CATEGORY_IDS:
        title, cat_items = regular.get(cid, (f"カテゴリ{cid}", ()))
        s.set(SD + f"/fmenu_list.html?fmenu_categ_id={cid}",
              S.steakdon_fair_list(cat_items, title=title))
    return s


JP = "https://www.jolly-pasta.co.jp"
JP_JSON = JP + "/json/jp_menu.json"
JP_INFO = JP + "/info/"
JP_CHEESE = JP + "/info/menu/20261124.html"
JP_APPLE = JP + "/info/menu/20261104.html"
JP_NEWS_ENTRIES = [
    ("2026.11.24", "/info/menu/20261124.html", "メニュー", "12月1日(火)「窯焼きチーズパスタフェア」が始まります！"),
    ("2026.11.04", "/info/menu/20261104.html", "メニュー", "11月10日(火)「リンゴのドルチェフェア」が始まります！"),
    ("2026.11.20", "/info/info/20261120.html", "お知らせ", "年末年始の営業時間について"),
]
JP_CHEESE_BODY = ("12月1日（火）より「窯焼きチーズパスタフェア」がスタート！<br>"
                  "★「～スープパスタ～ 牡蠣と彩り野菜のクリームスープパスタ」<br>"
                  "さらに、牡蠣とほうれん草のバターソテーは引き続き販売します！")
JP_APPLE_BODY = "11月10日（火）より「リンゴのドルチェフェア」がスタート！<br>★「焼きリンゴとバニラアイスのパイ」"


def jollypasta_site(menu=S.JOLLYPASTA_MENU, news=JP_NEWS_ENTRIES):
    s = FakeSite()
    s.set(JP + "/robots.txt", NotFoundError("404"))
    s.set(JP_JSON, S.jollypasta_menu_json(menu))
    s.set(JP_INFO, S.jollypasta_news_index(news))
    s.set(JP_CHEESE, S.jollypasta_news_article(body=JP_CHEESE_BODY))
    s.set(JP_APPLE, S.jollypasta_news_article(
        date="2026.11.04", title="11月10日(火)「リンゴのドルチェフェア」が始まります！", body=JP_APPLE_BODY))
    return s


def ids(chain):
    return sorted(p["product_id"] for p in crawl.load_chain_products(chain))


BIGBOY = "https://www.bigboyjapan.co.jp"
B_MENU = BIGBOY + "/menu/grand/"
B_FAIR = BIGBOY + "/fair/"
B_NEWS6555 = BIGBOY + "/news/fair/6555.html"

OIMO_ITEMS = [
    ("蜜いものザ・サンデー～紅天使使用", 1790, 1969, "/menu/dessert/sweet-potato-sundae/"),
    ("蜜いものブリュレパンケーキ（パンケーキ4枚）", 980, 1078, "/menu/dessert/sweet-potato-brulee-pancakes/"),
    ("おいもプリン", 300, 330, "/menu/dessert/sweet-potato-pudding/"),
]
COLLAB_ITEMS = [("麻婆牡蠣＆豆腐", 690, 759, None), ("辛味噌らぁ麺", 1450, 1595, None)]
NEWS = [("2026/10/14", "「蜜いものザ・サンデー」&初登場「蜜いものブリュレパンケーキ」全8品10月28日（水）販売開始", "リード"),
        ("2026/10/1", "デニーズ×飯田商店 監修の新境地！ 10月14日（水）スタート", "リード")]


def dennys_site(oimo=OIMO_ITEMS, collab=COLLAB_ITEMS, news=NEWS, fairs=None):
    s = FakeSite()
    s.set(DENNYS + "/robots.txt", NotFoundError("404"))
    s.set(D_MENU, S.dennys_menu(fairs) if fairs else S.dennys_menu())
    s.set(D_OIMO, S.dennys_fair("蜜いもデザート", oimo))
    s.set(D_COLLAB, S.dennys_fair("飯田商店監修「味噌らぁ麺」", collab))
    s.set(D_NEWS, S.dennys_news(news))
    return s


def jonathan_site(fair_alt=S.JONATHAN_FAIR_ALT, dessert_alt=None, slugs=("collab", "fair", "dessert", "drink_bar")):
    s = FakeSite()
    s.set(SKY + "/robots.txt", "User-agent: *\nAllow: /\nDisallow: /company/\n")
    s.set(J_TOP, S.jonathan_top(slugs))
    s.set(J_FAIR, S.jonathan_page("秋のよくばりマルシェ", [fair_alt]))
    dessert_alt = dessert_alt or S.alt(("季節のジョナパフェ（早生みかん）", 999, 1099))
    s.set(J_DESSERT, S.jonathan_page("しあわせ早生みかん", [dessert_alt]))
    return s


def bigboy_site(items=S.BIGBOY_ITEMS, article=S.bigboy_news_article):
    s = FakeSite()
    s.set(BIGBOY + "/robots.txt", NotFoundError("404"))
    s.set(B_MENU, S.bigboy_grand_menu(items))
    s.set(B_FAIR, S.bigboy_fair_list())
    s.set(B_NEWS6555, article() if callable(article) else article)
    return s


def ids(chain):
    return sorted(p["product_id"] for p in crawl.load_chain_products(chain))


JF_LIST = JOYFULL + "/menu?category=19"
JF_NEWS = JOYFULL + "/news?category=menu"

OIMO_ITEMS = [
    ("蜜いものザ・サンデー～紅天使使用", 1790, 1969, "/menu/dessert/sweet-potato-sundae/"),
    ("蜜いものブリュレパンケーキ（パンケーキ4枚）", 980, 1078, "/menu/dessert/sweet-potato-brulee-pancakes/"),
    ("おいもプリン", 300, 330, "/menu/dessert/sweet-potato-pudding/"),
]
COLLAB_ITEMS = [("麻婆牡蠣＆豆腐", 690, 759, None), ("辛味噌らぁ麺", 1450, 1595, None)]
NEWS = [("2026/10/14", "「蜜いものザ・サンデー」&初登場「蜜いものブリュレパンケーキ」全8品10月28日（水）販売開始", "リード"),
        ("2026/10/1", "デニーズ×飯田商店 監修の新境地！ 10月14日（水）スタート", "リード")]


def dennys_site(oimo=OIMO_ITEMS, collab=COLLAB_ITEMS, news=NEWS, fairs=None, regulars=None, slides=()):
    s = FakeSite()
    s.set(DENNYS + "/robots.txt", NotFoundError("404"))
    s.set(D_TOP, S.dennys_top(slides))  # トップのスライド(2026-12-15から読む)。既定は空
    s.set(D_MENU, S.dennys_menu(fairs) if fairs else S.dennys_menu())
    s.set(D_OIMO, S.dennys_fair("蜜いもデザート", oimo))
    s.set(D_COLLAB, S.dennys_fair("飯田商店監修「味噌らぁ麺」", collab))
    s.set(D_NEWS, S.dennys_news(news))
    for path, name in crawl.parsers.DENNYS_REGULAR_PAGES:
        title, items = (regulars or {}).get(path, (name, []))
        s.set(DENNYS + path, S.dennys_grand(title, items))
    return s


JOYFULL_ITEMS = [
    (602, "【2026年12月1日（火）15時より販売】テストハンバーグコンボ", 1299, 1428),
    (527, "「幻のコショウのチキン竜田」", 939, 1032),
    (502, "「黒ごまアイスのパフェ」", 769, 845),
]
JOYFULL_FAIRS = {602: "「ジョイフル×テスト」コラボメニュー", 527: "世界の山ちゃんフェア", 502: "世界の山ちゃんフェア"}
JOYFULL_NEWS = [(99, "2026.10.02", "【ジョイフル】「世界の山ちゃんフェア」2026年10月13日（火）15時より販売開始!!")]


def joyfull_site(items=JOYFULL_ITEMS, fairs=None, news=JOYFULL_NEWS, regular=None):
    fairs = JOYFULL_FAIRS if fairs is None else fairs
    s = FakeSite()
    s.set(JOYFULL + "/robots.txt", "User-agent: *\nDisallow:\n")
    s.set(JF_LIST, S.joyfull_list(items))
    for pid, name, ex, inc in items:
        if pid in fairs:
            s.set(JOYFULL + f"/menu/{pid}", S.joyfull_detail(fairs[pid], name))
    s.set(JF_NEWS, S.joyfull_news(news))
    # 定番カテゴリ: regular は {category数値: [(数値ID, 名前, 税抜, 税込)]}。渡されなければ全カテゴリ空。
    regular = regular or {}
    for cid, cname in crawl.parsers.JOYFULL_REGULAR_CATEGORIES:
        s.set(JOYFULL + f"/menu?category={cid}",
              S.joyfull_list(regular.get(cid, ()), title=cname))
    return s


def jonathan_site(fair_alt=S.JONATHAN_FAIR_ALT, dessert_alt=None, slugs=("collab", "fair", "dessert", "drink_bar")):
    s = FakeSite()
    s.set(SKY + "/robots.txt", "User-agent: *\nAllow: /\nDisallow: /company/\n")
    s.set(J_TOP, S.jonathan_top(slugs))
    s.set(J_FAIR, S.jonathan_page("秋のよくばりマルシェ", [fair_alt]))
    dessert_alt = dessert_alt or S.alt(("季節のジョナパフェ（早生みかん）", 999, 1099))
    s.set(J_DESSERT, S.jonathan_page("しあわせ早生みかん", [dessert_alt]))
    return s


def ids(chain):
    return sorted(p["product_id"] for p in crawl.load_chain_products(chain))


class TestConfig(unittest.TestCase):
    def test_user_agent_is_plain_and_honest(self):
        self.assertEqual(crawl.UA, "FamiresPochi/1.0 (+https://famires.netaful.jp/)")
        self.assertNotIn("Mozilla", crawl.UA)

    def test_limits_and_thresholds_from_the_brief(self):
        cfg = crawl.CONFIG
        self.assertEqual(sorted(c["slug"] for c in cfg["chains"]), ["bigboy", "cocos", "dennys", "jollypasta", "jonathan", "joyfull", "steakdon"])
        self.assertEqual(cfg["max_requests_per_run"], {"dennys": 25, "jonathan": 5, "cocos": 20, "bigboy": 20, "joyfull": 35, "steakdon": 15, "jollypasta": 15})
        self.assertEqual(cfg["new_burst_min_by_chain"], {"dennys": 20, "jonathan": 15, "cocos": 20, "bigboy": 15, "joyfull": 20, "steakdon": 15, "jollypasta": 20})
        self.assertEqual(cfg["new_burst_ratio"], 0.6)
        for c in ("dennys", "jonathan", "cocos", "bigboy", "joyfull", "steakdon", "jollypasta"):
            self.assertGreaterEqual(cfg["request_interval_seconds"][c], 3)

    def test_site_identity_and_ads(self):
        cfg = crawl.CONFIG
        self.assertEqual(cfg["site_title"], "ファミレスポチ")
        self.assertEqual(cfg["site_url"], "https://famires.netaful.jp/")
        self.assertEqual(cfg["adsense_client_id"], "ca-pub-2195959398357532")
        self.assertEqual(cfg["adsense_ad_slot"], "1215675017")
        self.assertEqual(cfg["ga_measurement_id"], "G-D8F2T2XB5W")
        self.assertNotIn("famires", [s["url"] for s in cfg["related_sites"]])
        self.assertIn("https://cafe.netaful.jp/", [s["url"] for s in cfg["related_sites"]])

    def test_throttle_never_below_one_second(self):
        with mock.patch.dict(crawl.INTERVALS, {"dennys": 0}):
            t = crawl.Throttle()
            with mock.patch.object(crawl.time, "sleep") as sl, mock.patch.object(crawl.time, "monotonic", side_effect=[0.0, 0.0, 0.2, 0.2]):
                t.wait("dennys")
                t.wait("dennys")
            self.assertGreaterEqual(sl.call_args.args[0], 0.8 - 1e-9)

    def test_getter_enforces_request_cap(self):
        g = crawl.Getter()
        g.throttle.wait = lambda chain: None
        with mock.patch.dict(crawl.MAX_REQUESTS, {"jonathan": 2}), mock.patch.object(crawl, "fetch", return_value="x"):
            g("jonathan", "https://a/1")
            g("jonathan", "https://a/2")
            with self.assertRaises(RuntimeError):
                g("jonathan", "https://a/3")


class TestDennysCrawl(unittest.TestCase):
    def test_first_run_records_all_fair_items_with_facts_only(self):
        with TempData():
            site = dennys_site()
            _, st = run_chain(crawl.crawl_dennys, site, "2026-11-23")
            self.assertTrue(st["dennys"]["list_ok"])
            self.assertEqual(len(ids("dennys")), 5)
            p = helpers.prod("dennys", "dessert-sweet-potato-sundae")
            self.assertEqual((p["name"], p["price"], p["price_excl_tax"]), ("蜜いものザ・サンデー～紅天使使用", 1969, 1790))
            self.assertEqual(p["fair"], "蜜いもデザート")
            self.assertEqual(p["official_url"], DENNYS + "/menu/dessert/sweet-potato-sundae/")
            self.assertEqual(p["price_history"], [{"date": "2026-11-23", "price": 1969}])
            c = [x for x in crawl.load_chain_products("dennys") if x["name"] == "辛味噌らぁ麺"][0]
            self.assertEqual(c["official_url"], D_COLLAB)  # リンクの無い商品はフェアページが出典
            self.assertIn("一部の店舗", c["stores_note"])

    def test_no_description_or_image_keys_are_saved(self):
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_site(), "2026-11-23")
            for p in crawl.load_chain_products("dennys"):
                blob = json.dumps(p, ensure_ascii=False)
                for k in ("image", "photo", "description", "lead", "nutrition", "allergen"):
                    self.assertNotIn(k, blob)

    def test_request_count_is_small_and_follows_menu_links_each_time(self):
        with TempData():
            site = dennys_site()
            run_chain(crawl.crawl_dennys, site, "2026-11-23")
            self.assertEqual(site.count("dennys.jp"), len(site.calls))
            self.assertLessEqual(len(site.calls), 19)  # robots + menu + fair 2 + トップ 1 + 定番 13 + news 1
            self.assertLessEqual(len(site.calls), crawl.CONFIG["max_requests_per_run"]["dennys"])
            # ページ名が変わっても /menu/ から辿り直す
            s2 = dennys_site(fairs=[("/menu/winter2027/", "冬のフェア")])
            s2.set(DENNYS + "/menu/winter2027/", S.dennys_fair("冬のフェア", [("冬の新作", 500, 550, None)]))
            run_chain(crawl.crawl_dennys, s2, "2026-11-24")
            self.assertIn(DENNYS + "/menu/winter2027/", s2.calls)
            self.assertNotIn(D_OIMO, s2.calls)

    def test_launch_date_from_news_by_product_name_and_fair_name(self):
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_site(), "2026-11-23")
            sundae = helpers.prod("dennys", "dessert-sweet-potato-sundae")
            self.assertEqual(sundae["launch_date"], "2026-10-28")
            self.assertEqual(sundae["launch_date_source"], "official_news")
            self.assertEqual(sundae["news_url"], DENNYS + "/news/")
            # 名前では照合できず、フェア名(蜜いもデザート)でも見出しに無い→開始日は記録開始日(launch_date なし)
            pudding = helpers.prod("dennys", "dessert-sweet-potato-pudding")
            self.assertIsNone(pudding["launch_date"])

    def test_launch_date_by_fair_name(self):
        with TempData():
            news = [("2026/10/14", "蜜いもデザート全8品 10月28日（水）販売開始", "")]
            run_chain(crawl.crawl_dennys, dennys_site(news=news), "2026-11-23")
            p = helpers.prod("dennys", "dessert-sweet-potato-pudding")
            self.assertEqual((p["launch_date"], p["launch_date_source"]), ("2026-10-28", "official_news_fair"))

    def test_planned_end_from_news_range(self):
        # デニーズ: リードに「開始日～終了日」の範囲があり、開始が発売日と一致すれば終了予定を取り込む
        with TempData():
            news = [("2026/10/14", "「蜜いものザ・サンデー」全8品10月28日（水）販売開始",
                     "10月28日（水）～12月20日（日）期間限定で販売します"),
                    ("2026/10/1", "デニーズ×飯田商店 監修の新境地！ 10月14日（水）スタート", "リード")]
            run_chain(crawl.crawl_dennys, dennys_site(news=news), "2026-11-23")
            p = helpers.prod("dennys", "dessert-sweet-potato-sundae")
            self.assertEqual(p["launch_date"], "2026-10-28")
            self.assertEqual(p["planned_end_text"], "2026年12月20日まで")
            # 範囲の無い記事で始まった商品には付かない
            c = [x for x in crawl.load_chain_products("dennys") if x["name"] == "辛味噌らぁ麺"][0]
            self.assertIsNone(c["planned_end_text"])

    def test_planned_end_not_taken_when_range_start_differs(self):
        # 範囲の開始が発売日と違うものは別の告知の期間なので、取り込まない
        with TempData():
            news = [("2026/10/14", "「蜜いものザ・サンデー」全8品10月28日（水）販売開始",
                     "キャンペーンは11月1日（日）～11月30日（月）期間限定"),
                    ("2026/10/1", "デニーズ×飯田商店 監修の新境地！ 10月14日（水）スタート", "リード")]
            run_chain(crawl.crawl_dennys, dennys_site(news=news), "2026-11-23")
            p = helpers.prod("dennys", "dessert-sweet-potato-sundae")
            self.assertEqual(p["launch_date"], "2026-10-28")
            self.assertIsNone(p["planned_end_text"])

    def test_unmatched_news_leaves_recording_start(self):
        with TempData():
            news = [("2026/10/14", "全く別の発表 10月28日（水）販売開始", "")]
            run_chain(crawl.crawl_dennys, dennys_site(news=news), "2026-11-23")
            self.assertTrue(all(p["launch_date"] is None for p in crawl.load_chain_products("dennys")))

    def test_news_failure_does_not_stop_recording(self):
        with TempData():
            site = dennys_site()
            site.set(D_NEWS, RuntimeError("timeout"))
            _, st = run_chain(crawl.crawl_dennys, site, "2026-11-23")
            self.assertEqual(len(ids("dennys")), 5)
            self.assertTrue(st["dennys"]["list_ok"])

    def test_ended_after_two_misses_on_different_days(self):
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_site(), "2026-11-23")
            fewer = dennys_site(oimo=OIMO_ITEMS[:2])
            run_chain(crawl.crawl_dennys, fewer, "2026-11-24")
            run_chain(crawl.crawl_dennys, fewer, "2026-11-24")  # 同じ日は1回
            p = helpers.prod("dennys", "dessert-sweet-potato-pudding")
            self.assertEqual((p["status"], p["missed_runs"]), ("on_sale", 1))
            run_chain(crawl.crawl_dennys, fewer, "2026-11-25")
            p = helpers.prod("dennys", "dessert-sweet-potato-pudding")
            self.assertEqual((p["status"], p["ended_observed_at"]), ("ended", "2026-11-25"))
            self.assertEqual(helpers.prod("dennys", "dessert-sweet-potato-sundae")["status"], "on_sale")

    def test_relaunch_and_price_change(self):
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_site(), "2026-11-23")
            run_chain(crawl.crawl_dennys, dennys_site(oimo=OIMO_ITEMS[:2]), "2026-11-24")
            run_chain(crawl.crawl_dennys, dennys_site(oimo=OIMO_ITEMS[:2]), "2026-11-25")
            changed = [("おいもプリン", 320, 352, "/menu/dessert/sweet-potato-pudding/")]
            run_chain(crawl.crawl_dennys, dennys_site(oimo=OIMO_ITEMS[:2] + changed), "2026-12-01")
            p = helpers.prod("dennys", "dessert-sweet-potato-pudding")
            self.assertEqual(p["status"], "on_sale")
            self.assertEqual(p["relaunches"][0]["reappeared_at"], "2026-12-01")
            self.assertEqual(p["price"], 352)
            self.assertTrue(p["price_history"][-1]["relaunch"])

    def test_fair_page_without_price_is_incomplete_and_nothing_ends(self):
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_site(), "2026-11-23")
            broken = dennys_site()
            broken.set(D_OIMO, '<h1 class="label">蜜いもデザート</h1><img alt="画像だけになった 1,969円">')
            for d in ("2026-11-24", "2026-11-25", "2026-11-26"):
                _, st = run_chain(crawl.crawl_dennys, broken, d)
                self.assertFalse(st["dennys"]["list_ok"])
            self.assertTrue(all(p["status"] == "on_sale" for p in crawl.load_chain_products("dennys")))
            # 取れた分(別のフェア)の記録は続く
            self.assertEqual(helpers.prod("dennys", "dessert-sweet-potato-sundae")["last_seen_at"], "2026-11-23")

    def test_one_fair_page_failing_is_incomplete(self):
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_site(), "2026-11-23")
            site = dennys_site()
            site.set(D_COLLAB, NotFoundError("404"))
            _, st = run_chain(crawl.crawl_dennys, site, "2026-11-24")
            self.assertFalse(st["dennys"]["list_ok"])

    def test_menu_structure_change_or_zero_fairs_is_list_failed(self):
        with TempData():
            for menu in ("<html>変わった</html>", S.dennys_menu([])):
                site = dennys_site()
                site.set(D_MENU, menu)
                p, st = run_chain(crawl.crawl_dennys, site, "2026-11-23")
                self.assertFalse(st["dennys"]["list_ok"])
                self.assertEqual(ids("dennys"), [])

    def test_blocked_stops_without_workaround(self):
        with TempData():
            site = dennys_site()
            site.set(D_OIMO, BlockedError("HTTP 403"))
            _, st = run_chain(crawl.crawl_dennys, site, "2026-11-23")
            self.assertTrue(st["dennys"]["blocked"])
            self.assertFalse(st["dennys"]["list_ok"])

    def test_robots_disallow_skips(self):
        with TempData():
            site = dennys_site()
            site.set(DENNYS + "/robots.txt", "User-agent: *\nDisallow: /menu/\n")
            run_chain(crawl.crawl_dennys, site, "2026-11-23")
            self.assertEqual(ids("dennys"), [])
            self.assertNotIn(D_MENU, site.calls)

    def test_burst_guard_holds_a_restructure_but_allows_a_real_fair(self):
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_site(), "2026-11-23")  # baseline: 5件
            # 本物の新フェア: 新規3件(一覧8件の閾値5以下)は記録される(本番サイズの確認は test_guards.py)
            ten = [(f"新作{i}", 500 + i, 550 + i, f"/menu/new/item{i}/") for i in range(3)]
            _, st = run_chain(crawl.crawl_dennys, dennys_site(oimo=OIMO_ITEMS + ten), "2026-11-24")
            self.assertEqual(st["dennys"]["new_products"], 3)
            # 全件のIDが変わる構造変更(新規25件 > 閾値)は保留
            many = [(f"別{i}", 500, 550, f"/menu/chg/x{i}/") for i in range(25)]
            pend, st = run_chain(crawl.crawl_dennys, dennys_site(oimo=many, collab=[]), "2026-11-25")
            self.assertEqual(st["dennys"]["new_products"], 0)
            self.assertFalse(st["dennys"]["list_ok"])
            self.assertEqual(pend["dennys"]["_suspected_restructure"]["threshold"], 17)
            self.assertEqual(len(ids("dennys")), 8)
            self.assertTrue(all(p["status"] == "on_sale" and p["missed_runs"] == 0 for p in crawl.load_chain_products("dennys")))

    def test_regular_items_recorded_as_regular(self):
        with TempData():
            regulars = {"/menu/hamburg/": ("ハンバーグ", [
                            ("おろしハンバーグ", 900, 990, "oroshi-hamburg/"),
                            ("ガーリックハンバーグ", 950, 1045, None)]),
                        "/menu/side/": ("サイドメニュー", [
                            ("おろしハンバーグ", 900, 990, None)])}  # 同名でも別IDなら別に記録する
            run_chain(crawl.crawl_dennys, dennys_site(regulars=regulars), "2026-11-23")
            regs = [p for p in crawl.load_chain_products("dennys") if p["limited_kind"] == "定番"]
            self.assertEqual(len(regs), 3)
            p = helpers.prod("dennys", "hamburg-oroshi-hamburg")
            self.assertEqual((p["name"], p["price"], p["fair"]), ("おろしハンバーグ", 990, "ハンバーグ"))
            self.assertIsNone(p["launch_date"])
            self.assertEqual(p["source_list"], ["www.dennys.jp/menu/hamburg/"])
            self.assertEqual(p["official_url"], DENNYS + "/menu/hamburg/oroshi-hamburg/")

    def test_regular_new_items_are_capped_per_run(self):
        with TempData():
            items = [(f"定番{i}", 500, 550, f"item{i}/") for i in range(25)]
            site = dennys_site(regulars={"/menu/hamburg/": ("ハンバーグ", items)})
            run_chain(crawl.crawl_dennys, site, "2026-11-23")
            regs = [p for p in crawl.load_chain_products("dennys") if p["limited_kind"] == "定番"]
            self.assertEqual(len(regs), 15)  # 上限20-新規フェア5件
            run_chain(crawl.crawl_dennys, site, "2026-11-24")
            regs = [p for p in crawl.load_chain_products("dennys") if p["limited_kind"] == "定番"]
            self.assertEqual(len(regs), 25)

    def test_recorded_fair_product_is_not_touched_by_regular_pages(self):
        # フェアページが取れない回に、同じIDの商品が定番ページにあっても、
        # 記録済みのフェア商品のフェア名は書き換わらない
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_site(), "2026-11-23")
            day2 = dennys_site(regulars={"/menu/dessert/": ("デザート", [
                ("蜜いものザ・サンデー～紅天使使用", 1790, 1969, "sweet-potato-sundae/")])})
            day2.set(D_OIMO, RuntimeError("timeout"))
            run_chain(crawl.crawl_dennys, day2, "2026-11-24")
            p = helpers.prod("dennys", "dessert-sweet-potato-sundae")
            self.assertEqual(p["fair"], "蜜いもデザート")
            self.assertEqual(p["limited_kind"], "フェア")

    def test_ended_fair_item_on_grand_page_is_rerecorded_as_regular(self):
        # フェアが終了したあともグランドページに残っている商品は、定番として記録し直す
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_site(), "2026-11-23")
            dessert = {"/menu/dessert/": ("デザート", [
                ("蜜いものザ・サンデー～紅天使使用", 1790, 1969, "sweet-potato-sundae/")])}
            only_collab = [("/menu/collaboration17/", "飯田商店監修「味噌らぁ麺」")]
            run_chain(crawl.crawl_dennys, dennys_site(fairs=only_collab, regulars=dessert), "2026-11-24")
            run_chain(crawl.crawl_dennys, dennys_site(fairs=only_collab, regulars=dessert), "2026-11-25")
            p = helpers.prod("dennys", "dessert-sweet-potato-sundae")
            self.assertEqual(p["status"], "ended")
            run_chain(crawl.crawl_dennys, dennys_site(fairs=only_collab, regulars=dessert), "2026-11-26")
            p = helpers.prod("dennys", "dessert-sweet-potato-sundae")
            self.assertEqual(p["limited_kind"], "定番")
            self.assertEqual(p["status"], "on_sale")
            self.assertEqual(p["fair"], "デザート")

    def test_regular_page_failure_stops_end_judgment(self):
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_site(), "2026-11-23")
            broken = dennys_site(oimo=OIMO_ITEMS[:1])
            broken.set(DENNYS + "/menu/hamburg/", RuntimeError("timeout"))
            _, st = run_chain(crawl.crawl_dennys, broken, "2026-11-24")
            self.assertFalse(st["dennys"]["list_ok"])
            self.assertTrue(all(p["status"] == "on_sale" for p in crawl.load_chain_products("dennys")))

    def test_burst_threshold_values(self):
        self.assertEqual(crawl.burst_threshold("dennys", 140), 84)  # 本番サイズ(一覧×0.6)
        self.assertEqual(crawl.burst_threshold("dennys", 10), 7)  # 下限20が一覧を超えるときは一覧の7割
        self.assertEqual(crawl.burst_threshold("jonathan", 14), 9)  # 本番(下限15>一覧14で、以前は止まらなかった)
        self.assertEqual(crawl.burst_threshold("jonathan", 50), 30)  # 一覧×0.6 のほうが大きいとき
        self.assertEqual(crawl.burst_threshold("jonathan", 3), 3)  # 最低3件
        self.assertEqual(crawl.burst_threshold("cocos", 10), 7)


FUYU_NEWS = NEWS + [("2026/11/26", "お得な「冬デニセット」2026年12月9日(水)～2027年1月12日(火)の期間限定販売", "リード")]
FUYU_SLIDE = [("/menu/fuyudeni/", "冬デニセット"), ("/menu/oimo/", "蜜いもデザート"), ("/menu/christmas/", "クリスマススイーツ")]


def dennys_slide_site(slides=FUYU_SLIDE, **kw):
    s = dennys_site(news=kw.pop("news", FUYU_NEWS), slides=slides, **kw)
    s.set(D_FUYU, S.dennys_set_page("冬デニセット"))
    s.set(DENNYS + "/menu/christmas/", S.dennys_title_price_page(
        "Denny'sのクリスマススイーツ", [("クレームダンジュ～白い雪の口溶け", 800, 880)]))
    return s


class TestDennysSlide(unittest.TestCase):
    """トップのメインスライドから辿るページ(2026-12-15から。冬デニセットが FAIR 欄に無かったため)。"""

    def test_set_page_from_slide_is_recorded_with_launch_and_planned_end(self):
        with TempData():
            site = dennys_slide_site()
            _, st = run_chain(crawl.crawl_dennys, site, "2026-12-16")
            self.assertTrue(st["dennys"]["list_ok"])
            fuyu = [p for p in crawl.load_chain_products("dennys") if p["name"] == "冬デニセット"]
            self.assertEqual(len(fuyu), 1)
            p = fuyu[0]
            self.assertEqual((p["fair"], p["limited_kind"], p["price"], p["price_excl_tax"]),
                             ("冬デニセット", "フェア", 2178, 1980))
            self.assertEqual(p["official_url"], D_FUYU)
            self.assertEqual(p["source_list"], ["www.dennys.jp/menu/fuyudeni/"])
            # 公式ニュースの見出しの範囲から、開始日と終了予定
            self.assertEqual((p["launch_date"], p["planned_end_text"]), ("2026-12-09", "2027年1月12日まで"))
            # FAIR 欄にもあるページ(oimo)は2回取らない。読めない形式のページ(christmas)は飛ばす(記録なし・不完全にしない)
            self.assertEqual(site.calls.count(D_OIMO), 1)
            self.assertNotIn("クレームダンジュ", str(crawl.load_chain_products("dennys")))
            self.assertLessEqual(len(site.calls), crawl.CONFIG["max_requests_per_run"]["dennys"])

    def test_slide_page_failure_with_recorded_items_stops_end_judgment(self):
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_slide_site(), "2026-12-16")
            broken = dennys_slide_site()
            broken.set(D_FUYU, RuntimeError("timeout"))
            for d in ("2026-12-17", "2026-12-18"):
                _, st = run_chain(crawl.crawl_dennys, broken, d)
                self.assertFalse(st["dennys"]["list_ok"])
            p = [x for x in crawl.load_chain_products("dennys") if x["name"] == "冬デニセット"][0]
            self.assertEqual((p["status"], p["missed_runs"]), ("on_sale", 0))
            # 0件の形に変わった回も同じ
            changed = dennys_slide_site()
            changed.set(D_FUYU, S.dennys_set_page("冬デニセット", price_alts=()))
            _, st = run_chain(crawl.crawl_dennys, changed, "2026-12-19")
            self.assertFalse(st["dennys"]["list_ok"])

    def test_top_page_failure_with_slide_items_stops_end_judgment(self):
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_slide_site(), "2026-12-16")
            broken = dennys_slide_site()
            broken.set(D_TOP, RuntimeError("timeout"))
            _, st = run_chain(crawl.crawl_dennys, broken, "2026-12-17")
            self.assertFalse(st["dennys"]["list_ok"])
            self.assertNotIn(D_FUYU, broken.calls)

    def test_top_page_failure_without_slide_items_does_not_matter(self):
        with TempData():
            site = dennys_site()
            site.set(D_TOP, RuntimeError("timeout"))
            _, st = run_chain(crawl.crawl_dennys, site, "2026-11-23")
            self.assertTrue(st["dennys"]["list_ok"])

    def test_item_ends_when_its_page_leaves_the_slide(self):
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_slide_site(), "2026-12-16")
            gone = dennys_slide_site(slides=[("/menu/christmas/", "クリスマススイーツ")])
            for d in ("2026-12-17", "2026-12-18"):
                _, st = run_chain(crawl.crawl_dennys, gone, d)
                self.assertTrue(st["dennys"]["list_ok"])
            p = [x for x in crawl.load_chain_products("dennys") if x["name"] == "冬デニセット"][0]
            self.assertEqual((p["status"], p["ended_observed_at"]), ("ended", "2026-12-18"))

    def test_set_page_moved_into_fair_list_keeps_the_same_record(self):
        # 2026-12-17: 冬デニセットがスライドから /menu/ の FAIR 欄に移った。FAIR 欄でもセット1品の形式で読み、同じIDで続ける
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_slide_site(), "2026-12-16")
            before = [p for p in crawl.load_chain_products("dennys") if p["name"] == "冬デニセット"]
            moved = dennys_slide_site(slides=(), fairs=[("/menu/collaboration17/", "飯田商店監修「味噌らぁ麺」"),
                                                       ("/menu/oimo/", "蜜いもデザート"), ("/menu/fuyudeni/", "冬デニセット")])
            _, st = run_chain(crawl.crawl_dennys, moved, "2026-12-17")
            self.assertTrue(st["dennys"]["list_ok"])
            after = [p for p in crawl.load_chain_products("dennys") if p["name"] == "冬デニセット"]
            self.assertEqual(len(after), 1)
            self.assertEqual(after[0]["product_id"], before[0]["product_id"])
            self.assertEqual((after[0]["status"], after[0]["last_seen_at"], after[0]["fair"]),
                             ("on_sale", "2026-12-17", "冬デニセット"))

    def test_unread_format_page_in_fair_list_without_records_is_skipped(self):
        # 2026-12-17: まだ読まない形式(p.title + p.price)のページが FAIR 欄に載った(当時はロッシーニ。ロッシーニは
        # 同日のオーナー決定で読むようになったので、ここでは同じ形式で対象外のクリスマスのページで確かめる)。
        # 記録済みの商品が無いページなので飛ばすだけにし、一覧を不完全にしない(終了判定は続く)
        xmas = DENNYS + "/menu/christmas/"
        fairs = [("/menu/christmas/", "クリスマススイーツ"),
                 ("/menu/collaboration17/", "飯田商店監修「味噌らぁ麺」"), ("/menu/oimo/", "蜜いもデザート")]
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_site(), "2026-12-16")
            site = dennys_site(fairs=fairs, oimo=OIMO_ITEMS[1:])  # oimo の1品が消えた
            site.set(xmas, S.dennys_title_price_page(
                "Denny'sのクリスマススイーツ", [("クレームダンジュ～白い雪の口溶け", 800, 880)]))
            _, st = run_chain(crawl.crawl_dennys, site, "2026-12-17")
            self.assertTrue(st["dennys"]["list_ok"])
            self.assertIn(xmas, site.calls)
            self.assertNotIn("クレームダンジュ", str(crawl.load_chain_products("dennys")))
            gone = helpers.prod("dennys", "dessert-" + OIMO_ITEMS[0][3].strip("/").split("/")[-1])
            self.assertEqual(gone["missed_runs"], 1)  # 終了判定(見失いの数え)は止まらない

    def test_slide_pages_leave_room_for_regular_pages_and_news(self):
        # スライドのページが多くても、定番13ページとニュースの分は上限から先に取っておく
        with TempData():
            many = [(f"/menu/s{i}/", f"s{i}") for i in range(10)]
            site = dennys_site(slides=many)
            with mock.patch.dict(crawl.MAX_REQUESTS, {"dennys": 21}):
                _, st = run_chain(crawl.crawl_dennys, site, "2026-11-23")
            # robots + menu + fair 2 = 4、定番13 + news 1 = 14 を取っておくと残り3 → トップ 1 + スライド 2 = 21(上限ちょうど)
            self.assertEqual(sum(1 for u in site.calls if re.search(r"/menu/s\d+/$", u)), 2)
            self.assertEqual(len(site.calls), 21)
            self.assertIn(D_NEWS, site.calls)
            self.assertTrue(st["dennys"]["list_ok"])


D_ROSSINI = DENNYS + "/menu/seasonal-menu/"
ROSSINI_FAIRS = [("/menu/seasonal-menu/", S.ROSSINI_TITLE),
                 ("/menu/collaboration17/", "飯田商店監修「味噌らぁ麺」"), ("/menu/oimo/", "蜜いもデザート")]
ROSSINI_NEWS = NEWS + [(
    "2026/12/2",
    "デニーズ、多くのお客様に愛され続ける冬の風物詩「牛フィレ肉とグラフォアのロッシーニ風」数量限定販売"
    "〜アメリカンビーフが当たるキャンペーンも同時開催〜12月16日",
    "株式会社デニーズジャパンが運営する「デニーズ」は、2026年12月16日(水）から2027年1月12日（火）までの期間限定で、"
    "「牛フィレ肉とグラフォアのロッシーニ風」を冬の特別メニューとして販売します。")]
WINE_REGULAR = {"/menu/alcohol/": ("アルコール", [("ハウスワイン 赤・白", 400, 440, None)])}
WINE_ID = "alcohol-" + crawl.parsers.stable_id("alcohol", "ハウスワイン 赤・白").split("-", 1)[1]


def rossini_site(fairs=ROSSINI_FAIRS, rossini_items=S.ROSSINI_ITEMS, **kw):
    s = dennys_site(fairs=fairs, news=kw.pop("news", ROSSINI_NEWS), regulars=kw.pop("regulars", WINE_REGULAR), **kw)
    s.set(D_ROSSINI, S.dennys_rossini_page(rossini_items))
    return s


class TestDennysRossini(unittest.TestCase):
    """ロッシーニのページ(/menu/seasonal-menu/。2026-12-17 のオーナー決定で読む)。"""

    def rossini(self):
        return sorted((p for p in crawl.load_chain_products("dennys")
                       if "www.dennys.jp/menu/seasonal-menu/" in (p.get("source_list") or [])),
                      key=lambda p: -p["price"])

    def test_four_items_recorded_and_house_wine_stays_regular(self):
        with TempData():
            # 前日までにハウスワインが定番(アルコール)として記録済み
            run_chain(crawl.crawl_dennys, dennys_site(regulars=WINE_REGULAR), "2026-12-16")
            self.assertEqual(helpers.prod("dennys", WINE_ID)["limited_kind"], "定番")
            site = rossini_site()
            _, st = run_chain(crawl.crawl_dennys, site, "2026-12-17")
            self.assertTrue(st["dennys"]["list_ok"])
            got = [(p["name"], p["price"], p["price_excl_tax"], p["fair"], p["limited_kind"], p["official_url"])
                   for p in self.rossini()]
            self.assertEqual(got, [
                ("牛フィレ肉とグラフォアのロッシーニ風＆前菜盛り合わせ", 3916, 3560, S.ROSSINI_TITLE, "フェア", D_ROSSINI),
                ("牛フィレ肉とグラフォアのロッシーニ風", 3080, 2800, S.ROSSINI_TITLE, "フェア", D_ROSSINI),
                ("前菜盛り合わせ", 1078, 980, S.ROSSINI_TITLE, "フェア", D_ROSSINI),
                ("ミニ石窯パン または ミニライス", 176, 160, S.ROSSINI_TITLE, "フェア", D_ROSSINI),
            ])
            # 開始日と終了予定(公式ニュースの「2026年12月16日(水）から2027年1月12日（火）まで」)
            for p in self.rossini():
                self.assertEqual((p["launch_date"], p["planned_end_text"]), ("2026-12-16", "2027年1月12日まで"), p["name"])
            srcs = {p["name"]: p["launch_date_source"] for p in self.rossini()}
            self.assertEqual(srcs["牛フィレ肉とグラフォアのロッシーニ風"], "official_news_body")
            self.assertEqual(srcs["前菜盛り合わせ"], "official_news_fair")
            # ハウスワインはフェアとして記録しない。定番は同じ1件のまま、この回も見えている
            wines = [p for p in crawl.load_chain_products("dennys") if "ハウスワイン" in p["name"]]
            self.assertEqual([p["product_id"] for p in wines], [WINE_ID])
            self.assertEqual((wines[0]["last_seen_at"], wines[0]["missed_runs"]), ("2026-12-17", 0))

    def test_house_wine_regular_never_ends_while_rossini_is_listed(self):
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_site(regulars=WINE_REGULAR), "2026-12-16")
            for d in ("2026-12-17", "2026-12-18", "2026-12-19", "2026-12-20"):
                _, st = run_chain(crawl.crawl_dennys, rossini_site(), d)
                self.assertTrue(st["dennys"]["list_ok"])
            w = helpers.prod("dennys", WINE_ID)
            self.assertEqual((w["status"], w["missed_runs"], w["last_seen_at"], w["limited_kind"]),
                             ("on_sale", 0, "2026-12-20", "定番"))
            self.assertEqual(len(self.rossini()), 4)

    def test_ended_regular_of_same_name_does_not_exclude(self):
        # 定番のハウスワインが終了済みなら除外しない(フェアのページにだけ載っている商品として記録する)
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_site(regulars=WINE_REGULAR), "2026-12-14")
            # 定番からワインが消えて終了(定番が0件の回は定番を守る仕組みがあるので、別の定番は残す)
            beer = {"/menu/alcohol/": ("アルコール", [("生ビール", 500, 550, None)])}
            for d in ("2026-12-15", "2026-12-16"):
                run_chain(crawl.crawl_dennys, dennys_site(regulars=beer), d)
            self.assertEqual(helpers.prod("dennys", WINE_ID)["status"], "ended")
            run_chain(crawl.crawl_dennys, rossini_site(regulars=beer), "2026-12-17")
            self.assertIn("ハウスワイン（赤・白）", [p["name"] for p in self.rossini()])

    def test_rossini_items_end_when_page_leaves_fair_list(self):
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_site(regulars=WINE_REGULAR), "2026-12-16")
            run_chain(crawl.crawl_dennys, rossini_site(), "2027-01-12")
            for d in ("2027-01-13", "2027-01-14"):
                _, st = run_chain(crawl.crawl_dennys, dennys_site(regulars=WINE_REGULAR), d)
                self.assertTrue(st["dennys"]["list_ok"])
            self.assertEqual({(p["status"], p["ended_observed_at"]) for p in self.rossini()}, {("ended", "2027-01-14")})
            self.assertEqual(helpers.prod("dennys", WINE_ID)["status"], "on_sale")

    def test_recorded_rossini_page_becoming_empty_stops_end_judgment(self):
        with TempData():
            run_chain(crawl.crawl_dennys, rossini_site(), "2026-12-17")
            for d in ("2026-12-18", "2026-12-19"):
                _, st = run_chain(crawl.crawl_dennys, rossini_site(rossini_items=[]), d)
                self.assertFalse(st["dennys"]["list_ok"])
            self.assertTrue(all(p["status"] == "on_sale" for p in self.rossini()))

    def test_rossini_page_on_slide_is_read_too(self):
        # FAIR 欄から外れてトップのスライドにだけ残っても、同じ形式で読み、同じIDで続ける
        with TempData():
            run_chain(crawl.crawl_dennys, dennys_site(regulars=WINE_REGULAR), "2026-12-16")
            run_chain(crawl.crawl_dennys, rossini_site(), "2026-12-17")
            before = {p["product_id"] for p in self.rossini()}
            self.assertEqual(len(before), 4)
            site = rossini_site(fairs=ROSSINI_FAIRS[1:], slides=[("/menu/seasonal-menu/", "ロッシーニ")])
            _, st = run_chain(crawl.crawl_dennys, site, "2026-12-18")
            self.assertTrue(st["dennys"]["list_ok"])
            self.assertEqual({p["product_id"] for p in self.rossini() if p["last_seen_at"] == "2026-12-18"}, before)

    def test_same_format_pages_other_than_rossini_are_still_skipped(self):
        with TempData():
            site = rossini_site(slides=[("/menu/christmas/", "クリスマススイーツ")])
            site.set(DENNYS + "/menu/christmas/", S.dennys_title_price_page(
                "Denny'sのクリスマススイーツ", [("クレームダンジュ～白い雪の口溶け", 800, 880)]))
            _, st = run_chain(crawl.crawl_dennys, site, "2026-12-17")
            self.assertTrue(st["dennys"]["list_ok"])
            self.assertNotIn("クレームダンジュ", str(crawl.load_chain_products("dennys")))
            self.assertLessEqual(len(site.calls), crawl.CONFIG["max_requests_per_run"]["dennys"])


class TestJonathanCrawl(unittest.TestCase):
    def test_first_run_from_alt(self):
        with TempData():
            site = jonathan_site()
            _, st = run_chain(crawl.crawl_jonathan, site, "2026-11-23")
            self.assertTrue(st["jonathan"]["list_ok"])
            names = sorted(p["name"] for p in crawl.load_chain_products("jonathan"))
            self.assertIn("炙り鮭はらすといくらの出汁茶漬け膳", names)
            self.assertIn("季節のジョナパフェ（早生みかん）", names)
            self.assertNotIn("ドリンクバーセット", names)  # config の jonathan_exclude_names
            # 同じ名前が fair と dessert の両方に載っても1件
            self.assertEqual(len(names), len(set(names)))
            p = [x for x in crawl.load_chain_products("jonathan") if x["name"] == "炙り鮭はらすといくらの出汁茶漬け膳"][0]
            self.assertEqual((p["price"], p["price_excl_tax"], p["fair"]), (1539, 1399, "秋のよくばりマルシェ"))
            self.assertEqual(p["official_url"], J_FAIR)
            self.assertIsNone(p["launch_date"])

    def test_requests_within_limit_and_skipped_pages_not_fetched(self):
        with TempData():
            site = jonathan_site()
            run_chain(crawl.crawl_jonathan, site, "2026-11-23")
            self.assertLessEqual(len(site.calls), crawl.CONFIG["max_requests_per_run"]["jonathan"])
            self.assertNotIn(SKY + "/jonathan/menu/collab/index.html", site.calls)
            self.assertNotIn(SKY + "/jonathan/menu/drink_bar/index.html", site.calls)
            self.assertFalse(any("corp.skylark" in u or "takeout.skylark" in u for u in site.calls))

    def test_menu_top_failure_is_incomplete_but_fair_page_is_recorded(self):
        with TempData():
            site = jonathan_site()
            site.set(J_TOP, NotFoundError("404"))
            _, st = run_chain(crawl.crawl_jonathan, site, "2026-11-23")
            self.assertFalse(st["jonathan"]["list_ok"])
            self.assertGreater(len(ids("jonathan")), 0)

    def test_too_many_pages_is_incomplete(self):
        with TempData():
            site = jonathan_site(slugs=("fair", "dessert", "a1", "a2"))
            _, st = run_chain(crawl.crawl_jonathan, site, "2026-11-23")
            self.assertFalse(st["jonathan"]["list_ok"])

    def test_fair_page_without_price_is_incomplete_and_nothing_ends(self):
        with TempData():
            run_chain(crawl.crawl_jonathan, jonathan_site(), "2026-11-23")
            broken = jonathan_site(fair_alt="価格が画像だけになった。かぼちゃサラダ")
            for d in ("2026-11-24", "2026-11-25", "2026-11-26"):
                _, st = run_chain(crawl.crawl_jonathan, broken, d)
                self.assertFalse(st["jonathan"]["list_ok"])
            self.assertTrue(all(p["status"] == "on_sale" for p in crawl.load_chain_products("jonathan")))

    def test_dessert_page_that_had_items_and_becomes_empty_is_incomplete(self):
        with TempData():
            run_chain(crawl.crawl_jonathan, jonathan_site(), "2026-11-23")
            _, st = run_chain(crawl.crawl_jonathan, jonathan_site(dessert_alt="価格なし"), "2026-11-24")
            self.assertFalse(st["jonathan"]["list_ok"])

    def test_ends_after_two_misses_and_price_history(self):
        with TempData():
            run_chain(crawl.crawl_jonathan, jonathan_site(), "2026-11-23")
            gone = jonathan_site(dessert_alt=S.alt(("季節のジョナパフェDX（早生みかん）", 1599, 1759)))
            run_chain(crawl.crawl_jonathan, gone, "2026-11-24")
            _, st = run_chain(crawl.crawl_jonathan, gone, "2026-11-25")
            self.assertEqual(st["jonathan"]["ended"], 1)
            ended = [p for p in crawl.load_chain_products("jonathan") if p["status"] == "ended"]
            self.assertEqual([p["name"] for p in ended], ["季節のジョナパフェ（早生みかん）"])
            self.assertEqual(ended[0]["ended_observed_at"], "2026-11-25")

    def test_blocked(self):
        with TempData():
            site = jonathan_site()
            site.set(J_FAIR, BlockedError("HTTP 429"))
            _, st = run_chain(crawl.crawl_jonathan, site, "2026-11-23")
            self.assertTrue(st["jonathan"]["blocked"])

    def test_burst_guard(self):
        with TempData():
            run_chain(crawl.crawl_jonathan, jonathan_site(), "2026-11-23")
            many = S.alt(*[(f"全く別の新作メニュー{i}", 500, 550) for i in range(20)])
            pend, st = run_chain(crawl.crawl_jonathan, jonathan_site(fair_alt=many), "2026-11-24")
            self.assertEqual(st["jonathan"]["new_products"], 0)
            self.assertIn("_suspected_restructure", pend["jonathan"])


J_REC3 = SKY + "/jonathan/menu/recommend3/index.html"
# 2026-12-15 に記録された壊れた名前(栄養表示の断片)を再現する alt。常設ページ WELL CHOICE
REC3_ALT = ("31.7g/麺1食当たり ※料理全体の数値ではありません 1日分の緑黄色野菜が摂れる \\野菜たっぷり/ 120g "
            "1日分の緑黄色野菜が摂れるドリア 899円（税込989円）。")


def jonathan_site_with_recommend3():
    s = jonathan_site(slugs=("fair", "dessert", "recommend3", "collab", "recommend2", "drink_bar"))
    s.set(J_REC3, S.jonathan_page("WELL CHOICE おいしく食べて、からだ想い", [REC3_ALT]))
    return s


class TestJonathanRecommend3(unittest.TestCase):
    """常設ページ recommend3(WELL CHOICE)は巡回しない。誤って記録済みの商品は次の成功回で終了にする(2026-12-21)。"""

    def seed_broken_record(self):
        # 修正前の状態(recommend3 を skip していない)で1回巡回して、壊れた記録を作る
        skip = [x for x in crawl.CONFIG["jonathan_skip_slugs"] if x != "recommend3"]
        with mock.patch.dict(crawl.CONFIG, {"jonathan_skip_slugs": skip}):
            run_chain(crawl.crawl_jonathan, jonathan_site_with_recommend3(), "2026-12-15")
        broken = [p for p in crawl.load_chain_products("jonathan") if p["official_url"] == J_REC3]
        self.assertEqual(len(broken), 1)
        self.assertTrue(broken[0]["name"].startswith("31.7g/麺1食当たり"))
        self.assertEqual(broken[0]["status"], "on_sale")
        return broken[0]["product_id"]

    def test_recommend3_is_in_skip_list_and_not_fetched(self):
        self.assertIn("recommend3", crawl.CONFIG["jonathan_skip_slugs"])
        with TempData():
            site = jonathan_site_with_recommend3()
            _, st = run_chain(crawl.crawl_jonathan, site, "2026-12-22")
            self.assertTrue(st["jonathan"]["list_ok"])
            self.assertNotIn(J_REC3, site.calls)
            self.assertLessEqual(len(site.calls), crawl.CONFIG["max_requests_per_run"]["jonathan"])
            self.assertFalse(any("corp.skylark" in u or "takeout.skylark" in u for u in site.calls))
            self.assertFalse(any(p["official_url"] == J_REC3 for p in crawl.load_chain_products("jonathan")))

    def test_broken_record_ends_on_next_successful_run(self):
        with TempData():
            pid = self.seed_broken_record()
            _, st = run_chain(crawl.crawl_jonathan, jonathan_site_with_recommend3(), "2026-12-22")
            self.assertTrue(st["jonathan"]["list_ok"])
            p = helpers.prod("jonathan", pid)
            self.assertEqual((p["status"], p["ended_observed_at"]), ("ended", "2026-12-22"))
            self.assertEqual(st["jonathan"]["ended"], 1)
            # 他のページの商品はそのまま販売中
            others = [x for x in crawl.load_chain_products("jonathan") if x["product_id"] != pid]
            self.assertTrue(others and all(x["status"] == "on_sale" for x in others))
            # 翌日以降も終了のまま(再登場にも、終了日の更新にもならない)
            _, st = run_chain(crawl.crawl_jonathan, jonathan_site_with_recommend3(), "2026-12-23")
            p = helpers.prod("jonathan", pid)
            self.assertEqual((p["status"], p["ended_observed_at"]), ("ended", "2026-12-22"))
            self.assertNotIn("relaunches", p)
            self.assertEqual(st["jonathan"]["ended"], 0)

    def test_not_ended_when_list_is_incomplete(self):
        with TempData():
            pid = self.seed_broken_record()
            site = jonathan_site_with_recommend3()
            site.set(J_TOP, NotFoundError("404"))
            _, st = run_chain(crawl.crawl_jonathan, site, "2026-12-22")
            self.assertFalse(st["jonathan"]["list_ok"])
            self.assertEqual(helpers.prod("jonathan", pid)["status"], "on_sale")

    def test_not_ended_when_blocked(self):
        with TempData():
            pid = self.seed_broken_record()
            site = jonathan_site_with_recommend3()
            site.set(J_FAIR, BlockedError("HTTP 429"))
            _, st = run_chain(crawl.crawl_jonathan, site, "2026-12-22")
            self.assertTrue(st["jonathan"]["blocked"])
            self.assertEqual(helpers.prod("jonathan", pid)["status"], "on_sale")

    def test_page_slug(self):
        self.assertEqual(crawl.jonathan_page_slug(J_REC3), "recommend3")
        self.assertEqual(crawl.jonathan_page_slug(J_FAIR), "fair")
        self.assertIsNone(crawl.jonathan_page_slug(None))
        self.assertIsNone(crawl.jonathan_page_slug(SKY + "/jonathan/menu/"))


class TestCocosCrawl(unittest.TestCase):
    def test_first_run_records_all_fair_items_with_facts_only(self):
        with TempData():
            site = cocos_site()
            _, st = run_chain(crawl.crawl_cocos, site, "2026-11-23")
            self.assertTrue(st["cocos"]["list_ok"])
            self.assertEqual(len(ids("cocos")), 3)
            p = helpers.prod("cocos", "limited_sweets-roasted_sweet_potato_crepe2611")
            self.assertEqual((p["name"], p["price"], p["price_excl_tax"]), ("勤労感謝の芋栗かぼちゃクレープ", 649, 590))
            self.assertEqual(p["fair"], "ココスの期間限定スイーツ")
            self.assertEqual(p["official_url"], COCOS + "/menu/fair/limited_sweets/roasted_sweet_potato_crepe2611.html")
            self.assertEqual(p["price_history"], [{"date": "2026-11-23", "price": 649}])
            self.assertIn("一部の店舗", p["stores_note"])
            for prod_ in crawl.load_chain_products("cocos"):
                blob = json.dumps(prod_, ensure_ascii=False)
                for k in ("image", "photo", "description", "lead", "nutrition", "allergen"):
                    self.assertNotIn(k, blob)

    def test_robots_txt_403_is_treated_as_no_robots_and_requests_stay_small(self):
        with TempData():
            site = cocos_site()
            run_chain(crawl.crawl_cocos, site, "2026-11-23")
            # robots.txt(403)・フェアページ・定番15ページ(2026-12-21にプレミアムモーニングを追加)・ニュースの18リクエスト
            # + 開始日の照合に使った記事2本(終了予定の本文確認。404でも1回ずつ。2026-12-14から)
            self.assertEqual(len(site.calls), 20)
            self.assertEqual(site.count("/news/2026/menu/1"), 2)
            self.assertLessEqual(len(site.calls), crawl.CONFIG["max_requests_per_run"]["cocos"])

    def test_robots_txt_429_stays_blocked(self):
        with TempData():
            site = cocos_site()
            site.set(COCOS + "/robots.txt", BlockedError("HTTP 429: https://www.cocos-jpn.co.jp/robots.txt"))
            _, st = run_chain(crawl.crawl_cocos, site, "2026-11-23")
            self.assertTrue(st["cocos"]["blocked"])
            self.assertEqual(ids("cocos"), [])

    def test_robots_txt_challenge_stays_blocked(self):
        with TempData():
            site = cocos_site()
            site.set(COCOS + "/robots.txt", BlockedError("challenge page detected: https://www.cocos-jpn.co.jp/robots.txt"))
            _, st = run_chain(crawl.crawl_cocos, site, "2026-11-23")
            self.assertTrue(st["cocos"]["blocked"])
            self.assertEqual(ids("cocos"), [])

    def test_exclude_words_skip_toppings(self):
        with TempData():
            fairs = (("マロンフェア",
                      [("マロンとチョコのパフェ", 1290, 1419,
                        "/menu/fair/marron2610/shinemuscat_parfait2609.html"),
                       ("追加カシスシロップ", 80, 88, None)]),)
            _, st = run_chain(crawl.crawl_cocos, cocos_site(fairs=fairs), "2026-11-23")
            self.assertTrue(st["cocos"]["list_ok"])
            names = [p["name"] for p in crawl.load_chain_products("cocos")]
            self.assertEqual(names, ["マロンとチョコのパフェ"])

    def test_launch_date_from_news_by_product_name_and_fair_name(self):
        with TempData():
            run_chain(crawl.crawl_cocos, cocos_site(), "2026-11-23")
            crepe = helpers.prod("cocos", "limited_sweets-roasted_sweet_potato_crepe2611")
            self.assertEqual((crepe["launch_date"], crepe["launch_date_source"]), ("2026-11-19", "official_news"))
            self.assertEqual(crepe["news_url"], COCOS + "/news/2026/menu/1105-122026.html")
            parfait = helpers.prod("cocos", "marron2610-shinemuscat_parfait2609")
            self.assertEqual((parfait["launch_date"], parfait["launch_date_source"]), ("2026-10-13", "official_news_fair"))

    # ---- 記事本文からの終了予定(2026-12-14から) ----

    ART_1105 = COCOS + "/news/2026/menu/1105-122026.html"
    ART_1006 = COCOS + "/news/2026/menu/1006-115296.html"

    @staticmethod
    def article(note):
        return f"<html><body><h1>お知らせ</h1><p>フェアが始まります。</p><p>{note}</p><p>お知らせ一覧に戻る</p></body></html>"

    def test_planned_end_from_article_body_once_per_url_and_for_all_products_of_the_url(self):
        with TempData():
            site = cocos_site()
            site.set(self.ART_1105, self.article("※ 12月下旬に販売終了予定です。"))
            site.set(self.ART_1006, self.article("※2026年12月上旬に販売終了予定です"))
            run_chain(crawl.crawl_cocos, site, "2026-11-23")
            crepe = helpers.prod("cocos", "limited_sweets-roasted_sweet_potato_crepe2611")
            self.assertEqual(crepe["planned_end_text"], "2026年12月下旬")  # 記事月(11月)以降なので同じ年
            self.assertEqual(crepe["planned_end_source"], "official_news_body")
            parfait = helpers.prod("cocos", "marron2610-shinemuscat_parfait2609")
            self.assertEqual(parfait["planned_end_text"], "2026年12月上旬")
            # 同じ記事を持つ商品(開始日の照合が同じ記事に当たった商品)は全部に入る。記事は1回だけ取る
            by_url = {}
            for p in crawl.load_chain_products("cocos"):
                if p.get("news_url"):
                    by_url.setdefault(p["news_url"], []).append(p)
                    self.assertTrue(p["planned_end_text"])
            self.assertEqual(site.count("/news/2026/menu/1"), len(by_url))
            self.assertEqual(len(site.calls), len(set(site.calls)))

    def test_article_body_not_fetched_again_once_found_and_search_runs_are_capped(self):
        with TempData():
            site = cocos_site()
            site.set(self.ART_1105, self.article("※1月下旬に販売終了予定です。"))
            # 10/6の記事には終了予定の記載が無い
            site.set(self.ART_1006, self.article("※店舗により異なります。"))
            run_chain(crawl.crawl_cocos, site, "2026-11-23")
            crepe = helpers.prod("cocos", "limited_sweets-roasted_sweet_potato_crepe2611")
            self.assertEqual(crepe["planned_end_text"], "2027年1月下旬")  # 11月の記事の「1月」→翌年
            parfait = helpers.prod("cocos", "marron2610-shinemuscat_parfait2609")
            self.assertIsNone(parfait["planned_end_text"])
            self.assertEqual(parfait["planned_end_search_runs"], 1)
            # 2回目: 取れた記事は取り直さない。取れなかった記事は取る(試行は2回目)
            site2 = cocos_site()
            site2.set(self.ART_1105, self.article("※1月下旬に販売終了予定です。"))
            site2.set(self.ART_1006, self.article("※店舗により異なります。"))
            run_chain(crawl.crawl_cocos, site2, "2026-11-24")
            self.assertNotIn(self.ART_1105, site2.calls)
            self.assertIn(self.ART_1006, site2.calls)
            self.assertEqual(helpers.prod("cocos", "marron2610-shinemuscat_parfait2609")["planned_end_search_runs"], 2)
            # 上限(5回)に達したら取らない
            for day in ("2026-11-25", "2026-11-26", "2026-11-27"):
                run_chain(crawl.crawl_cocos, site2, day)
            self.assertEqual(helpers.prod("cocos", "marron2610-shinemuscat_parfait2609")["planned_end_search_runs"],
                             crawl.PLANNED_END_SEARCH_RUNS_MAX)
            site3 = cocos_site()
            site3.set(self.ART_1006, self.article("※店舗により異なります。"))
            run_chain(crawl.crawl_cocos, site3, "2026-11-28")
            self.assertNotIn(self.ART_1006, site3.calls)

    def test_article_body_applies_retroactively_to_existing_products(self):
        with TempData():
            run_chain(crawl.crawl_cocos, cocos_site(), "2026-11-23")  # 記事は404のまま
            self.assertIsNone(helpers.prod("cocos", "limited_sweets-roasted_sweet_potato_crepe2611")["planned_end_text"])
            site = cocos_site()
            site.set(self.ART_1105, self.article("※1月下旬に販売終了予定です。"))
            run_chain(crawl.crawl_cocos, site, "2026-11-24")
            self.assertEqual(helpers.prod("cocos", "limited_sweets-roasted_sweet_potato_crepe2611")["planned_end_text"],
                             "2027年1月下旬")

    def test_article_body_skips_regular_ended_and_products_without_news_url(self):
        with TempData():
            regulars = {crawl.parsers.COCOS_REGULAR_PAGES[0][0]: ("ハンバーグ", [("定番バーグ", 1000, 1100, "/menu/grand/hamburg/x.html")])}
            site = cocos_site(regulars=regulars, news=[("/news/2026/menu/9.html", "2026-11-05", "全く別の発表")])
            run_chain(crawl.crawl_cocos, site, "2026-11-23")
            # news_url が無い(開始日が取れない)商品・定番では記事を取らない
            self.assertEqual(site.count("/news/2026/menu/9"), 0)
            self.assertEqual(site.count("/news/2026/menu/1"), 0)
            self.assertTrue(all(p.get("planned_end_search_runs", 0) == 0 for p in crawl.load_chain_products("cocos")))

    def test_article_body_stops_quietly_at_request_limit_without_counting_a_try(self):
        with TempData():
            run_chain(crawl.crawl_cocos, cocos_site(), "2026-11-23")  # news_url を持たせる(記事は404)
            for p in crawl.load_chain_products("cocos"):
                p["planned_end_search_runs"] = 0
                crawl.save_product("cocos", p)
            site = cocos_site()
            site.set(self.ART_1105, self.article("※1月下旬に販売終了予定です。"))
            def limited(chain, url):
                if "/news/2026/menu/1" in url:
                    raise RuntimeError("cocos: 1回の実行あたりのリクエスト上限(20)に達しました")
                return site(chain, url)
            pend, st = run_chain(crawl.crawl_cocos, limited, "2026-11-24")
            self.assertFalse(st["cocos"]["blocked"])
            self.assertEqual(st["cocos"]["failed"], 0)
            self.assertEqual(pend["cocos"], {})
            for p in crawl.load_chain_products("cocos"):
                self.assertIsNone(p["planned_end_text"])
                self.assertEqual(p["planned_end_search_runs"], 0)

    def test_article_body_block_stops_the_run(self):
        with TempData():
            run_chain(crawl.crawl_cocos, cocos_site(), "2026-11-23")
            site = cocos_site()
            site.set(self.ART_1105, BlockedError("HTTP 403: " + self.ART_1105))
            _, st = run_chain(crawl.crawl_cocos, site, "2026-11-24")
            self.assertTrue(st["cocos"]["blocked"])

    def test_article_body_counts_detail_requests(self):
        with TempData():
            site = cocos_site()
            site.set(self.ART_1105, self.article("※1月下旬に販売終了予定です。"))
            _, st = run_chain(crawl.crawl_cocos, site, "2026-11-23")
            # ニュース一覧1 + 取れた記事1(404の記事は、既存の流儀どおり成功した取得だけ数える)
            self.assertEqual(st["cocos"]["detail_requests"], 2)


    def test_unmatched_news_leaves_recording_start(self):
        with TempData():
            news = [("/news/2026/menu/1.html", "2026-11-05", "全く別の発表【11月19日(木)開始】")]
            run_chain(crawl.crawl_cocos, cocos_site(news=news), "2026-11-23")
            self.assertTrue(all(p["launch_date"] is None for p in crawl.load_chain_products("cocos")))

    def test_news_failure_does_not_stop_recording(self):
        with TempData():
            site = cocos_site()
            site.set(C_NEWS, RuntimeError("timeout"))
            _, st = run_chain(crawl.crawl_cocos, site, "2026-11-23")
            self.assertEqual(len(ids("cocos")), 3)
            self.assertTrue(st["cocos"]["list_ok"])

    def test_ended_after_two_misses_on_different_days(self):
        with TempData():
            run_chain(crawl.crawl_cocos, cocos_site(), "2026-11-23")
            fewer = cocos_site(fairs=(("ココスの期間限定スイーツ",
                                       [("勤労感謝の芋栗かぼちゃクレープ", 590, 649,
                                         "/menu/fair/limited_sweets/roasted_sweet_potato_crepe2611.html")]),
                                      ("マロンフェア",
                                       [("マロンとチョコのパフェ", 1290, 1419,
                                         "/menu/fair/marron2610/shinemuscat_parfait2609.html")])))
            run_chain(crawl.crawl_cocos, fewer, "2026-11-24")
            run_chain(crawl.crawl_cocos, fewer, "2026-11-25")
            p = helpers.prod("cocos", "marron2610-shinemuscat_crepe2609")
            self.assertEqual((p["status"], p["ended_observed_at"]), ("ended", "2026-11-25"))
            self.assertEqual(helpers.prod("cocos", "marron2610-shinemuscat_parfait2609")["status"], "on_sale")

    def test_fair_section_without_items_is_incomplete_and_nothing_ends(self):
        with TempData():
            run_chain(crawl.crawl_cocos, cocos_site(), "2026-11-23")
            broken = cocos_site(fairs=(("ココスの期間限定スイーツ",
                                        [("勤労感謝の芋栗かぼちゃクレープ", 590, 649,
                                          "/menu/fair/limited_sweets/roasted_sweet_potato_crepe2611.html")]),
                                       ("マロンフェア", [])))
            for d in ("2026-11-24", "2026-11-25", "2026-11-26"):
                _, st = run_chain(crawl.crawl_cocos, broken, d)
                self.assertFalse(st["cocos"]["list_ok"])
            self.assertTrue(all(p["status"] == "on_sale" for p in crawl.load_chain_products("cocos")))

    def test_structure_change_is_list_failed(self):
        with TempData():
            site = cocos_site()
            site.set(C_FAIR, "<html>変わった</html>")
            _, st = run_chain(crawl.crawl_cocos, site, "2026-11-23")
            self.assertFalse(st["cocos"]["list_ok"])
            self.assertEqual(ids("cocos"), [])

    def test_blocked_fair_page_stops(self):
        with TempData():
            site = cocos_site()
            site.set(C_FAIR, BlockedError("HTTP 403"))
            _, st = run_chain(crawl.crawl_cocos, site, "2026-11-23")
            self.assertTrue(st["cocos"]["blocked"])
            self.assertFalse(st["cocos"]["list_ok"])

    def test_burst_guard_holds_a_restructure(self):
        with TempData():
            run_chain(crawl.crawl_cocos, cocos_site(), "2026-11-23")  # baseline: 3件
            many = [(f"別{i}", 500, 550, f"/menu/fair/chg/x{i}.html") for i in range(25)]
            pend, st = run_chain(crawl.crawl_cocos, cocos_site(fairs=(("別フェア", many),)), "2026-11-24")
            self.assertEqual(st["cocos"]["new_products"], 0)
            self.assertFalse(st["cocos"]["list_ok"])
            self.assertEqual(pend["cocos"]["_suspected_restructure"]["threshold"], 17)  # 一覧25件の7割(下限20は一覧を超えるので使わない)

    def test_regular_items_recorded_as_regular(self):
        with TempData():
            regulars = {"/menu/grand/hamburg/": ("ハンバーグ", [
                            ("包み焼きハンバーグ", 890, 979, "/menu/grand/hamburg/beefstew_foilpack2203.html"),
                            ("追加チーズ", 100, 110, None)]),
                        "/menu/lunch/": ("ランチメニュー", [
                            ("ミニドリア＆パスタランチ", 890, 979, "/menu/lunch/lu_mini_doria_pasta_lunch2309.html")])}
            run_chain(crawl.crawl_cocos, cocos_site(regulars=regulars), "2026-11-23")
            regs = [p for p in crawl.load_chain_products("cocos") if p["limited_kind"] == "定番"]
            self.assertEqual(len(regs), 2)  # 「追加〜」のトッピングは記録しない
            p = helpers.prod("cocos", "grand-hamburg-beefstew_foilpack2203")
            self.assertEqual((p["name"], p["price"], p["fair"]), ("包み焼きハンバーグ", 979, "ハンバーグ"))
            self.assertIsNone(p["launch_date"])
            self.assertEqual(p["source_list"], ["www.cocos-jpn.co.jp/menu/grand/hamburg/"])

    def test_regular_new_items_are_capped_per_run(self):
        with TempData():
            items = [(f"定番{i}", 500, 550, f"/menu/grand/hamburg/h{i}.html") for i in range(25)]
            site = cocos_site(regulars={"/menu/grand/hamburg/": ("ハンバーグ", items)})
            run_chain(crawl.crawl_cocos, site, "2026-11-23")
            regs = [p for p in crawl.load_chain_products("cocos") if p["limited_kind"] == "定番"]
            self.assertEqual(len(regs), 17)  # 上限20-新規フェア3件
            run_chain(crawl.crawl_cocos, site, "2026-11-24")
            regs = [p for p in crawl.load_chain_products("cocos") if p["limited_kind"] == "定番"]
            self.assertEqual(len(regs), 25)

    def test_regular_page_failure_stops_end_judgment(self):
        with TempData():
            run_chain(crawl.crawl_cocos, cocos_site(), "2026-11-23")
            broken = cocos_site(fairs=(("ココスの期間限定スイーツ",
                                        [("勤労感謝の芋栗かぼちゃクレープ", 590, 649,
                                          "/menu/fair/limited_sweets/roasted_sweet_potato_crepe2611.html")]),))
            broken.set(COCOS + "/menu/grand/hamburg/", RuntimeError("timeout"))
            _, st = run_chain(crawl.crawl_cocos, broken, "2026-11-24")
            self.assertFalse(st["cocos"]["list_ok"])
            self.assertTrue(all(p["status"] == "on_sale" for p in crawl.load_chain_products("cocos")))

    def test_recorded_regular_page_turning_empty_stops_end_judgment(self):
        # 記録済みの定番があるページが1つだけ0件になった回は、崩れの疑いで終了判定をしない
        with TempData():
            regulars = {"/menu/grand/hamburg/": ("ハンバーグ", [
                ("包み焼きハンバーグ", 890, 979, "/menu/grand/hamburg/beefstew_foilpack2203.html")])}
            run_chain(crawl.crawl_cocos, cocos_site(regulars=regulars), "2026-11-23")
            day2 = {"/menu/lunch/": ("ランチメニュー", [
                ("ミニドリア＆パスタランチ", 890, 979, "/menu/lunch/lu_mini_doria_pasta_lunch2309.html")])}
            _, st = run_chain(crawl.crawl_cocos, cocos_site(regulars=day2), "2026-11-24")
            self.assertFalse(st["cocos"]["list_ok"])
            p = helpers.prod("cocos", "grand-hamburg-beefstew_foilpack2203")
            self.assertEqual((p["status"], p["missed_runs"]), ("on_sale", 0))

    def test_regular_ends_after_disappearing_from_its_page(self):
        with TempData():
            regulars = {"/menu/grand/hamburg/": ("ハンバーグ", [
                ("包み焼きハンバーグ", 890, 979, "/menu/grand/hamburg/beefstew_foilpack2203.html")])}
            run_chain(crawl.crawl_cocos, cocos_site(regulars=regulars), "2026-11-23")
            # ハンバーグのページに別の商品は残ったまま、この商品だけが消えた
            day2 = {"/menu/grand/hamburg/": ("ハンバーグ", [
                ("チェダーチーズハンバーグ", 990, 1089, "/menu/grand/hamburg/cheddar2203.html")])}
            run_chain(crawl.crawl_cocos, cocos_site(regulars=day2), "2026-11-24")
            p = helpers.prod("cocos", "grand-hamburg-beefstew_foilpack2203")
            self.assertEqual((p["status"], p["missed_runs"]), ("on_sale", 1))
            run_chain(crawl.crawl_cocos, cocos_site(regulars=day2), "2026-11-25")
            p = helpers.prod("cocos", "grand-hamburg-beefstew_foilpack2203")
            self.assertEqual(p["status"], "ended")


class TestBigboyCrawl(unittest.TestCase):
    def test_first_run_records_all_limited_items_with_facts_only(self):
        with TempData():
            site = bigboy_site()
            _, st = run_chain(crawl.crawl_bigboy, site, "2026-11-23")
            self.assertTrue(st["bigboy"]["list_ok"])
            self.assertEqual(len(ids("bigboy")), 4)  # フェア3件+定番1件(大俵ハンバーグ欄)
            p = [x for x in crawl.load_chain_products("bigboy") if x["name"] == "牡蠣フライ＆大俵ハンバーグ"][0]
            self.assertEqual((p["price"], p["price_max"], p["price_excl_tax"]), (1639, 2035, 1490))
            self.assertEqual(p["price_variants"],
                             [{"label": "大俵150g", "price": 1639}, {"label": "大俵200g", "price": 1815},
                              {"label": "大俵250g", "price": 2035}])
            self.assertEqual(p["price_history"], [{"date": "2026-11-23", "price": 1639, "price_max": 2035}])
            self.assertEqual(p["fair"], "期間限定メニュー")
            self.assertEqual(p["official_url"], B_MENU)
            self.assertIn("一部店舗", p["stores_note"])
            for prod_ in crawl.load_chain_products("bigboy"):
                blob = json.dumps(prod_, ensure_ascii=False)
                for k in ("image", "photo", "description", "lead", "nutrition", "allergen"):
                    self.assertNotIn(k, blob)

    def test_request_count_stays_within_cap(self):
        with TempData():
            site = bigboy_site()
            run_chain(crawl.crawl_bigboy, site, "2026-11-23")
            # robots・グランドメニュー・モーニング(2026-12-21から)・フェア一覧・ニュース記事1本
            self.assertEqual(len(site.calls), 5)
            self.assertEqual(site.count("/menu/morning"), 1)
            self.assertLessEqual(len(site.calls), crawl.CONFIG["max_requests_per_run"]["bigboy"])

    def test_launch_date_from_news_by_product_name(self):
        with TempData():
            run_chain(crawl.crawl_bigboy, bigboy_site(), "2026-11-23")
            sundae = [x for x in crawl.load_chain_products("bigboy")
                      if x["name"] == "甘栗のモンブランファッジサンデー"][0]
            self.assertEqual((sundae["launch_date"], sundae["launch_date_source"]), ("2026-10-20", "official_news"))
            self.assertEqual(sundae["news_url"], B_NEWS6555)
            # 記事に名前が出ない商品は開始日なし(記録開始日)
            kaki = [x for x in crawl.load_chain_products("bigboy") if x["name"] == "牡蠣フライ＆手ごねハンバーグ"][0]
            self.assertIsNone(kaki["launch_date"])

    def test_fair_name_is_never_used_for_launch_matching(self):
        # フェア名は全商品共通の欄名「期間限定メニュー」。その語と開始日を含む記事があっても、
        # 商品名で照合できない商品に開始日が付いてはいけない(フェア名で照合すると全商品に同じ日が付く)
        article = S.bigboy_news_article(
            date="2026/10/01", title="【フェア情報】期間限定メニューのお知らせ",
            body="「ビッグボーイ」では、期間限定メニューとして牡蠣フライを販売します。10月6日（月）から。")
        with TempData():
            run_chain(crawl.crawl_bigboy, bigboy_site(article=article), "2026-11-23")
            prods = crawl.load_chain_products("bigboy")
            self.assertEqual(len(prods), 4)  # フェア3件+定番1件
            self.assertTrue(all(p["launch_date"] is None for p in prods))

    def test_regular_recorded_as_teiban_with_section_name(self):
        with TempData():
            run_chain(crawl.crawl_bigboy, bigboy_site(), "2026-11-23")
            reg = [x for x in crawl.load_chain_products("bigboy") if x["name"] == "定番ハンバーグ"][0]
            self.assertEqual(reg["limited_kind"], "定番")
            self.assertEqual(reg["fair"], "大俵ハンバーグ")
            self.assertEqual(reg["price"], 1089)
            self.assertIsNone(reg["launch_date"])

    def test_regular_never_gets_launch_date_from_news(self):
        # 定番の名前と開始日を含む記事があっても、定番には開始日を付けない
        article = S.bigboy_news_article(
            body="「ビッグボーイ」では、10月20日（火）より「定番ハンバーグ」を販売します。")
        with TempData():
            run_chain(crawl.crawl_bigboy, bigboy_site(article=article), "2026-11-23")
            reg = [x for x in crawl.load_chain_products("bigboy") if x["name"] == "定番ハンバーグ"][0]
            self.assertIsNone(reg["launch_date"])
            self.assertIsNone(reg["launch_date_source"])

    def test_fair_item_moving_to_regular_section_becomes_regular(self):
        # フェア欄から外れて定番の欄にだけ残った商品は、定番として扱う
        with TempData():
            run_chain(crawl.crawl_bigboy,
                      bigboy_site(items=[("季節のバーガー", [("", 900, 990)]),
                                         ("別の季節バーガー", [("", 800, 880)])]), "2026-11-23")
            p = [x for x in crawl.load_chain_products("bigboy") if x["name"] == "季節のバーガー"][0]
            self.assertEqual(p["limited_kind"], "フェア")
            site = bigboy_site(items=[("別の季節バーガー", [("", 800, 880)])])
            site.set(B_MENU, S.bigboy_grand_menu([("別の季節バーガー", [("", 800, 880)])],
                                                 regular_items=[("季節のバーガー", [("", 900, 990)])]))
            run_chain(crawl.crawl_bigboy, site, "2026-11-24")
            p = [x for x in crawl.load_chain_products("bigboy") if x["name"] == "季節のバーガー"][0]
            self.assertEqual(p["limited_kind"], "定番")
            self.assertEqual(p["fair"], "大俵ハンバーグ")
            self.assertEqual(p["status"], "on_sale")

    def test_regular_new_items_are_capped_per_run(self):
        many = [(f"定番{i}", [("", 900, 990)]) for i in range(25)]
        site = FakeSite()
        site.set(BIGBOY + "/robots.txt", NotFoundError("404"))
        site.set(B_MENU, S.bigboy_grand_menu(regular_items=many))
        site.set(B_FAIR, S.bigboy_fair_list())
        site.set(B_NEWS6555, S.bigboy_news_article())
        with TempData():
            run_chain(crawl.crawl_bigboy, site, "2026-11-23")
            # フェア3件(全て新規)+定番12件(上限15-新規フェア3)
            self.assertEqual(len(ids("bigboy")), 15)
            run_chain(crawl.crawl_bigboy, site, "2026-11-24")
            self.assertEqual(len(ids("bigboy")), 28)  # 残りの定番13件が入る

    def test_news_failure_does_not_stop_recording(self):
        with TempData():
            site = bigboy_site()
            site.set(B_FAIR, RuntimeError("timeout"))
            _, st = run_chain(crawl.crawl_bigboy, site, "2026-11-23")
            self.assertEqual(len(ids("bigboy")), 4)
            self.assertTrue(st["bigboy"]["list_ok"])
            self.assertTrue(all(p["launch_date"] is None for p in crawl.load_chain_products("bigboy")))

    def test_ended_after_two_misses_on_different_days(self):
        with TempData():
            run_chain(crawl.crawl_bigboy, bigboy_site(), "2026-11-23")
            fewer = bigboy_site(items=S.BIGBOY_ITEMS[:2])
            run_chain(crawl.crawl_bigboy, fewer, "2026-11-24")
            run_chain(crawl.crawl_bigboy, fewer, "2026-11-25")
            sundae = [x for x in crawl.load_chain_products("bigboy")
                      if x["name"] == "甘栗のモンブランファッジサンデー"][0]
            self.assertEqual((sundae["status"], sundae["ended_observed_at"]), ("ended", "2026-11-25"))

    def test_missing_section_or_no_price_is_incomplete_and_nothing_ends(self):
        with TempData():
            run_chain(crawl.crawl_bigboy, bigboy_site(), "2026-11-23")
            for broken_html in ("<html>変わった</html>", S.bigboy_grand_menu(items=[("価格なし商品", [])])):
                site = bigboy_site()
                site.set(B_MENU, broken_html)
                for d in ("2026-11-24", "2026-11-25"):
                    _, st = run_chain(crawl.crawl_bigboy, site, d)
                    self.assertFalse(st["bigboy"]["list_ok"])
            self.assertTrue(all(p["status"] == "on_sale" for p in crawl.load_chain_products("bigboy")))

    def test_blocked_stops_without_workaround(self):
        with TempData():
            site = bigboy_site()
            site.set(B_MENU, BlockedError("HTTP 403"))
            _, st = run_chain(crawl.crawl_bigboy, site, "2026-11-23")
            self.assertTrue(st["bigboy"]["blocked"])
            self.assertFalse(st["bigboy"]["list_ok"])

    def test_robots_disallow_skips(self):
        with TempData():
            site = bigboy_site()
            site.set(BIGBOY + "/robots.txt", "User-agent: *\nDisallow: /menu/\n")
            run_chain(crawl.crawl_bigboy, site, "2026-11-23")
            self.assertEqual(ids("bigboy"), [])
            self.assertNotIn(B_MENU, site.calls)

    def test_burst_threshold_value(self):
        self.assertEqual(crawl.burst_threshold("bigboy", 9), 6)
        self.assertEqual(crawl.burst_threshold("bigboy", 100), 60)


class TestBigboyRegularSectionVanish(unittest.TestCase):
    """記録済みの定番がある欄が丸ごと消えた回は、構造変更の疑いとして終了判定をしない(2026-12-06)。"""

    @staticmethod
    def _site(sections):
        s = bigboy_site()
        s.set(B_MENU, S.bigboy_grand_menu(
            regular_items=[("定番ハンバーグ", [("", 990, 1089)])], extra_sections=sections))
        return s

    DESSERT = ("デザート", [("定番プリン", [("", 300, 330)])])

    def test_vanished_section_with_recorded_regulars_stops_end_judgment(self):
        with TempData():
            run_chain(crawl.crawl_bigboy, self._site([self.DESSERT]), "2026-11-29")
            day2 = self._site([])
            for d in ("2026-11-30", "2026-12-01", "2026-12-02"):
                _, st = run_chain(crawl.crawl_bigboy, day2, d)
                self.assertFalse(st["bigboy"]["list_ok"])
            for name in ("定番プリン", "定番ハンバーグ"):
                p = [x for x in crawl.load_chain_products("bigboy") if x["name"] == name][0]
                self.assertEqual((p["status"], p["missed_runs"]), ("on_sale", 0))
            # 欄が戻れば通常どおり再開する
            _, st = run_chain(crawl.crawl_bigboy, self._site([self.DESSERT]), "2026-12-03")
            self.assertTrue(st["bigboy"]["list_ok"])

    def test_item_vanishing_from_a_section_that_is_still_read_ends_normally(self):
        # 対照: 欄は読めていて商品だけが消えた回は従来どおり終了判定に進む
        two = ("デザート", [("定番プリン", [("", 300, 330)]), ("定番パフェ", [("", 500, 550)])])
        with TempData():
            run_chain(crawl.crawl_bigboy, self._site([two]), "2026-11-29")
            day2 = self._site([self.DESSERT])
            _, st = run_chain(crawl.crawl_bigboy, day2, "2026-11-30")
            self.assertTrue(st["bigboy"]["list_ok"])
            run_chain(crawl.crawl_bigboy, day2, "2026-12-01")
            parfait = [x for x in crawl.load_chain_products("bigboy") if x["name"] == "定番パフェ"][0]
            self.assertEqual(parfait["status"], "ended")

    def test_renamed_section_with_same_items_does_not_stop_end_judgment(self):
        # 欄の名前だけが変わり、商品は他の欄で読めている回は対象にしない(商品IDは名前由来で変わらない)
        with TempData():
            run_chain(crawl.crawl_bigboy, self._site([self.DESSERT]), "2026-11-29")
            renamed = ("スイーツ", self.DESSERT[1])
            _, st = run_chain(crawl.crawl_bigboy, self._site([renamed]), "2026-11-30")
            self.assertTrue(st["bigboy"]["list_ok"])
            pudding = [x for x in crawl.load_chain_products("bigboy") if x["name"] == "定番プリン"][0]
            self.assertEqual((pudding["fair"], pudding["missed_runs"]), ("スイーツ", 0))

    def test_all_regular_sections_empty_only_protects_regulars(self):
        # 従来の挙動: 定番が全欄で0件の回は、定番だけを守り、フェアの終了判定は続ける
        with TempData():
            run_chain(crawl.crawl_bigboy, self._site([self.DESSERT]), "2026-11-29")
            s = bigboy_site()
            s.set(B_MENU, S.bigboy_grand_menu(regular=None))
            _, st = run_chain(crawl.crawl_bigboy, s, "2026-11-30")
            self.assertTrue(st["bigboy"]["list_ok"])
            pudding = [x for x in crawl.load_chain_products("bigboy") if x["name"] == "定番プリン"][0]
            self.assertEqual(pudding["missed_runs"], 0)


B_MORNING = BIGBOY + "/menu/morning"
BB_MORNING_SECTIONS = [
    ("グリル", [("手ごねハンバーグ", [("サラダバー・スープバー付", 830, 913), ("単品", 590, 649)])]),
    ("単品", [("フライエッグ1個", [("", 100, 110)]), ("ハッシュドポテト", [("", 200, 220)])]),
]


def bigboy_morning_site(sections=BB_MORNING_SECTIONS, grand_regular=("手ごねハンバーグ", [("", 990, 1089)])):
    s = bigboy_site()
    s.set(B_MENU, S.bigboy_grand_menu(regular=grand_regular))
    s.set(B_MORNING, S.bigboy_grand_menu(items=[], regular=None, extra_sections=sections)
          .replace('<h3 class="tab_title">期間限定メニュー</h3>', "")
          .replace('<h3 class="tab_title">大俵ハンバーグ</h3>', ""))
    return s


class TestBigboyMorning(unittest.TestCase):
    """モーニング(/menu/morning)を定番として記録する(2026-12-21から)。"""

    def test_morning_items_recorded_with_separate_ids_from_grand(self):
        with TempData():
            _, st = run_chain(crawl.crawl_bigboy, bigboy_morning_site(), "2026-12-21")
            self.assertTrue(st["bigboy"]["list_ok"])
            prods = crawl.load_chain_products("bigboy")
            hamb = sorted((x for x in prods if x["name"] == "手ごねハンバーグ"), key=lambda x: x["product_id"])
            # グランドメニューの同名商品と別の商品として記録される(接頭辞 grand- / morning-)
            self.assertEqual([x["product_id"][:6] for x in hamb], ["grand-", "mornin"])
            m = hamb[1]
            self.assertEqual(m["fair"], "モーニング・グリル")
            self.assertEqual(m["limited_kind"], "定番")
            self.assertEqual(m["official_url"], B_MORNING)
            self.assertEqual(m["source_list"], ["www.bigboyjapan.co.jp/menu/morning"])
            self.assertEqual(m["price"], 913)
            self.assertIsNone(m["launch_date"])
            g = hamb[0]
            self.assertEqual((g["fair"], g["source_list"]), ("大俵ハンバーグ", ["www.bigboyjapan.co.jp/menu/grand/"]))
            self.assertEqual(len([x for x in prods if crawl._bigboy_is_morning(x)]), 3)

    def test_morning_page_failure_protects_recorded_morning_only(self):
        with TempData():
            run_chain(crawl.crawl_bigboy, bigboy_morning_site(), "2026-12-21")
            s = bigboy_morning_site()
            s.set(B_MORNING, NotFoundError("HTTP 404"))
            for d in ("2026-12-22", "2026-12-23", "2026-12-24"):
                _, st = run_chain(crawl.crawl_bigboy, s, d)
                self.assertTrue(st["bigboy"]["list_ok"])  # グランドメニュー側の判定は止めない
            for x in crawl.load_chain_products("bigboy"):
                if crawl._bigboy_is_morning(x):
                    self.assertEqual((x["status"], x["missed_runs"]), ("on_sale", 0))

    def test_morning_section_vanish_stops_end_judgment(self):
        with TempData():
            run_chain(crawl.crawl_bigboy, bigboy_morning_site(), "2026-12-21")
            s = bigboy_morning_site(sections=BB_MORNING_SECTIONS[:1])
            _, st = run_chain(crawl.crawl_bigboy, s, "2026-12-22")
            self.assertFalse(st["bigboy"]["list_ok"])
            egg = [x for x in crawl.load_chain_products("bigboy") if x["name"] == "フライエッグ1個"][0]
            self.assertEqual(egg["missed_runs"], 0)

    def test_morning_item_vanishing_from_read_section_ends_normally(self):
        with TempData():
            run_chain(crawl.crawl_bigboy, bigboy_morning_site(), "2026-12-21")
            sections = [BB_MORNING_SECTIONS[0], ("単品", [("フライエッグ1個", [("", 100, 110)])])]
            s = bigboy_morning_site(sections=sections)
            _, st = run_chain(crawl.crawl_bigboy, s, "2026-12-22")
            self.assertTrue(st["bigboy"]["list_ok"])
            run_chain(crawl.crawl_bigboy, s, "2026-12-23")
            hp = [x for x in crawl.load_chain_products("bigboy") if x["name"] == "ハッシュドポテト"][0]
            self.assertEqual(hp["status"], "ended")

    def test_grand_section_check_ignores_morning_sections(self):
        # モーニングの欄はグランドメニューの「欄が消えた」検知の対象にしない(毎回 list_ok=False にならない)
        with TempData():
            run_chain(crawl.crawl_bigboy, bigboy_morning_site(), "2026-12-21")
            _, st = run_chain(crawl.crawl_bigboy, bigboy_morning_site(), "2026-12-22")
            self.assertTrue(st["bigboy"]["list_ok"])


class TestCocosPremiumMorning(unittest.TestCase):
    def test_premium_morning_page_is_read_as_regular(self):
        path = "/menu/morning/premium_morning/"
        items = [("茜美人の目玉焼き朝定食", 650, 715, path + "fried_egg_Japanese_set_morning2503.html"),
                 ("【サイドオーダー】追加ブルーベリーソース", 50, 55, path + "add_blueberry_sauce_morning2611.html")]
        with TempData():
            site = cocos_site(regulars={path: ("ココスのプレミアムモーニング", items)})
            run_chain(crawl.crawl_cocos, site, "2026-12-21")
            got = [x for x in crawl.load_chain_products("cocos") if x["product_id"].startswith("morning-")]
            self.assertEqual([x["product_id"] for x in got],
                             ["morning-premium_morning-fried_egg_Japanese_set_morning2503"])
            self.assertEqual((got[0]["fair"], got[0]["limited_kind"], got[0]["price"]),
                             ("ココスのプレミアムモーニング", "定番", 715))
            self.assertEqual(got[0]["source_list"], ["www.cocos-jpn.co.jp" + path])


class TestJoyfullCrawl(unittest.TestCase):
    def test_first_run_records_all_with_facts_only(self):
        with TempData():
            site = joyfull_site()
            _, st = run_chain(crawl.crawl_joyfull, site, "2026-11-23")
            self.assertTrue(st["joyfull"]["list_ok"])
            self.assertEqual(ids("joyfull"), ["502", "527", "602"])
            p = helpers.prod("joyfull", "527")
            self.assertEqual((p["name"], p["price"], p["price_excl_tax"]), ("幻のコショウのチキン竜田", 1032, 939))
            self.assertEqual(p["fair"], "世界の山ちゃんフェア")
            self.assertEqual(p["official_url"], JOYFULL + "/menu/527")
            self.assertEqual(p["price_history"], [{"date": "2026-11-23", "price": 1032}])
            self.assertIn("関東エリア店舗", p["stores_note"])
            for prod_ in crawl.load_chain_products("joyfull"):
                blob = json.dumps(prod_, ensure_ascii=False)
                for k in ("image", "photo", "description", "lead", "nutrition", "allergen"):
                    self.assertNotIn(k, blob)

    def test_launch_from_name_prefix_and_from_fair_name_news(self):
        with TempData():
            run_chain(crawl.crawl_joyfull, joyfull_site(), "2026-11-23")
            collab = helpers.prod("joyfull", "602")
            self.assertEqual((collab["launch_date"], collab["launch_date_source"]), ("2026-12-01", "official_menu"))
            self.assertEqual(collab["fair"], "「ジョイフル×テスト」コラボメニュー")
            # 商品名は見出しに無く、フェア名で照合できたもの
            p = helpers.prod("joyfull", "527")
            self.assertEqual((p["launch_date"], p["launch_date_source"]), ("2026-10-13", "official_news_fair"))
            self.assertEqual(p["news_url"], JOYFULL + "/news/99")

    def test_unmatched_news_leaves_recording_start(self):
        with TempData():
            run_chain(crawl.crawl_joyfull, joyfull_site(news=[(1, "2026.11.01", "全く別の発表 11月5日（木）販売開始")]), "2026-11-23")
            self.assertIsNone(helpers.prod("joyfull", "527")["launch_date"])
            # 接頭辞の告知がある商品は、ニュースと関係なく開始日が取れる
            self.assertEqual(helpers.prod("joyfull", "602")["launch_date"], "2026-12-01")

    def test_news_failure_does_not_stop_recording(self):
        with TempData():
            site = joyfull_site()
            site.set(JF_NEWS, RuntimeError("timeout"))
            _, st = run_chain(crawl.crawl_joyfull, site, "2026-11-23")
            self.assertTrue(st["joyfull"]["list_ok"])
            self.assertEqual(len(ids("joyfull")), 3)
            self.assertIsNone(helpers.prod("joyfull", "527")["launch_date"])

    def test_request_count_within_cap(self):
        with TempData():
            site = joyfull_site()
            run_chain(crawl.crawl_joyfull, site, "2026-11-23")
            # robots・一覧・詳細3・news1・定番カテゴリ一覧7
            self.assertEqual(len(site.calls), 13)
            self.assertLessEqual(len(site.calls), crawl.CONFIG["max_requests_per_run"]["joyfull"])

    def test_regular_recorded_as_teiban_without_detail_fetch(self):
        with TempData():
            site = joyfull_site(regular={17: [(801, "定番ハンバーグ", 900, 990)],
                                         5: [(901, "テイクアウト弁当", 800, 880)]})
            run_chain(crawl.crawl_joyfull, site, "2026-11-23")
            self.assertEqual(len(ids("joyfull")), 5)  # フェア3件+定番2件
            p = helpers.prod("joyfull", "801")
            self.assertEqual(p["limited_kind"], "定番")
            self.assertEqual(p["fair"], "グランドメニュー")
            self.assertEqual(p["price"], 990)
            self.assertIsNone(p["launch_date"])
            self.assertEqual(p["source_list"], ["www.joyfull.co.jp/menu?category=17"])
            self.assertEqual(helpers.prod("joyfull", "901")["fair"], "テイクアウトメニュー")
            # 定番の商品ページは取りに行かない
            self.assertNotIn(JOYFULL + "/menu/801", site.calls)

    def test_fair_item_with_failed_detail_is_not_recorded_as_regular(self):
        # フェア一覧に載っている商品は、商品ページが取れない回でも定番として記録しない
        with TempData():
            site = joyfull_site(fairs={}, regular={17: [(602, "テストハンバーグコンボ", 1299, 1428)]})
            run_chain(crawl.crawl_joyfull, site, "2026-11-23")
            self.assertNotIn("602", ids("joyfull"))

    def test_regular_dedup_first_category_wins(self):
        with TempData():
            run_chain(crawl.crawl_joyfull,
                      joyfull_site(regular={17: [(801, "定番ハンバーグ", 900, 990)],
                                            13: [(801, "定番ハンバーグ", 950, 1045)]}),
                      "2026-11-23")
            p = helpers.prod("joyfull", "801")
            self.assertEqual(p["fair"], "グランドメニュー")
            self.assertEqual(p["price"], 990)

    def test_regular_new_items_are_capped_per_run(self):
        many = [(800 + i, f"定番{i}", 900, 990) for i in range(25)]
        with TempData():
            site = joyfull_site(regular={17: many})
            run_chain(crawl.crawl_joyfull, site, "2026-11-23")
            # フェア3件(全て新規)+定番17件(上限20-新規フェア3)
            self.assertEqual(len(ids("joyfull")), 20)
            run_chain(crawl.crawl_joyfull, site, "2026-11-24")
            self.assertEqual(len(ids("joyfull")), 28)  # 残りの定番8件が入る

    def test_regular_category_failure_blocks_end_judgment(self):
        with TempData():
            run_chain(crawl.crawl_joyfull,
                      joyfull_site(regular={17: [(801, "定番ハンバーグ", 900, 990)]}), "2026-11-23")
            broken = joyfull_site(regular={17: [(801, "定番ハンバーグ", 900, 990)]})
            broken.set(JOYFULL + "/menu?category=17", RuntimeError("timeout"))
            for d in ("2026-11-24", "2026-11-25"):
                _, st = run_chain(crawl.crawl_joyfull, broken, d)
                self.assertFalse(st["joyfull"]["list_ok"])
            self.assertEqual(helpers.prod("joyfull", "801")["status"], "on_sale")

    def test_recorded_regular_category_turning_empty_stops_end_judgment(self):
        # 表示件数(該当件数)が0と読めるまま、記録済みの定番があるカテゴリが0件になった回
        # (件数との差では気づけない)は、崩れの疑いとして終了判定をしない。他のカテゴリは読めている
        both = {17: [(801, "定番ハンバーグ", 900, 990)], 5: [(901, "テイクアウト弁当", 800, 880)]}
        with TempData():
            run_chain(crawl.crawl_joyfull, joyfull_site(regular=both), "2026-11-23")
            day2 = joyfull_site(regular={5: both[5]})
            for d in ("2026-11-24", "2026-11-25", "2026-11-26"):
                _, st = run_chain(crawl.crawl_joyfull, day2, d)
                self.assertFalse(st["joyfull"]["list_ok"])
            for pid in ("801", "901"):
                p = helpers.prod("joyfull", pid)
                self.assertEqual((p["status"], p["missed_runs"]), ("on_sale", 0))
            # カテゴリが戻れば、通常どおり再開する
            _, st = run_chain(crawl.crawl_joyfull, joyfull_site(regular=both), "2026-11-27")
            self.assertTrue(st["joyfull"]["list_ok"])

    def test_regular_ends_normally_when_only_one_item_disappears_from_its_category(self):
        # 対照: カテゴリ自体は読めていて、商品だけが消えた回は従来どおり終了判定に進む
        with TempData():
            run_chain(crawl.crawl_joyfull, joyfull_site(
                regular={17: [(801, "定番ハンバーグ", 900, 990), (802, "定番ステーキ", 1200, 1320)]}), "2026-11-23")
            day2 = joyfull_site(regular={17: [(802, "定番ステーキ", 1200, 1320)]})
            _, st = run_chain(crawl.crawl_joyfull, day2, "2026-11-24")
            self.assertTrue(st["joyfull"]["list_ok"])
            self.assertEqual(helpers.prod("joyfull", "801")["missed_runs"], 1)
            run_chain(crawl.crawl_joyfull, day2, "2026-11-25")
            self.assertEqual(helpers.prod("joyfull", "801")["status"], "ended")

    def test_all_regular_categories_empty_only_protects_regulars(self):
        # 従来の挙動: 定番が全カテゴリで0件の回は、定番だけを守り、フェアの終了判定は続ける
        with TempData():
            run_chain(crawl.crawl_joyfull, joyfull_site(regular={17: [(801, "定番ハンバーグ", 900, 990)]}), "2026-11-23")
            _, st = run_chain(crawl.crawl_joyfull, joyfull_site(), "2026-11-24")
            self.assertTrue(st["joyfull"]["list_ok"])
            self.assertEqual(helpers.prod("joyfull", "801")["missed_runs"], 0)

    def test_ended_after_two_misses_and_price_change(self):
        with TempData():
            run_chain(crawl.crawl_joyfull, joyfull_site(), "2026-11-23")
            fewer = joyfull_site(items=JOYFULL_ITEMS[:2])
            run_chain(crawl.crawl_joyfull, fewer, "2026-11-24")
            run_chain(crawl.crawl_joyfull, fewer, "2026-11-25")
            p = helpers.prod("joyfull", "502")
            self.assertEqual((p["status"], p["ended_observed_at"]), ("ended", "2026-11-25"))
            changed = joyfull_site(items=[JOYFULL_ITEMS[0], (527, "「幻のコショウのチキン竜田」", 999, 1099)])
            run_chain(crawl.crawl_joyfull, changed, "2026-11-26")
            p = helpers.prod("joyfull", "527")
            self.assertEqual(p["price"], 1099)
            self.assertEqual(p["price_history"][-1], {"date": "2026-11-26", "price": 1099})

    def test_detail_failure_is_incomplete_and_nothing_ends(self):
        with TempData():
            run_chain(crawl.crawl_joyfull, joyfull_site(), "2026-11-23")
            # 記録済みでフェア名のある商品の詳細は取り直さないので、失敗させるのは新規の商品の詳細
            items = JOYFULL_ITEMS + [(700, "新作テスト", 500, 550)]
            fairs = {**JOYFULL_FAIRS, 700: "新フェア"}
            broken = joyfull_site(items=items, fairs=fairs)
            broken.set(JOYFULL + "/menu/700", NotFoundError("404"))
            for d in ("2026-11-24", "2026-11-25", "2026-11-26"):
                _, st = run_chain(crawl.crawl_joyfull, broken, d)
                self.assertFalse(st["joyfull"]["list_ok"])
            self.assertTrue(all(p["status"] == "on_sale" for p in crawl.load_chain_products("joyfull")))

    def test_recorded_name_follows_list_display(self):
        with TempData():
            run_chain(crawl.crawl_joyfull, joyfull_site(), "2026-11-23")
            p = helpers.prod("joyfull", "527")
            p["name"] = "「幻のコショウのチキン竜田」"  # かぎかっこ付きで記録されていた既存データの想定
            crawl.save_product("joyfull", p)
            run_chain(crawl.crawl_joyfull, joyfull_site(), "2026-11-24")
            self.assertEqual(helpers.prod("joyfull", "527")["name"], "幻のコショウのチキン竜田")

    def test_second_run_skips_detail_pages_of_known_products(self):
        with TempData():
            site = joyfull_site()
            run_chain(crawl.crawl_joyfull, site, "2026-11-23")
            site.calls.clear()
            _, st = run_chain(crawl.crawl_joyfull, site, "2026-11-24")
            self.assertTrue(st["joyfull"]["list_ok"])
            for pid in ("502", "527", "602"):
                self.assertNotIn(JOYFULL + f"/menu/{pid}", site.calls)
            # 2回目は robots・一覧・定番カテゴリ一覧7(newsは開始日が全件そろっているので呼ばれない)だけ
            self.assertLessEqual(len(site.calls), 10)

    def test_declared_count_mismatch_is_incomplete(self):
        with TempData():
            site = joyfull_site()
            site.set(JF_LIST, S.joyfull_list(JOYFULL_ITEMS).replace("￥939", "価格は店頭で"))
            _, st = run_chain(crawl.crawl_joyfull, site, "2026-11-23")
            self.assertFalse(st["joyfull"]["list_ok"])
            self.assertEqual(ids("joyfull"), ["502", "602"])  # 取れた分は記録される

    def test_list_structure_change_is_list_failed(self):
        with TempData():
            site = joyfull_site()
            site.set(JF_LIST, "<html>変わった</html>")
            _, st = run_chain(crawl.crawl_joyfull, site, "2026-11-23")
            self.assertFalse(st["joyfull"]["list_ok"])
            self.assertEqual(ids("joyfull"), [])

    def test_blocked_stops_without_workaround(self):
        with TempData():
            site = joyfull_site()
            site.set(JOYFULL + "/menu/527", BlockedError("HTTP 403"))
            _, st = run_chain(crawl.crawl_joyfull, site, "2026-11-23")
            self.assertTrue(st["joyfull"]["blocked"])
            self.assertFalse(st["joyfull"]["list_ok"])

    def test_robots_disallow_skips(self):
        with TempData():
            site = joyfull_site()
            site.set(JOYFULL + "/robots.txt", "User-agent: *\nDisallow: /menu\n")
            run_chain(crawl.crawl_joyfull, site, "2026-11-23")
            self.assertEqual(ids("joyfull"), [])
            self.assertNotIn(JF_LIST, site.calls)

    def test_burst_guard_holds_a_restructure_but_allows_a_real_fair(self):
        with TempData():
            run_chain(crawl.crawl_joyfull, joyfull_site(), "2026-11-23")  # baseline: 3件
            # 本物の新フェア: 新規3件(一覧6件の閾値4以下)は記録される(本番サイズの確認は test_guards.py)
            ten = [(700 + i, f"新作テスト{i}", 500, 550) for i in range(3)]
            fairs = {**JOYFULL_FAIRS, **{700 + i: "新フェア" for i in range(3)}}
            _, st = run_chain(crawl.crawl_joyfull, joyfull_site(items=JOYFULL_ITEMS + ten, fairs=fairs), "2026-11-24")
            self.assertEqual(st["joyfull"]["new_products"], 3)
            # 全件のIDが変わる構造変更(新規25件 > 閾値17)は保留
            many = [(800 + i, f"別テスト{i}", 500, 550) for i in range(25)]
            many_fairs = {800 + i: "別フェア" for i in range(25)}
            pend, st = run_chain(crawl.crawl_joyfull, joyfull_site(items=many, fairs=many_fairs), "2026-11-25")
            self.assertEqual(st["joyfull"]["new_products"], 0)
            self.assertFalse(st["joyfull"]["list_ok"])
            self.assertEqual(pend["joyfull"]["_suspected_restructure"]["threshold"], 17)


class TestTouchSeen(unittest.TestCase):
    def new_prod(self, **kw):
        p = crawl.base_product("dennys", "1", "テスト", "2026-11-03T07:00:00+09:00", "2026-11-03")
        crawl.set_initial_price(p, 500, None, "2026-11-03")
        p.update(kw)
        return p

    def test_price_history_only_on_change(self):
        p = self.new_prod()
        crawl.touch_seen(p, 500, None, "2026-11-04")
        self.assertEqual(len(p["price_history"]), 1)
        crawl.touch_seen(p, 550, None, "2026-11-05")
        self.assertEqual(p["price_history"][-1], {"date": "2026-11-05", "price": 550})
        crawl.touch_seen(p, None, None, "2026-11-06")
        self.assertEqual(p["price"], 550)

    def test_missing_counts_reset_when_back(self):
        p = self.new_prod(missed_runs=1, last_miss_date="2026-11-04")
        crawl.touch_seen(p, 500, None, "2026-11-05")
        self.assertEqual((p["missed_runs"], p["last_miss_date"]), (0, None))


class TestRatioGuard(unittest.TestCase):
    def test_sudden_drop_is_ignored_for_two_days_then_accepted(self):
        with TempData():
            self.assertTrue(crawl.ratio_ok("dennys", 20, "2026-11-01"))
            self.assertFalse(crawl.ratio_ok("dennys", 5, "2026-11-02"))
            self.assertFalse(crawl.ratio_ok("dennys", 5, "2026-11-02"))
            self.assertFalse(crawl.ratio_ok("dennys", 5, "2026-11-03"))
            self.assertTrue(crawl.ratio_ok("dennys", 5, "2026-11-04"))

    def test_small_lists_are_exempt(self):
        with TempData():
            self.assertTrue(crawl.ratio_ok("jonathan", 6, "2026-11-01"))
            self.assertTrue(crawl.ratio_ok("jonathan", 2, "2026-11-02"))


class TestHealthAndSummary(unittest.TestCase):
    def test_streak_counts_days_and_resets(self):
        pending = {}
        bad = {"dennys": {**crawl.new_stats(), "list_ok": False}}
        self.assertEqual(crawl.update_health(pending, bad, "2026-11-01"), {"dennys": 1})
        self.assertEqual(crawl.update_health(pending, bad, "2026-11-01"), {"dennys": 1})
        self.assertEqual(crawl.update_health(pending, bad, "2026-11-02"), {"dennys": 2})
        ok = {"dennys": {**crawl.new_stats(), "list_ok": True}}
        crawl.update_health(pending, ok, "2026-11-03")
        self.assertNotIn("_health", pending)

    def test_run_summary_written(self):
        with TempData() as base:
            run_chain(crawl.crawl_dennys, dennys_site(), "2026-11-23")
            stats = {}
            crawl.crawl_dennys(dennys_site(), {}, stats, "2026-11-23")
            crawl.save_run_summary(stats, {})
            data = json.loads((base / "run_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(data["new"]["dennys"], 0)
            self.assertEqual(data["list_failed"], [])

    def test_main_rejects_unknown_chain(self):
        self.assertEqual(crawl.main(["starbucks"]), 2)
        self.assertEqual(sorted(crawl.CRAWLERS), ["bigboy", "cocos", "dennys", "jollypasta", "jonathan", "joyfull", "steakdon"])

    def test_one_chain_exception_does_not_stop_the_other(self):
        def boom(getter, pending, stats, today=None):
            raise RuntimeError("boom")

        with TempData():
            site = dennys_site()
            site.counts = {}
            with mock.patch.object(crawl, "Getter", return_value=site), \
                 mock.patch.dict(crawl.CRAWLERS, {"jonathan": boom}):
                import io, contextlib
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    crawl.main([])
            summary = json.loads(crawl.RUN_SUMMARY.read_text(encoding="utf-8"))
            self.assertEqual(summary["errors"], ["jonathan"])
            self.assertEqual(len(ids("dennys")), 5)


if __name__ == "__main__":
    unittest.main()


class TestSteakdonCrawl(unittest.TestCase):
    def test_first_run_records_all_items_with_facts_only(self):
        with TempData():
            site = steakdon_site()
            _, st = run_chain(crawl.crawl_steakdon, site, "2026-11-23")
            self.assertTrue(st["steakdon"]["list_ok"])
            self.assertEqual(ids("steakdon"), ["1635", "1636", "1638"])
            p = helpers.prod("steakdon", "1636")
            self.assertEqual((p["name"], p["price"], p["price_max"], p["price_excl_tax"]),
                             ("黒毛和牛ステーキ", 3278, 4818, 2980))
            self.assertEqual(p["price_variants"], [
                {"label": "100g", "price": 3278}, {"label": "150g", "price": 3938}, {"label": "200g", "price": 4818}])
            self.assertEqual(p["fair"], "フェアメニュー")
            self.assertEqual(p["official_url"], SD + "/fmenu_detail.html?fmenu_item_id=1636")
            self.assertEqual(p["stores_note"], "※店舗限定")
            self.assertEqual(p["price_history"], [{"date": "2026-11-23", "price": 3278, "price_max": 4818}])
            single = helpers.prod("steakdon", "1638")
            self.assertEqual((single["price"], single["price_max"], single["price_variants"]), (429, None, None))
            self.assertIsNone(single["stores_note"])

    def test_unreadable_price_run_does_not_end_the_product(self):
        with TempData():
            run_chain(crawl.crawl_steakdon, steakdon_site(), "2026-11-23")
            bad = [("1636", "黒毛和牛ステーキ", "時価")] + list(S.STEAKDON_ITEMS[1:])
            run_chain(crawl.crawl_steakdon, steakdon_site(items=bad), "2026-11-24")
            run_chain(crawl.crawl_steakdon, steakdon_site(items=bad), "2026-11-25")
            p = helpers.prod("steakdon", "1636")
            self.assertEqual(p["status"], "on_sale")
            self.assertIsNone(p.get("ended_observed_at"))

    def test_no_description_or_image_keys_are_saved(self):
        with TempData():
            run_chain(crawl.crawl_steakdon, steakdon_site(), "2026-11-23")
            for p in crawl.load_chain_products("steakdon"):
                blob = json.dumps(p, ensure_ascii=False)
                for k in ("image", "photo", "description", "lead", "nutrition", "allergen"):
                    self.assertNotIn(k, blob)

    def test_requests_within_limit_and_detail_pages_are_not_fetched(self):
        with TempData():
            site = steakdon_site()
            run_chain(crawl.crawl_steakdon, site, "2026-11-23")
            self.assertLessEqual(len(site.calls), crawl.CONFIG["max_requests_per_run"]["steakdon"])
            self.assertEqual(len(site.calls), 11)  # robots + フェア + 定番カテゴリ8 + ニュース一覧
            self.assertFalse(any("fmenu_detail" in u for u in site.calls))
            self.assertFalse(any("campaign_fair" in u for u in site.calls))

    def test_regular_recorded_as_teiban_with_category_title(self):
        with TempData():
            regular = {13: ("ハンバーグ", [("2001", "定番ハンバーグ", "1,000円（税込1,100円）")]),
                       18: ("デザート", [("2002", "定番プリン", "300円（税込330円）")])}
            run_chain(crawl.crawl_steakdon, steakdon_site(regular=regular), "2026-11-23")
            self.assertEqual(len(ids("steakdon")), 5)  # フェア3件+定番2件
            p = helpers.prod("steakdon", "2001")
            self.assertEqual(p["limited_kind"], "定番")
            self.assertEqual(p["fair"], "ハンバーグ")
            self.assertEqual(p["price"], 1100)
            self.assertIsNone(p["launch_date"])
            self.assertEqual(p["source_list"], ["www.steak-don.jp/fmenu_list.html?fmenu_categ_id=13"])
            self.assertEqual(helpers.prod("steakdon", "2002")["fair"], "デザート")

    def test_regular_category_title_drops_time_note(self):
        # 見出しの「17時まで実施！」のような注記は、カテゴリ名として記録しない
        with TempData():
            regular = {17: ("ランチメニュー 17時まで実施！", [("2003", "ランチステーキ", "1,000円（税込1,100円）")])}
            run_chain(crawl.crawl_steakdon, steakdon_site(regular=regular), "2026-11-23")
            self.assertEqual(helpers.prod("steakdon", "2003")["fair"], "ランチメニュー")

    def test_regular_new_items_are_capped_per_run(self):
        many = [(str(3000 + i), f"定番{i}", "1,000円（税込1,100円）") for i in range(20)]
        with TempData():
            site = steakdon_site(regular={13: ("ハンバーグ", many)})
            run_chain(crawl.crawl_steakdon, site, "2026-11-23")
            # フェア3件(全て新規)+定番12件(上限15-新規フェア3)
            self.assertEqual(len(ids("steakdon")), 15)
            run_chain(crawl.crawl_steakdon, site, "2026-11-24")
            self.assertEqual(len(ids("steakdon")), 23)  # 残りの定番8件が入る

    def test_regular_category_failure_blocks_end_judgment(self):
        with TempData():
            regular = {13: ("ハンバーグ", [("2001", "定番ハンバーグ", "1,000円（税込1,100円）")])}
            run_chain(crawl.crawl_steakdon, steakdon_site(regular=regular), "2026-11-23")
            broken = steakdon_site(regular=regular)
            broken.set(SD + "/fmenu_list.html?fmenu_categ_id=13", RuntimeError("timeout"))
            for d in ("2026-11-24", "2026-11-25"):
                _, st = run_chain(crawl.crawl_steakdon, broken, d)
                self.assertFalse(st["steakdon"]["list_ok"])
            self.assertEqual(helpers.prod("steakdon", "2001")["status"], "on_sale")

    def test_recorded_regular_category_turning_empty_stops_end_judgment(self):
        # 見出し・枠は残ったまま商品が0件(skipped も0件)になった回。記録済みの定番があるカテゴリが
        # 0件になったら、崩れの疑いとして終了判定をしない。他のカテゴリは読めている
        r13 = ("ハンバーグ", [("2001", "定番ハンバーグ", "1,000円（税込1,100円）")])
        r15 = ("サイドディッシュ＆サラダ", [("2002", "定番サラダ", "500円（税込550円）")])
        with TempData():
            run_chain(crawl.crawl_steakdon, steakdon_site(regular={13: r13, 15: r15}), "2026-11-23")
            day2 = steakdon_site(regular={13: ("ハンバーグ", []), 15: r15})
            for d in ("2026-11-24", "2026-11-25", "2026-11-26"):
                _, st = run_chain(crawl.crawl_steakdon, day2, d)
                self.assertFalse(st["steakdon"]["list_ok"])
            for pid in ("2001", "2002"):
                p = helpers.prod("steakdon", pid)
                self.assertEqual((p["status"], p["missed_runs"]), ("on_sale", 0))
            _, st = run_chain(crawl.crawl_steakdon, steakdon_site(regular={13: r13, 15: r15}), "2026-11-27")
            self.assertTrue(st["steakdon"]["list_ok"])

    def test_regular_ends_normally_when_only_one_item_disappears_from_its_category(self):
        with TempData():
            both = ("ハンバーグ", [("2001", "定番ハンバーグ", "1,000円（税込1,100円）"),
                                 ("2002", "定番ステーキ", "1,500円（税込1,650円）")])
            run_chain(crawl.crawl_steakdon, steakdon_site(regular={13: both}), "2026-11-23")
            day2 = steakdon_site(regular={13: ("ハンバーグ", [both[1][1]])})
            _, st = run_chain(crawl.crawl_steakdon, day2, "2026-11-24")
            self.assertTrue(st["steakdon"]["list_ok"])
            run_chain(crawl.crawl_steakdon, day2, "2026-11-25")
            self.assertEqual(helpers.prod("steakdon", "2001")["status"], "ended")

    def test_all_regular_categories_empty_only_protects_regulars(self):
        with TempData():
            regular = {13: ("ハンバーグ", [("2001", "定番ハンバーグ", "1,000円（税込1,100円）")])}
            run_chain(crawl.crawl_steakdon, steakdon_site(regular=regular), "2026-11-23")
            _, st = run_chain(crawl.crawl_steakdon, steakdon_site(), "2026-11-24")
            self.assertTrue(st["steakdon"]["list_ok"])
            self.assertEqual(helpers.prod("steakdon", "2001")["missed_runs"], 0)

    def test_regular_unreadable_items_only_block_when_recorded(self):
        with TempData():
            # 価格が読めない未記録の商品(ドレッシング等)があっても、終了判定は止めない
            regular = {15: ("サイドディッシュ＆サラダ", [
                ("2001", "定番サラダ", "500円（税込550円）"),
                ("2002", "シーザードレッシング", ""),
            ])}
            _, st = run_chain(crawl.crawl_steakdon, steakdon_site(regular=regular), "2026-11-23")
            self.assertTrue(st["steakdon"]["list_ok"])
            self.assertIn("2001", ids("steakdon"))
            self.assertNotIn("2002", ids("steakdon"))
            # 記録済みの商品が読めなくなったら、消えたのと区別がつかないので終了判定を止める
            regular2 = {15: ("サイドディッシュ＆サラダ", [("2001", "定番サラダ", "")])}
            _, st = run_chain(crawl.crawl_steakdon, steakdon_site(regular=regular2), "2026-11-24")
            self.assertFalse(st["steakdon"]["list_ok"])
            self.assertEqual(helpers.prod("steakdon", "2001")["status"], "on_sale")

    def test_launch_date_from_news_by_product_name(self):
        with TempData():
            news = [("2026年09月09日", 2001, "「モンブランパフェ」9月17日（木）より販売開始")]
            run_chain(crawl.crawl_steakdon, steakdon_site(news=news), "2026-11-23")
            p = helpers.prod("steakdon", "1638")
            self.assertEqual((p["launch_date"], p["launch_date_source"]), ("2026-09-17", "official_news"))
            self.assertEqual(p["news_url"], SD + "/news_detail.html?num=2001")
            # 見出しに商品名の出ないフェア記事(マロンスイーツフェア)では結びつかない
            self.assertIsNone(helpers.prod("steakdon", "1635")["launch_date"])

    def test_fair_name_only_news_leaves_recording_start(self):
        with TempData():
            run_chain(crawl.crawl_steakdon, steakdon_site(), "2026-11-23")
            self.assertTrue(all(p["launch_date"] is None for p in crawl.load_chain_products("steakdon")))

    def test_news_failure_does_not_stop_recording(self):
        with TempData():
            site = steakdon_site()
            site.set(SD_NEWS, RuntimeError("timeout"))
            _, st = run_chain(crawl.crawl_steakdon, site, "2026-11-23")
            self.assertEqual(len(ids("steakdon")), 3)
            self.assertTrue(st["steakdon"]["list_ok"])

    def test_ended_after_two_misses_on_different_days(self):
        with TempData():
            run_chain(crawl.crawl_steakdon, steakdon_site(), "2026-11-23")
            fewer = steakdon_site(items=S.STEAKDON_ITEMS[:2])
            run_chain(crawl.crawl_steakdon, fewer, "2026-11-24")
            p = helpers.prod("steakdon", "1638")
            self.assertEqual((p["status"], p["missed_runs"]), ("on_sale", 1))
            run_chain(crawl.crawl_steakdon, fewer, "2026-11-25")
            p = helpers.prod("steakdon", "1638")
            self.assertEqual((p["status"], p["ended_observed_at"]), ("ended", "2026-11-25"))

    def test_price_change_is_recorded(self):
        with TempData():
            run_chain(crawl.crawl_steakdon, steakdon_site(), "2026-11-23")
            changed = [("1638", "モンブランパフェ", "450円（税込495円）") if i[0] == "1638" else i
                       for i in S.STEAKDON_ITEMS]
            run_chain(crawl.crawl_steakdon, steakdon_site(items=changed), "2026-11-24")
            p = helpers.prod("steakdon", "1638")
            self.assertEqual(p["price"], 495)
            self.assertEqual(p["price_history"][-1], {"date": "2026-11-24", "price": 495})

    def test_list_without_price_is_incomplete_and_nothing_ends(self):
        with TempData():
            run_chain(crawl.crawl_steakdon, steakdon_site(), "2026-11-23")
            broken = steakdon_site(items=[("3000", "価格が画像だけ", "画像のみ")])
            for d in ("2026-11-24", "2026-11-25", "2026-11-26"):
                _, st = run_chain(crawl.crawl_steakdon, broken, d)
                self.assertFalse(st["steakdon"]["list_ok"])
            self.assertTrue(all(p["status"] == "on_sale" for p in crawl.load_chain_products("steakdon")))

    def test_structure_change_is_list_failed(self):
        with TempData():
            site = steakdon_site()
            site.set(SD_LIST, "<html>構造が変わった</html>")
            _, st = run_chain(crawl.crawl_steakdon, site, "2026-11-23")
            self.assertFalse(st["steakdon"]["list_ok"])
            self.assertEqual(ids("steakdon"), [])

    def test_blocked_stops_without_workaround(self):
        with TempData():
            site = steakdon_site()
            site.set(SD_LIST, BlockedError("HTTP 403"))
            _, st = run_chain(crawl.crawl_steakdon, site, "2026-11-23")
            self.assertTrue(st["steakdon"]["blocked"])
            self.assertFalse(st["steakdon"]["list_ok"])

    def test_robots_disallow_skips(self):
        with TempData():
            site = steakdon_site()
            site.set(SD + "/robots.txt", "User-agent: *\nDisallow: /fmenu_list.html\n")
            run_chain(crawl.crawl_steakdon, site, "2026-11-23")
            self.assertEqual(ids("steakdon"), [])
            self.assertNotIn(SD_LIST, site.calls)

    def test_burst_guard_holds_a_restructure(self):
        with TempData():
            run_chain(crawl.crawl_steakdon, steakdon_site(), "2026-11-23")  # baseline: 3件
            many = [(str(5000 + i), f"全く別の新作{i}", "500円（税込550円）") for i in range(20)]
            pend, st = run_chain(crawl.crawl_steakdon, steakdon_site(items=many), "2026-11-24")
            self.assertEqual(st["steakdon"]["new_products"], 0)
            self.assertFalse(st["steakdon"]["list_ok"])
            self.assertEqual(pend["steakdon"]["_suspected_restructure"]["threshold"], 14)  # 一覧20件の7割


class TestJollypastaCrawl(unittest.TestCase):
    def test_first_run_records_season_and_fair_items_with_facts_only(self):
        with TempData():
            site = jollypasta_site()
            _, st = run_chain(crawl.crawl_jollypasta, site, "2026-11-25")
            self.assertTrue(st["jollypasta"]["list_ok"])
            # 季節のおすすめ(価格あり3件)+ フェア記事で名前が挙がったドルチェ1件 + 定番の前菜1件(定番として記録)
            self.assertEqual(ids("jollypasta"), ["appetizer-a_teiban", "dolce-d_applepie",
                                                 "season-r_oyster_ajillo",
                                                 "season-r_oyster_butter", "season-r_soup_oystercream"])
            reg = helpers.prod("jollypasta", "appetizer-a_teiban")
            self.assertEqual(reg["limited_kind"], "定番")
            self.assertEqual(reg["fair"], "前菜")
            self.assertIsNone(reg["launch_date"])
            p = helpers.prod("jollypasta", "season-r_soup_oystercream")
            self.assertEqual((p["name"], p["price"], p["price_excl_tax"]),
                             ("～スープパスタ～ 牡蠣と彩り野菜のクリームスープパスタ", 1639, 1490))
            self.assertEqual(p["fair"], "窯焼きチーズパスタフェア")
            self.assertEqual(p["limited_kind"], "フェア")
            self.assertIsNone(p["category"])
            self.assertIsNone(p["planned_end_text"])
            self.assertIsNone(p["price_max"])
            self.assertEqual(p["official_url"], JP + "/menu/season/r_soup_oystercream.html")
            self.assertEqual(p["source_list"], ["www.jolly-pasta.co.jp/json/jp_menu.json"])
            self.assertEqual((p["launch_date"], p["launch_date_source"]), ("2026-12-01", "official_news"))
            self.assertEqual(p["news_url"], JP_CHEESE)
            blob = json.dumps(p, ensure_ascii=False)
            for k in ("説明文は読まない", "999kcal", "image", "photo", "description", "nutrition", "allergen"):
                self.assertNotIn(k, blob)

    def test_cross_category_fair_item_gets_launch_date(self):
        with TempData():
            run_chain(crawl.crawl_jollypasta, jollypasta_site(), "2026-11-25")
            p = helpers.prod("jollypasta", "dolce-d_applepie")
            self.assertEqual(p["fair"], "リンゴのドルチェフェア")
            self.assertEqual((p["launch_date"], p["launch_date_source"]), ("2026-11-10", "official_news"))
            self.assertEqual(p["news_url"], JP_APPLE)

    def test_continued_sales_mention_does_not_set_launch_date(self):
        # 牡蠣とほうれん草のバターソテーは、チーズパスタフェアの記事では「引き続き販売」の文でしか
        # 名前が出ない。新しいフェアの開始日(12月1日)が付いてはいけない
        with TempData():
            run_chain(crawl.crawl_jollypasta, jollypasta_site(), "2026-11-25")
            p = helpers.prod("jollypasta", "season-r_oyster_butter")
            self.assertIsNone(p["launch_date"])
            self.assertEqual(p["fair"], "季節のおすすめ")  # フェア記事で特定できない季節商品の仮置き

    def test_regular_sweep_skipped_when_fair_articles_unreadable(self):
        # フェア記事が読めない回は、記事で名前が挙がるはずの商品を定番として記録しない
        with TempData():
            site = jollypasta_site()
            site.set(JP_CHEESE, RuntimeError("timeout"))
            site.set(JP_APPLE, RuntimeError("timeout"))
            run_chain(crawl.crawl_jollypasta, site, "2026-11-25")
            self.assertEqual(ids("jollypasta"), ["season-r_oyster_ajillo", "season-r_oyster_butter",
                                                 "season-r_soup_oystercream"])

    def test_regular_sweep_skipped_when_news_index_reads_zero_rows(self):
        # ニュース一覧のページ構造が崩れて1行も読めない回(パーサは空のリストを返す)は、
        # 「フェア記事が0件」と区別がつかない。記事で名前が挙がるはずのドルチェ等を定番として
        # 記録しないよう、定番の拾い上げをしない
        with TempData():
            site = jollypasta_site(news=[])
            _, st = run_chain(crawl.crawl_jollypasta, site, "2026-11-25")
            self.assertTrue(st["jollypasta"]["list_ok"])
            self.assertEqual(ids("jollypasta"), ["season-r_oyster_ajillo", "season-r_oyster_butter",
                                                 "season-r_soup_oystercream"])
            # 構造が戻った翌日に、フェア商品はフェアとして・定番は定番として記録される
            run_chain(crawl.crawl_jollypasta, jollypasta_site(), "2026-11-26")
            self.assertEqual(helpers.prod("jollypasta", "dolce-d_applepie")["limited_kind"], "フェア")
            self.assertEqual(helpers.prod("jollypasta", "appetizer-a_teiban")["limited_kind"], "定番")

    def test_regular_sweep_runs_when_news_index_has_rows_but_no_fair_article(self):
        # 一覧は読めていて、フェアの記事が本当に無い回は、従来どおり定番を拾い上げる
        with TempData():
            news = [("2026.11.20", "/info/info/20261120.html", "お知らせ", "年末年始の営業時間について")]
            run_chain(crawl.crawl_jollypasta, jollypasta_site(news=news), "2026-11-25")
            self.assertEqual(helpers.prod("jollypasta", "appetizer-a_teiban")["limited_kind"], "定番")

    def test_regular_ends_after_disappearing_from_json(self):
        # 定番がそろったあとは、JSONから消えた定番は通常どおり終了判定される
        with TempData():
            run_chain(crawl.crawl_jollypasta, jollypasta_site(), "2026-11-25")
            menu2 = {k: list(v) for k, v in S.JOLLYPASTA_MENU.items()}
            menu2["前菜"] = [r for r in menu2["前菜"] if "a_teiban" not in r["詳細URL"]]
            run_chain(crawl.crawl_jollypasta, jollypasta_site(menu=menu2), "2026-11-26")
            p = helpers.prod("jollypasta", "appetizer-a_teiban")
            self.assertEqual((p["status"], p["missed_runs"]), ("on_sale", 1))
            run_chain(crawl.crawl_jollypasta, jollypasta_site(menu=menu2), "2026-11-27")
            p = helpers.prod("jollypasta", "appetizer-a_teiban")
            self.assertEqual((p["status"], p["ended_observed_at"]), ("ended", "2026-11-27"))

    def test_regular_protected_when_nonseason_json_is_empty(self):
        # 季節カテゴリの外の商品がJSONから丸ごと消えた回は、定番を終了判定から守る
        with TempData():
            run_chain(crawl.crawl_jollypasta, jollypasta_site(), "2026-11-25")
            menu2 = {"季節のおすすめ": list(S.JOLLYPASTA_MENU["季節のおすすめ"])}
            run_chain(crawl.crawl_jollypasta, jollypasta_site(menu=menu2), "2026-11-26")
            p = helpers.prod("jollypasta", "appetizer-a_teiban")
            self.assertEqual((p["status"], p["missed_runs"]), ("on_sale", 0))

    def test_regular_promoted_to_fair_when_quoted_later(self):
        # 記事より先にJSONに載って定番として記録した商品が、後からフェア記事で
        # 「」で名前が挙がったら、フェアに切り替わって開始日も付く
        with TempData():
            menu = {k: list(v) for k, v in S.JOLLYPASTA_MENU.items()}
            menu["ドルチェ"] = menu["ドルチェ"] + [
                {"名称": "パンナコッタ", "金額": "490円(税込539円)",
                 "詳細URL": "/menu/dolce/d_panna_cotta.html", "カテゴリ": "ドルチェ"}]
            site = jollypasta_site(menu=menu)
            site.set(JP_APPLE, S.jollypasta_news_article(
                date="2026.11.04", title="11月10日(火)「リンゴのドルチェフェア」が始まります！",
                body="11月10日（火）より「リンゴのドルチェフェア」がスタート！"
                     "定番のパンナコッタも一緒にお楽しみいただけます。"))
            run_chain(crawl.crawl_jollypasta, site, "2026-11-25")
            p = helpers.prod("jollypasta", "dolce-d_panna_cotta")
            self.assertEqual((p["limited_kind"], p["fair"]), ("定番", "ドルチェ"))
            site.set(JP_APPLE, S.jollypasta_news_article(
                date="2026.11.04", title="11月10日(火)「リンゴのドルチェフェア」が始まります！",
                body="11月10日（火）より「リンゴのドルチェフェア」がスタート！"
                     "★「パンナコッタ」も対象です。"))
            run_chain(crawl.crawl_jollypasta, site, "2026-11-26")
            p = helpers.prod("jollypasta", "dolce-d_panna_cotta")
            self.assertEqual((p["limited_kind"], p["fair"]), ("フェア", "リンゴのドルチェフェア"))
            self.assertEqual(p["launch_date"], "2026-11-10")

    def test_regular_new_items_are_capped_per_run(self):
        with TempData():
            menu = {k: list(v) for k, v in S.JOLLYPASTA_MENU.items()}
            menu["前菜"] = menu["前菜"] + [
                {"名称": f"定番メニュー{i}", "金額": "490円(税込539円)",
                 "詳細URL": f"/menu/appetizer/a_reg{i}.html", "カテゴリ": "前菜"}
                for i in range(25)]
            site = jollypasta_site(menu=menu)
            run_chain(crawl.crawl_jollypasta, site, "2026-11-25")
            # 定番の候補は26件(定番の前菜+追加25件)。上限は20-新規フェア4件=16件
            regs = [p for p in crawl.load_chain_products("jollypasta") if p["limited_kind"] == "定番"]
            self.assertEqual(len(regs), 16)
            run_chain(crawl.crawl_jollypasta, site, "2026-11-26")
            regs = [p for p in crawl.load_chain_products("jollypasta") if p["limited_kind"] == "定番"]
            self.assertEqual(len(regs), 26)  # 定番の前菜+25件がそろう

    def test_abbreviated_name_gets_recording_start(self):
        # 牡蠣のアヒージョは記事本文で略記される想定(フィクスチャでは名前自体が出ない)。開始日は取れない
        with TempData():
            run_chain(crawl.crawl_jollypasta, jollypasta_site(), "2026-11-25")
            p = helpers.prod("jollypasta", "season-r_oyster_ajillo")
            self.assertIsNone(p["launch_date"])
            self.assertEqual(p["fair"], "季節のおすすめ")

    def test_oldest_article_wins_for_launch_date(self):
        # 同じ商品が古いフェア記事と新しいフェア記事の両方に名前が出るときは、古い記事の開始日を使う
        with TempData():
            site = jollypasta_site()
            soup = JP + "/info/menu/20261027.html"
            site.set(JP_INFO, S.jollypasta_news_index([
                ("2026.11.24", "/info/menu/20261124.html", "メニュー", "12月1日(火)「窯焼きチーズパスタフェア」が始まります！"),
                ("2026.10.27", "/info/menu/20261027.html", "メニュー", "11月3日(火)「あったかスープパスタフェア」が始まります！"),
            ]))
            site.set(JP_CHEESE, S.jollypasta_news_article(body="★「牡蠣とほうれん草のバターソテー」"))
            site.set(soup, S.jollypasta_news_article(
                date="2026.10.27", title="11月3日(火)「あったかスープパスタフェア」が始まります！",
                body="★「牡蠣とほうれん草のバターソテー」"))
            run_chain(crawl.crawl_jollypasta, site, "2026-11-25")
            p = helpers.prod("jollypasta", "season-r_oyster_butter")
            self.assertEqual(p["launch_date"], "2026-11-03")
            self.assertEqual(p["fair"], "あったかスープパスタフェア")
            self.assertEqual(p["news_url"], soup)

    def test_requests_within_limit(self):
        with TempData():
            site = jollypasta_site()
            run_chain(crawl.crawl_jollypasta, site, "2026-11-25")
            self.assertLessEqual(len(site.calls), crawl.CONFIG["max_requests_per_run"]["jollypasta"])
            self.assertEqual(len(site.calls), 5)  # robots + JSON + ニュース一覧 + フェア記事2本

    def test_ended_after_two_misses_on_different_days(self):
        with TempData():
            run_chain(crawl.crawl_jollypasta, jollypasta_site(), "2026-11-25")
            menu2 = {k: [r for r in v if r["詳細URL"] != "/menu/dolce/d_applepie.html"]
                     for k, v in S.JOLLYPASTA_MENU.items()}
            run_chain(crawl.crawl_jollypasta, jollypasta_site(menu=menu2), "2026-11-26")
            p = helpers.prod("jollypasta", "dolce-d_applepie")
            self.assertEqual((p["status"], p["missed_runs"]), ("on_sale", 1))
            run_chain(crawl.crawl_jollypasta, jollypasta_site(menu=menu2), "2026-11-27")
            p = helpers.prod("jollypasta", "dolce-d_applepie")
            self.assertEqual((p["status"], p["ended_observed_at"]), ("ended", "2026-11-27"))

    def test_season_without_any_price_is_incomplete(self):
        with TempData():
            menu = {"季節のおすすめ": [
                {"名称": "価格の無い季節商品", "金額": None, "詳細URL": "/menu/season/x.html",
                 "カテゴリ": "季節のおすすめ"}]}
            _, st = run_chain(crawl.crawl_jollypasta, jollypasta_site(menu=menu), "2026-11-25")
            self.assertFalse(st["jollypasta"]["list_ok"])
            self.assertEqual(ids("jollypasta"), [])

    def test_missing_season_category_is_list_failed(self):
        with TempData():
            menu = {"前菜": [{"名称": "前菜だけ", "金額": "100円(税込110円)",
                              "詳細URL": "/menu/appetizer/a.html", "カテゴリ": "前菜"}]}
            _, st = run_chain(crawl.crawl_jollypasta, jollypasta_site(menu=menu), "2026-11-25")
            self.assertFalse(st["jollypasta"]["list_ok"])
            self.assertEqual(ids("jollypasta"), [])

    def test_blocked_stops_without_workaround(self):
        with TempData():
            site = jollypasta_site()
            site.blocked_hosts.add("jolly-pasta.co.jp")
            _, st = run_chain(crawl.crawl_jollypasta, site, "2026-11-25")
            self.assertTrue(st["jollypasta"]["blocked"])
            self.assertEqual(ids("jollypasta"), [])

    def test_robots_disallow_skips(self):
        with TempData():
            site = jollypasta_site()
            site.set(JP + "/robots.txt", "User-agent: *\nDisallow: /json/\n")
            run_chain(crawl.crawl_jollypasta, site, "2026-11-25")
            self.assertEqual(ids("jollypasta"), [])
            self.assertNotIn(JP_JSON, site.calls)

    def test_burst_guard_holds_a_restructure(self):
        with TempData():
            run_chain(crawl.crawl_jollypasta, jollypasta_site(), "2026-11-25")  # baseline: 4件
            many = {"季節のおすすめ": [
                {"名称": f"全く別の新作{i}", "金額": "500円(税込550円)",
                 "詳細URL": f"/menu/season/n{i}.html", "カテゴリ": "季節のおすすめ"}
                for i in range(25)]}
            pend, st = run_chain(crawl.crawl_jollypasta, jollypasta_site(menu=many), "2026-11-26")
            self.assertEqual(st["jollypasta"]["new_products"], 0)
            self.assertFalse(st["jollypasta"]["list_ok"])
            self.assertEqual(pend["jollypasta"]["_suspected_restructure"]["threshold"], 17)

    def test_plain_name_in_description_is_not_picked_up(self):
        # フェア記事の説明文の中で定番の名前(パンナコッタ)が出ても、記録対象②では拾わない。
        # フェア商品名は本文で「」で囲まれるが、説明文中の一般名は囲まれない。
        # 全文照合だった頃は定番のパンナコッタがリンゴのドルチェフェアの商品として記録され、
        # 定番はJSONから消えないため③のルールで終了もしない不具合があった(レビュー指摘)
        with TempData():
            menu = {k: list(v) for k, v in S.JOLLYPASTA_MENU.items()}
            menu["ドルチェ"] = menu["ドルチェ"] + [
                {"名称": "パンナコッタ", "金額": "490円(税込539円)",
                 "詳細URL": "/menu/dolce/d_panna_cotta.html", "カテゴリ": "ドルチェ"}]
            site = jollypasta_site(menu=menu)
            site.set(JP_APPLE, S.jollypasta_news_article(
                date="2026.11.04", title="11月10日(火)「リンゴのドルチェフェア」が始まります！",
                body=("11月10日（火）より「リンゴのドルチェフェア」がスタート！"
                      "定番のパンナコッタも一緒にお楽しみいただけます。<br>"
                      "★「焼きリンゴとバニラアイスのパイ」")))
            run_chain(crawl.crawl_jollypasta, site, "2026-11-25")
            self.assertEqual(ids("jollypasta"), ["appetizer-a_teiban", "dolce-d_applepie",
                                                 "dolce-d_panna_cotta", "season-r_oyster_ajillo",
                                                 "season-r_oyster_butter", "season-r_soup_oystercream"])
            # パンナコッタはフェア商品としては拾われない(定番として、開始日なしで記録される)
            panna = helpers.prod("jollypasta", "dolce-d_panna_cotta")
            self.assertEqual(panna["limited_kind"], "定番")
            self.assertEqual(panna["fair"], "ドルチェ")
            self.assertIsNone(panna["launch_date"])

    def test_placeholder_fair_does_not_overwrite_saved_fair(self):
        # フェア記事が一覧・取得上限の範囲から落ちた回でも、保存済みの具体的なフェア名は
        # 仮置きの「季節のおすすめ」に戻らない(レビュー指摘)
        with TempData():
            run_chain(crawl.crawl_jollypasta, jollypasta_site(), "2026-11-25")
            p = helpers.prod("jollypasta", "season-r_soup_oystercream")
            self.assertEqual(p["fair"], "窯焼きチーズパスタフェア")
            site = jollypasta_site(news=[("2026.11.20", "/info/info/20261120.html", "お知らせ",
                                          "年末年始の営業時間について")])
            run_chain(crawl.crawl_jollypasta, site, "2026-11-26")
            p = helpers.prod("jollypasta", "season-r_soup_oystercream")
            self.assertEqual(p["fair"], "窯焼きチーズパスタフェア")

    def test_news_failure_does_not_stop_recording(self):
        with TempData():
            site = jollypasta_site()
            site.set(JP_INFO, RuntimeError("timeout"))
            _, st = run_chain(crawl.crawl_jollypasta, site, "2026-11-25")
            self.assertTrue(st["jollypasta"]["list_ok"])
            self.assertEqual(ids("jollypasta"), ["season-r_oyster_ajillo", "season-r_oyster_butter",
                                                 "season-r_soup_oystercream"])
            self.assertTrue(all(p["launch_date"] is None for p in crawl.load_chain_products("jollypasta")))


