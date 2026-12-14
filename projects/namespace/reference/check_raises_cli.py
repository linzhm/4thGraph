"""Reproduce the three-bid v9 receipt and independently check integer conservation."""
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def main():
    output = subprocess.check_output([
        sys.executable, HERE / "offline_registration.py", "money.yes", "192.0.2.10", "192.0.2.11",
        "--deploy", HERE.parent / "contract/direct-fixed/cases.raises-five-v9.json",
        "--sale-start", "6400", "--sale-buyout", "12800", "--sale-raises", "6849", "7278",
    ], timeout=180)
    receipt = json.loads(output)
    assert receipt == json.loads((HERE.parent / "docs/offline-raises-five-v9.json").read_bytes())
    sale = receipt["buyout"]
    previous = sale["first_bid"]
    paid = sale["start_sats"]
    slots = sale["shares_at_bid"]
    net = sale["seller_at_bid"]
    assert slots == [100]*5 and net == 5900
    assert sale["credits_after"] == sale["credits_before"] + 52500 == 105000
    assert sale["occupancy_at_bid"] == 2000 and sale["occupancy_at_buyout"] == 0

    def check_buyout(row):
        assert row["compensation"] == paid
        assert [a+b for a, b in zip(slots, row["topups"], strict=True)] == [200]*5
        assert net + row["seller_increment"] == 11800
        assert paid + sum(row["topups"]) + row["seller_increment"] == 12800

    for row, expected in zip(sale["raises"], ([8, 7, 7, 7, 7], [6, 7, 7, 7, 7]), strict=True):
        assert row["previous"] == previous and row["compensation"] == paid
        assert row["quote"] >= row["minimum"] == (17*paid+15)//16
        assert row["topups"] == expected and row["occupancy"] == 0 and row["credits"] == 105000
        assert paid + sum(expected) + row["seller_increment"] == row["quote"]
        slots = [a+b for a, b in zip(slots, expected, strict=True)]
        net += row["seller_increment"]
        previous, paid = row["txid"], row["quote"]
        assert row["seller_total"] == net == paid-sum(slots)
        if "alternative_buyout" in row:
            check_buyout(row["alternative_buyout"])
    assert sale["spent_high"] == [previous, 0] and sale["settle_owner"] == row["leader"]
    assert sale["seller_at_settle"] == net == 6708 and sale["shares_at_settle"] == slots == [114]*5
    assert sale["settle_credits"] == 105000 and sale["duplicate_settle_rejected"]
    assert sale["normal_settle"] != sale["delivery"] and sale["reward"] == 0
    check_buyout(dict(sale, seller_increment=sale["seller_topup"]))
    print("v9 receipt matched: 3 bidders, 2 BUYOUT branches, SETTLE, one extension")


if __name__ == "__main__":
    main()
