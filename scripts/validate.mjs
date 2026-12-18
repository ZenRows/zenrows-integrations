// Checks what each host ships: skill frontmatter, skill references, manifests
// (against the JSON Schema they declare), the marketplace catalogs at the top of
// the repo, and that no whole-file override was copied from an older shared file.
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { basename, dirname, join, relative } from "node:path";
import Ajv from "ajv";
import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import { parse as parseYaml, parseDocument, visit } from "yaml";
import { catalogs, hostSkillName, hostSkills, hosts, isCodeHost, listFiles, prepareRender, platformsDir, readLock, renderHost, root, sha256, sharedTextDir, skillNames, textFile, vars } from "./lib.mjs";

const errors = [];
await prepareRender();

const report = [];

// Skill names a text refers to: "use map", every name inside "(use …)", and
// backticked names. Only words in `names` count: the shared names, plus a
// host's own names when checking that host. One-word names count, so a plain
// "use map" is caught on a host that ships map as zenrows-map, while OpenClaw's
// skill "zenrows" doesn't turn every `zenrows` server mention on other hosts
// into a reference.
function skillReferences(text, names) {
  const refs = new Set();
  const add = (s) => {
    for (const [word] of s.matchAll(/(?<![\w-])[a-z][a-z0-9]*(?:-[a-z0-9]+)*(?![\w-])/g)) if (names.has(word)) refs.add(word);
  };
  for (const [, word] of text.matchAll(/\buse (?:the )?`?([a-z][a-z0-9-]*)(?![\w-])/g)) add(word);
  for (const [, inner] of text.matchAll(/\(use ([^()]*)\)/g)) add(inner);
  for (const [, word] of text.matchAll(/`([a-z][a-z0-9-]*)`/g)) add(word);
  return refs;
}

// Shared skills and host skill text must write references as {{skill:name}},
// so a host that renames a skill gets its own name. Checked on the sources, so
// a plain name is caught even while no host renames anything.
const shared = skillNames();
const sources = [
  ...shared.map((n) => `skills/${n}/SKILL.md`),
  ...hosts().flatMap((h) => listFiles(join(platformsDir, h, "skills")).map((f) => `platforms/${h}/skills/${f}`)),
];
for (const file of sources) {
  const text = readFileSync(join(root, file), "utf8").replace(/\{\{\s*skill:[a-z0-9-]+\s*\}\}/g, "");
  const name = text.match(/^name: *([a-z][a-z0-9-]*) *$/m);
  if (name && shared.includes(name[1])) errors.push(`${file}: write name: {{skill:${name[1]}}}, not the plain name`);
  for (const ref of skillReferences(text, new Set(shared))) {
    if (shared.includes(ref)) errors.push(`${file}: refers to the skill "${ref}" by its plain name; write {{skill:${ref}}}`);
  }
}

// JSON Schemas are downloaded from the URL a file declares in "$schema" on each
// run, since a schema can gain optional fields under the same URL (o11's does),
// and kept in .cache/schemas/ (git-ignored) for when the network is down.
// A YAML file names its schema on its first line, the way editors read it:
// # yaml-language-server: $schema=<url> (o11's listing does).
const yamlSchema = (text) => text.match(/^# yaml-language-server: \$schema=(\S+)/)?.[1];

async function loadSchemas() {
  const urls = new Set();
  for (const host of hosts()) {
    const tops = catalogs()
      .filter((c) => c.host === host && existsSync(join(root, c.file)))
      .map(({ file }) => [file, readFileSync(join(root, file))]);
    for (const [file, buf] of [...renderHost(host), ...tops]) {
      const yamlUrl = /\.ya?ml$/.test(file) && yamlSchema(buf.toString("utf8"));
      if (yamlUrl) urls.add(yamlUrl);
      if (!file.endsWith(".json")) continue;
      try {
        const url = JSON.parse(buf.toString("utf8")).$schema;
        if (url) urls.add(url);
      } catch {
        // Invalid JSON is reported below, with the file it's in.
      }
    }
  }
  const loaded = new Map();
  for (const url of urls) {
    const { hostname, pathname } = new URL(url);
    const cached = join(root, ".cache", "schemas", hostname, pathname);
    try {
      const res = await fetch(url, { signal: AbortSignal.timeout(20000) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const text = await res.text();
      loaded.set(url, JSON.parse(text));
      mkdirSync(dirname(cached), { recursive: true });
      writeFileSync(cached, text);
    } catch (e) {
      if (existsSync(cached)) {
        console.warn(`⚠️ couldn't download ${url} (${e.cause?.code ?? e.message}); using the copy in .cache/schemas`);
        loaded.set(url, JSON.parse(readFileSync(cached, "utf8")));
      } else {
        loaded.set(url, new Error(`couldn't download ${url} (${e.cause?.code ?? e.message})`));
      }
    }
  }
  return loaded;
}

