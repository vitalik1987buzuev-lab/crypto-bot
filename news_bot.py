import os
import html
import logging
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime
import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

RSS_FEEDS = [
    ("Cointelegraph", "https://cointelegraph.com/rss"),
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Decrypt", "https://decrypt.co/feed")
]

REQUEST_TIMEOUT = 15

# Маскируемся под обычный браузер, чтобы сайты не блокировали парсер
session = requests.Session()
session.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
})


def clean_url(raw_url: str) -> str:
    """Убирает лишние пробелы и UTM-метки из ссылки"""
    url = raw_url.strip()
    parsed = urllib.parse.urlsplit(url)
    # Отбрасываем query-параметры (utm_source и т.д.), оставляя чистый путь
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def get_news(limit_per_feed: int = 2) -> list:
    news_items = []
    for source_name, url in RSS_FEEDS:
        try:
            response = session.get(url, timeout=REQUEST_TIMEOUT)
            response.raise_for_status()

            root = ET.fromstring(response.content)
            for item in root.findall(".//item")[:limit_per_feed]:
                raw_title = item.findtext("title")
                raw_link = item.findtext("link")

                if raw_title and raw_link:
                    # Превращаем HTML-сущности вроде &#39; в обычные символы, затем чистим пробелы
                    decoded_title = html.unescape(raw_title).strip()
                    cleaned_link = clean_url(raw_link)

                    news_items.append({
                        "source": source_name,
                        "title": decoded_title,
                        "link": cleaned_link
                    })
        except ET.ParseError as e:
            logging.error(f"Ошибка разбора XML от {source_name}: {e}")
        except requests.RequestException as e:
            logging.error(f"Ошибка загрузки RSS {source_name}: {e}")

    return news_items


def send_msg(text: str) -> None:
    """Отправляет сообщение всем ID из списка"""
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        logging.error("Не заданы TELEGRAM_TOKEN или TELEGRAM_CHAT_ID!")
        return

    chat_ids = [cid.strip() for cid in TELEGRAM_CHAT_ID.split(",") if cid.strip()]
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"

    for chat_id in chat_ids:
        try:
            payload = {
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True
            }
            resp = session.post(url, json=payload, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
            logging.info(f"Дайджест отправлен в чат {chat_id}")
        except requests.RequestException as e:
            logging.error(f"Ошибка отправки для {chat_id}: {e}")


def main():
    logging.info("Сбор свежих крипто-новостей...")
    news = get_news(limit_per_feed=2)
    now_str = datetime.now().strftime("%d.%m %H:%M")

    if news:
        lines = [f"📰 <b>НОВОСТНОЙ ВЕСТНИК</b> 📰\n📅 {now_str}\n"]

        for n in news:
            encoded_link = urllib.parse.quote(n["link"], safe="")
            yandex_link = f"https://translate.yandex.ru/translate?url={encoded_link}&lang=en-ru"

            short_title = n["title"][:120] + "..." if len(n["title"]) > 120 else n["title"]
            # Безопасно экранируем символы &, <, > для Telegram HTML
            safe_title = html.escape(short_title)
            safe_source = html.escape(n["source"])

            lines.append(f"🌍 <b>[{safe_source}]</b> <a href=\"{yandex_link}\">{safe_title}</a>\n")

        lines.append("💡 <i>Нажмите на заголовок, чтобы открыть перевод на русский.</i>")
        send_msg("\n".join(lines))
    else:
        send_msg(f"📰 <b>НОВОСТНОЙ ВЕСТНИК</b> ({now_str})\nСвежих новостей пока нет.")


if __name__ == "__main__":
    main()
