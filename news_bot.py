import requests
import warnings
import os
import xml.etree.ElementTree as ET
from datetime import datetime

warnings.filterwarnings('ignore')

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

# Список RSS-лент (источники новостей)
RSS_FEEDS = [
    "https://cointelegraph.com/rss",
    "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "https://decrypt.co/feed"
]

def get_news():
    news_items = []
    for url in RSS_FEEDS:
        try:
            response = requests.get(url, timeout=10)
            root = ET.fromstring(response.content)
            # Берем первые 3 новости с каждого источника
            for item in root.findall('.//item')[:3]:
                title = item.findtext('title')
                link = item.findtext('link')
                if title:
                    news_items.append({"title": title, "link": link})
        except Exception as e:
            print(f"Ошибка чтения {url}: {e}")
    return news_items

def send_telegram_message(text):
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        payload = {"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"}
        requests.post(url, json=payload)
    except Exception as e:
        print(f"Ошибка отправки: {e}")

# --- ОСНОВНАЯ ПРОГРАММА ---
print("Сбор новостей...")
news = get_news()

if news:
    message = f"📰 <b>Новостной Дайджест</b>\n"
    message += f"📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
    for n in news:
        # Ограничиваем длину заголовка
        message += f"• <a href='{n['link']}'>{n['title'][:100]}</a>\n\n"
    message += "⚠️ <i>Не является финансовой рекомендацией.</i>"
    send_telegram_message(message)
else:
    send_telegram_message("📰 Новостей пока нет.")
