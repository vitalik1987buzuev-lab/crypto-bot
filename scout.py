import os
import html
import logging
import requests
from datetime import datetime

# Настройка логирования вместо подавления всех ошибок
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

# --- НАСТРОЙКИ ---
CMC_API_KEY = os.environ.get("CMC_API_KEY")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

MIN_LIQUIDITY_USD = 5000
REQUEST_TIMEOUT = 15

# Используем сессию для переиспользования TCP-соединений (ускоряет работу)
session = requests.Session()
session.headers.update({"User-Agent": "Agent007-CryptoBot/1.0"})


def format_price(price: float) -> str:
    """Красиво форматирует даже очень дешевые монеты"""
    if price >= 1:
        return f"${price:,.2f}"
    elif price >= 0.0001:
        return f"${price:.6f}"
    return f"${price:.8f}"


def get_hot_coins() -> list:
    if not CMC_API_KEY:
        logging.error("Не задан CMC_API_KEY!")
        return []

    url = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
    # Сортируем по объему торгов за 24ч, чтобы сразу получать активные монеты
    params = {
        "start": "1",
        "limit": "300",
        "convert": "USD",
        "sort": "volume_24h",
        "sort_dir": "desc"
    }
    headers = {"X-CMC_PRO_API_KEY": CMC_API_KEY}

    try:
        resp = session.get(url, headers=headers, params=params, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()

        hot_coins = []
        for coin in data.get("data", []):
            quote = coin.get("quote", {}).get("USD", {})
            mcap = quote.get("market_cap") or 0
            volume = quote.get("volume_24h") or 0
            price = quote.get("price") or 0

            if 1_000_000 < mcap < 100_000_000 and (volume > mcap or volume > 10_000_000):
                hot_coins.append({
                    "symbol": coin["symbol"],
                    "name": coin["name"],
                    "price": price,
                    "volume": volume,
                    "mcap": mcap
                })

        return sorted(hot_coins, key=lambda x: x["volume"], reverse=True)[:10]

    except requests.RequestException as e:
        logging.error(f"Ошибка запроса к CoinMarketCap: {e}")
        return []


def check_mining_info(symbol: str) -> dict | None:
    try:
        resp = session.get(
            f"https://api.minerstat.com/v2/coins?list={symbol}",
            timeout=REQUEST_TIMEOUT
        )
        resp.raise_for_status()
        data = resp.json()

        if data and isinstance(data, list):
            algo = data[0].get("algorithm")
            if algo and algo not in ("N/A", "None"):
                return {"algorithm": algo}
    except requests.RequestException as e:
        logging.warning(f"Ошибка Minerstat для {symbol}: {e}")
    return None


def check_dex_liquidity(symbol: str) -> dict | None:
    try:
        resp = session.get(
            "https://api.dexpaprika.com/search",
            params={"query": symbol},
            timeout=REQUEST_TIMEOUT
        )
        resp.raise_for_status()
        tokens = resp.json().get("tokens", [])

        # Фильтруем только точные совпадения по тикеру, а не первый попавшийся токен
        exact_matches = [
            t for t in tokens
            if t.get("symbol", "").upper() == symbol.upper()
            and (t.get("liquidity_usd") or 0) >= MIN_LIQUIDITY_USD
        ]

        if exact_matches:
            # Берем пул с самой высокой ликвидностью
            best_token = max(exact_matches, key=lambda x: x.get("liquidity_usd", 0))
            return {
                "network": best_token.get("network") or "DEX",
                "liquidity": best_token.get("liquidity_usd", 0)
            }
    except requests.RequestException as e:
        logging.warning(f"Ошибка DexPaprika для {symbol}: {e}")
    return None


def send_msg(text: str) -> None:
    """Отправляет сообщение всем ID из списка"""
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        logging.error("Не заданы TELEGRAM_TOKEN или TELEGRAM_CHAT_ID!")
        return

    chat_ids = [cid.strip() for cid in TELEGRAM_CHAT_ID.split(",") if cid.strip()]
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"

    for chat_id in chat_ids:
        try:
            resp = session.post(
                url,
                json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
                timeout=REQUEST_TIMEOUT
            )
            resp.raise_for_status()
            logging.info(f"Сообщение успешно отправлено в чат {chat_id}")
        except requests.RequestException as e:
            logging.error(f"Ошибка отправки в Telegram для {chat_id}: {e}")


def main():
    logging.info("Запуск сканирования рынка...")
    hot_coins = get_hot_coins()
    alerts = []

    for coin in hot_coins:
        symbol = coin["symbol"]
        mining_info = check_mining_info(symbol)
        if not mining_info:
            continue

        dex_info = check_dex_liquidity(symbol)
        if not dex_info:
            continue

        # Экранируем спецсимволы для безопасности HTML-разметки
        safe_symbol = html.escape(symbol)
        safe_algo = html.escape(str(mining_info["algorithm"]))
        safe_network = html.escape(str(dex_info["network"]))

        alerts.append(
            f"🔍 <b>Цель:</b> {safe_symbol} ({format_price(coin['price'])})\n"
            f"   📊 Объем 24ч: ${coin['volume']:,.0f}\n"
            f"   ⛏️ Алгоритм: {safe_algo}\n"
            f"   💧 Ликвидность: ${dex_info['liquidity']:,.0f} ({safe_network})\n"
        )

    now_str = datetime.now().strftime("%d.%m %H:%M")

    if alerts:
        message = (
            f"🕵️‍♂️ <b>СЕКРЕТНОЕ ДОНЕСЕНИЕ АГЕНТА 007</b> 🕵️‍♂️\n"
            f"📅 {now_str}\n\n"
            f"Сэр, обнаружен приток капитала в майнинговые монеты:\n\n"
            + "\n".join(alerts)
            + "\n⚠️ <i>Проверьте графики перед запуском фермы, сэр!</i>"
        )
        send_msg(message)
    elif hot_coins:
        send_msg(
            f"🕵️‍♂️ <b>АГЕНТ 007</b> ({now_str})\n"
            f"Сэр, всплесков объема на майнинговых монетах не зафиксировано. Продолжаю наблюдение."
        )
    else:
        send_msg(
            f"🕵️‍♂️ <b>АГЕНТ 007</b> ({now_str})\n"
            f"Сэр, на рынке тихо, аномалий не обнаружено."
        )


if __name__ == "__main__":
    main()
