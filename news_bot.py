import requests
import warnings
import os
import xml.etree.ElementTree as ET
from datetime import datetime
import urllib.parse

warnings.filterwarnings('ignore')

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

RSS_FEEDS = ["https://cointelegraph.com/rss", "https://www.coindesk.com/arc/outboundfeeds/rss/", "https://decrypt.co/feed"]

def get_news():
    news_items = []
    for url in RSS_FEEDS:
        try:
            response = requests.get(url, timeout=10)
            root = ET.fromstring(response.content)
            for item in root.findall('.//item')[:2]:
                title = item.findtext('title')
                link = item.findtext('link')
                if title and link:
                    news_items.append({"title": title, "link": link})
        except Exception as e:
            print(f"Ошибка чтения {url}: {e}")
    return news_items

def send_msg(text):
    """Отправляет сообщение всем ID из списка"""
    chat_ids = TELEGRAM_CHAT_ID.split(",")
    for chat_id in chat_ids:
        try:
            payload = {"chat_id": chat_id.strip(), "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
            requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", json=payload)
        except Exception as e:
            print(f"Ошибка отправки для {chat_id}: {e}")

# --- ОСНОВНАЯ ПРОГРАММА ---
news = get_news()
if news:
    message = f"📰 <b>НОВОСТНОЙ ВЕСТНИК</b> 📰\n📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
    for n in news:
        encoded_link = urllib.parse.quote(n['link'])
        yandex_link = f"https://translate.yandex.ru/translate?url={encoded_link}&lang=en-ru"
        short_title = n['title'][:120] + "..." if len(n['title']) > 120 else n['title']
        message += f"🌍 <a href='{yandex_link}'>{short_title}</a>\n\n"
    message += "💡 <i>Нажмите на заголовок, чтобы открыть перевод на русский.</i>"
    send_msg(message)
else:
    send_msg("📰 <b>НОВОСТНОЙ ВЕСТНИК</b>\nСвежих новостей пока нет.")
