"""Offline tests: every external service is mocked. No credentials needed."""
import json
import sys
from datetime import UTC, datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import smol
from notte_core.observation import Screenshot
from PIL import Image

import main
from meal_agent import browser as browser_module
from meal_agent import tracing

URL = "https://store.example/"


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.setenv("NOTTE_API_KEY", "dummy")
    monkeypatch.setenv("SMOL_CLOUD_TOKEN", "host-only")
    monkeypatch.delenv("TRACEROOT_API_KEY", raising=False)
    monkeypatch.setattr(main, "load_dotenv", lambda path: None)


@pytest.fixture
def jpeg():
    buf = BytesIO()
    Image.new("RGB", (20, 16), "green").save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def notte(jpeg):
    with patch.object(browser_module, "NotteClient") as client:
        session = client.return_value.Session.return_value
        session.session_id = "test-session"
        session.observe.return_value = SimpleNamespace(
            screenshot=Screenshot(raw=jpeg),
            metadata=SimpleNamespace(title="Store", url=URL, timestamp=datetime.now(UTC)),
        )
        yield session


def test_local_smoke(tmp_path, monkeypatch, notte, jpeg):
    monkeypatch.setattr(sys, "argv", ["main.py", "--local", "--output", str(tmp_path), "smoke", URL])
    assert main.main() == 0
    directory, = tmp_path.iterdir()
    assert (directory / "screenshot.jpg").read_bytes() == jpeg
    assert json.loads((directory / "metadata.json").read_bytes())["session_id"] == "test-session"
    assert not (directory / "result.json").exists()
    notte.execute.assert_called_once_with(type="goto", url=URL)
    notte.stop.assert_called_once()


def test_trace_spans(tmp_path, monkeypatch, notte):
    monkeypatch.setenv("TRACEROOT_API_KEY", "dummy")
    with patch.object(tracing, "traceroot") as trace:
        trace.observe.return_value = lambda fn: fn
        trace.get_current_trace_id.return_value = "abcd"
        directory = main.execute("smoke", {"store_url": URL}, tmp_path, True)
        names = [c.kwargs["name"] for c in trace.observe.call_args_list]
        assert names == ["meal_agent", "start_browser", "open_store", "observe_store", "close_browser"]
        assert json.loads((directory / "metadata.json").read_bytes())["trace_id"] == "abcd"
        trace.shutdown.assert_called_once()


def test_browser_closes_on_failure(tmp_path, notte):
    notte.execute.side_effect = RuntimeError("navigation failed")
    with pytest.raises(RuntimeError, match="navigation failed"):
        main.execute("smoke", {"store_url": URL}, tmp_path, True)
    notte.stop.assert_called_once()
    assert not list(tmp_path.iterdir())


@pytest.fixture
def machine(jpeg):
    with patch.object(smol.Machine, "create") as create:
        guest = create.return_value
        guest.__enter__.return_value = guest
        guest.exec.return_value = SimpleNamespace(exit_code=0)
        guest.read_file.side_effect = {
            "/tmp/app/out/result.json": b'{"files": ["screenshot.jpg", "metadata.json"]}',
            "/tmp/app/out/screenshot.jpg": jpeg,
            "/tmp/app/out/metadata.json": b'{"session_id": "s"}',
        }.__getitem__
        yield guest
        guest.__exit__.assert_called_once()


def test_cloud_run_keeps_smol_token_on_host(machine, tmp_path, jpeg):
    directory = main.execute("smoke", {"store_url": URL}, tmp_path, False)
    assert (directory / "screenshot.jpg").read_bytes() == jpeg
    uploaded = [c.args[0] for c in machine.write_file.call_args_list]
    assert "/tmp/app/worker.py" in uploaded and "/tmp/app/meal_agent/models.py" in uploaded
    command, options = machine.exec.call_args.args
    assert "host-only" not in options.stdin
    assert json.loads(options.stdin)["env"]["NOTTE_API_KEY"] == "dummy"


def test_failed_setup_stops(machine, tmp_path):
    machine.exec.return_value = SimpleNamespace(exit_code=1, stderr="setup failure")
    with pytest.raises(RuntimeError, match="setup failure"):
        main.execute("smoke", {"store_url": URL}, tmp_path, False)
    machine.read_file.assert_not_called()


@pytest.mark.parametrize("url", ["file:///etc/hosts", "store.example", "https://user:pass@store.example"])
def test_invalid_url(url, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "smoke", url])
    with pytest.raises(SystemExit) as error:
        main.main()
    assert error.value.code == 2


def test_shop_needs_typed_approval_before_checkout(tmp_path, monkeypatch):
    result = {"status": "awaiting_approval", "log": [], "cap_cents": 3000,
              "plan": {"meals": {"dinner-1": "chicken_rice_bowl"}},
              "quote": {"lines": [], "fees_cents": 0, "tax_cents": 0, "tip_cents": 0,
                        "weight_reserve_cents": 0},
              "authorization": {"store": "target", "fulfillment": "pickup",
                                "cart_hash": "abc123def456", "max_charge_cents": 3000}}
    calls = []

    def fake_execute(task, args, output, local):
        calls.append(task)
        d = tmp_path / task
        d.mkdir(exist_ok=True)
        (d / "live_result.json").write_text(json.dumps(result))
        return d

    monkeypatch.setattr(main, "execute", fake_execute)
    monkeypatch.setenv("NOTTE_PROFILE_ID", "profile")
    monkeypatch.setattr(sys, "argv", ["main.py", "shop"])
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    assert main.main() == 0
    assert calls == ["shop"]  # "yes" is not the cart code: no checkout

    calls.clear()
    monkeypatch.setattr("builtins.input", lambda prompt: "abc123")
    assert main.main() == 0
    assert calls == ["shop", "checkout"]
