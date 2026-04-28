"""Binance Spot top gainers monitor.

This script polls the Binance public 24h ticker endpoint every second, keeps a
live ranking of the top X USDT pairs by 24h price change percentage, and sends
an email when a coin enters or leaves the tracked list.
"""

from __future__ import annotations

import logging
import os
import ssl
import smtplib
import sys
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from email.message import EmailMessage
from typing import Iterable

import requests
from dotenv import load_dotenv

BINANCE_TICKER_24H_URL = "https://api.binance.com/api/v3/ticker/24hr"


@dataclass(frozen=True)
class Settings:
    """Runtime configuration loaded from environment variables."""

    top_x: int
    poll_interval_seconds: float
    heartbeat_interval_seconds: float
    quote_asset: str
    request_timeout_seconds: float
    max_backoff_seconds: float
    binance_api_url: str
    smtp_host: str
    smtp_port: int
    smtp_use_tls: bool
    smtp_use_ssl: bool
    smtp_username: str
    smtp_password: str
    email_from: str
    email_to: list[str]
    email_subject_prefix: str
    log_level: str


@dataclass(frozen=True)
class CoinSnapshot:
    """One market row from Binance, normalized for comparison and display."""

    symbol: str
    price_change_percent: Decimal
    last_price: Decimal
    quote_volume: Decimal
    base_volume: Decimal


@dataclass(frozen=True)
class ChangeSet:
    """Coins that entered or left the tracked top-X list."""

    entered: list[CoinSnapshot]
    dropped: list[CoinSnapshot]


class BinanceApiError(RuntimeError):
    """Raised when Binance returns an unexpected response."""


