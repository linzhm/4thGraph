import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { delimiter, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  FoundryClient, FoundryError, foundryCommandTransport,
  type FoundryAcceptedOutput, type FoundryObject,
} from "../typescript/index.ts";

test("Foundry client preserves the versioned request and the host error", () => {
  const output = { outpoint: `${"01".repeat(32)}:0`, output_sha256: "02".repeat(32),
    profile_sha256: "03".repeat(32) };
  const units = "9007199254740993";
  const receipt = { outpoint: output.outpoint, output_sha256: output.output_sha256,
    units, provenance: null, inclusion: null, spend: null };
  const client = new FoundryClient("configured-profile", raw => {
    const request = JSON.parse(raw);
    assert.equal(request.version, "foundry.app/1");
    assert.equal(request.profile, "configured-profile");
    if (request.method === "validate") {
      assert.deepEqual(request.input, { operation: "receive", output, evidence: {}, expected_units: units });
      return JSON.stringify({ version: "foundry.app/1", ok: true, result: receipt });
    }
    assert.equal(request.method, "prepare");
    assert.deepEqual(request.input, { operation: "unfreeze", intent: {} });
    return JSON.stringify({ version: "foundry.app/1", ok: false,
      error: { code: "UnsupportedCapability", message: "unfreeze is unavailable" } });
  });

  assert.deepEqual(client.validate("receive", output, {}, units), receipt);
  assert.throws(() => client.prepare("unfreeze", {}), error => error instanceof FoundryError &&
    error.code === "UnsupportedCapability" && error.message === "unfreeze is unavailable");
});

test("Foundry command transport exchanges one raw request with the configured host", () => {
  const transport = foundryCommandTransport(process.execPath,
    ["-e", "process.stdin.pipe(process.stdout)"]);
  assert.equal(transport('{"test":1}'), '{"test":1}');
});

type FoundryFixture = {
  profile: string;
  approvals: FoundryObject;
  evidence: FoundryObject;
  issue_intent: FoundryObject;
  burn_intent: FoundryObject;
  issued_output: FoundryAcceptedOutput;
  change_output: FoundryAcceptedOutput;
  issue_transaction: string;
  burn_transaction: string;
  build_lock_input: { template: string; params: Record<string, string> };
};

test("TypeScript runs the shared issuance and partial burn case through Foundry", () => {
  const root = fileURLToPath(new URL("../../", import.meta.url));
  const fixtureDirectory = join(root, "sdk/interop/foundry-app");
  const fixture: FoundryFixture = JSON.parse(readFileSync(join(fixtureDirectory, "cctp-case.json"), "utf8"));
  const transport = foundryCommandTransport(process.env.SCRIPT_LAB_SDK_PYTHON ?? "python3",
    ["-B", join(fixtureDirectory, "fixture_host.py")],
    { cwd: root, env: { ...process.env, PYTHONPATH: [join(root, "src"), root].join(delimiter) } });
  const client = new FoundryClient(fixture.profile, transport);
  const capabilities = client.capabilities();
  assert.equal(capabilities.pin.profile_sha256, fixture.issued_output.profile_sha256);
  assert.equal(capabilities.prepare_received_output, true);
  assert.deepEqual(capabilities.operations, [
    { operation: "build_lock", phase: "prepare" },
    { operation: "burn", phase: "assemble" },
    { operation: "burn", phase: "prepare" },
    { operation: "issue", phase: "assemble" },
    { operation: "issue", phase: "prepare" },
    { operation: "receive", phase: "validate" },
    { operation: "recognize", phase: "validate" },
    { operation: "verify", phase: "validate" },
  ]);

  const lock = client.buildLock(fixture.build_lock_input.template, fixture.build_lock_input.params);
  assert.deepEqual(lock.original, { status: "Built", script_pubkey: "6a" });

  const issue = client.prepare("issue", fixture.issue_intent);
  assert.throws(() => client.assemble({ ...issue, candidate: issue.candidate + "00" }, fixture.approvals),
    error => error instanceof FoundryError && error.code === "CandidateMismatch");
  const issuance = client.assemble(issue, fixture.approvals);
  assert.equal(issuance.transaction, fixture.issue_transaction);
  assert.deepEqual(issuance.effects, {
    minted_units: "100", burned_units: "0", consumed_outpoints: [],
    outputs: [{ ...fixture.issued_output, units: "100" }],
  });
  assert.equal(client.validate("verify", fixture.issued_output, fixture.evidence, "100").units, "100");

  const burn = client.assemble(client.prepare("burn", fixture.burn_intent), fixture.approvals);
  assert.equal(burn.transaction, fixture.burn_transaction);
  assert.deepEqual(burn.effects, {
    minted_units: "0", burned_units: "40", consumed_outpoints: [fixture.issued_output.outpoint],
    outputs: [{ ...fixture.change_output, units: "60" }],
  });
  assert.deepEqual(client.recognize(burn.transaction, 0).original,
    { status: "Match", outpoint: fixture.change_output.outpoint });

  assert.deepEqual(client.validate("receive", fixture.change_output, fixture.evidence, "60"), {
    outpoint: fixture.change_output.outpoint, output_sha256: fixture.change_output.output_sha256,
    units: "60", provenance: null, inclusion: null, spend: null,
  });
  assert.throws(() => client.validate("verify", fixture.change_output, fixture.evidence, "61"),
    error => error instanceof FoundryError && error.code === "InvalidRequest" && /units/.test(error.message));
  assert.deepEqual(client.prepareReceivedOutput(fixture.change_output), {
    kind: "prepare_receipt", output: fixture.change_output,
    input_refs: [`local:${fixture.change_output.outpoint}`],
  });

  for (const operation of ["freeze", "unfreeze", "seize"] as const) {
    assert.throws(() => client.prepare(operation, {}),
      error => error instanceof FoundryError && error.code === "UnsupportedCapability");
  }
});
