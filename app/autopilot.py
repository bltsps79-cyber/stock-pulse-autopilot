"""Autopilot v2.0 — $7,200 USD Low-Frequency Sniper Paper-Trading Engine.

Built directly from Cycle 1 (2026-12-08 -> 2026-12-22) forensic review lessons:
- Real $7,200 USD capital, 5 concentrated core whole-share holdings + ~10% tactical cash + 3 sniper bench stocks
- US Regular Market Hours ONLY (09:45-15:50 ET, Mon-Fri) -> zero weekend/stale-price phantom trades
- Max 1 trade per US trading night across the entire account (minimal nightly trading, PDT-safe)
- 72-hour per-ticker cooldown (prevents whipsaw)
- Strict company-specific catalyst filter (eliminates macro-headline panic selling & bottom-selling at RSI <= 40)
- 5,000-item seen_news_keys deduplication cache
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pandas as pd

from app.analytics import score_news_sentiment
from app.market_data import _fetch_yahoo_chart_raw, fetch_stock_snapshot, get_us_market_session
from app.smart_money import get_cached_smart_money

ET_TZ = ZoneInfo("America/New_York")
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SQLITE_PATH = DATA_DIR / "autopilot.db"

INITIAL_CAPITAL = 7200.0
MIN_CASH_FLOOR = 360.0  # Keep >= 5% cash buffer
MAX_POS_PCT = 26.0      # Cap any single stock at 26% of account
MAX_TRADES_PER_NIGHT = 1
TICKER_COOLDOWN_HOURS = 72.0

# Cycle 2 ($7,200 Real-Capital Low-Frequency Portfolio) built on 2026-12-22 live data
CORE_PORTFOLIO_DEF: dict[str, Any] = {
    "id": "REAL-7200",
    "code": "SNIPER-7200-V2",
    "name": "$7,200 實戰低頻狙擊組合（v2.0）",
    "style": "集中 5 股整股＋每晚最多 1 單",
    "risk_level": "中高成長（控波動去追高）",
    "target_cagr": "20%–35%",
    "market_direction": (
        "承接第一期驗證結果（AI 算力與電力基建大幅領漲、防禦股落後），但避開已衝上 RSI ~70 的過熱標的（AVGO/ANET/PLTR），"
        "聚焦估值合理（Fwd P/E 8.5x–24.7x）、RSI 位於 46–61 健康起漲區、且獲 SEC 13F／Form 4 聰明錢支持的 5 檔核心龍頭。"
    ),
    "logic": (
        "專為 $7,200 美元真實本金與香港時區「每晚盡量少交易」設計：\n"
        "1) 全部以乾淨整股配置（無零碎股），涵蓋 GPU 算力 (NVDA)、先進代工 (TSM)、AI 液冷電力 (VRT)、雲端搜尋 (GOOGL) 與 AWS 消費 (AMZN)，保留約 10% 現金當狙擊彈藥；\n"
        "2) 嚴格鎖定美股正常開盤時段（美東 09:45–15:50）才允許下單，徹底杜絕第一期週末過期價交易漏洞；\n"
        "3) 全帳戶每晚最多 1 筆交易、單標的冷卻 72 小時，完全避開 PDT 限制與手續費磨損；\n"
        "4) 廢除低勝率（25.6%）的泛用利空砍倉規則，RSI ≤ 40 嚴禁恐慌殺低，保留第一期勝率 98% 的「超跌低接」與「硬核公司利多加碼」。"
    ),
    "rebalance_rule": "僅於美東 09:45–15:50 交易｜每晚最多 1 單｜單股冷卻 72 小時｜RSI≤40 禁止利空砍倉",
    "strengths": [
        "100% 整股配置（10 NVDA / 4 TSM / 7 VRT / 4 GOOGL / 4 AMZN + ~$749 現金），可直接一鍵照單實盤操作。",
        "歷史 3 年年化 +43.3%、近 1 年 +12.1%（雙雙贏過 SPY 與 QQQ），且目前 5 檔皆未超買（RSI 46–61）。",
        "每晚 0–1 單極低頻紀律（平均每週僅 1–3 筆），香港晚上可安心睡覺，不觸碰美股 PDT 規則。",
        "修正第一期全部 5 大缺陷：禁止週末下單、禁止底部恐慌砍倉、過濾大盤雜訊標題、5,000 筆新聞去重。",
    ],
    "weaknesses": [
        "僅 5 檔集中持股，若單一公司財報爆雷對 $7,200 淨值影響可達 2%–4%，因此保留 10% 現金與尾盤 -10% 硬停損。",
        "AI 科技／基建相關權重約 58%，若美股發生系統性成長股殺估值，短期帳面回撤可能達 15%–25%。",
        "每晚限 1 單且冷卻 72 小時，在極端單日崩盤時調倉速度慢於高頻系統（換取不賣在阿呆谷的紀律）。",
    ],
    "holdings": [
        {
            "symbol": "NVDA",
            "target_shares": 10,
            "weight": 19.6,
            "reason": "AI GPU 算力龍頭｜RSI 46.2 剛翻多未過熱｜Fwd P/E 8.5x｜目標價空間 +63.5%",
        },
        {
            "symbol": "TSM",
            "target_shares": 4,
            "weight": 19.9,
            "reason": "先進製程獨佔｜Form 4 內部人 2 買 0 賣＋13F 偏加碼｜Fwd P/E 15.3x｜目標價 +65.4%",
        },
        {
            "symbol": "VRT",
            "target_shares": 7,
            "weight": 19.0,
            "reason": "AI 液冷與電源基建龍頭｜13F 機構 8+/2- 重倉｜剛突破 R1｜目標價 +57.3%",
        },
        {
            "symbol": "GOOGL",
            "target_shares": 4,
            "weight": 16.1,
            "reason": "低估 AI 搜尋雲端現金牛｜Fwd P/E 18.8x｜突破 R2｜低波動穩固組合底座",
        },
        {
            "symbol": "AMZN",
            "target_shares": 4,
            "weight": 15.0,
            "reason": "AWS 雲端＋零售利潤護城河｜13F 6+/3-｜跨消費防禦分散純晶片風險",
        },
    ],
    "sniper_bench": [
        {
            "symbol": "VST",
            "role": "AI 獨立發電高彈性替補",
            "trigger_hint": "待 RSI 回落至 ≤ 36 時動用現金狙擊低接（目前 RSI 65.3 不追高）",
        },
        {
            "symbol": "ETN",
            "role": "電網設備＋Form 4 5 買 0 賣替補",
            "trigger_hint": "待回測支撐 RSI ≤ 38 或突破強催化時納入替換",
        },
        {
            "symbol": "AVGO",
            "role": "客製化 AI ASIC 龍頭替補",
            "trigger_hint": "近兩週大漲 +30.5% 至 RSI 69.3，等回調降溫再分批接回",
        },
    ],
}

# Macro / noisy headline filters — NEVER trigger company-specific panic sells on these!
MACRO_NOISE_PATTERNS = [
    "dow jones", "dow futures", "s&p 500", "nasdaq futures", "stock market today",
    "premarket movers", "stocks to watch", "in focus", "wall street", "fed ",
    "treasury yield", "oil plunge", "market loss", "sees another", "dip buyers",
    "could fall", "might drop", "best stocks", "stocks to buy", "stocks to sell",
]

# Strict company-specific catalysts (v2.0)
HARD_BULL_PATTERNS = [
    ("earnings beat", "財報超預期"),
    ("beats estimates", "業績擊敗預期"),
    ("raises guidance", "上調財測指引"),
    ("upgrade", "機構調升評級"),
    ("price target raised", "目標價獲調升"),
    ("partnership", "簽署重大合作"),
    ("buyback", "宣布庫藏股回購"),
    ("record revenue", "營收創歷史新高"),
    ("contract", "贏得大型合約"),
    ("ai demand", "AI 訂單強勁"),
]

HARD_BEAR_PATTERNS = [
    ("earnings miss", "財報不如預期"),
    ("misses estimates", "業績遜於預期"),
    ("cuts guidance", "下調財測指引"),
    ("lowers guidance", "調降業績展望"),
    ("sec probe", "SEC 正式調查"),
    ("doj investigation", "司法部調查"),
    ("antitrust suit", "反壟斷正式起訴"),
    ("accounting", "會計帳務疑慮"),
    ("fraud", "舞弊指控"),
    ("recall", "產品重大召回"),
    ("ceo resigns", "執行長突發離職"),
]

# Permanent Cycle 1 historical archive (2026-12-08 -> 2026-12-22)
CYCLE_1_ARCHIVE_REVIEW: dict[str, Any] = {
    "review_number": 1,
    "timestamp": "2026-12-22T14:00:00+00:00",
    "date_label": "2026-12-08 → 2026-12-22（第 1 期 10 方案 $1M 實驗總結）",
    "total_return_pct": 7.20,
    "spy_return_pct": 1.33,
    "win_rate_pct": 66.2,
    "good_count": 143,
    "bad_count": 73,
    "leader": {"id": "S08", "name": "方案 08｜高折價超跌反彈逆向佈局", "return_pct": 13.88},
    "laggard": {"id": "S05", "name": "方案 05｜低回撤穩健 20%+ 複利核心", "return_pct": -1.13},
    "user_note": (
        "【第 1 期優缺點總結 → 升級為 $7,200 低頻 v2.0】\n"
        "✅ 優點：總報酬 +7.20% 完勝 SPY (+1.33%) 與 QQQ (+4.84%)；BUY 勝率高達 98.3%（超跌低接 97.8%、利多加碼 98.6%）；主動交易比躺平多賺 +0.50%。\n"
        "❌ 缺點：1) 泛用利空新聞避險勝率僅 25.6%（在 $119.22 底部連砍 NVDA 5 次賣飛 -18.6%）；2) 週末休市誤用過期價下單 31 筆；3) 過度交易 700+ 筆。\n"
        "🔧 v2.0 改版：資金聚焦 $7,200 實戰 5 股整股（NVDA/TSM/VRT/GOOGL/AMZN + 10% 現金），嚴格僅美股開盤時段交易、每晚最多 1 單、單股冷卻 72 小時、RSI≤40 鎖死利空砍倉。"
    ),
}


class StateStore:
    """Crash-safe key-value JSON store supporting PostgreSQL (cloud) or SQLite (local/GitHub)."""

    def __init__(self) -> None:
        self.db_url = os.environ.get("DATABASE_URL", "").strip()
        self.use_pg = bool(self.db_url.startswith("postgres"))
        if self.use_pg:
            self._init_pg()
        else:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            self._init_sqlite()

    def _pg_conn(self):
        import psycopg2

        return psycopg2.connect(self.db_url, connect_timeout=8)

    def _init_pg(self) -> None:
        with self._pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS autopilot_kv (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL,
                        updated_at TIMESTAMPTZ DEFAULT NOW()
                    )
                    """
                )
            conn.commit()

    def _init_sqlite(self) -> None:
        with sqlite3.connect(SQLITE_PATH) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS autopilot_kv (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def load(self, key: str) -> dict[str, Any] | None:
        try:
            if self.use_pg:
                with self._pg_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute("SELECT value FROM autopilot_kv WHERE key = %s", (key,))
                        row = cur.fetchone()
                        return json.loads(row[0]) if row else None
            else:
                with sqlite3.connect(SQLITE_PATH) as conn:
                    cur = conn.execute("SELECT value FROM autopilot_kv WHERE key = ?", (key,))
                    row = cur.fetchone()
                    return json.loads(row[0]) if row else None
        except Exception as exc:
            print(f"[autopilot.store] Load error ({key}): {exc}")
            return None

    def save(self, key: str, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False)
        now_iso = datetime.now(timezone.utc).isoformat()
        try:
            if self.use_pg:
                with self._pg_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO autopilot_kv (key, value, updated_at)
                            VALUES (%s, %s, NOW())
                            ON CONFLICT (key) DO UPDATE
                            SET value = EXCLUDED.value, updated_at = NOW()
                            """,
                            (key, raw),
                        )
                    conn.commit()
            else:
                with sqlite3.connect(SQLITE_PATH) as conn:
                    conn.execute(
                        """
                        INSERT INTO autopilot_kv (key, value, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                        """,
                        (key, raw, now_iso),
                    )
                    conn.commit()
        except Exception as exc:
            print(f"[autopilot.store] Save error ({key}): {exc}")


def analyze_news_catalyst_v2(title: str) -> dict[str, Any]:
    """Strict v2.0 news parser: separates genuine company catalysts from macro/clickbait noise."""
    sent = score_news_sentiment(title)
    lower = title.lower()

    is_macro_noise = any(pat in lower for pat in MACRO_NOISE_PATTERNS)
    bull_tags = [zh for pat, zh in HARD_BULL_PATTERNS if pat in lower]
    bear_tags = [zh for pat, zh in HARD_BEAR_PATTERNS if pat in lower]

    score = int(sent["score"])
    if is_macro_noise and not bull_tags and not bear_tags:
        return {
            "score": 0,
            "impact": "大盤雜訊(忽略)",
            "impact_code": "neutral",
            "catalysts": ["大盤/媒體雜訊過濾"],
            "is_hard_bull": False,
            "is_hard_bear": False,
            "is_noise": True,
        }

    is_hard_bull = bool(bull_tags) and not bool(bear_tags)
    is_hard_bear = bool(bear_tags) and not bool(bull_tags)

    if is_hard_bull:
        score = max(score, 60)
        impact, impact_code = "公司利多催化", "bullish"
    elif is_hard_bear:
        score = min(score, -60)
        impact, impact_code = "公司硬核利空", "bearish"
    elif score >= 40 and not is_macro_noise:
        impact, impact_code = "偏多資訊", "bullish"
    elif score <= -40 and not is_macro_noise:
        impact, impact_code = "偏空雜訊(觀察)", "neutral"
    else:
        impact, impact_code = "中性資訊", "neutral"

    tags = list(dict.fromkeys(bull_tags + bear_tags))[:3]
    return {
        "score": score,
        "impact": impact,
        "impact_code": impact_code,
        "catalysts": tags,
        "is_hard_bull": is_hard_bull,
        "is_hard_bear": is_hard_bear,
        "is_noise": is_macro_noise,
    }


def _is_regular_trading_window() -> tuple[bool, bool, str]:
    """Return (can_trade_now, is_late_session, et_date_str).
    Trading allowed ONLY Mon-Fri 09:45-15:50 America/New_York (avoids open/close noise & weekends).
    """
    now_et = datetime.now(ET_TZ)
    et_date = now_et.strftime("%Y-%m-%d")
    if now_et.weekday() >= 5:
        return False, False, et_date
    hhmm = now_et.hour * 60 + now_et.minute
    can_trade = 585 <= hhmm <= 950       # 09:45 - 15:50 ET
    is_late = 900 <= hhmm <= 950         # 15:00 - 15:50 ET (for confirmed stop-loss)
    return can_trade, is_late, et_date


_V2_BACKTEST_CACHE: dict[str, Any] = {}


def compute_v2_backtest() -> dict[str, Any]:
    """Compute 3Y backtest for the exact $7,200 5-stock portfolio vs SPY/QQQ."""
    global _V2_BACKTEST_CACHE
    now = time.time()
    if _V2_BACKTEST_CACHE and (now - _V2_BACKTEST_CACHE.get("_ts", 0)) < 1800.0:
        return _V2_BACKTEST_CACHE["data"]

    weights = {h["symbol"]: h["weight"] / 100.0 for h in CORE_PORTFOLIO_DEF["holdings"]}
    cash_w = max(0.0, 1.0 - sum(weights.values()))
    series: dict[str, pd.Series] = {}
    for sym in list(weights.keys()) + ["SPY", "QQQ"]:
        _, df = _fetch_yahoo_chart_raw(sym, range_str="3y", interval="1d")
        if df is not None and not df.empty:
            series[sym] = df["Close"]

    if not series:
        return {}

    df_all = pd.DataFrame(series).dropna()
    rets = df_all.pct_change().dropna()
    pf_ret = sum(rets[s] * w for s, w in weights.items() if s in rets) + cash_w * (0.04 / 252.0)

    def _calc(r: pd.Series) -> dict[str, float]:
        curve = (1.0 + r).cumprod()
        yrs = max(0.25, (curve.index[-1] - curve.index[0]).days / 365.25)
        cagr = ((curve.iloc[-1] / curve.iloc[0]) ** (1.0 / yrs) - 1.0) * 100.0
        r1y = ((curve.iloc[-1] / curve.iloc[-252]) - 1.0) * 100.0 if len(curve) >= 252 else 0.0
        vol = float(r.std() * math.sqrt(252) * 100.0)
        sh = (float(r.mean()) * 252 * 100.0 - 4.0) / vol if vol > 0 else 0.0
        dd = float(((curve / curve.cummax()) - 1.0).min() * 100.0)
        return {
            "cagr_3y": round(float(cagr), 2),
            "ret_1y": round(float(r1y), 2),
            "vol": round(vol, 2),
            "sharpe": round(sh, 2),
            "max_dd": round(dd, 2),
        }

    data = {
        "REAL-7200": _calc(pf_ret),
        "SPY": _calc(rets["SPY"]) if "SPY" in rets else {},
        "QQQ": _calc(rets["QQQ"]) if "QQQ" in rets else {},
    }
    _V2_BACKTEST_CACHE = {"_ts": now, "data": data}
    return data


class AutonomousTrader:
    """Autopilot v2.0 — $7,200 Real-Capital Low-Frequency Autonomous Sniper."""

    STATE_KEY = "autopilot_state_v2_7200"

    def __init__(self) -> None:
        self.store = StateStore()
        self.interval_sec = int(os.environ.get("AUTOPILOT_INTERVAL_SECONDS", "300"))
        self.webhook_url = os.environ.get("ALERT_WEBHOOK_URL", "").strip()
        self.is_running_cycle = False
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

        core_syms = [h["symbol"] for h in CORE_PORTFOLIO_DEF["holdings"]]
        bench_syms = [b["symbol"] for b in CORE_PORTFOLIO_DEF["sniper_bench"]]
        self.all_symbols = sorted(set(core_syms + bench_syms + ["SPY", "QQQ"]))

        self.state: dict[str, Any] = self._load_or_create_empty()
        self._live_snapshots: dict[str, dict[str, Any]] = {}

    def _load_or_create_empty(self) -> dict[str, Any]:
        loaded = self.store.load(self.STATE_KEY)
        if loaded and loaded.get("initialized"):
            return loaded
        now = datetime.now(timezone.utc)
        return {
            "version": "2.0-7200",
            "initialized": False,
            "started_at": now.isoformat(),
            "start_date": now.strftime("%Y-%m-%d"),
            "review_due_at": (now + timedelta(days=14)).isoformat(),
            "review_due_date": (now + timedelta(days=14)).strftime("%Y-%m-%d"),
            "review_reminder_sent": False,
            "cycle_count": 0,
            "last_cycle_at": None,
            "last_cycle_ms": 0,
            "news_read_total": 0,
            "seen_news_keys": [],
            "trades_by_et_date": {},  # {"2026-12-22": 1} -> enforces max 1 trade per US night
            "benchmarks": {"SPY": None, "QQQ": None},
            "last_prices": {},
            "portfolios": {},
            "actions": [],
            "news_log": [],
            "equity_history": [],
            "reviews": [CYCLE_1_ARCHIVE_REVIEW],
        }

    def _save(self) -> None:
        # 5,000 seen news keys prevents stale-news replay across multiple weeks
        self.state["seen_news_keys"] = self.state.get("seen_news_keys", [])[-5000:]
        self.state["actions"] = self.state.get("actions", [])[:250]
        self.state["news_log"] = self.state.get("news_log", [])[:120]
        self.state["equity_history"] = self.state.get("equity_history", [])[-300:]
        self.store.save(self.STATE_KEY, self.state)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _loop(self) -> None:
        await asyncio.sleep(2.0)
        while True:
            try:
                await self.run_cycle()
            except Exception as exc:
                print(f"[autopilot.v2] Loop error: {exc}")
            await asyncio.sleep(float(self.interval_sec))

    def _fetch_universe_sync(self) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
        snaps: dict[str, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = {pool.submit(fetch_stock_snapshot, sym): sym for sym in self.all_symbols}
            for f in as_completed(futs):
                sym = futs[f]
                try:
                    res = f.result()
                    if res and res.get("price") is not None:
                        snaps[sym] = res
                except Exception as exc:
                    print(f"[autopilot.v2] Fetch error for {sym}: {exc}")

        news_items: list[dict[str, Any]] = []
        seen_titles: set[str] = set()
        for sym, snap in snaps.items():
            if sym in ("SPY", "QQQ"):
                continue
            for n in snap.get("news", []):
                title = (n.get("title") or "").strip()
                key = f"{sym}:{title.lower()}"
                if not title or key in seen_titles:
                    continue
                seen_titles.add(key)
                cat = analyze_news_catalyst_v2(title)
                news_items.append(
                    {
                        "key": key,
                        "symbol": sym,
                        "title": title,
                        "publisher": n.get("publisher") or "Yahoo Finance",
                        "link": n.get("link") or "",
                        "published_at": n.get("published_at") or datetime.now(timezone.utc).isoformat(),
                        "read_at": datetime.now(timezone.utc).isoformat(),
                        "score": cat["score"],
                        "impact": cat["impact"],
                        "impact_code": cat["impact_code"],
                        "catalysts": cat["catalysts"],
                        "is_hard_bull": cat["is_hard_bull"],
                        "is_hard_bear": cat["is_hard_bear"],
                        "is_noise": cat["is_noise"],
                        "triggered_action": None,
                    }
                )
        news_items.sort(key=lambda x: x.get("published_at", ""), reverse=True)
        return snaps, news_items

    def _initialize_portfolio(self, snaps: dict[str, dict[str, Any]]) -> None:
        """Day-0 whole-share allocation of $7,200 USD across 5 core stocks + ~10% tactical cash."""
        now_iso = datetime.now(timezone.utc).isoformat()
        cash = INITIAL_CAPITAL
        positions: dict[str, Any] = {}
        init_actions: list[dict[str, Any]] = []

        for h in CORE_PORTFOLIO_DEF["holdings"]:
            sym = h["symbol"]
            snap = snaps.get(sym)
            if not snap or not snap.get("price"):
                continue
            price = float(snap["price"])
            # Compute whole shares cleanly within target allocation while keeping cash reserve
            desired_usd = INITIAL_CAPITAL * (h["weight"] / 100.0)
            shares = max(1, int(round(desired_usd / price)))
            while shares > 1 and (shares * price) > (cash - MIN_CASH_FLOOR):
                shares -= 1
            cost = round(shares * price, 2)
            if cost <= (cash - 200.0) and shares >= 1:
                cash = round(cash - cost, 2)
                positions[sym] = {
                    "symbol": sym,
                    "shares": float(shares),
                    "avg_cost": round(price, 2),
                    "target_weight": h["weight"],
                    "entry_at": now_iso,
                    "last_action_at": now_iso,
                }
                init_actions.append(
                    {
                        "id": f"V2-{sym}-INIT",
                        "timestamp": now_iso,
                        "strategy_id": CORE_PORTFOLIO_DEF["id"],
                        "strategy_name": CORE_PORTFOLIO_DEF["name"],
                        "symbol": sym,
                        "side": "BUY",
                        "trigger_type": "初始整股建倉",
                        "shares": float(shares),
                        "price": round(price, 2),
                        "amount": cost,
                        "reason": f"以 $7,200 本金整股建倉 {shares} 股：{h['reason']}",
                        "news_headline": None,
                        "realized_pnl": None,
                    }
                )

        self.state["portfolios"] = {
            CORE_PORTFOLIO_DEF["id"]: {
                "id": CORE_PORTFOLIO_DEF["id"],
                "name": CORE_PORTFOLIO_DEF["name"],
                "style": CORE_PORTFOLIO_DEF["style"],
                "initial_capital": INITIAL_CAPITAL,
                "cash": round(cash, 2),
                "realized_pnl": 0.0,
                "positions": positions,
                "action_count": len(positions),
            }
        }
        self.state["actions"] = init_actions + self.state.get("actions", [])
        self.state["benchmarks"] = {
            "SPY": float(snaps["SPY"]["price"]) if "SPY" in snaps else None,
            "QQQ": float(snaps["QQQ"]["price"]) if "QQQ" in snaps else None,
        }
        self.state["initialized"] = True

    def _cooldown_ok(self, pos: dict[str, Any] | None) -> bool:
        if not pos or not pos.get("last_action_at"):
            return True
        try:
            last_dt = datetime.fromisoformat(pos["last_action_at"])
            return (datetime.now(timezone.utc) - last_dt) >= timedelta(hours=TICKER_COOLDOWN_HOURS)
        except Exception:
            return True

    def _execute_whole_share_trade(
        self,
        pf: dict[str, Any],
        sym: str,
        side: str,
        shares: int,
        price: float,
        trigger_type: str,
        reason: str,
        et_date: str,
        news_headline: str | None = None,
    ) -> dict[str, Any] | None:
        shares = int(shares)
        if shares < 1 or price <= 0:
            return None

        now_iso = datetime.now(timezone.utc).isoformat()
        positions = pf["positions"]
        realized_pnl = None

        if side == "BUY":
            cost = round(shares * price, 2)
            # Enforce minimum cash floor ($360) so account always retains sniper buffer
            if (pf["cash"] - cost) < MIN_CASH_FLOOR:
                return None
            pf["cash"] = round(pf["cash"] - cost, 2)
            if sym in positions:
                pos = positions[sym]
                total_sh = int(round(pos["shares"])) + shares
                new_avg = ((pos["shares"] * pos["avg_cost"]) + (shares * price)) / total_sh
                pos["shares"] = float(total_sh)
                pos["avg_cost"] = round(new_avg, 2)
                pos["last_action_at"] = now_iso
            else:
                positions[sym] = {
                    "symbol": sym,
                    "shares": float(shares),
                    "avg_cost": round(price, 2),
                    "target_weight": 15.0,
                    "entry_at": now_iso,
                    "last_action_at": now_iso,
                }
            amount = cost
        else:  # SELL
            if sym not in positions:
                return None
            pos = positions[sym]
            held = int(round(pos["shares"]))
            sell_sh = min(shares, held)
            if sell_sh < 1:
                return None
            proceeds = round(sell_sh * price, 2)
            realized_pnl = round((price - pos["avg_cost"]) * sell_sh, 2)
            pf["cash"] = round(pf["cash"] + proceeds, 2)
            pf["realized_pnl"] = round(pf.get("realized_pnl", 0.0) + realized_pnl, 2)
            rem_sh = held - sell_sh
            if rem_sh <= 0:
                del positions[sym]
            else:
                pos["shares"] = float(rem_sh)
                pos["last_action_at"] = now_iso
            shares = sell_sh
            amount = proceeds

        pf["action_count"] = int(pf.get("action_count", 0)) + 1
        t_map = self.state.setdefault("trades_by_et_date", {})
        t_map[et_date] = int(t_map.get(et_date, 0)) + 1

        act = {
            "id": f"V2-{sym}-{int(time.time() * 1000) % 1000000}",
            "timestamp": now_iso,
            "strategy_id": pf["id"],
            "strategy_name": pf["name"],
            "symbol": sym,
            "side": side,
            "trigger_type": trigger_type,
            "shares": float(shares),
            "price": round(price, 2),
            "amount": amount,
            "reason": reason,
            "news_headline": news_headline,
            "realized_pnl": realized_pnl,
        }
        self.state["actions"].insert(0, act)
        return act

    def _portfolio_equity(self, pf: dict[str, Any], prices: dict[str, float]) -> float:
        eq = float(pf.get("cash", 0.0))
        for sym, pos in pf.get("positions", {}).items():
            eq += pos["shares"] * prices.get(sym, pos["avg_cost"])
        return round(eq, 2)

    def _evaluate_low_frequency_decisions(
        self, snaps: dict[str, dict[str, Any]], fresh_news: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Strict low-frequency sniper engine:
        - US Regular Market Hours ONLY (09:45-15:50 ET Mon-Fri)
        - Max 1 trade per US night across the whole $7,200 account
        - 72-hour cooldown per stock
        - Whole shares only
        """
        can_trade, is_late_session, et_date = _is_regular_trading_window()
        if not can_trade:
            return []

        trades_tonight = int((self.state.get("trades_by_et_date") or {}).get(et_date, 0))
        if trades_tonight >= MAX_TRADES_PER_NIGHT:
            return []

        pf = self.state.get("portfolios", {}).get(CORE_PORTFOLIO_DEF["id"])
        if not pf:
            return []

        prices = {sym: float(s["price"]) for sym, s in snaps.items() if s.get("price")}
        total_eq = self._portfolio_equity(pf, prices)
        if total_eq <= 0:
            return []

        news_by_sym: dict[str, list[dict[str, Any]]] = {}
        for n in fresh_news:
            news_by_sym.setdefault(n["symbol"], []).append(n)

        # Priority 1: Protect capital or lock high profit on existing holdings (strict rules!)
        for sym in list(pf["positions"].keys()):
            pos = pf["positions"].get(sym)
            snap = snaps.get(sym)
            if not pos or not snap or not self._cooldown_ok(pos):
                continue

            held = int(round(pos["shares"]))
            price = float(snap["price"])
            chg_pct = float(snap.get("change_pct") or 0.0)
            tech = snap.get("technical") or {}
            rsi = float(tech.get("rsi14") or 50.0)
            tech_score = int(tech.get("score") or 50)
            pnl_pct = ((price - pos["avg_cost"]) / pos["avg_cost"]) * 100.0 if pos["avg_cost"] > 0 else 0.0
            sym_news = news_by_sym.get(sym, [])
            hard_bear = [n for n in sym_news if n.get("is_hard_bear")]

            # Rule 1A: Late-Session Confirmed Stop-Loss (-10% + weak technicals + >=15:00 ET)
            if is_late_session and pnl_pct <= -10.0 and tech_score <= 35:
                sell_sh = max(1, held // 2)
                act = self._execute_whole_share_trade(
                    pf, sym, "SELL", sell_sh, price, "尾盤確認停損",
                    f"美股尾盤確認虧損達 {pnl_pct:.1f}%（觸及 -10% 停損線）且技術評分轉弱至 {tech_score}，減碼 {sell_sh} 股保護本金。",
                    et_date,
                )
                if act:
                    return [act]

            # Rule 1B: Hard Company-Specific Bearish Event ONLY (NEVER sell if RSI <= 40 oversold!)
            if hard_bear and chg_pct <= -3.0 and rsi > 40.0:
                top_bear = hard_bear[0]
                cats = "、".join(top_bear["catalysts"])
                sell_sh = max(1, int(round(held * 0.25)))
                act = self._execute_whole_share_trade(
                    pf, sym, "SELL", sell_sh, price, "公司硬核利空減碼",
                    f"偵測到公司專屬重大利空（{cats}）且當日實質重挫 {chg_pct:+.2f}%（RSI {rsi:.1f} 未超賣），謹慎減碼 {sell_sh} 股避險。",
                    et_date,
                    news_headline=top_bear["title"],
                )
                if act:
                    top_bear["triggered_action"] = f"SELL {sell_sh} {sym}"
                    return [act]

            # Rule 1C: Overbought Take-Profit (+18% gain + RSI >= 72)
            if pnl_pct >= 18.0 and rsi >= 72.0 and held >= 2:
                sell_sh = max(1, int(round(held * 0.25)))
                act = self._execute_whole_share_trade(
                    pf, sym, "SELL", sell_sh, price, "超買分批停利",
                    f"持倉大漲 +{pnl_pct:.1f}% 且 RSI(14) 衝上 {rsi:.1f} 超買區，獲利了結 {sell_sh} 股落袋並補充狙擊現金池。",
                    et_date,
                )
                if act:
                    return [act]

        # Priority 2: High-Conviction Sniper BUY (preserving Cycle 1's 98% win-rate buy rules!)
        available_cash = pf["cash"] - MIN_CASH_FLOOR
        if available_cash >= 150.0:
            candidate_syms = [h["symbol"] for h in CORE_PORTFOLIO_DEF["holdings"]] + [
                b["symbol"] for b in CORE_PORTFOLIO_DEF["sniper_bench"]
            ]
            for sym in candidate_syms:
                snap = snaps.get(sym)
                if not snap:
                    continue
                pos = pf["positions"].get(sym)
                if pos and not self._cooldown_ok(pos):
                    continue

                price = float(snap["price"])
                if price > available_cash:
                    continue

                cur_val = (pos["shares"] * price) if pos else 0.0
                cur_pct = (cur_val / total_eq) * 100.0
                if cur_pct >= MAX_POS_PCT:
                    continue

                # Cap active holdings to max 6 stocks so $7,200 never over-fragments
                if not pos and len(pf["positions"]) >= 6:
                    continue

                tech = snap.get("technical") or {}
                rsi = float(tech.get("rsi14") or 50.0)
                tech_score = int(tech.get("score") or 50)
                chg_pct = float(snap.get("change_pct") or 0.0)
                sym_news = news_by_sym.get(sym, [])
                hard_bull = [n for n in sym_news if n.get("is_hard_bull")]
                hard_bear = [n for n in sym_news if n.get("is_hard_bear")]
                if hard_bear:
                    continue

                max_add_usd = min(available_cash, total_eq * 0.10)
                buy_sh = int(max_add_usd // price)
                if buy_sh < 1:
                    continue

                # Rule 2A: Oversold Sniper Dip Buy (97.8% win rate in Cycle 1!)
                sm = get_cached_smart_money(sym) or {}
                inst_code = ((sm.get("holdings_13f") or {}).get("summary") or {}).get("signal_code")
                if rsi <= 36.0 and inst_code != "bearish":
                    act = self._execute_whole_share_trade(
                        pf, sym, "BUY", buy_sh, price, "狙擊超跌低接",
                        f"RSI(14) 降至 {rsi:.1f} 超賣狙擊區、無公司硬核利空且 13F 機構籌碼穩健，動用現金低接 {buy_sh} 股（${buy_sh * price:,.0f}）。",
                        et_date,
                    )
                    if act:
                        return [act]

                # Rule 2B: Strict Company Bullish Catalyst + Healthy Momentum (98.6% win rate in Cycle 1!)
                if hard_bull and tech_score >= 60 and chg_pct >= 1.0 and rsi < 68.0:
                    top_bull = hard_bull[0]
                    cats = "、".join(top_bull["catalysts"])
                    act = self._execute_whole_share_trade(
                        pf, sym, "BUY", buy_sh, price, "硬核利多突破加碼",
                        f"偵測到公司專屬利多（{cats}），搭配股價強勢 {chg_pct:+.2f}%、技術評分 {tech_score} 且 RSI {rsi:.1f} 未過熱，加碼 {buy_sh} 股。",
                        et_date,
                        news_headline=top_bull["title"],
                    )
                    if act:
                        top_bull["triggered_action"] = f"BUY {buy_sh} {sym}"
                        return [act]

        return []

    async def _send_webhook(self, message: str) -> None:
        if not self.webhook_url:
            return
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                await client.post(self.webhook_url, json={"content": message, "text": message})
        except Exception as exc:
            print(f"[autopilot.v2] Webhook failed: {exc}")

    async def run_cycle(self) -> dict[str, Any]:
        async with self._lock:
            self.is_running_cycle = True
            t0 = time.perf_counter()
            try:
                snaps, news_items = await asyncio.to_thread(self._fetch_universe_sync)
                if not snaps:
                    return {"ok": False, "reason": "no_market_data"}

                self._live_snapshots = snaps
                prices = {sym: float(s["price"]) for sym, s in snaps.items() if s.get("price")}
                self.state["last_prices"].update(prices)

                if not self.state.get("initialized"):
                    self._initialize_portfolio(snaps)

                seen_keys = set(self.state.get("seen_news_keys", []))
                fresh_news: list[dict[str, Any]] = []
                for n in news_items:
                    if n["key"] not in seen_keys:
                        seen_keys.add(n["key"])
                        fresh_news.append(n)

                new_actions = self._evaluate_low_frequency_decisions(snaps, fresh_news)

                if fresh_news:
                    self.state["news_read_total"] = int(self.state.get("news_read_total", 0)) + len(fresh_news)
                    self.state["seen_news_keys"] = list(seen_keys)[-5000:]
                    self.state["news_log"] = (fresh_news + self.state.get("news_log", []))[:120]

                now_dt = datetime.now(timezone.utc)
                eq_hist = self.state.get("equity_history", [])
                should_snap_eq = True
                if eq_hist:
                    try:
                        last_eq_dt = datetime.fromisoformat(eq_hist[-1]["timestamp"])
                        should_snap_eq = (now_dt - last_eq_dt) >= timedelta(minutes=60)
                    except Exception:
                        should_snap_eq = True

                if should_snap_eq:
                    pf = self.state["portfolios"][CORE_PORTFOLIO_DEF["id"]]
                    eq_hist.append(
                        {
                            "timestamp": now_dt.isoformat(),
                            "spy_pct": self._bench_return("SPY", prices),
                            "equities": {CORE_PORTFOLIO_DEF["id"]: self._portfolio_equity(pf, prices)},
                        }
                    )
                    self.state["equity_history"] = eq_hist

                self.state["cycle_count"] = int(self.state.get("cycle_count", 0)) + 1
                self.state["last_cycle_at"] = now_dt.isoformat()
                self.state["last_cycle_ms"] = int((time.perf_counter() - t0) * 1000)

                due_at_str = self.state.get("review_due_at")
                if due_at_str and not self.state.get("review_reminder_sent"):
                    try:
                        if now_dt >= datetime.fromisoformat(due_at_str):
                            self.state["review_reminder_sent"] = True
                            await self._send_webhook(
                                "⏰ Stock Pulse $7,200 低頻狙擊版 2 星期檢討時間到！請打開網址檢討這 14 天的每一筆出手好與壞。"
                            )
                    except Exception:
                        pass

                if new_actions:
                    a = new_actions[0]
                    await self._send_webhook(
                        f"🎯 Stock Pulse $7,200 狙擊手執行操作：{a['side']} {int(a['shares'])} 股 {a['symbol']} @ ${a['price']}（{a['trigger_type']}）— {a['reason']}"
                    )

                self._save()
                return {
                    "ok": True,
                    "cycle_count": self.state["cycle_count"],
                    "fresh_news": len(fresh_news),
                    "new_actions": len(new_actions),
                    "duration_ms": self.state["last_cycle_ms"],
                }
            finally:
                self.is_running_cycle = False

    def _bench_return(self, sym: str, prices: dict[str, float]) -> float:
        base = (self.state.get("benchmarks") or {}).get(sym)
        cur = prices.get(sym)
        if base and cur and base > 0:
            return round(((cur - base) / base) * 100.0, 2)
        return 0.0

    def _evaluate_action_quality(self, act: dict[str, Any], prices: dict[str, float]) -> dict[str, Any]:
        sym = act["symbol"]
        exec_p = float(act["price"])
        cur_p = float(prices.get(sym, exec_p))
        raw_move_pct = ((cur_p - exec_p) / exec_p) * 100.0 if exec_p > 0 else 0.0
        decision_edge_pct = round(raw_move_pct if act["side"] == "BUY" else -raw_move_pct, 2)
        if decision_edge_pct >= 0.5:
            verdict, verdict_code = "好決策 ✓", "good"
        elif decision_edge_pct <= -0.5:
            verdict, verdict_code = "待檢討 ✗", "bad"
        else:
            verdict, verdict_code = "觀察中", "neutral"
        return {
            **act,
            "current_price": round(cur_p, 2),
            "post_move_pct": round(raw_move_pct, 2),
            "decision_edge_pct": decision_edge_pct,
            "verdict": verdict,
            "verdict_code": verdict_code,
        }

    def get_dashboard_payload(self) -> dict[str, Any]:
        prices = dict(self.state.get("last_prices", {}))
        for sym, s in self._live_snapshots.items():
            if s.get("price") is not None:
                prices[sym] = float(s["price"])

        bt_metrics = _V2_BACKTEST_CACHE.get("data", {})
        spy_pct = self._bench_return("SPY", prices)
        qqq_pct = self._bench_return("QQQ", prices)

        pf = self.state.get("portfolios", {}).get(CORE_PORTFOLIO_DEF["id"])
        portfolios_out: list[dict[str, Any]] = []
        total_equity = INITIAL_CAPITAL
        total_ret_pct = 0.0

        if pf:
            cash = float(pf.get("cash", 0.0))
            pos_list = []
            invested_val = 0.0
            unrealized_pnl = 0.0

            for sym, pos in pf.get("positions", {}).items():
                cur_p = float(prices.get(sym, pos["avg_cost"]))
                mkt_val = round(pos["shares"] * cur_p, 2)
                cost_basis = round(pos["shares"] * pos["avg_cost"], 2)
                u_pnl = round(mkt_val - cost_basis, 2)
                u_pnl_pct = round(((cur_p - pos["avg_cost"]) / pos["avg_cost"]) * 100.0, 2) if pos["avg_cost"] > 0 else 0.0
                invested_val += mkt_val
                unrealized_pnl += u_pnl

                snap = self._live_snapshots.get(sym) or {}
                tech = snap.get("technical") or {}
                h_meta = next((h for h in CORE_PORTFOLIO_DEF["holdings"] if h["symbol"] == sym), {})

                pos_list.append(
                    {
                        "symbol": sym,
                        "shares": int(round(pos["shares"])),
                        "avg_cost": round(pos["avg_cost"], 2),
                        "current_price": round(cur_p, 2),
                        "market_value": mkt_val,
                        "unrealized_pnl": u_pnl,
                        "unrealized_pnl_pct": u_pnl_pct,
                        "day_change_pct": snap.get("change_pct"),
                        "tech_signal": tech.get("signal"),
                        "tech_score": tech.get("score"),
                        "rsi14": tech.get("rsi14"),
                        "reason": h_meta.get("reason", "狙擊替補納入"),
                    }
                )

            total_equity = round(cash + invested_val, 2)
            for p in pos_list:
                p["weight_pct"] = round((p["market_value"] / total_equity) * 100.0, 1) if total_equity > 0 else 0.0
            pos_list.sort(key=lambda x: x["market_value"], reverse=True)

            total_pnl = round(total_equity - INITIAL_CAPITAL, 2)
            total_ret_pct = round((total_pnl / INITIAL_CAPITAL) * 100.0, 2)
            alpha_vs_spy = round(total_ret_pct - spy_pct, 2)
            cash_pct = round((cash / total_equity) * 100.0, 1) if total_equity > 0 else 0.0

            # Bench live status
            bench_live = []
            for b in CORE_PORTFOLIO_DEF["sniper_bench"]:
                bsym = b["symbol"]
                bsnap = self._live_snapshots.get(bsym) or {}
                btech = bsnap.get("technical") or {}
                bench_live.append(
                    {
                        **b,
                        "price": prices.get(bsym),
                        "rsi14": btech.get("rsi14"),
                        "tech_signal": btech.get("signal"),
                        "tech_score": btech.get("score"),
                    }
                )

            portfolios_out.append(
                {
                    **CORE_PORTFOLIO_DEF,
                    "equity": total_equity,
                    "initial_capital": INITIAL_CAPITAL,
                    "cash": round(cash, 2),
                    "cash_pct": cash_pct,
                    "invested_value": round(invested_val, 2),
                    "total_pnl": total_pnl,
                    "total_return_pct": total_ret_pct,
                    "alpha_vs_spy_pct": alpha_vs_spy,
                    "unrealized_pnl": round(unrealized_pnl, 2),
                    "realized_pnl": round(float(pf.get("realized_pnl", 0.0)), 2),
                    "action_count": int(pf.get("action_count", 0)),
                    "positions": pos_list,
                    "sniper_bench_live": bench_live,
                    "backtest": bt_metrics.get("REAL-7200", {}),
                }
            )

        audited_actions = [
            self._evaluate_action_quality(act, prices) for act in self.state.get("actions", [])
        ]
        active_decisions = [a for a in audited_actions if "初始" not in a.get("trigger_type", "")]
        eval_pool = active_decisions if active_decisions else audited_actions
        good_acts = [a for a in eval_pool if a["verdict_code"] == "good"]
        bad_acts = [a for a in eval_pool if a["verdict_code"] == "bad"]
        decided = len(good_acts) + len(bad_acts)
        win_rate = round((len(good_acts) / decided) * 100.0, 1) if decided > 0 else None

        can_trade, _, et_date = _is_regular_trading_window()
        trades_tonight = int((self.state.get("trades_by_et_date") or {}).get(et_date, 0))

        now_dt = datetime.now(timezone.utc)
        days_left, hours_left, is_review_due = 14, 0, False
        try:
            due_dt = datetime.fromisoformat(self.state["review_due_at"])
            delta = due_dt - now_dt
            if delta.total_seconds() <= 0:
                days_left, hours_left, is_review_due = 0, 0, True
            else:
                days_left, hours_left = delta.days, int(delta.seconds // 3600)
        except Exception:
            pass

        uptime_hours = 0.0
        try:
            st_dt = datetime.fromisoformat(self.state["started_at"])
            uptime_hours = round(max(0.0, (now_dt - st_dt).total_seconds() / 3600.0), 1)
        except Exception:
            pass

        return {
            "status": {
                "version": "v2.0 ($7,200 實戰低頻狙擊版)",
                "initialized": bool(self.state.get("initialized")),
                "storage": "GitHub 24/7 雲端永久保存 (每 30 分鐘巡航 · 僅開盤下單)",
                "started_at": self.state.get("started_at"),
                "start_date": self.state.get("start_date"),
                "uptime_hours": uptime_hours,
                "cycle_count": self.state.get("cycle_count", 0),
                "last_cycle_at": self.state.get("last_cycle_at"),
                "last_cycle_ms": self.state.get("last_cycle_ms", 0),
                "interval_sec": self.interval_sec,
                "news_read_total": self.state.get("news_read_total", 0),
                "total_actions": len(audited_actions),
                "dynamic_actions": len(active_decisions),
                "trades_tonight": trades_tonight,
                "max_trades_per_night": MAX_TRADES_PER_NIGHT,
                "trading_window_open": can_trade,
                "session": get_us_market_session(),
            },
            "review_schedule": {
                "review_due_date": self.state.get("review_due_date"),
                "review_due_at": self.state.get("review_due_at"),
                "days_left": days_left,
                "hours_left": hours_left,
                "is_review_due": is_review_due,
                "completed_reviews": len(self.state.get("reviews", [])),
            },
            "overview": {
                "total_initial_capital": INITIAL_CAPITAL,
                "total_equity": total_equity,
                "total_pnl": round(total_equity - INITIAL_CAPITAL, 2),
                "total_return_pct": total_ret_pct,
                "spy_return_pct": spy_pct,
                "qqq_return_pct": qqq_pct,
                "leader": {
                    "id": CORE_PORTFOLIO_DEF["id"],
                    "name": CORE_PORTFOLIO_DEF["name"],
                    "return_pct": total_ret_pct,
                },
                "laggard": None,
            },
            "audit": {
                "evaluated_count": len(eval_pool),
                "good_count": len(good_acts),
                "bad_count": len(bad_acts),
                "win_rate_pct": win_rate,
                "best_actions": sorted(eval_pool, key=lambda x: x["decision_edge_pct"], reverse=True)[:5],
                "worst_actions": sorted(eval_pool, key=lambda x: x["decision_edge_pct"])[:5],
            },
            "portfolios": portfolios_out,
            "actions": audited_actions[:120],
            "news_log": self.state.get("news_log", [])[:80],
            "reviews": self.state.get("reviews", []),
        }

    def record_biweekly_audit(self, user_note: str = "") -> dict[str, Any]:
        dash = self.get_dashboard_payload()
        now_dt = datetime.now(timezone.utc)
        entry = {
            "review_number": len(self.state.get("reviews", [])) + 1,
            "timestamp": now_dt.isoformat(),
            "date_label": now_dt.strftime("%Y-%m-%d %H:%M UTC"),
            "total_return_pct": dash["overview"]["total_return_pct"],
            "spy_return_pct": dash["overview"]["spy_return_pct"],
            "win_rate_pct": dash["audit"]["win_rate_pct"],
            "good_count": dash["audit"]["good_count"],
            "bad_count": dash["audit"]["bad_count"],
            "leader": dash["overview"]["leader"],
            "laggard": dash["overview"]["laggard"],
            "user_note": user_note.strip(),
        }
        self.state.setdefault("reviews", []).insert(0, entry)
        next_due = now_dt + timedelta(days=14)
        self.state["review_due_at"] = next_due.isoformat()
        self.state["review_due_date"] = next_due.strftime("%Y-%m-%d")
        self.state["review_reminder_sent"] = False
        self._save()
        return entry

    def generate_ics_reminder(self, app_url: str = "") -> str:
        due_date = (
            self.state.get("review_due_date")
            or (datetime.now(timezone.utc) + timedelta(days=14)).strftime("%Y-%m-%d")
        ).replace("-", "")
        uid = f"stock-pulse-v2-7200-review-{due_date}@stockpulse"
        now_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        desc = f"回到 Stock Pulse 檢討 $7,200 實戰低頻狙擊版過去 2 星期的整股持倉與每一筆出手好壞。\\n網址：{app_url}"
        return (
            "BEGIN:VCALENDAR\r\n"
            "VERSION:2.0\r\n"
            "PRODID:-//Stock Pulse Autopilot v2.0//Bi-Weekly Review//ZH\r\n"
            "BEGIN:VEVENT\r\n"
            f"UID:{uid}\r\n"
            f"DTSTAMP:{now_stamp}\r\n"
            f"DTSTART;VALUE=DATE:{due_date}\r\n"
            f"DTEND;VALUE=DATE:{due_date}\r\n"
            "SUMMARY:Stock Pulse $7,200 低頻狙擊版 — 第 2 期雙週檢討\r\n"
            f"DESCRIPTION:{desc}\r\n"
            "BEGIN:VALARM\r\n"
            "TRIGGER:-PT0M\r\n"
            "ACTION:DISPLAY\r\n"
            "DESCRIPTION:2 星期檢討時間到！打開 Stock Pulse 檢討 $7,200 實戰組的操作好與壞。\r\n"
            "END:VALARM\r\n"
            "END:VEVENT\r\n"
            "END:VCALENDAR\r\n"
        )