class RateLimitError(BinanceApiError):
    """Raised when Binance throttles the request."""

    def __init__(self, message: str, retry_after_seconds: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


def load_settings() -> Settings:
    """Load configuration from the .env file and environment variables."""

    # Keep secrets out of the codebase; .env is loaded locally at runtime.
    load_dotenv()

    def get_str(name: str, default: str = "") -> str:
        return os.getenv(name, default).strip()

    def get_int(name: str, default: int) -> int:
        value = get_str(name, str(default))
        try:
            return int(value)
        except ValueError as exc:
            raise ValueError(f"{name} must be an integer") from exc

    def get_float(name: str, default: float) -> float:
        value = get_str(name, str(default))
        try:
            return float(value)
        except ValueError as exc:
            raise ValueError(f"{name} must be a number") from exc

    def get_bool(name: str, default: bool) -> bool:
        value = get_str(name, "true" if default else "false").lower()
        return value in {"1", "true", "yes", "y", "on"}

    email_to_raw = get_str("EMAIL_TO")
    email_to = [item.strip() for item in email_to_raw.replace(";", ",").split(",") if item.strip()]
    if not email_to:
        raise ValueError("EMAIL_TO must contain at least one recipient email address")

    smtp_username = get_str("SMTP_USERNAME")
    email_from = get_str("EMAIL_FROM", smtp_username)
    if not email_from:
        raise ValueError("EMAIL_FROM or SMTP_USERNAME must be set")

    binance_api_url = get_str("BINANCE_API_URL", BINANCE_TICKER_24H_URL)
    quote_asset = get_str("QUOTE_ASSET", "USDT").upper()

    return Settings(
        top_x=get_int("TOP_X", 10),
        poll_interval_seconds=get_float("POLL_INTERVAL_SECONDS", 1.0),
        heartbeat_interval_seconds=get_float("HEARTBEAT_INTERVAL_SECONDS", 30.0),
        quote_asset=quote_asset,
        request_timeout_seconds=get_float("REQUEST_TIMEOUT_SECONDS", 10.0),
        max_backoff_seconds=get_float("MAX_BACKOFF_SECONDS", 60.0),
        binance_api_url=binance_api_url,
        smtp_host=get_str("SMTP_HOST"),
        smtp_port=get_int("SMTP_PORT", 587),
        smtp_use_tls=get_bool("SMTP_USE_TLS", True),
        smtp_use_ssl=get_bool("SMTP_USE_SSL", False),
        smtp_username=smtp_username,
        smtp_password=get_str("SMTP_PASSWORD"),
        email_from=email_from,
        email_to=email_to,
        email_subject_prefix=get_str("EMAIL_SUBJECT_PREFIX", "[Binance Top Gainers]"),
        log_level=get_str("LOG_LEVEL", "INFO").upper(),
    )


def setup_logging(log_level: str) -> None:
    """Send clean status logs to stdout."""

    logging.basicConfig(
        level=getattr(logging, log_level, logging.INFO),
        format="%(asctime)s | %(levelname)s | %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stdout,
    )


def decimal_or_zero(value: object) -> Decimal:
    """Convert Binance string fields to Decimal safely."""

    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0")


def format_decimal(value: Decimal, places: int = 8) -> str:
    """Format a Decimal without scientific notation and without trailing zeros."""

    formatted = f"{value:.{places}f}"
    if "." in formatted:
        formatted = formatted.rstrip("0").rstrip(".")
    return formatted


def format_percent(value: Decimal) -> str:
    return f"{value:+.2f}%"


def format_money(value: Decimal, places: int = 2) -> str:
    formatted = f"{value:,.{places}f}"
    if "." in formatted:
        formatted = formatted.rstrip("0").rstrip(".")
    return formatted


def fetch_market_snapshots(session: requests.Session, settings: Settings) -> list[CoinSnapshot]:
    """Fetch and normalize Binance market data."""

    try:
        response = session.get(settings.binance_api_url, timeout=settings.request_timeout_seconds)
    except requests.RequestException as exc:
        raise BinanceApiError(f"Network error while calling Binance: {exc}") from exc

    if response.status_code == 429:
        retry_after = _parse_retry_after(response.headers.get("Retry-After"))
        raise RateLimitError("Binance rate limit reached", retry_after)
    if response.status_code == 418:
        retry_after = _parse_retry_after(response.headers.get("Retry-After"))
        raise RateLimitError("Binance IP ban / throttle detected", retry_after)
    if response.status_code >= 400:
        raise BinanceApiError(f"Binance returned HTTP {response.status_code}: {response.text[:200]}")

    try:
        payload = response.json()
    except ValueError as exc:
        raise BinanceApiError("Binance returned invalid JSON") from exc

    if not isinstance(payload, list):
        raise BinanceApiError("Unexpected Binance payload shape; expected a list")

    snapshots: list[CoinSnapshot] = []
    for item in payload:
        if not isinstance(item, dict):
            continue

        symbol = str(item.get("symbol", "")).upper()
        # The bot only tracks Spot USDT pairs, so skip everything else.
        if not symbol.endswith(settings.quote_asset):
            continue

        snapshots.append(
            CoinSnapshot(
                symbol=symbol,
                price_change_percent=decimal_or_zero(item.get("priceChangePercent")),
                last_price=decimal_or_zero(item.get("lastPrice")),
                quote_volume=decimal_or_zero(item.get("quoteVolume")),
                base_volume=decimal_or_zero(item.get("volume")),
            )
        )

    snapshots.sort(key=lambda coin: coin.price_change_percent, reverse=True)
    return snapshots


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def get_top_gainers(snapshots: Iterable[CoinSnapshot], top_x: int) -> list[CoinSnapshot]:
    return list(snapshots)[:top_x]


def detect_changes(previous: list[CoinSnapshot], current: list[CoinSnapshot]) -> ChangeSet | None:
    previous_symbols = {coin.symbol for coin in previous}
    current_symbols = {coin.symbol for coin in current}

    entered = [coin for coin in current if coin.symbol not in previous_symbols]
    dropped = [coin for coin in previous if coin.symbol not in current_symbols]

    if not entered and not dropped:
        return None

    return ChangeSet(entered=entered, dropped=dropped)


def log_top_list(coins: list[CoinSnapshot], top_x: int, quote_asset: str) -> None:
    logging.info("Current top %s %s gainers:", top_x, quote_asset)
    for rank, coin in enumerate(coins, start=1):
        logging.info(
            "%02d. %-12s %8s | Price: %-18s | 24h Quote Vol: %s",
            rank,
            coin.symbol,
            format_percent(coin.price_change_percent),
            format_decimal(coin.last_price, places=12),
            format_money(coin.quote_volume, places=2),
        )


def build_alert_email(
    settings: Settings,
    change_set: ChangeSet,
    current_top: list[CoinSnapshot],
) -> EmailMessage:
    """Create a clear alert email for entries and drops."""

    entered_count = len(change_set.entered)
    dropped_count = len(change_set.dropped)
    subject = (
        f"{settings.email_subject_prefix} {entered_count} entered, {dropped_count} dropped"
        if entered_count or dropped_count
        else f"{settings.email_subject_prefix} update"
    )

    lines: list[str] = []
    lines.append("Binance top gainers list changed.")
    lines.append("")
    lines.append(f"Tracked list size: top {settings.top_x} {settings.quote_asset} pairs")
    lines.append(f"New entries: {entered_count}")
    lines.append(f"Dropped/replaced: {dropped_count}")
    lines.append("")

    pair_count = max(entered_count, dropped_count)
    if pair_count:
        lines.append("Change details:")
        for index in range(pair_count):
            entered = change_set.entered[index] if index < entered_count else None
            dropped = change_set.dropped[index] if index < dropped_count else None
            lines.append(
                f"- Entered: {entered.symbol if entered else 'N/A'} | Replaced/Dropped: {dropped.symbol if dropped else 'N/A'}"
            )
            if entered:
                lines.append(f"  Coin: {entered.symbol}")
                lines.append(f"  % Gain: {format_percent(entered.price_change_percent)}")
                lines.append(f"  Current Price: {format_decimal(entered.last_price, places=12)}")
                lines.append(f"  24h Volume (Quote): {format_money(entered.quote_volume, places=2)} {settings.quote_asset}")
                lines.append(f"  24h Volume (Base): {format_money(entered.base_volume, places=6)}")
            if dropped:
                lines.append(f"  Dropped Coin: {dropped.symbol}")
                lines.append(f"  Previous % Gain: {format_percent(dropped.price_change_percent)}")
            lines.append("")

    lines.append("Current tracked top list:")
    for rank, coin in enumerate(current_top, start=1):
        lines.append(
            f"{rank:02d}. {coin.symbol} | Gain {format_percent(coin.price_change_percent)} | Price {format_decimal(coin.last_price, places=12)} | 24h Quote Vol {format_money(coin.quote_volume, places=2)} {settings.quote_asset}"
        )

    message = EmailMessage()
    message["From"] = settings.email_from
    message["To"] = ", ".join(settings.email_to)
    message["Subject"] = subject
    message.set_content("\n".join(lines))
    return message


def send_email(settings: Settings, message: EmailMessage) -> None:
    """Send the alert email via SMTP."""

    if not settings.smtp_host:
        raise ValueError("SMTP_HOST is required for email alerts")
    if not settings.smtp_username:
        raise ValueError("SMTP_USERNAME is required for email alerts")
    if not settings.smtp_password:
        raise ValueError("SMTP_PASSWORD is required for email alerts")

    if settings.smtp_use_ssl:
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=20, context=context) as server:
            server.login(settings.smtp_username, settings.smtp_password)
            server.send_message(message)
        return

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as server:
        server.ehlo()
        if settings.smtp_use_tls:
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
        server.login(settings.smtp_username, settings.smtp_password)
        server.send_message(message)


