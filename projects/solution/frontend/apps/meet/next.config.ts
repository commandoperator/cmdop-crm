import path from 'node:path';
import type { NextConfig } from 'next';

const root = path.resolve(import.meta.dirname, '../..');
const config: NextConfig = {
  // The page, its scripts, the join and the health check all live under one path, so the host may belong to another site.
  basePath: '/j',
  poweredByHeader: false,
  devIndicators: false,
  transpilePackages: ['@djangocfg/ui-core', '@reforms-crm/call-room'],
  outputFileTracingRoot: root,
  turbopack: { root },
};
export default config;
