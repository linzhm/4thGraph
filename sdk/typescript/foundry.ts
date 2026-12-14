import { spawnSync } from "node:child_process";

export const FOUNDRY_APP_VERSION = "foundry.app/1";

export type FoundryJson = null | boolean | number | string | FoundryJson[] | FoundryObject;
export type FoundryObject = { [key: string]: FoundryJson };
export type FoundryTransport = (request: string) => string;

export type FoundryTransactionOperation = "issue" | "transfer" | "burn" | "freeze" | "unfreeze" | "seize";
export type FoundryValidationOperation = "receive" | "verify";
export type FoundryTemplateOperation = "build_lock" | "recognize";
export type FoundryOperation = FoundryTransactionOperation | FoundryValidationOperation | FoundryTemplateOperation;
export type FoundryPhase = "prepare" | "assemble" | "validate";

export type FoundryAdapterPin = {
  protocol: string;
  profile_sha256: string;
  artifact_sha256: string;
  project_abi: string;
  contract_version: number;
};

export type FoundryCapabilities = {
  pin: FoundryAdapterPin;
  operations: { operation: FoundryOperation; phase: FoundryPhase }[];
  prepare_received_output: boolean;
};

export type FoundryAcceptedOutput = {
  outpoint: string;
  output_sha256: string;
  profile_sha256: string;
};

export type FoundryTemplateResult = {
  operation: FoundryTemplateOperation;
  pin: FoundryAdapterPin;
  status: string;
  original: FoundryObject;
};

export type FoundryPrepared = {
  operation: FoundryTransactionOperation;
  pin: FoundryAdapterPin;
  candidate: string;
  candidate_sha256: string;
  original: FoundryObject;
};

export type FoundryEffects = {
  consumed_outpoints: string[];
  minted_units: string;
  burned_units: string;
  outputs: (FoundryAcceptedOutput & { units: string })[];
};

export type FoundryAssembled = {
  preparation: FoundryPrepared;
  transaction: string;
  effects: FoundryEffects;
  original: FoundryObject;
};

export type FoundryReceipt = {
  outpoint: string;
  output_sha256: string | null;
  units: string | null;
  provenance: "script-replay" | "proof" | null;
  inclusion: { evidence: string; confirmations: number | null } | null;
  spend: { status: "spent" | "unspent"; tip_hash: string; source: string; evidence_id: string } | null;
};

export type FoundryReceiptPlan = { output: FoundryAcceptedOutput } & (
  { kind: "reuse_verified_receipt"; receipt_ref: string } |
  { kind: "prepare_receipt" | "missing_receipt_prerequisite"; input_refs: string[] }
);

export class FoundryError extends Error {
  readonly code: string;

  constructor(code: string, message: string) {
    super(message);
    this.name = "FoundryError";
    this.code = code;
  }
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Use a locally configured executable as an application transport. */
export function foundryCommandTransport(executable: string, args: readonly string[] = [],
                                        options: { cwd?: string; env?: NodeJS.ProcessEnv } = {}): FoundryTransport {
  const commandArgs = [...args];
  return request => {
    const child = spawnSync(executable, commandArgs, {
      ...options, input: request, encoding: "utf8", maxBuffer: 128 * 1024 * 1024,
    });
    if (child.error) throw child.error;
    if (child.status !== 0) throw new Error(`Local Foundry host exited with ${child.signal ?? child.status}`);
    return child.stdout;
  };
}

/** Call the selected Foundry profile through the host's application boundary. */
export class FoundryClient {
  readonly #profile: string;
  readonly #transport: FoundryTransport;

  constructor(profile: string, transport: FoundryTransport) {
    this.#profile = profile;
    this.#transport = transport;
  }

  #call<T extends object>(method: string, input: FoundryObject): T {
    const request = JSON.stringify({ version: FOUNDRY_APP_VERSION, profile: this.#profile, method, input });
    const reply: unknown = JSON.parse(this.#transport(request));
    if (isObject(reply) && reply.version === FOUNDRY_APP_VERSION) {
      if (reply.ok === true && isObject(reply.result)) return reply.result as T;
      if (reply.ok === false && isObject(reply.error) &&
          typeof reply.error.code === "string" && typeof reply.error.message === "string") {
        throw new FoundryError(reply.error.code, reply.error.message);
      }
    }
    throw new Error("Invalid Foundry host response");
  }

  capabilities(): FoundryCapabilities {
    return this.#call("capabilities", {});
  }

  buildLock(template: string, params: Record<string, string>): FoundryTemplateResult {
    return this.#call("build_lock", { template, params });
  }

  recognize(transaction: string, vout: number): FoundryTemplateResult {
    return this.#call("recognize", { transaction, vout });
  }

  prepare(operation: FoundryTransactionOperation, intent: FoundryObject): FoundryPrepared {
    return this.#call("prepare", { operation, intent });
  }

  assemble(prepared: FoundryPrepared, approvals: FoundryObject): FoundryAssembled {
    return this.#call("assemble", { prepared, approvals });
  }

  validate(operation: FoundryValidationOperation, output: FoundryAcceptedOutput,
           evidence: FoundryObject, expectedUnits?: string): FoundryReceipt {
    const input: FoundryObject = { operation, output, evidence };
    if (expectedUnits !== undefined) input.expected_units = expectedUnits;
    return this.#call("validate", input);
  }

  prepareReceivedOutput(output: FoundryAcceptedOutput): FoundryReceiptPlan {
    return this.#call("prepare_received_output", { output });
  }
}
