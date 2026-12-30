// No Pi installation or model calls required. Exercise only the report adapter.
import assert from "node:assert/strict";
import test from "node:test";
import { formatPreview, preview } from "../skills/cesar-hybrid/scripts/fleet_pi_report.mjs";

function fixture() {
  const pi = { getActiveTools: () => ["subagent"] };
  const parent = Object.freeze({ provider: "cloud", id: "director", contextWindow: 8192 });
  const worker = {
    provider: "studio", id: "vendor/worker", api: "openai-completions", maxTokens: 512,
    headers: { Authorization: "private-fixture" }, baseUrl: "private-fixture",
  };
  const ctx = {
    model: parent, cwd: "/synthetic", scopedModels: [{ model: worker }],
    isProjectTrusted: () => true,
    modelRegistry: {
      getAvailable: () => [parent, worker],
      getAll: () => [parent, worker, { provider: "unavailable" }],
      getError: () => undefined,
    },
    sessionManager: { getSessionId: () => "test", getSessionDir: () => "/synthetic" },
  };
  const contract = agent => ({
    version: 3, agent: { name: agent, source: "project", filePath: "private-fixture" },
    context: "fresh", model: "studio/vendor/worker:low", thinking: "low", diagnostics: [],
    tools: {
      explicitAllowlist: true, fanoutAuthorized: false, effectiveMcpTools: [],
      effectiveAllowlist: ["read", "find", "ls", "grep",
        ...(agent === "production" ? ["edit", "bash", "write"] : [])],
    },
  });
  return { pi, ctx, contract, worker };
}

test("preserves the selected parent, passes scoped snapshot, reports limits without private metadata", async () => {
  const { pi, ctx, contract } = fixture();
  const parent = ctx.model;
  const report = await preview(pi, ctx, "assurance=studio/vendor/worker", input => {
    assert.deepEqual(input.knownProviders(), ["cloud", "studio", "unavailable"]);
    assert.deepEqual(input.scopedModelIds, ["studio/vendor/worker"]);
    assert.equal(input.projectTrusted, true);
    assert.equal(input.agentScope, "project");
    assert.equal(input.context, "fresh");
    assert.equal(input.model, input.agent === "production" ? undefined : "studio/vendor/worker");
    assert.doesNotMatch(JSON.stringify(input.availableModels), /private-fixture/);
    return { ok: true, contract: contract(input.agent) };
  });
  assert.equal(report.ok, true);
  assert.equal(ctx.model, parent);
  assert.equal(report.production.thinking, "low");
  assert.doesNotMatch(JSON.stringify(report), /private-fixture/);
  const text = formatPreview(report);
  assert.match(text, /parent: cloud\/director .*context 8192/);
  assert.match(text, /assurance: studio\/vendor\/worker \(proposed override\).*output 512/);
});

test("rejects duplicate arguments, unavailable pins and hidden alternate providers", async () => {
  const { pi, ctx, worker } = fixture();
  worker.id = "unavailable/worker";
  let calls = 0;
  const unexpected = () => { calls++; };
  for (const args of ["production=a production=b", "parent=a/b", "assurance="]) {
    assert.equal((await preview(pi, ctx, args, unexpected)).error, "invalid_arguments");
  }
  const report = await preview(pi, ctx, "production=unavailable/worker assurance=worker", unexpected);
  assert.equal(report.production.error, "pin_not_available");
  assert.equal(report.assurance.error, "pin_not_available");
  assert.equal(calls, 0);
});

test("redacts custom tools, host diagnostics and thrown errors", async () => {
  const { pi, ctx, contract } = fixture();
  const report = await preview(pi, ctx, "", ({ agent }) => {
    if (agent === "production") throw new Error("private-fixture");
    const value = contract(agent);
    value.tools.effectiveAllowlist.push("private-fixture");
    value.diagnostics.push({ code: "host_required", message: "private-fixture" });
    return { ok: true, contract: value };
  });
  assert.equal(report.production.error, "resolution_failed");
  assert.equal(report.assurance.ok, false);
  assert.equal(report.assurance.otherTools, 1);
  assert.deepEqual(report.assurance.issues, ["contract_diagnostics", "review_tools"]);
  assert.doesNotMatch(JSON.stringify(report) + formatPreview(report), /private-fixture/);
});

test("a changed parent aborts the snapshot before inspecting another role", async () => {
  const { pi, ctx, contract, worker } = fixture();
  let calls = 0;
  const report = await preview(pi, ctx, "", ({ agent }) => {
    calls++;
    ctx.model = worker;
    return { ok: true, contract: contract(agent) };
  });
  assert.equal(report.error, "session_changed");
  assert.equal(calls, 1);
});

test("endpoint-only pinned models stay selectable; admission stays not_assessed", async () => {
  const { pi, ctx, contract } = fixture();
  // The pinned worker is an inference endpoint only: no SSH or host fields.
  assert.equal(ctx.scopedModels[0].model.provider, "studio");
  assert.equal(ctx.scopedModels[0].model.api, "openai-completions");
  const pins = [];
  const report = await preview(pi, ctx,
    "production=studio/vendor/worker assurance=studio/vendor/worker", ({ agent, model }) => {
      pins.push({ agent, model });
      assert.equal(model, "studio/vendor/worker");
      return { ok: true, contract: contract(agent) };
    });
  // Only inference model metadata is needed; no hidden control metadata.
  assert.deepEqual(Object.keys(ctx.scopedModels[0].model).sort(),
    ["provider", "id", "api", "maxTokens", "headers", "baseUrl"].sort());
  assert.deepEqual(pins, [
    { agent: "production", model: "studio/vendor/worker" },
    { agent: "assurance", model: "studio/vendor/worker" },
  ]);
  assert.deepEqual(Object.keys(report.parent).sort(),
    ["model", "virtual", "contextWindow", "maxTokens", "admission"].sort());
  assert.equal(report.ok, true);
  assert.equal(report.advisory, true);
  // Exactly one preflight per role: no extra dispatch or network activity.
  assert.equal(pins.length, 2);
  assert.equal(report.parent.admission, "not_assessed");
  assert.equal(report.production.admission, "not_assessed");
  assert.equal(report.assurance.admission, "not_assessed");
  const text = formatPreview(report);
  assert.ok(text.endsWith("Inference routes do not require SSH; host control and GPU admission are not assessed."));
});

test("virtual routes cannot masquerade as pinned workers", async () => {
  const { pi, ctx, worker, contract } = fixture();
  worker.api = "pi-virtual";
  const report = await preview(pi, ctx, "", ({ agent }) => ({ ok: true, contract: contract(agent) }));
  assert.equal(report.ok, false);
  assert.equal(report.production.error, "unsupported_worker_route");
});
