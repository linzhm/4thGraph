// BLS12-377 historical reactors use construct_lock in their private ABI.
import { readFileSync, openSync } from "node:fs";
import { devNull } from "node:os";
import { createHash } from "node:crypto";
import { WASI } from "node:wasi";

const [filename, digest, entry] = process.argv.slice(2);
const operations = ["recognize", "construct_lock", "assemble_unlock"];
if (!operations.includes(entry)) throw Error("unknown BLS12-377 legacy ABI entry");
const module = readFileSync(filename);
if (createHash("sha256").update(module).digest("hex") !== digest) throw Error("module digest mismatch");
const input = readFileSync(0);
const maxPayload = 8 * 1024 * 1024;
if (!input.length || input.length > maxPayload) throw Error("ABI message outside permitted size");

const sink = openSync(devNull, "r+");
const wasi = new WASI({version: "preview1", args: [], env: {}, preopens: {},
    stdin: sink, stdout: sink, stderr: sink, returnOnExit: true});
const {instance} = await WebAssembly.instantiate(module, wasi.getImportObject());
const api = instance.exports;
if (typeof api.prepare_spend !== "undefined" || ["abi_buffer", ...operations].some(key => typeof api[key] !== "function")) {
    throw Error("expected BLS12-377 legacy ABI exports");
}
wasi.initialize(instance);
const pointer = api.abi_buffer(input.length);
if (!pointer) throw Error("module refused request size");
new Uint8Array(api.memory.buffer, pointer, input.length).set(input);
const encoded = BigInt.asUintN(64, api[entry](input.length));
const size = Number(encoded & 0xffffffffn);
if (size > maxPayload) throw Error("oversize ABI result");
process.stdout.write(new Uint8Array(api.memory.buffer, Number(encoded >> 32n), size));
