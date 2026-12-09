#!/usr/bin/env bash
# Runs Zapier's own checks over the rendered app (dist/zapier/), because the
# gate that decides whether this app may be pushed and promoted is theirs.
#
#   platforms/zapier/scripts/check.sh
#
# Their three categories do not weigh the same, and the exit code does not tell
# them apart: validate answers 0 whatever it finds, so the output is read here.
#
#   Errors            block a push.                        Fails this script.
#   Publishing Tasks  block a promotion to the directory.  Fails this script.
#   Warnings          a human at Zapier reads them.        Printed, does not fail.
#
# The structural pass is local. The rest pings Zapier, so this needs network but
# no login. Run npm run render first; this checks the committed render is current.
set -euo pipefail

repo="$(cd "$(dirname "$0")/../../.." && pwd)"
(cd "$repo" && node scripts/render.mjs --check >/dev/null)

cli="$(sed -n 's/^zapier_platform_cli: *"\{0,1\}\([^"]*\)"\{0,1\} *$/\1/p' "$repo/platforms/zapier/vars.yaml")"
[ -n "$cli" ] || { echo 'platforms/zapier/vars.yaml has no zapier_platform_cli: "<version>"' >&2; exit 1; }

# A copy, so installing the core their validator loads never writes into dist/.
app="$repo/.cache/zapier-app"
rm -rf "$app"
mkdir -p "$app"
cp -R "$repo/dist/zapier/." "$app/"
(cd "$app" && npm install --silent --no-audit --no-fund --no-package-lock >/dev/null)

out="$(cd "$app" && npx --yes --package="zapier-platform-cli@$cli" zapier-platform validate -f json)"

printf '%s' "$out" | node -e '
// validate -f json writes the structural errors and then the checks, as two
// JSON documents one after the other, so neither JSON.parse nor a line reader
// takes the pair.
const text = require("fs").readFileSync(0, "utf8");
const docs = [];
for (let at = 0; at < text.length; ) {
  const rest = text.slice(at);
  const start = rest.search(/[[{]/);
  if (start < 0) break;
  let depth = 0, end = -1;
  for (let i = start; i < rest.length; i += 1) {
    if (rest[i] === "[" || rest[i] === "{") depth += 1;
    else if (rest[i] === "]" || rest[i] === "}") { depth -= 1; if (depth === 0) { end = i; break; } }
  }
  if (end < 0) break;
  docs.push(JSON.parse(rest.slice(start, end + 1)));
  at += end + 1;
}
const found = docs.flat();
const blocking = found.filter((f) => f.Category === "Errors" || f.Category === "Publishing Tasks");
const warnings = found.filter((f) => f.Category === "Warnings");
for (const f of blocking) console.error(`❌ ${f.Category}: ${f.Method} ${f.Description}`);
if (warnings.length) console.log(`${warnings.length} warning${warnings.length === 1 ? "" : "s"}, which Zapier reviews by hand and this check does not fail on.`);
if (blocking.length) {
  console.error(`\n${blocking.length} check${blocking.length === 1 ? "" : "s"} Zapier blocks on. Errors stop a push, Publishing Tasks stop a promotion.`);
  process.exit(1);
}
console.log("Zapier blocks on nothing in dist/zapier.");
'
