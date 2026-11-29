"""Best-effort Telegram trade charts; visualization only, no trading decisions."""
from __future__ import annotations

import io
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any

logger = logging.getLogger(__name__)


def _value(candle: Any, key: str) -> float:
    raw = candle.get(key) if isinstance(candle, dict) else getattr(candle, key, None)
    if raw is None and isinstance(candle, dict):
        raw = candle.get({"open_time": "time"}.get(key, key))
    return float(raw or 0)


def render_trade_chart(
    candles_4h: list[Any],
    candles_1h: list[Any],
    *,
    symbol: str,
    side: str,
    entry: float,
    stop: float,
    target: float | None,
    phase: str,
    exit_price: float | None = None,
) -> bytes:
    """Render a branded Gamadril chart card with unchanged market levels."""
    from pathlib import Path

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    from matplotlib.patches import Rectangle
    from PIL import Image, ImageEnhance, ImageOps

    series = (("4h", candles_4h[-60:]), ("1h", candles_1h[-60:]))
    fig, axes = plt.subplots(2, 1, figsize=(12, 8), dpi=130, sharey=True)
    fig.patch.set_facecolor("#0B0D12")

    # Owner-provided Gamadril artwork is the full-bleed canvas for both
    # ENTRY and EXIT charts. A missing optional asset keeps the dark fallback.
    artwork = Path(__file__).parent / "assets" / "gamadril" / "mascot_card_bg.jpg"
    if artwork.is_file():
        try:
            width = int(fig.get_figwidth() * fig.dpi)
            height = int(fig.get_figheight() * fig.dpi)
            with Image.open(artwork) as source:
                background = ImageOps.fit(
                    source.convert("RGB"), (width, height),
                    method=Image.Resampling.LANCZOS,
                )
            background = ImageEnhance.Brightness(background).enhance(0.38)
            fig.figimage(np.asarray(background), xo=0, yo=0, alpha=0.96, zorder=-100)
        except (OSError, ValueError, TypeError):
            logger.warning("viz_error event=trade_chart_background_fallback")

    for ax, (label, candles) in zip(axes, series, strict=True):
        ax.set_facecolor((0.035, 0.045, 0.065, 0.82))
        if not candles:
            ax.text(
                0.5, 0.5, f"No {label} candles", transform=ax.transAxes,
                ha="center", va="center", color="white",
            )
        for i, candle in enumerate(candles):
            o, h, low, c = (_value(candle, k) for k in ("open", "high", "low", "close"))
            if not all(v > 0 for v in (o, h, low, c)):
                continue
            up = c >= o
            body_color = "#42D6A4" if up else "#FF657A"
            ax.vlines(i, low, h, color=body_color, linewidth=1.0, alpha=0.95)
            bottom = min(o, c)
            height = max(abs(c - o), max(c * 0.00015, 1e-9))
            ax.add_patch(Rectangle(
                (i - 0.32, bottom), 0.64, height,
                facecolor=body_color, edgecolor=body_color,
            ))
        n = max(len(candles), 1)
        low_level, high_level = sorted((entry, stop))
        if target is not None:
            low_level = min(low_level, target)
            high_level = max(high_level, target)
        span = max(high_level - low_level, entry * 0.01)
        pad = span * 0.35
        ax.set_xlim(-1, n)
        ax.set_ylim(low_level - pad, high_level + pad)

        ax.axhspan(min(entry, stop), max(entry, stop), color="#FF536B", alpha=0.18)
        if target is not None:
            ax.axhspan(min(entry, target), max(entry, target), color="#25D6A0", alpha=0.14)
        ax.axhline(entry, color="#F5F5F5", linewidth=1.2, linestyle="--")
        ax.text(
            1.005, entry, f" ENTRY {entry:g}", transform=ax.get_yaxis_transform(),
            color="white", va="center", fontsize=8, fontweight="bold",
        )
        ax.axhline(stop, color="#FF526B", linewidth=1.5)
        ax.text(
            1.005, stop, f" STOP {stop:g}", transform=ax.get_yaxis_transform(),
            color="#FF8090", va="center", fontsize=8, fontweight="bold",
        )
        if target is not None:
            ax.axhline(target, color="#37E2AD", linewidth=1.5)
            ax.text(
                1.005, target, f" TARGET {target:g}",
                transform=ax.get_yaxis_transform(), color="#75F0C8",
                va="center", fontsize=8, fontweight="bold",
            )
        if exit_price is not None and exit_price > 0:
            ax.axhline(exit_price, color="#FFD76A", linewidth=1.2, linestyle=":")
            ax.text(
                1.005, exit_price, f" EXIT {exit_price:g}",
                transform=ax.get_yaxis_transform(), color="#FFD76A",
                va="center", fontsize=8, fontweight="bold",
            )
        ax.set_title(
            f"{label}  •  LAST {len(candles)} BARS",
            color="#F4F4F5", loc="left", fontsize=10, fontweight="bold", pad=10,
        )
        ax.grid(color="#AEB6C2", alpha=0.16, linewidth=0.6)
        ax.tick_params(colors="#D7DCE5", labelsize=8)
        for spine in ax.spines.values():
            spine.set_color("#B99B5A")
            spine.set_alpha(0.58)

    fig.text(
        0.5, 0.985, "ASTRA BOT  •  BY GAMADRIL",
        ha="center", va="top", color="#E3C47C", fontsize=11, fontweight="bold",
    )
    fig.suptitle(
        f"{symbol}  •  {side.upper()}  •  {phase.upper()}",
        color="#FFFFFF", fontsize=17, fontweight="bold", y=0.94,
    )
    fig.tight_layout(rect=(0, 0, 1, 0.91), h_pad=1.8)
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", dpi=130, facecolor=fig.get_facecolor())
    plt.close(fig)
    return buffer.getvalue()


