"""歯止め・見失い回数の修正(2026-12)のテスト。本番サイズ(デニーズ一覧140件・フェア20件、ジョナサン14件)の合成フィクスチャで、
ネットワーク不使用。実データの実績は README の「歯止め」を参照。"""
import unittest

import helpers
from helpers import DENNYS, TempData, run_chain
import crawl
import synth as S
from test_crawl import dennys_site, jonathan_site, D_OIMO, D_COLLAB

NO_NEWS = []
HAMBURG = "/menu/hamburg/"


def fair_items(prefix: str, n: int, name_prefix: str = "フェア商品") -> list:
    return [(f"{name_prefix}{prefix}{i}", 500 + i, 550 + i, f"/menu/{prefix}/item{i}/") for i in range(n)]


def prod_site(oimo, collab, regular_n=120, extra_regular=()):
    """本番サイズのデニーズ: フェア(oimo+collab)と定番 regular_n 件。"""
    regs = [(f"定番{i}", 800 + i, 880 + i, f"item{i}/") for i in range(regular_n)] + list(extra_regular)
    return dennys_site(oimo=oimo, collab=collab, news=NO_NEWS, regulars={HAMBURG: ("ハンバーグ", regs)})


def build_production_dennys():
    """フェア20件+定番120件=140件を記録済みにして、最終日(2026-12-01)の翌日を返す。"""
    oimo, collab = fair_items("a", 10), fair_items("b", 10)
    day = 1
    for d in range(1, 9):  # 定番は1回の新規が20件までなので、数日かけて全部記録する
        run_chain(crawl.crawl_dennys, prod_site(oimo, collab), f"2026-12-{d:02d}")
    assert len(crawl.load_chain_products("dennys")) == 140
    return oimo, collab


class TestMissingNeedsAnotherDay(unittest.TestCase):
    def seed(self, last_seen):
        p = crawl.base_product("cocos", "sardine", "テスト商品", "2026-12-04T07:00:00+09:00", last_seen)
        p["last_seen_at"] = last_seen
        crawl.save_product("cocos", p)

    def test_seen_and_lost_on_the_same_day_is_not_counted(self):
        with TempData():
            self.seed("2026-12-04")
            st = {}
            crawl.apply_missing("cocos", set(), "2026-12-04", st)  # 同じ日の2回目の実行で見失った
            p = helpers.prod("cocos", "sardine")
            self.assertEqual((p["status"], p["missed_runs"]), ("on_sale", 0))
            crawl.apply_missing("cocos", set(), "2026-12-05", st)  # 翌日1回目
            p = helpers.prod("cocos", "sardine")
            self.assertEqual((p["status"], p["missed_runs"]), ("on_sale", 1))
            crawl.apply_missing("cocos", set(), "2026-12-06", st)  # その翌日で終了
            p = helpers.prod("cocos", "sardine")
            self.assertEqual((p["status"], p["ended_observed_at"]), ("ended", "2026-12-06"))

    def test_seen_on_an_earlier_day_still_counts_as_before(self):
        with TempData():
            self.seed("2026-12-03")
            st = {}
            crawl.apply_missing("cocos", set(), "2026-12-04", st)
            self.assertEqual(helpers.prod("cocos", "sardine")["missed_runs"], 1)
            crawl.apply_missing("cocos", set(), "2026-12-04", st)  # 同じ日の再実行は1回のまま
            self.assertEqual(helpers.prod("cocos", "sardine")["missed_runs"], 1)
            crawl.apply_missing("cocos", set(), "2026-12-05", st)
            self.assertEqual(helpers.prod("cocos", "sardine")["status"], "ended")

    def test_end_to_end_with_two_runs_on_the_day_it_was_seen(self):
        with TempData():
            both = dennys_site(news=NO_NEWS)
            run_chain(crawl.crawl_dennys, both, "2026-12-04")
            only_one = dennys_site(oimo=crawl_fixture_oimo()[:1], news=NO_NEWS)
            lost = "dessert-sweet-potato-pudding"
            run_chain(crawl.crawl_dennys, only_one, "2026-12-04")  # 同じ日の2回目で2品が見えない
            self.assertEqual(helpers.prod("dennys", lost)["missed_runs"], 0)
            run_chain(crawl.crawl_dennys, only_one, "2026-12-05")
            p = helpers.prod("dennys", lost)
            self.assertEqual((p["status"], p["missed_runs"]), ("on_sale", 1))
            run_chain(crawl.crawl_dennys, only_one, "2026-12-06")
            self.assertEqual(helpers.prod("dennys", lost)["status"], "ended")


