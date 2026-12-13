import requests
import warnings
import os
import xml.etree.ElementTree as ET
from datetime import datetime
from googletrans import Translator

warnings.filterwarnings('ignore')

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

RSS_FEEDS = ["https://cointelegraph.com/rss", "https://www.coindesk.com/arc/outboundfeeds/rss/", "https://decrypt.co/feed"]

# Инициализируем переводчик
translator = Translator()

def translate_text(text):
    try:
        # Пытаемся перевести текст
        result = translator.translate(text, dest='ru')
        return result.text
    except Exception as e:
        print(f"Ошибка перевода: {e}")
        return text # Если не удалось - возвращаем оригинал

def get_news():
    news_items = []
    for url in RSS_FEEDS:
        try:
            response = requests.get(url, timeout=10)
            root = ET.fromstring(response.content)
            for item in root.findall('.//item')[:2]:
                title = item.findtext('title')
                link = item.findtext('link')
                if title:
                    # Переводим заголовок
                    translated_title = translate_text(title)
                    news_items.append({"title": translated_title, "link": link})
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
print("Сбор и перевод новостей через googletrans...")
news = get_news()
if news:
    message = f"📰 <b>НОВОСТНОЙ ВЕСТНИК (RU)</b> 📰\n📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
    for n in news:
        message += f"🌍 <a href='{n['link']}'>{n['title'][:150]}</a>\n\n"
    message += "⚠️ <i>Будьте в курсе событий!</i>"
    send_msg(message)
else:
    send_msg("📰 <b>НОВОСТНОЙ ВЕСТНИК</b>\nСвежих новостей пока нет.")
