"""Collect recent headlines for BRICS members from GDELT into news.json."""
import json
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

COUNTRIES = ["Brazil", "Russia", "India", "China", "South Africa", "Egypt",
             "Ethiopia", "Indonesia", "Iran", "Saudi Arabia",
             "United Arab Emirates"]

# Edit these keywords to change how headlines are sorted.
# A trailing * matches any ending (sanction* matches sanctions).
TOPICS = {
    "Sanctions": ["sanction*", "embargo*", "blacklist*"],
    "Conflict": ["war", "attack*", "strike*", "military", "troops", "clash*", "missile*"],
    "Cyber": ["cyber*", "hack*", "phishing", "ransomware", "data breach*"],
    "Climate": ["drought*", "flood*", "climate", "cyclone*", "heatwave*", "wildfire*"],
    "Economic": ["economy", "inflation", "tariff*", "trade", "central bank", "gdp", "currency", "debt"],
    "Political": ["election*", "protest*", "parliament", "president", "coalition*", "government", "minister*"],
}


def pattern(words):
    parts = [re.escape(w[:-1]) + r"\w*" if w.endswith("*") else re.escape(w) for w in words]
    return re.compile(r"\b(" + "|".join(parts) + r")\b", re.IGNORECASE)


PATTERNS = {topic: pattern(words) for topic, words in TOPICS.items()}
OUTPUT = Path("news.json")


def fetch(country):
    params = urllib.parse.urlencode({
        "query": f'"{country}" sourcelang:english',
        "mode": "artlist",
        "format": "json",
        "maxrecords": 75,
        "timespan": "24h",
        "sort": "datedesc",
    })
    url = "https://api.gdeltproject.org/api/v2/doc/doc?" + params
    with urllib.request.urlopen(url, timeout=60) as response:
        return json.load(response).get("articles", [])


def tidy(country, raw):
    articles, seen = [], set()
    for item in raw:
        title = item.get("title", "").strip()
        topic = next((t for t, p in PATTERNS.items() if p.search(title)), None)
        if not topic or title.lower() in seen:
            continue
        seen.add(title.lower())
        published = datetime.strptime(item["seendate"], "%Y%m%dT%H%M%SZ")
        articles.append({
            "country": country,
            "topic": topic,
            "title": title,
            "url": item["url"],
            "source": item.get("domain", ""),
            "published": published.replace(tzinfo=timezone.utc).isoformat(),
        })
    return articles[:20]


def main():
    old = json.loads(OUTPUT.read_text()) if OUTPUT.exists() else {}
    countries = old.get("countries", {})
    succeeded = 0

    for country in COUNTRIES:
        try:
            articles = tidy(country, fetch(country))
            countries[country] = {
                "updated": datetime.now(timezone.utc).isoformat(),
                "articles": articles,
            }
            succeeded += 1
            print(f"{country}: {len(articles)} articles")
        except Exception as error:  # keep the previous articles
            print(f"{country}: failed ({error})")
        time.sleep(10)  # GDELT limits request frequency

    if not succeeded:
        raise SystemExit("No country could be updated.")

    OUTPUT.write_text(json.dumps({
        "attribution": "Source: The GDELT Project (https://www.gdeltproject.org/)",
        "countries": countries,
    }, indent=2))


if __name__ == "__main__":
    main()
