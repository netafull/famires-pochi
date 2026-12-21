#!/usr/bin/env python3
"""デニーズ・ジョナサン・ココス・ビッグボーイ・ジョイフル・ステーキのどん・ジョリーパスタの期間限定フェアメニューを巡回し、
data/products/{dennys|jonathan|cocos|bigboy|joyfull|steakdon|jollypasta}/{id}.json に1商品1ファイルで蓄積する。

このサイトの核は「販売状況の追跡」。公式サイトはフェアが終わると商品を消すので、
一覧に居た商品が消えたら終了とみなして記録を残す(カフェポチ・ファストフードポチと同じ設計)。

・既存ファイルは丸ごと上書きしない(初回取得が正)。更新するのは last_seen_at / status /
  price_history 等の追跡用の項目と、まだ空の発売日だけ。
・**初回から、その時点でフェアとして載っている商品を全部記録する**。baseline_ids.json は
  「初回に見えた記録対象のID」を持ち、2回目以降の歯止め(新規が急に大量に出たら構造変更とみなして保留)の
  判定にだけ使う。
・終了判定は「そのチェーンの一覧取得が全部成功した回」だけ行い、さらに「連続2回(別の日)
  見つからなかった」ときに初めて status=ended にする。
・取得失敗はチェーン単位で隔離し(data/pending.json)、他のチェーンへ波及させない。
・ブロック(403・チャレンジ)されたらUA偽装などに切り替えず、止まって報告する。
・保存するのは事実(フェア名・商品名・価格・日付)だけ。説明文・画像は読み取りもしない。
"""

from __future__ import annotations

import datetime
import json
import re
import sys
import time
import unicodedata
import urllib.robotparser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import parsers  # noqa: E402
from fetch import BlockedError, NotFoundError, fetch  # noqa: E402
from fileio import atomic_write_text  # noqa: E402

CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
DATA = ROOT / "data"
PRODUCTS = DATA / "products"
PENDING_PATH = DATA / "pending.json"
BASELINE_PATH = DATA / "baseline_ids.json"
RUN_SUMMARY = DATA / "run_summary.json"
LIST_STATE_PATH = DATA / "list_state.json"  # チェーンごとの前回の記録対象の件数(急減の検知用)
JST = datetime.timezone(datetime.timedelta(hours=9))

UA = CONFIG.get("user_agent", "FamiresPochi/1.0 (+https://famires.netaful.jp/)")
INTERVALS = CONFIG.get("request_interval_seconds", {})
MAX_REQUESTS = CONFIG.get("max_requests_per_run", {})
MIN_INTERVAL = 1.0  # どのチェーンも1秒未満にはしない
# 連続何回(別の日)見つからなければ終了扱いにするか
MISSES_TO_END = 2
# 記録対象の件数が前回の半分未満になったら、3日続くまで「一覧が壊れた」とみなして終了判定をしない
RATIO_MIN = 0.5
RATIO_MIN_PREV = 8
RATIO_ACCEPT_DAYS = 3


def now_iso() -> str:
    return datetime.datetime.now(JST).isoformat(timespec="seconds")


def today_jst() -> str:
    return datetime.datetime.now(JST).date().isoformat()


# ---------------------------------------------------------------------------
# 保存まわり
# ---------------------------------------------------------------------------

def load_json(path: Path, default):
    """JSON を読む。ファイルが無いときだけ既定値を返す。
    あるのに JSON として読めないときは、既定値で黙って続けると履歴(価格・販売の記録)を
    新規として作り直して消してしまうため、パスを添えて例外で止める。"""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"JSON として読めません: {path} ({e})") from e


def save_json(path: Path, obj, **kw) -> None:
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=1, **kw))


def product_path(chain: str, product_id: str) -> Path:
    return PRODUCTS / chain / f"{product_id}.json"


def save_product(chain: str, product: dict) -> None:
    save_json(product_path(chain, product["product_id"]), product)


def load_product(chain: str, product_id: str) -> dict | None:
    return load_json(product_path(chain, product_id), None)


def load_chain_products(chain: str) -> list[dict]:
    out = []
    d = PRODUCTS / chain
    if d.is_dir():
        for f in sorted(d.glob("*.json")):
            p = load_json(f, None)
            if p:
                out.append(p)
    return out


class Throttle:
    """チェーンごとに最後のリクエスト時刻を覚え、間隔を守って待つ。"""

    def __init__(self):
        self.last: dict[str, float] = {}

    def wait(self, chain: str) -> None:
        interval = max(INTERVALS.get(chain, 2), MIN_INTERVAL)
        last = self.last.get(chain)
        if last is not None:
            elapsed = time.monotonic() - last
            if elapsed < interval:
                time.sleep(interval - elapsed)
        self.last[chain] = time.monotonic()


class Getter:
    """リクエスト数の上限つきの取得器。テストでは差し替える。素のUA(config の user_agent)で取る。"""

    def __init__(self):
        self.throttle = Throttle()
        self.counts: dict[str, int] = {}

    def __call__(self, chain: str, url: str) -> str:
        limit = MAX_REQUESTS.get(chain)
        if limit is not None and self.counts.get(chain, 0) >= limit:
            raise RuntimeError(f"{chain}: 1回の実行あたりのリクエスト上限({limit})に達しました")
        self.throttle.wait(chain)
        self.counts[chain] = self.counts.get(chain, 0) + 1
        return fetch(url, UA)


# ---------------------------------------------------------------------------
# 販売状況の追跡(チェーン共通)
# ---------------------------------------------------------------------------

def record_price(product: dict, price: int | None, price_max: int | None, today: str, relaunch: bool = False) -> bool:
    """価格(と上限)が前回の記録と違えば price_history に追記する。変わったら True。"""
    if price is None:
        return False
    pmax = price_max if (price_max is not None and price_max != price) else None
    hist = product.setdefault("price_history", [])
    last = hist[-1] if hist else None
    if last is not None and last.get("price") == price and last.get("price_max") == pmax:
        return False
    entry = {"date": today, "price": price}
    if pmax is not None:
        entry["price_max"] = pmax
    if relaunch:
        entry["relaunch"] = True
    if last is not None and last.get("date") == today:
        hist[-1] = entry  # 同じ日の再実行は上書き
    else:
        hist.append(entry)
    product["price"] = price
    product["price_max"] = pmax
    return True


def start_new_season(product: dict, old_ended: str | None) -> None:
    """終了後に同じIDが一覧へ戻ってきた(季節商品の再登場)。昨季の期間を seasons に残し、
    今季の発売日は未確定に戻す(昨季の日付を今季として出さない)。"""
    product.setdefault("seasons", []).append({
        "launch_date": product.get("launch_date"),
        "observed_start": season_ref_for_end(product),
        "ended_observed_at": old_ended,
        "news_url": product.get("news_url"),
        "news_title": product.get("news_title"),
    })
    product["launch_date"] = None
    product["launch_date_source"] = None
    for k in ("news_url", "news_title", "news_date"):
        product[k] = None
    product["launch_search_runs"] = 0


def season_ref_for_end(product: dict) -> str:
    """終わった季の観測の起点日(再登場前の relaunches 末尾、無ければ初回に見つけた日)。"""
    rel = product.get("relaunches") or []
    if rel and rel[-1].get("reappeared_at"):
        return rel[-1]["reappeared_at"]
    return (product.get("first_seen_at") or "")[:10]


def touch_seen(product: dict, entry_price: int | None, entry_price_max: int | None, today: str) -> bool:
    """一覧に居た既存商品の追跡項目を更新する。変更があれば True。

    ・last_seen_at を更新、status=on_sale、見失った回数をリセット
    ・終了後に再登場したら on_sale に戻し、relaunches / seasons に記録
    ・一覧の価格が前回と違えば price_history に追記
    """
    relaunched = False
    if product.get("status") == "ended":
        old_ended = product.get("ended_observed_at")
        start_new_season(product, old_ended)
        product.setdefault("relaunches", []).append({
            "ended_observed_at": old_ended,
            "reappeared_at": today,
        })
        product["status"] = "on_sale"
        product["ended_observed_at"] = None
        relaunched = True
    elif product.get("status") != "on_sale":
        product["status"] = "on_sale"
    if product.get("missed_runs"):
        product["missed_runs"] = 0
        product["last_miss_date"] = None
    product["last_seen_at"] = today  # 日付だけ(同じ日に複数回実行してもgitの差分が増えないように)
    record_price(product, entry_price, entry_price_max, today, relaunch=relaunched)
    return relaunched


def apply_missing(chain: str, seen_ids: set[str], today: str, stats: dict) -> None:
    """一覧取得が全部成功した回にだけ呼ぶ。一覧に居なかった販売中の商品を数え、
    連続 MISSES_TO_END 回(別の日)見つからなければ status=ended にする。
    同じ日に見えた商品(last_seen_at が今日)は、その日の後の実行で見失っても数えない
    (見えた日と見失った日が同じだと、翌朝の1回で終了になってしまうため)。"""
    for p in load_chain_products(chain):
        if p["product_id"] in seen_ids:
            continue
        if p.get("status") != "on_sale":
            continue
        if p.get("last_miss_date") == today:
            continue  # 同じ日に何度実行しても1回と数える
        if (p.get("last_seen_at") or "")[:10] == today:
            continue  # 今日の1回目で見えた商品は、同じ日の2回目に見失っても数えない(別の日に2回の猶予を守る)
        p["missed_runs"] = int(p.get("missed_runs") or 0) + 1
        p["last_miss_date"] = today
        if p["missed_runs"] >= MISSES_TO_END:
            p["status"] = "ended"
            p["ended_observed_at"] = today
            stats["ended"] = stats.get("ended", 0) + 1
        save_product(chain, p)


def new_stats() -> dict:
    return {"list_requests": 0, "detail_requests": 0, "new_products": 0, "ended": 0,
            "failed": 0, "blocked": False, "list_ok": False, "limited_seen": 0}


def baseline_for(chain: str) -> set[str] | None:
    data = load_json(BASELINE_PATH, {})
    ids = data.get(chain)
    return set(ids) if ids is not None else None


def save_baseline(chain: str, ids: set[str]) -> None:
    data = load_json(BASELINE_PATH, {})
    data[chain] = sorted(ids)
    save_json(BASELINE_PATH, data)


def ratio_ok(chain: str, n: int, today: str) -> bool:
    """記録対象の件数が前回の半分未満に急減したら、3日続くまで終了判定をしない(取得の不具合の疑い)。
    季節の入れ替わりで本当に減ったなら、3日目に受け入れて基準を更新する。"""
    state = load_json(LIST_STATE_PATH, {})
    cur = state.get(chain) or {}
    prev = int(cur.get("count") or 0)
    if prev >= RATIO_MIN_PREV and n < prev * RATIO_MIN:
        low = dict(cur.get("low") or {})
        if low.get("date") != today:
            low = {"date": today, "days": int(low.get("days") or 0) + 1, "count": n}
        state[chain] = {**cur, "low": low}
        if low["days"] < RATIO_ACCEPT_DAYS:
            save_json(LIST_STATE_PATH, state, sort_keys=True)
            print(f"[WARNING] {chain}: 記録対象が{n}件(前回{prev}件)に急減。{low['days']}日目なので終了判定はしない",
                  file=sys.stderr)
            return False
    state[chain] = {"count": n, "checked_at": today}
    save_json(LIST_STATE_PATH, state, sort_keys=True)
    return True


# ---------------------------------------------------------------------------
# 歯止め: 1回で「新規候補」が極端に多いときは、公式のページ構造・ID体系の変更とみなして記録しない
# ---------------------------------------------------------------------------
# 2026-10-13 に松屋(ファストフードポチ)が商品URLの日付を一斉に更新し、定番メニューまで37件が
# 「新規」になった事故から入れた仕組み。新規候補(baselineにも既存レコードにも無い項目)が
# max(new_burst_min[チェーン別], 一覧の項目数×new_burst_ratio)を超えたら、その回はそのチェーンの
# 新規を記録せず、終了判定もしない。
# **初回(baselineがまだ無い)は対象外**(ファミレスポチは初回にフェア商品を全部記録する)。
# 保留は翌日以降に候補が閾値以下に戻れば自然に再開する。3日連続で保留なら通知が「要判断」に変わる。
# フェアの入れ替えで一度に新作が10品以上出ることがある(デニーズは1フェアで8品前後)ため、
# 閾値はファストフードポチより高め(config の new_burst_min / new_burst_ratio / new_burst_min_by_chain)。

BURST_KEY = "_suspected_restructure"
BURST_ESCALATE_DAYS = 3


def burst_threshold(chain: str, list_size: int) -> int:
    lo = int((CONFIG.get("new_burst_min_by_chain") or {}).get(chain, CONFIG.get("new_burst_min", 15)))
    ratio = float(CONFIG.get("new_burst_ratio", 0.6))
    small = int(list_size * float(CONFIG.get("new_burst_small_list_ratio", 0.7)))
    if small < lo:
        # 小さい一覧(ジョナサン14件など): 下限(lo)をそのまま使うと一覧件数以上になり、全件が新規でも
        # 候補数が閾値を超えられず歯止めが働かない。一覧の7割(最低 new_burst_small_list_floor 件)にする
        return max(int(CONFIG.get("new_burst_small_list_floor", 3)), small)
    return max(lo, int(list_size * ratio))


def on_sale_regulars(chain: str) -> list[dict]:
    """記録済みで販売中の定番。カテゴリ・欄が丸ごと0件になった回(構造変更の疑い)の検知に使う
    (デニーズ・ココスは1ページ単位の同じ検知を持つ。ジョイフル・ステーキのどん・ビッグボーイにも同じ検知を足した)。"""
    return [p for p in load_chain_products(chain)
            if p.get("limited_kind") == "定番" and p.get("status") == "on_sale"]


def fair_burst_check(chain: str, items: dict, candidates: list[str]) -> dict | None:
    """フェア商品だけのID体系変更を見つける(閾値が定番を含む一覧全体で決まるため、フェアだけの入れ替わりは
    一覧全体の閾値では止まらない)。同じ回に、(1)フェアの新規候補が多く、(2)記録済みの販売中フェアが
    同じくらい見えなくなった(=入れ替わり)ときに働く。どちらも max(new_burst_fair_min, 販売中フェア件数×
    new_burst_fair_ratio) 以上。実績(2026-11-23〜12-05)の通常の回は、フェアの新規が最大3件・
    1回で見えなくなったフェアが最大7件(両方が同時には起きていない)。
    定番は同名・別カテゴリの別レコードが普通にあり、1回の新規にも上限があるので、ここでは数えない。"""
    cand = [pid for pid in candidates if not items[pid].get("regular")]
    on_sale_fair = [p["product_id"] for p in load_chain_products(chain)
                    if p.get("status") == "on_sale" and p.get("limited_kind") == "フェア"]
    if not cand or not on_sale_fair:
        return None
    thr = max(int(CONFIG.get("new_burst_fair_min", 6)),
              int(len(on_sale_fair) * float(CONFIG.get("new_burst_fair_ratio", 0.7))))
    missing = [pid for pid in on_sale_fair if pid not in items]
    if len(cand) >= thr and len(missing) >= thr:
        return {"new_fair": len(cand), "missing_fair": len(missing), "threshold": thr,
                "sample": sorted(cand)[:5]}
    return None


