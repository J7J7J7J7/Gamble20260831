import asyncio
import json
from collections import defaultdict
from datetime import datetime

from fastapi import WebSocket

from .config import DEFAULT_REPLAY_SPEED, SYMBOL_META
from .db import Order, SessionLocal, User
from .market import FileMarketDataProvider, MarketStats, MarketTick, calculate_market_stats
from .products import beats_price_in_band, parse_details, settlement_for_steps


class SocketHub:
    def __init__(self) -> None:
        self.clients: dict[str, set[WebSocket]] = defaultdict(set)

    async def connect(self, channel: str, websocket: WebSocket) -> None:
        await websocket.accept()
        self.clients[channel].add(websocket)

    def disconnect(self, channel: str, websocket: WebSocket) -> None:
        self.clients[channel].discard(websocket)

    async def broadcast(self, channel: str, payload: dict) -> None:
        dead: list[WebSocket] = []
        message = json.dumps(payload, default=str)
        for websocket in tuple(self.clients[channel]):
            try:
                await websocket.send_text(message)
            except Exception:
                dead.append(websocket)
        for websocket in dead:
            self.disconnect(channel, websocket)


class ReplayEngine:
    def __init__(self, hub: SocketHub, data_dir, on_tick) -> None:
        self.hub = hub
        self.provider = FileMarketDataProvider(data_dir, SYMBOL_META.keys())
        self.on_tick = on_tick
        self.latest: dict[str, MarketTick] = {}
        self.history: dict[str, list[MarketTick]] = defaultdict(list)
        self.speed = DEFAULT_REPLAY_SPEED
        self.playing = True
        self.task: asyncio.Task | None = None
        self._generation = 0
        self._control = asyncio.Event(); self._control.set()

    def start_background(self) -> None:
        if not self.task or self.task.done():
            self.task = asyncio.create_task(self._run())

    async def start(self, speed: float | None = None) -> None:
        if speed is not None: self.speed = max(0.1, min(100.0, speed))
        self.playing = True; self._control.set(); self.start_background()
        await self.hub.broadcast("market", {"type": "replay_state", "playing": True, "speed": self.speed})

    async def pause(self) -> None:
        self.playing = False; self._control.clear()
        await self.hub.broadcast("market", {"type": "replay_state", "playing": False, "speed": self.speed})

    async def restart(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
        self.task = None
        self._generation += 1; self.latest.clear(); self.history.clear(); self.playing = True; self._control.set(); self.start_background()
        await self.hub.broadcast("market", {"type": "replay_state", "playing": True, "speed": self.speed, "restarted": True})

    async def _run(self) -> None:
        generation = self._generation; previous: datetime | None = None
        async for tick in self.provider.stream():
            if generation != self._generation: return
            await self._control.wait()
            if previous is not None:
                await asyncio.sleep(max(0.006, min(1.0, (tick.timestamp - previous).total_seconds() / self.speed)))
            previous = tick.timestamp; self.latest[tick.symbol] = tick
            self.history[tick.symbol].append(tick)
            self.history[tick.symbol] = self.history[tick.symbol][-240:]
            await self.on_tick(tick)
            await self.hub.broadcast("market", {"type": "market_tick", "symbol": tick.symbol,
                                                  "timestamp": tick.timestamp.isoformat(), "price": tick.price})
        self.playing = False
        await self.hub.broadcast("market", {"type": "replay_state", "playing": False, "speed": self.speed, "finished": True})

    def stats(self, symbol: str) -> MarketStats:
        return calculate_market_stats(self.history.get(symbol, []))


class SettlementService:
    def __init__(self, hub: SocketHub) -> None:
        self.hub = hub

    async def on_tick(self, tick: MarketTick) -> None:
        with SessionLocal() as session:
            pending = session.query(Order).filter(Order.status == "PENDING", Order.symbol == tick.symbol).all()
            changed = []
            for order in pending:
                details = parse_details(order.details)
                if order.product_type == "BEATS":
                    start = datetime.fromisoformat(details["window_start"]); end = datetime.fromisoformat(details["window_end"])
                    move = (tick.price - order.entry_price) / order.entry_price
                    low_pct = details.get("low_pct", (details["price_low"] - order.entry_price) / order.entry_price)
                    high_pct = details.get("high_pct", (details["price_high"] - order.entry_price) / order.entry_price)
                    in_band = beats_price_in_band(move, low_pct, high_pct)
                    if start <= tick.timestamp <= end and in_band:
                        self._settle(order, session, "WON", tick.timestamp, tick.price); changed.append(order)
                    elif tick.timestamp > end:
                        self._settle(order, session, "LOST", tick.timestamp, tick.price); changed.append(order)
                elif order.product_type == "STEPS":
                    expiry = datetime.fromisoformat(details["expiry_time"])
                    if tick.timestamp >= expiry:
                        status, settled_odds = settlement_for_steps(details["direction"], order.entry_price, tick.price,
                                                                      details["boundaries"], details["odds"])
                        self._settle(order, session, status, tick.timestamp, tick.price,
                                     forced_payout=order.stake * settled_odds if status == "WON" else 0.0)
                        order.odds = settled_odds if status == "WON" else 0.0
                        changed.append(order)
            if changed:
                session.commit()
                for order in changed: await self.hub.broadcast("orders", {"type": "order_update", "order": order_json(order)})
                user = session.query(User).filter_by(id=changed[0].user_id).first()
                if user: await self.hub.broadcast("account", {"type": "account_update", "balance": user.balance,
                                                                  "available_balance": user.balance, "frozen_balance": 0})

    @staticmethod
    def _settle(order: Order, session, status: str, timestamp: datetime, price: float, forced_payout: float | None = None) -> None:
        if order.status != "PENDING": return
        order.status = status; order.settlement_time = timestamp; order.settlement_price = price
        order.payout = forced_payout if forced_payout is not None else (order.stake * order.odds if status == "WON" else 0.0)
        order.profit = order.payout - order.stake
        user = session.query(User).filter_by(id=order.user_id).first()
        if user: user.balance += order.payout


def order_json(order: Order) -> dict:
    return {"id": order.id, "symbol": order.symbol, "product_type": order.product_type, "stake": order.stake,
            "odds": order.odds, "entry_time": order.entry_time, "entry_price": order.entry_price, "status": order.status,
            "settlement_time": order.settlement_time, "settlement_price": order.settlement_price, "payout": order.payout,
            "profit": order.profit, "details": parse_details(order.details), "created_at": order.created_at}
