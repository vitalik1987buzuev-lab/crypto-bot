from __future__ import annotations

import html
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)

CMC_API_KEY = os.environ.get("CMC_API_KEY", "").strip()
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
REQUEST_TIMEOUT = 15

MINERSTAT_COINS_URL = "https://api.minerstat.com/v2/coins"
COINGECKO_MARKETS_URL = "https://api.coingecko.com/api/v3/coins/markets"
CMC_LISTINGS_URL = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"

# Жёсткий белый список алгоритмов для классического майнинга (GPU / CPU / ASIC)
ALLOWED_POW_ALGORITHMS = {
    # GPU
    "kawpow": ("GPU", "KawPow"),
    "ethash": ("GPU", "Ethash"),
    "etchash": ("GPU", "Etchash"),
    "autolykos": ("GPU", "Autolykos2"),
    "autolykos2": ("GPU", "Autolykos2"),
    "octopus": ("GPU", "Octopus"),
    "zelhash": ("GPU", "ZelHash"),
    "blake3": ("GPU", "BLAKE3"),
    "karlsen": ("GPU", "KarlsenHash"),
    "karlsenhash": ("GPU", "KarlsenHash"),
    "fishhash": ("GPU", "FishHash"),
    "nexapow": ("GPU", "NexaPow"),
    "progpow": ("GPU", "ProgPoW"),
    "firopow": ("GPU", "FiroPoW"),
    "cuckoo": ("GPU", "CuckooCycle"),
    "beamhash": ("GPU", "BeamHash"),
    # CPU
    "randomx": ("CPU", "RandomX"),
    "randomarq": ("CPU", "RandomARQ"),
    "poseidon2b": ("CPU", "Poseidon2b"),
    "ghostrider": ("CPU", "GhostRider"),
    "yespower": ("CPU", "Yespower"),
    "verushash": ("CPU", "VerusHash"),
    # ASIC
    "sha-256": ("ASIC", "SHA-256"),
    "sha256": ("ASIC", "SHA-256"),
    "scrypt": ("ASIC", "Scrypt"),
    "kheavyhash": ("ASIC", "kHeavyHash"),
    "eaglesong": ("ASIC", "Eaglesong"),
    "x11": ("ASIC", "X11"),
    "equihash": ("ASIC", "Equihash"),
}

STABLE_OR_TOKEN_BLACKLIST = {
    "USDT", "USDC", "DAI", "BUSD", "TUSD", "USDD", "FDUSD", "USDE",
    "PYUSD", "RLUSD", "USD1", "USDS", "USDG", "EURC", "WBTC", "WETH",
}

session = requests.Session()
session.headers.update({"User-Agent": "gh-mining-scout/2.0"})


def fmt_price(val: float | None) -> str:
    if val is None or val <= 0:
        return "—"
    if val >= 1000:
        return f"${val:,.2f}"
    if val >= 1:
        return f"${val:.2f}"
    if val >= 0.01:
        return f"${val:.4f}"
    return f"${val:.8f}".rstrip("0").rstrip(".")


def fmt_money(val: float | None) -> str:
    if val is None or val <= 0:
        return "—"
    return f"${val:,.0f}"


def normalize_algo(raw_algo: str | None) -> tuple[str, str] | None:
    if not raw_algo:
        return None
    cleaned = re.sub(r"[^a-z0-9\-]+", "", raw_algo.strip().lower())
    if cleaned in {"", "powcmc", "unknown", "none", "pos", "token", "defi"}:
        return None
    for key, hw_algo in ALLOWED_POW_ALGORITHMS.items():
        if key in cleaned:
            return hw_algo
    return None


