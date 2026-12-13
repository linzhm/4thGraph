import { readFile } from "node:fs/promises";
import { WASI } from "node:wasi";

const [, , modulePath, ...extraArgs] = process.argv;

if (extraArgs.length || modulePath === "--help") {
  console.error("Usage: node scripts/namespace-wasm.mjs [MODULE.wasm] < REQUEST.json");
  process.exit(extraArgs.length ? 2 : 0);
}

const artifact = modulePath ?? new URL(
  "../target/wasm32-wasip1/debug/namespace-reference.wasm",
  import.meta.url,
);

try {
  const wasi = new WASI({
    version: "preview1",
    args: ["namespace-reference"],
    returnOnExit: true,
  });
  const bytes = await readFile(artifact);
  const { instance } = await WebAssembly.instantiate(bytes, wasi.getImportObject());
  process.exitCode = wasi.start(instance);
} catch (error) {
  console.error(`namespace-wasm: ${error.message}`);
  process.exitCode = 2;
}
