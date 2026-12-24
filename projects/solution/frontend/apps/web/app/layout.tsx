import type { Metadata } from "next";
import type { ReactNode } from "react";

import { developmentWorkspace } from "./_workspace/config";
import { crmPaths } from "./_lib/routes";
import { CrmProviders } from "./_workspace/frame";
import "./globals.css";

// The tab title is the host's brand , not a stage name.
export function generateMetadata(): Metadata {
  return { title: developmentWorkspace()?.brand ?? "CRM" };
}
export const dynamic = "force-dynamic";

export default function RootLayout({ children }: { children: ReactNode }) {
  const host = developmentWorkspace();
  return (
    <html lang="en" suppressHydrationWarning>
      <body>
        {host ? (
          <CrmProviders
            auth={{ apiUrl: "/", routes: { auth: host.signInPath, defaultCallback: crmPaths.projects() } }}
            brand={host.brand}
            themeStorageKey={host.themeKey}
          >
            {children}
          </CrmProviders>
        ) : children}
      </body>
    </html>
  );
}
