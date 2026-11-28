"""Design Hub launch title screen is on every hub chrome page."""

from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from pdf_tool.preview import APP_HTML, load_palettes, make_handler, scan_documents

ROOT = Path(__file__).resolve().parents[1] / "src" / "pdf_tool" / "static"
SKIP = 'classList.add("hub-splash-skip")'
MARK = 'id="hubSplash"'
SCRIPT = 'src="/_hub/splash.js"'


def test_splash_assets_and_hub_pages_include_title_screen():
    css = (ROOT / "hub.css").read_text(encoding="utf-8")
    js = (ROOT / "splash.js").read_text(encoding="utf-8")
    assert ".hub-splash" in css
    assert "hub-splash-mark" in css
    assert "pdf-designer.hub.splash" in js
    assert "hubSplashOpen" in js
    assert "Math.min(180" in js
    assert ".hub-splash-open" in css

    pages = [APP_HTML]
    for name in ("wizard.html", "vault.html", "recipes.html"):
        pages.append((ROOT / name).read_text(encoding="utf-8"))
    for html in pages:
        assert SKIP in html
        assert MARK in html
        assert SCRIPT in html
        assert 'class="hub-splash-mark" src="/_hub/hub-app-icon.png"' in html
        assert 'class="hub-splash-name">PDF Designer</h1>' in html
        assert 'id="hubSplashOpen">Open Design Hub</button>' in html
        assert 'id="hubSplashOpen"' in html
        assert 'id="hubSplashWizard"' in html
        assert "Enter to skip" not in html


def test_splash_preserves_deep_links_and_support_is_post_launch():
    js = (ROOT / "splash.js").read_text(encoding="utf-8")
    assert "el.inert = true" in js
    assert "el.inert = inert" in js
    assert "splash.addEventListener(\"click\"" not in js
    assert "dismiss();" in js
    assert "dismiss('/wizard')" in js
    for markup in [APP_HTML, *[(ROOT / name).read_text(encoding="utf-8") for name in ("wizard.html", "vault.html", "recipes.html")]]:
        splash_region = markup.split('id="hubSplash"', 1)[1].split("<header", 1)[0]
        assert "hub-support" not in splash_region
        assert 'src="/_hub/hub-aesyna.css"' not in splash_region
        assert 'href="/_hub/hub-aesyna.css"' in markup
    assert 'id="hubSupport"' in APP_HTML
    modes = (ROOT / "hub-modes.js").read_text(encoding="utf-8")
    assert "/#hubSupport" in modes


