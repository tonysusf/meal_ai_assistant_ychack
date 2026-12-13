"""App shell (#16): the server hands out the pages, and they hang together. Offline."""
import re
import threading
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from ui.server import STATIC, make_server


@pytest.fixture
def get(tmp_path):
    server = make_server("127.0.0.1", 0, tmp_path, local=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def fetch(path):
        try:
            with urlopen(f"http://127.0.0.1:{server.server_port}{path}", timeout=10) as response:
                return response.status, response.headers.get_content_type(), response.read().decode()
        except HTTPError as error:
            return error.code, error.headers.get_content_type(), ""

    yield fetch
    server.shutdown()
    server.server_close()


def test_shell_is_served_with_the_three_tabs(get):
    status, kind, page = get("/")
    assert status == 200 and kind == "text/html"
    assert re.findall(r'data-tab="(\w+)"', page) == ["chat", "eat", "family"]
    assert 'href="#/settings"' in page and 'name="viewport"' in page


@pytest.mark.parametrize("path, kind", [
    ("/style.css", "text/css"), ("/app.js", "text/javascript"), ("/api.js", "text/javascript"),
    ("/views/chat.js", "text/javascript"),
])
def test_assets_have_the_types_browsers_need_for_modules(get, path, kind):
    status, served, _ = get(path)
    assert status == 200 and served == kind


def test_every_file_the_pages_reference_exists():
    """A missing module fails silently in the browser, so check the import graph here."""
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    for ref in re.findall(r'(?:href|src)="(/[^"#]+)"', page):
        assert (STATIC / ref.lstrip("/")).is_file(), ref
    for script in STATIC.rglob("*.js"):
        for ref in re.findall(r"from '(\.[^']+)'", script.read_text(encoding="utf-8")):
            assert (script.parent / ref).resolve().is_file(), f"{script.name} imports {ref}"


def test_each_screen_exports_what_the_shell_needs():
    for name in re.findall(r"import \* as (\w+) from './views/", (STATIC / "app.js").read_text(encoding="utf-8")):
        source = (STATIC / "views" / f"{name}.js").read_text(encoding="utf-8")
        assert "export const title" in source and "export function render" in source, name


def test_unknown_paths_are_not_found(get):
    assert get("/nope.js")[0] == 404
