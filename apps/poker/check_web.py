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

        page.goto(base + "poker/")
        expect(page.locator("section")).to_contain_text("暂无入局资料")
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

        def recheck():
            calls = []

            def record(req):
                if req.method == "POST":
                    calls.append((req.url, req.post_data))

            page.on("request", record)
            with page.expect_response(base + "poker/entry-status") as response:
                page.click("#check")
            expect(page.locator("section [role=status]")).to_be_visible()
            page.remove_listener("request", record)
            assert calls == [(base + "poker/entry-status", "{}")]
            receipt = response.value.json()
            assert receipt["status"] == "awaiting_authenticated_peers"
            assert receipt["seated"] is False and receipt["funding_authorized"] is False
            return receipt

        expect(page.locator("#check")).to_contain_text("复核入座状态")
        original = recheck()
        expect(page.locator(".s1 span")).to_have_text("待认证")
        expect(page.locator("section [role=status]")).to_contain_text("无需重新报名")
        expect(page.locator("#check")).to_be_in_viewport(ratio=1)
        shot("recheck-zh")
        page.click("#lang")
        expect(page.locator("#check")).to_contain_text("Recheck seat status")
        expect(page.locator("section [role=status]")).to_contain_text("Same table and seat")
        expect(page.locator("#check")).to_be_in_viewport(ratio=1)
        expect(page.locator(".s1 span")).to_have_text("Pending")
        shot("recheck-en")
        page.click("#lang")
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
        expect(page.locator("section [role=status]")).to_have_count(0)

        # Fail one manual request, then hold the real retry reply for inspection.
        endpoint = base + "poker/entry-status"
        page.route(endpoint, lambda route: route.abort(), times=1)
        page.click("#check")
        expect(page.locator("[role=alert]")).to_be_visible()
        pending = []

        def delay_reply(route):
            response = route.fetch()
            pending.append((page.locator("#check").is_disabled(),
                            page.locator("section").inner_text()))
            route.fulfill(response=response)

        page.route(endpoint, delay_reply, times=1)
        with page.expect_response(endpoint) as retry:
            page.click("#check")
        assert retry.value.json() == original
        assert len(pending) == 1
        disabled, text = pending[0]
        assert disabled and "Checking seat" in text, pending
        assert "Registered" not in text and "Funds & buy-in" not in text, pending
        expect(page.locator("ol")).to_contain_text("Not seated")
        expect(page.locator("section [role=status]")).to_contain_text("Same table and seat")
        assert recheck() == original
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
        assert recheck() == original
        expect(page.locator("section [role=status]")).to_contain_text("Contact updates unavailable")
        shot("player-after-detach")
        assert not errors, errors
        browser.close()
    print("PASS local UI, browser connectivity and same pending seat recheck after Lobby detach")


if __name__ == "__main__":
    main()
