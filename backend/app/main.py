from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .config import DATA_DIR, DEFAULT_REPLAY_SPEED, HOUSE_EDGE, STEPS_EXPIRIES, SYMBOL_META
from .db import Order, SessionLocal, User, get_db, get_demo_user, init_db
from .odds import OddsEngine
from .products import beats_payload, expiry_time, find_beats_cell, normalize_details
from .realtime import ReplayEngine, SettlementService, SocketHub, order_json
from .research import research_snapshot, run_backtest
from .risk import dealer_snapshot


hub = SocketHub()
odds_engine = OddsEngine()
replay: ReplayEngine | None = None
settlement: SettlementService | None = None


class BeatsOrderRequest(BaseModel):
    symbol: str
    price_low: float
    price_high: float
    start_offset: int
    end_offset: int
    stake: float = Field(gt=0, le=100_000)
    range_key: str | None = None
    odds: float | None = None


class StepsOrderRequest(BaseModel):
    symbol: str
    direction: str
    expiry: int
    stake: float = Field(gt=0, le=100_000)


class ReplayRequest(BaseModel):
    speed: float | None = Field(default=None, ge=0.1, le=100)


class BacktestRequest(BaseModel):
    symbol: str
    product_type: str = "STEPS"
    direction: str = "UP"
    expiry: int = 120
    stake: float = Field(default=100, gt=0, le=100_000)
    beats_range_key: str = "up_0_1"
    beats_start_offset: int = Field(default=5, ge=0)
    beats_end_offset: int = Field(default=10, gt=0)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global replay, settlement
    init_db()
    settlement = SettlementService(hub)
    replay = ReplayEngine(hub, DATA_DIR, settlement.on_tick)
    replay.start_background()
    yield
    if replay and replay.task:
        replay.task.cancel()


