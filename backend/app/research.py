import bisect
from datetime import datetime, timedelta
from pathlib import Path

from .market import FileMarketDataProvider, MarketTick, calculate_market_stats
from .odds import OddsEngine
from .products import beats_price_in_band, beats_board, settlement_for_steps


def _downsample(ticks: list[MarketTick], limit: int = 240) -> list[dict]:
    if len(ticks) <= limit:
        selected = ticks
    else:
        step = (len(ticks) - 1) / (limit - 1)
        selected = [ticks[round(index * step)] for index in range(limit)]
    return [{"timestamp": tick.timestamp, "price": tick.price} for tick in selected]


def _profile(ticks: list[MarketTick]) -> dict:
    if len(ticks) < 2:
        return {"data_points": len(ticks), "flat_ticks": 0, "flat_ratio_pct": 0.0,
                "shock_events": 0, "largest_tick_move_pct": 0.0, "min_price": ticks[0].price if ticks else 0,
                "max_price": ticks[0].price if ticks else 0, "range_pct": 0.0, "flat_runs": [], "shock_runs": []}
    moves = [ticks[index].price / ticks[index - 1].price - 1 for index in range(1, len(ticks))]
    flat_ticks = sum(1 for move in moves if abs(move) < 1e-12)
    shock_indexes = [index for index, move in enumerate(moves, start=1) if abs(move) >= 0.001]
    flat_runs: list[dict] = []
    run_start: int | None = None
    for index, move in enumerate(moves, start=1):
        if abs(move) < 1e-12 and run_start is None:
            run_start = index - 1
        if (abs(move) >= 1e-12 or index == len(moves)) and run_start is not None:
            end = index - 1 if abs(move) >= 1e-12 else index
            if end - run_start >= 20:
                flat_runs.append({"start": ticks[run_start].timestamp, "end": ticks[end].timestamp,
                                  "ticks": end - run_start + 1})
            run_start = None
    shock_runs: list[dict] = []
    for index in shock_indexes:
        shock_runs.append({"timestamp": ticks[index].timestamp, "move_pct": moves[index - 1] * 100})
    prices = [tick.price for tick in ticks]
    return {
        "data_points": len(ticks),
        "flat_ticks": flat_ticks,
        "flat_ratio_pct": flat_ticks / len(moves) * 100,
        "shock_events": len(shock_indexes),
        "largest_tick_move_pct": max(abs(move) for move in moves) * 100,
        "min_price": min(prices),
        "max_price": max(prices),
        "range_pct": (max(prices) / min(prices) - 1) * 100,
        "flat_runs": flat_runs[:12],
        "shock_runs": shock_runs[:24],
    }


def research_snapshot(data_dir: Path, symbol: str, live_stats: dict | None = None) -> dict:
    ticks = FileMarketDataProvider(data_dir, [symbol]).load()[symbol]
    stats = calculate_market_stats(ticks).as_dict()
    return {"symbol": symbol, "series": _downsample(ticks), "profile": _profile(ticks),
            "historical_stats": stats, "live_stats": live_stats or stats}


def _future_tick(ticks: list[MarketTick], timestamps: list[datetime], target: datetime) -> MarketTick | None:
    index = bisect.bisect_left(timestamps, target)
    return ticks[index] if index < len(ticks) else None


def _entry_indexes(ticks: list[MarketTick], horizon_seconds: int) -> list[int]:
    if not ticks:
        return []
    # Sample one entry every five virtual seconds while reserving a full horizon
    # at both ends of the file for a fair, non-overlapping look-ahead.
    spacing = max(1, round(5 / 0.1))
    start = max(1, min(len(ticks) - 1, round(horizon_seconds / 0.1)))
    return list(range(start, len(ticks) - start, spacing))


