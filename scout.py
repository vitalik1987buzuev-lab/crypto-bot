import requests
import warnings
import os
from datetime import datetime
import websocket
import json
import threading
import time

warnings.filterwarnings('ignore')

# --- НАСТРОЙКИ ---
CMC_API_KEY = os.environ.get("CMC_API_KEY")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

headers = {"X-CMC_PRO_API_KEY": CMC_API_KEY}
MIN_LIQUIDITY_USD = 5000 

# Хранилище для найденных сигналов (чтобы не спамить)
found_signals = []

def send_telegram_message(text):
    try:
        requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", json={"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"})
    except Exception:
        pass

# --- 1. ИСТОЧНИК: GATE.IO (WebSocket для новых листингов) ---
def on_message(ws, message):
    data = json.loads(message)
    if data.get("event") == "update":
        result = data.get("result", {})
        # Проверяем, что это листинг
        if "origin_url" in result:
            print(f"🔥 Новый листинг на Gate.io: {result}")
            # Здесь можно добавить логику проверки и отправки

def on_error(ws, error):
    print(f"Ошибка WebSocket Gate.io: {error}")

def on_close(ws, close_status_code, close_msg):
    print("Соединение с Gate.io закрыто")

def on_open(ws):
    # Подписываемся на канал листингов
    ws.send(json.dumps({
        "time": int(time.time()),
        "channel": "announcement.summary_listing",
        "event": "subscribe",
        "payload": ["en"]
    }))
    print("✅ Подписка на Gate.io активна")

def start_gate_websocket():
    websocket.enableTrace(False)
    ws = websocket.WebSocketApp("wss://api.gateio.ws/ws/v4/ann",
                              on_open=on_open,
                              on_message=on_message,
                              on_error=on_error,
                              on_close=on_close)
    # Запускаем в отдельном потоке, чтобы не блокировать основной скрипт
    wst = threading.Thread(target=ws.run_forever)
    wst.daemon = True
    wst.start()

# --- 2. ИСТОЧНИК: COINPAPRIKA (Резервные цены) ---
def get_price_coinpaprika(symbol):
    try:
        # Поиск ID монеты по тикеру
        search_url = f"https://api.coinpaprika.com/v1/search?q={symbol}&c=currencies&limit=1"
        search_resp = requests.get(search_url, timeout=10)
        if search_resp.status_code == 200:
            currencies = search_resp.json().get("currencies", [])
            if currencies:
                coin_id = currencies[0]["id"]
                # Получаем цену
                ticker_url = f"https://api.coinpaprika.com/v1/tickers/{coin_id}"
                ticker_resp = requests.get(ticker_url, timeout=10)
                if ticker_resp.status_code == 200:
                    data = ticker_resp.json()
                    return data.get("quotes", {}).get("USD", {}).get("price")
        return None
    except Exception:
        return None

# --- 3. ИСТОЧНИК: COINGECKO (Проверка цен) ---
def get_price_coingecko(symbol):
    try:
        # Используем Keyless API (лимит 5 запросов/мин)
        url = f"https://api.coingecko.com/api/v3/simple/price?ids={symbol.lower()}&vs_currencies=usd"
        response = requests.get(url, timeout=10)
        if response.status_code == 200:
            data = response.json()
            if symbol.lower() in data:
                return data[symbol.lower()]["usd"]
        return None
    except Exception:
        return None

# --- 4. ИСТОЧНИК: MININGPOOLSTATS (Парсинг для проверки майнинга) ---
def check_mining_poolstats(symbol):
    try:
        # Парсим главную страницу и ищем тикер
        # (Это ненадежно, но лучше чем ничего)
        response = requests.get("https://miningpoolstats.stream/", timeout=10)
        if response.status_code == 200:
            # Простой поиск тикера в HTML (может давать ложные срабатывания)
            if f">{symbol}<" in response.text or f"/{symbol}/" in response.text:
                return True
        return False
    except Exception:
        return False

# --- ОСНОВНАЯ ПРОГРАММА ---
print("🕵️‍♂️ Агент 007: Активация всех источников...")

# Запускаем WebSocket для Gate.io в фоне
start_gate_websocket()

# Ждем немного, чтобы WebSocket успел подключиться
time.sleep(2)

# Тестовый поиск (можно заменить на логику из CMC)
test_symbols = ["BTC", "ETH", "SOL", "JST"]

alerts = []
for symbol in test_symbols:
    print(f"Проверка {symbol}...")
    
    # Пробуем получить цену из разных источников
    price_cp = get_price_coinpaprika(symbol)
    price_cg = get_price_coingecko(symbol)
    
    # Выбираем цену (приоритет CoinPaprika, если есть)
    price = price_cp or price_cg or "N/A"
    
    # Проверяем майнинг
    is_mining = check_mining_poolstats(symbol)
    
    if is_mining:
        alerts.append(f"🪙 <b>{symbol}</b>\n   💰 Цена: ${price}\n   ⛏️ Майнинг: Да\n   📊 CoinPaprika: {price_cp}\n   📊 CoinGecko: {price_cg}\n")

if alerts:
    message = f"🕵️‍♂️ <b>Донесение Агента 007</b>\n📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n" + "\n".join(alerts)
    send_telegram_message(message)
else:
    send_telegram_message("🕵️‍♂️ <b>Агент 007</b>\nСэр, новых майнинговых монет с ликвидностью не обнаружено. Продолжаю наблюдение.")

# Держим WebSocket активным (если запускаете вручную, можно убрать)
# time.sleep(60)