app = FastAPI(title="PulseBet Virtual Market", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


def require_symbol(symbol: str) -> str:
    symbol = symbol.upper()
    if symbol not in SYMBOL_META:
        raise HTTPException(404, "Unknown symbol")
    return symbol


def require_latest(symbol: str):
    symbol = require_symbol(symbol)
    latest = replay.latest.get(symbol) if replay else None
    if not latest:
        raise HTTPException(503, "Market data is warming up")
    return symbol, latest


@app.get("/api/market/symbols")
def market_symbols():
    return [{"symbol": symbol, **meta} for symbol, meta in SYMBOL_META.items()]


@app.get("/api/market/latest/{symbol}")
def latest_market(symbol: str):
    _, latest = require_latest(symbol)
    return {"symbol": latest.symbol, "timestamp": latest.timestamp, "price": latest.price}


@app.get("/api/market/stats/{symbol}")
def market_stats(symbol: str):
    symbol, _ = require_latest(symbol)
    return {"symbol": symbol, **replay.stats(symbol).as_dict()}


@app.get("/api/account")
def account(db: Session = Depends(get_db)):
    user = get_demo_user(db)
    return {"username": user.username, "balance": user.balance, "available_balance": user.balance, "frozen_balance": 0}


@app.get("/api/beats/{symbol}")
def beats(symbol: str):
    symbol, latest = require_latest(symbol)
    return beats_payload(symbol, latest.price, odds_engine, replay.stats(symbol).as_dict())


@app.get("/api/steps/{symbol}")
def steps(symbol: str):
    symbol, latest = require_latest(symbol)
    stats = replay.stats(symbol).as_dict()
    return {"symbol": symbol, "current_price": latest.price, "refresh_time": datetime.now(timezone.utc),
            "expiries": STEPS_EXPIRIES,
            "options": {str(expiry): {"UP": odds_engine.steps_options(expiry, stats, "UP"),
                                       "DOWN": odds_engine.steps_options(expiry, stats, "DOWN")}
                        for expiry in STEPS_EXPIRIES},
            "market_stats": stats,
            "odds_model": {
                "house_edge": HOUSE_EDGE,
                "description": "Directional threshold bands priced from live realized volatility, drift and horizon",
            }}


@app.get("/api/odds/{symbol}")
def odds(symbol: str):
    symbol, latest = require_latest(symbol)
    stats = replay.stats(symbol).as_dict()
    return {
        "symbol": symbol,
        "price": latest.price,
        "timestamp": latest.timestamp,
        "market_stats": stats,
        "beats": beats_payload(symbol, latest.price, odds_engine, stats),
        "steps": {str(expiry): {"UP": odds_engine.steps_options(expiry, stats, "UP"),
                                 "DOWN": odds_engine.steps_options(expiry, stats, "DOWN")}
                   for expiry in STEPS_EXPIRIES},
    }


@app.get("/api/research/{symbol}")
def research(symbol: str):
    symbol = require_symbol(symbol)
    return research_snapshot(DATA_DIR, symbol, replay.stats(symbol).as_dict() if replay else None)


@app.post("/api/research/backtest")
def backtest(request: BacktestRequest):
    symbol = require_symbol(request.symbol)
    if request.product_type not in {"STEPS", "BEATS"}:
        raise HTTPException(400, "Invalid backtest product")
    if request.direction not in {"UP", "DOWN"}:
        raise HTTPException(400, "Invalid backtest direction")
    if request.expiry not in STEPS_EXPIRIES:
        raise HTTPException(400, "Invalid backtest expiry")
    if request.beats_end_offset <= request.beats_start_offset:
        raise HTTPException(400, "Invalid Beats window")
    return run_backtest(DATA_DIR, symbol, request.product_type, request.direction, request.expiry,
                        request.stake, odds_engine, request.beats_range_key,
                        request.beats_start_offset, request.beats_end_offset)


@app.get("/api/risk/orders")
def order_risk(db: Session = Depends(get_db)):
    user = get_demo_user(db)
    orders = db.query(Order).filter_by(user_id=user.id).order_by(Order.created_at.desc()).all()
    latest = {symbol: {"timestamp": tick.timestamp.isoformat(), "price": tick.price}
              for symbol, tick in replay.latest.items()}
    stats = {symbol: replay.stats(symbol).as_dict() for symbol in SYMBOL_META}
    return dealer_snapshot(orders, latest, stats, odds_engine)


def save_order(db: Session, order: Order, user: User) -> Order:
    if user.balance < order.stake:
        raise HTTPException(400, "Insufficient virtual balance")
    user.balance -= order.stake
    db.add(order)
    db.commit()
    db.refresh(order)
    return order


@app.post("/api/beats/order")
async def create_beats_order(request: BeatsOrderRequest, db: Session = Depends(get_db)):
    symbol, latest = require_latest(request.symbol)
    cell = find_beats_cell(symbol, latest.price, request.model_dump(), odds_engine, replay.stats(symbol).as_dict())
    if not cell:
        raise HTTPException(400, "Selected Beats cell is no longer available; refresh the board")
    entry_time = latest.timestamp
    details = {
        "price_low": cell.price_low, "price_high": cell.price_high,
        "range_key": cell.range_key, "range_label": cell.range_label, "direction": cell.direction,
        "low_pct": cell.low_pct, "high_pct": cell.high_pct,
        "start_offset": cell.start_offset, "end_offset": cell.end_offset,
        "window_start": (entry_time + timedelta(seconds=cell.start_offset)).isoformat(),
        "window_end": (entry_time + timedelta(seconds=cell.end_offset)).isoformat(),
    }
    user = get_demo_user(db)
    order = Order(user_id=user.id, symbol=symbol, product_type="BEATS", stake=request.stake,
                  odds=cell.odds, entry_time=entry_time, entry_price=latest.price,
                  details=normalize_details(details))
    order = save_order(db, order, user)
    result = order_json(order)
    await hub.broadcast("orders", {"type": "order_created", "order": result})
    await hub.broadcast("account", {"type": "account_update", "balance": user.balance,
                                      "available_balance": user.balance, "frozen_balance": 0})
    return result


@app.post("/api/steps/order")
async def create_steps_order(request: StepsOrderRequest, db: Session = Depends(get_db)):
    symbol, latest = require_latest(request.symbol)
    if request.direction not in {"UP", "DOWN"} or request.expiry not in STEPS_EXPIRIES:
        raise HTTPException(400, "Invalid Steps selection")
    stats = replay.stats(symbol).as_dict()
    options = odds_engine.steps_options(request.expiry, stats, request.direction)
    entry_time = latest.timestamp
    details = {
        "direction": request.direction, "expiry": request.expiry,
        "expiry_time": expiry_time(entry_time, request.expiry).isoformat(),
        "boundaries": [item["boundary"] for item in options],
        "odds": [item["odds"] for item in options],
        "boundary_pct": [item["boundary_pct"] for item in options],
    }
    user = get_demo_user(db)
    order = Order(user_id=user.id, symbol=symbol, product_type="STEPS", stake=request.stake,
                  odds=0.0, entry_time=entry_time, entry_price=latest.price,
                  details=normalize_details(details))
    order = save_order(db, order, user)
    result = order_json(order)
    await hub.broadcast("orders", {"type": "order_created", "order": result})
    await hub.broadcast("account", {"type": "account_update", "balance": user.balance,
                                      "available_balance": user.balance, "frozen_balance": 0})
    return result


@app.get("/api/orders")
def orders(db: Session = Depends(get_db)):
    user = get_demo_user(db)
    return [order_json(order) for order in db.query(Order).filter_by(user_id=user.id).order_by(Order.created_at.desc()).all()]


@app.get("/api/orders/{order_id}")
def order_detail(order_id: int, db: Session = Depends(get_db)):
    order = db.query(Order).filter_by(id=order_id).first()
    if not order:
        raise HTTPException(404, "Order not found")
    return order_json(order)


@app.post("/api/replay/start")
async def replay_start(request: ReplayRequest | None = None):
    await replay.start(request.speed if request else None)
    return {"playing": True, "speed": replay.speed}


@app.post("/api/replay/pause")
async def replay_pause():
    await replay.pause()
    return {"playing": False, "speed": replay.speed}


@app.post("/api/replay/restart")
async def replay_restart():
    await replay.restart()
    return {"playing": True, "speed": replay.speed}


async def websocket_channel(channel: str, websocket: WebSocket):
    await hub.connect(channel, websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        hub.disconnect(channel, websocket)
    except Exception:
        hub.disconnect(channel, websocket)


@app.websocket("/ws/market")
async def market_socket(websocket: WebSocket):
    await hub.connect("market", websocket)
    for tick in (replay.latest.values() if replay else []):
        await websocket.send_json({"type": "market_tick", "symbol": tick.symbol,
                                   "timestamp": tick.timestamp.isoformat(), "price": tick.price})
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        hub.disconnect("market", websocket)


@app.websocket("/ws/orders")
async def orders_socket(websocket: WebSocket):
    await websocket_channel("orders", websocket)


@app.websocket("/ws/account")
async def account_socket(websocket: WebSocket):
    await websocket_channel("account", websocket)
