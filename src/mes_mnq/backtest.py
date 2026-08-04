"""Deterministic, strategy-neutral backtesting for derived MES/MNQ bars.

Signals are created after a bar closes and can first fill on a later bar. Market
and stop fills include adverse slippage; limit fills never violate their limit.
When a stop and target are both reachable in one OHLC bar, the stop wins. This is
deliberately conservative because the bar does not reveal the intrabar path.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from enum import Enum, IntEnum
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence

from .contracts import FuturesContract, get_contract


Number = Decimal | str | float | int


def _decimal(value: Number, name: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except Exception as exc:
        raise ValueError(f"{name} must be numeric") from exc
    if not result.is_finite():
        raise ValueError(f"{name} must be finite")
    return result


def _aware_datetime(value: Any, name: str) -> datetime:
    text = str(value).replace("Z", "+00:00")
    try:
        result = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{name} must be an ISO-8601 datetime") from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError(f"{name} must include a UTC offset")
    return result


def _expiration(value: Any) -> date:
    text = str(value)
    try:
        return datetime.strptime(text, "%Y%m%d").date() if len(text) == 8 else date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError("expiration must be YYYYMMDD or YYYY-MM-DD") from exc


@dataclass(frozen=True)
class Bar:
    symbol: str
    local_symbol: str
    con_id: int
    expiration: date
    session_date: date
    time_epoch: int
    time_utc: datetime
    time_et: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    weighted_average_price: Decimal
    trade_count: int

    @classmethod
    def from_mapping(cls, row: Mapping[str, Any]) -> "Bar":
        required = {
            "symbol",
            "local_symbol",
            "con_id",
            "expiration",
            "session_date",
            "time_epoch",
            "time_utc",
            "time_et",
            "open",
            "high",
            "low",
            "close",
            "volume",
            "weighted_average_price",
            "trade_count",
        }
        missing = sorted(required.difference(row))
        if missing:
            raise ValueError(f"bar is missing required fields: {', '.join(missing)}")

        try:
            session_date = date.fromisoformat(str(row["session_date"]))
            epoch = int(row["time_epoch"])
            con_id = int(row["con_id"])
            trade_count = int(row["trade_count"])
        except (TypeError, ValueError) as exc:
            raise ValueError("bar contains an invalid date or integer field") from exc

        time_utc = _aware_datetime(row["time_utc"], "time_utc")
        time_et = _aware_datetime(row["time_et"], "time_et")
        prices = {
            name: _decimal(row[name], name)
            for name in ("open", "high", "low", "close", "weighted_average_price")
        }
        volume = _decimal(row["volume"], "volume")

        if int(time_utc.timestamp()) != epoch or int(time_et.timestamp()) != epoch:
            raise ValueError("time_epoch, time_utc, and time_et do not identify the same instant")
        if time_utc.utcoffset() != timedelta(0):
            raise ValueError("time_utc must use a zero UTC offset")
        if time_et.date() != session_date:
            raise ValueError("session_date must match the date portion of time_et")
        if prices["high"] < max(prices["open"], prices["low"], prices["close"]):
            raise ValueError("bar high is below another OHLC value")
        if prices["low"] > min(prices["open"], prices["high"], prices["close"]):
            raise ValueError("bar low is above another OHLC value")
        if volume < 0 or trade_count < 0:
            raise ValueError("volume and trade_count cannot be negative")

        symbol = str(row["symbol"]).strip().upper()
        local_symbol = str(row["local_symbol"]).strip().upper()
        if not symbol or not local_symbol or con_id <= 0:
            raise ValueError("symbol, local_symbol, and con_id must identify a contract")

        return cls(
            symbol=symbol,
            local_symbol=local_symbol,
            con_id=con_id,
            expiration=_expiration(row["expiration"]),
            session_date=session_date,
            time_epoch=epoch,
            time_utc=time_utc.astimezone(timezone.utc),
            time_et=time_et,
            open=prices["open"],
            high=prices["high"],
            low=prices["low"],
            close=prices["close"],
            volume=volume,
            weighted_average_price=prices["weighted_average_price"],
            trade_count=trade_count,
        )


def validate_bars(
    bars: Sequence[Bar],
    *,
    expected_bars_per_session: int | None = 78,
    expected_bar_minutes: int = 5,
    session_start: time = time(9, 30),
) -> None:
    """Validate the collector-to-backtest data boundary before simulation."""

    if not bars:
        raise ValueError("at least one bar is required")
    if expected_bars_per_session is not None and expected_bars_per_session <= 0:
        raise ValueError("expected_bars_per_session must be positive or None")
    if expected_bar_minutes <= 0:
        raise ValueError("expected_bar_minutes must be positive")

    symbols = {bar.symbol for bar in bars}
    if len(symbols) != 1:
        raise ValueError("one backtest can contain only one root symbol")
    contract = get_contract(next(iter(symbols)))
    for bar in bars:
        for name in ("open", "high", "low", "close"):
            if getattr(bar, name) % contract.tick_size != 0:
                raise ValueError(f"bar {name} is not aligned to the {contract.tick_size} tick")

    for previous, current in zip(bars, bars[1:]):
        if current.time_epoch <= previous.time_epoch:
            raise ValueError("bar timestamps must be strictly increasing and unique")
        if current.session_date < previous.session_date:
            raise ValueError("session dates must be increasing")

    sessions: dict[date, list[Bar]] = defaultdict(list)
    for bar in bars:
        sessions[bar.session_date].append(bar)

    interval = timedelta(minutes=expected_bar_minutes)
    for session_date, session_bars in sessions.items():
        if expected_bars_per_session is not None and len(session_bars) != expected_bars_per_session:
            raise ValueError(
                f"session {session_date} has {len(session_bars)} bars; "
                f"expected {expected_bars_per_session}"
            )
        if len({bar.local_symbol for bar in session_bars}) != 1:
            raise ValueError(f"session {session_date} crosses local futures contracts")
        if session_bars[0].time_et.time().replace(tzinfo=None) != session_start:
            raise ValueError(f"session {session_date} does not start at {session_start}")
        for previous, current in zip(session_bars, session_bars[1:]):
            if current.time_utc - previous.time_utc != interval:
                raise ValueError(f"session {session_date} is not a contiguous bar series")


def load_derived_bars(
    path: Path | str,
    *,
    expected_bars_per_session: int | None = 78,
    expected_bar_minutes: int = 5,
) -> tuple[Bar, ...]:
    source = Path(path)
    with source.open("r", encoding="utf-8", newline="") as stream:
        rows = tuple(Bar.from_mapping(row) for row in csv.DictReader(stream))
    validate_bars(
        rows,
        expected_bars_per_session=expected_bars_per_session,
        expected_bar_minutes=expected_bar_minutes,
    )
    return rows


class Side(IntEnum):
    SHORT = -1
    LONG = 1


class OrderType(str, Enum):
    MARKET = "market"
    STOP = "stop"
    LIMIT = "limit"


@dataclass(frozen=True)
class EntryOrder:
    side: Side
    contracts: int = 1
    order_type: OrderType = OrderType.MARKET
    trigger_price: Number | None = None
    stop_loss: Number | None = None
    take_profit: Number | None = None
    stop_distance: Number | None = None
    take_profit_distance: Number | None = None
    expires_after_bars: int = 1
    tag: str = ""

    def __post_init__(self) -> None:
        try:
            side = Side(self.side)
            order_type = OrderType(self.order_type)
        except ValueError as exc:
            raise ValueError("side or order_type is invalid") from exc
        if self.contracts <= 0:
            raise ValueError("contracts must be positive")
        if self.expires_after_bars <= 0:
            raise ValueError("expires_after_bars must be positive")
        trigger = None if self.trigger_price is None else _decimal(self.trigger_price, "trigger_price")
        stop = None if self.stop_loss is None else _decimal(self.stop_loss, "stop_loss")
        target = None if self.take_profit is None else _decimal(self.take_profit, "take_profit")
        stop_distance = (
            None if self.stop_distance is None else _decimal(self.stop_distance, "stop_distance")
        )
        target_distance = (
            None
            if self.take_profit_distance is None
            else _decimal(self.take_profit_distance, "take_profit_distance")
        )
        if stop is not None and stop_distance is not None:
            raise ValueError("specify stop_loss or stop_distance, not both")
        if target is not None and target_distance is not None:
            raise ValueError("specify take_profit or take_profit_distance, not both")
        if stop_distance is not None and stop_distance <= 0:
            raise ValueError("stop_distance must be positive")
        if target_distance is not None and target_distance <= 0:
            raise ValueError("take_profit_distance must be positive")
        if order_type is OrderType.MARKET and trigger is not None:
            raise ValueError("market entries cannot specify trigger_price")
        if order_type is not OrderType.MARKET and trigger is None:
            raise ValueError("stop and limit entries require trigger_price")
        object.__setattr__(self, "side", side)
        object.__setattr__(self, "order_type", order_type)
        object.__setattr__(self, "trigger_price", trigger)
        object.__setattr__(self, "stop_loss", stop)
        object.__setattr__(self, "take_profit", target)
        object.__setattr__(self, "stop_distance", stop_distance)
        object.__setattr__(self, "take_profit_distance", target_distance)


@dataclass(frozen=True)
class ExitOrder:
    reason: str = "strategy_exit"


@dataclass(frozen=True)
class CancelPendingEntry:
    reason: str = "strategy_cancel"


Signal = EntryOrder | ExitOrder | CancelPendingEntry


@dataclass(frozen=True)
class PositionView:
    side: Side
    contracts: int
    entry_time: datetime
    entry_price: Decimal
    local_symbol: str
    stop_loss: Decimal | None
    take_profit: Decimal | None
    tag: str


@dataclass(frozen=True)
class PendingEntryView:
    side: Side
    contracts: int
    order_type: OrderType
    trigger_price: Decimal | None
    remaining_bars: int
    tag: str


@dataclass(frozen=True)
class Trade:
    symbol: str
    local_symbol: str
    side: Side
    contracts: int
    entry_time: datetime
    exit_time: datetime
    entry_price: Decimal
    exit_price: Decimal
    gross_pnl: Decimal
    commission: Decimal
    net_pnl: Decimal
    bars_held: int
    exit_reason: str
    tag: str


@dataclass(frozen=True)
class EquityPoint:
    time: datetime
    equity: Decimal


@dataclass(frozen=True)
class StrategyContext:
    bars: "BarHistory"
    position: PositionView | None
    pending_entry: PendingEntryView | None
    pending_exit: bool
    closed_trades: tuple[Trade, ...]
    equity: Decimal
    is_session_end: bool
    is_contract_end: bool
    is_data_end: bool
    can_submit_for_next_bar: bool

    @property
    def bar(self) -> Bar:
        return self.bars[-1]


class BarHistory(Sequence[Bar]):
    """Read-only O(1) view that exposes no bars after the current index."""

    __slots__ = ("__bars", "__length")

    def __init__(self, bars: Sequence[Bar], length: int) -> None:
        self.__bars = bars
        self.__length = length

    def __len__(self) -> int:
        return self.__length

    def __getitem__(self, index: int | slice) -> Bar | tuple[Bar, ...]:
        if isinstance(index, slice):
            return tuple(self)[index]
        normalized = index + self.__length if index < 0 else index
        if normalized < 0 or normalized >= self.__length:
            raise IndexError("bar history index out of range")
        return self.__bars[normalized]

    def __iter__(self):
        for index in range(self.__length):
            yield self.__bars[index]


class Strategy(Protocol):
    def on_bar(self, context: StrategyContext) -> Signal | None: ...


@dataclass(frozen=True)
class BacktestConfig:
    starting_equity: Number = Decimal("0")
    commission_per_contract_per_side: Number = Decimal("0")
    slippage_points: Number = Decimal("0")
    expected_bars_per_session: int | None = 78
    expected_bar_minutes: int = 5
    flatten_at_session_end: bool = True
    allow_session_boundary_entries: bool = False

    def __post_init__(self) -> None:
        starting = _decimal(self.starting_equity, "starting_equity")
        commission = _decimal(
            self.commission_per_contract_per_side, "commission_per_contract_per_side"
        )
        slippage = _decimal(self.slippage_points, "slippage_points")
        if commission < 0 or slippage < 0:
            raise ValueError("commission and slippage cannot be negative")
        if self.expected_bars_per_session is not None and self.expected_bars_per_session <= 0:
            raise ValueError("expected_bars_per_session must be positive or None")
        if self.expected_bar_minutes <= 0:
            raise ValueError("expected_bar_minutes must be positive")
        object.__setattr__(self, "starting_equity", starting)
        object.__setattr__(self, "commission_per_contract_per_side", commission)
        object.__setattr__(self, "slippage_points", slippage)


@dataclass(frozen=True)
class BacktestMetrics:
    starting_equity: Decimal
    ending_equity: Decimal
    net_profit: Decimal
    gross_profit: Decimal
    gross_loss: Decimal
    profit_factor: Decimal | None
    trade_count: int
    winning_trades: int
    losing_trades: int
    breakeven_trades: int
    win_rate: Decimal
    average_trade: Decimal
    total_commission: Decimal
    max_drawdown: Decimal


@dataclass(frozen=True)
class BacktestResult:
    symbol: str
    trades: tuple[Trade, ...]
    equity_curve: tuple[EquityPoint, ...]
    metrics: BacktestMetrics
    canceled_entry_count: int


@dataclass
class _Position:
    side: Side
    contracts: int
    entry_time: datetime
    entry_price: Decimal
    entry_index: int
    local_symbol: str
    stop_loss: Decimal | None
    take_profit: Decimal | None
    entry_commission: Decimal
    tag: str

    def view(self) -> PositionView:
        return PositionView(
            side=self.side,
            contracts=self.contracts,
            entry_time=self.entry_time,
            entry_price=self.entry_price,
            local_symbol=self.local_symbol,
            stop_loss=self.stop_loss,
            take_profit=self.take_profit,
            tag=self.tag,
        )


@dataclass
class _PendingEntry:
    order: EntryOrder
    remaining_bars: int

    def view(self) -> PendingEntryView:
        return PendingEntryView(
            side=self.order.side,
            contracts=self.order.contracts,
            order_type=self.order.order_type,
            trigger_price=self.order.trigger_price,
            remaining_bars=self.remaining_bars,
            tag=self.order.tag,
        )


def _entry_fill(order: EntryOrder, bar: Bar, slippage: Decimal) -> Decimal | None:
    direction = Decimal(int(order.side))
    if order.order_type is OrderType.MARKET:
        return bar.open + direction * slippage

    assert isinstance(order.trigger_price, Decimal)
    trigger = order.trigger_price
    if order.order_type is OrderType.STOP:
        touched = bar.high >= trigger if order.side is Side.LONG else bar.low <= trigger
        if not touched:
            return None
        base = max(bar.open, trigger) if order.side is Side.LONG else min(bar.open, trigger)
        return base + direction * slippage

    touched = bar.low <= trigger if order.side is Side.LONG else bar.high >= trigger
    if not touched:
        return None
    return min(bar.open, trigger) if order.side is Side.LONG else max(bar.open, trigger)


def _resolved_bracket(order: EntryOrder, fill: Decimal) -> tuple[Decimal | None, Decimal | None]:
    direction = Decimal(int(order.side))
    stop = order.stop_loss
    target = order.take_profit
    if order.stop_distance is not None:
        stop = fill - direction * order.stop_distance
    if order.take_profit_distance is not None:
        target = fill + direction * order.take_profit_distance
    return stop, target


def _validate_bracket(
    side: Side,
    fill: Decimal,
    stop_loss: Decimal | None,
    take_profit: Decimal | None,
) -> None:
    if side is Side.LONG:
        if stop_loss is not None and stop_loss >= fill:
            raise ValueError("long stop_loss must be below the actual entry fill")
        if take_profit is not None and take_profit <= fill:
            raise ValueError("long take_profit must be above the actual entry fill")
    else:
        if stop_loss is not None and stop_loss <= fill:
            raise ValueError("short stop_loss must be above the actual entry fill")
        if take_profit is not None and take_profit >= fill:
            raise ValueError("short take_profit must be below the actual entry fill")


def _validate_order_ticks(order: EntryOrder, contract: FuturesContract) -> None:
    for name in (
        "trigger_price",
        "stop_loss",
        "take_profit",
        "stop_distance",
        "take_profit_distance",
    ):
        value = getattr(order, name)
        if value is not None and value % contract.tick_size != 0:
            raise ValueError(f"{name} must align to the {contract.tick_size} tick")


def _bracket_exit(position: _Position, bar: Bar, slippage: Decimal) -> tuple[Decimal, str] | None:
    stop = position.stop_loss
    target = position.take_profit
    if position.side is Side.LONG:
        stop_hit = stop is not None and bar.low <= stop
        target_hit = target is not None and bar.high >= target
        if stop_hit:
            assert stop is not None
            base = bar.open if bar.open <= stop else stop
            return base - slippage, "stop_loss"
        if target_hit:
            assert target is not None
            return max(bar.open, target), "take_profit"
    else:
        stop_hit = stop is not None and bar.high >= stop
        target_hit = target is not None and bar.low <= target
        if stop_hit:
            assert stop is not None
            base = bar.open if bar.open >= stop else stop
            return base + slippage, "stop_loss"
        if target_hit:
            assert target is not None
            return min(bar.open, target), "take_profit"
    return None


def _market_exit_price(position: _Position, base: Decimal, slippage: Decimal) -> Decimal:
    return base - slippage if position.side is Side.LONG else base + slippage


def _close_trade(
    position: _Position,
    bar: Bar,
    exit_price: Decimal,
    exit_reason: str,
    exit_index: int,
    contract: FuturesContract,
    commission_per_side: Decimal,
) -> Trade:
    gross = (
        Decimal(int(position.side))
        * (exit_price - position.entry_price)
        * contract.dollars_per_point
        * position.contracts
    )
    exit_commission = commission_per_side * position.contracts
    commission = position.entry_commission + exit_commission
    return Trade(
        symbol=bar.symbol,
        local_symbol=position.local_symbol,
        side=position.side,
        contracts=position.contracts,
        entry_time=position.entry_time,
        exit_time=bar.time_et,
        entry_price=position.entry_price,
        exit_price=exit_price,
        gross_pnl=gross,
        commission=commission,
        net_pnl=gross - commission,
        bars_held=max(1, exit_index - position.entry_index + 1),
        exit_reason=exit_reason,
        tag=position.tag,
    )


def _equity(
    starting: Decimal,
    trades: Sequence[Trade],
    position: _Position | None,
    mark: Decimal,
    contract: FuturesContract,
) -> Decimal:
    realized = sum((trade.net_pnl for trade in trades), Decimal("0"))
    if position is None:
        return starting + realized
    unrealized = (
        Decimal(int(position.side))
        * (mark - position.entry_price)
        * contract.dollars_per_point
        * position.contracts
        - position.entry_commission
    )
    return starting + realized + unrealized


def _metrics(
    config: BacktestConfig,
    trades: Sequence[Trade],
    equity_curve: Sequence[EquityPoint],
) -> BacktestMetrics:
    gross_profit = sum((trade.net_pnl for trade in trades if trade.net_pnl > 0), Decimal("0"))
    gross_loss = sum((trade.net_pnl for trade in trades if trade.net_pnl < 0), Decimal("0"))
    total_commission = sum((trade.commission for trade in trades), Decimal("0"))
    net_profit = sum((trade.net_pnl for trade in trades), Decimal("0"))
    winners = sum(trade.net_pnl > 0 for trade in trades)
    losers = sum(trade.net_pnl < 0 for trade in trades)
    breakeven = len(trades) - winners - losers
    peak = config.starting_equity
    max_drawdown = Decimal("0")
    for point in equity_curve:
        peak = max(peak, point.equity)
        max_drawdown = max(max_drawdown, peak - point.equity)
    count = len(trades)
    return BacktestMetrics(
        starting_equity=config.starting_equity,
        ending_equity=config.starting_equity + net_profit,
        net_profit=net_profit,
        gross_profit=gross_profit,
        gross_loss=gross_loss,
        profit_factor=(gross_profit / abs(gross_loss) if gross_loss < 0 else None),
        trade_count=count,
        winning_trades=winners,
        losing_trades=losers,
        breakeven_trades=breakeven,
        win_rate=(Decimal(winners) / count if count else Decimal("0")),
        average_trade=(net_profit / count if count else Decimal("0")),
        total_commission=total_commission,
        max_drawdown=max_drawdown,
    )


def run_backtest(
    bars: Sequence[Bar],
    strategy: Strategy | Callable[[StrategyContext], Signal | None],
    config: BacktestConfig | None = None,
) -> BacktestResult:
    """Run one symbol with close-generated signals and deterministic later fills."""

    settings = config or BacktestConfig()
    bar_sequence = tuple(bars)
    validate_bars(
        bar_sequence,
        expected_bars_per_session=settings.expected_bars_per_session,
        expected_bar_minutes=settings.expected_bar_minutes,
    )
    contract = get_contract(bar_sequence[0].symbol)
    if settings.slippage_points % contract.tick_size != 0:
        raise ValueError(f"slippage_points must align to the {contract.tick_size} tick")
    trades: list[Trade] = []
    curve: list[EquityPoint] = []
    position: _Position | None = None
    pending_entry: _PendingEntry | None = None
    pending_exit: ExitOrder | None = None
    canceled_entries = 0

    callback = strategy.on_bar if hasattr(strategy, "on_bar") else strategy

    for index, bar in enumerate(bar_sequence):
        next_bar = bar_sequence[index + 1] if index + 1 < len(bar_sequence) else None
        is_data_end = next_bar is None
        is_session_end = is_data_end or next_bar.session_date != bar.session_date
        is_contract_end = is_data_end or next_bar.local_symbol != bar.local_symbol

        if position is not None and pending_exit is not None:
            exit_price = _market_exit_price(position, bar.open, settings.slippage_points)
            trades.append(
                _close_trade(
                    position,
                    bar,
                    exit_price,
                    pending_exit.reason,
                    index,
                    contract,
                    settings.commission_per_contract_per_side,
                )
            )
            position = None
            pending_exit = None

        if position is None and pending_entry is not None:
            fill = _entry_fill(pending_entry.order, bar, settings.slippage_points)
            if fill is not None:
                order = pending_entry.order
                stop_loss, take_profit = _resolved_bracket(order, fill)
                _validate_bracket(order.side, fill, stop_loss, take_profit)
                position = _Position(
                    side=order.side,
                    contracts=order.contracts,
                    entry_time=bar.time_et,
                    entry_price=fill,
                    entry_index=index,
                    local_symbol=bar.local_symbol,
                    stop_loss=stop_loss,
                    take_profit=take_profit,
                    entry_commission=settings.commission_per_contract_per_side * order.contracts,
                    tag=order.tag,
                )
                pending_entry = None
            else:
                pending_entry.remaining_bars -= 1
                if pending_entry.remaining_bars == 0:
                    pending_entry = None
                    canceled_entries += 1

        if position is not None:
            bracket = _bracket_exit(position, bar, settings.slippage_points)
            if bracket is not None:
                exit_price, reason = bracket
                trades.append(
                    _close_trade(
                        position,
                        bar,
                        exit_price,
                        reason,
                        index,
                        contract,
                        settings.commission_per_contract_per_side,
                    )
                )
                position = None
                pending_exit = None

        context = StrategyContext(
            bars=BarHistory(bar_sequence, index + 1),
            position=None if position is None else position.view(),
            pending_entry=None if pending_entry is None else pending_entry.view(),
            pending_exit=pending_exit is not None,
            closed_trades=tuple(trades),
            equity=_equity(settings.starting_equity, trades, position, bar.close, contract),
            is_session_end=is_session_end,
            is_contract_end=is_contract_end,
            is_data_end=is_data_end,
            can_submit_for_next_bar=(
                not is_data_end
                and not is_contract_end
                and (
                    not is_session_end
                    or not settings.flatten_at_session_end
                    or settings.allow_session_boundary_entries
                )
            ),
        )
        signal = callback(context)
        if signal is not None and not isinstance(signal, (EntryOrder, ExitOrder, CancelPendingEntry)):
            raise TypeError("strategy must return EntryOrder, ExitOrder, CancelPendingEntry, or None")

        if isinstance(signal, CancelPendingEntry):
            if pending_entry is None:
                raise ValueError("strategy cannot cancel when no entry is pending")
            pending_entry = None
            canceled_entries += 1
        elif isinstance(signal, EntryOrder):
            position_will_flatten = (
                position is not None
                and is_session_end
                and settings.flatten_at_session_end
                and settings.allow_session_boundary_entries
                and not is_contract_end
            )
            if (
                (position is not None and not position_will_flatten)
                or pending_entry is not None
                or pending_exit is not None
            ):
                raise ValueError("strategy cannot enter while another position or order is active")
            if (
                is_data_end
                or is_contract_end
                or (
                    settings.flatten_at_session_end
                    and is_session_end
                    and not settings.allow_session_boundary_entries
                )
            ):
                raise ValueError("entry signal has no eligible later bar on which to activate")
            _validate_order_ticks(signal, contract)
            pending_entry = _PendingEntry(signal, signal.expires_after_bars)
        elif isinstance(signal, ExitOrder):
            if position is None:
                raise ValueError("strategy cannot exit while flat")
            if pending_exit is not None:
                raise ValueError("strategy already has a pending exit")
            if is_data_end or is_contract_end or (settings.flatten_at_session_end and is_session_end):
                raise ValueError("exit signal has no eligible later bar on which to activate")
            pending_exit = signal

        boundary_reason: str | None = None
        if position is not None and is_contract_end:
            boundary_reason = "contract_roll" if not is_data_end else "data_end"
        elif position is not None and settings.flatten_at_session_end and is_session_end:
            boundary_reason = "session_end"
        elif position is not None and is_data_end:
            boundary_reason = "data_end"

        if boundary_reason is not None and position is not None:
            exit_price = _market_exit_price(position, bar.close, settings.slippage_points)
            trades.append(
                _close_trade(
                    position,
                    bar,
                    exit_price,
                    boundary_reason,
                    index,
                    contract,
                    settings.commission_per_contract_per_side,
                )
            )
            position = None
            pending_exit = None

        if is_contract_end or (
            settings.flatten_at_session_end
            and is_session_end
            and not settings.allow_session_boundary_entries
        ):
            if pending_entry is not None:
                canceled_entries += 1
            pending_entry = None
            pending_exit = None

        curve.append(
            EquityPoint(
                time=bar.time_et,
                equity=_equity(settings.starting_equity, trades, position, bar.close, contract),
            )
        )

    return BacktestResult(
        symbol=bar_sequence[0].symbol,
        trades=tuple(trades),
        equity_curve=tuple(curve),
        metrics=_metrics(settings, trades, curve),
        canceled_entry_count=canceled_entries,
    )


__all__ = [
    "BacktestConfig",
    "BacktestMetrics",
    "BacktestResult",
    "Bar",
    "BarHistory",
    "CancelPendingEntry",
    "EntryOrder",
    "EquityPoint",
    "ExitOrder",
    "OrderType",
    "PendingEntryView",
    "PositionView",
    "Side",
    "Strategy",
    "StrategyContext",
    "Trade",
    "load_derived_bars",
    "run_backtest",
    "validate_bars",
]
