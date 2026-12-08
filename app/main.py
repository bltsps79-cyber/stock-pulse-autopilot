"""FastAPI server for Stock Pulse 24/7 Autonomous AI Trading & Real-Time US Market Terminal."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncGenerator

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.autopilot import AutonomousTrader
from app.engine import MarketEngine
from app.market_data import fetch_chart_series, fetch_stock_snapshot
from app.smart_money import fetch_smart_money
from app.strategies import (
    STRATEGY_DEFINITIONS,
    compute_backtests_and_prices,
    get_strategies_payload,
    record_biweekly_review,
)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

engine = MarketEngine()
autopilot = AutonomousTrader()


async def _delayed_warm_backtests() -> None:
    await asyncio.sleep(12.0)
    await asyncio.to_thread(compute_backtests_and_prices)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    engine.start()
    autopilot.start()
    asyncio.create_task(_delayed_warm_backtests())
    yield
    await autopilot.stop()
    await engine.stop()


app = FastAPI(
    title="Stock Pulse Autopilot — 24/7 AI 自主操盤與美股即時分析終端",
    version="2.0.0",
    lifespan=lifespan,
)


class WatchlistAddRequest(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=12)


class ConfigUpdateRequest(BaseModel):
    scan_interval: int | None = Field(default=None, ge=10, le=600)
    price_alert_threshold: float | None = Field(default=None, ge=0.5, le=20.0)
    webhook_url: str | None = None


class ReviewRequest(BaseModel):
    note: str = Field(default="", max_length=600)


@app.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "scan_count": engine.scan_count,
        "autopilot_cycles": autopilot.state.get("cycle_count", 0),
        "autopilot_initialized": bool(autopilot.state.get("initialized")),
        "news_read_total": autopilot.state.get("news_read_total", 0),
        "last_scan_at": engine.last_scan_at,
        "tracked": len(engine.watchlist),
    }


@app.get("/api/state")
async def get_state() -> dict:
    return engine.get_state()


@app.get("/api/stream")
async def stream_state() -> StreamingResponse:
    queue = engine.subscribe()

    async def event_generator() -> AsyncGenerator[str, None]:
        try:
            import json

            initial = json.dumps(engine.get_state(), ensure_ascii=False)
            yield f"data: {initial}\n\n"
            while True:
                try:
                    data = await asyncio.wait_for(queue.get(), timeout=25.0)
                    yield f"data: {data}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            engine.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/watchlist")
async def add_watchlist_symbol(req: WatchlistAddRequest) -> dict:
    sym = req.symbol.strip().upper()
    if not sym.replace(".", "").replace("-", "").isalnum():
        raise HTTPException(status_code=400, detail="無效的股票代號格式")

    if sym not in engine.watchlist:
        snap = await asyncio.to_thread(fetch_stock_snapshot, sym)
        if not snap:
            raise HTTPException(status_code=404, detail=f"找不到美股代號 {sym} 或無法取得報價")
        engine.stocks[sym] = snap
        engine.add_symbol(sym)
    return {"watchlist": engine.watchlist, "added": sym}


@app.delete("/api/watchlist/{symbol}")
async def delete_watchlist_symbol(symbol: str) -> dict:
    sym = symbol.strip().upper()
    if len(engine.watchlist) <= 1:
        raise HTTPException(status_code=400, detail="觀察清單至少需保留一檔標的")
    wl = engine.remove_symbol(sym)
    return {"watchlist": wl, "removed": sym}


@app.post("/api/config")
async def update_config(req: ConfigUpdateRequest) -> dict:
    if req.webhook_url is not None:
        autopilot.webhook_url = req.webhook_url.strip()
    return engine.update_config(
        scan_interval=req.scan_interval,
        price_alert_threshold=req.price_alert_threshold,
        webhook_url=req.webhook_url,
    )


@app.post("/api/refresh")
async def trigger_refresh() -> dict:
    asyncio.create_task(engine.scan_once())
    return {"triggered": True}


@app.get("/api/chart/{symbol}")
async def get_chart(
    symbol: str,
    range: str = Query(default="3mo", pattern="^(1d|5d|1mo|3mo|6mo|1y)$"),
) -> dict:
    data = await asyncio.to_thread(fetch_chart_series, symbol, range)
    if not data.get("candles"):
        raise HTTPException(status_code=404, detail=f"無法取得 {symbol} 的圖表資料")
    return data


@app.get("/api/smart-money/{symbol}")
async def get_smart_money(symbol: str) -> dict:
    data = await asyncio.to_thread(fetch_smart_money, symbol)
    return data


# --- 24/7 Autonomous AI Paper-Trading & News-Reading Endpoints ---
@app.get("/api/autopilot")
async def get_autopilot_dashboard() -> dict:
    if not autopilot.state.get("initialized") and not autopilot.is_running_cycle:
        await autopilot.run_cycle()
    return await asyncio.to_thread(autopilot.get_dashboard_payload)


@app.api_route("/api/autopilot/tick", methods=["GET", "POST"])
async def autopilot_tick() -> dict:
    """Trigger one autonomous news-reading & trading decision cycle (also used by 24/7 cron keepalive)."""
    return await autopilot.run_cycle()


@app.post("/api/autopilot/review")
async def autopilot_record_review(req: ReviewRequest) -> dict:
    entry = await asyncio.to_thread(autopilot.record_biweekly_audit, req.note)
    return {"recorded": True, "review": entry}


@app.get("/api/autopilot/reminder.ics")
async def autopilot_reminder_ics(request: Request) -> PlainTextResponse:
    app_url = str(request.base_url).rstrip("/")
    ics = autopilot.generate_ics_reminder(app_url)
    return PlainTextResponse(
        content=ics,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="stock-pulse-2week-review.ics"'},
    )


# --- Legacy / Deep Strategy Comparison Endpoints ---
@app.get("/api/strategies")
async def get_strategies() -> dict:
    return await asyncio.to_thread(get_strategies_payload, engine.stocks)


@app.post("/api/strategies/review")
async def post_strategy_review(req: ReviewRequest) -> dict:
    entry = await asyncio.to_thread(record_biweekly_review, engine.stocks, req.note)
    return {"recorded": True, "review": entry}


@app.post("/api/strategies/{strategy_id}/activate")
async def activate_strategy_watchlist(strategy_id: str) -> dict:
    target = next((s for s in STRATEGY_DEFINITIONS if s["id"] == strategy_id), None)
    if not target:
        raise HTTPException(status_code=404, detail=f"找不到方案 {strategy_id}")
    symbols = ["SPY", "QQQ"] + [h["symbol"] for h in target["holdings"]]
    wl = engine.replace_watchlist(symbols)
    return {"activated": strategy_id, "name": target["name"], "watchlist": wl}


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "index.html",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )
