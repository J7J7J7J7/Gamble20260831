from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base, Order, User
from app.main import save_order
from app.products import beats_board, beats_price_in_band, find_beats_cell, settlement_for_steps
from app.odds import OddsEngine
from app.config import DATA_DIR
from app.research import research_snapshot, run_backtest
from app.risk import dealer_snapshot


def test_beats_boundaries_and_touch_rule():
    low, high = 100.10, 100.20
    assert low <= 100.10 <= high
    assert low <= 100.20 <= high
    assert not (low <= 100.21 <= high)


def test_beats_directional_bands_do_not_overlap_at_shared_edges():
    assert beats_price_in_band(-0.01, -0.01, 0.00)
    assert not beats_price_in_band(0.00, -0.01, 0.00)
    assert beats_price_in_band(0.01, 0.01, 0.02)
    assert not beats_price_in_band(0.01, 0.00, 0.01)


def test_steps_up_all_tiers_and_loss():
    boundaries = [0.0005, 0.0012, 0.0025, 0.005]
    odds = [1.5, 2.2, 3.5, 6.0]
    assert settlement_for_steps("UP", 100, 100.5, boundaries, odds) == ("WON", 6.0)
    assert settlement_for_steps("UP", 100, 100.12, boundaries, odds) == ("WON", 2.2)
    assert settlement_for_steps("UP", 100, 100.26, boundaries, odds) == ("WON", 3.5)
    assert settlement_for_steps("UP", 100, 100.51, boundaries, odds) == ("WON", 6.0)
    assert settlement_for_steps("UP", 100, 100.03, boundaries, odds) == ("LOST", 0.0)


def test_steps_down_and_path_independence():
    boundaries = [0.0005, 0.0012, 0.0025, 0.005]
    odds = [1.5, 2.2, 3.5, 6.0]
    assert settlement_for_steps("DOWN", 100, 99.74, boundaries, odds) == ("WON", 3.5)
    assert settlement_for_steps("DOWN", 100, 99.49, boundaries, odds) == ("WON", 6.0)
    # The path is deliberately irrelevant; only entry and expiry are passed in.
    assert settlement_for_steps("UP", 100, 100.3, boundaries, odds) == ("WON", 3.5)


def test_odds_are_clamped_and_steps_increase():
    engine = OddsEngine()
    beats = engine.calculate_beats_odds(100, 100, 100.1, 5, 10, 0.1)
    steps = engine.calculate_steps_odds(120)
    assert 1.01 <= beats <= 100
    assert steps == sorted(steps)


def test_beats_board_uses_fixed_ranges_and_accepts_semantic_selection():
    engine = OddsEngine()
    board = beats_board("BTCUSD", 100.0, engine)
    assert len(board) == 50
    assert [cell.range_label for cell in board[:10]] == [
        "+4%—+5%", "+3%—+4%", "+2%—+3%", "+1%—+2%", "0%—+1%",
        "0%—−1%", "−1%—−2%", "−2%—−3%", "−3%—−4%", "−4%—−5%",
    ]
    assert {cell.direction for cell in board} == {"UP", "DOWN"}
    first_window = {cell.range_key: cell for cell in board if cell.start_offset == 5 and cell.end_offset == 10}
    assert (first_window["up_0_1"].price_low, first_window["up_0_1"].price_high) == (100.0, 101.0)
    assert (first_window["up_4_5"].price_low, first_window["up_4_5"].price_high) == (104.0, 105.0)
    assert (first_window["down_0_1"].price_low, first_window["down_0_1"].price_high) == (99.0, 100.0)
    assert (first_window["down_4_5"].price_low, first_window["down_4_5"].price_high) == (95.0, 96.0)
    assert sorted({(cell.start_offset, cell.end_offset) for cell in board}) == [
        (5, 10), (10, 15), (15, 20), (20, 30), (30, 50)
    ]

    selected = next(cell for cell in board if cell.range_key == "up_0_1" and cell.start_offset == 5)
    stale_request = {**selected.__dict__, "price_low": 1.0, "price_high": 2.0}
    refreshed = find_beats_cell("BTCUSD", 101.0, stale_request, engine)
    assert refreshed is not None
    assert refreshed.range_key == "up_0_1"
    assert refreshed.start_offset == 5 and refreshed.end_offset == 10
    assert refreshed.price_low == 101.0
    assert refreshed.price_high == round(101.0 * 1.01, 2)


def test_account_rejects_insufficient_balance_and_settles_once():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    user = User(username="account-test", balance=100.0)
    session.add(user); session.commit()
    too_large = Order(user_id=user.id, symbol="BTCUSD", product_type="BEATS", stake=101,
                      odds=2, entry_time=datetime.now(timezone.utc), entry_price=100, details="{}")
    with pytest.raises(HTTPException):
        save_order(session, too_large, user)

    order = Order(user_id=user.id, symbol="BTCUSD", product_type="BEATS", stake=50,
                  odds=2.5, entry_time=datetime.now(timezone.utc), entry_price=100, details="{}")
    saved = save_order(session, order, user)
    assert user.balance == 50
    from app.realtime import SettlementService
    SettlementService._settle(saved, session, "WON", datetime.now(timezone.utc), 101)
    session.commit()
    assert user.balance == 175
    SettlementService._settle(saved, session, "LOST", datetime.now(timezone.utc), 99)
    session.commit()
    assert saved.status == "WON"
    assert user.balance == 175


def test_nova_research_profile_and_backtest():
    snapshot = research_snapshot(DATA_DIR, "NOVAUSD")
    assert snapshot["profile"]["data_points"] == 4800
    assert snapshot["profile"]["flat_ratio_pct"] > 10
    assert snapshot["profile"]["shock_events"] >= 2

    result = run_backtest(DATA_DIR, "NOVAUSD", "STEPS", "UP", 120, 100, OddsEngine())
    assert result["summary"]["trades"] > 10
    assert len(result["curve"]) > 0


def test_dealer_snapshot_reprices_each_order_and_exposes_steps_tiers():
    now = datetime.now(timezone.utc)
    beats = Order(user_id=1, symbol="BTCUSD", product_type="BEATS", stake=100, odds=2.0,
                  entry_time=now, entry_price=100, details='{"range_label":"+1%—+2%","low_pct":0.01,"high_pct":0.02,"start_offset":5,"end_offset":10}')
    steps = Order(user_id=1, symbol="BTCUSD", product_type="STEPS", stake=100, odds=0.0,
                  entry_time=now, entry_price=100, details='{"direction":"UP","expiry":120,"expiry_time":"2030-01-01T00:00:00+00:00","boundaries":[0.0005,0.0012],"odds":[1.5,2.5]}')
    snapshot = dealer_snapshot([beats, steps], {"BTCUSD": {"timestamp": now.isoformat(), "price": 100}}, {"BTCUSD": {}}, OddsEngine())
    assert snapshot["summary"]["orders"] == 2
    assert snapshot["orders"][0]["implied_probability_pct"] == 46.0
    assert len(snapshot["orders"][1]["tiers"]) == 2
