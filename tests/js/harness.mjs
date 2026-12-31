// Loads one of the frontend scripts in Node with a minimal DOM stub, runs a
// snippet inside it and prints the result as JSON.
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const [, , script, snippetFile] = process.argv;

const elements = new Map();
function element() {
  const el = {
    value: '', textContent: '', innerHTML: '', checked: false, style: {}, dataset: {},
    classList: { add() {}, remove() {}, toggle() {} },
    addEventListener() {}, querySelectorAll: () => [], querySelector: () => null,
    appendChild() {}, remove() {}, click() {}, setAttribute() {}, getAttribute: () => null,
  };
  return el;
}
const qs = (selector) => {
  if (!elements.has(selector)) elements.set(selector, element());
  return elements.get(selector);
};

const strip = (source) => source
  .replace(/^import .*$/gm, '')
  .replace(/^await initI18n\(\);$/m, '')
  .replace(/^export /gm, '');

const sandbox = {
  elements,
  qsStub: qs,
  requests: [],
  blobs: [],
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  window: { matchMedia: () => ({ matches: false }) },
  document: {
    documentElement: element(), body: element(),
    getElementById: (id) => qs(`#${id}`), querySelector: qs, querySelectorAll: () => [],
    createElement: element, addEventListener() {},
  },
  URL: { createObjectURL: () => 'blob:test', revokeObjectURL() {} },
  URLSearchParams, Intl, btoa, TextEncoder, setTimeout: () => 0, clearTimeout() {}, console,
  confirm: () => true, prompt: () => null,
  fetch: async () => ({ ok: true, headers: { get: () => 'application/json' }, json: async () => [] }),
};
sandbox.Blob = class { constructor(parts) { sandbox.blobs.push(parts.join('')); } };
vm.createContext(sandbox);

const read = (name) => readFileSync(new URL(`../../frontend/js/${name}`, import.meta.url), 'utf8');
vm.runInContext(strip(read('i18n.js')), sandbox);
const english = readFileSync(new URL('../../frontend/i18n/en.json', import.meta.url), 'utf8');
vm.runInContext(`setDictionary('en', ${english});`, sandbox);
vm.runInContext(strip(read('common.js')), sandbox);
if (script !== 'common.js') {
  vm.runInContext('qs = qsStub; qsa = () => []; initCommon = () => {}; initPasswordToggles = () => {}; toast = () => {};', sandbox);
  vm.runInContext(strip(read(script)).replace(/^bootstrap\(\);$/m, ''), sandbox);
}
const result = await vm.runInContext(`(async () => { ${readFileSync(snippetFile, 'utf8')} })()`, sandbox);
process.stdout.write(JSON.stringify(result ?? null));
