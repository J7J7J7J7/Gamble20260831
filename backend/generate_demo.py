import csv
import math
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path


OUT = Path(__file__).parent / "data"
OUT.mkdir(exist_ok=True)


def generate(symbol: str, start_price: float, seed: int) -> None:
    rng = random.Random(seed)
    timestamp = datetime(2026, 8, 31, 10, 0, 0, tzinfo=timezone.utc)
    price = start_price
    path = OUT / f"{symbol.lower()}.csv"
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["timestamp", "symbol", "price"])
        for index in range(4500):
            # 80ms ticks, mean reverting drift plus clustered volatility: six minutes per file.
            seconds = index * 0.08
            drift = math.sin(seconds / 21) * 0.00008
            shock = rng.gauss(0, 0.00022 if index % 700 < 560 else 0.00065)
            price *= math.exp(drift + shock)
            writer.writerow([(timestamp + timedelta(milliseconds=index * 80)).isoformat(), symbol, f"{price:.2f}"])


def generate_regime_demo(symbol: str, start_price: float, seed: int) -> None:
    """Generate a regime-switching feed with flat, calm, rally and sell-off phases."""
    rng = random.Random(seed)
    timestamp = datetime(2026, 8, 31, 10, 0, 0, tzinfo=timezone.utc)
    price = start_price
    path = OUT / f"{symbol.lower()}.csv"
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["timestamp", "symbol", "price"])
        for index in range(4800):
            if 0 <= index < 420 or 1050 <= index < 1350 or 2320 <= index < 2550:
                # True static regimes: consecutive records intentionally have the same price.
                change = 0.0
            elif 420 <= index < 470 or 1350 <= index < 1400 or 2050 <= index < 2100 or 2550 <= index < 2600:
                # Four fast shocks: two rallies and two sell-offs, each lasting five seconds.
                change = 0.00135 if index in range(420, 470) or index in range(2050, 2100) else -0.00135
            else:
                # Calm noise between regimes, with occasional sub-tick movement after rounding.
                change = rng.gauss(0, 0.000045) + math.sin(index / 90) * 0.000006
            price *= math.exp(change)
            writer.writerow([(timestamp + timedelta(milliseconds=index * 100)).isoformat(), symbol, f"{price:.2f}"])


if __name__ == "__main__":
    generate("BTCUSD", 102_480.00, 11)
    generate("ETHUSD", 3_420.00, 29)
    generate_regime_demo("NOVAUSD", 1_250.00, 73)
