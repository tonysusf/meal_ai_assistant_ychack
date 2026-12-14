"""Refresh the free recipe directory with python -m ui.recipe_index.

Citations only. Keep external content, images and nutrition data on the source
sites. This is separate from the planner's reviewed ingredient and store data.
"""
import json
import re
from html import unescape
from pathlib import Path
from urllib.request import urlopen

OUTPUT = Path(__file__).parent / "static" / "views" / "recipes.json"
MYPLATE = "https://myplate.food/recipes"
PUBLIC = "https://publicdomainrecipes.com/"


def catalog(myplate: str, public: str) -> list[dict]:
    scripts = re.findall(r'<script type="application/ld\+json">(.*?)</script>', myplate, re.S)
    listing = next(obj for obj in map(json.loads, scripts) if obj.get("@type") == "ItemList")
    links = {item["url"]: item["name"] for item in listing["itemListElement"]}
    public_links = re.findall(r'<li data-tags="[^"]*"[^>]*><a href="([^"]+)">([^<]+)</a>', public)
    if len(links) < 1072 or len(public_links) < 447:
        raise ValueError("Incomplete source index. Check for changes before replacing the catalog.")
    links.update({url: unescape(title) for url, title in public_links})
    rows = []
    for url, title in links.items():
        if not title.strip() or not url.startswith((MYPLATE + "/", PUBLIC)):
            raise ValueError(f"Unexpected recipe citation {url}")
        rows.append({"name": title.strip(), "url": url})
    return sorted(rows, key=lambda row: (row["name"].casefold(), row["url"]))


def read(url: str) -> str:
    with urlopen(url, timeout=30) as response:
        return response.read().decode("utf-8")


if __name__ == "__main__":
    rows = catalog(read(MYPLATE), read(PUBLIC))
    OUTPUT.write_text("[\n" + ",\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n]\n",
                      encoding="utf-8")
