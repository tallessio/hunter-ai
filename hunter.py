"""Hunter AI v0.1: read-only discovery of public lead candidates."""
import argparse
import csv
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

QUERIES = [
    "ищу рилсмейкера", "нужен рилсмейкер", "ищу рилс продюсера",
    "ищу reels продюсера", "ищем контент продюсера", "ищу контент продюсера",
    "посоветуйте рилсмейкера", "ищу сценариста reels", "ищу команду reels",
    "не знаю что снимать reels", "рилс нет просмотров",
]
HASHTAGS = ["ищурилсмейкера", "нуженрилсмейкер", "ищуконтентмейкера",
            "вакансиярилсмейкер", "ищусценариста"]
ROLE = r"рилс|рилз|рилмейкер|reels|контент|сценарист|smm|смм"
BUY = r"ищ[уе]м?|нуж[еа]н|нужн[аыо]|требуется|посоветуй|порекомендуй|вакансия|нанять|делегир"
SELL = r"ищу\s+(?:работу|клиентов|заказы|проект)|(?:возьму|беру)\s+(?:клиент|проект)|предлагаю\s+(?:свои\s+)?услуги|я\s+(?:рилсмейкер|рилс[- ]продюсер)"
PAIN = r"нет\s+(?:просмотров|заявок|идей)|не\s+(?:знаю|знаем|понимаю|понимаем)\s+что\s+снимать|не\s+(?:набирают|заходят)"

def get(base, path, token, **params):
    url = base.rstrip("/") + "/" + path.lstrip("/") + "?" + urlencode(params)
    try:
        with urlopen(Request(url, headers={"Authorization": "Bearer " + token}), timeout=30) as resp:
            obj = json.load(resp)
    except HTTPError as exc:
        raise RuntimeError(f"API HTTP {exc.code}; check permissions and token") from None
    except URLError:
        raise RuntimeError("API connection failed") from None
    if "error" in obj:
        raise RuntimeError("API returned an error")
    return obj

def threads(hours):
    token = os.environ["THREADS_ACCESS_TOKEN"]
    since = int((datetime.now(timezone.utc)-timedelta(hours=hours)).timestamp())
    for q in QUERIES:
        result = get("https://graph.threads.net/v1.0", "keyword_search", token,
                     q=q, search_type="RECENT", since=since, limit=25,
                     fields="id,text,permalink,timestamp")
        for post in result.get("data", []):
            yield dict(post, platform="Threads")

def instagram():
    token = os.environ["IG_ACCESS_TOKEN"]
    user = os.environ["IG_USER_ID"]
    version = os.environ["META_GRAPH_VERSION"]
    if not re.fullmatch(r"v\d+\.\d+", version):
        raise ValueError("Invalid META_GRAPH_VERSION")
    base = "https://graph.facebook.com/" + version
    for tag in HASHTAGS:
        result = get(base, "ig_hashtag_search", token, user_id=user, q=tag)
        for item in result.get("data", []):
            media = get(base, item["id"] + "/recent_media", token, user_id=user,
                        fields="id,caption,permalink,timestamp", limit=20)
            for post in media.get("data", []):
                yield dict(post, platform="Instagram", text=post.get("caption", ""))

def qualify(post, hours=48, now=None):
    text = " ".join((post.get("text") or "").split())
    lower = text.lower().replace("ё", "е")
    if not re.search(ROLE, lower) or re.search(SELL, lower):
        return None
    if re.search(BUY, lower):
        score, kind = 85, "Прямая потребность — проверить"
        reply = "Здравствуйте! Занимаюсь продюсированием Reels под ключ. Подскажите, вам нужен специалист на отдельные задачи или команда, которая возьмёт контент целиком?"
    elif re.search(PAIN, lower):
        score, kind = 55, "Возможная потребность"
        reply = "Подскажите, что сейчас сложнее всего с Reels: придумать идеи, организовать съёмку или получить результат от роликов?"
    else:
        return None
    try:
        stamp = datetime.fromisoformat(post["timestamp"].replace("Z", "+00:00"))
        age = (now or datetime.now(timezone.utc)) - stamp
        if age < timedelta(minutes=-5) or age > timedelta(hours=hours):
            return None
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    link = post.get("permalink", "")
    parsed = urlsplit(link)
    if parsed.scheme != "https" or parsed.hostname not in {"threads.net","www.threads.net","threads.com","www.threads.com","instagram.com","www.instagram.com"}:
        return None
    return {"platform": post["platform"], "url": link, "date": post["timestamp"],
            "score": score, "type": kind, "text": text[:1500], "draft": reply,
            "status": "Проверить вручную"}

def safe_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=["threads","instagram","demo"], default="demo")
    parser.add_argument("--hours", type=int, default=48, choices=range(1,169), metavar="1-168")
    args = parser.parse_args()
    if args.source == "demo":
        now = datetime.now(timezone.utc).isoformat()
        posts = [{"platform":"Threads","permalink":"https://www.threads.com/@example/post/demo",
                  "timestamp":now,"text":"Ищу рилсмейкера для бизнеса"}]
    elif args.source == "threads":
        posts = threads(args.hours)
    else:
        posts = instagram()
    rows = {}
    for post in posts:
        row = qualify(post, args.hours)
        if row:
            rows[row["url"]] = row
    target = Path("output") / ("demo.csv" if args.source == "demo" else args.source + ".csv")
    target.parent.mkdir(exist_ok=True)
    fields = ["platform","url","date","score","type","text","draft","status"]
    with target.open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        for row in sorted(rows.values(), key=lambda r: (r["score"], r["date"]), reverse=True):
            writer.writerow({k:safe_cell(v) for k,v in row.items()})
    print(f"{len(rows)} candidates saved to {target}")

if __name__ == "__main__":
    main()
