// Opt-in resolver candidate. The host supplies approved bytes and an
// installation-scoped live map of names to synchronous snapshot readers.
import { createHash } from "node:crypto";

const digest = bytes => createHash("sha256").update(bytes).digest("hex");
const limit = 8 * 1024 * 1024;
const root = Buffer.from("/resources");
const BADF = 8, INVAL = 28, NOENT = 44, NOTCAPABLE = 76;

function directory(memory, dir, names, grants) {
  const files = new Map();
  let next = dir + 1;
  let remaining = limit;
  return {
    fd_prestat_get(fd, out) {
      if (fd !== dir) return BADF;
      memory().writeUInt32LE(0, out);
      memory().writeUInt32LE(root.length, out + 4);
      return 0;
    },
    fd_prestat_dir_name(fd, out, len) {
      if (fd !== dir) return BADF;
      if (len < root.length) return INVAL;
      memory().set(root, out);
      return 0;
    },
    path_open(fd, flags, ptr, len, mode, rights, inherit, options, out) {
      if (fd !== dir) return BADF;
      if (flags || mode || rights !== 2n || inherit || options) return NOTCAPABLE;
      if ((len >>> 0) > 64) return NOENT;
      const bytes = new Uint8Array(memory().buffer, ptr >>> 0, len >>> 0);
      const name = Buffer.from(bytes).toString("latin1");
      if (!names.has(name)) return NOENT;
      const read = grants.get(name);
      if (!read) return NOTCAPABLE;
      if (files.size >= 32) return 33; // MFILE
      const snapshot = read();
      if (!(snapshot instanceof Uint8Array) || snapshot.length > remaining) throw Error("invalid snapshot");
      memory().writeUInt32LE(next, out);
      remaining -= snapshot.length;
      files.set(next++, { data: Buffer.from(snapshot), offset: 0 });
      return 0;
    },
    fd_read(fd, vectors, count, out) {
      const file = files.get(fd);
      if (!file) return BADF;
      const mem = memory();
      const start = file.offset;
      for (let i = 0; i < (count >>> 0) && file.offset < file.data.length; i++) {
        const ptr = mem.readUInt32LE(vectors + i * 8);
        const len = mem.readUInt32LE(vectors + i * 8 + 4);
        const chunk = file.data.subarray(file.offset, file.offset + len);
        mem.set(chunk, ptr);
        file.offset += chunk.length;
      }
      mem.writeUInt32LE(file.offset - start, out);
      return 0;
    },
    fd_close(fd) {
      const file = files.get(fd);
      if (!file) return BADF;
      remaining += file.data.length;
      files.delete(fd);
      return 0;
    },
  };
}

// JSON.parse validates syntax but collapses repeated keys. Scan the original
// tokens before choosing an ABI. Only /3 enforces the deeper field checks.
function checkSelection(raw, name) {
  let duplicateField = false;
  const stack = [];
  for (const [token] of String(raw).matchAll(/"(?:\\.|[^"\\])*"\s*:?|[{}\[\]]/g)) {
    const parent = stack.at(-1);
    if (token === "}" || token === "]") {
      stack.pop();
    } else if (token === "{" || token === "[") {
      let scope;
      if (!parent) scope = "root";
      else if (parent.scope === "root" && parent.key === "components") scope = "components";
      else if (parent.scope === "components" && parent.key === name) scope = "app";
      else if (parent.scope === "app" && ["entries", "resources", "module"].includes(parent.key)) {
        scope = "fields";
      }
      stack.push({ scope, seen: scope && new Set() });
    } else if (parent?.scope && token.endsWith(":")) {
      const key = JSON.parse(token.slice(0, -1));
      parent.key = key;
      if (parent.scope === "root" && !["components", "schema"].includes(key)) continue;
      if (parent.scope === "components" && key !== name) continue;
      if (parent.seen.has(key)) {
        if (parent.scope === "root" || parent.scope === "components" ||
            (parent.scope === "app" && key === "abi")) {
          throw Error("duplicate declaration key");
        }
        duplicateField = true;
      }
      parent.seen.add(key);
    }
  }
  return duplicateField;
}

const record = value => value !== null && typeof value === "object" && !Array.isArray(value);
const validName = key => typeof key === "string" && /^[a-z][a-z0-9_-]{0,63}$/.test(key);

