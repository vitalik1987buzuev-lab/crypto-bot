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
            # Берем по 2 новости с каждого источника
            for item in root.findall('.//item')[:2]:
                title = item.findtext('title')
                link = item.findtext('link')
                if title and link:
                    news_items.append({"title": title, "link": link})
        except Exception as e:
            print(f"Ошибка чтения {url}: {e}")
    return news_items

def send_msg(text):
    try:
        payload = {"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
        requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", json=payload)
    except Exception:
        pass

# --- ОСНОВНАЯ ПРОГРАММА ---
news = get_news()
if news:
    message = f"📰 <b>НОВОСТНОЙ ВЕСТНИК</b> 📰\n📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
    for n in news:
        # Кодируем ссылку для Яндекс.Переводчика
        # Ссылка ведет на Яндекс.Перевод, который откроет переведенную версию страницы
        encoded_link = urllib.parse.quote(n['link'])
        yandex_link = f"https://translate.yandex.ru/translate?url={encoded_link}&lang=en-ru"
        
        message += f"🌍 <a href='{yandex_link}'>{n['title'][:150]}</a>\n\n"
    message += "💡 <i>Нажмите на заголовок, чтобы открыть перевод на русский.</i>"
    send_msg(message)
else:
    send_msg("📰 <b>НОВОСТНОЙ ВЕСТНИК</b>\nСвежих новостей пока нет.")
