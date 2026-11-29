// Invoke one pinned WASI reactor with the same pointer/length ABI as project contracts.
import { createHash } from "node:crypto";
import { openSync, readFileSync } from "node:fs";
import { devNull } from "node:os";
import { WASI } from "node:wasi";

const [filename, digest, operation] = process.argv.slice(2);
const entries = ["construct_lock", "recognize", "assemble_unlock"];
const limit = 8 * 1024 * 1024;
if (!entries.includes(operation)) throw Error("unknown Groth16 template operation");
const raw = readFileSync(filename);
if (createHash("sha256").update(raw).digest("hex") !== digest) throw Error("module digest mismatch");
const input = readFileSync(0);
if (input.length === 0 || input.length > limit) throw Error("request outside ABI size limit");
const sink = openSync(devNull, "r+");
const wasi = new WASI({ version: "preview1", args: [], env: {}, preopens: {},
                        stdin: sink, stdout: sink, stderr: sink, returnOnExit: true });
const { instance } = await WebAssembly.instantiate(raw, wasi.getImportObject());
const api = instance.exports;
if ([...entries, "abi_buffer"].some(name => typeof api[name] !== "function")) {
    throw Error("missing template ABI export");
}
wasi.initialize(instance);
const pointer = api.abi_buffer(input.length);
if (!pointer) throw Error("reactor refused request size");
new Uint8Array(api.memory.buffer, pointer, input.length).set(input);
const encoded = BigInt.asUintN(64, api[operation](input.length));
const size = Number(encoded & 0xffffffffn);
if (size > limit) throw Error("result outside ABI size limit");
process.stdout.write(new Uint8Array(api.memory.buffer, Number(encoded >> 32n), size));
