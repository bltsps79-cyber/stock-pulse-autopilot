"""Continuous background market scanning engine, state store, SSE broadcaster, and webhook alerts."""

from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app.analytics import generate_alerts_for_stock
from app.market_data import (
    enrich_fundamentals_for_symbols,
    fetch_watchlist_batch,
    get_us_market_session,
)
from app.smart_money import (
    enrich_smart_money_batch,
    generate_smart_money_alerts,
    get_cached_smart_money,
)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
STATE_FILE = DATA_DIR / "config.json"

DEFAULT_WATCHLIST = ["SPY", "QQQ", "NVDA", "AAPL", "TSLA", "MSFT", "AMZN", "META"]


class MarketEngine:
    def __init__(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.started_at = datetime.now(timezone.utc).isoformat()
        self.scan_count = 0
        self.last_scan_at: str | None = None
        self.last_scan_duration_ms: int = 0
        self.is_scanning = False

        self.watchlist: list[str] = list(DEFAULT_WATCHLIST)
        self.scan_interval: int = int(os.environ.get("SCAN_INTERVAL_SECONDS", "30"))
        self.price_alert_threshold: float = 2.0
        self.webhook_url: str = os.environ.get("ALERT_WEBHOOK_URL", "")

        self.stocks: dict[str, dict[str, Any]] = {}
        self.alerts: list[dict[str, Any]] = []
        self.news_feed: list[dict[str, Any]] = []
        self._seen_alert_cooldown: dict[str, float] = {}
        self._subscribers: set[asyncio.Queue[str]] = set()
        self._task: asyncio.Task[None] | None = None
        self._wakeup = asyncio.Event()

        self._load_config()

    def _load_config(self) -> None:
        if STATE_FILE.exists():
            try:
                cfg = json.loads(STATE_FILE.read_text(encoding="utf-8"))
                wl = cfg.get("watchlist")
                if isinstance(wl, list) and wl:
                    self.watchlist = [str(s).strip().upper() for s in wl if str(s).strip()]
                if isinstance(cfg.get("scan_interval"), int):
                    self.scan_interval = max(10, min(600, cfg["scan_interval"]))
                if isinstance(cfg.get("price_alert_threshold"), (int, float)):
                    self.price_alert_threshold = max(0.5, min(20.0, float(cfg["price_alert_threshold"])))
                if isinstance(cfg.get("webhook_url"), str):
                    self.webhook_url = cfg["webhook_url"].strip()
            except Exception as exc:
                print(f"[engine] Failed loading config: {exc}")

    def _save_config(self) -> None:
        try:
            STATE_FILE.write_text(
                json.dumps(
                    {
                        "watchlist": self.watchlist,
                        "scan_interval": self.scan_interval,
                        "price_alert_threshold": self.price_alert_threshold,
                        "webhook_url": self.webhook_url,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
        except Exception as exc:
            print(f"[engine] Failed saving config: {exc}")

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

    def trigger_scan(self) -> None:
        self._wakeup.set()

    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=8)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        self._subscribers.discard(q)

    def _broadcast_state(self) -> None:
        payload = json.dumps(self.get_state(), ensure_ascii=False)
        dead: list[asyncio.Queue[str]] = []
        for q in self._subscribers:
            try:
                if q.full():
                    q.get_nowait()
                q.put_nowait(payload)
            except Exception:
                dead.append(q)
        for q in dead:
            self._subscribers.discard(q)

    async def _send_webhook(self, alerts: list[dict[str, Any]]) -> None:
        if not self.webhook_url or not alerts:
            return
        lines = [f"• [{a['type']}] {a['title']} — {a['detail']}" for a in alerts[:5]]
        text = "📊 Stock Pulse 即時美股預警\n" + "\n".join(lines)
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                # Works with Discord (`content`) and Slack/generic (`text`)
                await client.post(self.webhook_url, json={"content": text, "text": text})
        except Exception as exc:
            print(f"[engine] Webhook dispatch failed: {exc}")

    async def scan_once(self) -> None:
        if self.is_scanning:
            return
        self.is_scanning = True
        t0 = time.perf_counter()
        try:
            symbols = list(self.watchlist)
            snapshots = await asyncio.to_thread(fetch_watchlist_batch, symbols)

            if snapshots:
                # Merge into existing stocks so transient errors never drop a tracked ticker
                for sym, snap in snapshots.items():
                    self.stocks[sym] = snap
                self.stocks = {sym: self.stocks[sym] for sym in symbols if sym in self.stocks}

                # Aggregate deduplicated news feed sorted by published_at desc
                seen_titles: set[str] = set()
                merged_news: list[dict[str, Any]] = []
                for sym in symbols:
                    snap = self.stocks.get(sym)
                    if not snap:
                        continue
                    for item in snap.get("news", []):
                        key = item["title"].lower()
                        if key not in seen_titles:
                            seen_titles.add(key)
                            merged_news.append(item)
                merged_news.sort(key=lambda x: x.get("published_at", ""), reverse=True)
                self.news_feed = merged_news[:30]

                # Generate & deduplicate alerts (15-min cooldown per alert id)
                now = time.time()
                fresh_alerts: list[dict[str, Any]] = []
                for sym in symbols:
                    snap = self.stocks.get(sym)
                    if not snap or snap.get("price") is None:
                        continue
                    detected = generate_alerts_for_stock(
                        symbol=sym,
                        price=float(snap["price"]),
                        change_pct=float(snap.get("change_pct") or 0.0),
                        technical=snap["technical"],
                        sr=snap["support_resistance"],
                        price_move_threshold=self.price_alert_threshold,
                    )
                    sm_cached = get_cached_smart_money(sym)
                    if sm_cached:
                        detected.extend(generate_smart_money_alerts(sym, sm_cached))
                    for alert in detected:
                        last_ts = self._seen_alert_cooldown.get(alert["id"], 0.0)
                        if (now - last_ts) >= 900.0:
                            self._seen_alert_cooldown[alert["id"]] = now
                            fresh_alerts.append(alert)

                if fresh_alerts:
                    self.alerts = (fresh_alerts + self.alerts)[:80]
                    await self._send_webhook(fresh_alerts)

                self.scan_count += 1
                self.last_scan_at = datetime.now(timezone.utc).isoformat()
                self.last_scan_duration_ms = int((time.perf_counter() - t0) * 1000)
                self._broadcast_state()

                # Enrich full fundamentals + SEC Form 4 / 13F gently in background
                if not getattr(self, "_enrich_running", False):
                    asyncio.create_task(self._enrich_fundamentals_bg(symbols))
        except Exception as exc:
            print(f"[engine] Scan cycle error: {exc}")
        finally:
            self.is_scanning = False

    async def _enrich_fundamentals_bg(self, symbols: list[str]) -> None:
        self._enrich_running = True
        try:
            updated_fund = await asyncio.to_thread(enrich_fundamentals_for_symbols, symbols)
            updated_sm = await asyncio.to_thread(enrich_smart_money_batch, symbols)
            if updated_fund or updated_sm:
                self.trigger_scan()
        finally:
            self._enrich_running = False

    async def _loop(self) -> None:
        while True:
            await self.scan_once()
            self._wakeup.clear()
            try:
                await asyncio.wait_for(self._wakeup.wait(), timeout=float(self.scan_interval))
            except asyncio.TimeoutError:
                pass

    def add_symbol(self, symbol: str) -> list[str]:
        sym = symbol.strip().upper()
        if sym and sym not in self.watchlist:
            self.watchlist.append(sym)
            self._save_config()
            self.trigger_scan()
        return self.watchlist

    def remove_symbol(self, symbol: str) -> list[str]:
        sym = symbol.strip().upper()
        if sym in self.watchlist and len(self.watchlist) > 1:
            self.watchlist = [s for s in self.watchlist if s != sym]
            self.stocks.pop(sym, None)
            self._save_config()
            self._broadcast_state()
        return self.watchlist

    def replace_watchlist(self, symbols: list[str]) -> list[str]:
        cleaned = list(dict.fromkeys(s.strip().upper() for s in symbols if s.strip()))
        if cleaned:
            self.watchlist = cleaned
            self._save_config()
            self.trigger_scan()
        return self.watchlist

    def update_config(
        self,
        scan_interval: int | None = None,
        price_alert_threshold: float | None = None,
        webhook_url: str | None = None,
    ) -> dict[str, Any]:
        if scan_interval is not None:
            self.scan_interval = max(10, min(600, int(scan_interval)))
        if price_alert_threshold is not None:
            self.price_alert_threshold = max(0.5, min(20.0, float(price_alert_threshold)))
        if webhook_url is not None:
            self.webhook_url = webhook_url.strip()
        self._save_config()
        self.trigger_scan()
        return {
            "scan_interval": self.scan_interval,
            "price_alert_threshold": self.price_alert_threshold,
            "webhook_url": self.webhook_url,
        }

    def get_state(self) -> dict[str, Any]:
        ordered_stocks = []
        smart_money_feed: list[dict[str, Any]] = []
        for s in self.watchlist:
            if s not in self.stocks:
                continue
            item = dict(self.stocks[s])
            sm = get_cached_smart_money(s)
            if sm:
                item["smart_money"] = sm
                for tx in (sm.get("form4") or {}).get("transactions", [])[:4]:
                    if tx.get("action_code") in ("buy", "sell"):
                        smart_money_feed.append({"symbol": s, **tx})
            ordered_stocks.append(item)

        smart_money_feed.sort(key=lambda x: x.get("date", ""), reverse=True)

        bullish_count = sum(
            1 for s in ordered_stocks if s["technical"]["signal_code"] in ("strong_buy", "buy")
        )
        bearish_count = sum(
            1 for s in ordered_stocks if s["technical"]["signal_code"] in ("strong_sell", "sell")
        )
        avg_sentiment = (
            int(
                round(
                    sum(n["sentiment"]["score"] for n in self.news_feed) / len(self.news_feed)
                )
            )
            if self.news_feed
            else 0
        )

        return {
            "session": get_us_market_session(),
            "engine": {
                "started_at": self.started_at,
                "scan_count": self.scan_count,
                "last_scan_at": self.last_scan_at,
                "last_scan_duration_ms": self.last_scan_duration_ms,
                "scan_interval": self.scan_interval,
                "price_alert_threshold": self.price_alert_threshold,
                "webhook_configured": bool(self.webhook_url),
                "is_scanning": self.is_scanning,
            },
            "summary": {
                "tracked_count": len(ordered_stocks),
                "bullish_count": bullish_count,
                "bearish_count": bearish_count,
                "neutral_count": len(ordered_stocks) - bullish_count - bearish_count,
                "market_sentiment_score": avg_sentiment,
                "market_sentiment_label": (
                    "偏多樂觀" if avg_sentiment >= 15 else "偏空謹慎" if avg_sentiment <= -15 else "中性觀望"
                ),
            },
            "watchlist": self.watchlist,
            "stocks": ordered_stocks,
            "alerts": self.alerts,
            "news": self.news_feed,
            "smart_money_feed": smart_money_feed[:20],
        }
