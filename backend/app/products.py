import json
from datetime import datetime, timedelta, timezone

from .config import BEATS_PRICE_BANDS, BEATS_TIME_WINDOWS, HOUSE_EDGE, SYMBOL_META
from .odds import BeatsCell, OddsEngine


def round_price(value: float, decimals: int = 2) -> float:
    return round(value, decimals)


def beats_board(symbol: str, current_price: float, engine: OddsEngine, stats: dict | None = None) -> list[BeatsCell]:
    meta = SYMBOL_META[symbol]
    cells: list[BeatsCell] = []
    for start_offset, end_offset in BEATS_TIME_WINDOWS:
        for band in BEATS_PRICE_BANDS:
            low = round_price(current_price * (1 + band["low_pct"]), meta["decimals"])
            high = round_price(current_price * (1 + band["high_pct"]), meta["decimals"])
            breakdown = engine.calculate_beats_breakdown(current_price, low, high,
                                                         start_offset, end_offset, stats)
            cells.append(BeatsCell(low, high, start_offset, end_offset, breakdown.offered_odds,
                                   band["key"], band["label"], band["direction"],
                                   band["low_pct"], band["high_pct"], breakdown.probability,
                                   breakdown.fair_odds))
    return cells


def beats_payload(symbol: str, current_price: float, engine: OddsEngine, stats: dict | None = None) -> dict:
    meta = SYMBOL_META[symbol]
    board = beats_board(symbol, current_price, engine, stats)
    return {"symbol": symbol, "current_price": current_price, "step": meta["step"],
            "refresh_time": datetime.now(timezone.utc).isoformat(),
            "time_windows": [{"start_offset": start, "end_offset": end} for start, end in BEATS_TIME_WINDOWS],
            "price_ranges": [{"key": band["key"], "label": band["label"], "direction": band["direction"],
                              "low_pct": band["low_pct"], "high_pct": band["high_pct"]}
                             for band in BEATS_PRICE_BANDS],
            "cells": [cell.__dict__ for cell in board],
            "market_stats": stats or {},
            "odds_model": {
                "house_edge": HOUSE_EDGE,
                "description": "Realized-volatility normal model with endpoint union and Brownian-bridge touch correction",
            }}


def find_beats_cell(symbol: str, current_price: float, request: dict, engine: OddsEngine,
                    stats: dict | None = None) -> BeatsCell | None:
    for cell in beats_board(symbol, current_price, engine, stats):
        if (request.get("range_key") is not None and cell.range_key == request["range_key"] and
                cell.start_offset == request["start_offset"] and cell.end_offset == request["end_offset"]):
            return cell
        if (request.get("range_key") is None and abs(cell.price_low - request["price_low"]) < 0.011 and
                abs(cell.price_high - request["price_high"]) < 0.011 and cell.start_offset == request["start_offset"] and
                cell.end_offset == request["end_offset"]):
            return cell
    return None


def beats_price_in_band(move: float, low_pct: float, high_pct: float) -> bool:
    """Treat adjacent percentage bands as half-open, with the final +5% edge included."""
    if high_pct >= 0.05 - 1e-9:
        return low_pct <= move <= high_pct
    return low_pct <= move < high_pct


def normalize_details(details: dict) -> str:
    return json.dumps(details, separators=(",", ":"))


def parse_details(value: str) -> dict:
    return json.loads(value or "{}")


def settlement_for_steps(direction: str, entry_price: float, expiry_price: float,
                         boundaries: list[float], odds: list[float]) -> tuple[str, float]:
    move = ((expiry_price - entry_price) / entry_price if direction == "UP"
            else (entry_price - expiry_price) / entry_price)
    for index in range(len(boundaries) - 1, -1, -1):
        if move >= boundaries[index]:
            return "WON", odds[index]
    return "LOST", 0.0


def expiry_time(entry_time: datetime, expiry_seconds: int) -> datetime:
    return entry_time + timedelta(seconds=expiry_seconds)