def burst_filter(chain: str, items: dict, baseline: set[str] | None, pending: dict, stats: dict,
                 today: str) -> dict:
    """items({商品ID: 一覧の項目})を受け取り、歯止めが働かなければそのまま返す。
    働いたら、既存レコードのある項目だけを返し(最終確認日の更新だけは続ける)、
    stats[chain]["list_ok"]=False(baseline作成・終了判定を止める)と、保留の記録を残す。"""
    st = stats[chain]
    chain_pending = pending.setdefault(chain, {})
    if baseline is None:  # 初回は対象外
        chain_pending.pop(BURST_KEY, None)
        return items
    candidates = [pid for pid in items if pid not in baseline and load_product(chain, pid) is None]
    limit = burst_threshold(chain, len(items))
    fair_hit = fair_burst_check(chain, items, candidates)
    if len(candidates) <= limit and fair_hit is None:
        chain_pending.pop(BURST_KEY, None)
        return items
    prev = chain_pending.get(BURST_KEY) or {}
    if prev.get("date") == today:
        days = int(prev.get("consecutive_days") or 1)
    else:
        days = int(prev.get("consecutive_days") or 0) + 1
    if len(candidates) <= limit and days >= RATIO_ACCEPT_DAYS:
        # フェアだけの入れ替わりの保留は、本物のフェア切り替えでも条件を満たしうるので、
        # 3日連続したら受け入れて通常どおり記録する(ID変更による重複は同名保留が防ぐ)。
        # 全体の閾値(suspected_restructure)の保留は従来どおり受け入れない
        chain_pending.pop(BURST_KEY, None)
        print(f"[WARNING] {chain}: フェアの入れ替わりの保留が{days}日連続したので受け入れて記録する"
              f"(新規フェア{fair_hit['new_fair']}件・見えなくなったフェア{fair_hit['missing_fair']}件)。"
              "同名の新規は引き続き保留する", file=sys.stderr)
        return items
    if len(candidates) > limit:
        count, threshold, sample = len(candidates), limit, sorted(candidates)[:5]
        reason = "suspected_restructure"
        what = f"新規候補が一度に{count}件(閾値{limit}件・一覧{len(items)}件)"
    else:
        count, threshold, sample = fair_hit["new_fair"], fair_hit["threshold"], fair_hit["sample"]
        reason = "suspected_fair_id_change"
        what = (f"フェアの新規候補が{count}件、記録済みのフェアが{fair_hit['missing_fair']}件見えなくなった"
                f"(閾値{threshold}件)。フェアのID体系変更の疑い")
    chain_pending[BURST_KEY] = {
        "reason": reason, "count": count, "threshold": threshold,
        "list_size": len(items), "date": today, "consecutive_days": days,
        "first_date": prev.get("first_date") or today,
        "sample": sample,
    }
    st["suspected_restructure"] = {"count": count, "threshold": threshold, "consecutive_days": days}
    st["list_ok"] = False
    msg = (f"[WARNING] {chain}: {what}。"
           "公式のサイト構造変更の疑い。この回は新規を記録せず、終了判定も行わない")
    if days >= BURST_ESCALATE_DAYS:
        msg += f" [{days}日連続で保留中。運営者の判断が必要]"
    print(msg, file=sys.stderr)
    return {pid: e for pid, e in items.items() if load_product(chain, pid) is not None}


# ---------------------------------------------------------------------------
# robots.txt
# ---------------------------------------------------------------------------

class Robots:
    """ホストごとに robots.txt を1回だけ取る。404・HTML(robots.txtが無いサイトが返すページ)は全許可。
    取得に失敗したときも全許可として続行する(警告のみ)。403等のブロックは BlockedError。"""

    def __init__(self, getter, chain: str, stats_st: dict):
        self.getter = getter
        self.chain = chain
        self.st = stats_st
        self.parsers: dict[str, urllib.robotparser.RobotFileParser] = {}

    def allowed(self, base: str, path: str) -> bool:
        rp = self.parsers.get(base)
        if rp is None:
            text = None
            try:
                text = self.getter(self.chain, base + "/robots.txt")
                self.st["list_requests"] += 1
            except NotFoundError:
                self.st["list_requests"] += 1
            except BlockedError:
                raise
            except Exception as e:  # noqa: BLE001
                print(f"[warn] {self.chain} {base}/robots.txt 取得失敗(全許可として続行): {e}", file=sys.stderr)
            if text and re.search(r"<\s*html", text[:500], re.I):
                text = None  # robots.txtの代わりにHTMLを返すサイト
            rp = urllib.robotparser.RobotFileParser()
            rp.parse((text or "User-agent: *\nAllow: /").splitlines())
            self.parsers[base] = rp
        return rp.can_fetch(UA, base + path)


# ---------------------------------------------------------------------------
# 共通の巡回の流れ
# ---------------------------------------------------------------------------

class Run:
    """1チェーンの1回の巡回の状態と、共通の後処理(記録・追跡・終了判定)。"""

    def __init__(self, chain: str, pending: dict, stats: dict, today: str | None):
        self.chain = chain
        # 日付を指定した実行(テスト)では、初回観測の時刻もその日にそろえる
        self.now = now_iso() if today is None else f"{today}T07:00:00+09:00"
        self.today = today or today_jst()
        self.pending = pending
        self.pending.setdefault(chain, {})
        stats.setdefault(chain, new_stats())
        self.stats = stats
        self.st = stats[chain]

    def block(self, where: str, e: Exception) -> None:
        self.st["blocked"] = True
        print(f"[blocked] {self.chain} {where}: {e}", file=sys.stderr)

    def fail_detail(self, pid: str, url: str, reason: str) -> None:
        self.st["failed"] += 1
        self.pending[self.chain][pid] = {"url": url, "reason": reason, "checked_at": self.now}

    def finish(self, entries: dict[str, dict], list_ok: bool, build, refresh=None, enrich=None,
               present_extra: set[str] | None = None) -> None:
        """entries({商品ID: 一覧の項目})を記録する。

        build(entry) -> 新規レコード(ネットワークに触らない。一覧の情報だけで作る)
        refresh(existing, entry) -> 既存レコードに一覧の最新の項目を反映(純粋な更新。変更があれば True)
        enrich(product, entry, is_new) -> 詳細の取得で栄養などを埋める(ネットワークに触れてよい。変更があれば True)
        present_extra: 記録対象ではないが「公式サイトにまだ載っている」ことを示すID(終了判定に足す)
        """
        chain, st, today = self.chain, self.st, self.today
        st["list_ok"] = bool(list_ok and entries)
        st["limited_seen"] = len(entries)
        if st["list_ok"] and not ratio_ok(chain, len(entries), today):
            st["list_ok"] = False
        baseline = baseline_for(chain)
        entries = burst_filter(chain, entries, baseline, self.pending, self.stats, today)
        # 同じチェーンの既存のフェア商品(販売中・終了とも)と名前(前後の空白を除く)が完全一致する新規のフェアは、
        # ID体系が変わった重複の疑い。重複ページを作らないよう記録せず pending に回して警告する(翌日以降も取り直す)。
        # 同じIDが終了後に戻る「再登場」は既存レコードなので対象外。定番は、同名の別カテゴリ・別IDの
        # 別レコードが普通にある(ジョイフルのランチ/グランド、デニーズのテイクアウト等)ので対象外。
        fair_names: dict[str, str] = {}
        for p in load_chain_products(chain):
            if p.get("limited_kind") == "フェア" and (p.get("name") or "").strip():
                fair_names.setdefault(p["name"].strip(), p["product_id"])
        for pid, e in entries.items():
            existing = load_product(chain, pid)
            is_new = existing is None
            if is_new and not e.get("regular"):
                nm = (e.get("name") or "").strip()
                dup = fair_names.get(nm)
                if nm and dup is not None and dup != pid:
                    self.fail_detail(pid, e.get("official_url") or "",
                                     f"duplicate_name: 既存の {dup} と商品名が同じ({nm})")
                    print(f"[WARNING] {chain}: 新規のフェア {pid} は既存の {dup} と商品名が完全一致({nm})。"
                          "重複ページを避けるため記録せず保留する", file=sys.stderr)
                    continue
            if is_new:
                product = build(e)
                st["new_products"] += 1
                changed = True
            else:
                product = existing
                relaunched = touch_seen(product, e.get("price"), e.get("price_max"), today)
                if relaunched:
                    st["relaunched"] = st.get("relaunched", 0) + 1
                if refresh:
                    refresh(product, e)
                changed = True
            if enrich is not None and not st["blocked"]:
                try:
                    enrich(product, e, is_new)
                except BlockedError as ex:
                    self.block(f"detail {pid}", ex)
                except NotFoundError as ex:
                    self.fail_detail(pid, e.get("official_url") or "", f"404: {ex}")
                except Exception as ex:  # noqa: BLE001
                    self.fail_detail(pid, e.get("official_url") or "", f"fetch_error: {ex}")
                else:
                    self.pending[chain].pop(pid, None)
            if changed:
                save_product(chain, product)
            if st["blocked"]:
                break
        if st["list_ok"] and not st["blocked"]:
            if baseline is None:
                save_baseline(chain, set(entries))
            apply_missing(chain, set(entries) | (present_extra or set()), today, st)


# ---------------------------------------------------------------------------
# 商品レコードの共通部分
# ---------------------------------------------------------------------------

def base_product(chain: str, pid: str, name: str, now: str, today: str) -> dict:
    """全チェーン共通のレコードの骨格。**説明文・画像は持たない**(規約対策)。"""
    return {
        "chain": chain,
        "product_id": pid,
        "name": name,
        "category": None,
        "fair": None,
        "price": None,
        "price_excl_tax": None,
        "price_max": None,
        "price_note": None,
        "price_variants": None,
        "launch_date": None,
        "launch_date_source": None,
        "news_title": None,
        "news_url": None,
        "news_date": None,
        "listed_at": None,
        "planned_end_text": None,
        "limited_kind": None,
        "stores_note": None,
        "official_url": None,
        "first_seen_at": now,
        "last_seen_at": today,
        "status": "on_sale",
        "ended_observed_at": None,
        "missed_runs": 0,
        "price_history": [],
        "launch_search_runs": 0,
    }



def set_initial_price(product: dict, price: int | None, price_max: int | None, today: str) -> None:
    product["price_history"] = []
    product["price"] = None
    product["price_max"] = None
    record_price(product, price, price_max, today)


# ---- 発売日の照合(見出し・お知らせ・プレスリリース) -----------------------------

LAUNCH_WINDOW_BEFORE_DAYS = 120
LAUNCH_WINDOW_AFTER_DAYS = 14
LAUNCH_SEARCH_RUNS_MAX = 3  # 本文の取得まで使う探索は、新しい商品について最大この回数
PLANNED_END_SEARCH_RUNS_MAX = 5  # 記事本文から終了予定を探す回数の上限(商品ごと。取れない記事を毎日取り直さない)


def launch_name_keys(name: str) -> list[str]:
    """発売日の照合に使う、商品名の正規化キー(全体と、末尾の（単品）（ホット）・先頭の【店舗限定】を除いたもの)。
    短すぎるキー(4文字以下)は誤爆するので使わない。"""
    keys = []
    variants = [name,
                re.sub(r"[（(][^）)]*[）)]\s*$", "", name),
                re.sub(r"^【[^】]*】", "", name),
                re.sub(r"ミニサイズ", "", re.sub(r"[（(][^）)]*[）)]\s*$", "", name))]
    for v in variants:
        k = parsers.normalize_name(v)
        if len(k) >= 5 and k not in keys:
            keys.append(k)
    return keys


def raw_name_variants(name: str) -> list[str]:
    """本文の中で商品名を探すための、NFKC化した商品名の候補(全体・末尾の括弧なし・先頭の【】なし)。"""
    n = unicodedata.normalize("NFKC", name)
    out = []
    for v in (n, re.sub(r"[(][^)]*[)]\s*$", "", n), re.sub(r"^\[[^\]]*\]", "", re.sub(r"^【[^】]*】", "", n))):
        v = v.strip()
        if len(v) >= 4 and v not in out:
            out.append(v)
    return out


def competitor_keys(name: str, all_names: list[str]) -> list[str]:
    """同じチェーンの他の商品のうち、この商品の名前(正規化)を丸ごと含む、より長い名前のキー。
    「ジョイフルメドレー ティー」が「ジョイフルメドレー ティー ラテ」の記事に誤って結びつくのを防ぐために使う。"""
    mine = launch_name_keys(name)
    out: list[str] = []
    for other in all_names:
        if other == name:
            continue
        for ok in launch_name_keys(other):
            if any(m in ok and m != ok for m in mine) and ok not in out:
                out.append(ok)
    return out


def count_standalone(hay: str, key: str, competitors: list[str]) -> int:
    """hay の中の key の出現数から、より長い別商品の名前の中での出現を引いた数。"""
    n = hay.count(key)
    for c in competitors:
        if key in c:
            n -= hay.count(c) * c.count(key)
    return n


def find_launch(name: str, sources: list[dict], ref: str, all_names: list[str] | None = None) -> dict | None:
    """sources=[{title, text, date, url}] から、商品名が出てくる記事を探し、その発売日を返す。

    date が ref の前 LAUNCH_WINDOW_BEFORE_DAYS 日〜後 LAUNCH_WINDOW_AFTER_DAYS 日の記事だけを対象にする。
    発売日は記事の見出しから、無ければ本文の(商品名の近く→先頭の)「M月D日より」から取る。見つからなければ None。"""
    keys = launch_name_keys(name)
    if not keys or not ref:
        return None
    try:
        ref_d = datetime.date.fromisoformat(ref)
    except ValueError:
        return None
    comp = competitor_keys(name, all_names or [])
    lo = ref_d - datetime.timedelta(days=LAUNCH_WINDOW_BEFORE_DAYS)
    hi = ref_d + datetime.timedelta(days=LAUNCH_WINDOW_AFTER_DAYS)
    for s in sources:
        try:
            d = datetime.date.fromisoformat(s.get("date") or "")
        except ValueError:
            continue
        if not (lo <= d <= hi):
            continue
        title_n = parsers.normalize_name(s.get("title"))
        text = s.get("text") or ""
        text_n = parsers.normalize_name(text)
        in_title = any(count_standalone(title_n, k, comp) > 0 for k in keys)
        in_text = any(count_standalone(text_n, k, comp) > 0 for k in keys)
        if not (in_title or in_text):
            continue
        launch = parsers.launch_date_from_text(s.get("title"), d) if in_title else None
        via = "title"
        if launch is None and text:
            via = "body"
            # 商品名の近くの日付を優先し、無ければ本文の最初の発売日
            text_k = unicodedata.normalize("NFKC", text)
            dates = parsers.launch_dates_in_text(text_k, d)
            for v in raw_name_variants(name):
                pos = text_k.find(v)
                if pos >= 0 and dates:
                    near = min(dates, key=lambda x: abs(x[0] - pos))
                    if abs(near[0] - pos) <= 60:
                        launch = near[1]
                    break
            if launch is None and dates:
                launch = dates[0][1]
        if launch:
            hit = {"launch_date": launch, "title": s.get("title"), "url": s.get("url"), "date": s.get("date"), "via": via}
            # 同じ記事に「開始日～終了日」の範囲表記があり、開始が発売日と一致すれば終了日も拾う
            # (デニーズのニュース見出し・リードの「12月16日(水)～2027年1月12日(火)期間限定」など)。
            # 取り込むかどうかは呼び出し側が決める(現状はデニーズだけ)。
            for r_start, r_end in parsers.planned_end_ranges_in_text(f"{s.get('title') or ''} {text}", d):
                if r_start == launch:
                    y, mo, dd = r_end.split("-")
                    hit["planned_end_text"] = f"{int(y)}年{int(mo)}月{int(dd)}日まで"
                    break
            return hit
    return None


