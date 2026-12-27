import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { loadResourceApp } from "../fourthgraph/namespace/resource_app.mjs";

const digest = bytes => createHash("sha256").update(bytes).digest("hex");
const dir = "../../../workspace/499";
const wasm = readFileSync(dir + "/guest.wasm");
const module = { file: "guest.wasm", bytes: wasm.length, sha256: digest(wasm) };
const app = { abi: "yns.application/2", module, entries: { probe: "probe" },
  resources: ["base_url", "model"] };
const manifest = components => Buffer.from(JSON.stringify({ schema: "yns.4thgraph-project/1", components }));
const raw = manifest({ a: app, b: app });
const input = Buffer.from("hello");
const grants = new Map([
  ["base_url", () => Buffer.from("https://demo.invalid/")],
  ["model", () => Buffer.from("demo-model")],
  ["admin", () => assert.fail("undeclared reader")],
]);
const a = loadResourceApp(raw, digest(raw), "a", wasm, grants, 7);
const b = loadResourceApp(raw, digest(raw), "b", wasm);
const reply = a("probe", input);
assert.equal(reply[0], 7);
assert.deepEqual(b("probe", input), Buffer.of(3));
grants.set("model", () => {
  grants.clear();
  return Buffer.from("demo-model");
});
assert.deepEqual(a("probe", Buffer.from("!")), reply);
assert.deepEqual(a("probe", input), Buffer.of(7));
assert.equal(reply.subarray(1).toString(), "https://demo.invalid/demo-model");
assert.throws(() => loadResourceApp(raw, "", "a", wasm), /manifest mismatch/);
assert.throws(() => loadResourceApp(raw, digest(raw), "a", input), /module mismatch/);

function legacy(bytes, entry) {
  const path = dir + "/manifest.json";
  writeFileSync(path, bytes);
  return spawnSync(process.execPath, ["--no-warnings", "fourthgraph/namespace/call.mjs",
    path, digest(bytes), "a", entry], { input });
}
assert.match(legacy(raw, "probe").stderr.toString(), /unsupported application ABI/);
const old = legacy(manifest({ a: { abi: "yns.application/1", module, entries: { echo: "echo" } } }), "echo");
assert.equal(old.status, 0, old.stderr.toString());
assert.deepEqual(old.stdout, input);
