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

const required = { abi: "yns.application/3", module, entries: { echo: "echo", probe: "probe" },
  resources: { echo: [], probe: ["base_url", "model"] } };
const v3 = manifest({ a: required });
const load = (bytes, bindings, code = wasm) =>
  loadResourceApp(bytes, digest(bytes), "a", code, bindings, 7);
assert.match(legacy(v3, "echo").stderr.toString(), /unsupported application ABI/);
const live = new Map();
const run = load(v3, live);
assert.deepEqual(run("echo", input), input);
assert.throws(() => run("probe", input), /missing required resource/);
live.set("base_url", () => assert.fail("preflight invoked a reader"));
live.set("model", 1);
assert.throws(() => run("probe", input), /missing required resource/);
live.set("base_url", () => Buffer.from("https://demo.invalid/"));
live.set("model", () => Buffer.from("demo-model"));
assert.deepEqual(run("probe", input), reply);
assert.throws(() => load(v3, new Map())("probe", input), /missing required resource/);
live.set("model", () => { live.clear(); return Buffer.from("demo-model"); });
assert.deepEqual(run("probe", Buffer.from("!")), reply);
assert.throws(() => run("probe", input), /missing required resource/);

// probe attempts both opens, while echo never opens its required reader.
const scoped = load(manifest({ a: { ...required, resources: { echo: ["model"], probe: [] } } }), live);
assert.throws(() => scoped("echo", input), /missing required resource/);
live.set("model", () => assert.fail("unexpected reader"));
assert.deepEqual(scoped("echo", input), input);
assert.deepEqual(scoped("probe", input), Buffer.of(7));

for (const resources of [undefined, [], null, { echo: [] }, { ...required.resources, extra: [] },
  ...["model", [1], ["../model"], ["model", "model"]].map(probe => ({ echo: [], probe }))]) {
  assert.throws(() => load(manifest({ a: { ...required, resources } })), /invalid resource declaration/);
}
for (const [key, duplicate] of [
  ['"components":', '"components":{},'],
  ['"a":', '"a":{},'],
  ['"abi":', '"abi":"yns.application/2",'],
  ['"entries":', '"entries":{},'],
  ['"echo":"echo"', '"echo":"other",'],
  ['"resources":', '"resources":{},'],
  ['"probe":[', '"pr\\u006fbe":[],'],
  ['"bytes":', '"bytes":1,'],
]) {
  assert.throws(() => load(Buffer.from(v3.toString().replace(key, duplicate + key))), /duplicate/);
}
assert.throws(() => load(manifest({ a: { ...required, entries: { echo: "probe", probe: "probe" } } })), /invalid/);
assert.throws(() => load(manifest({ a: { ...required, entries: { missing: "missing" },
  resources: { missing: [] } } })), /export/);
assert.throws(() => loadResourceApp(v3, digest(raw), "a", wasm), /manifest mismatch/);
assert.throws(() => load(v3, live, input), /module mismatch/);

// A minimal module whose start function traps. Its exports are never called.
const trap = Buffer.from([
  0,97,115,109,1,0,0,0,
  1,4,1,96,0,0, 3,2,1,0, 5,3,1,0,1,
  7,30,3, 6,...Buffer.from("memory"),2,0,
  10,...Buffer.from("abi_buffer"),0,0, 4,...Buffer.from("echo"),0,0,
  8,1,0, 10,5,1,3,0,0,11,
]);
const beforeStart = load(manifest({ a: { ...required,
  module: { ...module, bytes: trap.length, sha256: digest(trap) },
  entries: { echo: "echo" }, resources: { echo: ["model"] },
} }), live, trap);
assert.throws(() => beforeStart("echo", input), WebAssembly.RuntimeError);
live.clear();
assert.throws(() => beforeStart("echo", input), /missing required resource/);

// A trailing /2 must not hide an earlier /3 at any selection level.
const second = JSON.stringify(app);
const third = JSON.stringify(required);
const select = fields => Buffer.from('{"schema":"yns.4thgraph-project/1",' + fields + '}');
for (const fields of [
  '"components":{"a":' + third + '},"components":{"a":' + second + '}',
  '"components":{"a":' + third + ',"\\u0061":' + second + '}',
  '"components":{"a":{"\\u0061bi":"yns.application/3",' + second.slice(1) + '}',
]) {
  assert.throws(() => load(select(fields)), /duplicate/);
}
const mixed = select('"components":{"a":' + second + ',"b":' + third + ',"b":' + second + '}');
assert.deepEqual(load(mixed)("probe", input), Buffer.of(7));

