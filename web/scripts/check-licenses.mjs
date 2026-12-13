// Fails if a production (bundled) dependency uses a license on the deny list.
// Uses `npm query` only; no extra dependency. Root package is skipped (license pending).
import { execFileSync } from "node:child_process";

const DENY = [/\bA?GPL\b/i, /\bSSPL\b/i, /\bBUSL\b/i, /Commons Clause/i];
const out = execFileSync("npm", ["query", ".prod"], { encoding: "utf8", maxBuffer: 64 << 20 });
const pkgs = JSON.parse(out).filter((p) => p.location !== "");

const denied = [];
const unknown = [];
const tally = {};
for (const p of pkgs) {
  const license = typeof p.license === "string" ? p.license : (p.license?.type ?? "");
  tally[license || "UNKNOWN"] = (tally[license || "UNKNOWN"] ?? 0) + 1;
  if (!license) unknown.push(`${p.name}@${p.version}`);
  else if (DENY.some((re) => re.test(license) && !/LGPL/i.test(license)))
    denied.push(`${p.name}@${p.version}: ${license}`);
}
console.log(`production dependencies: ${pkgs.length}`, tally);
if (unknown.length) console.warn("unknown license (review manually):", unknown);
if (denied.length) {
  console.error("denied licenses:", denied);
  process.exit(1);
}
