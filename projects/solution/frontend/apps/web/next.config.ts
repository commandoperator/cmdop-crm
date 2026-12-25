import type { NextConfig } from "next";
import { webWorkspace } from "./app/_lib/build-workspace.mjs";

const { root: workspaceRoot } = webWorkspace(__dirname);

const config: NextConfig = {
  poweredByHeader: false,
  devIndicators: false,
  // The installed packages from @djangocfg/nextjs DEFAULT_TRANSPILE_PACKAGES (2.1.709), plus realtime,
  // which also ships TypeScript sources but is missing from that list.
  // CRM does not use the nextjs config helper until the framework proxy is settled.
  transpilePackages: [
    "@djangocfg/analytics", "@djangocfg/api", "@djangocfg/devtools", "@djangocfg/i18n", "@djangocfg/layouts",
    "@djangocfg/realtime", "@djangocfg/ui-core", "@reforms-crm/ui", "@reforms-crm/conversations", "@reforms-crm/call-room",
    "@reforms-crm/deployment-profiles",
    // The reply editor (@djangocfg/widget-editor/markdown) and the widget packages it pulls in also ship TypeScript.
    "@djangocfg/widget-chat", "@djangocfg/widget-media", "@djangocfg/widget-data", "@djangocfg/widget-editor", "@djangocfg/widget-kit", "@djangocfg/widget-map",
  ],
  outputFileTracingRoot: workspaceRoot,
  turbopack: { root: workspaceRoot },
};

export default config;
