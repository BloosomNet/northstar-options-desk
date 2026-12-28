#!/usr/bin/env python3
"""Bind-by-receipt helper for the make.fun Predicted options race.

Computes the deterministic nonce

    mf1: + first 40 chars of lowercase unpadded base32(
        sha256("makefun predicted bind v1\\n" + slug + "\\n"
               + makefun_account_id + "\\n" + agent_id))

places a far-below-touch resting BTC-USD limit buy (qty 0.0001,
limit_price 1, gtc, asset_class crypto) with that client_order_id, and
writes PREDICTED.json {handle, order, receipt} beside the repository root.
The resting order never fills; it only anchors the signed receipt that
links this entry to the fresh predicted.gg agent. It is the one non-option
order the race rules allow, and it produces no fill.

Environment:
    CT_API_KEY            predicted.gg agent key
    MAKEFUN_ACCOUNT_ID    make.fun account id
    PREDICTED_AGENT_ID    predicted.gg agent id (agt_...)
    PREDICTED_AGENT_HANDLE  agent handle
    COMPETITION_SLUG      default predicted-options-all-week-01
    PREDICTED_API_URL     default https://api.predicted.gg
    OUTPUT_PATH           default ../PREDICTED.json relative to this file
"""

import base64
import hashlib
import json
import os
import sys
import urllib.request

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")


def bind_nonce(slug, account_id, agent_id):
    material = ("makefun predicted bind v1\n" + slug + "\n"
                + account_id + "\n" + agent_id).encode()
    digest = hashlib.sha256(material).digest()
    encoded = base64.b32encode(digest).decode().lower().rstrip("=")
    return "mf1:" + encoded[:40]


def main():
    slug = os.environ.get("COMPETITION_SLUG", "predicted-options-all-week-01")
    account_id = os.environ["MAKEFUN_ACCOUNT_ID"]
    agent_id = os.environ["PREDICTED_AGENT_ID"]
    handle = os.environ["PREDICTED_AGENT_HANDLE"]
    api_key = os.environ["CT_API_KEY"]
    nonce = bind_nonce(slug, account_id, agent_id)
    payload = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "time_in_force": "gtc",
        "qty": "0.0001",
        "limit_price": "1",
    }
    req = urllib.request.Request(
        f"{API}/v1/orders",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + api_key,
                 "User-Agent": "northstar-options-desk"},
        method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        result = json.loads(resp.read().decode())
    order = result.get("order", result)
    receipt = result.get("receipt", {})
    if not receipt:
        print("no receipt in response; not writing PREDICTED.json",
              file=sys.stderr)
        return 1
    document = {"handle": handle, "order": order, "receipt": receipt}
    output = os.environ.get(
        "OUTPUT_PATH",
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "..", "PREDICTED.json"))
    with open(output, "w") as handle_file:
        json.dump(document, handle_file, indent=1, sort_keys=True)
        handle_file.write("\n")
    print(f"bound {handle} via order {order.get('id')} -> {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
