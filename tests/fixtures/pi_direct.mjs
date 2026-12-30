// Synthetic SDK fixture: drives one pi-ai completeSimple call against the
// Python-supplied mock gateway (no CLI, sessions, or agents; no network beyond
// 127.0.0.1). Runs inside bwrap only.
//
// Usage: node pi_direct.mjs <port> <success|busy|uncertain>
//
// Emits exactly `direct-<mode>-ok` on stdout when validation passes; exits
// non-zero with a short assertion message otherwise. No message body logging.

import assert from "node:assert/strict";

// completeSimple is not re-exported by the package index in 1.10.0; it lives in
// dist/compat.js, which also self-registers the builtin API providers.
import { completeSimple } from "/pi/node_modules/@earendil-works/pi-ai/dist/compat.js";

const [portArg, mode] = process.argv.slice(2);

const port = Number(portArg);
assert.ok(
  Number.isInteger(port) && port >= 1 && port <= 65535,
  `pi_direct: argv[2] must be a port integer 1-65535, got ${JSON.stringify(portArg)}`,
);
assert.ok(
  mode === "success" || mode === "busy" || mode === "uncertain",
  `pi_direct: argv[3] must be success|busy|uncertain, got ${JSON.stringify(mode)}`,
);

const apiKey = process.env.CESAR_FLEET_TOKEN;
assert.equal(
  typeof apiKey,
  "string",
  "pi_direct: CESAR_FLEET_TOKEN must be set in the environment",
);
assert.notEqual(apiKey, "", "pi_direct: CESAR_FLEET_TOKEN must be non-empty");

const model = {
  id: "worker",
  name: "fleet-worker",
  api: "openai-completions",
  provider: "fleet-worker",
  baseUrl: `http://127.0.0.1:${port}/v1`,
  input: ["text"],
  reasoning: false,
  contextWindow: 128000,
  maxTokens: 4096,
  cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
};

const context = {
  messages: [{ role: "user", content: "fleet probe", timestamp: Date.now() }],
};

// maxRetries 0: the mock gateway sees exactly one POST per invocation.
const options = { apiKey, maxRetries: 0, maxRetryDelayMs: 0 };

let resolved = null;
let failure = null;
try {
  resolved = await completeSimple(model, context, options);
} catch (err) {
  failure = err instanceof Error ? err : new Error(String(err));
}

function textOf(message) {
  return message.content
    .filter((block) => block.type === "text")
    .map((block) => block.text)
    .join("");
}

if (mode === "success") {
  assert.ok(!failure, "pi_direct success: completeSimple must not reject");
  assert.equal(resolved.provider, model.provider);
  assert.equal(resolved.model, model.id);
  assert.equal(resolved.stopReason, "stop");
  assert.ok(textOf(resolved) === "fixture-reply", "unexpected SDK reply");
} else {
  // Accept rejection or an explicit error message, never a partial success.
  if (!failure) assert.equal(resolved.stopReason, "error");
  const errorText = failure?.message ?? resolved?.errorMessage ?? "";
  const expected = mode === "busy" ? "409" : "upstream uncertain";
  assert.ok(errorText.includes(expected), `pi_direct ${mode}: expected ${expected}`);
}

process.stdout.write(`direct-${mode}-ok\n`);