const schemas = await loadSchemas();
// A schema names its own draft; Ajv takes 2020-12 and draft-07 (turbo.json's) in separate classes.
const ajv = { draft07: new Ajv({ allErrors: true, strict: false }), latest: new Ajv2020({ allErrors: true, strict: false }) };
// Schemas use formats such as uri, email and date-time; without these Ajv skips them.
for (const instance of Object.values(ajv)) addFormats(instance);
const validators = new Map();
function schemaErrors(url, json) {
  const schema = schemas.get(url);
  if (schema instanceof Error) return [`can't be checked against its schema: ${schema.message}`];
  if (!validators.has(url)) validators.set(url, ajv[/draft-07/.test(schema.$schema ?? "") ? "draft07" : "latest"].compile(schema));
  const check = validators.get(url);
  return check(json) ? [] : check.errors.map((e) => `${e.instancePath || "/"} ${e.message}`);
}

// Parses a JSON file and checks it against its "$schema". Returns the JSON, or
// undefined after recording an error.
// OpenAI declares OAuth under mcpServers.<name>.extensions["com.openai"], as its
// docs show, but the Agent Plugins MCP schema doesn't list "extensions" on a
// server. Check the rest of the file against the schema.
function withoutServerExtensions(json) {
  if (!json.mcpServers || typeof json.mcpServers !== "object") return json;
  const servers = Object.fromEntries(Object.entries(json.mcpServers).map(([name, { extensions, ...server }]) => [name, server]));
  return { ...json, mcpServers: servers };
}

function readJson(host, file, buf) {
  let json;
  try {
    json = JSON.parse(buf.toString("utf8"));
  } catch (e) {
    errors.push(`${host}: ${file} is not valid JSON (${e.message})`);
    return undefined;
  }
  if (json.$schema) {
    for (const problem of schemaErrors(json.$schema, withoutServerExtensions(json))) errors.push(`${host}: ${file} ${problem}`);
  }
  return json;
}