async def notify_trade_visual(
    client: Any,
    symbol: str,
    side: str,
    entry: Any,
    stop: Any,
    target: Any,
    *,
    phase: str,
    exit_price: Any = None,
) -> bool:
    """Fetch 4h/1h candles and send photo to the live clock's existing chat."""
    try:
        import aiohttp

        token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
        chat_id = ((os.environ.get("TELEGRAM_ADMIN_ID") or "").strip()
                  or (os.environ.get("TELEGRAM_CHAT_ID") or "").strip())
        if not token or not chat_id:
            logger.warning("viz_error event=viz_error reason=telegram_config_missing")
            return False
        c4 = await client.get_candles(symbol, "4h", limit=60)
        c1 = await client.get_candles(symbol, "1h", limit=60)
        if not c4 or not c1:
            raise ValueError("empty_candles")
        png = await __import__("asyncio").to_thread(
            render_trade_chart, list(c4), list(c1), symbol=symbol, side=side,
            entry=float(entry), stop=float(stop),
            target=float(target) if target is not None else None,
            phase=phase,
            exit_price=float(exit_price) if exit_price is not None else None,
        )
        form = aiohttp.FormData()
        form.add_field("chat_id", chat_id)
        form.add_field("caption", f"{symbol} {side.upper()} • {phase}")
        form.add_field("photo", png, filename="trade.png", content_type="image/png")
        url = f"https://api.telegram.org/bot{token}/sendPhoto"
        async with (
            aiohttp.ClientSession() as session,
            session.post(url, data=form, timeout=aiohttp.ClientTimeout(total=25)) as resp,
        ):
                if resp.status >= 400:
                    raise RuntimeError(f"telegram_http_{resp.status}")
                payload = await resp.json()
                if not payload.get("ok"):
                    raise RuntimeError("telegram_send_photo_not_ok")
        return True
    except Exception as exc:
        logger.warning("viz_error event=viz_error phase=%s symbol=%s error=%s",
                       phase, symbol, type(exc).__name__)
        return False


# EXIT share card: isolated from the existing ENTRY chart renderer.
_MSK = timezone(timedelta(hours=3))




def derive_exit_price(*, side: str, entry: float, pnl: float, qty: float) -> float:
    """Derive a display-only close price from reconciled price-component PnL.

    PnL calculation is unchanged; funding is recorded separately.
    """
    if entry <= 0 or qty <= 0:
        raise ValueError("entry_and_qty_must_be_positive")
    normalized_side = str(side).lower()
    if normalized_side == "long":
        return float(entry + pnl / qty)
    if normalized_side == "short":
        return float(entry - pnl / qty)
    raise ValueError("side_must_be_long_or_short")

def leveraged_roi_pct(*, entry: float, pnl: float, qty: float, leverage: float) -> float:
    """BingX-style leveraged ROI, using realized PnL already reconciled at close."""
    if entry <= 0 or qty <= 0:
        return 0.0
    return pnl / (entry * qty) * 100.0 * leverage


