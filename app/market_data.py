"""Fast, connection-pooled real-time market data, charts, news, and fundamentals fetcher."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pandas as pd
import yfinance as yf

from app.analytics import (
    analyze_technical_state,
    compute_indicators_for_df,
    compute_support_resistance,
    safe_float,
    score_news_sentiment,
)

ET_TZ = ZoneInfo("America/New_York")

YF_HEADERS = {
    "User-Agent": "Mozilla/5.0",
}

# Shared persistent HTTP client (IPv4 + retries avoids IPv6 Errno 101 & reuses TLS to Yahoo Finance)
_HTTP = httpx.Client(
    headers=YF_HEADERS,
    transport=httpx.HTTPTransport(local_address="0.0.0.0", retries=2),
    timeout=httpx.Timeout(10.0, connect=5.0),
    limits=httpx.Limits(max_connections=8, max_keepalive_connections=6),
    follow_redirects=True,
)

# Caches
_FUNDAMENTAL_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_FUNDAMENTAL_TTL_SEC = 1800.0

_CHART_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
_CHART_TTL_SEC = 45.0


def get_us_market_session() -> dict[str, Any]:
    """Return current US equity market session status in America/New_York time."""
    now_et = datetime.now(ET_TZ)
    weekday = now_et.weekday()
    hhmm = now_et.hour * 60 + now_et.minute

    if weekday >= 5:
        code, label = "closed", "美股休市（週末）"
    elif 240 <= hhmm < 570:
        code, label = "pre", "美股盤前交易"
    elif 570 <= hhmm < 960:
        code, label = "open", "美股開盤中"
    elif 960 <= hhmm < 1200:
        code, label = "after", "美股盤後交易"
    else:
        code, label = "closed", "美股休市"

    return {
        "code": code,
        "label": label,
        "et_time": now_et.strftime("%Y-%m-%d %H:%M:%S ET"),
    }


def _fetch_yahoo_chart_raw(
    symbol: str, range_str: str = "6mo", interval: str = "1d", include_prepost: bool = False
) -> tuple[dict[str, Any] | None, pd.DataFrame | None]:
    """Fetch OHLCV and meta directly from Yahoo Finance v8 chart API."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    params = {
        "range": range_str,
        "interval": interval,
        "includePrePost": "true" if include_prepost else "false",
    }
    try:
        resp = _HTTP.get(url, params=params)
        if resp.status_code != 200:
            return None, None
        data = resp.json()
        results = (data.get("chart") or {}).get("result") or []
        if not results:
            return None, None
        res = results[0]
        meta = res.get("meta") or {}
        timestamps = res.get("timestamp") or []
        quote = ((res.get("indicators") or {}).get("quote") or [{}])[0]
        if not timestamps or not quote:
            return meta, None

        df = pd.DataFrame(
            {
                "Open": quote.get("open", []),
                "High": quote.get("high", []),
                "Low": quote.get("low", []),
                "Close": quote.get("close", []),
                "Volume": quote.get("volume", []),
            },
            index=pd.to_datetime(timestamps, unit="s", utc=True),
        )
        df = df.dropna(subset=["Close"])
        df["Open"] = df["Open"].fillna(df["Close"])
        df["High"] = df["High"].fillna(df["Close"])
        df["Low"] = df["Low"].fillna(df["Close"])
        df["Volume"] = df["Volume"].fillna(0)
        return meta, df
    except Exception as exc:
        print(f"[market_data] Chart API error for {symbol} ({range_str}): {exc}")
        return None, None


def _fetch_yahoo_news(symbol: str, count: int = 5) -> list[dict[str, Any]]:
    """Fetch latest news for a ticker from Yahoo Finance search API."""
    url = "https://query1.finance.yahoo.com/v1/finance/search"
    params = {"q": symbol, "quotesCount": 0, "newsCount": count}
    items: list[dict[str, Any]] = []
    try:
        resp = _HTTP.get(url, params=params)
        if resp.status_code != 200:
            return items
        raw_news = resp.json().get("news") or []
        for raw in raw_news[:count]:
            title = (raw.get("title") or "").strip()
            if not title:
                continue
            pub_ts = raw.get("providerPublishTime")
            if pub_ts:
                pub_iso = datetime.fromtimestamp(int(pub_ts), tz=timezone.utc).isoformat()
            else:
                pub_iso = datetime.now(timezone.utc).isoformat()
            sentiment = score_news_sentiment(title)
            items.append(
                {
                    "id": raw.get("uuid") or f"{symbol}:{hash(title)}",
                    "symbol": symbol,
                    "title": title,
                    "summary": "",
                    "publisher": raw.get("publisher") or "Yahoo Finance",
                    "link": raw.get("link") or "",
                    "published_at": pub_iso,
                    "sentiment": sentiment,
                }
            )
    except Exception as exc:
        print(f"[market_data] News API error for {symbol}: {exc}")
    return items