// No imports. abi_buffer(n) returns 8, echo(n) returns (8 << 32) | n.
const pure = Buffer.from([
  0,97,115,109,1,0,0,0,
  1,11,2,96,1,127,1,127,96,1,127,1,126,
  3,3,2,0,1, 5,3,1,0,1,
  7,30,3, 6,...Buffer.from("memory"),2,0,
  10,...Buffer.from("abi_buffer"),0,0, 4,...Buffer.from("echo"),0,1,
  10,20,2,4,0,65,8,11,13,0,66,128,128,128,128,128,1,32,0,173,132,11,
]);
const component = { ...required, module: { ...module, file: "pure.wasm",
  bytes: pure.length, sha256: digest(pure) }, entries: { echo: "echo" },
  resources: { echo: ["delivery"] } };
const bundle = manifest({ a: component });
writeFileSync(dir + "/pure.wasm", pure);
assert.throws(() => load(bundle, undefined, pure)("echo", input), /missing required resource/);
const frame = (name, op) => {
  const body = Buffer.concat([Buffer.of(name.length, op.length), Buffer.from(name + op), input]);
  return Buffer.concat([Buffer.of(body.length,0,0,0), body]);
};
function cli(bytes, args, request = frame("a", "echo")) {
  const path = dir + "/manifest.json";
  writeFileSync(path, bytes);
  return spawnSync(process.execPath, ["--no-warnings", "fourthgraph/namespace/call.mjs",
    path, digest(bytes), ...args], { input: request });
}
const fixed = ["--session", "--compute", "a", "echo"];
const computed = cli(bundle, fixed);
assert.equal(computed.status, 0, computed.stderr.toString());
assert.deepEqual(computed.stdout, Buffer.concat([Buffer.of(0,5,0,0,0), input]));
assert.equal(cli(bundle, ["--inspect"]).status, 0);
assert.match(legacy(bundle, "echo").stderr.toString(), /unsupported application ABI/);
assert.equal(cli(bundle, ["--session"]).stdout[0], 1);
assert.match(cli(raw, fixed).stderr.toString(), /expected yns.application/);
assert.match(cli(v3, fixed).stderr.toString(), /requires no imports/);
assert.match(cli(bundle, [...fixed.slice(0, -1), "other"]).stderr.toString(), /unavailable/);
for (const args of [fixed, ["--inspect"]]) {
  const duplicate = Buffer.from(bundle.toString().replace('"resources":', '"resources":{}, "resources":'));
  assert.match(cli(duplicate, args).stderr.toString(), /duplicate/);
  const changed = manifest({ a: { ...component, module: { ...component.module, bytes: 0 } } });
  assert.match(cli(changed, args).stderr.toString(), /module mismatch/);
}
const retry = cli(bundle, fixed, Buffer.concat([
  frame("b", "echo"), frame("a", "other"), frame("a", "echo"),
]));
assert.equal(retry.status, 0);
let remaining = retry.stdout;
for (let i = 0; i < 2; i++) {
  assert.equal(remaining[0], 1);
  remaining = remaining.subarray(5 + remaining.readUInt32LE(1));
}
assert.deepEqual(remaining, computed.stdout);

// A synthetic native provider owns the effect. Only assembly sees the node.
const deliveries = [];
const nodes = new Map();
function publish() {
  const [key] = JSON.parse(bundle).components.a.resources.echo;
  const node = nodes.get(key);
  if (!node) return undefined;
  return () => {
    if (nodes.get(key) !== node) throw Error("withdrawn");
    const result = cli(bundle, fixed);
    assert.equal(result.status, 0);
    assert.deepEqual(result.stdout, computed.stdout);
    node.submit(result.stdout.subarray(5));
  };
}
assert.equal(publish(), undefined);
assert.deepEqual(deliveries, []);
nodes.set("delivery", { submit: bytes => deliveries.push(bytes) });
const deliver = publish();
deliver();
nodes.clear();
assert.throws(deliver, /withdrawn/);
assert.deepEqual(deliveries, [input]);

const legacySession = cli(manifest({ a: { abi: "yns.application/1", module,
  entries: { echo: "echo" } } }), ["--session"]);
assert.equal(legacySession.status, 0);
assert.deepEqual(legacySession.stdout, computed.stdout);