function requirements(app) {
  const { entries, resources } = app;
  if (!record(entries) || !record(resources) || !record(app.module) ||
      !Object.keys(entries).length || Object.keys(entries).length !== Object.keys(resources).length) {
    throw Error("invalid resource declaration");
  }
  const operations = new Map();
  for (const [op, entry] of Object.entries(entries)) {
    const names = resources[op];
    if (!op || entry !== op || !Object.hasOwn(resources, op) || !Array.isArray(names) ||
        !names.every(validName) || new Set(names).size !== names.length) {
      throw Error("invalid resource declaration");
    }
    operations.set(op, new Set(names));
  }
  return operations;
}

function verify(raw, approved, name, wasm, dir) {
  if (digest(raw) !== approved) throw Error("manifest mismatch");
  const manifest = JSON.parse(raw);
  const duplicateField = checkSelection(raw, String(name));
  const app = manifest.components?.[name];
  const v3 = app?.abi === "yns.application/3";
  const invalid = () => { throw Error("invalid resource declaration"); };
  if (manifest.schema !== "yns.4thgraph-project/1") invalid();
  let operations;
  if (v3) {
    if (!record(manifest.components) || typeof name !== "string" ||
        !Object.hasOwn(manifest.components, name)) invalid();
    if (duplicateField) throw Error("duplicate declaration key");
    operations = requirements(app);
  } else if (app?.abi !== "yns.application/2" || !Array.isArray(app.resources) ||
             !app.resources.every(validName)) {
    invalid();
  }
  if (!Number.isInteger(dir) || dir < 3 || dir >= 32) throw Error("invalid preopen");
  if (wasm.length !== app.module.bytes || digest(wasm) !== app.module.sha256) {
    throw Error("module mismatch");
  }
  const module = new WebAssembly.Module(wasm);
  if (v3) {
    const exports = new Map(WebAssembly.Module.exports(module).map(({ name, kind }) => [name, kind]));
    if (exports.get("memory") !== "memory" ||
        ["abi_buffer", ...operations.keys()].some(key => exports.get(key) !== "function")) {
      throw Error("missing ABI export");
    }
  }
  return { module, operations, app };
}

function exchange(api, operation, input) {
  api._initialize?.();
  const ptr = api.abi_buffer(input.length) >>> 0;
  if (!ptr) throw Error("module refused ABI allocation");
  Buffer.from(api.memory.buffer).set(input, ptr);
  const result = BigInt.asUintN(64, api[operation](input.length));
  const size = Number(result & 0xffffffffn);
  if (!size || size > limit) throw Error("invalid ABI reply size");
  return Buffer.from(new Uint8Array(api.memory.buffer, Number(result >> 32n), size));
}

// Internal adapter for call.mjs. Inspection never instantiates the module.
export function prepareComputation(raw, approved, name, wasm, operation) {
  const { module, operations } = verify(raw, approved, name, wasm, 3);
  if (!operations) throw Error("expected yns.application/3");
  if (operation === undefined) return;
  if (!operations.has(operation)) throw Error("unavailable ABI export");
  if (WebAssembly.Module.imports(module).length) throw Error("computation requires no imports");
  return input => {
    if (!input.length || input.length > limit) throw Error("invalid request size");
    return exchange(new WebAssembly.Instance(module).exports, operation, input);
  };
}

export function loadResourceApp(raw, approved, name, wasm, grants = new Map(), dir = 3) {
  const { module, operations, app } = verify(raw, approved, name, wasm, dir);
  const v3 = operations !== undefined;
  return (operation, input) => {
    if (v3 ? !operations.has(operation) : !Object.hasOwn(app.entries, operation)) {
      throw Error("unavailable ABI export");
    }
    if (!input.length || input.length > limit) throw Error("invalid request size");
    const memory = () => Buffer.from(api.memory.buffer);
    const names = v3 ? operations.get(operation) : new Set(app.resources);
    // Only trusted assembly can populate this installation's live reader map.
    // Even a Wasm start function must not run before this check.
    if (v3) {
      for (const key of names) {
        if (typeof grants.get(key) !== "function") throw Error("missing required resource");
      }
    }
    const imports = directory(memory, dir, names, grants);
    const { exports: api } = new WebAssembly.Instance(module, {
      wasi_snapshot_preview1: Object.assign(Object.create(null), imports),
    });
    return exchange(api, operation, input);
  };
}