def apply_launch(product: dict, hit: dict, source: str) -> None:
    """発売日を入れる。商品名が見出しに無く本文でだけ見つかった記事は「_body」を付けて区別する
    (1本の記事が複数の商品を扱う・成分名として商品名が出る、などで商品ごとの発売日とずれることがあるため)。"""
    product["launch_date"] = hit["launch_date"]
    product["launch_date_source"] = source + ("_body" if hit.get("via") == "body" else "")
    product["news_title"] = hit["title"]
    product["news_url"] = hit["url"]
    product["news_date"] = hit["date"]


def launch_ref(product: dict) -> str:
    return product.get("listed_at") or (product.get("first_seen_at") or "")[:10]


def needs_launch(product: dict) -> bool:
    return product.get("launch_date") is None and product.get("status") != "ended"


class PressSources:
    """発売日の照合に使う記事の一覧。必要になるまで取らない(遅延取得)。取得に失敗したら空のまま続行。"""

    def __init__(self, loader):
        self.loader = loader
        self.items: list[dict] | None = None

    def get(self) -> list[dict]:
        if self.items is None:
            try:
                self.items = self.loader()
            except BlockedError:
                raise
            except Exception as e:  # noqa: BLE001
                print(f"[warn] 発売日の照合元の取得に失敗(発売日なしで続行): {e}", file=sys.stderr)
                self.items = []
        return self.items


# ---------------------------------------------------------------------------
# デニーズ
# ---------------------------------------------------------------------------

DENNYS_BASE = parsers.DENNYS_BASE
DENNYS_STORES_NOTE = "一部の店舗(新宿西口店・赤坂駅前店・浅草雷門店など)では、価格や取り扱いが異なります"


def dennys_regular_names() -> set[str]:
    """記録済みで終了していない定番の商品名(正規化)。題名と価格の形式のページの同名除外に使う。"""
    return {parsers.normalize_name(p.get("name")) for p in load_chain_products("dennys")
            if p.get("limited_kind") == "定番" and p.get("status") != "ended" and (p.get("name") or "").strip()}


def read_dennys_menu_page(html: str, path: str, regular_names: set[str]) -> dict:
    """FAIR 欄・スライドから辿ったページを読む。フェアページの形式 → セット1品の形式 →
    (DENNYS_TITLE_PRICE_PATHS のページだけ)題名と価格の形式、の順で、最初に商品が取れた形式を使う。
    題名と価格の形式のページでは、記録済みの定番(終了していないもの)と同名の商品(ロッシーニのページの
    ハウスワイン(赤・白)等)をフェアとして記録しない。セットのおすすめとして同じ定番が載っているだけで、
    フェアとして記録すると定番側が「フェアと同名」として読まれなくなり、定番が誤って終了になるため。"""
    page = parsers.parse_dennys_fair_page(html, path)
    if not page["items"]:
        page = parsers.parse_dennys_set_page(html, path)
    if not page["items"] and path in parsers.DENNYS_TITLE_PRICE_PATHS:
        page = parsers.parse_dennys_title_price_page(html, path)
        kept = []
        for it in page["items"]:
            if parsers.normalize_name(it["name"]) in regular_names:
                print(f"[info] dennys {path}: {it['name']} は記録済みの定番と同名なのでフェアとして記録しない",
                      file=sys.stderr)
                continue
            kept.append(it)
        page["items"] = kept
    return page


def crawl_dennys_slide(getter, robots, st: dict, fair_paths: set[str],
                       entries: dict[str, dict],
                       regular_names: set[str] | None = None) -> tuple[set[str] | None, set[str]]:
    """デニーズのトップのメインスライドから、FAIR 欄に無いメニューのページを辿って entries に足す(2026-12-15から)。
    返り値は (スライドに載っていたページ, 商品が取れたページ)。トップページが読めなければ前者は None。
    ページ数は config の dennys_slide_max_pages まで(超えた分は読まない)。さらに、この後に読む定番ページ(13)と
    ニュース(1)の分をリクエスト上限(max_requests_per_run)から先に取っておき、残りの範囲でだけ読む
    (スライドのせいで定番ページ・ニュースが上限に当たらないように)。商品が取れないページは飛ばすだけで、
    ここでは「不完全」にしない(記録済みの商品があるページかどうかは呼び出し側が見る)。ブロックは呼び出し側へ投げる。"""
    listed: set[str] | None = None
    read: set[str] = set()
    limit = MAX_REQUESTS.get("dennys")
    budget = None
    if limit is not None:
        reserve = len(parsers.DENNYS_REGULAR_PAGES) + 1
        budget = int(limit) - st["list_requests"] - reserve
        if budget < 1:
            print("[warn] dennys: リクエスト上限の残りが無いので、トップのスライドは読まない", file=sys.stderr)
            return None, read
    try:
        if not robots.allowed(DENNYS_BASE, parsers.DENNYS_TOP_PATH):
            return None, read
        top = getter("dennys", DENNYS_BASE + parsers.DENNYS_TOP_PATH)
        st["list_requests"] += 1
        links = [l for l in parsers.parse_dennys_slide_links(top) if l["path"] not in fair_paths]
    except BlockedError:
        raise
    except Exception as e:  # noqa: BLE001
        print(f"[warn] dennys トップページ: {e}", file=sys.stderr)
        return None, read
    listed = {l["path"] for l in links}
    max_pages = int(CONFIG.get("dennys_slide_max_pages", 4))
    if budget is not None:
        max_pages = max(0, min(max_pages, budget - 1))  # トップページの1回を引く
    if len(links) > max_pages:
        print(f"[warn] dennys スライドのページが{len(links)}件(上限{max_pages}件)。超えた分は読まない", file=sys.stderr)
    for link in links[:max_pages]:
        path = link["path"]
        try:
            if not robots.allowed(DENNYS_BASE, path):
                continue
            html = getter("dennys", DENNYS_BASE + path)
            st["list_requests"] += 1
            page = read_dennys_menu_page(html, path, regular_names or set())
        except BlockedError:
            raise
        except Exception as e:  # noqa: BLE001
            print(f"[warn] dennys スライドのページ {path}: {e}", file=sys.stderr)
            continue
        if not page["items"]:
            print(f"[info] dennys スライドのページ {path}: 読める形式の商品・価格が無いので飛ばす", file=sys.stderr)
            continue
        read.add(path)
        for it in page["items"]:
            if it["pid"] in entries:
                continue
            entries[it["pid"]] = {
                "pid": it["pid"], "name": it["name"], "price": it["price"], "price_max": None,
                "price_excl_tax": it["price_excl_tax"], "fair": page["title"] or link["title"],
                "fair_path": path,
                "official_url": DENNYS_BASE + (it["link"] or path),
            }
    return listed, read


def crawl_dennys(getter, pending: dict, stats: dict, today: str | None = None) -> None:
    """デニーズ: /menu/ のフェア欄 → 各フェアページ(毎回リンクをたどる。ページ名は固定でない)。
    フェアページから価格が1件も取れない回、フェア欄が無い・0件の回、どれかのフェアページが取れない回は
    「一覧が不完全(構造変更の疑い)」として終了判定をしない。
    開始日は /news/(HTML)の見出し・リード文の「10月28日（水）販売開始」を、商品名またはフェア名で照合できたときだけ使う
    (PDFは読まない)。取れなければ記録開始日。"""
    chain = "dennys"
    run = Run(chain, pending, stats, today)
    st, today, now = run.st, run.today, run.now
    robots = Robots(getter, chain, st)
    complete = True
    entries: dict[str, dict] = {}
    try:
        if not robots.allowed(DENNYS_BASE, parsers.DENNYS_MENU_PATH):
            print("[skip] dennys: robots.txtでDisallow", file=sys.stderr)
            return
        menu = getter(chain, DENNYS_BASE + parsers.DENNYS_MENU_PATH)
        st["list_requests"] += 1
        try:
            fairs = parsers.parse_dennys_fair_links(menu)
        except ValueError as e:
            print(f"[warn] dennys {e}", file=sys.stderr)
            return
        if not fairs:
            print("[warn] dennys: フェアが0件(構造変更の疑い。この回は終了判定をしない)", file=sys.stderr)
            return
        # 記録済み・販売中のフェア商品の出典ページ(0件のページを「構造変更の疑い」とするかの判断に使う)
        recorded_paths = {src for p in load_chain_products(chain)
                          if p.get("status") == "on_sale" and p.get("limited_kind") != "定番"
                          for src in (p.get("source_list") or [])}
        regular_names = dennys_regular_names()
        for fair in fairs:
            path = fair["path"]
            if not robots.allowed(DENNYS_BASE, path):
                complete = False
                continue
            try:
                html = getter(chain, DENNYS_BASE + path)
                st["list_requests"] += 1
                # 2026-12-17から: 冬デニセット(/menu/fuyudeni/)がトップのスライドから FAIR 欄に移った。
                # スライドと同じく、フェアページの形式で取れなければセット1品の形式(価格が alt に1つ)で読む。
                # ロッシーニ(/menu/seasonal-menu/)は題名と価格の形式で読む(定番と同名の商品は除く)
                page = read_dennys_menu_page(html, path, regular_names)
            except BlockedError:
                raise
            except Exception as e:  # noqa: BLE001  取得失敗・構造変更
                print(f"[warn] dennys フェア {path}: {e}", file=sys.stderr)
                complete = False
                continue
            if not page["items"]:
                # 2026-12-17から: FAIR 欄にもスライドと同じく、まだ読まない形式のページ(ロッシーニ /menu/seasonal-menu/ の
                # p.title/h4.title + p.price)が載るようになった。記録済み・販売中の商品があるページが0件なら構造変更の疑いとして
                # 終了判定をしない(従来どおり)。記録済みの商品が無いページは、スライドと同じく飛ばすだけにする
                # (読まない形式のページが FAIR 欄に載っている間、ずっと終了判定が止まるのを防ぐ)
                if f"www.dennys.jp{path}" in recorded_paths:
                    print(f"[warn] dennys フェア {path}: 価格が1件も取れない(構造変更の疑い)", file=sys.stderr)
                    complete = False
                else:
                    print(f"[info] dennys フェア {path}: 読める形式の商品・価格が無く、記録済みの商品も無いので飛ばす",
                          file=sys.stderr)
                continue
            for it in page["items"]:
                if it["pid"] in entries:
                    continue
                entries[it["pid"]] = {
                    "pid": it["pid"], "name": it["name"], "price": it["price"], "price_max": None,
                    "price_excl_tax": it["price_excl_tax"], "fair": page["title"] or fair["title"],
                    "fair_path": path,
                    "official_url": DENNYS_BASE + (it["link"] or path),
                }
        # トップのメインスライド(2026-12-15から): FAIR 欄に載らない期間限定のページ(冬デニセット /menu/fuyudeni/ 等)を
        # スライドから辿る。フェアページの形式で読み、取れなければセット1品の形式(価格が alt に1つ)で読む。
        # どちらでも取れないページ(別の形式)は飛ばす。終了判定の扱いは下の「スライドのページの見張り」。
        fair_paths = {f["path"] for f in fairs}
        slide_listed, slide_read = crawl_dennys_slide(getter, robots, st, fair_paths, entries, regular_names)
    except BlockedError as e:
        run.block("list", e)
        return
    except Exception as e:  # noqa: BLE001
        print(f"[warn] dennys 一覧取得失敗: {e}", file=sys.stderr)
        return

    # 定番(2026-11-30から): グランドメニューのカテゴリページを読み、フェアに無い商品を
    # limited_kind="定番"・fair=ページの見出し(h1.label)で記録する。開始日は付けない。
    # ページ単位の失敗は、その回は終了判定をしない(complete=False)。定番が1件も
    # 読めなかった回は、記録済みの定番を終了判定の対象から外して守る。記録済みの
    # フェア商品は定番側では扱わない(フェア名の書き換えと、フェアの終了判定の妨げを防ぐ)。
    # 定番どうしの重複はIDだけで除く(テイクアウトは店内と別IDで記録する)。
    saved = {p["product_id"]: p for p in load_chain_products(chain)}
    # スライドのページの見張り: 記録済み・販売中のフェア商品の出典ページが FAIR 欄にも定番ページにも無い
    # (=スライドから辿ったページ)のに、そのページがスライドに載ったまま読めなかった回(取得失敗・0件・上限超え)、
    # またはトップページ自体が読めなかった回は、構造変更・一時的な失敗の疑いとして終了判定をしない。
    # スライドから外れたページの商品は、FAIR 欄から外れたフェアと同じく、通常どおり見失い判定に進む。
    regular_paths = {p for p, _ in parsers.DENNYS_REGULAR_PAGES}
    unread: set[str] = set()
    for p in saved.values():
        if p.get("status") != "on_sale" or p.get("limited_kind") == "定番":
            continue
        for src in p.get("source_list") or []:
            path = src[len("www.dennys.jp"):] if src.startswith("www.dennys.jp") else None
            if not path or path in fair_paths or path in regular_paths or path in slide_read:
                continue
            if slide_listed is None or path in slide_listed:
                unread.add(path)
    for path in sorted(unread):
        print(f"[warn] dennys スライドのページ {path}: 記録済みの商品があるのに読めなかった"
              "(この回は終了判定をしない)", file=sys.stderr)
        complete = False
    fair_names = {parsers.normalize_name(e["name"]) for e in entries.values()}
    new_fair = sum(1 for pid in entries if pid not in saved)
    regular_cap = max(0, int(CONFIG.get("dennys_regular_max_new_per_run", 20)) - new_fair)
    new_regular = 0
    regular_items_total = 0
    present_extra: set[str] = set()
    try:
        for path, fallback_name in parsers.DENNYS_REGULAR_PAGES:
            try:
                if not robots.allowed(DENNYS_BASE, path):
                    print(f"[warn] dennys 定番ページ {path}: robots.txtでDisallow", file=sys.stderr)
                    complete = False
                    continue
                raw = getter(chain, DENNYS_BASE + path)
                st["list_requests"] += 1
                page = parsers.parse_dennys_grand_page(raw, path)
            except BlockedError:
                raise
            except Exception as e:  # noqa: BLE001
                print(f"[warn] dennys 定番ページ {path}: {e}", file=sys.stderr)
                complete = False
                continue
            if not page["items"] and any(
                    p.get("limited_kind") == "定番"
                    and (f"www.dennys.jp{path}") in (p.get("source_list") or [])
                    for p in saved.values()):
                print(f"[warn] dennys 定番ページ {path}: 記録済みの定番があるのに0件(構造変更の疑い)", file=sys.stderr)
                complete = False
            title = page["title"] or fallback_name
            for it in page["items"]:
                regular_items_total += 1
                key = parsers.normalize_name(it["name"])
                if it["pid"] in entries or key in fair_names:
                    continue
                if (it["pid"] in saved and saved[it["pid"]].get("limited_kind") != "定番"
                        and saved[it["pid"]].get("status") != "ended"):
                    # 記録済みのフェア商品は定番側では扱わない。ただしフェアが終了した商品は、
                    # 定番メニューに残っていれば定番として記録し直す(refresh で種別を切り替える)
                    continue
                if it["pid"] not in saved:
                    new_regular += 1
                    if new_regular > regular_cap:
                        continue
                entries[it["pid"]] = {
                    "pid": it["pid"], "name": it["name"], "price": it["price"], "price_max": None,
                    "price_excl_tax": it["price_excl_tax"], "fair": title,
                    "fair_path": path,
                    "official_url": DENNYS_BASE + (it["link"] or path),
                    "regular": True,
                }
    except BlockedError as e:
        run.block("list", e)
        return
    if not regular_items_total:
        present_extra = {pid for pid, p in saved.items() if p.get("limited_kind") == "定番"}

    all_names = [e["name"] for e in entries.values()]

    def news_loader():
        if not robots.allowed(DENNYS_BASE, parsers.DENNYS_NEWS_PATH):
            return []
        got = parsers.parse_dennys_news(getter(chain, DENNYS_BASE + parsers.DENNYS_NEWS_PATH))
        st["detail_requests"] += 1
        return [{"title": n["title"], "text": n["text"], "date": n["date"], "url": n["url"]} for n in got]

    news = PressSources(news_loader)

    def build(e):
        p = base_product(chain, e["pid"], e["name"], now, today)
        p["fair"] = e["fair"]
        p["limited_kind"] = "定番" if e.get("regular") else "フェア"
        p["price_excl_tax"] = e["price_excl_tax"]
        p["price_note"] = "税込。税抜は公式サイトの表示"
        set_initial_price(p, e["price"], None, today)
        p["official_url"] = e["official_url"]
        p["stores_note"] = DENNYS_STORES_NOTE
        p["source_list"] = [f"www.dennys.jp{e['fair_path']}"]
        return p

    def refresh(p, e):
        if e.get("regular") and p.get("limited_kind") != "定番":
            p["limited_kind"] = "定番"  # フェアが終わって定番メニューに残った商品は、定番として扱う
        p["fair"] = e["fair"]
        p["price_excl_tax"] = e["price_excl_tax"]
        if e["official_url"] != p.get("official_url"):
            p["official_url"] = e["official_url"]

    def enrich(p, e, is_new):
        if e.get("regular"):
            return  # 定番に開始日は付けない
        if not (needs_launch(p) and (is_new or int(p.get("launch_search_runs") or 0) < LAUNCH_SEARCH_RUNS_MAX)):
            return
        hit = find_launch(p["name"], news.get(), launch_ref(p), all_names)
        base = re.split(r"[～〜~]", p["name"])[0]  # 「蜜いものザ・サンデー～紅天使使用」→ 見出しは副題なしで書かれる
        if hit is None and base != p["name"]:
            hit = find_launch(base, news.get(), launch_ref(p), all_names)
        if hit is None and p.get("fair"):
            hit = find_launch(p["fair"], news.get(), launch_ref(p), [])
            if hit is None and e.get("fair_path") in parsers.DENNYS_TITLE_PRICE_PATHS:
                # ロッシーニのページ(2026-12-17から)は題名が「冬の人気メニュー「牛フィレ肉とグラフォアのロッシーニ風」」で、
                # ニュースには「」の中だけが出る。このページに限り「」の中でも照合する(セット・前菜・パン/ライスの開始日と終了予定)
                q = re.search(r"「([^「」]+)」", p["fair"])
                if q:
                    hit = find_launch(q.group(1), news.get(), launch_ref(p), [])
            if hit:
                hit["via"] = "fair"  # 商品名でなくフェア名での照合(本文由来と同じく「ずれることがある」扱い)
        if hit:
            apply_launch(p, hit, "official_news")
            if hit.get("via") == "fair":
                p["launch_date_source"] = "official_news_fair"
            # デニーズはニュース見出し・リードに「開始日～終了日」の範囲表記があるので、
            # 発売日と開始が一致した範囲の終了日を終了予定として取り込む(他チェーンは取り込まない)
            if hit.get("planned_end_text") and not p.get("planned_end_text"):
                p["planned_end_text"] = hit["planned_end_text"]
        else:
            p["launch_search_runs"] = int(p.get("launch_search_runs") or 0) + 1

    run.finish(entries, complete, build, refresh, enrich, present_extra=present_extra or None)


