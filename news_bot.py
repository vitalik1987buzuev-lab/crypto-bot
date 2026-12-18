import os
import re
import json
import html
import logging
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
LIMIT_PER_FEED = int(os.environ.get("NEWS_LIMIT_PER_FEED", "6"))
MAX_REPORT_ITEMS = int(os.environ.get("NEWS_MAX_ITEMS", "10"))
REQUEST_TIMEOUT = 15

RSS_FEEDS = [
    ("Cointelegraph", "https://cointelegraph.com/rss"),
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Decrypt", "https://decrypt.co/feed"),
]

HIGH_IMPACT_KEYWORDS = {
    "sec": 3, "etf": 3, "fed": 3, "rate": 2, "inflation": 2, "regulation": 3,
    "hack": 4, "exploit": 4, "drain": 4, "breach": 4, "lawsuit": 3,
    "bitcoin": 2, "ethereum": 2, "solana": 2, "approval": 3, "reserve": 2,
}

RISK_WORDS = re.compile(r"\b(hack|hacked|exploit|drained|breach|scam|phishing|halt|suspend|indicted)\b", re.I)

session = requests.Session()
session.headers.update({
    "User-Agent": "crypto-bot-news/2.0 (+https://github.com/vitalik1987buzuev-lab/crypto-bot)",
    "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
})


def clean_url(raw_url: str) -> str:
    url = raw_url.strip()
    parsed = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def score_headline(title: str, summary: str) -> tuple[int, str]:
    text = f"{title} {summary}".lower()
    score = 0
    for kw, weight in HIGH_IMPACT_KEYWORDS.items():
        if re.search(rf"\b{re.escape(kw)}\b", text):
            score += weight
    tag = "RISK" if RISK_WORDS.search(text) else ("HIGH" if score >= 5 else "NORMAL")
    return score, tag


def extract_items_from_xml(source_name: str, content: bytes, limit: int) -> list[dict]:
    root = ET.fromstring(content)
    items = []

    # RSS 2.0
    rss_items = root.findall(".//item")
    if rss_items:
        for el in rss_items[:limit]:
            title = (el.findtext("title") or "").strip()
            link = (el.findtext("link") or "").strip()
            desc = (el.findtext("description") or "").strip()
            pub_date = (el.findtext("pubDate") or "").strip()
            if title and link:
                items.append((title, link, desc, pub_date))
        return items

    # Atom fallback
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    for entry in root.findall(".//atom:entry", ns)[:limit]:
        title = (entry.findtext("atom:title", "", ns) or "").strip()
        desc = (entry.findtext("atom:summary", "", ns) or "").strip()
        updated = (entry.findtext("atom:updated", "", ns) or "").strip()
        link_el = entry.find("atom:link", ns)
        link = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
        if title and link:
            items.append((title, link, desc, updated))
    return items


def load_seen_urls(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return set(data if isinstance(data, list) else [])
    except Exception:
        return set()


def save_seen_urls(path: Path, urls: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    trimmed = sorted(urls)[-1000:]
    path.write_text(json.dumps(trimmed, ensure_ascii=False, indent=2), encoding="utf-8")


def get_news(seen_urls: set[str], limit_per_feed: int = 6) -> list[dict]:
    collected = []
    batch_links = set()

    for source_name, url in RSS_FEEDS:
        try:
            resp = session.get(url, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
            raw_items = extract_items_from_xml(source_name, resp.content, limit_per_feed)

            for raw_title, raw_link, raw_desc, pub_date in raw_items:
                cleaned_link = clean_url(raw_link)
                if cleaned_link in seen_urls or cleaned_link in batch_links:
                    continue
                batch_links.add(cleaned_link)

                title = html.unescape(re.sub(r"\s+", " ", raw_title)).strip()
                desc = html.unescape(re.sub(r"<[^>]+>", " ", raw_desc))
                desc = re.sub(r"\s+", " ", desc).strip()
                impact, tag = score_headline(title, desc)

                collected.append({
                    "source": source_name,
                    "title": title,
                    "link": cleaned_link,
                    "pub_date": pub_date,
                    "impact": impact,
                    "tag": tag,
                })
        except ET.ParseError as e:
            logging.error(f"Ошибка XML {source_name}: {e}")
        except requests.RequestException as e:
            logging.error(f"Ошибка RSS {source_name}: {e}")

    collected.sort(key=lambda x: (x["tag"] == "RISK", x["impact"]), reverse=True)
    return collected[:MAX_REPORT_ITEMS]


def write_reports(now_utc: str, news: list[dict]) -> None:
    out_dir = Path("reports")
    out_dir.mkdir(exist_ok=True)

    (out_dir / "news_latest.json").write_text(
        json.dumps({"generated_at": now_utc, "items": news}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    lines = [
        f"# Crypto News Digest ({now_utc})",
        "",
        "| Tag | Impact | Source | Headline |",
        "|---|---:|---|---|",
    ]
    for n in news:
        encoded = urllib.parse.quote(n["link"], safe="")
        tr_url = f"https://translate.yandex.ru/translate?url={encoded}&lang=en-ru"
        safe_title = n["title"].replace("|", "\\|")
        lines.append(f"| `{n['tag']}` | {n['impact']} | {n['source']} | [{safe_title}]({tr_url}) |")

    md = "\n".join(lines) + "\n"
    (out_dir / "news_latest.md").write_text(md, encoding="utf-8")

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(md)


def send_msg_chunks(text: str) -> None:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        logging.info("Telegram не задан — пропускаем отправку.")
        return

    chat_ids = [c.strip() for c in TELEGRAM_CHAT_ID.split(",") if c.strip()]
    chunks = [text[i:i + 3800] for i in range(0, len(text), 3800)]
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"

    for cid in chat_ids:
        for ch in chunks:
            try:
                resp = session.post(
                    url,
                    json={
                        "chat_id": cid,
                        "text": ch,
                        "parse_mode": "HTML",
                        "disable_web_page_preview": True,
                    },
                    timeout=REQUEST_TIMEOUT,
                )
                resp.raise_for_status()
            except requests.RequestException as e:
                logging.error(f"Ошибка Telegram ({cid}): {e}")


def main() -> None:
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    seen_path = Path("reports/news_seen.json")
    seen_urls = load_seen_urls(seen_path)

    news = get_news(seen_urls=seen_urls, limit_per_feed=LIMIT_PER_FEED)
    write_reports(now_utc, news)

    if news:
        lines = [f"📰 <b>НОВОСТНОЙ ВЕСТНИК</b> ({html.escape(now_utc)})\n"]
        for n in news:
            encoded = urllib.parse.quote(n["link"], safe="")
            tr_link = f"https://translate.yandex.ru/translate?url={encoded}&lang=en-ru"
            short_title = n["title"][:120] + "..." if len(n["title"]) > 120 else n["title"]
            badge = "🚨 " if n["tag"] == "RISK" else ("⚡ " if n["tag"] == "HIGH" else "")
            lines.append(
                f"{badge}<b>[{html.escape(n['source'])}]</b> "
                f"<a href=\"{tr_link}\">{html.escape(short_title)}</a>"
            )
        lines.append("\n💡 <i>Нажмите на заголовок для перевода (EN→RU).</i>")
        send_msg_chunks("\n".join(lines))

        seen_urls.update(n["link"] for n in news)
        save_seen_urls(seen_path, seen_urls)
    else:
        logging.info("Новых неповторяющихся новостей нет.")


if __name__ == "__main__":
    main()