CARD_BG = "#0B0D12"


def _default_exit_card_background(positive: bool):
    """Resolve the owner-provided full-bleed background by realized PnL sign."""
    from pathlib import Path

    filename = "card_bg_plus.png" if positive else "card_bg_minus.png"
    return Path(__file__).parent / "assets" / filename


def _apply_exit_card_scrim(background):
    """Apply a black readability scrim: 70 global, 175 left, 150 bottom."""
    from PIL import Image, ImageChops

    width, height = background.size
    global_mask = Image.new("L", (width, height), 70)

    left_line = Image.new("L", (width, 1))
    left_fade_start = int(width * 0.45)
    left_fade_end = int(width * 0.78)
    left_line.putdata([
        round(
            70 + 105 * (
                1.0 - min(
                    1.0,
                    max(0.0, (x - left_fade_start) / (left_fade_end - left_fade_start)),
                )
            ) ** 2
        )
        for x in range(width)
    ])
    left_mask = left_line.resize((width, height), Image.Resampling.BILINEAR)

    bottom_line = Image.new("L", (1, height))
    band_start = height - 440
    bottom_line.putdata([
        round(70 + 80 * max(0.0, (y - band_start) / (height - band_start)) ** 2)
        for y in range(height)
    ])
    bottom_mask = bottom_line.resize((width, height), Image.Resampling.BILINEAR)

    scrim_mask = ImageChops.lighter(
        ImageChops.lighter(global_mask, left_mask), bottom_mask
    )
    scrim = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    scrim.putalpha(scrim_mask)
    return Image.alpha_composite(background.convert("RGBA"), scrim).convert("RGB")


def render_exit_stats_card(
    *, symbol: str, side: str, entry: float, exit_price: float, pnl: float,
    qty: float, leverage: float, closed_at: float | None = None,
    virtual: bool = True, exit_price_estimated: bool = False,
    art_path: str | os.PathLike[str] | None = None,
) -> bytes:
    """Render a Pillow PNG exit card; optional artwork never blocks fallback rendering."""
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    roi = leveraged_roi_pct(entry=entry, pnl=pnl, qty=qty, leverage=leverage)
    positive = pnl >= 0
    is_long = str(side).lower() == "long"
    side_label = "Long" if is_long else "Short"
    side_color = "#00C853" if is_long else "#B71C1C"
    result_color = "#00C853" if positive else "#B71C1C"
    symbol_label = str(symbol).replace("-", "").replace("/", "")
    if not symbol_label.endswith("USDT"):
        symbol_label += "USDT"
    stamp = datetime.fromtimestamp(
        closed_at if closed_at is not None else datetime.now(_MSK).timestamp(), _MSK
    )
    stamp_text = stamp.strftime("%d.%m.%Y  %H:%M:%S МСК")

    width, height = 1240, 1640
    image = Image.new("RGB", (width, height), CARD_BG)
    draw = ImageDraw.Draw(image)
    panel = (48, 48, width - 48, height - 48)

    # Full-bleed owner artwork is selected by realized PnL sign, not position side.
    if art_path is None:
        art_path = _default_exit_card_background(positive)
    try:
        with Image.open(art_path) as source:
            background = ImageOps.fit(
                source.convert("RGB"), (width, height),
                method=Image.Resampling.LANCZOS,
            )
        image = _apply_exit_card_scrim(background)
        draw = ImageDraw.Draw(image)
    except (OSError, ValueError, TypeError):
        # Missing artwork must retain the standard dark-card fallback.
        draw.rounded_rectangle(panel, radius=44, fill="#141820")

    def font(size: int, bold: bool = False):
        candidates = (
            ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
             "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"]
            if bold else
            ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
             "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"]
        )
        for candidate in candidates:
            try:
                return ImageFont.truetype(candidate, size)
            except OSError:
                continue
        return ImageFont.load_default()

    # Header
    draw.text((92, 92), "BingX", fill="#FFFFFF", font=font(42, True))
    draw.text((92, 230), symbol_label, fill="#FFFFFF", font=font(60, True))
    draw.text((92, 320), "Perpetual", fill="#9CA3AF", font=font(30))
    draw.text((92, 405), side_label, fill=side_color, font=font(34, True))
    draw.text((300, 405), f"|  {leverage:g}X  |  Closed", fill="#D1D5DB", font=font(30))

    draw.text((92, 560), f"{roi:+.2f}%", fill=result_color, font=font(104, True))
    draw.text((92, 690), f"{pnl:+.4f} USDT", fill=result_color, font=font(48, True))
    if virtual:
        draw.text((92, 755), "(виртуальные)", fill="#6B7280", font=font(26))

    draw.text((92, 930), "Цена входа", fill="#FFFFFF", font=font(30))
    draw.text((520, 920), f"{entry:.6g}", fill="#FFFFFF", font=font(38, True))
    exit_label = "Цена закрытия ≈" if exit_price_estimated else "Цена закрытия"
    draw.text((92, 1035), exit_label, fill="#FFFFFF", font=font(30))
    draw.text((520, 1025), f"{exit_price:.6g}", fill="#FFFFFF", font=font(38, True))
    draw.text((92, height - 125), stamp_text, fill="#9CA3AF", font=font(24))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", dpi=(200, 200), optimize=True)
    return buffer.getvalue()