# ---------------------------------------------------------------------------
# ジョナサン
# ---------------------------------------------------------------------------

JONATHAN_BASE = parsers.JONATHAN_BASE
JONATHAN_STORES_NOTE = "店舗により価格や取り扱いが異なる場合があります"


def crawl_jonathan(getter, pending: dict, stats: dict, today: str | None = None) -> None:
    """ジョナサン: フェアページ(/jonathan/menu/fair/index.html)と、メニュートップ(/jonathan/menu/)のおすすめスライドから
    辿れる他のページ(config の jonathan_skip_slugs は除く)の img の alt から、商品名と価格を取る。
    巡回するページ数は jonathan_max_pages まで。収まらないとき・メニュートップが取れないとき・
    フェアページ(または既に商品が載っていたページ)から価格が取れないときは「一覧が不完全」として終了判定をしない。
    開始日は記録開始日(プレスリリースは取らない)。"""
    chain = "jonathan"
    run = Run(chain, pending, stats, today)
    st, today, now = run.st, run.today, run.now
    robots = Robots(getter, chain, st)
    skip = set(CONFIG.get("jonathan_skip_slugs") or [])
    exclude = {parsers.normalize_name(n) for n in (CONFIG.get("jonathan_exclude_names") or [])}
    max_pages = int(CONFIG.get("jonathan_max_pages", 3))
    complete = True
    entries: dict[str, dict] = {}
    names_seen: set[str] = set()
    anchor = parsers.JONATHAN_FAIR_PATH
    known_urls = {p.get("official_url") for p in load_chain_products(chain) if p.get("status") == "on_sale"}
    try:
        if not robots.allowed(JONATHAN_BASE, parsers.JONATHAN_MENU_PATH):
            print("[skip] jonathan: robots.txtでDisallow", file=sys.stderr)
            return
        pages = [anchor]
        try:
            top = getter(chain, JONATHAN_BASE + parsers.JONATHAN_MENU_PATH)
            st["list_requests"] += 1
            for link in parsers.parse_jonathan_menu_links(top):
                if link["slug"] in skip or link["path"] in pages:
                    continue
                pages.append(link["path"])
        except BlockedError:
            raise
        except Exception as e:  # noqa: BLE001  メニュートップが読めないと、他のフェアページを見落とす
            print(f"[warn] jonathan メニュートップ: {e}", file=sys.stderr)
            complete = False
        if len(pages) > max_pages:
            print(f"[warn] jonathan: 巡回対象のページが{len(pages)}件で上限{max_pages}を超える。超えた分は見ない", file=sys.stderr)
            pages = pages[:max_pages]
            complete = False
        for path in pages:
            slug = path.strip("/").split("/")[-2]
            if not robots.allowed(JONATHAN_BASE, path):
                complete = False
                continue
            url = JONATHAN_BASE + path
            try:
                html = getter(chain, url)
                st["list_requests"] += 1
                page = parsers.parse_jonathan_fair_page(html, slug)
            except BlockedError:
                raise
            except Exception as e:  # noqa: BLE001
                print(f"[warn] jonathan {path}: {e}", file=sys.stderr)
                complete = False
                continue
            if not page["items"]:
                print(f"[warn] jonathan {path}: 価格が1件も取れない", file=sys.stderr)
                if path == anchor or url in known_urls:
                    complete = False  # フェアページ、または商品が載っていたページが空になったら構造変更の疑い
                continue
            for it in page["items"]:
                key = parsers.normalize_name(it["name"])
                if key in exclude or key in names_seen:
                    continue  # 常設の付け合わせ(ドリンクバーセット等)と、複数ページに載る同名商品
                names_seen.add(key)
                entries[it["pid"]] = {
                    "pid": it["pid"], "name": it["name"], "price": it["price"], "price_max": None,
                    "price_excl_tax": it["price_excl_tax"], "fair": page["title"], "official_url": url,
                }
    except BlockedError as e:
        run.block("list", e)
        return
    except Exception as e:  # noqa: BLE001
        print(f"[warn] jonathan 一覧取得失敗: {e}", file=sys.stderr)
        return

    def build(e):
        p = base_product(chain, e["pid"], e["name"], now, today)
        p["fair"] = e["fair"]
        p["limited_kind"] = "フェア"
        p["price_excl_tax"] = e["price_excl_tax"]
        p["price_note"] = "税込。税抜は公式サイトの表示"
        set_initial_price(p, e["price"], None, today)
        p["official_url"] = e["official_url"]
        p["stores_note"] = JONATHAN_STORES_NOTE
        p["source_list"] = [e["official_url"].replace("https://", "")]
        return p

    def refresh(p, e):
        p["fair"] = e["fair"]
        p["price_excl_tax"] = e["price_excl_tax"]

    run.finish(entries, complete, build, refresh)
    if st["list_ok"] and not st["blocked"]:
        end_skipped_jonathan_pages(skip, today, st)


def jonathan_page_slug(url: str | None) -> str | None:
    """ジョナサンのページURL(…/jonathan/menu/<slug>/index.html)から slug。形が違えば None。"""
    m = re.search(r"/jonathan/menu/([A-Za-z0-9_\-]+)/index\.html$", url or "")
    return m.group(1) if m else None


def end_skipped_jonathan_pages(skip: set[str], today: str, stats: dict) -> None:
    """巡回対象から外した(jonathan_skip_slugs の)ページから記録した販売中の商品を、その日で終了にする。
    外したページはもう見に行かないので、連続2回の不在を待たずに終わらせる(常設ページを誤ってフェアとして
    記録した場合の後始末。2026-12-21 recommend3)。一覧取得が全部成功した回だけ呼ぶ。"""
    for p in load_chain_products("jonathan"):
        if p.get("status") != "on_sale" or jonathan_page_slug(p.get("official_url")) not in skip:
            continue
        p["status"] = "ended"
        p["ended_observed_at"] = today
        stats["ended"] = stats.get("ended", 0) + 1
        print(f"[info] jonathan: 巡回対象外のページの記録 {p['product_id']} を終了にした", file=sys.stderr)
        save_product("jonathan", p)


# ---------------------------------------------------------------------------
# ビッグボーイ
# ---------------------------------------------------------------------------

BIGBOY_BASE = parsers.BIGBOY_BASE
BIGBOY_STORES_NOTE = "一部店舗では販売内容や価格が異なります"


def _bigboy_is_morning(p: dict) -> bool:
    """記録済みの商品がビッグボーイのモーニング(/menu/morning 由来)か。"""
    return (p.get("fair") or "").startswith(parsers.BIGBOY_MORNING_FAIR_PREFIX) or any(
        s.endswith(parsers.BIGBOY_MORNING_PATH) for s in (p.get("source_list") or []))


def _bigboy_read_morning(getter, robots, st) -> list[dict] | None:
    """モーニングメニューの欄 [{title, items}]。robots で不可・取得失敗・欄が0件なら None
    (呼び出し側が記録済みのモーニングを守る)。ブロックは BlockedError のまま上へ投げて止める。"""
    try:
        if not robots.allowed(BIGBOY_BASE, parsers.BIGBOY_MORNING_PATH):
            print("[warn] bigboy モーニング: robots.txtでDisallow", file=sys.stderr)
            return None
        html = getter("bigboy", BIGBOY_BASE + parsers.BIGBOY_MORNING_PATH)
        st["list_requests"] += 1
        secs = parsers.parse_bigboy_morning_sections(html)
    except BlockedError:
        raise
    except Exception as e:  # noqa: BLE001
        print(f"[warn] bigboy モーニング: {e}(この回は記録済みのモーニングの終了判定をしない)", file=sys.stderr)
        return None
    if not secs:
        print("[warn] bigboy モーニング: 商品が1件も取れない(この回は記録済みのモーニングの終了判定をしない)",
              file=sys.stderr)
        return None
    return secs


