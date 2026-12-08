"""Technical analysis, support/resistance detection, alerts, and news sentiment."""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd


BULLISH_TERMS = {
    "beat", "beats", "beating", "surge", "surges", "surging", "soar", "soars",
    "rally", "rallies", "rallying", "jump", "jumps", "gain", "gains", "record",
    "high", "upgrade", "upgraded", "outperform", "buy", "bullish", "strong",
    "growth", "profit", "profits", "breakout", "boost", "boosts", "exceed",
    "exceeds", "optimistic", "momentum", "boom", "expands", "expansion",
    "positive", "rebound", "rebounds", "innovation", "partnership", "deal",
    "dividend", "buyback", "raises", "raised", "guidance", "ai", "demand",
}

BEARISH_TERMS = {
    "miss", "misses", "missed", "drop", "drops", "dropping", "fall", "falls",
    "falling", "plunge", "plunges", "slump", "slumps", "crash", "decline",
    "declines", "downgrade", "downgraded", "underperform", "sell", "bearish",
    "weak", "loss", "losses", "cut", "cuts", "warning", "warns", "risk",
    "risks", "lawsuit", "probe", "investigation", "recall", "layoff", "layoffs",
    "tariff", "tariffs", "inflation", "recession", "concern", "concerns",
    "delay", "delays", "shortfall", "disappoints", "disappointing", "headwind",
    "headwinds", "pressure", "tumble", "tumbles", "sink", "sinks", "fraud",
}


def safe_float(val: Any, digits: int = 2) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return round(f, digits)
    except (TypeError, ValueError):
        return None


def compute_rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    return rsi.fillna(50.0)


