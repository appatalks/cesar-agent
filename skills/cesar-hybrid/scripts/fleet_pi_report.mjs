// Advisory preview only. Pi owns model selection and pi-subagents owns resolution.
// Project policy, engine readiness, physical placement and admission are separate.
// The advisory never establishes GPU ownership: inference-only endpoints are
// valid without SSH. Provider names say nothing about SSH support/capability or
// machine location, so nothing is inferred from them.
const roles = ["production", "assurance"];
const readTools = ["read", "grep", "find", "ls"];
const writeTools = ["edit", "write", "bash"];
const knownTools = new Set([...readTools, ...writeTools, "contact_supervisor"]);
const levels = ["off", "minimal", "low", "medium", "high", "xhigh", "max"];
const errors = new Set([
  "missing_agent", "ambiguous_agent", "missing_skill", "denied_required_tool",
  "invalid_artifact_dir", "invalid_cwd", "unsupported_mode", "restricted_agent",
  "thinking_ceiling", "model_scope", "invalid_extension_bindings", "invalid_intercom_bridge",
]);

function overrides(args) {
  const result = new Map();
  for (const token of args.trim().split(/\s+/).filter(Boolean)) {
    const match = /^(production|assurance)=(\S+)$/.exec(token);
    if (!match || result.has(match[1])) return null;
    result.set(match[1], match[2]);
  }
  return result;
}

function fullId({ provider, id }) {
  return `${provider}/${id}`;
}

function routeInfo(model) {
  // Never copy an arbitrary model object (URLs, auth headers, provider options),
  // contract paths, custom tool names, prompt text or raw error messages into output.
  const id = fullId(model);
  if (typeof model.provider !== "string" || typeof model.id !== "string"
      || id.length > 256 || !/^[\w-][\w.-]*$/.test(model.provider)
      || !/^[\w-][\w./-]*$/.test(model.id)
      || /(?:^|[^0-9])\d{1,3}(?:\.\d{1,3}){3}(?!\d)/.test(id)) return null;
  const limit = n => Number.isSafeInteger(n) && n > 0 ? n : null;
  return {
    model: id,
    virtual: model.api === "pi-virtual",
    contextWindow: limit(model.contextWindow),
    maxTokens: limit(model.maxTokens),
    admission: "not_assessed",
  };
}

function denied(error) {
  return { ok: false, error };
}

async function inspect(role, request, catalog, common, preflight) {
  // Native matching can be fuzzy. Never reinterpret a requested pin or let an
  // unavailable provider/model become another provider's owner/model ID.
  if (request && (!catalog.has(request) || !routeInfo(catalog.get(request)))) {
    return denied("pin_not_available");
  }
  let result;
  try {
    result = await preflight({
      ...common, agent: role, ...(request ? { model: request } : {}),
    });
  } catch (error) {
    // 0.91.0 throws for some native Pi model errors instead of returning a code.
    const message = error instanceof Error ? error.message : "";
    if (message.includes("subagent model scope")) return denied("model_scope");
    if (message.startsWith("Unknown subagent model")) return denied("pin_not_available");
    return denied("resolution_failed");
  }
  if (result?.ok !== true) {
    return denied(errors.has(result?.code) ? result.code : "resolution_failed");
  }
  const c = result.contract;
  if (c.version !== 3 || c.agent.name !== role || c.agent.source !== "project" || c.context !== "fresh") {
    return denied("unexpected_contract");
  }
  // A thinking level can be appended by the launcher, not part of the model ID.
  let pin = c.model;
  if (!catalog.has(pin) && levels.includes(c.thinking) && pin?.endsWith(`:${c.thinking}`)) {
    pin = pin.slice(0, -c.thinking.length - 1);
  }
  if (!catalog.has(pin) || (request && request !== pin)) return denied("unverified_pin");
  const route = routeInfo(catalog.get(pin));
  if (!route || route.virtual) return denied("unsupported_worker_route");
  const tools = c.tools.effectiveAllowlist;
  const required = role === "production" ? [...readTools, ...writeTools] : readTools;
  const extra = tools.filter(name => !knownTools.has(name)).length;
  const issues = [];
  // --no-session has no artifact root. This affects output paths, not the
  // model or tool projection. Keep all other unknown host facts blocking.
  const diagnostics = c.diagnostics.map(d => {
    if (d.code === "host_required" && !common.sessionRoot
        && d.message.startsWith("No sessionRoot/sessionDir was supplied")) {
      return "session_paths_unavailable";
    }
    return d.code === "host_required" ? "host_required" : "contract_diagnostic";
  });
  if (diagnostics.some(d => d !== "session_paths_unavailable")) issues.push("contract_diagnostics");
  if (!c.tools.explicitAllowlist || c.tools.fanoutAuthorized || c.tools.effectiveMcpTools.length
      || extra || required.some(name => !tools.includes(name))
      || (role === "assurance" && writeTools.some(name => tools.includes(name)))) {
    issues.push("review_tools");
  }
  return {
    ok: issues.length === 0, ...route, override: Boolean(request),
    thinking: levels.includes(c.thinking) ? c.thinking : null,
    tools: tools.filter(name => knownTools.has(name)).sort(),
    otherTools: extra, diagnostics, issues,
  };
}