def run() -> int:
    settings = load_settings()
    setup_logging(settings.log_level)

    logging.info(
        "Starting Binance top gainers monitor | top=%s | refresh=%ss | quote=%s",
        settings.top_x,
        settings.poll_interval_seconds,
        settings.quote_asset,
    )

    previous_top: list[CoinSnapshot] | None = None
    failure_streak = 0
    next_poll_time = time.monotonic()
    next_heartbeat_time = time.monotonic() + settings.heartbeat_interval_seconds

    with requests.Session() as session:
        while True:
            now = time.monotonic()
            if now < next_poll_time:
                time.sleep(min(0.2, next_poll_time - now))
                continue

            cycle_started = time.monotonic()
            try:
                market_snapshots = fetch_market_snapshots(session, settings)
                current_top = get_top_gainers(market_snapshots, settings.top_x)
            except RateLimitError as exc:
                failure_streak += 1
                # Back off instead of hammering Binance when rate limits kick in.
                wait_seconds = exc.retry_after_seconds or min(
                    settings.max_backoff_seconds,
                    settings.poll_interval_seconds * (2 ** min(failure_streak, 6)),
                )
                logging.warning("Binance rate limit hit. Backing off for %.1f seconds.", wait_seconds)
                next_poll_time = time.monotonic() + wait_seconds
                continue
            except BinanceApiError as exc:
                failure_streak += 1
                wait_seconds = min(
                    settings.max_backoff_seconds,
                    settings.poll_interval_seconds * (2 ** min(failure_streak, 6)),
                )
                logging.warning("Fetch failed (%s). Retrying in %.1f seconds.", exc, wait_seconds)
                next_poll_time = time.monotonic() + wait_seconds
                continue
            except Exception as exc:  # pragma: no cover - defensive guard for unexpected runtime errors
                logging.exception("Unexpected error while polling Binance: %s", exc)
                next_poll_time = time.monotonic() + settings.max_backoff_seconds
                continue

            failure_streak = 0

            if previous_top is None:
                # Seed the baseline on the first successful poll to avoid a false alert.
                previous_top = current_top
                log_top_list(current_top, settings.top_x, settings.quote_asset)
                next_poll_time = cycle_started + settings.poll_interval_seconds
                continue

            # Only membership changes matter; rank swaps inside the same top list do not trigger email.
            change_set = detect_changes(previous_top, current_top)
            if change_set:
                logging.info(
                    "Top list changed | entered=%s | dropped=%s",
                    ", ".join(coin.symbol for coin in change_set.entered) or "none",
                    ", ".join(coin.symbol for coin in change_set.dropped) or "none",
                )
                try:
                    email = build_alert_email(settings, change_set, current_top)
                    send_email(settings, email)
                    previous_top = current_top
                    logging.info("Alert email sent successfully.")
                except Exception as exc:
                    logging.exception("Email alert failed: %s", exc)
            else:
                previous_top = current_top

            if time.monotonic() >= next_heartbeat_time:
                log_top_list(current_top, settings.top_x, settings.quote_asset)
                next_heartbeat_time = time.monotonic() + settings.heartbeat_interval_seconds

            next_poll_time = cycle_started + settings.poll_interval_seconds

    return 0


def main() -> int:
    try:
        return run()
    except KeyboardInterrupt:
        logging.info("Stopped by user.")
        return 0
    except Exception as exc:
        logging.exception("Fatal error: %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