def compute_macd(
    series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[pd.Series, pd.Series, pd.Series]:
    ema_fast = series.ewm(span=fast, adjust=False).mean()
    ema_slow = series.ewm(span=slow, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    hist = macd_line - signal_line
    return macd_line, signal_line, hist


def compute_bollinger(
    series: pd.Series, window: int = 20, num_std: float = 2.0
) -> tuple[pd.Series, pd.Series, pd.Series]:
    mid = series.rolling(window=window).mean()
    std = series.rolling(window=window).std()
    upper = mid + num_std * std
    lower = mid - num_std * std
    return upper, mid, lower


def compute_indicators_for_df(df: pd.DataFrame) -> pd.DataFrame:
    """Attach SMA, EMA, RSI, MACD, and Bollinger Bands to an OHLCV DataFrame."""
    out = df.copy()
    close = out["Close"].astype(float)
    out["SMA20"] = close.rolling(20).mean()
    out["SMA50"] = close.rolling(50).mean()
    out["EMA12"] = close.ewm(span=12, adjust=False).mean()
    out["EMA26"] = close.ewm(span=26, adjust=False).mean()
    out["RSI14"] = compute_rsi(close, 14)
    macd_line, signal_line, hist = compute_macd(close)
    out["MACD"] = macd_line
    out["MACD_SIGNAL"] = signal_line
    out["MACD_HIST"] = hist
    bb_upper, bb_mid, bb_lower = compute_bollinger(close, 20, 2.0)
    out["BB_UPPER"] = bb_upper
    out["BB_MID"] = bb_mid
    out["BB_LOWER"] = bb_lower
    return out


def compute_support_resistance(daily_df: pd.DataFrame, current_price: float) -> dict[str, Any]:
    """Compute classic pivot points and recent swing support/resistance levels."""
    if daily_df is None or len(daily_df) < 2:
        return {
            "pivot": safe_float(current_price),
            "r1": None,
            "r2": None,
            "s1": None,
            "s2": None,
            "swing_high_20d": None,
            "swing_low_20d": None,
            "status": "資料不足",
            "distance_to_r1_pct": None,
            "distance_to_s1_pct": None,
        }

    prev = daily_df.iloc[-2] if len(daily_df) >= 2 else daily_df.iloc[-1]
    high = float(prev["High"])
    low = float(prev["Low"])
    close = float(prev["Close"])

    pivot = (high + low + close) / 3.0
    r1 = 2 * pivot - low
    s1 = 2 * pivot - high
    r2 = pivot + (high - low)
    s2 = pivot - (high - low)

    recent = daily_df.tail(20)
    swing_high = float(recent["High"].max())
    swing_low = float(recent["Low"].min())

    dist_r1 = ((r1 - current_price) / current_price * 100.0) if current_price else None
    dist_s1 = ((current_price - s1) / current_price * 100.0) if current_price else None

    if current_price >= r2:
        status = "強勢突破 R2 壓力"
    elif current_price >= r1:
        status = "突破 R1 壓力位"
    elif current_price <= s2:
        status = "跌破 S2 支撐"
    elif current_price <= s1:
        status = "跌破 S1 支撐位"
    elif dist_r1 is not None and dist_r1 <= 1.2:
        status = "逼近 R1 壓力位"
    elif dist_s1 is not None and dist_s1 <= 1.2:
        status = "回測 S1 支撐位"
    else:
        status = "區間內震盪"

    return {
        "pivot": safe_float(pivot),
        "r1": safe_float(r1),
        "r2": safe_float(r2),
        "s1": safe_float(s1),
        "s2": safe_float(s2),
        "swing_high_20d": safe_float(swing_high),
        "swing_low_20d": safe_float(swing_low),
        "status": status,
        "distance_to_r1_pct": safe_float(dist_r1),
        "distance_to_s1_pct": safe_float(dist_s1),
    }


def analyze_technical_state(
    symbol: str,
    daily_df: pd.DataFrame,
    current_price: float,
    change_pct: float,
    current_volume: float | None,
) -> dict[str, Any]:
    """Compute full technical indicators, composite score (0-100), and commentary."""
    if daily_df is None or len(daily_df) < 20:
        return {
            "score": 50,
            "signal": "中性",
            "signal_code": "neutral",
            "rsi14": None,
            "rsi_state": "中性",
            "sma20": None,
            "sma50": None,
            "macd": None,
            "macd_signal": None,
            "macd_hist": None,
            "macd_state": "中性",
            "bb_upper": None,
            "bb_mid": None,
            "bb_lower": None,
            "bb_pct_b": None,
            "bb_state": "軌道內",
            "volume_ratio": None,
            "volume_state": "正常",
            "reasons": ["歷史 K 線資料不足，暫時維持中性評級。"],
        }

    ind = compute_indicators_for_df(daily_df)
    last = ind.iloc[-1]
    prev = ind.iloc[-2] if len(ind) >= 2 else last

    rsi = safe_float(last["RSI14"], 1)
    sma20 = safe_float(last["SMA20"], 2)
    sma50 = safe_float(last["SMA50"], 2)
    macd = safe_float(last["MACD"], 3)
    macd_sig = safe_float(last["MACD_SIGNAL"], 3)
    macd_hist = safe_float(last["MACD_HIST"], 3)
    prev_hist = safe_float(prev["MACD_HIST"], 3)
    bb_upper = safe_float(last["BB_UPPER"], 2)
    bb_mid = safe_float(last["BB_MID"], 2)
    bb_lower = safe_float(last["BB_LOWER"], 2)

    bb_pct_b = None
    if bb_upper is not None and bb_lower is not None and (bb_upper - bb_lower) > 0:
        bb_pct_b = safe_float((current_price - bb_lower) / (bb_upper - bb_lower), 2)

    avg_vol_20 = float(daily_df["Volume"].tail(20).mean()) if "Volume" in daily_df else 0.0
    vol_now = float(current_volume) if current_volume else float(last["Volume"])
    volume_ratio = safe_float(vol_now / avg_vol_20, 2) if avg_vol_20 > 0 else None

    score = 50.0
    reasons: list[str] = []

    # 1. Moving Averages trend
    if sma20 is not None:
        if current_price > sma20:
            score += 10
            reasons.append(f"股價站上 20 日均線 ({sma20:.2f})，短線趨勢偏多。")
        else:
            score -= 10
            reasons.append(f"股價位於 20 日均線 ({sma20:.2f}) 下方，短線承壓。")

    if sma20 is not None and sma50 is not None:
        if sma20 > sma50:
            score += 10
            reasons.append(f"20 日均線高於 50 日均線 ({sma50:.2f})，中期多頭排列。")
        else:
            score -= 10
            reasons.append(f"20 日均線低於 50 日均線 ({sma50:.2f})，中期結構偏弱。")

    # 2. RSI momentum
    rsi_state = "中性"
    if rsi is not None:
        if rsi >= 70:
            rsi_state = "超買"
            score -= 6
            reasons.append(f"RSI(14) 達 {rsi:.1f} 進入超買區，留意高檔震盪或獲利了結。")
        elif rsi <= 30:
            rsi_state = "超賣"
            score += 8
            reasons.append(f"RSI(14) 降至 {rsi:.1f} 進入超賣區，具備技術性反彈條件。")
        elif rsi >= 55:
            rsi_state = "偏多"
            score += 6
        elif rsi <= 45:
            rsi_state = "偏空"
            score -= 6

    # 3. MACD crossover & momentum
    macd_state = "中性"
    if macd_hist is not None and prev_hist is not None:
        if prev_hist <= 0 < macd_hist:
            macd_state = "黃金交叉"
            score += 14
            reasons.append("MACD 柱狀體由負轉正，出現多頭黃金交叉訊號。")
        elif prev_hist >= 0 > macd_hist:
            macd_state = "死亡交叉"
            score -= 14
            reasons.append("MACD 柱狀體由正轉負，出現空頭死亡交叉訊號。")
        elif macd_hist > 0:
            macd_state = "多頭動能"
            score += 7
        else:
            macd_state = "空頭動能"
            score -= 7

    # 4. Bollinger Bands
    bb_state = "軌道內"
    if bb_upper is not None and bb_lower is not None:
        if current_price > bb_upper:
            bb_state = "突破上軌"
            score += 5
            reasons.append(f"股價突破布林上軌 ({bb_upper:.2f})，動能強勁但短線乖離偏大。")
        elif current_price < bb_lower:
            bb_state = "跌破下軌"
            score -= 5
            reasons.append(f"股價跌破布林下軌 ({bb_lower:.2f})，短線賣壓較重。")

    # 5. Volume confirmation
    volume_state = "正常"
    if volume_ratio is not None:
        if volume_ratio >= 1.8:
            volume_state = "爆量"
            if change_pct > 0:
                score += 8
                reasons.append(f"成交量達 20 日均量 {volume_ratio:.2f} 倍且上漲，價漲量增。")
            elif change_pct < 0:
                score -= 8
                reasons.append(f"成交量達 20 日均量 {volume_ratio:.2f} 倍且下跌，留意帶量下殺。")
        elif volume_ratio >= 1.25:
            volume_state = "溫和放量"
        elif volume_ratio <= 0.6:
            volume_state = "量縮"

    score = max(0, min(100, int(round(score))))
    if score >= 75:
        signal, signal_code = "強力偏多", "strong_buy"
    elif score >= 60:
        signal, signal_code = "偏多", "buy"
    elif score <= 25:
        signal, signal_code = "警戒偏空", "strong_sell"
    elif score <= 40:
        signal, signal_code = "偏空", "sell"
    else:
        signal, signal_code = "中性觀望", "neutral"

    return {
        "score": score,
        "signal": signal,
        "signal_code": signal_code,
        "rsi14": rsi,
        "rsi_state": rsi_state,
        "sma20": sma20,
        "sma50": sma50,
        "macd": macd,
        "macd_signal": macd_sig,
        "macd_hist": macd_hist,
        "macd_state": macd_state,
        "bb_upper": bb_upper,
        "bb_mid": bb_mid,
        "bb_lower": bb_lower,
        "bb_pct_b": bb_pct_b,
        "bb_state": bb_state,
        "volume_ratio": volume_ratio,
        "volume_state": volume_state,
        "reasons": reasons[:4],
    }


def score_news_sentiment(title: str, summary: str = "") -> dict[str, Any]:
    """Fast, deterministic lexicon-based financial headline sentiment scoring."""
    text = f"{title} {summary}".lower()
    tokens = re.findall(r"[a-z]+", text)
    pos_hits = [t for t in tokens if t in BULLISH_TERMS]
    neg_hits = [t for t in tokens if t in BEARISH_TERMS]

    pos_count = len(pos_hits)
    neg_count = len(neg_hits)

    if pos_count == 0 and neg_count == 0:
        return {"score": 0, "label": "中性", "code": "neutral", "keywords": []}

    raw = (pos_count - neg_count) / (pos_count + neg_count)
    score = int(round(raw * 100))

    if score >= 25:
        label, code = "偏多", "bullish"
    elif score <= -25:
        label, code = "偏空", "bearish"
    else:
        label, code = "中性", "neutral"

    keywords = list(dict.fromkeys(pos_hits + neg_hits))[:4]
    return {"score": score, "label": label, "code": code, "keywords": keywords}


def generate_alerts_for_stock(
    symbol: str,
    price: float,
    change_pct: float,
    technical: dict[str, Any],
    sr: dict[str, Any],
    price_move_threshold: float = 2.0,
) -> list[dict[str, Any]]:
    """Detect actionable price, volume, RSI, MACD, and S/R breakout alerts."""
    now_iso = datetime.now(timezone.utc).isoformat()
    alerts: list[dict[str, Any]] = []

    if abs(change_pct) >= price_move_threshold:
        direction = "急漲" if change_pct > 0 else "急跌"
        severity = "high" if abs(change_pct) >= price_move_threshold * 2 else "medium"
        alerts.append({
            "id": f"{symbol}:move:{direction}",
            "symbol": symbol,
            "type": "價格異動",
            "severity": severity,
            "title": f"{symbol} 盤中{direction} {change_pct:+.2f}%",
            "detail": f"目前報價 ${price:.2f}，波動幅度超過設定門檻 ±{price_move_threshold:.1f}%。",
            "timestamp": now_iso,
        })

    sr_status = sr.get("status", "")
    if "突破 R2" in sr_status or "突破 R1" in sr_status:
        alerts.append({
            "id": f"{symbol}:sr:resistance",
            "symbol": symbol,
            "type": "壓力突破",
            "severity": "high" if "R2" in sr_status else "medium",
            "title": f"{symbol} {sr_status}",
            "detail": f"現價 ${price:.2f} 已站上壓力位 R1 (${sr.get('r1')})。",
            "timestamp": now_iso,
        })
    elif "跌破 S2" in sr_status or "跌破 S1" in sr_status:
        alerts.append({
            "id": f"{symbol}:sr:support",
            "symbol": symbol,
            "type": "支撐跌破",
            "severity": "high" if "S2" in sr_status else "medium",
            "title": f"{symbol} {sr_status}",
            "detail": f"現價 ${price:.2f} 已跌破支撐位 S1 (${sr.get('s1')})。",
            "timestamp": now_iso,
        })

    rsi = technical.get("rsi14")
    if rsi is not None:
        if rsi >= 70:
            alerts.append({
                "id": f"{symbol}:rsi:overbought",
                "symbol": symbol,
                "type": "RSI 超買",
                "severity": "medium",
                "title": f"{symbol} RSI(14) 達 {rsi:.1f}（超買）",
                "detail": "短線動能過熱，留意追高風險與獲利了結賣壓。",
                "timestamp": now_iso,
            })
        elif rsi <= 30:
            alerts.append({
                "id": f"{symbol}:rsi:oversold",
                "symbol": symbol,
                "type": "RSI 超賣",
                "severity": "medium",
                "title": f"{symbol} RSI(14) 降至 {rsi:.1f}（超賣）",
                "detail": "短線跌幅乖離較大，可觀察是否出現止跌反彈訊號。",
                "timestamp": now_iso,
            })

    macd_state = technical.get("macd_state")
    if macd_state in ("黃金交叉", "死亡交叉"):
        alerts.append({
            "id": f"{symbol}:macd:{macd_state}",
            "symbol": symbol,
            "type": "MACD 交叉",
            "severity": "high",
            "title": f"{symbol} 出現 MACD {macd_state}",
            "detail": f"MACD 柱狀體轉折（{technical.get('macd_hist')}），動能方向切換。",
            "timestamp": now_iso,
        })

    vol_ratio = technical.get("volume_ratio")
    if vol_ratio is not None and vol_ratio >= 1.8:
        alerts.append({
            "id": f"{symbol}:vol:spike",
            "symbol": symbol,
            "type": "量能異常",
            "severity": "medium",
            "title": f"{symbol} 成交量放大至均量 {vol_ratio:.2f}x",
            "detail": f"資金明顯湧入或換手，搭配漲跌幅 {change_pct:+.2f}% 觀察主力動向。",
            "timestamp": now_iso,
        })

    bb_state = technical.get("bb_state")
    if bb_state in ("突破上軌", "跌破下軌"):
        alerts.append({
            "id": f"{symbol}:bb:{bb_state}",
            "symbol": symbol,
            "type": "布林通道",
            "severity": "info",
            "title": f"{symbol} {bb_state}",
            "detail": f"布林上軌 ${technical.get('bb_upper')} / 下軌 ${technical.get('bb_lower')}。",
            "timestamp": now_iso,
        })

    return alerts
