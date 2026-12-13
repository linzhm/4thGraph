const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const html = fs.readFileSync("fourthgraph/namespace/role_demo.html", "utf8");
const script = html.split("<script>")[1].split("</script>")[0];
class Element {
  constructor(id) {
    this.id = id;
    this.dataset = {};
    this.value = "";
    this.textContent = "";
    this.options = [];
    this.children = [];
    this.handlers = {};
    this.classList = { add() {}, remove() {} };
  }
  addEventListener(name, fn) {
    this.handlers[name] = fn;
  }
  setAttribute() {}
  removeAttribute() {}
  replaceChildren() {
    this.options = [];
    this.children = [];
  }
  append(...items) {
    for (const item of items) {
      this.children.push(item);
      if (item.tagName === "option") this.options.push(item);
    }
  }
  querySelectorAll() {
    return [];
  }
}
const ids = [
  "network",
  "detail-view",
  "detail-service",
  "name",
  "kind",
  "provider",
  "result",
  "raw-result",
  "detail-source",
  "detail-discovery",
  "detail-control",
  "title",
  "description",
  "action-title",
  "visitor-fields",
  "provider-fields",
  "server-fields",
  "other-fields",
  "action-explainer",
  "other-submit",
  "visitor-submit",
  "server-submit",
  "scope-notice",
  "query-helper",
  "live-status",
  "live-holder",
  "live-transfer",
  "live-republish",
  "action-form",
  "compare",
  "holder-write",
  "update-form",
  "update-value",
  "preview-button",
  "update-preview",
  "preview-data",
  "confirm-button",
  "reconcile-button",
  "update-status",
  "uncertain-actions",
  "recovery",
  "recovery-refresh",
  "recovery-next",
  "recovery-list",
  "recovery-detail",
  "recovery-data",
  "recovery-retry",
  "recovery-cancel",
  "recovery-cancel-confirm",
  "recovery-cancel-final",
  "recovery-cancel-back",
  "recovery-status",
];
const els = Object.fromEntries(ids.map((id) => [id, new Element(id)]));
const nav = ["visitor", "holder", "root", "server"].map((role) => {
  const e = new Element(role);
  e.dataset.role = role;
  return e;
});
const requests = [];
let answer = {};
let failRequest = false;
let responseStatus = 200;
let writable = false;
let stateOverride = null;
let gate = null;
let now = 0;
const performance = { now: () => now };
let timerId = 0;
const timers = new Map();
const setTimeout = (fn) => { timers.set(++timerId, fn); return timerId; };
const clearTimeout = (id) => { timers.delete(id); };
const document = {
  getElementById: (id) => els[id],
  querySelectorAll: (selector) =>
    selector === "nav button" ? nav : els["recovery-list"].children,
  createElement: (tag) => Object.assign(new Element("new"), { tagName: tag }),
};
const fetch = async (url, options) => {
  if (url === "/api/state")
    return {
      ok: true,
      json: async () => stateOverride || ({
        mode: "local_fixed_slot_regtest",
        view: { height: 42, target: "block", time_low: 10, time_high: 20 },
        default_query: { name: "api.pay.mo", kind: "A" },
        providers: ["https://first", "https://mirror"],
        capabilities: {
          holder: writable
            ? [
                "inspect",
                "preview",
                "confirm",
                "reconcile",
                "operations",
                "inspect_operation",
                "cancel",
              ]
            : ["inspect"],
        },
      }),
    };
  requests.push(JSON.parse(options.body));
  if (failRequest) throw new Error("connection refused");
  if (gate) await gate;
  return {
    ok: responseStatus === 200,
    status: responseStatus,
    json: async () => answer,
  };
};
vm.runInNewContext(script, {
  document,
  fetch,
  JSON,
  String,
  Array,
  performance,
  setTimeout,
  clearTimeout,
});
const tick = () => new Promise((resolve) => setImmediate(resolve));
const submit = () =>
  els["action-form"].handlers.submit({
    preventDefault() {},
    currentTarget: els["action-form"],
  });
