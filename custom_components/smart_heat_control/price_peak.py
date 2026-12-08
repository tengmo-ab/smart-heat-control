"""Price Peak blocks — when lowering the heat actually saves money (0.10.0).

v1 lowered the heat during the 12 most expensive quarters of each half-day.
Those quarters always sit next to other expensive ones, and the heat pump
buys the missing heat back as soon as the reduction ends — so the saving was
the price during the reduction minus the price right after it, which is close
to nothing (6 weeks Oct–Dec 2026 on a RX95: 182 öre during the reduction, 166
in the two hours after; 147 / 150; 189 / 186). It also came in 20-minute
pieces, and on cold days it did nothing at all because the compressor was at
maximum speed anyway.

A block is a stretch of 1–3 h whose mean price is at least ``min_spread`` öre
above the mean of the ``CATCHUP_QUARTERS`` right after it — the time when
the heat comes back — and where the saving survives the efficiency penalty of
catching up at a higher compressor speed. Every quarter in it must cost more
than that catch-up price (cutting a cheaper quarter loses money). Among all
such stretches the ones saving the most (spread × length) are taken first;
two blocks keep ``CATCHUP_QUARTERS`` of normal heating between them, so the
house gets its heat back before the next cut.

Pure functions only: the coordinator passes today's and tomorrow's quarter
prices (öre/kWh, spot) and gets the blocks back as quarter indices counted
from midnight today (96 and up = tomorrow).
"""
from __future__ import annotations

from dataclasses import dataclass

from .const import (
    PRICE_PEAK_CATCHUP_QUARTERS as CATCHUP_QUARTERS,
    PRICE_PEAK_COP_PENALTY,
    PRICE_PEAK_MAX_BLOCK_QUARTERS as MAX_BLOCK_QUARTERS,
    PRICE_PEAK_MIN_BLOCK_QUARTERS as MIN_BLOCK_QUARTERS,
)


@dataclass(frozen=True)
class PeakBlock:
    """Quarters ``start``..``end`` inclusive (index from midnight today)."""

    start: int
    end: int
    avg_price: float        # mean spot price over the block, öre/kWh
    catchup_price: float    # mean spot price over the catch-up after it

    def contains(self, q: int) -> bool:
        return self.start <= q <= self.end

    @property
    def spread(self) -> float:
        return self.avg_price - self.catchup_price


def worth_cutting(avg: float, catchup: float, min_spread: float, adder: float) -> bool:
    """Lower the heat at ``avg`` and buy it back at ``catchup``?

    The spread must reach ``min_spread`` and beat the extra electricity of
    catching up at a higher compressor speed (``PRICE_PEAK_COP_PENALTY`` of
    the shifted energy at the catch-up *total* price, spot + adder).
    """
    spread = avg - catchup
    return spread >= min_spread and spread > PRICE_PEAK_COP_PENALTY * (catchup + adder)


def find_blocks(
    today: tuple[float, ...] | list[float],
    tomorrow: tuple[float, ...] | list[float] = (),
    *,
    min_spread: float,
    adder: float = 0.0,
) -> list[PeakBlock]:
    """All peak blocks in the known prices, in time order.

    A stretch needs its whole catch-up period inside the known prices; at the
    end of today without tomorrow's prices there is nothing to compare with.
    """
    prices = [float(p) for p in today]
    if len(prices) != 96:
        return []
    if len(tomorrow) == 96:
        prices += [float(p) for p in tomorrow]
    n = len(prices)
    prefix = [0.0]
    for p in prices:
        prefix.append(prefix[-1] + p)

    candidates: list[tuple[float, int, int, float, float]] = []
    for s in range(n):
        low = prices[s]
        for length in range(1, MAX_BLOCK_QUARTERS + 1):
            e = s + length - 1
            if e + CATCHUP_QUARTERS >= n:
                break
            low = min(low, prices[e])
            if length < MIN_BLOCK_QUARTERS:
                continue
            avg = (prefix[e + 1] - prefix[s]) / length
            catchup = (prefix[e + 1 + CATCHUP_QUARTERS] - prefix[e + 1]) / CATCHUP_QUARTERS
            if low <= catchup or not worth_cutting(avg, catchup, min_spread, adder):
                continue
            candidates.append(((avg - catchup) * length, s, e, avg, catchup))

    chosen: list[tuple[int, int, float, float]] = []
    # Most valuable first; ties → earlier, then shorter (deterministic).
    for _, s, e, avg, catchup in sorted(candidates, key=lambda c: (-c[0], c[1], c[2])):
        if all(s > ce + CATCHUP_QUARTERS or e + CATCHUP_QUARTERS < cs for cs, ce, _, _ in chosen):
            chosen.append((s, e, avg, catchup))
    return [PeakBlock(s, e, avg, cu) for s, e, avg, cu in sorted(chosen)]


def block_at(blocks: list[PeakBlock], q: int) -> PeakBlock | None:
    for b in blocks:
        if b.contains(q):
            return b
    return None
