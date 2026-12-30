import type { ExtensionAPI, ExtensionCommandContext } from "@earendil-works/pi-coding-agent";
import { realpathSync } from "node:fs";
import { createRequire } from "node:module";
import { basename, dirname, isAbsolute, sep } from "node:path";

async function routeReport(pi: ExtensionAPI, ctx: ExtensionCommandContext, args: string) {
  const unavailable = { ok: false, error: "preflight_unavailable" };
  const entry = process.env.CESAR_PI_SUBAGENTS;
  if (!entry || !isAbsolute(entry) || basename(entry) !== "index.js") return unavailable;

  try {
    const anchor = realpathSync(entry);
    const path = createRequire(anchor).resolve("pi-subagents/preflight");
    if (!path.startsWith(dirname(anchor) + sep)) return unavailable;

    // Resolve from the trusted installation, but let Pi supply its peer modules.
    const { resolveSubagentLaunchContract } = await import(path);
    if (typeof resolveSubagentLaunchContract !== "function") return unavailable;
    const { preview } = await import("./fleet_pi_report.mjs");
    return await preview(pi, ctx, args, resolveSubagentLaunchContract);
  } catch {
    return unavailable;
  }
}

export default function (pi: ExtensionAPI) {
  pi.registerCommand("cesar-routes", {
    description: "Preview local CESAR routes [production=provider/id] [assurance=provider/id]",
    handler: async (args, ctx) => {
      if (ctx.mode !== "tui" && ctx.mode !== "print") return;
      const report = await routeReport(pi, ctx, args);
      if (ctx.mode === "print") {
        console.log(JSON.stringify(report));
      } else {
        const { formatPreview } = await import("./fleet_pi_report.mjs");
        ctx.ui.notify(formatPreview(report), report.ok ? "info" : "error");
      }
    },
  });
}
