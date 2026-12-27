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

export function loadResourceApp(raw, approved, name, wasm, grants = new Map(), dir = 3) {
  if (digest(raw) !== approved) throw Error("manifest mismatch");
  const manifest = JSON.parse(raw);
  const app = manifest.components?.[name];
  if (manifest.schema !== "yns.4thgraph-project/1" || app?.abi !== "yns.application/2" ||
      !Array.isArray(app.resources) || app.resources.some(key =>
        typeof key !== "string" || !/^[a-z][a-z0-9_-]{0,63}$/.test(key))) {
    throw Error("invalid resource declaration");
  }
  if (!Number.isInteger(dir) || dir < 3 || dir >= 32) throw Error("invalid preopen");
  if (wasm.length !== app.module.bytes || digest(wasm) !== app.module.sha256) {
    throw Error("module mismatch");
  }
  const module = new WebAssembly.Module(wasm);
  return (operation, input) => {
    if (!Object.hasOwn(app.entries, operation)) throw Error("unavailable ABI export");
    if (!input.length || input.length > limit) throw Error("invalid request size");
    const memory = () => Buffer.from(api.memory.buffer);
    const imports = directory(memory, dir, new Set(app.resources), grants);
    const { exports: api } = new WebAssembly.Instance(module, {
      wasi_snapshot_preview1: Object.assign(Object.create(null), imports),
    });
    api._initialize?.();
    const ptr = api.abi_buffer(input.length) >>> 0;
    if (!ptr) throw Error("module refused ABI allocation");
    memory().set(input, ptr);
    const result = BigInt.asUintN(64, api[operation](input.length));
    const size = Number(result & 0xffffffffn);
    if (!size || size > limit) throw Error("invalid ABI reply size");
    return Buffer.from(new Uint8Array(api.memory.buffer, Number(result >> 32n), size));
  };
}
