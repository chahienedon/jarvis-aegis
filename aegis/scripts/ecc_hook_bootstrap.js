#!/usr/bin/env node
/**
 * ECC Hook Bootstrap for AEGIS Integration
 * 
 * This replaces the complex ECC root-finding logic with a simple
 * environment variable lookup.
 */

const { spawnSync } = require('child_process');
const path = require('path');

// Get ECC root from environment (set by AEGIS)
const ECC_ROOT = process.env.ECC_ROOT || process.env.AEGIS_ECC_ROOT;
if (!ECC_ROOT) {
  console.error('[ECC Hook] ECC_ROOT not set');
  process.exit(1);
}

// Forward to actual hook script
const script = process.argv[1];
if (!script) {
  console.error('[ECC Hook] No script argument');
  process.exit(1);
}

const result = spawnSync(process.execPath, [script, ...process.argv.slice(2)], {
  cwd: process.cwd(),
  env: { ...process.env, ECC_ROOT },
  stdio: 'inherit',
});

process.exit(result.status ?? 1);
