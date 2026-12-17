// Builds dist/treg/ from treg.yaml next to this file (the catalog's fixed parts)
// and the published API spec: the two endpoints treg lists, with their parameters
// read from the spec, plus the logo at treg's own path. npm run render runs it.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { parse, stringify } from "yaml";

const logo = join(import.meta.dirname, "..", "..", "..", "shared", "assets", "logo.png");

// treg takes a flat map of parameter name to a small object, not JSON Schema, and
// refuses a key it doesn't know, so only these carry over, in this order. pattern is
// dropped: both patterns in the spec are already stated in prose in the description.
// uri is the only format the spec uses, and treg calls it url.
const keys = {
  type: (p) => p.type,
  format: (p) => (p.format === "uri" ? "url" : undefined),
  example: (p) => p.examples?.[0],
  default: (p) => p.default,
  enum: (p) => p.enum,
  min: (p) => p.minimum,
  max: (p) => p.maximum,
  minLength: (p) => p.minLength,
  maxLength: (p) => p.maxLength,
  items: (p) => p.items,
  note: (p) => p.description,
};

// One parameter: the spec's schema, the operation's example for it, and the values
// this row fixes, which win over all of it.
function parameter(schema, required, example, fixed) {
  const read = Object.entries(keys).map(([key, get]) => [key, get(schema)]).filter(([, v]) => v !== undefined);
  // The operation's example is the fallback, so a schema with its own examples wins.
  const value = { required, example, ...Object.fromEntries(read), ...fixed };
  // required sits after type, as treg's own listings write it.
  const order = ["type", "required", ...Object.keys(keys).filter((key) => key !== "type")];
  return Object.fromEntries(order.filter((key) => value[key] !== undefined).map((key) => [key, value[key]]));
}

function parameters(endpoint, fixed) {
  const schema = endpoint.input.query;
  const required = schema.required ?? [];
  const examples = endpoint.example.queryParams ?? {};
  for (const name of Object.keys(fixed)) {
    if (!(name in (schema.properties ?? {}))) throw new Error(`platforms/treg/scripts/treg.yaml: rowParameters fixes "${name}", but the API spec gives ${endpoint.key} no such parameter`);
  }
  return Object.fromEntries(
    Object.entries(schema.properties ?? {}).map(([name, p]) => [name, parameter(p, required.includes(name), examples[name], fixed[name] ?? {})]),
  );
}

export default function render({ fill, apiEndpoints }) {
  const text = fill(readFileSync(join(import.meta.dirname, "treg.yaml"), "utf8"));
  const { rowParameters = {}, ...catalog } = parse(text);

  // Each endpoint names the shared endpoint (shared/endpoints.yaml) whose parameter
  // subset it lists, and gets that subset from the spec, with the values this row
  // fixes on top (rowParameters in treg.yaml).
  const offered = Object.fromEntries(apiEndpoints().map((e) => [e.key, e]));
  for (const endpoint of catalog.endpoints) {
    const key = endpoint.input.queryParams;
    if (!offered[key]) throw new Error(`platforms/treg/scripts/treg.yaml: ${endpoint.id} lists the parameters of "${key}", but the API spec has no endpoint we offer by that name`);
    endpoint.input.queryParams = parameters(offered[key], rowParameters[endpoint.id] ?? {});
  }
  for (const id of Object.keys(rowParameters)) {
    if (!catalog.endpoints.some((e) => e.id === id)) throw new Error(`platforms/treg/scripts/treg.yaml: rowParameters.${id} is for no endpoint this listing has`);
  }

  // The PNG is embedded rather than traced, so shared/assets/ stays the one source of
  // truth for the logo; treg's guide allows an SVG that wraps a PNG.
  const png = readFileSync(logo).toString("base64");
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512"><image width="512" height="512" href="data:image/png;base64,${png}"/></svg>\n`;

  const header = text.split("\n")[0];
  return {
    // treg reads this file with a YAML 1.1 parser, which resolves a bare 2026-12-17 as a
    // date and a bare on or no as a boolean. Writing 1.1 quotes those, so every date and
    // every word-like value reaches treg as the string this file wrote.
    "src/treg/catalog/zenrows.yaml": `${header}\n# Generated from platforms/treg/scripts/treg.yaml, vars.yaml and the API spec; edit those, not this file.\n${stringify(catalog, { lineWidth: 0, aliasDuplicateObjects: false, schema: "yaml-1.1" })}`,
    "src/treg/web/logos/zenrows.svg": svg,
  };
}