def crawl_fixture_oimo():
    import test_crawl
    return test_crawl.OIMO_ITEMS


def jonathan_14(prefix="新作", fair_n=9, dessert_n=5):
    fair = S.alt(*[(f"{prefix}フェア{i}", 600 + i, 660 + i) for i in range(fair_n)])
    dessert = S.alt(*[(f"{prefix}デザート{i}", 400 + i, 440 + i) for i in range(dessert_n)])
    return fair, dessert


class TestJonathanGuardAtProductionSize(unittest.TestCase):
    def test_threshold_is_below_the_list_size(self):
        self.assertEqual(crawl.burst_threshold("jonathan", 14), 9)

    def test_all_ids_changed_is_held(self):
        with TempData():
            f, d = jonathan_14("旧")
            _, st = run_chain(crawl.crawl_jonathan, jonathan_site(fair_alt=f, dessert_alt=d), "2026-12-01")
            self.assertEqual(st["jonathan"]["limited_seen"], 14)
            f2, d2 = jonathan_14("新")
            pend, st = run_chain(crawl.crawl_jonathan, jonathan_site(fair_alt=f2, dessert_alt=d2), "2026-12-02")
            self.assertEqual(st["jonathan"]["new_products"], 0)
            self.assertFalse(st["jonathan"]["list_ok"])
            self.assertEqual(pend["jonathan"]["_suspected_restructure"]["count"], 14)
            self.assertEqual(pend["jonathan"]["_suspected_restructure"]["threshold"], 9)
            self.assertEqual(len(crawl.load_chain_products("jonathan")), 14)
            self.assertTrue(all(p["status"] == "on_sale" and p["missed_runs"] == 0
                                for p in crawl.load_chain_products("jonathan")))

    def test_a_normal_day_with_a_few_new_items_is_recorded(self):
        with TempData():
            f, d = jonathan_14("旧")
            run_chain(crawl.crawl_jonathan, jonathan_site(fair_alt=f, dessert_alt=d), "2026-12-01")
            f2 = S.alt(*[(f"旧フェア{i}", 600 + i, 660 + i) for i in range(6)],
                       *[(f"増えた{i}", 700 + i, 770 + i) for i in range(3)])
            pend, st = run_chain(crawl.crawl_jonathan, jonathan_site(fair_alt=f2, dessert_alt=d), "2026-12-02")
            self.assertEqual(st["jonathan"]["new_products"], 3)
            self.assertNotIn("_suspected_restructure", pend["jonathan"])