def test_splash_actions_and_reduced_motion_in_browser(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    handler = make_handler(tmp_path, [], load_palettes(tmp_path))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        runner = Thread(target=server.serve_forever, daemon=True)
        runner.start()
        origin = f"http://127.0.0.1:{server.server_port}"
        try:
            with playwright.sync_playwright() as driver:
                browser = driver.chromium.launch()
                page = browser.new_page(viewport={"width": 1280, "height": 800})
                page.goto(f"{origin}/?splash=1", wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
                dialog = page.get_by_role("dialog", name="PDF Designer")
                open_hub = dialog.get_by_role("button", name="Open Design Hub")
                wizard = dialog.get_by_role("link", name="Start wizard")
                assert dialog.locator("img").evaluate("async image => { await image.decode(); return image.naturalWidth > 0; }")
                assert abs(open_hub.bounding_box()["y"] - wizard.bounding_box()["y"]) < 1
                page.mouse.move(50, 80)
                assert dialog.evaluate("(el) => el.style.getPropertyValue('--light-x')") == "50px"
                assert dialog.locator(".hub-splash-hint svg").is_visible()
                page.keyboard.press("Tab")
                assert wizard.evaluate("(el) => el === document.activeElement")
                assert wizard.evaluate("(el) => getComputedStyle(el).outlineWidth") == "2px"
                wizard.press("Enter")
                page.wait_for_url(f"{origin}/wizard", wait_until="domcontentloaded")
                page.set_viewport_size({"width": 320, "height": 568})
                page.goto(f"{origin}/?splash=1", wait_until="domcontentloaded")
                open_box = open_hub.bounding_box()
                assert open_box["y"] < wizard.bounding_box()["y"]
                assert open_box["height"] >= 44
                page.mouse.click(open_box["x"] + open_box["width"] / 2, open_box["y"] + open_box["height"] / 2)
                assert dialog.evaluate("(el) => el.classList.contains('is-out')")
                dialog.wait_for(state="detached")
                page.emulate_media(reduced_motion="reduce")
                page.goto(f"{origin}/?splash=1", wait_until="load")
                assert dialog.is_visible()
                page.mouse.move(60, 90)
                assert dialog.evaluate("(el) => !el.classList.contains('has-pointer-light')")
                assert dialog.locator(".hub-splash-orb-a").evaluate("(el) => getComputedStyle(el).animationName") == "none"
                page.keyboard.press("Escape")
                assert dialog.count() == 0
                browser.close()
        finally:
            server.shutdown()
            runner.join()


def test_compact_navigation_keeps_modes_reachable_and_drawer_focus_contained(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    sample = tmp_path / "documents" / "fictional-resume.html"
    sample.parent.mkdir()
    sample.write_text("<!doctype html><title>Fictional resume</title><p>Example</p>", encoding="utf-8")
    handler = make_handler(tmp_path, scan_documents(tmp_path), load_palettes(tmp_path))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        runner = Thread(target=server.serve_forever, daemon=True)
        runner.start()
        origin = f"http://127.0.0.1:{server.server_port}"
        try:
            with playwright.sync_playwright() as driver:
                browser = driver.chromium.launch()
                page = browser.new_page(
                    viewport={"width": 320, "height": 568},
                    is_mobile=True, has_touch=True, reduced_motion="reduce",
                )
                for route in ("/", "/recipes", "/vault", "/wizard"):
                    page.goto(f"{origin}{route}?no-splash=1")
                    leading = page.locator(".hub-bar-leading")
                    search = leading.get_by_label("Search library", exact=True)
                    assert leading.locator(".hub-brand").bounding_box()["x"] < search.bounding_box()["x"]
                    if route in ("/", "/vault"):
                        assert search.bounding_box()["x"] < leading.get_by_role("button", name="Profiles", exact=True).bounding_box()["x"]
                    modes = page.locator(".hub-modes a")
                    assert modes.all_inner_texts() == ["Library", "Recipes", "Vault", "Wizard"]
                    assert page.evaluate("document.documentElement.scrollWidth") == 320
                    for mode in modes.all():
                        box = mode.bounding_box()
                        assert box["width"] >= 44 and box["height"] >= 44
                        assert box["x"] >= 0 and box["x"] + box["width"] <= 320

                    toggle = page.locator("#drawerToggle")
                    drawer = page.locator("#hubDrawer")
                    toggle.click()
                    assert drawer.evaluate("(el) => getComputedStyle(el).transitionDuration") == "0s"
                    assert drawer.locator("[aria-current=page]").count() == 1
                    assert page.locator(".hub-bar").evaluate("(el) => el.inert")
                    assert page.evaluate("document.activeElement.id") == "drawerClose"
                    page.keyboard.press("Shift+Tab")
                    assert drawer.evaluate("(el) => el.contains(document.activeElement)")
                    page.keyboard.press("Escape")
                    assert page.evaluate("document.activeElement.id") == "drawerToggle"
                    assert drawer.evaluate("(el) => el.inert")

                page.set_viewport_size({"width": 991, "height": 800})
                toggle.click()
                drawer_width = drawer.bounding_box()["width"]
                assert drawer_width < 991
                page.mouse.click((991 - drawer_width) / 2, 400)
                assert drawer.evaluate("(el) => el.inert")
                assert page.evaluate("document.activeElement.id") == "drawerToggle"
                toggle.click()
                page.set_viewport_size({"width": 992, "height": 800})
                page.wait_for_function("document.querySelector('#hubDrawer').inert")
                assert not toggle.is_visible()
                assert page.locator(".hub-brand").first.evaluate("(el) => el === document.activeElement")

                page.goto(f"{origin}/?no-splash=1")
                bar = page.locator(".hub-bar")
                assert bar.evaluate("(el) => el.scrollWidth === el.clientWidth")
                assert page.locator("#exportBtn").evaluate("(el) => getComputedStyle(el).backgroundImage").startswith("radial-gradient(")

                for width in (320, 390, 575, 576, 768, 991, 992, 1199, 1200, 1400, 2560, 3840):
                    page.set_viewport_size({"width": width, "height": 800})
                    assert page.evaluate("document.documentElement.scrollWidth") == width
                    leading = bar.locator(".hub-bar-leading")
                    brand = leading.locator(".hub-brand")
                    profile = leading.get_by_role("button", name="Profiles", exact=True)
                    assert brand.is_visible() and profile.is_visible()
                    export = bar.get_by_label("Export options", exact=True)
                    export.click()
                    panel = page.locator("#hubMore .hub-more-panel").bounding_box()
                    assert panel["x"] >= 0 and panel["x"] + panel["width"] <= width
                    page.keyboard.press("Escape")
                    assert export.evaluate("(el) => el === document.activeElement && !el.parentElement.open")

                page.set_viewport_size({"width": 1200, "height": 800})
                for action in ("#searchTrigger", "#exportBtn"):
                    assert bar.locator(action).evaluate("""(button) => {
                        const control = button.getBoundingClientRect();
                        const label = button.querySelector(".hub-action-label").getBoundingClientRect();
                        return label.left >= control.left && label.right <= control.right;
                    }""")
                page.locator("#hubBarScroll").evaluate("(el) => { el.firstElementChild.style.minWidth = '2000px'; }")
                before = brand.bounding_box()["x"]
                assert page.locator("#hubBarScroll").evaluate("(el) => { el.scrollLeft = 100; return el.scrollLeft; }") > 0
                assert brand.bounding_box()["x"] == before
                filters = bar.get_by_text("Filters", exact=True)
                filters.click()
                folder = page.locator("#folderFilterBtn")
                folder.click()
                assert folder.get_attribute("aria-expanded") == "true"
                page.keyboard.press("Escape")
                assert folder.get_attribute("aria-expanded") == "false"
                assert folder.evaluate("(el) => el === document.activeElement")
                assert filters.evaluate("(el) => el.parentElement.open")
                page.keyboard.press("Escape")
                assert filters.evaluate("(el) => el === document.activeElement && !el.parentElement.open")
                filters.click()
                page.locator("#kindChips .chip").first.click()
                assert filters.evaluate("(el) => el === document.activeElement && !el.parentElement.open")

                page.goto(f"{origin}/recipes?no-splash=1")
                for width, wrap in ((1200, "1180px"), (1400, "1280px"), (1920, "1400px"), (3840, "1400px")):
                    page.set_viewport_size({"width": width, "height": 900})
                    assert page.locator(".hub-page-wrap").evaluate("(el) => getComputedStyle(el).maxWidth") == wrap
                page.get_by_label("Search library", exact=True).click()
                assert page.get_by_role("searchbox", name="Search documents").evaluate("(el) => el === document.activeElement")
                page.keyboard.press("Escape")
                playwright.expect(page.get_by_label("Search library", exact=True)).to_be_focused()
                search_trigger = page.locator("#searchTrigger")
                search_dialog = page.get_by_role("dialog", name="Search the library")
                search_trigger.click()
                assert not search_dialog.locator("#searchOvlResults").is_visible()
                assert search_dialog.get_by_role("searchbox").get_attribute("placeholder") == "Search name or path…"
                search_dialog.get_by_role("button", name="Close search").click()
                playwright.expect(search_trigger).to_be_focused()
                search_trigger.click()
                page.mouse.click(3, 3)
                playwright.expect(search_trigger).to_be_focused()
                search_trigger.click()
                search_dialog.get_by_role("searchbox").fill("fictional-resume")
                playwright.expect(search_dialog.locator(".hub-search-ovl-item")).to_have_count(1)
                page.keyboard.press("Enter")
                playwright.expect(search_dialog).to_be_hidden()

                page.set_viewport_size({"width": 1280, "height": 900})
                export = bar.get_by_label("Export options", exact=True)
                export.click()
                palette = page.locator("#paletteTrigger")
                palette.press("ArrowDown")
                options = page.locator("#paletteMenu .hub-select-option")
                names = options.all_text_contents()[-3:]
                for name in names:
                    page.get_by_role("button", name=f"Favorite {name}", exact=True).click()
                assert options.all_text_contents()[:3] == names
                assert page.locator("#palette").input_value() == ""
                page.reload()
                export.click()
                palette.click()
                assert options.all_text_contents()[:3] == names
                for appearance in ("dark", "light"):
                    page.keyboard.press("Escape")
                    settings = bar.get_by_label("Settings", exact=True)
                    settings.click()
                    radio = bar.get_by_role("radio", name=appearance.capitalize())
                    if not radio.is_visible():
                        bar.get_by_text("Appearance", exact=True).click()
                    radio.check()
                    assert page.locator("html").get_attribute("data-hub-appearance") == appearance
                    export.click()
                    page.locator("#fmtTrigger").click()
                    assert page.locator('#fmtMenu .hub-select-option[aria-pressed="true"]').evaluate("""element => {
                        const luminance = color => {
                            const rgb = color.match(/\\d+/g).slice(0, 3).map(value => {
                                const channel = value / 255;
                                return channel <= .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4;
                            });
                            return rgb[0] * .2126 + rgb[1] * .7152 + rgb[2] * .0722;
                        };
                        const style = getComputedStyle(element);
                        const values = [luminance(style.color), luminance(style.backgroundColor)].sort((a, b) => a - b);
                        return (values[1] + .05) / (values[0] + .05) >= 4.5;
                    }""")
                page.reload()
                assert page.locator("html").get_attribute("data-hub-appearance") == "light"
                filters.click()
                folder.click()
                pin = page.locator("#folderFilterMenu .hub-folder-pin").first
                pin.click()
                assert pin.get_attribute("aria-pressed") == "true"
                page.reload()
                filters.click()
                folder.click()
                assert pin.get_attribute("aria-pressed") == "true"
                page.set_viewport_size({"width": 390, "height": 844})
                toggle.click()
                drawer.locator("#drawerPaletteTrigger").click()
                assert drawer.locator("#drawerPaletteMenu .hub-select-option").all_text_contents()[:3] == names
                page.keyboard.press("Escape")
                assert drawer.is_visible()
                drawer.get_by_text("Appearance", exact=True).click()
                drawer.get_by_role("radio", name="Dark").check()
                assert page.locator("html").get_attribute("data-hub-appearance") == "dark"
                browser.close()
        finally:
            server.shutdown()
            runner.join()


def test_pdf_reader_fits_real_spreads_and_preserves_manual_zoom(tmp_path):
    from pypdf import PdfWriter

    playwright = pytest.importorskip("playwright.sync_api")
    source = tmp_path / "_exports" / "fictional-review.pdf"
    source.parent.mkdir()
    writer = PdfWriter()
    for width, height in ((612, 792), (792, 612), (612, 792)):
        writer.add_blank_page(width=width, height=height)
    writer.write(source)
    handler = make_handler(tmp_path, scan_documents(tmp_path), load_palettes(tmp_path))

    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        runner = Thread(target=server.serve_forever, daemon=True)
        runner.start()
        try:
            with playwright.sync_playwright() as driver:
                browser = driver.chromium.launch()
                page = browser.new_page(viewport={"width": 576, "height": 768})
                origin = f"http://127.0.0.1:{server.server_port}"
                page.goto(f"{origin}/pdf-viewer?doc=_exports/fictional-review.pdf")
                reader = page
                first = reader.get_by_role("img", name="PDF page 1", exact=True)
                assert first.evaluate("async (image) => { await image.decode(); return image.naturalWidth > 0; }")
                mode = reader.get_by_role("button", name="Reading mode")
                mode.click()
                reader.get_by_role("button", name="Two pages", exact=True).click()
                second = reader.get_by_role("img", name="PDF page 2", exact=True)
                assert second.evaluate("async (image) => { await image.decode(); return image.naturalWidth > 0; }")
                assert abs(first.bounding_box()["y"] - second.bounding_box()["y"]) < 1
                assert first.evaluate("(image) => document.documentElement.scrollWidth <= document.documentElement.clientWidth")
                assert second.bounding_box()["x"] + second.bounding_box()["width"] < 576

                page.set_viewport_size({"width": 320, "height": 568})
                assert second.bounding_box()["y"] > first.bounding_box()["y"]
                assert first.evaluate("(image) => document.documentElement.scrollWidth <= document.documentElement.clientWidth")
                toolbar = reader.locator(".pdf-toolbar")
                assert toolbar.evaluate("(el) => el.scrollWidth === el.clientWidth")
                zoom_out = reader.get_by_role("button", name="Zoom out")
                assert zoom_out.bounding_box()["height"] == zoom_out.bounding_box()["width"] == 34
                assert zoom_out.evaluate("(el) => getComputedStyle(el).borderTopWidth") == "0px"
                reader.get_by_role("button", name="Next page").click()
                assert reader.get_by_role("spinbutton", name="Go to page").input_value() == "2"
                reader.get_by_role("button", name="Previous page").click()
                reader.get_by_role("button", name="Zoom in").click()
                zoomed_width = first.bounding_box()["width"]
                page.set_viewport_size({"width": 390, "height": 844})
                assert first.bounding_box()["width"] == zoomed_width
                fit = reader.get_by_role("button", name="Fit page width")
                assert fit.get_attribute("aria-pressed") == "false"
                fit.click()
                assert fit.get_attribute("aria-pressed") == "true"
                assert first.evaluate("""image => !image.dispatchEvent(new WheelEvent(
                    "wheel", { bubbles: true, cancelable: true, ctrlKey: true, deltaY: -100 }
                ))""")
                assert fit.get_attribute("aria-pressed") == "false"

                mode.click()
                reader.get_by_role("button", name="Single page", exact=True).click()
                reader.get_by_role("button", name="Next page").click()
                assert second.is_visible() and not first.is_visible()
                original = reader.get_by_role("link", name="Open original PDF in browser viewer")
                assert original.get_attribute("href") == "/_exports/fictional-review.pdf"
                assert page.request.get(origin + original.get_attribute("href")).body() == source.read_bytes()
                page.goto(f"{origin}/?no-splash=1&doc=_exports/fictional-review.pdf")
                embedded = page.frame_locator("#main")
                assert embedded.get_by_role("img", name="PDF page 1", exact=True).is_visible()
                playwright.expect(embedded.get_by_role("button", name="Reading mode")).to_have_text("Single page")
                library = page.locator("#hubLibrary")
                assert library.bounding_box()["height"] <= 128
                page.set_viewport_size({"width": 320, "height": 568})
                frame = page.locator("#main")
                height = frame.bounding_box()["height"]
                frame_url = frame.get_attribute("src")
                toggle = page.get_by_role("button", name="Expand preview")
                toggle.press("Enter")
                restore = page.get_by_role("button", name="Restore Library")
                assert restore.evaluate("(el) => el === document.activeElement")
                assert restore.get_attribute("aria-expanded") == "false"
                assert not library.is_visible() and not page.locator(".hub-bar").is_visible()
                assert frame.bounding_box()["height"] > height + 150
                assert frame.get_attribute("src") == frame_url
                playwright.expect(embedded.get_by_role("button", name="Reading mode")).to_have_text("Single page")
                for width in (576, 768, 1024):
                    page.set_viewport_size({"width": width, "height": 800})
                    assert page.locator(".hub-bar").is_visible()
                    assert not library.is_visible()
                    assert frame.bounding_box()["width"] == width
                restore.click()
                assert toggle.get_attribute("aria-expanded") == "true"
                assert library.is_visible()
                assert frame.bounding_box()["width"] < 1024
                bar = page.locator("header.hub-bar")
                bar.get_by_label("Settings", exact=True).click()
                bar.get_by_text("Appearance", exact=True).click()
                bar.get_by_role("radio", name="Light").check()
                playwright.expect(embedded.locator("html")).to_have_attribute("data-hub-appearance", "light")
                browser.close()
        finally:
            server.shutdown()
            runner.join()
