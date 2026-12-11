// The one request, response and error path the generated creates share, so each
// of them carries a descriptor of its operation and nothing else.
//
// A descriptor is { method, server, path, key, query?, body?, json?, binary?,
// lines? }. Values go into the path, the query string or the JSON body by name,
// and empty ones are left out.

const TIMEOUT_MS = 180000;

const CLIENT_HEADERS = { 'X-ZenRows-Client': 'zapier' };

const AUTH_HINT = 'Check the API key in your Zenrows connection.';

// The facts below come from this repo's shared/text/, the same wording the
// Zenrows skills use, and each hint adds what to do about it in Zapier. A hint
// keyed "CODE:reason" applies only to that reason; REQS007 has no hint of its
// own, because its two reasons need opposite next steps.
function sentence(fact, next) {
  return `${fact.charAt(0).toUpperCase()}${fact.slice(1)}. ${next}`;
}

const ERROR_HINTS = {
  AUTH001: AUTH_HINT,
  AUTH002: AUTH_HINT,
  AUTH003: AUTH_HINT,
  AUTH004: sentence("the account's credit allowance is spent", 'Top up or upgrade at https://app.zenrows.com.'),
  AUTH006: sentence("too many requests are running at once", 'Run fewer Zaps at once, or retry this one in a moment.'),
  AUTH014: sentence("this API key reached its credit cap", 'Raise the cap in the Zenrows dashboard.'),
  // Named for the fields the generated actions actually show: Mode, whose only
  // value is Auto, is Adaptive Stealth Mode under the label the spec gives it.
  REQS002: 'This page needs JavaScript rendering or premium proxies. Set the Mode field to Auto.',
  'REQS007:domain_not_prepared': 'Prepare the domain with Request Extract Domain, then retry once Get Extract Domain Status reports ready.',
  'REQS007:page_not_recognised': sentence("the domain is prepared, but this page has nothing Extract extracts (a home or search page, for example)", 'Point the action at a page that holds the data, such as a product page.'),
};

const given = (values, name) => values[name] !== undefined && values[name] !== null && values[name] !== '';

// An empty ID would turn /jobs/{job_id} into /jobs/, which lists every job and
// succeeds, so a value that came out of an earlier step empty fails here.
function buildPath(operation, values) {
  return operation.path.replace(/\{([a-z_]+)\}/g, (_, name) => {
    if (!given(values, name)) {
      throw new Error(`Zenrows: ${name} is empty. Check the value mapped into it.`);
    }
    return encodeURIComponent(String(values[name]));
  });
}

function buildParams(operation, values, apiKey) {
  const params = {};
  for (const name of operation.query || []) {
    if (given(values, name)) params[name] = String(values[name]);
  }
  if (operation.key === 'query') params.apikey = apiKey;
  return params;
}

function buildBody(operation, values) {
  if (!operation.body) return undefined;
  const json = operation.json || [];
  const body = {};
  for (const name of operation.body) {
    if (!given(values, name)) continue;
    body[name] = json.includes(name) ? parseJsonField(name, values[name]) : values[name];
  }
  return body;
}

function parseJsonField(name, value) {
  if (typeof value !== 'string') return value;
  try {
    return JSON.parse(value);
  } catch (error) {
    throw new Error(`Zenrows: ${name} must be JSON. ${error.message}`);
  }
}

// response.headers is a Headers object in zapier-platform-core 18, and a plain
// object in the versions before it.
function contentTypeOf(response) {
  const headers = response.headers;
  if (!headers) return '';
  const value = typeof headers.get === 'function' ? headers.get('content-type') : headers['content-type'];
  return value || '';
}

// NDJSON carries JSON but is not JSON: parsing the whole body as one value
// throws on the second line, so it is excluded here rather than guarded at each
// of the three places that ask.
const isJsonType = (contentType) => contentType.includes('json') && !contentType.includes('ndjson');
const isTextType = (contentType) => contentType.startsWith('text/');

// A raw response is read once, so the content type decides beforehand whether it
// becomes text or bytes. text is kept either way, because an error answer is
// JSON whatever the operation usually returns.
async function readRaw(response) {
  const contentType = contentTypeOf(response);
  if (isJsonType(contentType) || isTextType(contentType)) {
    return { contentType, text: await response.text() };
  }
  const data = await response.buffer();
  return { contentType, data, text: data.toString('utf8') };
}