def fetch_minerstat_pow() -> list[dict[str, Any]]:
    try:
        resp = session.get(MINERSTAT_COINS_URL, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, list):
            return []
        out: list[dict[str, Any]] = []
        for row in data:
            if not isinstance(row, dict):
                continue
            sym = str(row.get("coin") or "").upper().strip()
            if not sym or sym in STABLE_OR_TOKEN_BLACKLIST:
                continue
            parsed = normalize_algo(str(row.get("algorithm") or ""))
            if not parsed:
                continue
            hw, algo_name = parsed
            price = float(row.get("price") or 0.0)
            vol_24h = float(row.get("volume") or 0.0)
            out.append({
                "symbol": sym,
                "name": str(row.get("name") or sym),
                "source": "minerstat",
                "hardware": hw,
                "algorithm": algo_name,
                "price": price,
                "volume_24h": vol_24h,
                "tags": ["pow", "mineable"],
            })
        return out
    except requests.RequestException as exc:
        logging.warning("Minerstat недоступен: %s", exc)
        return []


def fetch_cmc_pow_only(limit: int = 250) -> tuple[int, list[dict[str, Any]]]:
    if not CMC_API_KEY:
        return 0, []
    try:
        resp = session.get(
            CMC_LISTINGS_URL,
            headers={"X-CMC_PRO_API_KEY": CMC_API_KEY},
            params={"start": "1", "limit": str(limit), "convert": "USD"},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        raw_list = resp.json().get("data", [])
        checked = len(raw_list)
        out: list[dict[str, Any]] = []
        for coin in raw_list:
            sym = str(coin.get("symbol") or "").upper().strip()
            if not sym or sym in STABLE_OR_TOKEN_BLACKLIST:
                continue
            tags = {str(t).lower() for t in (coin.get("tags") or [])}
            # Строго отсеиваем токены/акции без PoW-тегов
            if not ({"mineable", "pow", "proof-of-work"} & tags):
                continue
            platform = coin.get("platform")
            if isinstance(platform, dict) and platform.get("symbol"):
                # Нативный PoW-блокчейн обычно не является ERC-20/SPL-токеном
                continue
            quote = (coin.get("quote") or {}).get("USD") or {}
            out.append({
                "symbol": sym,
                "name": str(coin.get("name") or sym),
                "source": "cmc_pow",
                "hardware": "PoW",
                "algorithm": "PoW (тег CMC)",
                "price": float(quote.get("price") or 0.0),
                "volume_24h": float(quote.get("volume_24h") or 0.0),
                "tags": sorted(tags),
            })
        return checked, out
    except requests.RequestException as exc:
        logging.warning("CMC недоступен: %s", exc)
        return 0, []


def fetch_coingecko_pow_fallback(limit: int = 100) -> list[dict[str, Any]]:
    try:
        resp = session.get(
            COINGECKO_MARKETS_URL,
            params={
                "vs_currency": "usd",
                "category": "proof-of-work",
                "order": "market_cap_desc",
                "per_page": min(limit, 250),
                "page": 1,
            },
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        out: list[dict[str, Any]] = []
        for item in resp.json():
            sym = str(item.get("symbol") or "").upper().strip()
            if not sym or sym in STABLE_OR_TOKEN_BLACKLIST:
                continue
            out.append({
                "symbol": sym,
                "name": str(item.get("name") or sym),
                "source": "coingecko_pow",
                "hardware": "PoW",
                "algorithm": "PoW (CG)",
                "price": float(item.get("current_price") or 0.0),
                "volume_24h": float(item.get("total_volume") or 0.0),
                "tags": ["proof-of-work"],
            })
        return out
    except requests.RequestException as exc:
        logging.warning("CoinGecko PoW недоступен: %s", exc)
        return []


def score_pow_candidate(item: dict[str, Any]) -> dict[str, Any]:
    score = 40.0
    signals: list[str] = []

    if item["source"] == "minerstat":
        score += 30.0
        signals.append(f"алгоритм {item['algorithm']} подтверждён")
    elif item["source"] == "cmc_pow":
        score += 15.0
        signals.append("тег mineable/pow в CMC")
    else:
        score += 10.0
        signals.append("категория PoW в CoinGecko")

    price = item.get("price") or 0.0
    vol = item.get("volume_24h") or 0.0
    if price > 0:
        score += 10.0
        signals.append("есть цена")
    if vol >= 1_000_000:
        score += 15.0
        signals.append(f"объём {fmt_money(vol)}")
    elif vol >= 50_000:
        score += 8.0
        signals.append(f"объём {fmt_money(vol)}")

    score_val = round(min(100.0, score), 1)
    status = "🟢 ЦЕЛЬ" if score_val >= 75 else "🟡 НАБЛЮДЕНИЕ"

    return {
        "status": status,
        "symbol": item["symbol"],
        "hardware": item["hardware"],
        "algorithm": item["algorithm"],
        "price": price,
        "volume_24h": vol,
        "score": score_val,
        "notes": ", ".join(signals) or "PoW-кандидат",
    }


def send_telegram(text: str) -> None:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    for cid in [c.strip() for c in TELEGRAM_CHAT_ID.split(",") if c.strip()]:
        try:
            resp = session.post(
                url,
                json={"chat_id": cid, "text": text[:3950], "parse_mode": "HTML", "disable_web_page_preview": True},
                timeout=REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
        except requests.RequestException as exc:
            logging.error("Ошибка Telegram для %s: %s", cid, exc)


def main() -> None:
    now = datetime.now(timezone.utc)
    now_str = now.strftime("%Y-%m-%d %H:%M UTC")

    ms_items = fetch_minerstat_pow()
    cmc_checked, cmc_items = fetch_cmc_pow_only(250)
    cg_items = fetch_coingecko_pow_fallback(100) if not ms_items else []

    by_symbol: dict[str, dict[str, Any]] = {}
    for row in ms_items + cmc_items + cg_items:
        sym = row["symbol"]
        if sym not in by_symbol:
            by_symbol[sym] = row

    final_items = [score_pow_candidate(v) for v in by_symbol.values()]
    final_items.sort(key=lambda x: x["score"], reverse=True)
    final_items = final_items[:15]

    out_dir = Path("reports")
    out_dir.mkdir(exist_ok=True)

    payload = {
        "generated_at": now_str,
        "strategy": "Strict PoW Radar (GPU / CPU / ASIC only)",
        "counts": {
            "minerstat": len(ms_items),
            "coingecko_pow": len(cg_items),
            "cmc_checked": cmc_checked,
            "cmc_pow_matched": len(cmc_items),
            "final": len(final_items),
        },
        "items": final_items,
    }
    (out_dir / "scout_latest.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    md_lines = [
        f"## 🕵️ Агент 007 — разведка майнинга ({now_str})",
        "- **Фильтр:** только подтверждённые PoW-монеты (GPU / CPU / ASIC), токены и акции без PoW исключены.",
        f"- **Счётчики:** minerstat={len(ms_items)} | cmc_pow={len(cmc_items)} (из {cmc_checked}) | cg_pow={len(cg_items)} | final={len(final_items)}",
        "",
    ]
    if not final_items:
        md_lines.append("> ⚠️ Подтверждённых монет для майнинга (GPU/CPU/ASIC) в этом прогоне не найдено.")
    else:
        md_lines += [
            "| Статус | Тикер | Железо | Алгоритм | Цена | Объём 24ч | Балл | Сигналы |",
            "| --- | --- | --- | --- | ---: | ---: | ---: | --- |",
        ]
        for r in final_items:
            md_lines.append(
                f"| {r['status']} | **{r['symbol']}** | {r['hardware']} | {r['algorithm']} "
                f"| {fmt_price(r['price'])} | {fmt_money(r['volume_24h'])} | {r['score']} | {r['notes']} |"
            )

    md_text = "\n".join(md_lines) + "\n"
    (out_dir / "scout_latest.md").write_text(md_text, encoding="utf-8")

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write("\n" + md_text)

    if final_items:
        tg_lines = [f"🕵️ <b>PoW-разведка ({html.escape(now_str)})</b>"]
        for r in final_items[:10]:
            tg_lines.append(
                f"• {html.escape(r['status'])} <b>{html.escape(r['symbol'])}</b> "
                f"[{html.escape(r['hardware'])} / {html.escape(r['algorithm'])}] · {fmt_price