(async () => {
  await tick();
  nav[1].handlers.click();
  assert.equal(els["holder-write"].hidden, true);
  nav[0].handlers.click();
  els.provider.value = "https://mirror";
  answer = {
    status: "record",
    name: "api.pay.mo",
    kind: "A",
    value: "192.0.2.1",
    height: 42,
    target: "block",
    control_outpoint: "a:0",
    ns_source: "cache",
    sources: [
      { origin: "https://first", status: "unavailable" },
      { origin: "https://mirror", status: "verified" },
    ],
  };
  await submit();
  assert.match(els["detail-source"].textContent, /https:\/\/mirror · verified/);
  assert.match(
    els["detail-source"].textContent,
    /https:\/\/first · unavailable/,
  );
  assert.equal(els["detail-discovery"].textContent, "cache");
  assert.match(els["detail-view"].textContent, /UTC 区间 10 — 20/);
  answer = { ...answer, sources: [] };
  await submit();
  assert.equal(els["detail-source"].textContent, "记录缓存");
  for (const status of ["conflict", "rollback", "unknown_future_status"]) {
    answer = { status, sources: [] };
    await submit();
    assert.equal(els.result.className, "result error");
    assert.equal(els.result.children[0].textContent, "未取得可接受的结果");
  }
  nav[1].handlers.click();
  await submit();
  assert.equal(requests.at(-1).provider, "https://mirror");
  assert.equal(requests.at(-1).role, "holder");
  nav[2].handlers.click();
  await submit();
  assert.equal(requests.at(-1).provider, "https://mirror");
  assert.equal(requests.at(-1).role, "root");
  nav[3].handlers.click();
  answer = {
    status: "verified",
    provider: "https://mirror",
    answer: {
      status: "record",
      control_outpoint: "nested:1",
      sources: [{ origin: "https://mirror", status: "verified" }],
    },
  };
  await submit();
  assert.equal(els["detail-control"].textContent, "nested:1");
  assert.match(els["detail-source"].textContent, /https:\/\/mirror/);
  failRequest = true;
  await submit();
  assert.equal(els["detail-service"].textContent, "演示接口未连接或响应无效");
  failRequest = false;
  await submit();
  assert.match(els["detail-service"].textContent, /演示接口已连接/);
  writable = true;
  vm.runInNewContext(script, {
    document,
    fetch,
    JSON,
    String,
    Array,
    Object,
    RegExp,
    performance,
    setTimeout,
    clearTimeout,
  });
  await tick();
  nav[1].handlers.click();
  assert.equal(els["holder-write"].hidden, false);
  els["update-value"].value = "192.0.2.8";
  const updateSubmit = () =>
    els["update-form"].handlers.submit({ preventDefault() {} });
  const beforePreview = requests.length;
  answer = {
    status: "preview",
    publication_id: "a".repeat(32),
    old_value: "192.0.2.7",
    new_value: "192.0.2.8",
    baseline_digest: "digest",
    zone_root: "root",
    scope: "api.pay.mo A",
    control_outpoint: "a:0",
    target: "block",
    height: 42,
    source: "source",
    mirror: "mirror",
    not_before: 10,
    not_after: 20,
    ttl: 5,
    records: [
      { key: { relative: "api", kind: "A" }, value: "192.0.2.8" },
      { key: { relative: "www", kind: "A" }, value: "192.0.2.9" },
    ],
  };
  const preview = answer;
  await updateSubmit();
  assert.deepEqual(requests.at(-1), {
    role: "holder",
    action: "preview",
    value: "192.0.2.8",
  });
  assert.equal(requests.length, beforePreview + 1);
  assert.equal(els["confirm-button"].disabled, false);
  assert.match(els["preview-data"].textContent, /baseline_digest/);
  assert.match(els["preview-data"].textContent, /192.0.2.9/);
  now = 900001;
  await els["confirm-button"].handlers.click();
  assert.equal(requests.length, beforePreview + 1);
  assert.equal(els["confirm-button"].disabled, true);
  now = 0;
  await updateSubmit();
  els["update-value"].handlers.input();
  assert.equal(els["confirm-button"].disabled, true);
  await els["confirm-button"].handlers.click();
  assert.equal(requests.length, beforePreview + 2);
  await updateSubmit();
  responseStatus = 409;
  answer = { status: "preview_stale", error: "source changed" };
  await els["confirm-button"].handlers.click();
  assert.equal(els["preview-button"].disabled, false);
  assert.equal(els["confirm-button"].disabled, true);
  assert.match(els["update-status"].children[0].textContent, /预览已失效/);
  responseStatus = 200;
  answer = preview;
  await updateSubmit();
  failRequest = true;
  await els["confirm-button"].handlers.click();
  assert.equal(els["confirm-button"].disabled, false);
  assert.equal(els["preview-button"].disabled, true);
  assert.equal(els["update-value"].disabled, true);
  assert.equal(els["update-status"].className, "result error");
  nav[2].handlers.click();
  nav[1].handlers.click();
  assert.equal(els["confirm-button"].disabled, false);
  assert.match(
    els["preview-data"].textContent,
    /aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/,
  );
  failRequest = false;
  answer = {
    status: "published",
    publication_id: "a".repeat(32),
    sequence: 2,
    source: "source",
    reference: { object_digest: "b".repeat(64) },
  };
  await els["confirm-button"].handlers.click();
  assert.deepEqual(requests.at(-1), {
    role: "holder",
    action: "confirm",
    publication_id: "a".repeat(32),
  });
  assert.equal(els["confirm-button"].disabled, true);
  answer = {
    status: "accepted",
    sequence: 2,
    mirror: "mirror",
    reference: { object_digest: "b".repeat(64) },
  };
  await els["reconcile-button"].handlers.click();
  assert.deepEqual(requests.at(-1), { role: "holder", action: "reconcile" });
  assert.match(els["update-status"].children[0].textContent, /此次发布/);
  answer = { ...answer, reference: { object_digest: "c".repeat(64) } };
  await els["reconcile-button"].handlers.click();
  assert.match(
    els["update-status"].children[0].textContent,
    /此次发布状态未确认/,
  );
  answer = { ...preview, target: "different-block" };
  await updateSubmit();
  assert.equal(els["confirm-button"].disabled, true);
  answer = { ...preview, records: undefined };
  await updateSubmit();
  assert.equal(els["confirm-button"].disabled, true);
  let release;
  gate = new Promise((resolve) => {
    release = resolve;
  });
  answer = preview;
  const beforeRace = requests.length;
  const pending = updateSubmit();
  await tick();
  await updateSubmit();
  assert.equal(requests.length, beforeRace + 1);
  release();
  await pending;
  gate = null;
  assert.equal(els.recovery.hidden, false);
  const operationId = "c".repeat(32);
  const readyId = "d".repeat(32);
  const ephemeralId = "e".repeat(32);
  answer = {
    status: "ok",
    scope: "scope",
    target: "block",
    height: 42,
    items: [
      {
        publication_id: operationId,
        state: "queued",
        prepared: false,
        destinations: [],
      },
      {
        publication_id: readyId,
        state: "ready",
        prepared: true,
        destinations: [{ destination: "source", delivered: true }],
      },
    ],
    previews: [
      { publication_id: ephemeralId, state: "preview", expires_in: 30 },
    ],
    preview_storage: "worker_memory_only",
    next_cursor: "f".repeat(32),
  };
  await els["recovery-refresh"].handlers.click();
  assert.equal(requests.at(-1).action, "operations");
  assert.equal(els["recovery-list"].children.length, 3);
  assert.match(els["recovery-list"].children[0].textContent, /重启会消失/);
  const baseline = { scope: "scope", target: "block", height: 42 };
  answer = {
    status: "preview",
    publication_id: ephemeralId,
    scope: "scope",
    intent: { records: [{ value: "192.0.2.8" }] },
    baseline,
    expires_in: 20,
    preview_storage: "worker_memory_only",
  };
  await els["recovery-list"].children[0].handlers.click();
  assert.equal(els["recovery-cancel"].hidden, true);
  assert.match(els["recovery-status"].children[0].textContent, /重启会消失/);
  const beforeExpiredRecovery = requests.length;
  now = 20001;
  await els["recovery-retry"].handlers.click();
  assert.equal(requests.length, beforeExpiredRecovery);
  assert.match(els["recovery-status"].children[0].textContent, /已过期/);
  now = 0;
  await els["recovery-list"].children[0].handlers.click();
  answer = {
    status: "published",
    publication_id: ephemeralId,
    reference: { object_digest: "b".repeat(64) },
  };
  await els["recovery-retry"].handlers.click();
  assert.deepEqual(requests.at(-1), {
    role: "holder",
    action: "confirm",
    publication_id: ephemeralId,
  });
  answer = {
    status: "operation",
    publication_id: readyId,
    scope: "scope",
    state: "ready",
    intent: { baseline, records: [{ value: "192.0.2.8" }] },
    source_check: "different",
    archive_time: "expired",
    destinations: [{ destination: "source", delivered: true }],
  };
  await els["recovery-list"].children[2].handlers.click();
  assert.equal(els["recovery-cancel"].hidden, true);
  assert.equal(els["recovery-retry"].disabled, false);
  assert.match(els["recovery-data"].textContent, /"source_check": "different"/);
  assert.match(els["recovery-data"].textContent, /"archive_time": "expired"/);
  answer = {
    status: "operation",
    publication_id: operationId,
    scope: "scope",
    state: "queued",
    intent: { baseline, records: [{ value: "192.0.2.8" }] },
    source_check: "matches_baseline",
    archive_time: "not_prepared",
    destinations: [],
  };
  await els["recovery-list"].children[1].handlers.click();
  assert.equal(els["recovery-cancel"].hidden, false);
  const beforeCancel = requests.length;
  await els["recovery-cancel-final"].handlers.click();
  assert.equal(requests.length, beforeCancel);
  els["recovery-cancel"].handlers.click();
  answer = {
    status: "abandoned",
    publication_id: operationId,
    signed_sequence: 7,
  };
  await els["recovery-cancel-final"].handlers.click();
  assert.deepEqual(requests.at(-1), {
    role: "holder",
    action: "cancel",
    publication_id: operationId,
  });
  assert.match(
    els["recovery-status"].children[0].textContent,
    /已签出且不能撤回/,
  );
  answer = {
    status: "operation",
    publication_id: operationId,
    scope: "scope",
    state: "canceling",
    intent: { baseline, records: [{ value: "192.0.2.8" }] },
    source_check: "unavailable",
    archive_time: "not_prepared",
    destinations: [],
  };
  await els["recovery-list"].children[1].handlers.click();
  assert.equal(els["recovery-retry"].disabled, true);
  els["recovery-cancel"].handlers.click();
  answer = {
    status: "abandoned",
    publication_id: operationId,
    signed_sequence: null,
  };
  await els["recovery-cancel-final"].handlers.click();
  assert.match(els["recovery-status"].children[0].textContent, /仍需重新验证/);
  const abandoned = {
    status: "operation",
    publication_id: operationId,
    scope: "scope",
    state: "abandoned",
    intent: { baseline, records: [{ value: "192.0.2.8" }] },
    source_check: "unavailable",
    archive_time: "not_prepared",
    destinations: [],
  };
  for (const [fenceStatus, sequence, expected] of [
    ["verified", null, /已核验本地签名器未签出/],
    ["verified", 7, /签名不能撤回/],
    ["unavailable", undefined, /签发状态未知/],
    ["mismatch", undefined, /签发状态未知/],
  ]) {
    answer = { ...abandoned, fence_status: fenceStatus };
    if (sequence !== undefined) answer.signed_sequence = sequence;
    await els["recovery-list"].children[1].handlers.click();
    assert.match(els["recovery-status"].children[1].textContent, expected);
    assert.equal(els["recovery-cancel"].hidden, true);
  }
  answer = {
    status: "ok",
    scope: "scope",
    target: "block",
    height: 42,
    items: [],
    previews: [],
    next_cursor: null,
  };
  await els["recovery-next"].handlers.click();
  assert.equal(requests.at(-1).cursor, "f".repeat(32));
  assert.match(els["recovery-list"].textContent, /不能证明/);
  const oversizedId = "9".repeat(32);
  answer = {
    status: "ok",
    scope: "scope",
    target: "block",
    height: 42,
    items: [
      {
        scope: "scope",
        publication_id: oversizedId,
        metadata_only: true,
        intent_size: 9000000,
        archive_size: 0,
        state: "ready",
      },
    ],
    previews: [],
    next_cursor: "a".repeat(32),
  };
  await els["recovery-refresh"].handlers.click();
  assert.match(
    els["recovery-list"].children[0].textContent,
    /仅索引元数据，尚未读取和验证/,
  );
  assert.doesNotMatch(els["recovery-list"].children[0].textContent, /ready/);
  assert.equal(els["recovery-retry"].disabled, true);
  assert.equal(els["recovery-cancel"].hidden, true);
  responseStatus = 400;
  answer = { error: "operation exceeds inspection budget" };
  await els["recovery-list"].children[0].handlers.click();
  assert.equal(els["recovery-retry"].disabled, true);
  assert.equal(els["recovery-cancel"].hidden, true);
  assert.match(els["recovery-status"].children[0].textContent, /不能判断/);
  responseStatus = 200;
  answer = {
    status: "operation",
    publication_id: oversizedId,
    scope: "scope",
    state: "queued",
    intent: { baseline, records: [{ value: "192.0.2.8" }] },
    source_check: "unavailable",
    archive_time: "not_prepared",
    destinations: [],
  };
  await els["recovery-list"].children[0].handlers.click();
  assert.equal(els["recovery-retry"].disabled, false);
  assert.equal(els["recovery-cancel"].hidden, false);
  answer = {
    status: "ok",
    scope: "scope",
    target: "block",
    height: 42,
    items: [],
    previews: [],
    next_cursor: null,
  };
  await els["recovery-next"].handlers.click();
  assert.equal(requests.at(-1).cursor, "a".repeat(32));
  timers.clear();
  const target = "1".repeat(64);
  const successor = "2".repeat(64);
  const liveState = {
    mode: "local_direct_live_regtest",
    view: null,
    live: { status: "starting", phase: null, control_outpoint: null },
    default_query: { name: "api.pay.mo", kind: "A" },
    providers: [],
    capabilities: { visitor: [], holder: [], root: [], server: [] },
  };
  stateOverride = liveState;
  vm.runInNewContext(script, { document, fetch, JSON, String, Array, Object, RegExp,
    performance, setTimeout, clearTimeout });
  await tick();
  assert.equal(els["visitor-submit"].disabled, true);
  assert.match(els["live-status"].children[0].textContent, /正在准备/);
  const poll = async () => {
    const callback = [...timers.values()].at(-1);
    assert.ok(callback, "live state polling is scheduled");
    timers.clear();
    await callback();
    await tick();
  };
  stateOverride = { ...liveState, view: { target, height: 125 }, providers: ["https://first"],
    live: { status: "ready", phase: "current", control_outpoint: `${target}:0` },
    capabilities: { visitor: ["resolve"], holder: ["inspect", "transfer"], root: ["verify"], server: ["inspect"] } };
  await poll();
  nav[1].handlers.click();
  assert.equal(els["live-transfer"].disabled, false);
  assert.equal(els["live-republish"].disabled, true);
  const beforeTransfer = requests.length;
  let releaseTransfer;
  gate = new Promise((resolve) => { releaseTransfer = resolve; });
  answer = { status: "pending" };
  const pendingTransfer = els["live-transfer"].handlers.click();
  await tick();
  await els["live-transfer"].handlers.click();
  assert.equal(requests.length, beforeTransfer + 1);
  assert.deepEqual(requests.at(-1), { role: "holder", action: "transfer", target, control_outpoint: `${target}:0` });
  assert.equal(els["visitor-submit"].disabled, true);
  assert.equal(els["live-transfer"].disabled, true);
  stateOverride = { ...stateOverride, live: { status: "transferring", phase: "current", control_outpoint: `${target}:0` } };
  releaseTransfer();
  await pendingTransfer;
  gate = null;
  assert.match(els["live-status"].children[0].textContent, /钱包授权/);
  assert.equal(els["other-submit"].disabled, true);
  stateOverride = { ...stateOverride, view: { target: successor, height: 126 },
    live: { status: "ready", phase: "child_transfer", control_outpoint: `${successor}:0` },
    capabilities: { ...stateOverride.capabilities, holder: ["inspect", "republish"] } };
  await poll();
  assert.equal(els["live-transfer"].disabled, true);
  assert.equal(els["live-republish"].disabled, false);
  responseStatus = 409;
  answer = { error: "stale view" };
  const beforeConflict = requests.length;
  await els["live-republish"].handlers.click();
  assert.equal(requests.length, beforeConflict + 1);
  assert.deepEqual(requests.at(-1), { role: "holder", action: "republish", target: successor, control_outpoint: `${successor}:0` });
  assert.match(els["live-status"].children[1].textContent, /不会自动重试/);
  assert.equal(els["live-republish"].disabled, false);
  stateOverride = { ...stateOverride, live: { status: "failed", phase: "current",
    control_outpoint: `${target}:0`, transfer_confirmed: true, error: "handoff failed" },
    capabilities: { visitor: [], holder: [], root: [], server: [] } };
  await poll();
  assert.match(els["live-status"].children[0].textContent, /转让已获节点确认.*解析证据尚未就绪/);
  assert.match(els["detail-view"].textContent, /新视图尚未完成验证/);
  assert.equal(els["live-transfer"].disabled, true);
  assert.equal(els["live-republish"].disabled, true);
  const beforeFailed = requests.length;
  await els["live-republish"].handlers.click();
  assert.equal(requests.length, beforeFailed);
  console.log(
    "PASS: resolution, publication recovery, and live role polling and duplicate-action boundaries",
  );
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