def crawl_bigboy(getter, pending: dict, stats: dict, today: str | None = None) -> None:
    """ビッグボーイ: グランドメニュー(/menu/grand/)の「期間限定メニュー」欄から商品名・価格(¥表記)を取る。
    商品ごとのページは無いので、出典はグランドメニューのページ自体。フェアごとの区別は公式メニューに
    無いため、フェア名は欄の名前(期間限定メニュー)で統一する。欄が無い・価格が1件も取れない回は
    「一覧が不完全(構造変更の疑い)」として終了判定をしない。
    定番(2026-11-29から): 同じページの他の欄(トッピング・各種厳選バーを除く)も同じ形式で読み、
    limited_kind="定番"・fair=欄の名前で記録する。開始日は付けない。初回導入の歯止めとして、
    新規の定番は1回の巡回で bigboy_regular_max_new_per_run 件からその回の新規フェア件数を
    引いた分までだけ記録する(新規の合計が歯止めの下限を超えないようにするため)。
    開始日はフェア情報(/fair/)から辿れるニュース記事(掲載日つき)の見出し・本文を、商品名で
    照合できたときだけ使う(年は記事の掲載日から補う。find_launch が持つ)。フェア記事は商品名を
    列挙しないことが多いので、取れない商品は記録開始日になる。"""
    chain = "bigboy"
    run = Run(chain, pending, stats, today)
    st, today, now = run.st, run.today, run.now
    robots = Robots(getter, chain, st)
    complete = True
    entries: dict[str, dict] = {}
    present_extra: set[str] = set()
    try:
        if not robots.allowed(BIGBOY_BASE, parsers.BIGBOY_MENU_PATH):
            print("[skip] bigboy: robots.txtでDisallow", file=sys.stderr)
            return
        html = getter(chain, BIGBOY_BASE + parsers.BIGBOY_MENU_PATH)
        st["list_requests"] += 1
        try:
            page = parsers.parse_bigboy_grand_menu(html)
        except ValueError as e:
            print(f"[warn] bigboy {e}", file=sys.stderr)
            return
        if not page["items"]:
            print("[warn] bigboy: 期間限定メニューから価格が1件も取れない(構造変更の疑い。この回は終了判定をしない)",
                  file=sys.stderr)
            return
        for it in page["items"]:
            if it["pid"] in entries:
                continue
            entries[it["pid"]] = {
                "pid": it["pid"], "name": it["name"], "price": it["price"], "price_max": it["price_max"],
                "price_excl_tax": it["price_excl_tax"], "price_variants": it["price_variants"],
                "fair": page["title"], "official_url": BIGBOY_BASE + parsers.BIGBOY_MENU_PATH,
            }
        # 定番(2026-11-29から): 同じページの他の欄も読む(追加リクエストなし)。
        # トッピング・各種厳選バーはパーサ側で除外済み。テイクアウト・アルコールは含める(オーナー決定)。
        regular_sections = parsers.parse_bigboy_regular_sections(html)
        regular_items = [it for sec in regular_sections for it in sec["items"]]
        if not regular_items:
            # 定番の欄が読めない回は、記録済みの定番を終了判定の対象から外して守る
            print("[warn] bigboy: 定番の欄から商品が1件も取れない(この回は定番の終了判定をしない)",
                  file=sys.stderr)
            present_extra |= {p["product_id"] for p in load_chain_products(chain)
                              if p.get("limited_kind") == "定番"}
        else:
            # 一部の欄だけが丸ごと消えた回も、記録済みの定番が見えなくなったのと区別がつかない。
            # 記録済み・販売中の定番の所属する欄(fair)が今回1つも読めず、その商品が他の欄・フェア欄にも
            # 出ていないなら、構造変更の疑いとして終了判定をしない(デニーズ・ココスのページ単位の検知と同じ扱い)。
            # 欄の名前だけが変わって商品は残っている場合は、商品が今回読めているので対象にならない
            # モーニングの欄(fair が「モーニング・」で始まる)は別ページなので、下のモーニングの検知に任せる
            read_titles = {sec["title"] for sec in regular_sections}
            read_pids = {it["pid"] for it in regular_items} | set(entries)
            gone = sorted({p.get("fair") or "" for p in on_sale_regulars(chain)
                           if p.get("fair") not in read_titles and p["product_id"] not in read_pids
                           and not _bigboy_is_morning(p)})
            if gone:
                print(f"[warn] bigboy: 記録済みの定番がある欄が読めない({'・'.join(gone)})(構造変更の疑い。"
                      "この回は終了判定をしない)", file=sys.stderr)
                complete = False
        # 上限は「その回の新規フェア件数」を引いた分にする。新規フェアと新規の定番の合計が
        # 歯止めの下限(15)を超えると、初日に新しいフェアが出ただけで歯止めがかかり、
        # 翌日以降も新規フェアが残り続けて毎日かかり続けるため(モルのレビュー指摘、2026-11-29)
        # モーニング(2026-12-21から): /menu/morning を1リクエスト読み、グランドメニューの定番と同じ扱いで記録する
        # (limited_kind="定番"・fair="モーニング・<欄の名前>"・識別キーの接頭辞 morning)。
        # ページが読めない・欄が0件の回は、記録済みのモーニングを終了判定の対象から外して守る
        # (グランドメニューのフェア・定番の判定は止めない)。
        morning_sections = _bigboy_read_morning(getter, robots, st)
        if morning_sections is None:
            present_extra |= {p["product_id"] for p in load_chain_products(chain)
                              if p.get("limited_kind") == "定番" and _bigboy_is_morning(p)}
            morning_sections = []
        else:
            m_titles = {sec["title"] for sec in morning_sections}
            m_pids = {it["pid"] for sec in morning_sections for it in sec["items"]}
            m_gone = sorted({p.get("fair") or "" for p in on_sale_regulars(chain)
                             if _bigboy_is_morning(p) and p.get("fair") not in m_titles
                             and p["product_id"] not in m_pids})
            if m_gone:
                print(f"[warn] bigboy: 記録済みのモーニングがある欄が読めない({'・'.join(m_gone)})(構造変更の疑い。"
                      "この回は終了判定をしない)", file=sys.stderr)
                complete = False
        new_fair = sum(1 for e in entries.values() if load_product(chain, e["pid"]) is None)
        regular_cap = max(0, int(CONFIG.get("bigboy_regular_max_new_per_run", 15)) - new_fair)
        new_regular = 0
        for sec, path in ([(x, parsers.BIGBOY_MENU_PATH) for x in regular_sections]
                          + [(x, parsers.BIGBOY_MORNING_PATH) for x in morning_sections]):
            for it in sec["items"]:
                if it["pid"] in entries:
                    continue
                entry = {
                    "pid": it["pid"], "name": it["name"], "price": it["price"], "price_max": it["price_max"],
                    "price_excl_tax": it["price_excl_tax"], "price_variants": it["price_variants"],
                    "fair": sec["title"], "official_url": BIGBOY_BASE + path,
                    "regular": True, "source_path": path,
                }
                if load_product(chain, it["pid"]) is None:
                    # 初回導入の歯止め: 新規の定番は1回の巡回で上限までだけ記録し、残りは翌日以降に回す
                    new_regular += 1
                    if new_regular > regular_cap:
                        present_extra.add(it["pid"])
                        continue
                entries[it["pid"]] = entry
    except BlockedError as e:
        run.block("list", e)
        return
    except Exception as e:  # noqa: BLE001
        print(f"[warn] bigboy 一覧取得失敗: {e}", file=sys.stderr)
        return

    all_names = [e["name"] for e in entries.values()]
    max_articles = int(CONFIG.get("bigboy_news_max_articles", 8))

    def news_loader():
        if not robots.allowed(BIGBOY_BASE, parsers.BIGBOY_FAIR_PATH):
            return []
        links = parsers.parse_bigboy_fair_links(getter(chain, BIGBOY_BASE + parsers.BIGBOY_FAIR_PATH))
        st["detail_requests"] += 1
        out = []
        for link in links[:max_articles]:
            url = BIGBOY_BASE + link["path"]
            try:
                art_html = getter(chain, url)
                st["detail_requests"] += 1
            except BlockedError:
                raise
            except Exception as e:  # noqa: BLE001  記事1本の失敗は開始日なしで続行
                print(f"[warn] bigboy ニュース {link['path']}: {e}", file=sys.stderr)
                continue
            art = parsers.parse_bigboy_news_article(art_html, url)
            if art:
                out.append(art)
        return out

    news = PressSources(news_loader)

    def build(e):
        p = base_product(chain, e["pid"], e["name"], now, today)
        p["fair"] = e["fair"]
        p["limited_kind"] = "定番" if e.get("regular") else "フェア"
        p["price_excl_tax"] = e["price_excl_tax"]
        p["price_note"] = "税込。税抜は公式サイトの表示"
        p["price_variants"] = e["price_variants"] or None
        set_initial_price(p, e["price"], e["price_max"], today)
        p["official_url"] = e["official_url"]
        p["stores_note"] = BIGBOY_STORES_NOTE
        p["source_list"] = ["www.bigboyjapan.co.jp" + (e.get("source_path") or parsers.BIGBOY_MENU_PATH)]
        return p

    def refresh(p, e):
        if e.get("regular") and p.get("limited_kind") != "定番":
            p["limited_kind"] = "定番"  # フェアが終わって定番メニューに残った商品は、定番として扱う
        p["fair"] = e["fair"]
        p["price_excl_tax"] = e["price_excl_tax"]
        p["price_variants"] = e["price_variants"] or None

    def enrich(p, e, is_new):
        if e.get("regular"):
            return  # 定番に開始日は付けない(フェア記事の照合対象にしない)
        if not (needs_launch(p) and (is_new or int(p.get("launch_search_runs") or 0) < LAUNCH_SEARCH_RUNS_MAX)):
            return
        hit = find_launch(p["name"], news.get(), launch_ref(p), all_names)
        base = re.split(r"[～〜~]", p["name"])[0]  # デニーズと同じく、副題(～以降)を落とした名前でも照合する
        if hit is None and base != p["name"]:
            hit = find_launch(base, news.get(), launch_ref(p), all_names)
        # フェア名での照合はしない。ビッグボーイのフェア名は全商品共通の欄名(期間限定メニュー)なので、
        # その語を含む記事があると全商品に同じ開始日が付いてしまう(モルのレビュー指摘、2026-11-23)
        if hit:
            apply_launch(p, hit, "official_news")
        else:
            p["launch_search_runs"] = int(p.get("launch_search_runs") or 0) + 1

    run.finish(entries, complete, build, refresh, enrich, present_extra=present_extra or None)


# ---------------------------------------------------------------------------
# ココス
# ---------------------------------------------------------------------------

COCOS_BASE = parsers.COCOS_BASE
COCOS_STORES_NOTE = "一部の店舗で取扱商品、販売時間帯、価格が異なる場合があります"


class CocosRobots(Robots):
    """ココスは存在しないパス(robots.txt を含む)に 403 でエラーページを返すサーバー仕様で、
    robots.txt の取得が BlockedError になる(2026-11-23 確認)。RFC 9309 では 4xx(429を除く)は
    「robots.txt が無い」扱いでよいので、その場合だけ制限なしとして扱う。429・チャレンジ・
    それ以外の BlockedError はそのまま止める。実際のページ取得でブロックされた場合は
    そちらの BlockedError で止まる(共通の Robots は触らない)。"""

    def allowed(self, base: str, path: str) -> bool:
        try:
            return super().allowed(base, path)
        except BlockedError as e:
            m = re.match(r"HTTP (\d{3})", str(e))
            code = int(m.group(1)) if m else None
            if code is None or not 400 <= code < 500 or code == 429:
                raise
            self.st["list_requests"] += 1  # 403 でもリクエストは発生している
            rp = urllib.robotparser.RobotFileParser()
            rp.parse(["User-agent: *", "Allow: /"])
            self.parsers[base] = rp
            return True


def crawl_cocos(getter, pending: dict, stats: dict, today: str | None = None) -> None:
    """ココス: フェアページ(/menu/fair/)の「h2(フェア名)+メニュー一覧」から商品名・価格(¥表記)を取る。
    フェアの組が無い・どれかのフェアが0件・価格が1件も取れない回は「一覧が不完全(構造変更の疑い)」として
    終了判定をしない。開始日は /news/<年>/menu/ の見出しの「【11月19日(木)開始】」を、商品名またはフェア名で
    照合できたときだけ使う。取れなければ記録開始日。ニュースは当年分だけなので、年をまたぐと前年の
    フェアの開始日は拾えない(デニーズと同じ限界)。"""
    chain = "cocos"
    run = Run(chain, pending, stats, today)
    st, today, now = run.st, run.today, run.now
    robots = CocosRobots(getter, chain, st)
    exclude_words = [w for w in (CONFIG.get("cocos_exclude_words") or []) if w]
    complete = True
    entries: dict[str, dict] = {}
    try:
        if not robots.allowed(COCOS_BASE, parsers.COCOS_FAIR_PATH):
            print("[skip] cocos: robots.txtでDisallow", file=sys.stderr)
            return
        html = getter(chain, COCOS_BASE + parsers.COCOS_FAIR_PATH)
        st["list_requests"] += 1
        try:
            sections = parsers.parse_cocos_fair_page(html)
        except ValueError as e:
            print(f"[warn] cocos {e}", file=sys.stderr)
            return
        for sec in sections:
            if not sec["items"]:
                print(f"[warn] cocos フェア「{sec['title']}」: 価格が1件も取れない(構造変更の疑い)", file=sys.stderr)
                complete = False
                continue
            for it in sec["items"]:
                if any(w in it["name"] for w in exclude_words):
                    continue  # 「追加〜」等のトッピングは単品の商品ではないので記録しない
                if it["pid"] in entries:
                    continue
                entries[it["pid"]] = {
                    "pid": it["pid"], "name": it["name"], "price": it["price"], "price_max": None,
                    "price_excl_tax": it["price_excl_tax"], "fair": sec["title"],
                    "official_url": COCOS_BASE + (it["link"] or parsers.COCOS_FAIR_PATH),
                }
        if not entries:
            print("[warn] cocos: 商品が0件(構造変更の疑い。この回は終了判定をしない)", file=sys.stderr)
            return
    except BlockedError as e:
        run.block("list", e)
        return
    except Exception as e:  # noqa: BLE001
        print(f"[warn] cocos 一覧取得失敗: {e}", file=sys.stderr)
        return

    # 定番(2026-11-30から): グランドメニュー等のカテゴリページを同じ形式で読み、
    # limited_kind="定番"・fair=ページの見出し(h1)で記録する。開始日は付けない。
    # ページ単位の失敗は、その回は終了判定をしない(complete=False)。定番が1件も
    # 読めなかった回は、記録済みの定番を終了判定の対象から外して守る。
    saved = {p["product_id"]: p for p in load_chain_products(chain)}
    new_fair = sum(1 for pid in entries if pid not in saved)
    regular_cap = max(0, int(CONFIG.get("cocos_regular_max_new_per_run", 20)) - new_fair)
    new_regular = 0
    regular_items_total = 0
    present_extra: set[str] = set()
    try:
        for path, fallback_name in parsers.COCOS_REGULAR_PAGES:
            try:
                if not robots.allowed(COCOS_BASE, path):
                    print(f"[warn] cocos 定番ページ {path}: robots.txtでDisallow", file=sys.stderr)
                    complete = False
                    continue
                raw = getter(chain, COCOS_BASE + path)
                st["list_requests"] += 1
                page = parsers.parse_cocos_menu_list(raw)
            except BlockedError:
                raise
            except Exception as e:  # noqa: BLE001
                print(f"[warn] cocos 定番ページ {path}: {e}", file=sys.stderr)
                complete = False
                continue
            if not page["items"] and any(
                    p.get("limited_kind") == "定番"
                    and ("www.cocos-jpn.co.jp" + path) in (p.get("source_list") or [])
                    for p in saved.values()):
                # 記録済みの定番があるページが0件になった回は、そのページの崩れの疑いとして
                # 終了判定をしない(1ページだけ崩れた場合の誤終了を防ぐ)
                print(f"[warn] cocos 定番ページ {path}: 記録済みの定番があるのに0件(構造変更の疑い)", file=sys.stderr)
                complete = False
            title = page["title"] or fallback_name
            for it in page["items"]:
                if any(w in it["name"] for w in exclude_words):
                    continue  # フェア側と同じく「追加〜」等のトッピングは記録しない
                regular_items_total += 1
                if it["pid"] in entries:
                    continue
                if it["pid"] not in saved:
                    new_regular += 1
                    if new_regular > regular_cap:
                        continue
                entries[it["pid"]] = {
                    "pid": it["pid"], "name": it["name"], "price": it["price"], "price_max": None,
                    "price_excl_tax": it["price_excl_tax"], "fair": title,
                    "official_url": COCOS_BASE + (it["link"] or path),
                    "regular": True, "page_path": path,
                }
    except BlockedError as e:
        run.block("list", e)
        return
    if not regular_items_total:
        present_extra = {pid for pid, p in saved.items() if p.get("limited_kind") == "定番"}

    all_names = [e["name"] for e in entries.values()]
    news_path = f"/news/{today[:4]}/menu/"

    def news_loader():
        if not robots.allowed(COCOS_BASE, news_path):
            return []
        got = parsers.parse_cocos_news(getter(chain, COCOS_BASE + news_path))
        st["detail_requests"] += 1
        return [{"title": n["title"], "text": n["text"], "date": n["date"], "url": n["url"]} for n in got]

    news = PressSources(news_loader)

    def build(e):
        p = base_product(chain, e["pid"], e["name"], now, today)
        p["fair"] = e["fair"]
        p["limited_kind"] = "定番" if e.get("regular") else "フェア"
        p["price_excl_tax"] = e["price_excl_tax"]
        p["price_note"] = "税込。税抜は公式サイトの表示"
        set_initial_price(p, e["price"], None, today)
        p["official_url"] = e["official_url"]
        p["stores_note"] = COCOS_STORES_NOTE
        p["source_list"] = ["www.cocos-jpn.co.jp" + (e.get("page_path") or parsers.COCOS_FAIR_PATH)]
        return p

    def refresh(p, e):
        p["fair"] = e["fair"]
        p["price_excl_tax"] = e["price_excl_tax"]
        if e["official_url"] != p.get("official_url"):
            p["official_url"] = e["official_url"]

    # 終了予定(2026-12-14から): ココスの公式ニュース記事の本文に「※1月下旬に販売終了予定です」のように
    # 旬単位で書かれる。販売中のフェア商品のうち news_url を持つ(開始日の照合に使った記事がある)ものについて、
    # その記事を **URLごとに1回だけ** 取って読む。同じ記事を持つ商品には同じ結果を入れる(記事は1商品とは限らない)。
    # 取れた商品は planned_end_text が入るので次回以降は対象外。取れなかった商品は planned_end_search_runs を
    # 数え、PLANNED_END_SEARCH_RUNS_MAX 回で諦める。呼び出しは enrich の中(開始日の照合の直後)にして、
    # run.finish が商品を保存する前に値が入るようにしている(既存商品にもさかのぼって効く)。
    article_cache: dict[str, str | None] = {}
    budget = {"out": False}

    def article_text(url: str) -> str | None:
        """記事本文の平文。同じURLは1回だけ取る。取れなかった(404・取得失敗)ときは None(その回は再取得しない)。
        1回の実行あたりの上限に達したら静かに諦める(None・budget["out"]。試行回数は数えない)。
        ブロック(BlockedError)は握りつぶさず呼び出し側(run.finish)に任せて止める。"""
        if url in article_cache:
            return article_cache[url]
        if budget["out"]:
            return None
        path = url[len(COCOS_BASE):]
        try:
            if not robots.allowed(COCOS_BASE, path):
                article_cache[url] = None
                return None
            html = getter(chain, url)
            st["detail_requests"] += 1
        except BlockedError:
            raise
        except NotFoundError as ex:
            print(f"[warn] cocos 記事本文 {path}: {ex}", file=sys.stderr)
            article_cache[url] = None
            return None
        except Exception as ex:  # noqa: BLE001
            if "リクエスト上限" in str(ex):
                budget["out"] = True
                print(f"[info] cocos: リクエスト上限のため記事本文の取得は次回へ({path})", file=sys.stderr)
                return None
            print(f"[warn] cocos 記事本文 {path}: {ex}", file=sys.stderr)
            article_cache[url] = None
            return None
        article_cache[url] = parsers.strip_html(html)
        return article_cache[url]

    def enrich_planned_end(p) -> None:
        url = p.get("news_url") or ""
        if (p.get("status") == "ended" or p.get("planned_end_text") or not url.startswith(COCOS_BASE + "/")
                or int(p.get("planned_end_search_runs") or 0) >= PLANNED_END_SEARCH_RUNS_MAX):
            return
        try:
            ref = datetime.date.fromisoformat(p.get("news_date") or "")
        except ValueError:
            return
        text = article_text(url)
        if url not in article_cache:
            return  # 上限に当たって取れなかった回は試行に数えない
        end = parsers.planned_end_phrase_in_text(text, ref) if text else None
        if end:
            p["planned_end_text"] = end
            p["planned_end_source"] = "official_news_body"
        else:
            p["planned_end_search_runs"] = int(p.get("planned_end_search_runs") or 0) + 1

    def enrich(p, e, is_new):
        if e.get("regular"):
            return  # 定番に開始日・終了予定は付けない
        if needs_launch(p) and (is_new or int(p.get("launch_search_runs") or 0) < LAUNCH_SEARCH_RUNS_MAX):
            hit = find_launch(p["name"], news.get(), launch_ref(p), all_names)
            base = re.split(r"[～〜~]", p["name"])[0]  # デニーズと同じく、副題(～以降)を落とした名前でも照合する
            if hit is None and base != p["name"]:
                hit = find_launch(base, news.get(), launch_ref(p), all_names)
            if hit is None and p.get("fair"):
                hit = find_launch(p["fair"], news.get(), launch_ref(p), [])
                if hit:
                    hit["via"] = "fair"  # 商品名でなくフェア名での照合(本文由来と同じく「ずれることがある」扱い)
            if hit:
                apply_launch(p, hit, "official_news")
                if hit.get("via") == "fair":
                    p["launch_date_source"] = "official_news_fair"
            else:
                p["launch_search_runs"] = int(p.get("launch_search_runs") or 0) + 1
        enrich_planned_end(p)

    run.finish(entries, complete, build, refresh, enrich, present_extra=present_extra or None)


