// Fails when a `t("...")` call names a string that the English catalog lacks, so a screen cannot
// silently ship untranslated. Runs as part of `make dashboard-check` (E3-02).
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const here = new URL(".", import.meta.url).pathname;
const src = join(here, "../src");
const catalogFile = join(src, "ui/i18n/en.ts");

const catalog = readFileSync(catalogFile, "utf8");
const keys = new Set();
for (const line of catalog.split("\n")) {
  const quoted = /^\s{2}"((?:[^"\\]|\\.)*)":/.exec(line);
  if (quoted) keys.add(JSON.parse(`"${quoted[1]}"`));
  const bare = /^\s{2}([A-Za-z][A-Za-z0-9 ]*):/.exec(line);
  if (bare) keys.add(bare[1].trim());
}

function walk(dir) {
  const out = [];
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) out.push(...walk(path));
    else if (/\.(tsx?|jsx?)$/.test(name) && !/\.test\./.test(name)) out.push(path);
  }
  return out;
}

const errors = [];
const used = new Set();
for (const file of walk(src)) {
  if (file === catalogFile) continue;
  const text = readFileSync(file, "utf8");
  for (const m of text.matchAll(/\b(?:t|translate)\(\s*"((?:[^"\\]|\\.)*)"/g)) {
    const key = JSON.parse(`"${m[1]}"`);
    used.add(key);
    if (!keys.has(key)) errors.push(`${relative(src, file)}: t("${key}") is not in en.ts`);
  }
}

if (errors.length) {
  console.error(`i18n check failed (${errors.length}):`);
  for (const e of errors) console.error(` - ${e}`);
  process.exit(1);
}
console.log(`i18n ok: ${used.size} translated call sites, ${keys.size} catalog entries`);
