from datetime import datetime, timezone

from .config import HOUSE_EDGE
from .odds import OddsEngine
from .products import parse_details


def _implied_probability(odds: float) -> float:
    if odds <= 0:
        return 0.0
    return min(1.0, (1 - HOUSE_EDGE) / odds)


def _steps_band_label(direction: str, index: int, boundaries: list[float]) -> str:
    sign = "+" if direction == "UP" else "−"
    lower = abs(boundaries[index] * 100)
    if index == len(boundaries) - 1:
        return f"{sign}{lower:.2f}% and beyond"
    return f"{sign}{lower:.2f}% to {sign}{abs(boundaries[index + 1] * 100):.2f}%"


def _steps_tiers(details: dict, direction: str) -> list[dict]:
    boundaries = [float(value) for value in details.get("boundaries", [])]
    odds = [float(value) for value in details.get("odds", [])]
    tiers = []
    for index, quoted_odds in enumerate(odds):
        probability = _implied_probability(quoted_odds)
        tiers.append({
            "index": index + 1,
            "label": _steps_band_label(direction, index, boundaries),
            "odds": quoted_odds,
            "fair_odds": round(1 / probability, 2) if probability else None,
            "implied_probability_pct": round(probability * 100, 2),
        })
    return tiers


def analyze_order(order, latest: dict, stats: dict, engine: OddsEngine) -> dict:
    details = parse_details(order.details)
    status = order.status
    is_steps = order.product_type == "STEPS"
    direction = details.get("direction")
    tiers = _steps_tiers(details, direction) if is_steps else []
    if not is_steps:
        locked_odds = float(order.odds)
        probability = _implied_probability(locked_odds)
        tiers = [{
            "index": 1,
            "label": details.get("range_label", "Selected price band"),
            "odds": locked_odds,
            "fair_odds": round(1 / probability, 2) if probability else None,
            "implied_probability_pct": round(probability * 100, 2),
        }]
    selected_tier = None
    if is_steps and status == "WON" and order.odds:
        selected_tier = min(tiers, key=lambda tier: abs(tier["odds"] - order.odds), default=None)
    primary = selected_tier or (tiers[0] if tiers else None)
    target = details.get("window_end") if not is_steps else details.get("expiry_time")
    target_time = datetime.fromisoformat(target) if target else None
    latest_time = datetime.fromisoformat(latest["timestamp"]) if latest and isinstance(latest.get("timestamp"), str) else None
    remaining = max(0, int((target_time - latest_time).total_seconds())) if status == "PENDING" and target_time and latest_time else 0
    max_odds = max((tier["odds"] for tier in tiers), default=0)
    current_price = float(latest["price"]) if latest else None
    current_probability = primary["implied_probability_pct"] if primary else 0
    if not is_steps and current_price and details.get("low_pct") is not None:
        low = current_price * (1 + float(details["low_pct"]))
        high = current_price * (1 + float(details["high_pct"]))
        breakdown = engine.calculate_beats_breakdown(current_price, low, high,
                                                     int(details.get("start_offset", 5)),
                                                     int(details.get("end_offset", 10)), stats)
        current_probability = round(breakdown.probability * 100, 2)
    return {
        "id": order.id,
        "symbol": order.symbol,
        "product_type": order.product_type,
        "status": status,
        "direction": direction,
        "selection": details.get("range_label") if not is_steps else f"{direction} · {details.get('expiry', '—')}s",
        "entry_time": order.entry_time,
        "settlement_time": order.settlement_time,
        "entry_price": order.entry_price,
        "settlement_price": order.settlement_price,
        "stake": order.stake,
        "locked_odds": order.odds if not is_steps or status == "WON" else None,
        "fair_odds": primary["fair_odds"] if primary else None,
        "implied_probability_pct": primary["implied_probability_pct"] if primary else None,
        "current_model_probability_pct": current_probability,
        "max_payout": round(order.stake * max_odds, 2),
        "dealer_liability": round(order.stake * max_odds, 2) if status == "PENDING" else 0,
        "dealer_realized_pnl": round(-(order.profit or 0), 2) if status != "PENDING" else None,
        "book_edge_pct": HOUSE_EDGE * 100,
        "remaining_seconds": remaining,
        "tiers": tiers,
        "actual_result": "WIN" if status == "WON" else "LOSS" if status == "LOST" else "PENDING",
        "user_profit": order.profit if status != "PENDING" else None,
    }


def dealer_snapshot(orders: list, latest_by_symbol: dict, stats_by_symbol: dict, engine: OddsEngine) -> dict:
    analyses = [analyze_order(order, latest_by_symbol.get(order.symbol, {}),
                              stats_by_symbol.get(order.symbol, {}), engine) for order in orders]
    pending = [item for item in analyses if item["status"] == "PENDING"]
    settled = [item for item in analyses if item["status"] != "PENDING"]
    total_stake = sum(item["stake"] for item in analyses)
    dealer_realized_pnl = sum(item["dealer_realized_pnl"] or 0 for item in settled)
    return {
        "as_of": datetime.now(timezone.utc),
        "summary": {
            "orders": len(analyses),
            "pending_orders": len(pending),
            "settled_orders": len(settled),
            "total_stake": round(total_stake, 2),
            "pending_exposure": round(sum(item["dealer_liability"] for item in pending), 2),
            "dealer_realized_pnl": round(dealer_realized_pnl, 2),
            "expected_edge": round(total_stake * HOUSE_EDGE, 2),
            "house_edge_pct": HOUSE_EDGE * 100,
        },
        "orders": analyses,
    }
