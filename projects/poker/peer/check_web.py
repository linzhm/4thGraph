"""Optional Chromium acceptance against a disposable --web-port demo. Stops its Lobby."""

import argparse
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", type=int)
    parser.add_argument("--chromium", type=Path)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    base = f"http://127.0.0.1:{args.port}/apps/"
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=args.chromium)
        page = browser.new_page(viewport={"width": 390, "height": 844}, locale="zh-CN")
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def shot(name):
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if args.screenshots:
                args.screenshots.mkdir(exist_ok=True, parents=True)
                page.screenshot(path=args.screenshots / f"{name}.png", full_page=True)

        page.goto(base + "poker-lobby/")
        expect(page.locator("#join")).to_have_text("加入牌桌 →")
        shot("lobby-zh")
        page.click("#lang")
        shot("lobby-en")
        page.click("article > details summary")
        page.click('[data-publish="6"]')
        expect(page.locator("#close")).to_be_enabled()
        expect(page.locator(".table")).to_contain_text("0/6")
        page.set_viewport_size({"width": 1280, "height": 820})
        page.click('[data-filter="0"]')
        shot("tables")
        page.click("#close")
        expect(page.locator("#join")).to_be_enabled()
        page.set_viewport_size({"width": 390, "height": 844})
        page.click("#join")
        expect(page).to_have_url(base + "poker/")
        expect(page.locator("ol")).to_contain_text("Not seated")
        shot("player-en")
        page.click("#lang")
        shot("player-zh")
        page.click("#preview")
        expect(page.locator("section")).to_contain_text("10,000 sat")
        expect(page.locator("article")).to_contain_text("1,000 / 2,000 sat")
        shot("preview-buy-in")
        page.click('[data-next="turn"]')
        shot("preview-hand-zh")
        page.click("#lang")
        shot("preview-hand-en")
        page.click('[data-next="lost"]')
        shot("preview-disconnect")
        page.click('[data-next="return"]')
        expect(page.locator("h2")).to_contain_text("reconnected")
        page.click('[data-next="end"]')
        shot("preview-receipt")
        page.click("#exit")
        expect(page.locator("ol")).to_contain_text("Not seated")
        table = page.locator("article").inner_text()
        page.context.set_offline(True)
        page.click("#check")
        expect(page.locator("[role=alert]")).to_be_visible()
        page.context.set_offline(False)
        expect(page.locator("ol")).to_contain_text("Not seated")
        # Exercise the declared stop action after navigating back to Lobby.
        page.goto(base + "poker-lobby/")
        expect(page.locator("#join")).to_be_enabled()
        assert page.evaluate("""async () => (await (await fetch('./detach', {
          method:'POST', headers:{'Content-Type':'application/json','X-App-Request':'1'},
          body:'{}'})).json()).detached""")
        page.set_viewport_size({"width": 1280, "height": 820})
        page.goto(base + "poker/")
        expect(page.locator("ol")).to_contain_text("Not seated")
        assert page.locator("article").inner_text() == table
        shot("player-after-detach")
        assert not errors, errors
        browser.close()
    print("PASS local UI, browser reconnect and pending entry after Lobby detach")


if __name__ == "__main__":
    main()
