// Replay the common cases against the unchanged #506 implementation.
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { loadResourceApp } from "../../projects/namespace/resolver/fourthgraph/namespace/resource_app.mjs";

const cli = fileURLToPath(new URL("../../projects/namespace/resolver/fourthgraph/namespace/call.mjs", import.meta.url));
const { modules, cases } = JSON.parse(readFileSync(new URL("vectors.json", import.meta.url)));
const root = mkdtempSync(tmpdir() + "/application-");
try {
  for (const c of cases) {
    const raw = Buffer.from(c.manifest), wasm = Buffer.from(modules[c.module], "hex");
    const input = Buffer.from(c.input);
    if (c.mode === "ordinary") {
      const readers = new Map(c.readers.map(name => [name, () => Buffer.alloc(0)]));
      const call = () => loadResourceApp(raw, c.approved, c.component, wasm, readers)(c.entry, input);
      if (c.error) assert.throws(call, /missing required resource/, c.id);
      else assert.deepEqual(call(), Buffer.from(c.output), c.id);
      continue;
    }
    writeFileSync(root + "/pure.wasm", wasm);
    writeFileSync(root + "/manifest.json", raw);
    const [name, op] = c.target.map(s => Buffer.from(s));
    const body = Buffer.concat([Buffer.of(name.length, op.length), name, op, input]);
    const size = Buffer.alloc(4);
    size.writeUInt32LE(body.length);
    const args = c.mode === "compute" ? ["--compute", c.component, c.entry] : [];
    const result = spawnSync(process.execPath,
      [cli, root + "/manifest.json", c.approved, "--session", ...args],
      { input: Buffer.concat([size, body]), timeout: 5000 });
    assert.ifError(result.error);
    const { status, stdout, stderr } = result;
    if (c.error === "Target") {
      assert.equal(status, 0, c.id);
      assert.equal(stdout[0], 1, c.id);
    } else if (c.error) {
      assert.equal(status, 1, c.id);
      const message = { Approval: "manifest does not match", Mode: "expected yns.application/3",
        Module: "module mismatch", Declaration: "invalid resource declaration",
        Duplicate: "duplicate declaration key", Entry: "unavailable ABI export",
        Imports: "computation requires no imports", Export: "missing ABI export" };
      assert.ok(stderr.toString().includes(message[c.error]), c.id + stderr);
    } else {
      assert.equal(status, 0, c.id + stderr);
      const output = Buffer.from(c.output);
      size.writeUInt32LE(output.length);
      assert.deepEqual(stdout, Buffer.concat([Buffer.of(0), size, output]), c.id);
    }
  }
  console.log(cases.length, "reference cases passed");
} finally {
  rmSync(root, { recursive: true, force: true });
}
