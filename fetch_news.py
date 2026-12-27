"""Collect BRICS headlines from GDELT's 15-minute news files into news.json."""
import csv
import html
import io
import json
import re
import urllib.request
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

COUNTRIES = ["Brazil", "Russia", "India", "China", "South Africa", "Egypt",
             "Ethiopia", "Indonesia", "Iran", "Saudi Arabia",
             "United Arab Emirates"]

# Edit these keywords to change how headlines are sorted.
# A trailing * matches any ending (sanction* matches sanctions).
TOPICS = {
    "Sanctions": ["sanction*", "embargo*", "blacklist*"],
    "Conflict": ["violence", "shooting*", "unrest", "insurgen*", "drone*", "war", "attack*", "strike*", "military", "troops", "clash*", "missile*"],
    "Cyber": ["cyber*", "hack*", "phishing", "ransomware", "data breach*"],
    "Climate": ["drought*", "flood*", "climate", "cyclone*", "heatwave*", "wildfire*"],
    "Economic": ["load shedding", "loadshedding", "rand", "unemployment", "budget", "investment*", "export*", "oil price*", "interest rate*", "economy", "inflation", "tariff*", "trade", "central bank", "gdp", "currency", "debt"],
    "Political": ["cabinet", "corruption", "court", "policy", "diplomat*", "summit", "election*", "protest*", "parliament", "president", "coalition*", "government", "minister*"],
}


def pattern(words):
    parts = [re.escape(w[:-1]) + r"\w*" if w.endswith("*") else re.escape(w) for w in words]
    return re.compile(r"\b(" + "|".join(parts) + r")\b", re.IGNORECASE)


PATTERNS = {topic: pattern(words) for topic, words in TOPICS.items()}
OUTPUT = Path("news.json")
BASE = "http://data.gdeltproject.org/gdeltv2/"
FILES = 12  # 15-minute files to read: the last 3 hours
csv.field_size_limit(10_000_000)

# Words in a headline that link it to a country.
NAMES = {
    "Brazil": ["brazil*"], "Russia": ["russia*"], "India": ["india", "indian", "indians"],
    "China": ["china", "chinese"], "South Africa": ["south africa*", "eskom", "transnet", "ramaphosa", "anc", "johannesburg",
                     "cape town", "durban", "pretoria", "gauteng", "kwazulu*"],
    "Egypt": ["egypt*", "cairo", "suez"],
    "Ethiopia": ["ethiopia*", "addis ababa", "tigray", "amhara", "oromia"],
    "Indonesia": ["indonesia*", "jakarta"],
    "Iran": ["iran", "iranian*"], "Saudi Arabia": ["saudi*"],
    "United Arab Emirates": ["united arab emirates", "uae", "emirati*"],
}
MATCHERS = {country: pattern(words) for country, words in NAMES.items()}


def download(url):
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def file_urls():
    listing = download(BASE + "lastupdate.txt").decode()
    latest = next(line.split()[-1] for line in listing.splitlines()
                  if line.endswith(".gkg.csv.zip"))
    end = datetime.strptime(latest.split("/")[-1][:14], "%Y%m%d%H%M%S")
    return [f"{BASE}{end - timedelta(minutes=15 * i):%Y%m%d%H%M%S}.gkg.csv.zip"
            for i in range(FILES)]


def read_articles(data):
    """Yield an article for each headline that matches a country and topic."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        with archive.open(archive.namelist()[0]) as raw:
            text = io.TextIOWrapper(raw, encoding="utf-8", errors="replace")
            for row in csv.reader(text, delimiter="\t", quoting=csv.QUOTE_NONE):
                if len(row) < 27:
                    continue
                found = re.search(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>", row[26])
                if not found:
                    continue
                title = html.unescape(found.group(1)).strip()
                topic = next((t for t, p in PATTERNS.items() if p.search(title)), None)
                if not topic:
                    continue
                published = datetime.strptime(row[1], "%Y%m%d%H%M%S")
                for country, matcher in MATCHERS.items():
                    if matcher.search(title):
                        yield {
                            "country": country,
                            "topic": topic,
                            "title": title,
                            "url": row[4],
                            "source": row[3],
                            "published": published.replace(tzinfo=timezone.utc).isoformat(),
                        }


def read_allafrica(country, data):
    """Yield articles from an AllAfrica country headline feed."""
    now = datetime.now(timezone.utc).isoformat()
    for item in ET.fromstring(data).iter():
        if item.tag.split("}")[-1] != "item":
            continue
        fields = {child.tag.split("}")[-1]: (child.text or "").strip() for child in item}
        title, link = fields.get("title", ""), fields.get("link", "")
        topic = next((t for t, p in PATTERNS.items() if p.search(title)), None)
        if topic and link:
            yield {"country": country, "topic": topic, "title": title,
                   "url": link, "source": "allAfrica.com", "published": now}


def main():
    old = json.loads(OUTPUT.read_text()) if OUTPUT.exists() else {}
    found, succeeded = [], 0

    for url in file_urls():
        try:
            found.extend(read_articles(download(url)))
            succeeded += 1
        except Exception as error:
            print(f"{url}: failed ({error})")

    if not succeeded:
        raise SystemExit("No news files could be read.")
    print(f"Read {succeeded} of {FILES} files")

    # AllAfrica headlines keep the time they were first collected.
    seen = {a["url"]: a["published"]
            for c in old.get("countries", {}).values() for a in c.get("articles", [])}
    for country, slug in [("South Africa", "southafrica"), ("Egypt", "egypt"),
                          ("Ethiopia", "ethiopia")]:
        url = f"https://allafrica.com/tools/headlines/rdf/{slug}/headlines.rdf"
        try:
            items = list(read_allafrica(country, download(url)))
            for article in items:
                article["published"] = seen.get(article["url"], article["published"])
            found.extend(items)
            print(f"AllAfrica {country}: {len(items)} matching headlines")
        except Exception as error:
            print(f"AllAfrica {country}: failed ({error})")

    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(hours=24)).isoformat()
    countries = {}
    for country in COUNTRIES:
        previous = old.get("countries", {}).get(country, {}).get("articles", [])
        newest = sorted((a for a in found + previous
                         if a["country"] == country and a["published"] >= cutoff),
                        key=lambda a: a["published"], reverse=True)
        unique = {}
        for article in newest:
            unique.setdefault(article["title"].lower(), article)
        articles = list(unique.values())[:200]
        countries[country] = {"updated": now.isoformat(), "articles": articles}
        print(f"{country}: {len(articles)} articles")

    OUTPUT.write_text(json.dumps({
        "attribution": "Source: The GDELT Project (https://www.gdeltproject.org/)",
        "countries": countries,
    }, indent=2))


if __name__ == "__main__":
    main()