// response.json is only read where the content type says there is JSON to read:
// across zapier-platform-core versions it has been both a plain property and a
// getter that parses, and a getter would throw on an HTML page.
function readOrdinary(response) {
  const contentType = contentTypeOf(response);
  return { contentType, text: response.content, json: isJsonType(contentType) ? response.json : undefined };
}

// NDJSON as a list, the same shape for no lines, one or many.
function readLines(text) {
  return String(text || '')
    .split('\n')
    .filter((line) => line.trim() !== '')
    .map((line) => JSON.parse(line));
}

const isPlainObject = (value) => typeof value === 'object' && value !== null && !Array.isArray(value);

const asFields = (value) => (isPlainObject(value) ? value : { data: value });

// The API labels some JSON text/plain, an Extract result among them, and a Zap
// can only map fields it can see, so text that looks like JSON is parsed.
function parseJsonText(text) {
  if (!/^\s*[[{]/.test(String(text || ''))) return text;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

// Zapier shows a step's output as fields of one object, so a list or a scalar
// is wrapped, and a file is stashed and returned as the URL of the stash.
async function shape(z, operation, payload) {
  if (operation.lines) return { data: readLines(payload.text) };
  if (isJsonType(payload.contentType)) {
    return asFields(payload.json !== undefined ? payload.json : JSON.parse(payload.text));
  }
  if (payload.contentType.startsWith('text/plain')) return asFields(parseJsonText(payload.text));
  if (isTextType(payload.contentType) || !payload.data) return { data: payload.text };
  const extension = payload.contentType.split(';')[0].split('/')[1] || 'bin';
  const url = await z.stashFile(payload.data, payload.data.length, `zenrows.${extension}`, payload.contentType);
  return { file: url };
}

// The API answers every failure with a code and a reason
// (https://docs.zenrows.com/api-error-codes); the message keeps both, and adds
// what to do next for the codes where Zapier changes the answer. Anything that
// isn't one of those answers keeps Zapier's own error.
function parseProblem(text) {
  if (typeof text !== 'string' || !text.trim()) return null;
  let body;
  try {
    body = JSON.parse(text);
  } catch {
    return null;
  }
  if (!isPlainObject(body) || typeof body.code !== 'string') return null;
  const reason = typeof body.detail === 'string' ? body.detail : typeof body.title === 'string' ? body.title : 'Request failed';
  return { code: body.code, reason, tag: typeof body.reason === 'string' ? body.reason : undefined };
}

function zenrowsError(status, text, fallback) {
  const problem = parseProblem(text);
  if (!problem) return fallback;
  const hint = (problem.tag ? ERROR_HINTS[`${problem.code}:${problem.tag}`] : undefined) || ERROR_HINTS[problem.code];
  return new Error(`Zenrows error ${problem.code} (HTTP ${status}): ${problem.reason}${hint ? ` ${hint}` : ''}`);
}

async function callOperation(z, bundle, operation) {
  const values = bundle.inputData || {};
  const apiKey = bundle.authData.apikey;
  const body = buildBody(operation, values);
  const response = await z.request({
    url: `${operation.server}${buildPath(operation, values)}`,
    method: operation.method,
    headers: {
      ...(operation.key === 'header' ? { 'X-API-Key': apiKey } : {}),
      ...(body ? { 'Content-Type': 'application/json' } : {}),
      ...CLIENT_HEADERS,
    },
    params: buildParams(operation, values, apiKey),
    timeout: TIMEOUT_MS,
    // Core throws on 4xx and 5xx from inside z.request unless this is set, which
    // would leave the payload below unread and every hint under ERROR_HINTS unused.
    skipThrowForStatus: true,
    ...(body ? { body } : {}),
    ...(operation.binary ? { raw: true } : {}),
  });
  // The payload is read before throwForStatus, so a failure can be reworded
  // from what the API sent rather than from Zapier's summary of it.
  const payload = operation.binary ? await readRaw(response) : readOrdinary(response);
  try {
    response.throwForStatus();
  } catch (error) {
    throw zenrowsError(response.status, payload.text, error);
  }
  return shape(z, operation, payload);
}

const zenrowsClient = { callOperation };

module.exports = { zenrowsClient };