class TestFairOnlyIdChange(unittest.TestCase):
    def test_production_baseline(self):
        with TempData():
            build_production_dennys()
            self.assertEqual(crawl.burst_threshold("dennys", 140), 84)

    def test_fair_ids_changing_while_regulars_stay_is_held(self):
        with TempData():
            build_production_dennys()
            # フェアだけ別のID体系になる(新規20件は一覧全体の閾値84を超えない=以前は素通りした)
            oimo2, collab2 = fair_items("x", 10), fair_items("y", 10)
            pend, st = run_chain(crawl.crawl_dennys, prod_site(oimo2, collab2), "2026-12-09")
            self.assertEqual(st["dennys"]["limited_seen"], 140)
            self.assertEqual(st["dennys"]["new_products"], 0)
            self.assertFalse(st["dennys"]["list_ok"])
            r = pend["dennys"]["_suspected_restructure"]
            self.assertEqual((r["reason"], r["count"], r["threshold"]), ("suspected_fair_id_change", 20, 14))
            self.assertEqual(len(crawl.load_chain_products("dennys")), 140)
            # 旧IDは終了にならない(翌日以降も保留が続く間は見失い回数も増えない)
            run_chain(crawl.crawl_dennys, prod_site(oimo2, collab2), "2026-12-10")
            old = [p for p in crawl.load_chain_products("dennys") if p["limited_kind"] == "フェア"]
            self.assertEqual(len(old), 20)
            self.assertTrue(all(p["status"] == "on_sale" and p["missed_runs"] == 0 for p in old))
            self.assertEqual(pend["dennys"]["_suspected_restructure"]["consecutive_days"], 1)

    def test_whole_fair_switch_is_held_two_days_then_accepted_on_the_third(self):
        with TempData():
            build_production_dennys()
            oimo2, collab2 = fair_items("x", 10, "別名"), fair_items("y", 10, "別名")
            pend = {}
            for day, held in (("2026-12-09", True), ("2026-12-10", True)):
                pend, st = run_chain(crawl.crawl_dennys, prod_site(oimo2, collab2), day, pend)
                self.assertEqual(st["dennys"]["new_products"], 0)
                self.assertEqual(pend["dennys"]["_suspected_restructure"]["reason"], "suspected_fair_id_change")
            pend, st = run_chain(crawl.crawl_dennys, prod_site(oimo2, collab2), "2026-12-11", pend)
            self.assertEqual(st["dennys"]["new_products"], 20)
            self.assertNotIn("_suspected_restructure", pend["dennys"])
            self.assertTrue(st["dennys"]["list_ok"])

    def test_overall_threshold_hold_is_never_accepted(self):
        with TempData():
            f, d = jonathan_14("旧")
            run_chain(crawl.crawl_jonathan, jonathan_site(fair_alt=f, dessert_alt=d), "2026-12-01")
            f2, d2 = jonathan_14("新")
            pend = {}
            for day in ("2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05"):
                pend, st = run_chain(crawl.crawl_jonathan, jonathan_site(fair_alt=f2, dessert_alt=d2), day, pend)
                self.assertEqual(st["jonathan"]["new_products"], 0)
            self.assertEqual(pend["jonathan"]["_suspected_restructure"]["consecutive_days"], 4)

    def test_same_name_is_still_held_after_the_fair_hold_is_accepted(self):
        with TempData():
            build_production_dennys()
            oimo, collab = fair_items("a", 10), fair_items("b", 10)
            dup1 = [(n, ex, inc, f"/menu/x/item{i}/") for i, (n, ex, inc, _) in enumerate(oimo)]  # 同名・別ID
            dup2 = [(n, ex, inc, f"/menu/y/item{i}/") for i, (n, ex, inc, _) in enumerate(collab)]
            pend = {}
            for day in ("2026-12-09", "2026-12-10", "2026-12-11"):
                pend, st = run_chain(crawl.crawl_dennys, prod_site(dup1, dup2), day, pend)
            self.assertEqual(st["dennys"]["new_products"], 0)
            self.assertTrue(pend["dennys"]["x-item0"]["reason"].startswith("duplicate_name"))

    def test_normal_fair_changes_are_not_held(self):
        with TempData():
            oimo, collab = build_production_dennys()
            # 実績の最大: 新規フェア3件(ココス 12-01)・1回で見えなくなったフェア7件(ジョイフル 12-02)。
            # 両方を同じ回に起こしても止まらない
            kept_o, kept_c = oimo[:7], collab[:6]
            new = fair_items("n", 3)
            pend, st = run_chain(crawl.crawl_dennys, prod_site(kept_o + new, kept_c), "2026-12-09")
            self.assertEqual(st["dennys"]["new_products"], 3)
            self.assertTrue(st["dennys"]["list_ok"])
            self.assertNotIn("_suspected_restructure", pend["dennys"])

    def test_a_partial_switch_just_below_the_threshold_is_not_held(self):
        with TempData():
            oimo, collab = build_production_dennys()
            # 20件中13件が入れ替わる(閾値14未満)
            pend, st = run_chain(crawl.crawl_dennys,
                                 prod_site(oimo[:3] + fair_items("n", 7), collab[:4] + fair_items("m", 6)), "2026-12-09")
            self.assertEqual(st["dennys"]["new_products"], 13)
            self.assertNotIn("_suspected_restructure", pend["dennys"])

    def test_new_fairs_without_a_swap_are_not_held(self):
        # 新規が多くても、既存のフェアが見えなくなっていなければ入れ替わりではない(新フェアの追加)
        with TempData():
            oimo, collab = build_production_dennys()
            pend, st = run_chain(crawl.crawl_dennys, prod_site(oimo + fair_items("n", 15), collab), "2026-12-09")
            self.assertEqual(st["dennys"]["new_products"], 15)
            self.assertNotIn("_suspected_restructure", pend["dennys"])

    def test_regular_candidates_do_not_count_as_fair(self):
        with TempData():
            oimo, collab = build_production_dennys()
            # 定番の新規が一度に20件あっても(フェアの入れ替わりが無ければ)止まらない
            regs = [(f"追加定番{i}", 700, 770, f"add{i}/") for i in range(20)]
            pend, st = run_chain(crawl.crawl_dennys, prod_site(oimo, collab, extra_regular=regs), "2026-12-09")
            self.assertEqual(st["dennys"]["new_products"], 20)
            self.assertNotIn("_suspected_restructure", pend["dennys"])


