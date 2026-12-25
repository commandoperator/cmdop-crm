import path from 'node:path';
import type { NextConfig } from 'next';

const root = path.resolve(import.meta.dirname, '../..');
const config: NextConfig = {
  poweredByHeader: false,
  devIndicators: false,
  transpilePackages: ['@djangocfg/ui-core', '@reforms-crm/call-room'],
  outputFileTracingRoot: root,
  turbopack: { root },
};
export default config;
