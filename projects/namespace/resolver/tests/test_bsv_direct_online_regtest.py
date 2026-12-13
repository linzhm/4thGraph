"""Resolve the actual direct fixed-gate Lease through pinned local Overlay."""

import base64
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from test_bsv_signed_overlay_regtest import MIRROR, OLD, _host, _submit, approved_policy, view_binding
from test_bsv_signed_overlay_transfer_regtest import _reload
from bsv_mosaic_yns_client import YnsClient
from bsv_signed_overlay_client import loopback_lookup
from bsv_signed_zone_discovery import NSCache
from yns_cache import CachePolicy
from yns_direct_bundle import MAX_CONTEXT_BYTES
from yns_offchain_watermark import SnapshotWatermarks
from yns_online_policy import OnlinePolicyError

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "research/replay_direct_fixed_zone.py"
ENV = ("YNS_DIRECT_EVIDENCE_DIR", "YNS_DIRECT_VIEW_SHA256", "YNS_DIRECT_FOURTHGRAPH",
       "YNS_DIRECT_ZONE_MANIFEST", "YNS_DIRECT_ZONE_MANIFEST_SHA256", "YNS_OVERLAY_PACKAGE_DIR")
PROFILE = "direct-fixed/1"
REVISION = "168ca763860e62f7d92283eca24db0d24aa9c594"
RULES = sha256(f"yns.{PROFILE}:{REVISION}".encode("ascii")).hexdigest()
QUERY = {"name": "www.mo", "kind": "A"}


def _view_prefix(acquired_view, phase):
    selected = acquired_view["views"][phase]
    checkpoint = acquired_view["checkpoint"]
    headers = acquired_view["headers"][:selected["height"] - checkpoint["height"]]
    hashes = [sha256(sha256(bytes.fromhex(header)).digest()).digest()[::-1].hex() for header in headers]
    if not hashes or hashes[-1] != selected["target"]:
        raise ValueError("acquired view does not contain the selected target at its declared height")
    counts = {block_hash: acquired_view["transaction_counts"][block_hash] for block_hash in hashes}
    return {"checkpoint": checkpoint, "headers": headers, "transaction_counts": counts, **selected}


# The raw HTTP probe counts entity bytes before giving the decoded body to the SDK.
def _lookup_parts(endpoint, question, encoding):
    script = """
const { createRequire } = require('node:module')
const { createHash } = require('node:crypto')
const { request } = require('node:http')
const { readFileSync } = require('node:fs')
const { resolve } = require('node:path')
const { gunzipSync } = require('node:zlib')
const load = createRequire(resolve(process.env.YNS_OVERLAY_PACKAGE_DIR, 'package.json'))
const { HTTPSOverlayLookupFacilitator, Transaction, Utils } = load('@bsv/sdk')
const [endpoint, preferredEncoding] = process.argv.slice(1)
const question = JSON.parse(readFileSync(0, 'utf8'))
const maxResponseBytes = 4 * 1024 * 1024
const digest = bytes => createHash('sha256').update(Buffer.from(bytes)).digest('hex')
let decodedResponseBytes = 0
let requestBytes = 0
let rawBody, decodedBody, encoding
const facilitator = new HTTPSOverlayLookupFacilitator((url, options) => {
  if (String(url) !== endpoint + '/lookup' || options.redirect !== 'error') {
    throw new Error('expected the fixture lookup destination')
  }
  requestBytes = Buffer.byteLength(options.body)
  const headers = new Headers(options.headers)
  headers.set('accept-encoding', preferredEncoding)
  return new Promise((resolve, reject) => {
    const req = request(url, { method: options.method, headers: Object.fromEntries(headers), signal: options.signal },
      async response => {
        try {
          const chunks = []
          let length = 0
          for await (const chunk of response) {
            length += chunk.length
            if (length > maxResponseBytes) throw new Error('fixture response exceeds the HTTP body limit')
            chunks.push(chunk)
          }
          rawBody = Buffer.concat(chunks)
          encoding = response.headers['content-encoding'] ?? 'identity'
          if (encoding !== preferredEncoding) throw new Error(`expected ${preferredEncoding}, got ${encoding}`)
          decodedBody = encoding === 'gzip' ? gunzipSync(rawBody, { maxOutputLength: maxResponseBytes }) : rawBody
          resolve(new Response(decodedBody, { status: response.statusCode,
            headers: { 'content-type': response.headers['content-type'] } }))
        } catch (error) {
          reject(error)
        }
      })
    req.on('error', reject)
    req.end(options.body)
  })
}, true)
facilitator.lookup(endpoint, question, 10000, undefined, {
  maxResponseBytes, maxOutputs: 1,
  consumeBytes: length => { decodedResponseBytes += length }
}).then(answer => {
  if (answer.type !== 'output-list' || answer.outputs.length !== 1) {
    throw new Error('expected one responsive fixture Lease')
  }
  const output = answer.outputs[0]
  if (decodedResponseBytes !== decodedBody.length) throw new Error('SDK did not consume the full decoded body')
  const reader = new Utils.Reader(Array.from(decodedBody))
  if (reader.readVarIntNum() !== 1) throw new Error('expected one aggregated outpoint')
  const txid = Utils.toHex(reader.read(32))
  const outputIndex = reader.readVarIntNumStrict(false)
  const context = reader.read(reader.readVarIntNumStrict(false))
  if (txid !== output.txid || outputIndex !== output.outputIndex || digest(context) !== digest(output.context)) {
    throw new Error('SDK did not preserve the aggregated outpoint and context')
  }
  const sharedBeef = reader.read()
  process.stdout.write(JSON.stringify({
    encoding, request_bytes: requestBytes, response_bytes: rawBody.length,
    decoded_response_bytes: decodedResponseBytes, decoded_response_sha256: digest(decodedBody),
    shared_beef_bytes: sharedBeef.length, shared_beef_sha256: digest(sharedBeef),
    brc24_context_bytes: context.length, brc24_context_sha256: digest(context),
    brc24_framing_bytes: decodedResponseBytes - context.length - sharedBeef.length,
    sdk_atomic_beef_bytes: output.beef.length, sdk_atomic_beef_sha256: digest(output.beef),
    outpoint: `${Transaction.fromBEEF(output.beef).id('hex')}:${output.outputIndex}`
  }))
}).catch(error => { console.error(error); process.exitCode = 1 })
"""
    result = subprocess.run(["node", "-e", script, endpoint, encoding], input=json.dumps(question), text=True,
                            capture_output=True, check=True, timeout=15)
    return json.loads(result.stdout)