# ---------------------------------------------------------------------------
# ジョイフル
# ---------------------------------------------------------------------------

JOYFULL_BASE = parsers.JOYFULL_BASE
JOYFULL_STORES_NOTE = "関東エリア店舗(東京都・埼玉県・千葉県・群馬県・栃木県・茨城県・福島県)では、メニューや価格が異なる場合があります"


def crawl_joyfull(getter, pending: dict, stats: dict, today: str | None = None) -> None:
    """ジョイフル: 「季節・期間限定」の一覧(/menu?category=19)から商品名・価格(全角￥の税抜＋税込併記)を、
    商品ページ(/menu/<数値ID>)のパンくずからフェア名を取る。識別キーは商品ページの数値ID。
    商品ページは、まだ記録していない商品と、フェア名が保存されていない既存商品だけ取る
    (記録済みでフェア名のある商品は保存済みのフェア名を使う。フェア名はほぼ変わらないので、
    毎日の取得を減らし、件数が増えたときに上限へ当たって不完全扱いになる詰まりも防ぐ)。
    一覧の枠が無い・0件の回、表示件数(該当件数)より取れた商品が少ない回、取るべき商品ページが
    取れない・パンくずが読めない回は「一覧が不完全(構造変更の疑い)」として終了判定をしない。
    開始日は、まず商品名の先頭の告知「【YYYY年M月D日(曜)H時より販売】」(年まで含む一次情報)、
    次にお知らせ(メニュー分類)の見出しを商品名・フェア名で照合できたときだけ使う。取れなければ記録開始日。
    定番(2026-11-29から): 他のカテゴリ(グランドメニュー・ランチメニュー・モーニング・キッズメニュー・
    デザート・ドリンク・テイクアウトメニュー)の一覧も同じ形式で読み、limited_kind="定番"・fair=カテゴリ名で
    記録する。商品ページは取らない。開始日は付けない。表示はビッグボーイと同じく記録だけ先行する。"""
    chain = "joyfull"
    run = Run(chain, pending, stats, today)
    st, today, now = run.st, run.today, run.now
    robots = Robots(getter, chain, st)
    complete = True
    entries: dict[str, dict] = {}
    present_extra: set[str] = set()
    try:
        if not robots.allowed(JOYFULL_BASE, parsers.JOYFULL_LIST_PATH):
            print("[skip] joyfull: robots.txtでDisallow", file=sys.stderr)
            return
        html = getter(chain, JOYFULL_BASE + parsers.JOYFULL_LIST_PATH)
        st["list_requests"] += 1
        try:
            page = parsers.parse_joyfull_category(html)
        except ValueError as e:
            print(f"[warn] joyfull {e}", file=sys.stderr)
            return
        if not page["items"]:
            print("[warn] joyfull: 商品が0件(構造変更の疑い。この回は終了判定をしない)", file=sys.stderr)
            return
        if page["declared_count"] is not None and len(page["items"]) < page["declared_count"]:
            print(f"[warn] joyfull: 表示{page['declared_count']}件のうち{len(page['items'])}件しか価格が取れない"
                  "(構造変更の疑い)", file=sys.stderr)
            complete = False
        fair_list_pids = {it["pid"] for it in page["items"]}
        for it in page["items"]:
            url = JOYFULL_BASE + it["link"]
            saved = load_product(chain, it["pid"])
            if saved is not None and saved.get("fair"):
                # 記録済みでフェア名も保存されている商品は、商品ページを取り直さない
                # (モルのレビュー指摘、2026-11-23)
                fair = saved["fair"]
            else:
                if not robots.allowed(JOYFULL_BASE, it["link"]):
                    complete = False
                    continue
                try:
                    detail = getter(chain, url)
                    st["detail_requests"] += 1
                    fair = parsers.parse_joyfull_detail(detail)["fair"]
                except BlockedError:
                    raise
                except Exception as e:  # noqa: BLE001  取得失敗・構造変更
                    print(f"[warn] joyfull 商品 {it['link']}: {e}", file=sys.stderr)
                    complete = False
                    continue
            entries[it["pid"]] = {
                "pid": it["pid"], "name": it["name"], "price": it["price"], "price_max": None,
                "price_excl_tax": it["price_excl_tax"], "fair": fair,
                "listed_launch": it["listed_launch"], "official_url": url,
            }
        # 定番(2026-11-29から): 他のカテゴリの一覧も同じ形式で読む。商品ページは取らない
        # (所属はカテゴリ名で足りる)。同じ商品が複数カテゴリに載るときは、先に読んだ
        # カテゴリ(グランドメニュー優先)の所属で記録する。カテゴリ単位で失敗・不完全な回は
        # 終了判定をしない。新規の定番は、新規フェアとの合計が歯止めの下限を超えないよう、
        # 上限からその回の新規フェア件数を引いた分までだけ記録する(ビッグボーイと同じ)。
        new_fair = sum(1 for e in entries.values() if load_product(chain, e["pid"]) is None)
        regular_cap = max(0, int(CONFIG.get("joyfull_regular_max_new_per_run", 20)) - new_fair)
        new_regular = 0
        regular_items_total = 0
        recorded_regular = on_sale_regulars(chain)
        vanished_cats: list[str] = []
        for cid, cname in parsers.JOYFULL_REGULAR_CATEGORIES:
            path = f"/menu?category={cid}"
            try:
                if not robots.allowed(JOYFULL_BASE, path):
                    print(f"[warn] joyfull: robots.txtで定番カテゴリ{cid}がDisallow", file=sys.stderr)
                    complete = False
                    continue
                rhtml = getter(chain, JOYFULL_BASE + path)
                st["list_requests"] += 1
                rpage = parsers.parse_joyfull_category(rhtml, cname)
            except BlockedError:
                raise
            except Exception as e:  # noqa: BLE001  カテゴリ単位の失敗は終了判定を止めて続行
                print(f"[warn] joyfull 定番カテゴリ{cid}({cname}): {e}", file=sys.stderr)
                complete = False
                continue
            if rpage["declared_count"] is not None and len(rpage["items"]) < rpage["declared_count"]:
                print(f"[warn] joyfull 定番カテゴリ{cid}({cname}): 表示{rpage['declared_count']}件のうち"
                      f"{len(rpage['items'])}件しか価格が取れない(構造変更の疑い)", file=sys.stderr)
                complete = False
            if not rpage["items"] and any(
                    f"www.joyfull.co.jp{path}" in (p.get("source_list") or []) for p in recorded_regular):
                # 表示件数が読めない(declared_count なし)ままカテゴリが0件になっても、上の件数の差では
                # 気づけない。記録済みの定番があるカテゴリが0件になった回は、崩れの疑いとして終了判定をしない
                print(f"[warn] joyfull 定番カテゴリ{cid}({cname}): 記録済みの定番があるのに0件(構造変更の疑い)",
                      file=sys.stderr)
                vanished_cats.append(cname)
            regular_items_total += len(rpage["items"])
            for it in rpage["items"]:
                if it["pid"] in entries or it["pid"] in fair_list_pids:
                    # フェアの一覧に載っている商品は定番側では扱わない(商品ページが取れない回に
                    # 定番として記録されてしまうのを防ぐ)
                    continue
                entry = {
                    "pid": it["pid"], "name": it["name"], "price": it["price"], "price_max": None,
                    "price_excl_tax": it["price_excl_tax"], "fair": cname,
                    "listed_launch": None, "official_url": JOYFULL_BASE + it["link"],
                    "regular": True, "source": f"www.joyfull.co.jp{path}",
                }
                if load_product(chain, it["pid"]) is None:
                    new_regular += 1
                    if new_regular > regular_cap:
                        present_extra.add(it["pid"])
                        continue
                entries[it["pid"]] = entry
        if not regular_items_total:
            # 定番が1件も読めない回は、記録済みの定番を終了判定の対象から外して守る
            print("[warn] joyfull: 定番が1件も取れない(この回は定番の終了判定をしない)", file=sys.stderr)
            present_extra |= {p["product_id"] for p in load_chain_products(chain)
                              if p.get("limited_kind") == "定番"}
        elif vanished_cats:
            complete = False  # 一部のカテゴリだけが0件になった回(全部0件の回は上で定番だけを守る)
    except BlockedError as e:
        run.block("list", e)
        return
    except Exception as e:  # noqa: BLE001
        print(f"[warn] joyfull 一覧取得失敗: {e}", file=sys.stderr)
        return

    all_names = [e["name"] for e in entries.values()]

    def news_loader():
        if not robots.allowed(JOYFULL_BASE, parsers.JOYFULL_NEWS_PATH):
            return []
        got = parsers.parse_joyfull_news(getter(chain, JOYFULL_BASE + parsers.JOYFULL_NEWS_PATH))
        st["detail_requests"] += 1
        return [{"title": n["title"], "text": "", "date": n["date"], "url": n["url"]} for n in got]

    news = PressSources(news_loader)

    def build(e):
        p = base_product(chain, e["pid"], e["name"], now, today)
        p["fair"] = e["fair"]
        p["limited_kind"] = "定番" if e.get("regular") else "フェア"
        p["price_excl_tax"] = e["price_excl_tax"]
        p["price_note"] = "税込。税抜は公式サイトの表示"
        set_initial_price(p, e["price"], None, today)
        p["official_url"] = e["official_url"]
        p["stores_note"] = JOYFULL_STORES_NOTE
        p["source_list"] = [e.get("source") or "www.joyfull.co.jp/menu?category=19"]
        return p

    def refresh(p, e):
        if e.get("regular") and p.get("limited_kind") != "定番":
            p["limited_kind"] = "定番"  # フェアが終わって定番メニューに残った商品は、定番として扱う
        if e["fair"]:
            p["fair"] = e["fair"]
        if e["name"] and p["name"] != e["name"]:
            # 識別キーは数値IDで安定しているので、名前は一覧の表示に追随させる
            # (「」の除去など、記録済みの名前の表記も次の巡回でそろう)
            p["name"] = e["name"]
        p["price_excl_tax"] = e["price_excl_tax"]

    def enrich(p, e, is_new):
        if e.get("regular"):
            return  # 定番に開始日は付けない
        if not (needs_launch(p) and (is_new or int(p.get("launch_search_runs") or 0) < LAUNCH_SEARCH_RUNS_MAX)):
            return
        if e.get("listed_launch"):
            # 商品名の先頭の告知(公式の一覧の表示そのもの)が最も確かな一次情報
            p["launch_date"] = e["listed_launch"]
            p["launch_date_source"] = "official_menu"
            return
        hit = find_launch(p["name"], news.get(), launch_ref(p), all_names)
        if hit is None and p.get("fair"):
            hit = find_launch(p["fair"], news.get(), launch_ref(p), [])
            if hit:
                hit["via"] = "fair"  # フェア名での照合(商品ごとの開始日とずれることがある扱い)
        if hit:
            apply_launch(p, hit, "official_news")
            if hit.get("via") == "fair":
                p["launch_date_source"] = "official_news_fair"
        else:
            p["launch_search_runs"] = int(p.get("launch_search_runs") or 0) + 1

    run.finish(entries, complete, build, refresh, enrich, present_extra=present_extra or None)


# ステーキのどん
# ---------------------------------------------------------------------------

STEAKDON_BASE = parsers.STEAKDON_BASE