class TestSameNameHold(unittest.TestCase):
    def test_new_fair_with_the_same_name_as_an_existing_fair_is_held(self):
        with TempData():
            oimo, collab = build_production_dennys()
            # 2件だけ別IDで同名が現れる(フェアの入れ替わりの閾値には届かない)
            dup = [(oimo[0][0], 500, 550, "/menu/zzz/dup0/"), (collab[0][0], 500, 550, "/menu/zzz/dup1/")]
            pend, st = run_chain(crawl.crawl_dennys, prod_site(oimo + dup, collab), "2026-12-09")
            self.assertEqual(st["dennys"]["new_products"], 0)
            self.assertEqual(len(crawl.load_chain_products("dennys")), 140)
            self.assertIsNone(helpers.prod("dennys", "zzz-dup0"))
            self.assertTrue(pend["dennys"]["zzz-dup0"]["reason"].startswith("duplicate_name"))
            self.assertIn("zzz-dup1", pend["dennys"])
            self.assertTrue(st["dennys"]["list_ok"])  # 他の記録・終了判定は止めない
            # 翌日以降も取り直す(同名のままなら保留が続く)
            pend, st = run_chain(crawl.crawl_dennys, prod_site(oimo + dup, collab), "2026-12-10")
            self.assertEqual(st["dennys"]["new_products"], 0)
            self.assertIn("zzz-dup0", pend["dennys"])

    def test_name_is_compared_after_stripping_surrounding_spaces(self):
        with TempData():
            oimo, collab = build_production_dennys()
            dup = [(" " + oimo[1][0] + " ", 500, 550, "/menu/zzz/dup0/")]
            _, st = run_chain(crawl.crawl_dennys, prod_site(oimo + dup, collab), "2026-12-09")
            self.assertEqual(st["dennys"]["new_products"], 0)

    def test_same_name_as_an_ended_fair_is_also_held(self):
        with TempData():
            oimo, collab = build_production_dennys()
            for d in ("2026-12-09", "2026-12-10"):  # 末尾1件のフェアが2日続けて見えず終了
                run_chain(crawl.crawl_dennys, prod_site(oimo[:-1], collab), d)
            ended = [p for p in crawl.load_chain_products("dennys") if p["status"] == "ended"]
            self.assertEqual(len(ended), 1)
            dup = [(ended[0]["name"], 500, 550, "/menu/zzz/dup0/")]
            _, st = run_chain(crawl.crawl_dennys, prod_site(oimo[:-1] + dup, collab), "2026-12-11")
            self.assertEqual(st["dennys"]["new_products"], 0)
            self.assertIsNone(helpers.prod("dennys", "zzz-dup0"))

    def test_relaunch_of_an_ended_fair_with_the_same_id_is_still_recorded(self):
        with TempData():
            oimo, collab = build_production_dennys()
            for d in ("2026-12-09", "2026-12-10"):
                run_chain(crawl.crawl_dennys, prod_site(oimo[:-1], collab), d)
            ended = [p for p in crawl.load_chain_products("dennys") if p["status"] == "ended"]
            self.assertEqual(len(ended), 1)
            pid = ended[0]["product_id"]
            _, st = run_chain(crawl.crawl_dennys, prod_site(oimo, collab), "2026-12-11")  # 同じIDで戻る
            p = helpers.prod("dennys", pid)
            self.assertEqual(p["status"], "on_sale")
            self.assertEqual(len(p["relaunches"]), 1)
            self.assertEqual(st["dennys"]["relaunched"], 1)
            self.assertEqual(len(crawl.load_chain_products("dennys")), 140)

    def test_regular_items_with_the_same_name_in_other_categories_are_still_recorded(self):
        with TempData():
            oimo, collab = build_production_dennys()
            side = {"/menu/side/": ("サイドメニュー", [("定番3", 800, 880, "dup3/")])}
            regs = {HAMBURG: ("ハンバーグ", [(f"定番{i}", 800 + i, 880 + i, f"item{i}/") for i in range(120)]), **side}
            site = dennys_site(oimo=oimo, collab=collab, news=NO_NEWS, regulars=regs)
            _, st = run_chain(crawl.crawl_dennys, site, "2026-12-09")
            self.assertEqual(st["dennys"]["new_products"], 1)
            self.assertIsNotNone(helpers.prod("dennys", "side-dup3"))


if __name__ == "__main__":
    unittest.main()
