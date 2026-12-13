import requests
import warnings
import os
import xml.etree.ElementTree as ET
from datetime import datetime
from deep_translator import GoogleTranslator

warnings.filterwarnings('ignore')

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

# Список RSS-лент
RSS_FEEDS = [
    "https://cointelegraph.com/rss",
    "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "https://decrypt.co/feed"
]

def translate_text(text):
    """Переводит текст на русский язык"""
    try:
        # Ограничиваем длину текста для перевода (лимит Google)
        text_to_translate = text[:4000] 
        translated = GoogleTranslator(source='auto', target='ru').translate(text_to_translate)
        return translated
    except Exception as e:
        print(f"Ошибка перевода: {e}")
        return text # Если не удалось перевести, возвращаем оригинал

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
                    # Переводим заголовок на русский
                    print(f"Перевод: {title[:30]}...")
                    translated_title = translate_text(title)
                    news_items.append({"title": translated_title, "link": link})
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
print("Сбор и перевод новостей...")
news = get_news()

if news:
    message = f"📰 <b>Новостной Дайджест (RU)</b>\n"
    message += f"📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
    for n in news:
        message += f"• <a href='{n['link']}'>{n['title'][:150]}</a>\n\n"
    message += "⚠️ <i>Не является финансовой рекомендацией.</i>"
    send_telegram_message(message)
else:
    send_telegram_message("📰 Новостей пока нет.")