def _get_cached_fundamentals(symbol: str, meta: dict[str, Any]) -> dict[str, Any]:
    """Return cached full fundamentals if available, else baseline from chart meta."""
    cached = _FUNDAMENTAL_CACHE.get(symbol)
    base = {
        "name": meta.get("shortName") or meta.get("longName") or symbol,
        "sector": meta.get("instrumentType") or "EQUITY",
        "industry": "",
        "market_cap": None,
        "pe_ttm": None,
        "pe_forward": None,
        "eps_ttm": None,
        "beta": None,
        "dividend_yield": None,
        "week52_high": safe_float(meta.get("fiftyTwoWeekHigh")),
        "week52_low": safe_float(meta.get("fiftyTwoWeekLow")),
        "target_mean": None,
        "recommendation": None,
    }
    if cached:
        merged = {**base, **{k: v for k, v in cached[1].items() if v is not None}}
        return merged
    return base


def enrich_fundamentals_for_symbols(symbols: list[str]) -> bool:
    """Gently enrich fundamental valuation metrics (P/E, Market Cap, EPS, Beta) via yfinance."""
    now = time.time()
    updated_any = False
    for sym in symbols:
        cached = _FUNDAMENTAL_CACHE.get(sym)
        if cached and (now - cached[0]) < _FUNDAMENTAL_TTL_SEC:
            continue
        try:
            info = yf.Ticker(sym).info or {}
            if info:
                div = info.get("dividendYield")
                data = {
                    "name": info.get("shortName") or info.get("longName") or sym,
                    "sector": info.get("sector") or info.get("quoteType") or "美股標的",
                    "industry": info.get("industry") or "",
                    "market_cap": info.get("marketCap"),
                    "pe_ttm": safe_float(info.get("trailingPE")),
                    "pe_forward": safe_float(info.get("forwardPE")),
                    "eps_ttm": safe_float(info.get("trailingEps")),
                    "beta": safe_float(info.get("beta")),
                    "dividend_yield": safe_float(
                        div if (div or 0) > 1 else (div or 0) * 100
                    )
                    if div is not None
                    else None,
                    "week52_high": safe_float(info.get("fiftyTwoWeekHigh")),
                    "week52_low": safe_float(info.get("fiftyTwoWeekLow")),
                    "target_mean": safe_float(info.get("targetMeanPrice")),
                    "recommendation": (info.get("recommendationKey") or "").upper() or None,
                }
                _FUNDAMENTAL_CACHE[sym] = (time.time(), data)
                updated_any = True
        except Exception as exc:
            print(f"[market_data] Fundamentals enrich skipped for {sym}: {exc}")
    return updated_any


def _df_to_chart_payload(symbol: str, range_key: str, interval: str, df: pd.DataFrame) -> dict[str, Any]:
    ind = compute_indicators_for_df(df)
    candles = []
    sma20 = []
    sma50 = []
    bb_upper = []
    bb_lower = []
    rsi = []
    volume = []

    seen_ts: set[int] = set()
    for ts, row in ind.iterrows():
        epoch = int(pd.Timestamp(ts).timestamp())
        if epoch in seen_ts:
            continue
        seen_ts.add(epoch)

        o = safe_float(row["Open"])
        h = safe_float(row["High"])
        l = safe_float(row["Low"])
        c = safe_float(row["Close"])
        v = int(row["Volume"]) if pd.notna(row["Volume"]) else 0
        if None in (o, h, l, c):
            continue

        candles.append({"time": epoch, "open": o, "high": h, "low": l, "close": c})
        volume.append(
            {
                "time": epoch,
                "value": v,
                "color": "rgba(16, 185, 129, 0.35)" if c >= o else "rgba(239, 68, 68, 0.35)",
            }
        )

        if pd.notna(row["SMA20"]):
            sma20.append({"time": epoch, "value": safe_float(row["SMA20"])})
        if pd.notna(row["SMA50"]):
            sma50.append({"time": epoch, "value": safe_float(row["SMA50"])})
        if pd.notna(row["BB_UPPER"]):
            bb_upper.append({"time": epoch, "value": safe_float(row["BB_UPPER"])})
        if pd.notna(row["BB_LOWER"]):
            bb_lower.append({"time": epoch, "value": safe_float(row["BB_LOWER"])})
        if pd.notna(row["RSI14"]):
            rsi.append({"time": epoch, "value": safe_float(row["RSI14"], 1)})

    return {
        "symbol": symbol,
        "range": range_key,
        "interval": interval,
        "candles": candles,
        "volume": volume,
        "sma20": sma20,
        "sma50": sma50,
        "bb_upper": bb_upper,
        "bb_lower": bb_lower,
        "rsi": rsi,
    }


