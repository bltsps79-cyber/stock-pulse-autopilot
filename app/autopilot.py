"""24/7 Autonomous AI Paper-Trading Engine: continuous news reading, autonomous BUY/SELL actions,
PostgreSQL/SQLite persistence, and 14-day Action Audit Review."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from app.analytics import score_news_sentiment
from app.market_data import _fetch_yahoo_news, fetch_stock_snapshot, get_us_market_session
from app.smart_money import get_cached_smart_money
from app.strategies import STRATEGY_DEFINITIONS, compute_backtests_and_prices

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SQLITE_PATH = DATA_DIR / "autopilot.db"

INITIAL_CAPITAL_PER_STRATEGY = 100_000.0
INITIAL_INVEST_RATIO = 0.92  # Keep 8% tactical cash for live news & dip actions

CATALYST_BULL_PATTERNS = [
    ("earnings beat", "財報超預期"),
    ("beats", "業績優於預期"),
    ("upgrade", "華爾街調升評級"),
    ("price target raised", "目標價獲調升"),
    ("raises guidance", "上調未來財測"),
    ("partnership", "重大商業合作"),
    ("ai demand", "AI 需求強勁"),
    ("record revenue", "營收創新高"),
    ("buyback", "啟動庫藏股回購"),
    ("breakout", "技術面突破"),
    ("surge", "強勢上攻"),
    ("rally", "資金大舉回流"),
    ("outperform", "評級優於大盤"),
    ("deal", "簽署新合約/大單"),
]

CATALYST_BEAR_PATTERNS = [
    ("earnings miss", "財報不如預期"),
    ("misses", "業績低於預期"),
    ("downgrade", "華爾街調降評級"),
    ("cuts guidance", "下調財測指引"),
    ("warning", "發布獲利/營運預警"),
    ("investigation", "面臨監管調查"),
    ("probe", "遭遇官方調查"),
    ("lawsuit", "法律訴訟風險"),
    ("antitrust", "反壟斷監管壓力"),
    ("tariff", "關稅衝擊風險"),
    ("export ban", "出口禁令風險"),
    ("layoff", "宣布裁員縮編"),
    ("plunge", "股價急挫"),
    ("slump", "基本面轉弱"),
    ("recall", "產品召回事件"),
]

# Risk parameters tailored to each strategy style
STRATEGY_RULES: dict[str, dict[str, float]] = {
    "S01": {"stop_loss": -11.0, "take_profit": 18.0, "dip_rsi": 35.0, "max_pos_pct": 28.0},
    "S02": {"stop_loss": -9.5, "take_profit": 16.0, "dip_rsi": 36.0, "max_pos_pct": 26.0},
    "S03": {"stop_loss": -11.0, "take_profit": 18.0, "dip_rsi": 35.0, "max_pos_pct": 28.0},
    "S04": {"stop_loss": -8.5, "take_profit": 15.0, "dip_rsi": 38.0, "max_pos_pct": 28.0},
    "S05": {"stop_loss": -6.5, "take_profit": 12.0, "dip_rsi": 38.0, "max_pos_pct": 25.0},
    "S06": {"stop_loss": -7.5, "take_profit": 16.0, "dip_rsi": 42.0, "max_pos_pct": 26.0},
    "S07": {"stop_loss": -9.0, "take_profit": 15.0, "dip_rsi": 36.0, "max_pos_pct": 26.0},
    "S08": {"stop_loss": -12.0, "take_profit": 20.0, "dip_rsi": 36.0, "max_pos_pct": 28.0},
    "S09": {"stop_loss": -7.5, "take_profit": 14.0, "dip_rsi": 38.0, "max_pos_pct": 28.0},
    "S10": {"stop_loss": -9.0, "take_profit": 16.0, "dip_rsi": 36.0, "max_pos_pct": 26.0},
}


class StateStore:
    """Crash-safe key-value JSON store supporting PostgreSQL (Render cloud) or SQLite (local)."""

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


def analyze_news_catalyst(title: str) -> dict[str, Any]:
    """Extract directional catalyst tags and sentiment score for autonomous news reading."""
    sent = score_news_sentiment(title)
    lower = title.lower()
    bull_tags = [zh for pat, zh in CATALYST_BULL_PATTERNS if pat in lower]
    bear_tags = [zh for pat, zh in CATALYST_BEAR_PATTERNS if pat in lower]

    score = int(sent["score"])
    if bull_tags and not bear_tags:
        score = max(score, 45)
    elif bear_tags and not bull_tags:
        score = min(score, -45)

    if score >= 35:
        impact, impact_code = "利多催化", "bullish"
    elif score <= -35:
        impact, impact_code = "利空風險", "bearish"
    else:
        impact, impact_code = "中性資訊", "neutral"

    tags = list(dict.fromkeys(bull_tags + bear_tags))[:3]
    return {
        "score": score,
        "impact": impact,
        "impact_code": impact_code,
        "catalysts": tags,
    }


class AutonomousTrader:
    """24/7 autonomous paper-trading manager across 10 strategies with continuous news reading."""

    def __init__(self) -> None:
        self.store = StateStore()
        self.interval_sec = int(os.environ.get("AUTOPILOT_INTERVAL_SECONDS", "180"))
        self.webhook_url = os.environ.get("ALERT_WEBHOOK_URL", "").strip()
        self.is_running_cycle = False
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

        self.all_symbols = sorted(
            {h["symbol"] for s in STRATEGY_DEFINITIONS for h in s["holdings"]} | {"SPY", "QQQ"}
        )

        # Persistent state structure
        self.state: dict[str, Any] = self._load_or_create_empty()
        self._live_snapshots: dict[str, dict[str, Any]] = {}

    def _load_or_create_empty(self) -> dict[str, Any]:
        loaded = self.store.load("autopilot_state_v1")
        if loaded and loaded.get("initialized"):
            return loaded
        now = datetime.now(timezone.utc)
        return {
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
            "benchmarks": {"SPY": None, "QQQ": None},
            "last_prices": {},
            "portfolios": {},
            "actions": [],
            "news_log": [],
            "equity_history": [],
            "reviews": [],
        }

    def _save(self) -> None:
        # Cap unbounded lists to keep storage fast and compact
        self.state["seen_news_keys"] = self.state.get("seen_news_keys", [])[-600:]
        self.state["actions"] = self.state.get("actions", [])[:250]
        self.state["news_log"] = self.state.get("news_log", [])[:120]
        self.state["equity_history"] = self.state.get("equity_history", [])[-240:]
        self.store.save("autopilot_state_v1", self.state)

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
                print(f"[autopilot] Loop error: {exc}")
            await asyncio.sleep(float(self.interval_sec))

    def _fetch_universe_sync(self) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
        """Fetch live snapshots + fresh news for the full strategy universe."""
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
                    print(f"[autopilot] Fetch error for {sym}: {exc}")

        # Gather deduplicated latest news across all fetched snapshots
        news_items: list[dict[str, Any]] = []
        seen_titles: set[str] = set()
        for sym, snap in snaps.items():
            for n in snap.get("news", []):
                title = (n.get("title") or "").strip()
                key = f"{sym}:{title.lower()}"
                if not title or key in seen_titles:
                    continue
                seen_titles.add(key)
                cat = analyze_news_catalyst(title)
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
                        "triggered_action": None,
                    }
                )
        news_items.sort(key=lambda x: x.get("published_at", ""), reverse=True)
        return snaps, news_items

    def _initialize_portfolios(self, snaps: dict[str, dict[str, Any]]) -> None:
        """Execute Day-0 initial autonomous allocations across all 10 strategies."""
        now_iso = datetime.now(timezone.utc).isoformat()
        portfolios: dict[str, Any] = {}
        init_actions: list[dict[str, Any]] = []

        for s in STRATEGY_DEFINITIONS:
            sid = s["id"]
            cash = INITIAL_CAPITAL_PER_STRATEGY
            positions: dict[str, Any] = {}

            for h in s["holdings"]:
                sym = h["symbol"]
                snap = snaps.get(sym)
                if not snap or not snap.get("price"):
                    continue
                price = float(snap["price"])
                target_usd = INITIAL_CAPITAL_PER_STRATEGY * INITIAL_INVEST_RATIO * (h["weight"] / 100.0)
                shares = round(target_usd / price, 4)
                cost = round(shares * price, 2)
                if cost <= cash and shares > 0:
                    cash = round(cash - cost, 2)
                    positions[sym] = {
                        "symbol": sym,
                        "shares": shares,
                        "avg_cost": round(price, 2),
                        "target_weight": h["weight"],
                        "entry_at": now_iso,
                        "last_action_at": now_iso,
                    }
                    init_actions.append(
                        {
                            "id": f"ACT-{sid}-{sym}-INIT",
                            "timestamp": now_iso,
                            "strategy_id": sid,
                            "strategy_name": s["name"],
                            "symbol": sym,
                            "side": "BUY",
                            "trigger_type": "初始建倉",
                            "shares": shares,
                            "price": round(price, 2),
                            "amount": cost,
                            "reason": f"依據「{s['style']}」初始配置 {h['weight']}%：{h['reason']}",
                            "news_headline": None,
                            "realized_pnl": None,
                        }
                    )

            portfolios[sid] = {
                "id": sid,
                "name": s["name"],
                "style": s["style"],
                "initial_capital": INITIAL_CAPITAL_PER_STRATEGY,
                "cash": round(cash, 2),
                "realized_pnl": 0.0,
                "positions": positions,
                "action_count": len(positions),
            }

        self.state["portfolios"] = portfolios
        self.state["actions"] = init_actions + self.state.get("actions", [])
        self.state["benchmarks"] = {
            "SPY": float(snaps["SPY"]["price"]) if "SPY" in snaps else None,
            "QQQ": float(snaps["QQQ"]["price"]) if "QQQ" in snaps else None,
        }
        self.state["initialized"] = True

    def _cooldown_ok(self, pos: dict[str, Any] | None, hours: float = 6.0) -> bool:
        if not pos or not pos.get("last_action_at"):
            return True
        try:
            last_dt = datetime.fromisoformat(pos["last_action_at"])
            return (datetime.now(timezone.utc) - last_dt) >= timedelta(hours=hours)
        except Exception:
            return True

    def _execute_trade(
        self,
        pf: dict[str, Any],
        strat_def: dict[str, Any],
        sym: str,
        side: str,
        shares: float,
        price: float,
        trigger_type: str,
        reason: str,
        news_headline: str | None = None,
    ) -> dict[str, Any] | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        shares = round(shares, 4)
        if shares <= 0 or price <= 0:
            return None

        positions = pf["positions"]
        realized_pnl = None

        if side == "BUY":
            cost = round(shares * price, 2)
            if cost > pf["cash"] or cost < 500.0:
                return None
            pf["cash"] = round(pf["cash"] - cost, 2)
            if sym in positions:
                pos = positions[sym]
                total_sh = pos["shares"] + shares
                new_avg = ((pos["shares"] * pos["avg_cost"]) + (shares * price)) / total_sh
                pos["shares"] = round(total_sh, 4)
                pos["avg_cost"] = round(new_avg, 2)
                pos["last_action_at"] = now_iso
            else:
                positions[sym] = {
                    "symbol": sym,
                    "shares": shares,
                    "avg_cost": round(price, 2),
                    "target_weight": 10,
                    "entry_at": now_iso,
                    "last_action_at": now_iso,
                }
            amount = cost
        else:  # SELL
            if sym not in positions:
                return None
            pos = positions[sym]
            sell_sh = min(shares, pos["shares"])
            if sell_sh <= 0:
                return None
            proceeds = round(sell_sh * price, 2)
            if proceeds < 500.0 and sell_sh < pos["shares"]:
                return None
            realized_pnl = round((price - pos["avg_cost"]) * sell_sh, 2)
            pf["cash"] = round(pf["cash"] + proceeds, 2)
            pf["realized_pnl"] = round(pf.get("realized_pnl", 0.0) + realized_pnl, 2)
            rem_sh = round(pos["shares"] - sell_sh, 4)
            if rem_sh <= 0.0005:
                del positions[sym]
            else:
                pos["shares"] = rem_sh
                pos["last_action_at"] = now_iso
            shares = sell_sh
            amount = proceeds

        pf["action_count"] = int(pf.get("action_count", 0)) + 1
        act = {
            "id": f"ACT-{pf['id']}-{sym}-{int(time.time() * 1000) % 1000000}",
            "timestamp": now_iso,
            "strategy_id": pf["id"],
            "strategy_name": strat_def["name"],
            "symbol": sym,
            "side": side,
            "trigger_type": trigger_type,
            "shares": shares,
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
            p = prices.get(sym, pos["avg_cost"])
            eq += pos["shares"] * p
        return round(eq, 2)

    def _evaluate_autonomous_decisions(
        self, snaps: dict[str, dict[str, Any]], fresh_news: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Evaluate live news, technicals, and risk limits to take autonomous BUY/SELL actions."""
        new_actions: list[dict[str, Any]] = []
        news_by_sym: dict[str, list[dict[str, Any]]] = {}
        for n in fresh_news:
            news_by_sym.setdefault(n["symbol"], []).append(n)

        prices = {sym: float(s["price"]) for sym, s in snaps.items() if s.get("price")}
        strat_map = {s["id"]: s for s in STRATEGY_DEFINITIONS}

        for sid, pf in self.state.get("portfolios", {}).items():
            strat_def = strat_map.get(sid)
            if not strat_def:
                continue
            rules = STRATEGY_RULES.get(sid, {"stop_loss": -9.0, "take_profit": 16.0, "dip_rsi": 36.0, "max_pos_pct": 26.0})
            total_eq = self._portfolio_equity(pf, prices)
            if total_eq <= 0:
                continue

            # 1. Inspect current holdings for Stop-Loss, Take-Profit, or Bearish News Trim
            for sym in list(pf["positions"].keys()):
                pos = pf["positions"].get(sym)
                snap = snaps.get(sym)
                if not pos or not snap or not self._cooldown_ok(pos, hours=6.0):
                    continue

                price = float(snap["price"])
                chg_pct = float(snap.get("change_pct") or 0.0)
                tech = snap.get("technical") or {}
                sr = snap.get("support_resistance") or {}
                rsi = tech.get("rsi14") or 50.0
                tech_score = tech.get("score") or 50
                pnl_pct = ((price - pos["avg_cost"]) / pos["avg_cost"]) * 100.0 if pos["avg_cost"] > 0 else 0.0
                sym_news = news_by_sym.get(sym, [])
                bear_news = [n for n in sym_news if n["impact_code"] == "bearish"]

                # Rule A: Risk Stop-Loss Trim
                if pnl_pct <= rules["stop_loss"] and tech_score <= 40:
                    sell_sh = pos["shares"] * 0.45
                    act = self._execute_trade(
                        pf,
                        strat_def,
                        sym,
                        "SELL",
                        sell_sh,
                        price,
                        "風控停損減碼",
                        f"持倉虧損達 {pnl_pct:.1f}% 觸及停損閾值 ({rules['stop_loss']}%)，且技術評分轉弱至 {tech_score}（{tech.get('macd_state')}），自動減碼 45% 保護本金。",
                    )
                    if act:
                        new_actions.append(act)
                    continue

                # Rule B: Bearish News Catalyst Defense
                if bear_news and (chg_pct <= -1.8 or "跌破 S1" in sr.get("status", "") or tech_score <= 35):
                    top_bear = bear_news[0]
                    cats = "、".join(top_bear["catalysts"]) or "負面情緒"
                    sell_sh = pos["shares"] * 0.30
                    act = self._execute_trade(
                        pf,
                        strat_def,
                        sym,
                        "SELL",
                        sell_sh,
                        price,
                        "即時利空新聞避險",
                        f"AI 讀到即時利空新聞（{cats}，情緒 {top_bear['score']}），搭配股價變動 {chg_pct:+.2f}% / {sr.get('status')}，主動減碼 30% 降低下檔風險。",
                        news_headline=top_bear["title"],
                    )
                    if act:
                        top_bear["triggered_action"] = f"{sid} SELL {sym}"
                        new_actions.append(act)
                    continue

                # Rule C: Overbought Take-Profit
                if pnl_pct >= rules["take_profit"] and rsi >= 72.0:
                    sell_sh = pos["shares"] * 0.25
                    act = self._execute_trade(
                        pf,
                        strat_def,
                        sym,
                        "SELL",
                        sell_sh,
                        price,
                        "超買移動停利",
                        f"帳面獲利達 +{pnl_pct:.1f}% 且 RSI(14) 衝上 {rsi:.1f} 超買區，自動分批獲利了結 25% 鎖定利潤。",
                    )
                    if act:
                        new_actions.append(act)
                    continue

            # 2. Deploy Tactical Cash on Bullish News Catalyst or Oversold Institutional Dip
            if pf["cash"] >= 2500.0:
                candidates = [h["symbol"] for h in strat_def["holdings"]]
                for sym in candidates:
                    snap = snaps.get(sym)
                    if not snap or pf["cash"] < 2500.0:
                        break
                    pos = pf["positions"].get(sym)
                    if pos and not self._cooldown_ok(pos, hours=6.0):
                        continue

                    price = float(snap["price"])
                    pos_val = (pos["shares"] * price) if pos else 0.0
                    pos_pct = (pos_val / total_eq) * 100.0
                    if pos_pct >= rules["max_pos_pct"]:
                        continue

                    tech = snap.get("technical") or {}
                    sr = snap.get("support_resistance") or {}
                    rsi = tech.get("rsi14") or 50.0
                    tech_score = tech.get("score") or 50
                    sym_news = news_by_sym.get(sym, [])
                    bull_news = [n for n in sym_news if n["impact_code"] == "bullish"]
                    bear_news = [n for n in sym_news if n["impact_code"] == "bearish"]
                    if bear_news:
                        continue

                    buy_budget = min(pf["cash"] * 0.45, total_eq * 0.05)
                    if buy_budget < 1200.0:
                        continue

                    # Rule D: Live Bullish News + Technical Momentum Add
                    if bull_news and (tech_score >= 57 or "突破 R1" in sr.get("status", "")):
                        top_bull = bull_news[0]
                        cats = "、".join(top_bull["catalysts"]) or "正面情緒"
                        act = self._execute_trade(
                            pf,
                            strat_def,
                            sym,
                            "BUY",
                            buy_budget / price,
                            price,
                            "即時利多新聞加碼",
                            f"AI 讀到即時利多新聞（{cats}，情緒 +{top_bull['score']}），且技術評分 {tech_score}（{sr.get('status')}），動用戰術現金加碼 ${buy_budget:,.0f}。",
                            news_headline=top_bull["title"],
                        )
                        if act:
                            top_bull["triggered_action"] = f"{sid} BUY {sym}"
                            new_actions.append(act)
                        break

                    # Rule E: Oversold Dip Buy with Smart Money Support
                    sm = get_cached_smart_money(sym) or {}
                    inst_code = ((sm.get("holdings_13f") or {}).get("summary") or {}).get("signal_code")
                    if rsi <= rules["dip_rsi"] and (inst_code != "bearish"):
                        act = self._execute_trade(
                            pf,
                            strat_def,
                            sym,
                            "BUY",
                            buy_budget / price,
                            price,
                            "超跌低接加碼",
                            f"RSI(14) 降至 {rsi:.1f} 進入低檔超賣區且 13F 機構籌碼未轉空，執行左側分批加碼 ${buy_budget:,.0f} 攤平成本。",
                        )
                        if act:
                            new_actions.append(act)
                        break

        return new_actions

    async def _send_webhook(self, message: str) -> None:
        if not self.webhook_url:
            return
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                await client.post(self.webhook_url, json={"content": message, "text": message})
        except Exception as exc:
            print(f"[autopilot] Webhook failed: {exc}")

    async def run_cycle(self) -> dict[str, Any]:
        """Execute one full autonomous cycle: prices -> news reading -> actions -> persist."""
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

                # First-time Day-0 initial allocation across all 10 portfolios
                if not self.state.get("initialized"):
                    self._initialize_portfolios(snaps)

                # Track newly read news items
                seen_keys = set(self.state.get("seen_news_keys", []))
                fresh_news: list[dict[str, Any]] = []
                for n in news_items:
                    if n["key"] not in seen_keys:
                        seen_keys.add(n["key"])
                        fresh_news.append(n)

                # Run autonomous BUY/SELL decision engine
                new_actions = self._evaluate_autonomous_decisions(snaps, fresh_news)

                if fresh_news:
                    self.state["news_read_total"] = int(self.state.get("news_read_total", 0)) + len(fresh_news)
                    self.state["seen_news_keys"] = list(seen_keys)[-600:]
                    self.state["news_log"] = (fresh_news + self.state.get("news_log", []))[:120]

                # Append equity curve point (at most once per 30 minutes)
                now_dt = datetime.now(timezone.utc)
                eq_hist = self.state.get("equity_history", [])
                should_snap_eq = True
                if eq_hist:
                    try:
                        last_eq_dt = datetime.fromisoformat(eq_hist[-1]["timestamp"])
                        should_snap_eq = (now_dt - last_eq_dt) >= timedelta(minutes=30)
                    except Exception:
                        should_snap_eq = True

                if should_snap_eq:
                    snap_point = {
                        "timestamp": now_dt.isoformat(),
                        "spy_pct": self._bench_return("SPY", prices),
                        "equities": {
                            sid: self._portfolio_equity(pf, prices)
                            for sid, pf in self.state["portfolios"].items()
                        },
                    }
                    eq_hist.append(snap_point)
                    self.state["equity_history"] = eq_hist

                self.state["cycle_count"] = int(self.state.get("cycle_count", 0)) + 1
                self.state["last_cycle_at"] = now_dt.isoformat()
                self.state["last_cycle_ms"] = int((time.perf_counter() - t0) * 1000)

                # Check if 14-day review deadline has arrived for automated webhook reminder
                due_at_str = self.state.get("review_due_at")
                if due_at_str and not self.state.get("review_reminder_sent"):
                    try:
                        if now_dt >= datetime.fromisoformat(due_at_str):
                            self.state["review_reminder_sent"] = True
                            await self._send_webhook(
                                "⏰ Stock Pulse 2 星期檢討時間到！10 套 AI 自主操盤方案已完成 14 天運行，請打開網頁檢視每筆 BUY/SELL Action 的好與壞檢討報告。"
                            )
                    except Exception:
                        pass

                if new_actions:
                    lines = [
                        f"• [{a['strategy_id']}] {a['side']} {a['symbol']} @ ${a['price']} ({a['trigger_type']}) — {a['reason']}"
                        for a in new_actions[:5]
                    ]
                    await self._send_webhook("🤖 Stock Pulse AI 執行了自主交易決策：\n" + "\n".join(lines))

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
        """Post-action audit: evaluate whether each BUY or SELL decision has been Good or Bad so far."""
        sym = act["symbol"]
        exec_p = float(act["price"])
        cur_p = float(prices.get(sym, exec_p))
        raw_move_pct = ((cur_p - exec_p) / exec_p) * 100.0 if exec_p > 0 else 0.0

        # For BUY: price going up after buy is positive edge; for SELL: price going down after sell is positive edge (avoided drop)
        if act["side"] == "BUY":
            decision_edge_pct = round(raw_move_pct, 2)
        else:
            decision_edge_pct = round(-raw_move_pct, 2)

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
        """Build complete JSON payload for the Autonomous AI Trading UI & 2-Week Audit."""
        prices = dict(self.state.get("last_prices", {}))
        for sym, s in self._live_snapshots.items():
            if s.get("price") is not None:
                prices[sym] = float(s["price"])

        # Read pre-warmed backtest metrics non-blockingly so /api/autopilot is always instant
        from app.strategies import _BACKTEST_CACHE

        bt_metrics: dict[str, Any] = _BACKTEST_CACHE.get("metrics", {})

        spy_pct = self._bench_return("SPY", prices)
        qqq_pct = self._bench_return("QQQ", prices)

        strat_def_map = {s["id"]: s for s in STRATEGY_DEFINITIONS}
        portfolios_out: list[dict[str, Any]] = []
        total_equity_all = 0.0
        total_initial_all = 0.0

        for s_def in STRATEGY_DEFINITIONS:
            sid = s_def["id"]
            pf = self.state.get("portfolios", {}).get(sid)
            if not pf:
                continue

            cash = float(pf.get("cash", 0.0))
            init_cap = float(pf.get("initial_capital", INITIAL_CAPITAL_PER_STRATEGY))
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
                h_meta = next((h for h in s_def["holdings"] if h["symbol"] == sym), {})

                pos_list.append(
                    {
                        "symbol": sym,
                        "shares": round(pos["shares"], 4),
                        "avg_cost": round(pos["avg_cost"], 2),
                        "current_price": round(cur_p, 2),
                        "market_value": mkt_val,
                        "unrealized_pnl": u_pnl,
                        "unrealized_pnl_pct": u_pnl_pct,
                        "day_change_pct": snap.get("change_pct"),
                        "tech_signal": tech.get("signal"),
                        "tech_score": tech.get("score"),
                        "rsi14": tech.get("rsi14"),
                        "reason": h_meta.get("reason", ""),
                    }
                )

            equity = round(cash + invested_val, 2)
            for p in pos_list:
                p["weight_pct"] = round((p["market_value"] / equity) * 100.0, 1) if equity > 0 else 0.0
            pos_list.sort(key=lambda x: x["market_value"], reverse=True)

            total_pnl = round(equity - init_cap, 2)
            total_ret_pct = round((total_pnl / init_cap) * 100.0, 2) if init_cap > 0 else 0.0
            alpha_vs_spy = round(total_ret_pct - spy_pct, 2)
            cash_pct = round((cash / equity) * 100.0, 1) if equity > 0 else 0.0

            total_equity_all += equity
            total_initial_all += init_cap

            portfolios_out.append(
                {
                    **s_def,
                    "equity": equity,
                    "initial_capital": init_cap,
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
                    "backtest": bt_metrics.get(sid, {}),
                }
            )

        # Evaluate all actions with live post-trade verdict
        audited_actions = [
            self._evaluate_action_quality(act, prices) for act in self.state.get("actions", [])
        ]

        # Action audit summary for 2-week review
        active_decisions = [a for a in audited_actions if a.get("trigger_type") != "初始建倉"]
        eval_pool = active_decisions if active_decisions else audited_actions
        good_acts = [a for a in eval_pool if a["verdict_code"] == "good"]
        bad_acts = [a for a in eval_pool if a["verdict_code"] == "bad"]
        decided = len(good_acts) + len(bad_acts)
        win_rate = round((len(good_acts) / decided) * 100.0, 1) if decided > 0 else None

        best_actions = sorted(eval_pool, key=lambda x: x["decision_edge_pct"], reverse=True)[:5]
        worst_actions = sorted(eval_pool, key=lambda x: x["decision_edge_pct"])[:5]

        # Review countdown
        now_dt = datetime.now(timezone.utc)
        days_left = 14
        hours_left = 0
        is_review_due = False
        try:
            due_dt = datetime.fromisoformat(self.state["review_due_at"])
            delta = due_dt - now_dt
            if delta.total_seconds() <= 0:
                days_left = 0
                hours_left = 0
                is_review_due = True
            else:
                days_left = delta.days
                hours_left = int((delta.seconds) // 3600)
        except Exception:
            pass

        uptime_hours = 0.0
        try:
            st_dt = datetime.fromisoformat(self.state["started_at"])
            uptime_hours = round(max(0.0, (now_dt - st_dt).total_seconds() / 3600.0), 1)
        except Exception:
            pass

        ranked_pfs = sorted(portfolios_out, key=lambda x: x["total_return_pct"], reverse=True)
        total_ret_all = (
            round(((total_equity_all - total_initial_all) / total_initial_all) * 100.0, 2)
            if total_initial_all > 0
            else 0.0
        )

        return {
            "status": {
                "initialized": bool(self.state.get("initialized")),
                "storage": "PostgreSQL (雲端永久保存)" if self.store.use_pg else "SQLite (本機持久保存)",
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
                "total_initial_capital": round(total_initial_all, 2),
                "total_equity": round(total_equity_all, 2),
                "total_pnl": round(total_equity_all - total_initial_all, 2),
                "total_return_pct": total_ret_all,
                "spy_return_pct": spy_pct,
                "qqq_return_pct": qqq_pct,
                "leader": {
                    "id": ranked_pfs[0]["id"],
                    "name": ranked_pfs[0]["name"],
                    "return_pct": ranked_pfs[0]["total_return_pct"],
                }
                if ranked_pfs
                else None,
                "laggard": {
                    "id": ranked_pfs[-1]["id"],
                    "name": ranked_pfs[-1]["name"],
                    "return_pct": ranked_pfs[-1]["total_return_pct"],
                }
                if ranked_pfs
                else None,
            },
            "audit": {
                "evaluated_count": len(eval_pool),
                "good_count": len(good_acts),
                "bad_count": len(bad_acts),
                "win_rate_pct": win_rate,
                "best_actions": best_actions,
                "worst_actions": worst_actions,
            },
            "portfolios": portfolios_out,
            "actions": audited_actions[:120],
            "news_log": self.state.get("news_log", [])[:80],
            "reviews": self.state.get("reviews", []),
        }

    def record_biweekly_audit(self, user_note: str = "") -> dict[str, Any]:
        """Save a permanent 2-week action audit snapshot and roll the next review +14 days."""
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
            "best_action": dash["audit"]["best_actions"][0] if dash["audit"]["best_actions"] else None,
            "worst_action": dash["audit"]["worst_actions"][0] if dash["audit"]["worst_actions"] else None,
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
        """Generate a standard .ics calendar reminder for the 2-week review date."""
        due_date = (self.state.get("review_due_date") or (datetime.now(timezone.utc) + timedelta(days=14)).strftime("%Y-%m-%d")).replace("-", "")
        uid = f"stock-pulse-review-{due_date}@stockpulse"
        now_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        desc = f"回到 Stock Pulse 檢討 10 套 AI 自主操盤方案過去 2 星期的持倉與每筆 BUY/SELL Action 好壞表現。\\n網址：{app_url}"
        return (
            "BEGIN:VCALENDAR\r\n"
            "VERSION:2.0\r\n"
            "PRODID:-//Stock Pulse Autopilot//Bi-Weekly Review//ZH\r\n"
            "BEGIN:VEVENT\r\n"
            f"UID:{uid}\r\n"
            f"DTSTAMP:{now_stamp}\r\n"
            f"DTSTART;VALUE=DATE:{due_date}\r\n"
            f"DTEND;VALUE=DATE:{due_date}\r\n"
            "SUMMARY:Stock Pulse 雙週 AI 操盤檢討（檢視 10 套方案與 Action 好壞）\r\n"
            f"DESCRIPTION:{desc}\r\n"
            "BEGIN:VALARM\r\n"
            "TRIGGER:-PT0M\r\n"
            "ACTION:DISPLAY\r\n"
            "DESCRIPTION:2 星期檢討時間到！打開 Stock Pulse 檢討 AI 的買賣決定。\r\n"
            "END:VALARM\r\n"
            "END:VEVENT\r\n"
            "END:VCALENDAR\r\n"
        )
