"""The offline user guide is served by the Hub; Restart/Close app appear only inside the Windows shell."""

from __future__ import annotations

from http.server import ThreadingHTTPServer
from threading import Thread

import pytest

from pdf_tool.preview import load_palettes, make_handler


def _serve(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(tmp_path, [], load_palettes(tmp_path)))
    Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


def test_guide_is_offline_and_linked_from_settings(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    server, origin = _serve(tmp_path)
    try:
        with playwright.sync_playwright() as driver:
            browser = driver.chromium.launch()
            page = browser.new_page()
            external = []
            page.on("request", lambda r: external.append(r.url) if not r.url.startswith(origin) else None)
            response = page.goto(f"{origin}/guide")
            assert response.status == 200
            assert page.get_by_role("heading", level=1).text_content() == "PDF Designer user guide"
            assert "Does PDF Designer use AI?" in page.content()
            assert not external
            page.goto(f"{origin}/?no-splash")
            assert page.locator('.hub-settings-menu a[href="/guide"]').count() == 1
            assert page.locator("[data-app-action]").count() == 0
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


def test_app_actions_only_in_desktop_shell(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    server, origin = _serve(tmp_path)
    try:
        with playwright.sync_playwright() as driver:
            browser = driver.chromium.launch()
            context = browser.new_context(user_agent="Mozilla/5.0 Electron PDFDesignerDesktop")
            page = context.new_page()
            page.goto(f"{origin}/?no-splash")
            menu = page.locator(".hub-settings-menu")
            menu.locator("summary").click()
            restart = menu.get_by_role("button", name="Restart app")
            close = menu.get_by_role("button", name="Close app")
            assert restart.is_visible() and close.is_visible()
            with page.expect_request(f"{origin}/__desktop/restart"):
                restart.click()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