@unittest.skipUnless(all(os.getenv(name) for name in ENV),
                     "requires #390 node export, approved node view and Zone WASM, and pinned Overlay package")
class DirectOnlineRegtest(unittest.TestCase):
    def test_delivery_cache_handoff_and_expiry_through_overlay(self):
        evidence, view_digest, checkout, manifest, manifest_digest, _ = map(os.environ.__getitem__, ENV)
        evidence = Path(evidence)
        view_path = evidence / "view.json"
        view_raw = view_path.read_bytes()
        self.assertEqual(sha256(view_raw).hexdigest(), view_digest)
        node_view = json.loads(view_raw)
        wasm = SimpleNamespace(manifest=Path(manifest), manifest_sha256=manifest_digest)
        approval_args = ("--checkout", checkout, "--approved-view", view_path, "--view-sha256", view_digest)

        def run(*args):
            return subprocess.run([sys.executable, str(RUNNER), *map(str, args)], capture_output=True,
                                  timeout=90, check=True).stdout

        with TemporaryDirectory(prefix="yns-direct-online-") as directory, ExitStack() as stack:
            work = Path(directory)
            records = work / "records.json"
            records.write_text('[{"key":{"relative":"www","kind":"A"},"value":"192.0.2.45"}]', encoding="utf-8")

            def zone_opening(relative, kind):
                return json.loads(run("zone", "--manifest", manifest, "--manifest-sha256", manifest_digest,
                                      "--records", records, "--relative", relative, "--kind", kind))

            record = zone_opening("www", "A")
            policy_proof = zone_opening("@", "YNSOFFLINE")["proof"]
            cut_proof = zone_opening("www", "YNSDELEGATION")["proof"]
            proof = work / "proof.json"
            proof.write_text(json.dumps(record["proof"]), encoding="utf-8")
            chains, providers, packed_sizes = {}, {}, {}
            for phase in ("settlement", "expiry"):
                packed = run("pack", *approval_args, "--phase", phase, "--evidence", evidence / "evidence.json",
                             "--record-proof", proof)
                payload = {"profile": PROFILE, "route": json.loads(packed), "policy": policy_proof, "cut": cut_proof}
                packed_sizes[phase] = len(json.dumps(payload, separators=(",", ":")).encode())
                self.assertLess(packed_sizes[phase], MAX_CONTEXT_BYTES)
                chain = {"profile": PROFILE, "chain": node_view["genesis"], "rules": RULES,
                         "root_outpoint": node_view["root_outpoint"], "view": _view_prefix(node_view, phase)}
                chains[phase] = chain | {"fourthgraph": checkout}
                providers[phase] = chain | {"domain": "mo", **QUERY, "payload": payload}

            current, expiry = chains["settlement"], chains["expiry"]
            initial = providers["settlement"]["payload"]["route"]
            provider_dir = work / "provider"
            process, endpoint = _host(stack, provider_dir, providers["settlement"])
            admitted = _submit(endpoint, base64.b64decode(initial["beef_b64"], validate=True).hex())
            self.assertEqual(admitted["outputsToAdmit"], [initial["lease_outpoint"]["vout"]])

            endpoints = {OLD: endpoint}
            traffic = []
            questions = []

            def send(origin, question, *, http_gzip=None):
                self.assertEqual(question["query"]["operation"], "route")
                reply = loopback_lookup(endpoints[origin], question, http_gzip=http_gzip)
                traffic.append({"origin": origin, "request_bytes": reply["requestBytes"],
                                "response_bytes": reply["responseBytes"],
                                "decoded_response_bytes": reply["decodedResponseBytes"],
                                "encoding": reply["contentEncoding"],
                                "outputs": len(reply["outputs"])})
                questions.append(question)
                return reply

            policy = approved_policy(current)
            client = YnsClient(wasm, send=send, allowed_origins=[OLD], ns_cache=NSCache(),
                               watermarks=SnapshotWatermarks(work / "watermarks.sqlite"),
                               cache_policy=CachePolicy(30, 5, 30), online_policy=policy)
            samples = {}

            def resolve(stage, chain, ticket, resolver=client):
                start = len(traffic)
                answer = resolver.resolve(QUERY, chain_config=chain, _expected_ticket=ticket)
                rows = traffic[start:]
                samples[stage] = {"status": answer["status"], "requests": len(rows),
                                  "encodings": [row["encoding"] for row in rows],
                                  **{field: sum(row[field] for row in rows)
                                     for field in ("request_bytes", "response_bytes", "decoded_response_bytes", "outputs")}}
                return answer

            current_ticket, _ = policy.begin(view_binding(current))
            cold = resolve("cold", current, current_ticket)
            self.assertEqual((cold["status"], cold["value"], cold["target"], cold["height"]),
                             ("record", "192.0.2.45", current["view"]["target"], 112))
            point = initial["lease_outpoint"]
            lease = f"{point['txid']}:{point['vout']}"
            self.assertEqual(cold["control_outpoint"], lease)
            self.assertEqual((samples["cold"]["requests"], samples["cold"]["outputs"]), (1, 1))
            self.assertEqual(samples["cold"]["encodings"], ["gzip"])
            identity = _lookup_parts(endpoint, questions[-1], "identity")
            compact_question = questions[-1] | {"query": questions[-1]["query"] | {"route_encoding": "yns-gzip-v1"}}
            compact = _lookup_parts(endpoint, compact_question, "identity")
            gzip = _lookup_parts(endpoint, compact_question, "gzip")
            self.assertGreater(compact["shared_beef_bytes"], 0)
            self.assertEqual(identity["shared_beef_sha256"], compact["shared_beef_sha256"])
            self.assertEqual(identity["sdk_atomic_beef_sha256"], compact["sdk_atomic_beef_sha256"])
            self.assertLess(compact["brc24_context_bytes"], identity["brc24_context_bytes"])
            self.assertEqual(identity["brc24_context_bytes"], packed_sizes["settlement"])
            for field in ("request_bytes", "decoded_response_bytes", "decoded_response_sha256", "shared_beef_sha256",
                          "brc24_context_sha256", "sdk_atomic_beef_sha256", "outpoint"):
                self.assertEqual(gzip[field], compact[field], field)
            self.assertEqual((identity["outpoint"], compact["outpoint"], gzip["outpoint"]), (lease, lease, lease))
            self.assertEqual(compact["response_bytes"], compact["decoded_response_bytes"])
            self.assertLess(gzip["response_bytes"], gzip["decoded_response_bytes"])
            for field in ("request_bytes", "response_bytes", "decoded_response_bytes"):
                self.assertEqual(samples["cold"][field], gzip[field], field)

            def send_identity(origin, question):
                return send(origin, question, http_gzip=False)

            identity_client = YnsClient(wasm, send=send_identity, allowed_origins=[OLD], ns_cache=NSCache(),
                                        watermarks=SnapshotWatermarks(work / "identity-watermarks.sqlite"),
                                        cache_policy=CachePolicy(30, 5, 30), online_policy=policy)
            identity_cold = resolve("identity_cold", current, current_ticket, identity_client)
            for field in ("status", "name", "kind", "target", "height", "control_outpoint", "value"):
                self.assertEqual(identity_cold[field], cold[field], field)
            self.assertEqual((samples["identity_cold"]["requests"], samples["identity_cold"]["outputs"]), (1, 1))
            self.assertEqual(samples["identity_cold"]["encodings"], ["identity"])
            for field in ("request_bytes", "response_bytes", "decoded_response_bytes"):
                self.assertEqual(samples["identity_cold"][field], compact[field], field)

            warm = resolve("warm", current, current_ticket)
            self.assertEqual((warm["status"], warm["value"], warm["ns_source"]), ("record", "192.0.2.45", "cache"))
            for field in ("requests", "request_bytes", "response_bytes", "decoded_response_bytes"):
                self.assertEqual(samples["warm"][field], 0, field)
            dns = client.resolve(QUERY | {"profile": "dns/1"}, chain_config=current, _expected_ticket=current_ticket)
            self.assertEqual(dns["status"], "unsupported")
            self.assertNotIn("value", dns)
            self.assertEqual(len(traffic), 2)

            policy.approve(view_binding(current))
            with self.assertRaises(OnlinePolicyError):
                client.resolve(QUERY, chain_config=current, _expected_ticket=current_ticket)
            self.assertEqual(len(traffic), 2)
            policy.approve(view_binding(expiry))
            expiry_ticket, _ = policy.begin(view_binding(expiry))
            old = resolve("provider_still_at_delivery", expiry, expiry_ticket)
            self.assertEqual(old["status"], "evidence_unavailable")
            self.assertNotIn("value", old)
            self.assertEqual((samples["provider_still_at_delivery"]["requests"],
                              samples["provider_still_at_delivery"]["outputs"]), (1, 0))

            _, mirror = _host(stack, work / "mirror", providers["expiry"])
            endpoints[MIRROR] = mirror
            admitted_mirror = _submit(mirror, base64.b64decode(initial["beef_b64"], validate=True).hex())
            self.assertEqual(admitted_mirror["outputsToAdmit"], [point["vout"]])
            both = YnsClient(wasm, send=send, allowed_origins=[OLD, MIRROR], ns_cache=NSCache(),
                             watermarks=SnapshotWatermarks(work / "mirror-watermarks.sqlite"),
                             cache_policy=CachePolicy(30, 5, 30), online_policy=policy)
            failover = resolve("mirror_at_expiry", expiry, expiry_ticket, both)
            self.assertEqual((failover["status"], failover["target"], failover["height"]),
                             ("expired", expiry["view"]["target"], 132))
            self.assertNotIn("value", failover)
            self.assertEqual(failover["control_outpoint"], lease)
            self.assertEqual(samples["mirror_at_expiry"]["requests"], 2)
            self.assertEqual([(q["query"]["target"], q["query"]["height"]) for q in questions[-2:]],
                             [(expiry["view"]["target"], 132)] * 2)
            self.assertEqual([(row["origin"], row["outputs"]) for row in traffic[-2:]], [(OLD, 0), (MIRROR, 1)])
            self.assertEqual(traffic[-1]["encoding"], "gzip")

            _reload(process, provider_dir, providers["expiry"], status="view_activated", target=expiry["view"]["target"])
            late = resolve("expired", expiry, expiry_ticket)
            self.assertEqual((late["status"], late["target"], late["height"]),
                             ("expired", expiry["view"]["target"], 132))
            self.assertNotIn("value", late)
            self.assertEqual((samples["expired"]["requests"], samples["expired"]["outputs"]), (1, 1))
            self.assertEqual(samples["expired"]["encodings"], ["gzip"])

            if report := os.getenv("YNS_DIRECT_ONLINE_REPORT"):
                with Path(report).open("x", encoding="utf-8") as output:
                    json.dump({"http": samples, "delivery_wire": {"identity": identity, "compact": compact, "gzip": gzip},
                               "local_context_bytes": packed_sizes}, output, indent=2)


if __name__ == "__main__":
    unittest.main()
