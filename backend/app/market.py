import asyncio
import csv
import heapq
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncIterator, Iterable


@dataclass(frozen=True)
class MarketTick:
    symbol: str
    timestamp: datetime
    price: float


@dataclass(frozen=True)
class MarketStats:
    sample_size: int
    window_seconds: float
    realized_volatility: float
    drift_per_second: float
    flat_ratio: float
    shock_count: int
    last_return: float

    def as_dict(self) -> dict:
        return {
            "sample_size": self.sample_size,
            "window_seconds": round(self.window_seconds, 3),
            "realized_volatility": self.realized_volatility,
            "realized_volatility_pct": self.realized_volatility * 100,
            "drift_per_second": self.drift_per_second,
            "drift_pct_per_second": self.drift_per_second * 100,
            "flat_ratio": self.flat_ratio,
            "flat_ratio_pct": self.flat_ratio * 100,
            "shock_count": self.shock_count,
            "last_return": self.last_return,
            "last_return_pct": self.last_return * 100,
        }


def calculate_market_stats(ticks: list[MarketTick]) -> MarketStats:
    if len(ticks) < 2:
        return MarketStats(len(ticks), 0.0, 0.0001, 0.0, 1.0, 0, 0.0)
    returns: list[tuple[float, float]] = []
    for previous, current in zip(ticks, ticks[1:]):
        seconds = max(0.001, (current.timestamp - previous.timestamp).total_seconds())
        returns.append((current.price / previous.price - 1, seconds))
    duration = max(0.001, sum(seconds for _, seconds in returns))
    drift = sum(value for value, _ in returns) / duration
    variance_rate = sum((value - drift * seconds) ** 2 for value, seconds in returns) / duration
    volatility = max(0.000001, math.sqrt(variance_rate))
    flat_ratio = sum(1 for value, _ in returns if abs(value) < 1e-12) / len(returns)
    shock_threshold = max(0.0005, volatility * 3)
    shock_count = sum(1 for value, _ in returns if abs(value) >= shock_threshold)
    return MarketStats(len(ticks), duration, volatility, drift, flat_ratio, shock_count, returns[-1][0])


def parse_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class MarketDataProvider:
    async def stream(self) -> AsyncIterator[MarketTick]:
        raise NotImplementedError


class FileMarketDataProvider(MarketDataProvider):
    def __init__(self, data_dir: Path, symbols: Iterable[str]) -> None:
        self.data_dir = data_dir
        self.symbols = list(symbols)

    def load(self) -> dict[str, list[MarketTick]]:
        result: dict[str, list[MarketTick]] = {}
        for symbol in self.symbols:
            path = self.data_dir / f"{symbol.lower()}.csv"
            ticks: list[MarketTick] = []
            with path.open(newline="") as handle:
                for row in csv.DictReader(handle):
                    ticks.append(MarketTick(symbol, parse_timestamp(row["timestamp"]), float(row["price"])))
            result[symbol] = sorted(ticks, key=lambda tick: tick.timestamp)
        return result

    async def stream(self) -> AsyncIterator[MarketTick]:
        streams = self.load()
        heap: list[tuple[datetime, str, int]] = []
        for symbol, ticks in streams.items():
            if ticks:
                heapq.heappush(heap, (ticks[0].timestamp, symbol, 0))
        while heap:
            _, symbol, index = heapq.heappop(heap)
            tick = streams[symbol][index]
            yield tick
            next_index = index + 1
            if next_index < len(streams[symbol]):
                next_tick = streams[symbol][next_index]
                heapq.heappush(heap, (next_tick.timestamp, symbol, next_index))
            await asyncio.sleep(0)
