"""Browser checks for the vanilla frontend. The model is a fake; no live API call is made."""

import json
import socket
import threading
import time
import urllib.request
from pathlib import Path

import pytest
import uvicorn

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import sync_playwright

from eventwise.api.app import create_app
from tests.platform_helpers import FakeEmbedder, FakeProvider, make_db, make_settings
from tests.test_code_extraction import make_code_pdf

ANSWER = (
    "Recursion calls itself [S1].\n\n"
    "General knowledge (not from your sources)\n"
    "A stack frame is allocated for each call.\n"
    "STATUS: partial"
)
SHOTS = Path("docs/testing/ui/after")


def _port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


@pytest.fixture
def ui_server(tmp_path):
    settings = make_settings(tmp_path)
    make_db(settings)
    provider = FakeProvider([
        json.dumps({"language": "python", "intent": "recursion", "concepts": ["recursion"],
                    "identifiers": ["fib"], "queries": ["fib recursion"]}),
        ANSWER,
    ])
    app = create_app(settings, embedder=FakeEmbedder(), provider_factory=lambda _s, _m=None: provider,
                     isolate_extraction=False)
    port = _port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=0.5).read()
            break
        except Exception:
            time.sleep(0.1)
    else:
        server.should_exit = True
        raise AssertionError("the interface server did not start")
    yield f"http://127.0.0.1:{port}", provider
    server.should_exit = True
    thread.join(timeout=5)


def test_frontend_workflows(ui_server, tmp_path):
    base, provider = ui_server
    SHOTS.mkdir(parents=True, exist_ok=True)
    pdf = make_code_pdf(tmp_path / "recursion.pdf")
    errors, bad_status = [], []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        offline = {"on": False}
        page.on("response", lambda resp: bad_status.append(f"{resp.status} {resp.url}")
                if resp.status >= 400 and not offline["on"] else None)

        page.goto(base + "/#/library")
        page.set_input_files("#file-input", str(pdf))
        page.wait_for_selector("#upload-results li")
        page.wait_for_selector(".doc.ready", timeout=20000)
        page.screenshot(path=str(SHOTS / "library-desktop.png"))
        page.set_input_files("#file-input", str(pdf))
        page.wait_for_selector("#upload-results .duplicate")
        assert "Already in the library" in page.locator("#upload-results").inner_text()
        page.get_by_role("button", name="Delete").click()
        page.wait_for_selector("#confirm")
        page.get_by_role("button", name="Cancel").click()
        assert page.locator(".doc.ready").count() == 1

        page.goto(base + "/#/chat")
        page.wait_for_selector("#question")
        page.wait_for_selector(".empty-chat")
        assert "Ask your library" in page.locator("#messages").inner_text()
        page.screenshot(path=str(SHOTS / "chat-desktop.png"))
        page.locator("summary", has_text="Add code").click()
        page.locator("#code").fill("def fib(n):\n    return n\n")
        page.locator("#question").fill("How does fib work?")
        page.locator("#question").press("Enter")
        page.wait_for_selector("button.cite", timeout=20000)
        assert page.locator(".general-knowledge").count() == 1
        assert "stack frame" in page.locator(".general-knowledge").inner_text()
        assert "def fib" in page.locator(".user-code").inner_text()
        page.get_by_role("button", name="Save answer").click()
        page.wait_for_selector("button:has-text('Saved')")
        page.screenshot(path=str(SHOTS / "chat-answer.png"))
        page.locator("button.cite").first.click()
        page.wait_for_selector("#viewer:not([hidden])")
        page.screenshot(path=str(SHOTS / "citation-desktop.png"))
        page.locator("#viewer-close").click()

        page.locator("#theme-toggle").click()
        assert page.evaluate("() => document.documentElement.dataset.theme") == "dark"
        page.reload()
        page.wait_for_selector("button.cite")
        assert page.evaluate("() => localStorage.getItem('eventwise-theme')") == "dark"
        page.screenshot(path=str(SHOTS / "chat-dark.png"))
        page.locator("#theme-toggle").click()

        page.goto(base + "/#/learning")
        page.wait_for_selector(".learn-list .card")
        assert page.get_by_role("link", name="Open conversation").count() == 1
        page.screenshot(path=str(SHOTS / "learning-desktop.png"))
        offline = {"on": True}
        page.context.set_offline(True)
        page.goto(base + "/#/library")
        page.wait_for_selector("#toast.error")
        assert "not reachable" in page.locator("#toast").inner_text()
        page.context.set_offline(False)
        offline["on"] = False

        page.goto(base + "/#/settings")
        page.wait_for_selector("#usage-board .spend")
        assert "$" in page.locator("#usage-board").inner_text()
        page.evaluate("() => { const t = document.querySelector('#toast'); if (t) t.hidden = true; }")
        page.screenshot(path=str(SHOTS / "settings-desktop.png"))

        page.set_viewport_size({"width": 390, "height": 800})
        page.goto(base + "/#/chat")
        page.evaluate("() => localStorage.setItem('eventwise-sidebar', 'closed')")
        page.reload()
        page.wait_for_selector("#sidebar-toggle")
        assert page.evaluate("() => document.body.classList.contains('nav-collapsed')")
        page.locator("#sidebar-toggle").click()
        page.wait_for_selector("#chat-search")
        page.screenshot(path=str(SHOTS / "chat-mobile.png"))
        def overflow_report():
            return page.evaluate("""() => {
              const limit = document.documentElement.clientWidth + 2;
              const bad = [...document.querySelectorAll('body *')]
                .filter((el) => el.getBoundingClientRect().right > limit)
                .slice(0, 6)
                .map((el) => `${el.tagName}.${el.className}`.slice(0, 80));
              return bad;
            }""")
        mobile_overflow = overflow_report()
        page.set_viewport_size({"width": 1280, "height": 800})
        desktop_overflow = overflow_report()
        browser.close()

    unexpected = [item for item in errors if "not reachable" not in item and "Failed to load resource" not in item and "ERR_" not in item]
    assert not unexpected, unexpected
    assert not bad_status, bad_status
    assert mobile_overflow == [] and desktop_overflow == [], (mobile_overflow, desktop_overflow)
    assert provider.calls, "the question never reached the model"
