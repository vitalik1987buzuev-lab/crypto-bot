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

def translate_text(text):
    """Перевод через бесплатный API MyMemory (без ключей)"""
    try:
        # Кодируем текст для URL
        encoded_text = urllib.parse.quote(text[:500]) 
        url = f"https://api.mymemory.translated.net/get?q={encoded_text}&langpair=en|ru"
        
        response = requests.get(url, timeout=10)
        if response.status_code == 200:
            data = response.json()
            translated = data.get("responseData", {}).get("translatedText")
            if translated:
                return translated
        return text
    except Exception as e:
        print(f"Ошибка перевода: {e}")
        return text

def get_news():
    news_items = []
    for url in RSS_FEEDS:
        try:
            root = ET.fromstring(requests.get(url, timeout=10).content)
            for item in root.findall('.//item')[:2]:
                title = item.findtext('title')
                link = item.findtext('link')
                if title:
                    print(f"Перевод: {title[:30]}...")
                    news_items.append({"title": translate_text(title), "link": link})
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
        message += f"🌍 <a href='{n['link']}'>{n['title'][:150]}</a>\n\n"
    message += "⚠️ <i>Будьте в курсе событий!</i>"
    send_msg(message)
else:
    send_msg("📰 <b>НОВОСТНОЙ ВЕСТНИК</b>\nСвежих новостей пока нет.")