for (const host of hosts()) {
  const files = renderHost(host);
  const values = vars(host);
  const own = hostSkills(host, values);
  const shipped = new Set(own.map((s) => hostSkillName(values, s.name)));

  for (const [path, buf] of files) {
    const m = path.match(/^skills\/([^/]+)\/SKILL\.md$/);
    if (!m) continue;
    const text = buf.toString("utf8");
    const front = text.match(/^---\n([\s\S]*?)\n---\n/);
    if (!front) {
      errors.push(`${host}: ${path} has no frontmatter`);
      continue;
    }
    const meta = parseYaml(front[1]) ?? {};
    if (!meta.description) errors.push(`${host}: ${path} has no description`);
    if (meta.name !== m[1]) errors.push(`${host}: ${path} is named "${meta.name}", expected "${m[1]}"`);

    // References to other skills ("use map", "(use map or crawl)", "the `map`
    // skill") must name a skill this host ships, under its name on this host.
    for (const ref of skillReferences(text, new Set([...shared, ...shipped]))) {
      if (!shipped.has(ref)) errors.push(`${host}: ${path} refers to skill "${ref}", which ${host} doesn't ship`);
    }
  }

  // Every JSON file must parse, wherever the host keeps it; the plugin manifest
  // (plugin.json, at the root or in a folder such as .claude-plugin/) needs the
  // fields every host reads.
  const manifests = [];
  for (const [file, buf] of [...files].filter(([f]) => f.endsWith(".json"))) {
    const json = readJson(host, file, buf);
    if (!json || basename(file) !== "plugin.json") continue;
    manifests.push(file);
    for (const key of ["name", "version", "description"]) {
      if (!json[key]) errors.push(`${host}: ${file} has no "${key}"`);
    }
  }
  if (!manifests.length && !isCodeHost(values)) errors.push(`${host}: no plugin.json in platforms/${host}/`);

  // A YAML file that names its schema is checked against it, as plain data:
  // listing sites reject duplicate keys and aliases.
  for (const [file, buf] of [...files].filter(([f]) => /\.ya?ml$/.test(f))) {
    const url = yamlSchema(buf.toString("utf8"));
    if (!url) continue;
    const doc = parseDocument(buf.toString("utf8"), { uniqueKeys: true });
    for (const e of doc.errors) errors.push(`${host}: ${file}: ${e.message.split("\n")[0]}`);
    if (doc.errors.length) continue;
    let alias = false;
    visit(doc, { Alias: () => ((alias = true), visit.BREAK) });
    if (alias) errors.push(`${host}: ${file} uses a YAML alias; write the value out each time`);
    for (const problem of schemaErrors(url, doc.toJS())) errors.push(`${host}: ${file} ${problem}`);
  }

  // Marketplace catalogs at the top of the repo must point at this host's
  // dist/ folder, with this host's version.
  for (const { file } of catalogs().filter((c) => c.host === host)) {
    if (!existsSync(join(root, file))) {
      errors.push(`${host}: release-please-config.json lists ${file}, which doesn't exist`);
      continue;
    }
    const json = readJson(host, file, readFileSync(join(root, file)));
    const entry = json?.plugins?.find((p) => p.source === `./dist/${host}`);
    if (!json) continue;
    if (!entry) errors.push(`${host}: ${file} has no plugin with source "./dist/${host}"`);
    for (const [where, version] of [["metadata.version", json.metadata?.version], ["the plugin's version", entry?.version]]) {
      if (version !== undefined && version !== values.version) {
        errors.push(`${host}: ${file} ${where} is ${version}, but .release-please-manifest.json says ${values.version}`);
      }
    }
  }

  if (values.mirror !== undefined && !/^[\w.-]+\/[\w.-]+$/.test(String(values.mirror))) {
    errors.push(`${host}: vars.yaml mirror: is "${values.mirror}", expected <owner>/<repo>`);
  }

  // The release workflow waits for a prod-approvers approval only when
  // approval: is exactly true, so anything else that looks like a request for
  // one (yes, "true", a misspelt key) would release without it.
  if (values.approval !== undefined && typeof values.approval !== "boolean") {
    errors.push(`${host}: vars.yaml approval: is ${JSON.stringify(values.approval)}, expected true or false`);
  }
  for (const key of Object.keys(values ?? {})) {
    if (key !== "approval" && /ap+r+o+v/i.test(key)) {
      errors.push(`${host}: vars.yaml has ${key}:, did you mean approval:?`);
    }
  }

  // Every released host says whether its releases are uploaded somewhere by
  // hand, so the release workflow knows whether to post a reminder. A host with
  // no release-please entry (a code host not released from here) never gets a
  // tag, so a reminder could never fire for it.
  const upload = values.upload;
  if (values.version === undefined) {
    if (upload !== undefined && upload !== false) {
      errors.push(`${host}: vars.yaml sets upload:, but ${host} has no release, so an upload reminder can never fire`);
    }
  } else if (upload === undefined) {
    errors.push(`${host}: vars.yaml has no upload: (false, or to: and url:; see CONTRIBUTING.md)`);
  } else if (
    upload !== false &&
    // The reminder links them as Slack's <url|to>, which a space, <, > or | would cut short.
    !(typeof upload?.to === "string" && upload.to.trim() && !/[<>|]/.test(upload.to) && typeof upload.url === "string" && /^https:\/\/[^\s<>|]+$/.test(upload.url))
  ) {
    errors.push(`${host}: vars.yaml upload: must be false, or to: <where> and url: <https:// link>, without spaces in the link or <, > or | in either`);
  }

  // A whole-file override stops receiving fixes to the shared file it copied.
  const lock = readLock(host);
  for (const [shared, hash] of Object.entries(lock)) {
    const file = join(root, shared);
    if (!existsSync(file)) {
      errors.push(`${host}: overrides.lock lists ${shared}, which no longer exists`);
      continue;
    }
    const now = sha256(readFileSync(file)).slice(0, 12);
    if (now !== hash) {
      const skill = shared.split("/")[1];
      errors.push(
        `${shared} changed (${hash} → ${now}), but platforms/${host} overrides it.\n` +
          `   Apply the change to the ${host} copy if it's relevant, then run: npm run override:ack -- ${host} ${skill}`,
      );
    }
  }
  for (const file of listFiles(join(platformsDir, host, "skills")).filter((f) => f.endsWith("/SKILL.md"))) {
    const shared = `skills/${file}`;
    if (!existsSync(join(root, shared))) continue; // a skill only this host has, not an override
    if (!(shared in lock)) errors.push(`${host}: platforms/${host}/skills/${file} overrides ${shared} but isn't in overrides.lock (use npm run override)`);
  }

  // Placeholders left by npm run new-host.
  for (const file of listFiles(join(platformsDir, host))) {
    const text = readFileSync(join(platformsDir, host, file), "utf8");
    if (text.includes("TODO(new-host)")) errors.push(`${host}: platforms/${host}/${file} still has a TODO(new-host)`);
  }

  // Checks only one host needs, such as OpenAI's submission limits, live in
  // platforms/<host>/scripts/validate.mjs and run on the committed dist/<host>.
  const extra = join(platformsDir, host, "scripts", "validate.mjs");
  if (existsSync(extra)) {
    const run = spawnSync(process.execPath, [extra, join(root, "dist", host)], { encoding: "utf8" });
    if (run.status !== 0) errors.push(`${host}: platforms/${host}/scripts/validate.mjs failed:\n${(run.stderr || run.stdout).trim()}`);
  }

  // A code host's README stays here (it isn't shipped) and the repo's hosts
  // list links to it.
  if (isCodeHost(values)) {
    if (!existsSync(join(platformsDir, host, "README.md"))) {
      errors.push(`${host}: a code host needs platforms/${host}/README.md; the hosts list in README.md links to it`);
    }
    // Code that calls the API names its own host in X-ZenRows-Client, or the
    // gateway counts its traffic as someone else's. A listing has no code, and
    // docs., www. and app. are links for people, not API calls.
    const code = [...files].filter(([f]) => /\.[cm]?[jt]sx?$/.test(f) && !/\.test\.|__tests__\//.test(f)).map(([, buf]) => buf.toString("utf8")).join("\n");
    const apiHost = [...code.matchAll(/\b((?:[a-z0-9-]+\.)*([a-z0-9-]+)\.zenrows\.com)\b/gi)].find(([, , label]) => !["docs", "www", "app"].includes(label.toLowerCase()))?.[1];
    const clients = [...code.matchAll(/["'`]X-ZenRows-Client["'`]\s*[:,]\s*["'`]([^"'`]*)["'`]/gi)].map(([, id]) => id);
    if (apiHost && clients.length === 0) {
      errors.push(`${host}: its code calls ${apiHost} without sending X-ZenRows-Client: ${host} (see CONTRIBUTING.md)`);
    }
    for (const id of new Set(clients.filter((id) => id !== host))) {
      errors.push(`${host}: its code sends X-ZenRows-Client: ${id}, but a host sends its own id, X-ZenRows-Client: ${host} (see CONTRIBUTING.md)`);
    }
    report.push(`${host}: code host, ships only its own files`);
    continue;
  }

  // How much skill text the host owns instead of sharing: its slot files and
  // whole-file overrides. Information only; a growing number is worth a look.
  const owned = listFiles(join(platformsDir, host, "skills"))
    .map((f) => readFileSync(join(platformsDir, host, "skills", f), "utf8").split("\n").filter(Boolean).length)
    .reduce((a, b) => a + b, 0);
  report.push(`${host}: ${Object.keys(lock).length} whole-file overrides, ${owned} skill lines of its own (slots and overrides)`);
}

// An optional slot ({{>? name}}) renders as nothing on a host without its file,
// so a misspelt name would never show up. At least one host must fill it.
for (const skill of skillNames()) {
  const text = readFileSync(join(root, "skills", skill, "SKILL.md"), "utf8");
  for (const [, slot] of text.matchAll(/\{\{>\?\s*([a-z0-9_-]+)\s*\}\}/g)) {
    if (!hosts().some((host) => existsSync(join(platformsDir, host, "skills", skill, `${slot}.md`)))) {
      errors.push(`skills/${skill}/SKILL.md: optional slot {{>? ${slot}}} has no platforms/<host>/skills/${skill}/${slot}.md on any host`);
    }
  }
}

// shared/text/ snippets are plain text, so they read the same in a skill and in
// a code string, and each must be used somewhere ({{< name}} or {{text:name}}).
// A code host's README isn't rendered, and vars.yaml and overrides.lock are
// inputs, so a snippet named only there isn't used.
const codeHostReadmes = hosts().filter((h) => isCodeHost(vars(h))).map((h) => `${h}/README.md`);
const snippetSources = [
  join(root, "shared", "README.md"),
  join(root, "shared", "endpoints.yaml"),
  join(root, "shared", "actions.yaml"),
  // The cost sentences every generated action or tool ends with.
  join(root, "scripts", "lib.mjs"),
  ...skillNames().map((n) => join(root, "skills", n, "SKILL.md")),
  ...listFiles(platformsDir)
    .filter((f) => !codeHostReadmes.includes(f) && !/\/(vars\.yaml|overrides\.lock)$/.test(f))
    .map((f) => join(platformsDir, f)),
];
const used = new Set();
// {{< name}} or {{text:name}}.
const snippetNames = (text) => [...text.matchAll(/\{\{(<\s*|\s*text:)([a-z0-9-]+)\s*\}\}/g)].map((m) => m[2]);
for (const file of snippetSources) {
  if (!textFile.test(file)) continue;
  for (const name of snippetNames(readFileSync(file, "utf8"))) used.add(name);
}
for (const file of listFiles(sharedTextDir)) {
  const name = file.replace(/\.md$/, "");
  const text = readFileSync(join(sharedTextDir, file), "utf8");
  // A warning, not an error: a shared fact can land before the hosts that use it.
  if (!used.has(name)) console.warn(`⚠️ shared/text/${file} isn't used by any skill or host yet`);
  // Backticks, *, links and headings would show up as is in a code string.
  // _ and [ ] don't count: parameter names (js_render) and [{...}] use them.
  if (/[`*]/.test(text) || /\]\(/.test(text) || /^#/.test(text.trim())) errors.push(`shared/text/${file} has markdown; keep snippets plain text so code can use them`);
  if (text.trim().includes("\n")) errors.push(`shared/text/${file} has more than one line; keep one fact per snippet`);
  // A copy of the fact written out would miss the next change to it.
  for (const source of snippetSources) {
    if (readFileSync(source, "utf8").includes(text.trim())) {
      errors.push(`${relative(root, source)} writes out shared/text/${file}; use {{< ${name}}} (or {{text:${name}}} in code) instead`);
    }
  }
}

// The name is written "Zenrows". "ZenRows" stays only in the GitHub org (ZenRows/…)
// and the X-ZenRows-Client header.
// Python is out of this one. dify-datasource imports ZenRowsCrawlClient from the
// third-party zenrows package: an identifier of someone else's, which we can
// neither rename nor misspell. Loosening the pattern instead, to allow ZenRows
// before a capital, would let ZenRowsHook through too and retire the house rule
// that every class in this repo is Zenrows*. The rule stays exactly this strict
// for prose.
const spellsTheName = (file) => textFile.test(file) && !file.endsWith(".py");
for (const file of [...snippetSources, ...codeHostReadmes.map((f) => join(platformsDir, f))]) {
  if (spellsTheName(file) && existsSync(file) && /ZenRows(?!\/|-Client)/.test(readFileSync(file, "utf8"))) {
    errors.push(`${relative(root, file)} writes "ZenRows"; write Zenrows (only the GitHub org ZenRows/ and the X-ZenRows-Client header keep it)`);
  }
}

console.log(report.join("\n"));
if (errors.length) {
  console.error(`\n${errors.map((e) => `❌ ${e}`).join("\n")}`);
  process.exit(1);
}
console.log("All hosts valid.");