def fetch_stock_snapshot(symbol: str) -> dict[str, Any] | None:
    """Fetch live quote, technicals, S/R levels, fundamentals, sparkline, and news."""
    sym = symbol.strip().upper()
    if not sym:
        return None

    meta, daily_df = _fetch_yahoo_chart_raw(sym, range_str="6mo", interval="1d")
    if meta is None or daily_df is None or daily_df.empty:
        return None

    # Pre-warm the 3mo & 6mo chart caches directly from this fetch so chart clicks are instant!
    now = time.time()
    _CHART_CACHE[(sym, "6mo")] = (now, _df_to_chart_payload(sym, "6mo", "1d", daily_df))
    _CHART_CACHE[(sym, "3mo")] = (now, _df_to_chart_payload(sym, "3mo", "1d", daily_df.tail(65)))

    last_close = float(daily_df["Close"].iloc[-1])
    prev_close_daily = float(daily_df["Close"].iloc[-2]) if len(daily_df) >= 2 else last_close

    price = float(meta.get("regularMarketPrice") or last_close)
    prev_close = float(meta.get("previousClose") or prev_close_daily)
    if prev_close <= 0:
        prev_close = prev_close_daily

    change = price - prev_close
    change_pct = (change / prev_close * 100.0) if prev_close else 0.0

    day_high = float(meta.get("regularMarketDayHigh") or daily_df["High"].iloc[-1])
    day_low = float(meta.get("regularMarketDayLow") or daily_df["Low"].iloc[-1])
    volume = float(meta.get("regularMarketVolume") or daily_df["Volume"].iloc[-1])

    def _period_return(days: int) -> float | None:
        if len(daily_df) > days:
            base = float(daily_df["Close"].iloc[-(days + 1)])
            if base > 0:
                return safe_float((price - base) / base * 100.0)
        return None

    returns = {
        "d5": _period_return(5),
        "m1": _period_return(21),
        "m3": _period_return(63),
    }

    spark = [safe_float(v) for v in daily_df["Close"].tail(30).tolist()]
    spark = [v for v in spark if v is not None]

    technical = analyze_technical_state(sym, daily_df, price, change_pct, volume)
    sr = compute_support_resistance(daily_df, price)
    fundamentals = _get_cached_fundamentals(sym, meta)

    w52_h = fundamentals.get("week52_high")
    w52_l = fundamentals.get("week52_low")
    if w52_h and w52_l and w52_h > w52_l:
        fundamentals["week52_pos_pct"] = safe_float(
            max(0.0, min(100.0, (price - w52_l) / (w52_h - w52_l) * 100.0)), 1
        )
    else:
        fundamentals["week52_pos_pct"] = None

    news_items = _fetch_yahoo_news(sym, count=4)
    if news_items:
        avg_sent = int(round(sum(n["sentiment"]["score"] for n in news_items) / len(news_items)))
    else:
        avg_sent = 0
    sent_label = "偏多" if avg_sent >= 15 else "偏空" if avg_sent <= -15 else "中性"
    sent_code = "bullish" if avg_sent >= 15 else "bearish" if avg_sent <= -15 else "neutral"

    return {
        "symbol": sym,
        "name": fundamentals["name"],
        "price": safe_float(price),
        "prev_close": safe_float(prev_close),
        "change": safe_float(change),
        "change_pct": safe_float(change_pct),
        "day_high": safe_float(day_high),
        "day_low": safe_float(day_low),
        "volume": int(volume) if volume else 0,
        "returns": returns,
        "sparkline": spark,
        "technical": technical,
        "support_resistance": sr,
        "fundamentals": fundamentals,
        "sentiment": {
            "score": avg_sent,
            "label": sent_label,
            "code": sent_code,
            "article_count": len(news_items),
        },
        "news": news_items,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def fetch_watchlist_batch(symbols: list[str]) -> dict[str, dict[str, Any]]:
    """Concurrently fetch snapshots using gentle concurrency (4 workers) over pooled HTTP."""
    results: dict[str, dict[str, Any]] = {}
    unique_syms = list(dict.fromkeys(s.strip().upper() for s in symbols if s.strip()))
    if not unique_syms:
        return results

    with ThreadPoolExecutor(max_workers=min(4, len(unique_syms))) as pool:
        future_map = {pool.submit(fetch_stock_snapshot, sym): sym for sym in unique_syms}
        for future in as_completed(future_map):
            sym = future_map[future]
            try:
                snap = future.result()
                if snap:
                    results[sym] = snap
            except Exception as exc:
                print(f"[market_data] Worker failed for {sym}: {exc}")
    return results


def fetch_chart_series(symbol: str, range_key: str = "3mo") -> dict[str, Any]:
    """Fetch OHLCV + indicator series with 45s in-memory caching for instant UI switching."""
    sym = symbol.strip().upper()
    now = time.time()
    cached = _CHART_CACHE.get((sym, range_key))
    if cached and (now - cached[0]) < _CHART_TTL_SEC:
        return cached[1]

    range_map = {
        "1d": ("1d", "5m", True),
        "5d": ("5d", "15m", False),
        "1mo": ("1mo", "1h", False),
        "3mo": ("3mo", "1d", False),
        "6mo": ("6mo", "1d", False),
        "1y": ("1y", "1d", False),
    }
    period, interval, prepost = range_map.get(range_key, ("3mo", "1d", False))
    _meta, df = _fetch_yahoo_chart_raw(sym, range_str=period, interval=interval, include_prepost=prepost)
    if df is None or df.empty:
        return {"symbol": sym, "range": range_key, "candles": []}

    payload = _df_to_chart_payload(sym, range_key, interval, df)
    _CHART_CACHE[(sym, range_key)] = (time.time(), payload)
    return payload
