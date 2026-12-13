import requests
import warnings
import os
import xml.etree.ElementTree as ET
from datetime import datetime

# Пытаемся импортировать googletrans
try:
    from googletrans import Translator
    HAS_GOOGLETRANS = True
except ImportError:
    HAS_GOOGLETRANS = False

# Пытаемся импортировать deep-translator как запасной вариант
try:
    from deep_translator import GoogleTranslator
    HAS_DEEP_TRANSLATOR = True
except ImportError:
    HAS_DEEP_TRANSLATOR = False

warnings.filterwarnings('ignore')

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

RSS_FEEDS = ["https://cointelegraph.com/rss", "https://www.coindesk.com/arc/outboundfeeds/rss/", "https://decrypt.co/feed"]

def translate_text(text):
    """Пробует перевести текст разными способами"""
    # Способ 1: googletrans (если установлен)
    if HAS_GOOGLETRANS:
        try:
            translator = Translator()
            result = translator.translate(text, dest='ru')
            if result and result.text:
                return result.text
        except Exception as e:
            print(f"googletrans не сработал: {e}")
    
    # Способ 2: deep-translator (если установлен)
    if HAS_DEEP_TRANSLATOR:
        try:
            return GoogleTranslator(source='auto', target='ru').translate(text[:4000])
        except Exception as e:
            print(f"deep-translator не сработал: {e}")
    
    # Если ничего не вышло — возвращаем оригинал
    return text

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
                    print(f"Перевод: {title[:30]}...")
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
print("Сбор и перевод новостей...")
news = get_news()
if news:
    message = f"📰 <b>НОВОСТНОЙ ВЕСТНИК (RU)</b> 📰\n📅 {datetime.now().strftime('%d.%m %H:%M')}\n\n"
    for n in news:
        message += f"🌍 <a href='{n['link']}'>{n['title'][:150]}</a>\n\n"
    message += "⚠️ <i>Будьте в курсе событий!</i>"
    send_msg(message)
else:
    send_msg("📰 <b>НОВОСТНОЙ ВЕСТНИК</b>\nСвежих новостей пока нет.")
