"""Offline checks for the two free recipe indexes shown in Eat."""
import json
from collections import Counter
from urllib.parse import urlsplit

from ui.recipe_index import OUTPUT
from ui.server import STATIC


def test_recipe_citations_are_unique_and_link_to_individual_dishes():
    rows = json.loads(OUTPUT.read_text(encoding="utf-8"))
    assert OUTPUT == STATIC / "views" / "recipes.json"
    assert len({r["url"] for r in rows}) == len(rows)
    counts = Counter()
    for row in rows:
        assert row["name"].strip()
        url = urlsplit(row["url"])
        assert url.scheme == "https" and not url.query and not url.fragment
        parts = url.path.strip("/").split("/")
        assert parts[-1]
        if url.netloc == "myplate.food":
            assert len(parts) == 2 and parts[0] == "recipes"
        else:
            assert url.netloc == "publicdomainrecipes.com" and len(parts) == 1
        counts[url.netloc] += 1
    assert counts["myplate.food"] >= 1072
    assert counts["publicdomainrecipes.com"] >= 447