def crawl_steakdon(getter, pending: dict, stats: dict, today: str | None = None) -> None:
    """ステーキのどん: メニューの「フェアメニュー」カテゴリページ
    (fmenu_list.html?fmenu_categ_id=94)の商品名・価格を取る。バナー側のフェアページ
    (campaign_fair.html)は価格が画像の中だけなので巡回しない。商品詳細ページは一覧と同じ
    名前・価格しか載っていないため取らない(識別キーは一覧のリンクの fmenu_item_id)。
    見出し・一覧の枠が無い回、価格が1件も取れない回、一部の商品の名前・価格が読めない回は
    「一覧が不完全(構造変更の疑い)」として終了判定をしない。
    開始日は /news.html の見出しを商品名で照合できたときだけ使う(フェア名は商品ごとに
    一覧へ載らないため、フェア名での照合はしない)。取れなければ記録開始日。
    終了はカテゴリページからの消失で判定する(共通エンジン)。
    定番(2026-11-29から): 他のカテゴリページ(STEAKDON_REGULAR_CATEGORY_IDS)も同じ形式で読み、
    limited_kind="定番"・fair=カテゴリページの見出しで記録する。開始日は付けない。
    表示はビッグボーイ・ジョイフルと同じく記録だけ先行する。"""
    chain = "steakdon"
    run = Run(chain, pending, stats, today)
    st, today, now = run.st, run.today, run.now
    robots = Robots(getter, chain, st)
    entries: dict[str, dict] = {}
    present_extra: set[str] = set()
    regular_ok = True
    skipped = 0
    try:
        if not robots.allowed(STEAKDON_BASE, parsers.STEAKDON_FAIR_LIST_PATH):
            print("[skip] steakdon: robots.txtでDisallow", file=sys.stderr)
            return
        html = getter(chain, STEAKDON_BASE + parsers.STEAKDON_FAIR_LIST_PATH)
        st["list_requests"] += 1
        try:
            page = parsers.parse_steakdon_fair_list(html)
        except ValueError as e:
            print(f"[warn] steakdon {e}", file=sys.stderr)
            return
        if not page["items"]:
            print("[warn] steakdon: 価格が1件も取れない(構造変更の疑い。この回は終了判定をしない)", file=sys.stderr)
            return
        skipped = page["skipped"]
        if skipped:
            print(f"[warn] steakdon: 名前・価格が読めない商品が{skipped}件ある(この回は終了判定をしない)", file=sys.stderr)
        for it in page["items"]:
            if it["pid"] in entries:
                continue
            entries[it["pid"]] = {
                "pid": it["pid"], "name": it["name"], "price": it["price"], "price_max": it["price_max"],
                "price_excl_tax": it["price_excl_tax"], "price_variants": it["price_variants"],
                "fair": page["title"], "official_url": STEAKDON_BASE + it["link"], "note": it["note"],
            }
        # 定番(2026-11-29から): 他のカテゴリページも同じ形式で読む。カテゴリ単位で失敗・
        # 読み飛ばしがある回は、その回は終了判定をしない。新規の定番は、新規フェアとの合計が
        # 歯止めの下限を超えないよう、上限からその回の新規フェア件数を引いた分まで(他チェーンと同じ)。
        recorded_ids = {p["product_id"] for p in load_chain_products(chain)}
        new_fair = sum(1 for e in entries.values() if load_product(chain, e["pid"]) is None)
        regular_cap = max(0, int(CONFIG.get("steakdon_regular_max_new_per_run", 15)) - new_fair)
        new_regular = 0
        regular_items_total = 0
        recorded_regular = on_sale_regulars(chain)
        vanished_cats: list[int] = []
        for cid in parsers.STEAKDON_REGULAR_CATEGORY_IDS:
            path = f"/fmenu_list.html?fmenu_categ_id={cid}"
            try:
                if not robots.allowed(STEAKDON_BASE, path):
                    print(f"[warn] steakdon: robots.txtで定番カテゴリ{cid}がDisallow", file=sys.stderr)
                    regular_ok = False
                    continue
                rhtml = getter(chain, STEAKDON_BASE + path)
                st["list_requests"] += 1
                rpage = parsers.parse_steakdon_fair_list(rhtml)
            except BlockedError:
                raise
            except Exception as e:  # noqa: BLE001  カテゴリ単位の失敗は終了判定を止めて続行
                print(f"[warn] steakdon 定番カテゴリ{cid}: {e}", file=sys.stderr)
                regular_ok = False
                continue
            if rpage["skipped"]:
                # 読めない商品が「記録済み」のものなら、消えたのと区別がつかないので終了判定を止める。
                # 記録したことのない商品(価格表示自体が無いドレッシング等)は、記録の対象外として扱う
                if any(pid in recorded_ids for pid in rpage["skipped_ids"]):
                    print(f"[warn] steakdon 定番カテゴリ{cid}: 記録済みの商品が読めなくなっている"
                          "(この回は終了判定をしない)", file=sys.stderr)
                    regular_ok = False
                else:
                    print(f"[warn] steakdon 定番カテゴリ{cid}: 名前・価格が読めない商品が"
                          f"{rpage['skipped']}件ある(未記録のものだけなので記録対象外として続行)",
                          file=sys.stderr)
            if not rpage["items"] and any(
                    f"www.steak-don.jp{path}" in (p.get("source_list") or []) for p in recorded_regular):
                # 見出し・枠は残ったまま商品のリンクが0件になった(skipped も0件)ときは、上の
                # skipped の検知に掛からない。記録済みの定番があるカテゴリが0件になった回は終了判定をしない
                print(f"[warn] steakdon 定番カテゴリ{cid}: 記録済みの定番があるのに0件(構造変更の疑い)",
                      file=sys.stderr)
                vanished_cats.append(cid)
            regular_items_total += len(rpage["items"])
            # ページの見出しに付いた実施時間などの注記は落とす(「ランチメニュー 17時まで実施！」→「ランチメニュー」)
            rtitle = re.sub(r"\s+[^ ]*実施！$", "", rpage["title"] or "")
            for it in rpage["items"]:
                if it["pid"] in entries:
                    continue
                entry = {
                    "pid": it["pid"], "name": it["name"], "price": it["price"], "price_max": it["price_max"],
                    "price_excl_tax": it["price_excl_tax"], "price_variants": it["price_variants"],
                    "fair": rtitle, "official_url": STEAKDON_BASE + it["link"], "note": it["note"],
                    "regular": True, "source": f"www.steak-don.jp{path}",
                }
                if load_product(chain, it["pid"]) is None:
                    new_regular += 1
                    if new_regular > regular_cap:
                        present_extra.add(it["pid"])
                        continue
                entries[it["pid"]] = entry
        if not regular_items_total:
            # 定番が1件も読めない回は、記録済みの定番を終了判定の対象から外して守る
            print("[warn] steakdon: 定番が1件も取れない(この回は定番の終了判定をしない)", file=sys.stderr)
            present_extra |= {p["product_id"] for p in load_chain_products(chain)
                              if p.get("limited_kind") == "定番"}
        elif vanished_cats:
            regular_ok = False  # 一部のカテゴリだけが0件になった回(全部0件の回は上で定番だけを守る)
    except BlockedError as e:
        run.block("list", e)
        return
    except Exception as e:  # noqa: BLE001
        print(f"[warn] steakdon 一覧取得失敗: {e}", file=sys.stderr)
        return

    all_names = [e["name"] for e in entries.values()]

    def news_loader():
        if not robots.allowed(STEAKDON_BASE, parsers.STEAKDON_NEWS_PATH):
            return []
        got = parsers.parse_steakdon_news(getter(chain, STEAKDON_BASE + parsers.STEAKDON_NEWS_PATH))
        st["detail_requests"] += 1
        return [{"title": n["title"], "text": n["text"], "date": n["date"], "url": n["url"]} for n in got]

    news = PressSources(news_loader)

    def build(e):
        p = base_product(chain, e["pid"], e["name"], now, today)
        p["fair"] = e["fair"]
        p["limited_kind"] = "定番" if e.get("regular") else "フェア"
        p["price_excl_tax"] = e["price_excl_tax"]
        p["price_note"] = "税込。税抜は公式サイトの表示"
        p["price_variants"] = e["price_variants"]
        set_initial_price(p, e["price"], e["price_max"], today)
        p["official_url"] = e["official_url"]
        p["stores_note"] = e["note"]
        p["source_list"] = [e.get("source") or "www.steak-don.jp" + parsers.STEAKDON_FAIR_LIST_PATH]
        return p

    def refresh(p, e):
        if e.get("regular") and p.get("limited_kind") != "定番":
            p["limited_kind"] = "定番"  # フェアが終わって定番メニューに残った商品は、定番として扱う
        p["fair"] = e["fair"]
        p["price_excl_tax"] = e["price_excl_tax"]
        p["price_variants"] = e["price_variants"]
        p["stores_note"] = e["note"]
        if e["official_url"] != p.get("official_url"):
            p["official_url"] = e["official_url"]

    def enrich(p, e, is_new):
        if e.get("regular"):
            return  # 定番に開始日は付けない
        if not (needs_launch(p) and (is_new or int(p.get("launch_search_runs") or 0) < LAUNCH_SEARCH_RUNS_MAX)):
            return
        hit = find_launch(p["name"], news.get(), launch_ref(p), all_names)
        if hit:
            apply_launch(p, hit, "official_news")
        else:
            p["launch_search_runs"] = int(p.get("launch_search_runs") or 0) + 1

    run.finish(entries, skipped == 0 and regular_ok, build, refresh, enrich,
               present_extra=present_extra or None)


# ---------------------------------------------------------------------------
# ジョリーパスタ
# ---------------------------------------------------------------------------

JOLLYPASTA_BASE = parsers.JOLLYPASTA_BASE
JOLLYPASTA_SEASON = parsers.JOLLYPASTA_SEASON_CATEGORY


def _jollypasta_name_match(name: str, src: dict, all_names: list[str]) -> bool:
    """商品名が記事の見出し・本文に出てくるか(find_launch と同じ照合: 正規化キーと、
    より長い別商品の名前の中での出現の差し引き)。"""
    keys = launch_name_keys(name)
    if not keys:
        return False
    comp = competitor_keys(name, all_names)
    title_n = parsers.normalize_name(src.get("title"))
    text_n = parsers.normalize_name(src.get("text"))
    return any(count_standalone(title_n, k, comp) > 0 or count_standalone(text_n, k, comp) > 0
               for k in keys)


def _jollypasta_quoted_match(name: str, src: dict, all_names: list[str]) -> bool:
    """記録対象②(フェア記事で名前が挙がった他カテゴリ商品の拾い上げ)専用の照合:
    記事本文のうち「」で囲まれた文字列だけを相手に、商品名が出てくるか。
    フェア商品名は記事の中で必ず「」で囲まれる(例: ★「焼きリンゴとバニラアイスのパイ」)一方、
    説明文の中の一般名(定番の「パンナコッタ」等)は囲まれない。全文を相手にすると説明文の
    一般名に定番が一致してフェア商品として記録されてしまい、定番はJSONから消えないため
    記録対象③のルールで終了もしない。開始日の照合(_jollypasta_name_match)は従来どおり
    見出し・本文の全文を相手にする。"""
    keys = launch_name_keys(name)
    if not keys:
        return False
    comp = competitor_keys(name, all_names)
    quoted = " ".join(re.findall(r"「([^」]*)」", src.get("text") or ""))
    quoted_n = parsers.normalize_name(quoted)
    return any(count_standalone(quoted_n, k, comp) > 0 for k in keys)


def _jollypasta_launch_hit(name: str, src: dict, ref: str, all_names: list[str]) -> dict | None:
    """1本のフェア記事から開始日の hit を作る。照合の窓(記録日の前120日〜後14日)の外の記事は使わない。
    見出し冒頭の日付(記事の launch_date)があればそれを最優先で使う(見出しの「12月1日(火)」は
    launch_date_from_text の対象語が続かないため、find_launch では拾えない)。
    見出しに日付が無い記事は find_launch(本文の「M月D日より」)に任せる。"""
    try:
        d = datetime.date.fromisoformat(src.get("date") or "")
        r = datetime.date.fromisoformat(ref)
    except ValueError:
        return None
    if not (r - datetime.timedelta(days=LAUNCH_WINDOW_BEFORE_DAYS) <= d
            <= r + datetime.timedelta(days=LAUNCH_WINDOW_AFTER_DAYS)):
        return None
    if not _jollypasta_name_match(name, src, all_names):
        return None
    if src.get("launch_date"):
        return {"launch_date": src["launch_date"], "title": src.get("title"),
                "url": src.get("url"), "date": src.get("date"), "via": "title"}
    return find_launch(name, [src], ref, all_names)


def _jollypasta_drop_continued(text: str) -> str:
    """「引き続き販売」の文を、照合用の本文から落とす。継続販売の告知は新発売の告知ではなく、
    その文で名前が出ただけの商品に、そのフェアの開始日が付いたり、フェア対象に拾われたりするのを防ぐ
    (例: 窯焼きチーズパスタフェアの記事で「牡蠣とほうれん草のバターソテーは引き続き販売します！」)。
    本文は ★ の行が <br> 区切りで並び、「引き続き」の文は最後の ★ 行と地続きになるため、
    文の区切り(。！)と ★ に加えて 」(商品名を囲む括弧の閉じ)でも割ってから落とす。"""
    parts = re.split(r"(?<=[。！」])|\s*★\s*", text or "")
    return " ".join(p for p in parts if "引き続き" not in p)