export async function preview(pi, ctx, args, preflight) {
  const requested = overrides(args);
  if (!requested) return denied("invalid_arguments");
  if (ctx.isProjectTrusted() !== true) return denied("project_not_trusted");
  if (!pi.getActiveTools().includes("subagent")) return denied("subagent_inactive");
  if (!ctx.model || ctx.modelRegistry.getError()) return denied("registry_unavailable");
  const availableModels = ctx.modelRegistry.getAvailable().map(
    ({ provider, id, api, reasoning, thinkingLevelMap, contextWindow, maxTokens }) =>
      ({ provider, id, api, reasoning, thinkingLevelMap, contextWindow, maxTokens }),
  );
  const catalog = new Map(availableModels.map(model => [fullId(model), model]));
  if (catalog.size !== availableModels.length) return denied("ambiguous_catalog");
  const parent = routeInfo(ctx.model);
  if (!parent || !catalog.has(parent.model)) return denied("parent_not_available");
  const providers = [...new Set(ctx.modelRegistry.getAll().map(m => m.provider))];
  const common = {
    cwd: ctx.cwd, projectTrusted: true, agentScope: "project", context: "fresh",
    task: "CESAR route preview only", artifacts: false,
    parentModel: { provider: ctx.model.provider, id: ctx.model.id },
    parentSessionId: ctx.sessionManager.getSessionId(),
    sessionRoot: ctx.sessionManager.getSessionDir(),
    scopedModelIds: ctx.scopedModels.map(({ model }) => fullId(model)),
    runtimeSnapshotHost: pi, availableModels, knownProviders: () => providers,
  };
  const workers = {};
  for (const role of roles) {
    workers[role] = await inspect(role, requested.get(role), catalog, common, preflight);
    if (!ctx.model || fullId(ctx.model) !== parent.model || ctx.isProjectTrusted() !== true
        || ctx.sessionManager.getSessionId() !== common.parentSessionId || ctx.cwd !== common.cwd) {
      return denied("session_changed");
    }
  }
  return {
    ok: roles.every(role => workers[role].ok), advisory: true,
    projectTrusted: true, parent, ...workers,
  };
}

export function formatPreview(report) {
  if (report.error) return `CESAR route preview: ${report.error}`;
  const lines = ["CESAR · local preview only (no dispatch or GPU checks)"];
  for (const key of ["parent", ...roles]) {
    const row = report[key];
    if (row.error) {
      lines.push(`${key}: ${row.error}`);
      continue;
    }
    const mode = row.virtual ? " (virtual)" : row.override ? " (proposed override)" : "";
    const limits = `context ${row.contextWindow ?? "?"}, output ${row.maxTokens ?? "?"}`;
    lines.push(`${key}: ${row.model}${mode} · ${limits}`);
    if (row.tools) {
      const other = row.otherTools ? ` +${row.otherTools} other` : "";
      lines.push(`  tools: ${row.tools.join(", ") || "none"}${other}`);
      if (row.issues.length) lines.push(`  check: ${row.issues.join(", ")}`);
    }
  }
  lines.push("Inference routes do not require SSH; host control and GPU admission are not assessed.");
  return lines.join("\n");
}
