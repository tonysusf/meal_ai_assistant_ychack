"""Two friendly touches from OpenAI: a picture of each recipe, and Sous chatting while she shops.

Both are decoration. Neither decides anything, and the app works the same without them:
no key, an error or a slow answer gives no picture and plain "Finding broccoli" lines.
Only recipe names and ingredient names are sent.
"""
import json
import os
import urllib.error
import urllib.request

from ui import llm

IMAGES = "https://api.openai.com/v1/images/generations"
IMAGE_MODELS = ("gpt-image-2.5-flare", "gpt-image-2.5-sunburst")  # tried in order; OPENAI_IMAGE_MODEL goes first
_pictures: dict[str, str] = {}
_chatter: dict[str, dict] = {}

TALK = """You are Sous, a warm, cheerful personal grocery shopper, chatting to a family while you shop for them.
You get ITEMS, a list of ingredient ids. For each one write what you would say as you look for it.
Answer with JSON: {"items": {"<id>": {"line": string, "topic": string, "more": string}}}
- "line": one friendly sentence, at most 22 words, in the first person, starting like "Finding some broccoli" or
  "Now the lentils". Add one small true thing about the food: what it is rich in, where it comes from, or a cooking tip.
- "topic": two or three words naming that thing, for a button "Read about <topic>" (for example "vitamin C").
- "more": two or three plain sentences explaining the topic to a curious person.
Only say things that are well established and true of THAT food. If you are not sure of a nutrition fact, give a
cooking or history fact instead. Never say a food prevents, treats or cures anything. No emoji."""


def _post(url: str, body: dict, timeout: float):
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={
        "Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())


def picture(name: str) -> str | None:
    """A data URL with a picture of the dish, or None. Kept for as long as this server lives."""
    if name in _pictures:
        return _pictures[name]
    if not llm.enabled():
        return None
    prompt = (f"A warm, appetising overhead photo of home-cooked {name} in a simple bowl or plate on a cream "
              "table, soft daylight, no text, no people, no logos.")
    models = [m for m in dict.fromkeys([os.getenv("OPENAI_IMAGE_MODEL"), *IMAGE_MODELS]) if m]
    for model in models:
        for extra in ({"size": "1024x1024", "quality": "low", "output_format": "jpeg", "output_compression": 70},
                      {"size": "1024x1024", "quality": "low"}, {}):
            try:
                data = _post(IMAGES, {"model": model, "prompt": prompt, **extra}, 55)["data"][0]
            except urllib.error.HTTPError as exc:
                if exc.code in (400, 404, 410):  # a setting or model this account does not take: try the next
                    continue
                return None
            except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError, TypeError):
                return None
            if data.get("b64_json"):
                kind = "jpeg" if extra.get("output_format") == "jpeg" else "png"
                _pictures[name] = f"data:image/{kind};base64,{data['b64_json']}"
            elif str(data.get("url", "")).startswith("https://"):
                _pictures[name] = data["url"]
            return _pictures.get(name)
    return None


def plain(item: str) -> dict:
    return {"line": f"Finding {item.replace('_', ' ')} for you.", "topic": None, "more": None}


def chatter(items: list[str]) -> dict:
    """What Sous says while she looks for each item. Always answers; friendlier with a key."""
    items = [llm.slug(i) for i in items[:14] if llm.slug(i)]
    need = [i for i in items if i not in _chatter]
    if need and llm.enabled():
        try:
            answer = json.loads(_post(llm.URL, {"model": llm.model(), "response_format": {"type": "json_object"},
                                                "messages": [{"role": "system", "content": TALK},
                                                             {"role": "user", "content": "ITEMS: " + json.dumps(need)}]},
                                      llm.TIMEOUT)["choices"][0]["message"]["content"])["items"]
            for item in need:
                said = answer.get(item) or {}
                if isinstance(said.get("line"), str) and said["line"].strip():
                    more = said.get("more") if isinstance(said.get("more"), str) else None
                    topic = said.get("topic") if isinstance(said.get("topic"), str) and more else None
                    _chatter[item] = {"line": " ".join(said["line"].split())[:220],
                                      "topic": topic and " ".join(topic.split())[:40],
                                      "more": more and " ".join(more.split())[:600]}
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError, TypeError, AttributeError):
            pass
    return {item: _chatter.get(item) or plain(item) for item in items}
