import { createHash } from "node:crypto";
import { once } from "node:events";
import { closeSync, openSync } from "node:fs";
import { readFile, realpath } from "node:fs/promises";
import { devNull } from "node:os";
import { dirname, resolve, sep } from "node:path";
import { WASI } from "node:wasi";

const maximum = 8 * 1024 * 1024;
const maximumNativeTail = 24 * 1024 * 1024;
const maximumSessionFrame = maximumNativeTail + 512;
const maximumError = 4096;
const digest = (bytes) => createHash("sha256").update(bytes).digest("hex");

async function* sessionFrames(stdin) {
  const prefix = Buffer.allocUnsafe(4);
  let frame = prefix;
  let filled = 0;
  for await (const chunk of stdin) {
    for (let offset = 0; offset < chunk.length;) {
      const size = Math.min(frame.length - filled, chunk.length - offset);
      chunk.copy(frame, filled, offset, offset + size);
      filled += size;
      offset += size;
      if (filled !== frame.length) continue;
      if (frame === prefix) {
        const length = prefix.readUInt32LE();
        if (length < 4 || length > maximumSessionFrame) throw Error("invalid ABI session frame length");
        frame = Buffer.allocUnsafe(length);
      } else {
        yield frame;
        frame = prefix;
      }
      filled = 0;
    }
  }
  if (frame !== prefix || filled !== 0) throw Error("truncated ABI session frame");
}

async function writeOutput(bytes) {
  if (!process.stdout.write(bytes)) await once(process.stdout, "drain");
}

async function runSession(dispatch) {
  const encoder = new TextEncoder();
  for await (const frame of sessionFrames(process.stdin)) {
    const [componentBytes, operationBytes] = frame;
    const operationOffset = 2 + componentBytes;
    const requestOffset = operationOffset + operationBytes;
    if (!componentBytes || !operationBytes || requestOffset > frame.length ||
        frame.subarray(2, requestOffset).some(byte => byte > 0x7f)) {
      throw Error("invalid ABI session operation names");
    }
    const componentName = frame.toString("ascii", 2, operationOffset);
    const operation = frame.toString("ascii", operationOffset, requestOffset);
    let status = 0;
    let payload;
    try {
      payload = await dispatch(componentName, operation, frame.subarray(requestOffset));
    } catch (error) {
      status = 1;
      const message = Buffer.alloc(maximumError);
      const { written } = encoder.encodeInto(error.message || "WASM call failed", message);
      payload = message.subarray(0, written);
    }
    const header = Buffer.allocUnsafe(5);
    header[0] = status;
    header.writeUInt32LE(payload.length, 1);
    await writeOutput(header);
    await writeOutput(payload);
  }
}

function selectOperation(manifest, componentName, operation) {
  const component = Object.hasOwn(manifest.components, componentName) && manifest.components[componentName];
  if (!component || !Object.hasOwn(component.entries, operation)) throw Error("unavailable ABI export");
  const contract = component.abi === "4thgraph.project-contract/1";
  if (!contract && !["yns.application/1", "yns.confirmation-receipt/1"].includes(component.abi)) {
    throw Error("unsupported application ABI");
  }
  const nativeTail = component.abi === "yns.confirmation-receipt/1" &&
    ["verify_native_tail", "verify_outpoint_tail", "verify_lease_suffix"].includes(operation);
  return { componentName, operation, component, contract, nativeTail,
    transferLimit: nativeTail ? maximumNativeTail : maximum };
}

async function invoke(module, selected, input) {
  const { component, operation, contract, nativeTail, transferLimit } = selected;
  const sandbox = openSync(devNull, "r+");
  try {
    const wasi = new WASI({ version: "preview1", args: [], env: {}, preopens: {},
      stdin: sandbox, stdout: sandbox, stderr: sandbox, returnOnExit: true });
    const imports = wasi.getImportObject();
    let instance;
    if (contract) {
      imports.fourthgraph = {
        hash160(pointer, size, target) {
          const bytes = new Uint8Array(instance.exports.memory.buffer, pointer >>> 0, size >>> 0);
          const sha = createHash("sha256").update(bytes).digest();
          const result = createHash("ripemd160").update(sha).digest();
          new Uint8Array(instance.exports.memory.buffer, target >>> 0, result.length).set(result);
        },
      };
    }
    instance = await WebAssembly.instantiate(module, imports);
    wasi.initialize(instance);
    const api = instance.exports;
    const pointer = api.abi_buffer(input.length) >>> 0;
    if (!pointer) throw Error("module refused ABI allocation");
    new Uint8Array(api.memory.buffer, pointer, input.length).set(input);
    const result = BigInt.asUintN(64, api[operation](input.length));
    const size = Number(result & 0xffffffffn);
    if (result === 0n && component.abi === "yns.confirmation-receipt/1") {
      const proof = nativeTail ? "native tail" : operation === "verify_spend_checkpoint" ? "shared spend" : "confirmation";
      throw Error(`${proof} proof rejected`);
    }
    if (!size || size > transferLimit) throw Error("invalid ABI reply size");
    const bytes = new Uint8Array(api.memory.buffer, Number(result >> 32n), size);
    return Buffer.from(bytes);
  } finally {
    closeSync(sandbox);
  }
}