def run_backtest(data_dir: Path, symbol: str, product_type: str, direction: str,
                 expiry: int, stake: float, engine: OddsEngine,
                 beats_range_key: str = "up_0_1", beats_start_offset: int = 5,
                 beats_end_offset: int = 10) -> dict:
    ticks = FileMarketDataProvider(data_dir, [symbol]).load()[symbol]
    timestamps = [tick.timestamp for tick in ticks]
    if not ticks:
        return {"summary": {}, "curve": [], "distribution": []}
    horizon = expiry if product_type == "STEPS" else beats_end_offset
    entries = _entry_indexes(ticks, horizon)
    results: list[dict] = []
    for index in entries:
        entry = ticks[index]
        context = calculate_market_stats(ticks[max(0, index - 240):index + 1]).as_dict()
        if product_type == "STEPS":
            options = engine.steps_options(expiry, context, direction)
            target = entry.timestamp + timedelta(seconds=expiry)
            future = _future_tick(ticks, timestamps, target)
            if not future:
                continue
            status, settled_odds = settlement_for_steps(direction, entry.price, future.price,
                                                        [item["boundary"] for item in options],
                                                        [item["odds"] for item in options])
            result = {"timestamp": entry.timestamp, "status": status, "odds": settled_odds,
                      "profit": stake * (settled_odds - 1) if status == "WON" else -stake,
                      "band": next((item["index"] + 1 for item in options if item["odds"] == settled_odds), 0)}
        else:
            cell = next((cell for cell in beats_board(symbol, entry.price, engine, context)
                         if cell.range_key == beats_range_key and cell.start_offset == beats_start_offset
                         and cell.end_offset == beats_end_offset), None)
            if not cell:
                continue
            start = entry.timestamp + timedelta(seconds=beats_start_offset)
            end = entry.timestamp + timedelta(seconds=beats_end_offset)
            start_index = bisect.bisect_left(timestamps, start)
            end_index = bisect.bisect_right(timestamps, end)
            touched = any(beats_price_in_band((ticks[path_index].price - entry.price) / entry.price,
                                               cell.low_pct, cell.high_pct)
                          for path_index in range(start_index, min(end_index, len(ticks))))
            status = "WON" if touched else "LOST"
            result = {"timestamp": entry.timestamp, "status": status, "odds": cell.odds,
                      "profit": stake * (cell.odds - 1) if touched else -stake,
                      "band": cell.range_label}
        results.append(result)
    balance = 0.0
    peak = 0.0
    max_drawdown = 0.0
    curve: list[dict] = []
    for result in results:
        balance += result["profit"]
        peak = max(peak, balance)
        max_drawdown = max(max_drawdown, peak - balance)
        curve.append({"timestamp": result["timestamp"], "balance": round(balance, 2)})
    wins = sum(1 for result in results if result["status"] == "WON")
    losses = len(results) - wins
    gross_profit = sum(max(0, result["profit"]) for result in results)
    gross_loss = abs(sum(min(0, result["profit"]) for result in results))
    distribution: dict[str, dict] = {}
    for result in results:
        key = str(result["band"])
        bucket = distribution.setdefault(key, {"label": key, "count": 0, "wins": 0, "profit": 0.0})
        bucket["count"] += 1
        bucket["wins"] += result["status"] == "WON"
        bucket["profit"] += result["profit"]
    return {
        "parameters": {"symbol": symbol, "product_type": product_type, "direction": direction,
                       "expiry": expiry, "stake": stake, "beats_range_key": beats_range_key,
                       "beats_start_offset": beats_start_offset, "beats_end_offset": beats_end_offset},
        "summary": {"trades": len(results), "wins": wins, "losses": losses,
                    "win_rate_pct": wins / len(results) * 100 if results else 0,
                    "total_profit": round(balance, 2), "roi_pct": round(balance / (len(results) * stake) * 100, 2) if results else 0,
                    "avg_odds": round(sum(result["odds"] for result in results) / len(results), 2) if results else 0,
                    "profit_factor": round(gross_profit / gross_loss, 2) if gross_loss else None,
                    "max_drawdown": round(max_drawdown, 2)},
        "curve": curve[::max(1, len(curve) // 180)],
        "distribution": [{**bucket, "profit": round(bucket["profit"], 2),
                           "win_rate_pct": round(bucket["wins"] / bucket["count"] * 100, 2)}
                          for bucket in distribution.values()],
    }
