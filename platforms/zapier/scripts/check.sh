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

# A failed call is not a pass. Their server is the only place Publishing Tasks
# come from, so a run that could not reach it has checked nothing.
if ! out="$(cd "$app" && npx --yes --package="zapier-platform-cli@$cli" zapier-platform validate -f json)"; then
  echo "zapier-platform validate did not finish, so the checks never ran." >&2
  exit 1
fi

printf '%s' "$out" | node -e '
// validate -f json writes three JSON documents one after another, which neither
// JSON.parse nor a line reader takes: the structural result, the checks, and a
// legend naming what each category costs. Parsing is left to JSON.parse a line
// at a time, so a brace inside a description is its problem rather than ours,
// and anything written that is not JSON is caught rather than passed over.
const text = require("fs").readFileSync(0, "utf8");
const docs = [];
let buffer = "";
for (const line of text.split("\n")) {
  buffer += `${line}\n`;
  try {
    docs.push(JSON.parse(buffer));
    buffer = "";
  } catch {}
}
const stop = (why) => { console.error(`❌ ${why}`); process.exit(1); };
if (buffer.trim()) stop(`validate wrote something that is not JSON: ${buffer.trim().slice(0, 200)}`);
if (!docs.length || !Array.isArray(docs[0])) stop("validate wrote no structural result");

// The legend is written by the pass that calls Zapier, and that call is the
// only place a Publishing Task comes from. A failed call leaves the structural
// result alone behind, and reading that as a clean run would skip every
// Publishing Task without anybody noticing, so its absence fails this.
const isLegend = (doc) => Array.isArray(doc) && doc.length > 0 && doc.every((row) => typeof row[""] === "string");
if (!docs.some(isLegend)) stop("validate wrote no category legend, so the checks against Zapier never ran");

const structural = docs[0];
const checks = docs.slice(1).find((doc) => !isLegend(doc) && Array.isArray(doc) && doc.every((row) => typeof row.Category === "string")) ?? [];
for (const problem of structural) console.error(`❌ structural: ${JSON.stringify(problem)}`);
const blocking = checks.filter((f) => f.Category === "Errors" || f.Category === "Publishing Tasks");
const warnings = checks.filter((f) => f.Category === "Warnings");
for (const f of blocking) console.error(`❌ ${f.Category}: ${f.Method} ${f.Description}`);
if (warnings.length) console.log(`${warnings.length} warning${warnings.length === 1 ? "" : "s"}, which Zapier reviews by hand and this check does not fail on.`);
const bad = structural.length + blocking.length;
if (bad) {
  console.error(`\n${bad} thing${bad === 1 ? "" : "s"} Zapier blocks on. Errors stop a push, Publishing Tasks stop a promotion.`);
  process.exit(1);
}
console.log("Zapier blocks on nothing in dist/zapier.");
'
