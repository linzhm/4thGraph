"""Check two ordinary Launcher entries after the local MessageBox run."""

import argparse
from contextlib import ExitStack, contextmanager
from pathlib import Path
from select import select
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from check_room_mailbox import check


@contextmanager
def launcher(args, prepared):
    command = [args.host, "--root", args.components, "--target", "http://127.0.0.1:1/seat",
               "--lobby-entry", "--lobby-match", prepared, "--web", "0"]
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True) as host:
        try:
            assert select([host.stdout], [], [], 90)[0], "Launcher startup timeout"
            url = urlsplit(host.stdout.readline().strip())
            assert url.scheme == "http" and url.hostname == "127.0.0.1" and url.port
            assert url.path == "/apps/poker-lobby/"
            yield f"http://127.0.0.1:{url.port}/"
        finally:
            if host.poll() is None:
                host.terminate()
                try:
                    host.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    host.kill()
                    raise


def join(page, base, seat):
    lobby = base + "apps/poker-lobby/"
    poker = base + "apps/poker/"
    page.goto(base)
    with page.expect_response(lobby + "catalog") as catalog:
        page.locator('a[href="/apps/poker-lobby/"]').click()
    listing, = catalog.value.json()["tables"]
    assert listing["matched"] is True and listing["registered"] == listing["seats"] == 2
    with page.expect_response(poker + "entry-status") as status:
        page.click("#join")
    expect(page).to_have_url(poker)
    receipt = status.value.json()
    assert receipt == {
        "status": "awaiting_authenticated_peers", "table": listing["table"],
        "seat_count": 2, "self_seat": seat, "seated": False, "funding_authorized": False,
        **{field: listing["rules"][field] for field in ("small_blind", "big_blind", "buy_in_per_seat")},
    }
    expect(page.locator("ol")).to_contain_text(("未入座", "Not seated")[seat])
    return receipt


def verify(args, root):
    # Reuse the real registrations. The helper has stopped its server and
    # closed both stdio launchers before we open the two web launchers.
    result = check(args, root)
    assert result["messagebox_stopped"] and result["pending_poker_entries"] == 2
    with ExitStack() as stack:
        bases = [stack.enter_context(launcher(args, root / f"proposal-{seat}.json"))
                 for seat in range(2)]
        assert bases[0] != bases[1]
        driver = stack.enter_context(sync_playwright())
        browser = driver.chromium.launch(executable_path=args.chromium)
        stack.callback(browser.close)
        pages = [browser.new_page(locale=lang, viewport={"width": 390, "height": 844})
                 for lang in ("zh-CN", "en-US")]
        receipts = [join(pages[i], bases[i], i) for i in range(2)]
        assert {**receipts[0], "self_seat": 1} == receipts[1]
        for page in pages:
            assert page.evaluate("""async () => (await (await fetch('../poker-lobby/detach', {
              method:'POST', headers:{'Content-Type':'application/json','X-App-Request':'1'},
              body:'{}'})).json()).detached""")
        for page, base, receipt in zip(pages, bases, receipts, strict=True):
            with page.expect_response(base + "apps/poker/entry-status") as status:
                page.click("#check")
            assert status.value.json() == receipt
            expect(page.locator("section [role=status]")).to_be_visible()


def main():
    if not __debug__:
        raise RuntimeError("Run without Python optimization so checks are enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("server", "helper", "signer", "host", "components", "package"):
        parser.add_argument(name, type=lambda s: Path(s).resolve(strict=True))
    parser.add_argument("--chromium", type=Path)
    parser.set_defaults(web_port=None)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="pending-pair-") as root:
        verify(args, Path(root))
    print("PASS two Launcher entries for one table after Lobby detach, pending authentication, unfunded")


if __name__ == "__main__":
    main()
