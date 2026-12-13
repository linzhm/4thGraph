import assert from "node:assert/strict";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { LocalClient, WalletClient } from "../typescript/index.ts";

const config = { bridge: fileURLToPath(new URL("arity_bridge.py", import.meta.url)),
  python: process.env.SCRIPT_LAB_SDK_PYTHON };
const spend = { funding: "", index: 0, publicKey: "", transaction: "" };
const input = { prevout: { txid: "", vout: 0, valueSats: "0", script: "" },
  transaction: "", inputIndex: 0, publicKey: "" };

for (const mode of ["missing", "0", "1", "2", "3"]) {
  test(`wallet bridge signer arity ${mode}`, async () => {
    const project = `arity-${mode}`;
    const legacy = new LocalClient(project, config);
    const wallet = new WalletClient(project, config);
    let calls = 0;
    const check = (payload: Uint8Array, userId?: Uint8Array) => {
      calls++;
      assert.deepEqual([...payload], [1]);
      assert.deepEqual(userId && [...userId], mode === "2" ? [1] : undefined);
      return Uint8Array.of(2);
    };
    const signLegacy = () => legacy.signSpend(spend, check);
    const signWallet = () => wallet.signInput(input, request => check(request.payload, request.userId));
    const signAsync = () => wallet.signInputAsync(input, async request => check(request.payload, request.userId));

    if (mode === "1" || mode === "2") {
      assert.equal(signLegacy(), "03");
      assert.equal(signWallet(), "03");
      assert.equal(await signAsync(), "03");
      assert.equal(calls, 3);
    } else {
      assert.throws(signLegacy, /invalid signing request arguments/);
      assert.throws(signWallet, /invalid signing request arguments/);
      await assert.rejects(signAsync, /invalid signing request arguments/);
      assert.equal(calls, 0);
    }
  });
}

test("wallet selector serialization through the passive bridge", () => {
  const project = "p2pk-p2pkh-baseline";
  const passive = { ...config, bridge: fileURLToPath(new URL("selector_bridge.py", import.meta.url)) };
  const wallet = new WalletClient(project, passive);
  const deferred = new WalletClient("p2pkh-r1-deferred", passive);
  const legacy = new LocalClient(project, passive);
  assert.equal(wallet.createLock({ publicKey: "01" }), "51");
  assert.equal(wallet.recognize({ script: "51" })?.template, "p2pkh");
  assert.equal(deferred.createLock({ publicKey: "01", valueSats: "0" }), "52");
  assert.equal(deferred.recognize({ script: "52", publicKey: "01", valueSats: "0" })?.template, "p2pkh");
  assert.throws(() => new WalletClient(project, { ...passive, template: "" }).createLock({ publicKey: "01" }),
    /template must be a nonempty string/);
  assert.throws(() => wallet.recognize({ script: "51", publicKey: "" }), /publicKey must be a nonempty string/);
  assert.throws(() => wallet.createLock({ publicKey: "01", valueSats: "" }), /valueSats must be a nonempty string/);
  assert.throws(() => legacy.lock("01", ""), /profile must be a nonempty string/);
});