def crawl_jollypasta(getter, pending: dict, stats: dict, today: str | None = None) -> None:
    """ジョリーパスタ: メニューの正本はJSON(jp_menu.json)。記録対象は
    ①「季節のおすすめ」カテゴリの全商品、②フェア記事(ニュース一覧のメニュー分類で、見出しに
    「フェア」を含むもの)の本文で「」で囲まれて名前が挙がった他カテゴリの商品(説明文中の
    一般名には一致させない。_jollypasta_quoted_match)、③記録済みでJSONにまだ載っている商品、
    ④定番(2026-11-30から): ①②③の対象にならない未記録の商品を、limited_kind="定番"・
    fair=JSONのカテゴリ名で記録する(開始日は付けない。表示は他チェーンと同じく記録だけ先行)。
    価格が取れない商品は記録対象にしない。「季節のおすすめ」が0件の回、価格が1件も取れない回は
    「一覧が不完全(構造変更の疑い)」として終了判定をしない。
    開始日はフェア記事の見出し冒頭の日付・本文から取る。照合は**古い記事から順**に行い、
    最初に一致した記事の開始日を使う(新しいフェアの記事にも名前が出る「引き続き販売」の商品に、
    新しい開始日が付かないようにするため。「引き続き」の文自体も照合から落としている)。
    終了日は記事に明記されないため、JSONからの消失で判定する(共通エンジン)。"""
    chain = "jollypasta"
    run = Run(chain, pending, stats, today)
    st, today, now = run.st, run.today, run.now
    robots = Robots(getter, chain, st)
    complete = True
    entries: dict[str, dict] = {}
    try:
        if not robots.allowed(JOLLYPASTA_BASE, parsers.JOLLYPASTA_MENU_JSON_PATH):
            print("[skip] jollypasta: robots.txtでDisallow", file=sys.stderr)
            return
        raw = getter(chain, JOLLYPASTA_BASE + parsers.JOLLYPASTA_MENU_JSON_PATH)
        st["list_requests"] += 1
        try:
            products = parsers.parse_jollypasta_menu(raw)
        except ValueError as e:
            print(f"[warn] jollypasta {e}", file=sys.stderr)
            return
    except BlockedError as e:
        run.block("list", e)
        return
    except Exception as e:  # noqa: BLE001
        print(f"[warn] jollypasta 一覧取得失敗: {e}", file=sys.stderr)
        return

    by_pid = {p["pid"]: p for p in products}
    season_pids = {p["pid"] for p in products if p["category"] == JOLLYPASTA_SEASON}
    if not season_pids:
        print("[warn] jollypasta: 「季節のおすすめ」が0件(構造変更の疑い。この回は終了判定をしない)",
              file=sys.stderr)
        return
    if not any(by_pid[pid]["price"] is not None for pid in season_pids):
        print("[warn] jollypasta: 「季節のおすすめ」で価格が1件も取れない(構造変更の疑い)", file=sys.stderr)
        complete = False

    # フェア記事は、開始日の照合だけでなく他カテゴリのフェア商品の拾い上げにも使うので、ここでまとめて取る
    max_articles = int(CONFIG.get("jollypasta_news_max_articles", 6))
    sources: list[dict] = []
    news_broken = False        # ニュース一覧が取れなかった回は、定番の拾い上げをしない(下記)
    fair_articles_expected = 0
    try:
        if robots.allowed(JOLLYPASTA_BASE, parsers.JOLLYPASTA_NEWS_PATH):
            index = parsers.parse_jollypasta_news_index(
                getter(chain, JOLLYPASTA_BASE + parsers.JOLLYPASTA_NEWS_PATH))
            st["detail_requests"] += 1
            if not index:
                # 一覧が1行も読めない回は、フェア記事が「無い」のか、一覧のページ構造が崩れて
                # 読めなかったのか区別がつかない(パーサは構造違いを空のリストで返す)。
                # 「フェア記事が0件」と同じに扱うと、記事で名前が挙がるはずのフェア商品を
                # 定番として記録してしまうので、読めなかった回(news_broken)と同じ扱いにする
                print("[warn] jollypasta: ニュース一覧が1行も読めない(構造変更の疑い)", file=sys.stderr)
                news_broken = True
            fairs = [n for n in index if n["category"] == "メニュー" and "フェア" in n["title"]]
            fair_articles_expected = min(len(fairs), max_articles)
            for n in fairs[:max_articles]:
                path = n["url"][len(JOLLYPASTA_BASE):] if n["url"].startswith(JOLLYPASTA_BASE) else n["url"]
                if not robots.allowed(JOLLYPASTA_BASE, path):
                    continue
                try:
                    art = parsers.parse_jollypasta_news_article(getter(chain, n["url"]), n["url"])
                    st["detail_requests"] += 1
                except BlockedError:
                    raise
                except Exception as e:  # noqa: BLE001  記事1本の失敗は開始日なしで続行
                    print(f"[warn] jollypasta ニュース {n['url']}: {e}", file=sys.stderr)
                    continue
                if art:
                    art["text"] = _jollypasta_drop_continued(art["text"])
                    sources.append(art)
    except BlockedError as e:
        run.block("news", e)
        return
    except Exception as e:  # noqa: BLE001  ニュースが取れなくても季節カテゴリの記録は続ける
        print(f"[warn] jollypasta ニュース一覧取得失敗(開始日なしで続行): {e}", file=sys.stderr)
        sources = []
        news_broken = True
    sources.sort(key=lambda s: s.get("date") or "")  # 照合は古い記事を優先する

    all_names = [p["name"] for p in products]

    def matched_source(name: str) -> dict | None:
        for s in sources:
            if _jollypasta_name_match(name, s, all_names):
                return s
        return None

    def quoted_source(name: str) -> dict | None:
        # 記録対象②の判定用。本文の「」で囲まれた名前だけと照合する
        for s in sources:
            if _jollypasta_quoted_match(name, s, all_names):
                return s
        return None

    saved = {p["product_id"]: p for p in load_chain_products(chain)}
    targets: dict[str, dict] = {}
    for pid in season_pids:
        if by_pid[pid]["price"] is not None:
            targets[pid] = by_pid[pid]
    for p in products:
        if p["pid"] in targets or p["price"] is None:
            continue
        if quoted_source(p["name"]) is not None:
            targets[p["pid"]] = p
    for pid in saved:
        if pid in by_pid and pid not in targets:
            targets[pid] = by_pid[pid]  # 記録済みの商品は、JSONに現存する間は対象にし続ける(終了判定の前提)

    for pid, p in targets.items():
        src = matched_source(p["name"])
        fair = parsers.jollypasta_fair_name(src["title"]) if src else None
        if not fair:
            if pid in season_pids:
                fair = JOLLYPASTA_SEASON  # フェア記事で特定できない季節商品の仮置き
            elif pid in saved:
                fair = saved[pid].get("fair")
        entries[pid] = {
            "pid": pid, "name": p["name"], "price": p["price"], "price_max": None,
            "price_excl_tax": p["price_excl_tax"], "fair": fair,
            "official_url": p["official_url"],
        }
        if saved.get(pid, {}).get("limited_kind") == "定番" \
                and quoted_source(p["name"]) is not None:
            # 定番として記録した商品が、フェア記事で「」で名前が挙がった=フェア商品だった。
            # refresh で limited_kind を「フェア」に切り替える(記事より先にJSONに載った場合)
            entries[pid]["promote"] = True

    # 定番(2026-11-30から): フェアの対象にならず、まだ記録していない商品を
    # limited_kind="定番"・fair=JSONのカテゴリ名で記録する。開始日は付けない。
    # 新規の定番は、新規フェアとの合計が歯止めの下限を超えないよう、上限からその回の
    # 新規フェア件数を引いた分まで(他チェーンと同じ)。記録済みの定番は、上の
    # 「記録済みでJSONにまだ載っている商品」のルールで対象に入り続ける。
    # フェア記事が読めなかった回は定番の拾い上げをしない。記事で名前が挙がるはずのフェア商品を、
    # 照合できないまま定番として記録してしまうのを防ぐため(記録は翌日以降に回す)
    sweep_regulars = not news_broken and (bool(sources) or fair_articles_expected == 0)
    if not sweep_regulars:
        print("[warn] jollypasta: フェア記事が読めないため、この回は定番の拾い上げをしない",
              file=sys.stderr)
    new_fair = sum(1 for pid in targets if pid not in saved)
    regular_cap = max(0, int(CONFIG.get("jollypasta_regular_max_new_per_run", 20)) - new_fair)
    new_regular = 0
    for p in products:
        if not sweep_regulars:
            break
        if p["pid"] in targets or p["pid"] in saved or p["price"] is None:
            continue
        new_regular += 1
        if new_regular > regular_cap:
            continue
        entries[p["pid"]] = {
            "pid": p["pid"], "name": p["name"], "price": p["price"], "price_max": None,
            "price_excl_tax": p["price_excl_tax"], "fair": p["category"],
            "official_url": p["official_url"], "regular": True,
        }
    present_extra: set[str] = set()
    if not any(p["price"] is not None and p["pid"] not in season_pids for p in products):
        # 季節カテゴリの外の価格つき商品がJSONに1件も無い回は、JSONの定番側が崩れている疑い。
        # 記録済みの定番を終了判定の対象から外して守る(ふだんの回は、消えた定番は通常どおり終了する)
        present_extra = {pid for pid, p in saved.items() if p.get("limited_kind") == "定番"}

    if not entries:
        print("[warn] jollypasta: 記録対象が0件(構造変更の疑い。この回は終了判定をしない)", file=sys.stderr)
        return

    def build(e):
        p = base_product(chain, e["pid"], e["name"], now, today)
        p["fair"] = e["fair"]
        p["limited_kind"] = "定番" if e.get("regular") else "フェア"
        p["price_excl_tax"] = e["price_excl_tax"]
        p["price_note"] = "税込。税抜は公式サイトの表示"
        set_initial_price(p, e["price"], None, today)
        p["official_url"] = e["official_url"]
        p["source_list"] = ["www.jolly-pasta.co.jp" + parsers.JOLLYPASTA_MENU_JSON_PATH]
        return p

    def refresh(p, e):
        if e.get("promote") and p.get("limited_kind") == "定番":
            p["limited_kind"] = "フェア"  # 定番として記録した後にフェア商品だと分かったら切り替える
        # 仮置きの「季節のおすすめ」では、保存済みの具体的なフェア名を上書きしない
        # (フェア記事が一覧・取得上限の範囲から落ちた回に、販売中の季節商品のフェア名が
        # 正しい名前から仮置きに戻ってしまうのを防ぐ)。
        # 定番のままの商品は、所属名(カテゴリ名)をフェア記事の名前に書き換えない
        if p.get("limited_kind") != "定番" and e["fair"] and not (
                e["fair"] == JOLLYPASTA_SEASON
                and p.get("fair") not in (None, JOLLYPASTA_SEASON)):
            p["fair"] = e["fair"]
        if e["price_excl_tax"] is not None:
            p["price_excl_tax"] = e["price_excl_tax"]
        if e["official_url"] != p.get("official_url"):
            p["official_url"] = e["official_url"]

    def enrich(p, e, is_new):
        if e.get("regular"):
            return  # 定番に開始日は付けない
        if not (needs_launch(p) and (is_new or int(p.get("launch_search_runs") or 0) < LAUNCH_SEARCH_RUNS_MAX)):
            return
        hit = None
        for s in sources:  # 古い記事から順に照合し、最初に一致した記事の開始日を使う
            hit = _jollypasta_launch_hit(p["name"], s, launch_ref(p), all_names)
            if hit:
                break
        if hit is None:
            base = re.split(r"[～〜~]", p["name"])[0]  # デニーズと同じく、副題(～以降)を落とした名前でも照合する
            if base != p["name"]:
                for s in sources:
                    hit = _jollypasta_launch_hit(base, s, launch_ref(p), all_names)
                    if hit:
                        break
        if hit:
            apply_launch(p, hit, "official_news")
        else:
            p["launch_search_runs"] = int(p.get("launch_search_runs") or 0) + 1

    run.finish(entries, complete, build, refresh, enrich, present_extra=present_extra or None)


# ---------------------------------------------------------------------------
# 実行
# ---------------------------------------------------------------------------

def collect_problems(stats: dict[str, dict]) -> dict[str, list[str]]:
    """この実行で問題があったチェーンを種別ごとに集める(通知用)。

    list_failed は「一覧の取得・解析が完全には成功しなかった」チェーン。取得失敗・商品0件(構造変更の疑い)・
    急減・robots.txtで弾いた一覧など、list_ok が False で終わった経路すべてを含む。
    ただし、ブロック(blocked)・例外(errors)・歯止め(suspected_restructure。既存の「保留」通知がある)は
    重複させないため除く。詳細ページ単発の失敗(stats["failed"])は一時的なことが多く翌日に自動で再試行されるので、
    問題には数えない。"""
    return {
        "blocked": [c for c, s in stats.items() if s.get("blocked")],
        "list_failed": [c for c, s in stats.items()
                        if not s.get("list_ok") and not s.get("blocked") and not s.get("error")
                        and not s.get("suspected_restructure")],
        "errors": [c for c, s in stats.items() if s.get("error")],
    }


def update_health(pending: dict, stats: dict[str, dict], today: str) -> dict[str, int]:
    """チェーンごとの「連続で問題が出ている日数」を pending["_health"] に持ち、今回問題があった
    チェーンの日数を返す。日付で数えるので同じ日の再実行では増えず、1日でも空けば数え直す。
    今回巡回しなかったチェーン(チェーン指定の実行)は触らない。歯止めの保留は別に consecutive_days を持つ。"""
    health = pending.setdefault("_health", {})
    bad = {c for names in collect_problems(stats).values() for c in names}
    yesterday = (datetime.date.fromisoformat(today) - datetime.timedelta(days=1)).isoformat()
    streaks: dict[str, int] = {}
    for chain in stats:
        if chain not in bad:
            health.pop(chain, None)
            continue
        prev = health.get(chain) or {}
        n = int(prev.get("days", 0))
        if prev.get("last_date") != today:
            n = n + 1 if prev.get("last_date") == yesterday else 1
        health[chain] = {"days": n, "last_date": today}
        streaks[chain] = n
    if not health:
        pending.pop("_health", None)
    return streaks


def save_run_summary(stats: dict[str, dict], streaks: dict[str, int] | None = None) -> None:
    """この実行で新規に記録した商品数・終了を観測した商品数・問題があったチェーンを書き出す。
    notify.py が読む。

    日付(UTC/JSTのずれ)で数えると朝の実行で通知が出ない・手動実行で二重に通知が出る
    不具合が姉妹サイト(コンビニポチ)で起きたため、実行ごとに上書きする一時ファイル
    (gitには入れない)にする。

    形式: {"new": {...}, "ended": {...}, "suspected": {...},
           "blocked": [チェーン], "list_failed": [チェーン], "errors": [チェーン],
           "streaks": {チェーン: 連続日数}, "detail_failed": {チェーン: 詳細取得失敗件数}}
    """
    out = {
        "new": {chain: s.get("new_products", 0) for chain, s in stats.items()},
        "ended": {chain: s.get("ended", 0) for chain, s in stats.items()},
        "suspected": {chain: s["suspected_restructure"] for chain, s in stats.items()
                      if s.get("suspected_restructure")},
    }
    problems = collect_problems(stats)
    out.update(problems)
    out["streaks"] = streaks or {}
    listed = set(problems["list_failed"]) | set(problems["blocked"]) | set(problems["errors"])
    out["detail_failed"] = {c: s["failed"] for c, s in stats.items() if s.get("failed") and c not in listed}
    atomic_write_text(RUN_SUMMARY, json.dumps(out, ensure_ascii=False))


CRAWLERS = {"dennys": crawl_dennys, "jonathan": crawl_jonathan, "cocos": crawl_cocos, "bigboy": crawl_bigboy, "joyfull": crawl_joyfull, "steakdon": crawl_steakdon, "jollypasta": crawl_jollypasta}


def main(argv: list[str] | None = None) -> int:
    # 引数でチェーンを指定すると、そのチェーンだけ巡回する(例: crawl.py jonathan)。
    # 引数なしは全チェーン(Actionsの定期実行)
    argv = sys.argv[1:] if argv is None else argv
    unknown = [a for a in argv if a not in CRAWLERS]
    if unknown:
        print(f"不明なチェーン: {unknown} (指定できるのは {list(CRAWLERS)})", file=sys.stderr)
        return 2
    targets = [CRAWLERS[a] for a in argv] if argv else list(CRAWLERS.values())
    pending = load_json(PENDING_PATH, {})
    stats: dict[str, dict] = {}
    getter = Getter()
    started = time.monotonic()
    names = {v: k for k, v in CRAWLERS.items()}

    for fn in targets:
        try:
            fn(getter, pending, stats)
        except Exception as e:  # noqa: BLE001
            print(f"[error] {fn.__name__} で例外: {e}", file=sys.stderr)
            err_chain = names.get(fn)
            if err_chain:
                stats.setdefault(err_chain, new_stats())["error"] = f"{type(e).__name__}: {e}"

    streaks = update_health(pending, stats, today_jst())
    save_json(PENDING_PATH, pending, sort_keys=True)
    save_run_summary(stats, streaks)

    print("=== クロール結果 ===")
    for chain, s in stats.items():
        print(
            f"{chain}: 一覧等{s.get('list_requests', 0)}件 / 詳細{s.get('detail_requests', 0)}件 "
            f"(リクエスト計{getter.counts.get(chain, 0)}) / 記録対象として一覧に居た{s.get('limited_seen', 0)}件 "
            f"/ 新規{s.get('new_products', 0)}件 / 終了観測{s.get('ended', 0)}件 / 失敗{s.get('failed', 0)}件 "
            f"/ 一覧取得={'全部成功' if s.get('list_ok') else '一部失敗'} "
            f"/ ブロック={'あり' if s.get('blocked') else 'なし'}"
            + (f" / 例外={s['error']}" if s.get("error") else "")
        )
    print(f"所要時間: {time.monotonic() - started:.0f}秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())