async def notify_exit_stats_card(
    *, symbol: str, side: str, entry: float, exit_price: float, pnl: float,
    qty: float, leverage: float, closed_at: float | None = None,
    virtual: bool = True, exit_price_estimated: bool = False,
) -> bool:
    """Send the owner full-bleed PNG card first; GIF is a delivery fallback."""
    try:
        import aiohttp

        token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
        chat_id = ((os.environ.get("TELEGRAM_ADMIN_ID") or "").strip()
                   or (os.environ.get("TELEGRAM_CHAT_ID") or "").strip())
        if not token or not chat_id:
            logger.warning("viz_error event=viz_error reason=telegram_config_missing")
            return False

        args = {
            "symbol": symbol, "side": side, "entry": entry,
            "exit_price": exit_price, "pnl": pnl, "qty": qty,
            "leverage": leverage, "closed_at": closed_at, "virtual": virtual,
            "exit_price_estimated": exit_price_estimated,
        }
        asyncio = __import__("asyncio")
        async with aiohttp.ClientSession() as session:
            # render_exit_stats_card() deliberately receives no art_path:
            # its canonical PnL-sign resolver selects the owner's full-bleed
            # card_bg_plus.png / card_bg_minus.png artwork.
            try:
                png = await asyncio.to_thread(render_exit_stats_card, **args)
                form = aiohttp.FormData()
                form.add_field("chat_id", chat_id)
                form.add_field(
                    "caption", f"{symbol} {side.upper()} • EXIT · ASTRA BOT by Gamadril"
                )
                form.add_field("photo", png, filename="astra_exit_card.png",
                               content_type="image/png")
                async with session.post(
                    f"https://api.telegram.org/bot{token}/sendPhoto",
                    data=form, timeout=aiohttp.ClientTimeout(total=25),
                ) as response:
                    payload = await response.json()
                    if response.status < 400 and payload.get("ok"):
                        return True
                logger.warning(
                    "viz_error event=exit_card_photo_rejected symbol=%s", symbol
                )
            except Exception as exc:
                logger.warning(
                    "viz_error event=exit_card_photo_fallback symbol=%s error=%s",
                    symbol, type(exc).__name__,
                )

            # Keep the existing animated asset as a fallback only. It no
            # longer hides the approved full-bleed static card on success.
            try:
                from astra_bot.decision.gamadril_viz import render_gamadril_exit_animation
                animation = await asyncio.to_thread(
                    render_gamadril_exit_animation, **args
                )
                form = aiohttp.FormData()
                form.add_field("chat_id", chat_id)
                form.add_field(
                    "caption", f"{symbol} {side.upper()} • EXIT · ASTRA BOT by Gamadril"
                )
                form.add_field(
                    "animation", animation, filename="gamadril_exit.gif",
                    content_type="image/gif",
                )
                async with session.post(
                    f"https://api.telegram.org/bot{token}/sendAnimation",
                    data=form, timeout=aiohttp.ClientTimeout(total=25),
                ) as response:
                    payload = await response.json()
                    if response.status < 400 and payload.get("ok"):
                        return True
                logger.warning(
                    "viz_error event=exit_card_animation_rejected symbol=%s", symbol
                )
            except Exception as exc:
                logger.warning(
                    "viz_error event=exit_card_animation_failed symbol=%s error=%s",
                    symbol, type(exc).__name__,
                )
        return False
    except Exception as exc:
        logger.warning(
            "viz_error event=viz_error phase=EXIT_CARD symbol=%s error=%s",
            symbol, type(exc).__name__,
        )
        return False