async function run() {
  const [file, approved, componentName, operation, ...extra] = process.argv.slice(2);
  const inspect = componentName === "--inspect";
  const session = componentName === "--session";
  const compute = session && operation === "--compute" && extra.length === 2 && extra.every(Boolean);
  const ordinary = !extra.length && (inspect || session ? operation === undefined : componentName && operation);
  if (!file || !/^[0-9a-f]{64}$/.test(approved ?? "") || !(ordinary || compute)) {
    throw Error("usage: call.mjs MANIFEST APPROVED_SHA256 (COMPONENT EXPORT | --inspect | --session [--compute COMPONENT EXPORT])");
  }
  const path = await realpath(file);
  const root = dirname(path);
  const raw = await readFile(path);
  if (digest(raw) !== approved) throw Error("manifest does not match local approval");
  const manifest = JSON.parse(raw);
  if (manifest.schema !== "yns.4thgraph-project/1") throw Error("unsupported project manifest");

  const modules = new Map();
  async function load(name, component, fixedOperation) {
    if (modules.has(name)) return modules.get(name);
    const target = await realpath(resolve(root, component.module.file));
    if (!target.startsWith(root + sep)) throw Error("module outside project bundle");
    const bytes = await readFile(target);
    if (component.abi === "yns.application/3") {
      const { prepareComputation } = await import("./resource_app.mjs");
      return prepareComputation(raw, approved, name, bytes, fixedOperation);
    }
    if (bytes.length !== component.module.bytes || digest(bytes) !== component.module.sha256) {
      throw Error("module does not match approved artifact");
    }
    const module = await WebAssembly.compile(bytes);
    const exports = new Map(WebAssembly.Module.exports(module).map(({ name, kind }) => [name, kind]));
    const required = ["abi_buffer", ...Object.keys(component.entries)];
    if (exports.get("memory") !== "memory" || required.some(name => exports.get(name) !== "function")) {
      throw Error("approved ABI exports are missing");
    }
    if (session) modules.set(name, module);
    return module;
  }

  const select = (name, entry) => selectOperation(manifest, name, entry);
  const call = async (selected, input) => {
    if (!input.length) throw Error("empty ABI request");
    if (input.length > selected.transferLimit) throw Error("request exceeds ABI limit");
    const module = await load(selected.componentName, selected.component);
    return invoke(module, selected, input);
  };

  if (inspect) {
    for (const [name, component] of Object.entries(manifest.components)) await load(name, component);
    return;
  }
  if (compute) {
    const [name, entry] = extra;
    const component = Object.hasOwn(manifest.components, name) && manifest.components[name];
    if (component?.abi !== "yns.application/3") throw Error("expected yns.application/3");
    const calculate = await load(name, component, entry);
    await runSession((requested, operation, input) => {
      if (requested !== name || operation !== entry) throw Error("unavailable ABI export");
      return calculate(input);
    });
    return;
  }
  if (session) {
    await runSession((name, entry, input) => call(select(name, entry), input));
    return;
  }
  const selected = select(componentName, operation);
  const chunks = [];
  let length = 0;
  for await (const chunk of process.stdin) {
    length += chunk.length;
    if (length > selected.transferLimit) throw Error("request exceeds ABI limit");
    chunks.push(chunk);
  }
  await writeOutput(await call(selected, Buffer.concat(chunks, length)));
}

try {
  await run();
} catch (error) {
  console.error(`YNS ABI: ${error.message}`);
  process.exitCode = 1;
}
