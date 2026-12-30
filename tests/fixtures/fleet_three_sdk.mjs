// Explicit live synthetic SDK test. Private provider configuration arrives only
// on stdin. No sessions, agent tools, plugins, model controls or retry/fallback.
import { pathToFileURL } from "node:url";
import { resolve } from "node:path";

if (process.argv[2] !== "--apply-authorized-three-route-test") process.exit(2);
const names = ["strata-local-rtx5070", "strata-remote-rtx3080", "strata-remote-rtx2060"];
let raw = "";
for await (const piece of process.stdin) {
  raw += piece;
  if (Buffer.byteLength(raw) > 16384) process.exit(2);
}
const providers = JSON.parse(raw);
if (Object.keys(providers).sort().join() !== [...names].sort().join()) process.exit(2);
const moduleRoot = process.env.CESAR_TEST_PI_MODULES;
if (!moduleRoot?.startsWith("/")) process.exit(2);
const { completeSimple } = await import(pathToFileURL(resolve(moduleRoot, "@earendil-works/pi-ai/dist/compat.js")).href);
const epoch = performance.now();
const reports = await Promise.all(names.map(async (name) => {
  const source = providers[name];
  const report = { provider: name, callbacks: 0, start_ms: performance.now() - epoch };
  const model = {
    id: source.model_id, name: "synthetic-exact-pin", provider: name,
    api: "openai-completions", baseUrl: source.base_url, input: ["text"],
    reasoning: false, contextWindow: 32768, maxTokens: 32,
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
  };
  try {
    const response = await completeSimple(model, {
      messages: [{ role: "user", content: "Reply with READY only.", timestamp: Date.now() }],
    }, {
      apiKey: source.api_key, maxTokens: 32, temperature: 0,
      maxRetries: 0, maxRetryDelayMs: 0, signal: AbortSignal.timeout(45000),
      onPayload(body) {
        report.callbacks++;
        if (report.callbacks !== 1 || body.model !== model.id) throw new Error("unexpected payload");
        body.max_tokens = 32;
        body.chat_template_kwargs = { enable_thinking: false };
        return body;
      },
    });
    report.state = "failed";
    report.pin_match = response.model === model.id && response.provider === name;
    report.finish_reason = response.stopReason;
    report.content_is_ready = response.content.filter((x) => x.type === "text").map((x) => x.text).join("").trim() === "READY";
    if (report.pin_match && report.finish_reason === "stop" && report.content_is_ready && report.callbacks === 1) report.state = "passed";
  } catch {
    report.state = "uncertain";
  }
  report.end_ms = performance.now() - epoch;
  return report;
}));
const overlap = Math.max(...reports.map((r) => r.start_ms)) < Math.min(...reports.map((r) => r.end_ms));
console.log(JSON.stringify({ state: reports.every((r) => r.state === "passed") && overlap ? "passed" : "failed", all_calls_overlap: overlap, max_output_tokens: 32, max_retries: 0, reports }));
