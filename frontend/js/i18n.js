// Interface languages: dictionaries in /i18n/*.json, no build step.
export const LANGS = ['en', 'ru', 'kk'];
export const LANG_KEY = 'sep.lang';
// Kazakh uses the Russian numeric formats: many browsers ship no Kazakh date or number data.
const LOCALES = { en: 'en-GB', ru: 'ru-RU', kk: 'ru-RU' };

let lang = 'en';
let messages = {};
let fallback = {};

export function detectLang(saved, preferred) {
  if (LANGS.includes(saved)) return saved;
  for (const tag of preferred || []) {
    const code = String(tag).toLowerCase().split('-')[0];
    if (LANGS.includes(code)) return code;
  }
  return 'en';
}

export function setDictionary(code, dictionary, english = dictionary) {
  lang = code;
  messages = dictionary;
  fallback = english;
}

export function getLang() {
  return lang;
}

export function locale() {
  return LOCALES[lang];
}

// Kazakh dates stay numeric, so that no Russian month name appears.
export function dateOptions() {
  return { dateStyle: lang === 'kk' ? 'short' : 'medium', timeStyle: 'short' };
}

export function formatNumber(value, digits = 0) {
  return new Intl.NumberFormat(locale(), { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(value);
}

export function hasKey(key) {
  return key in messages || key in fallback;
}

export function t(key, params = {}) {
  let text = messages[key] ?? fallback[key] ?? key;
  if (typeof text === 'object') {
    text = text[new Intl.PluralRules(lang).select(Number(params.count))] ?? text.other;
  }
  return text.replace(/\{(\w+)\}/g, (match, name) => (name in params ? String(params[name]) : match));
}

export function applyI18n(root = document) {
  const targets = [
    ['data-i18n', (el, text) => { el.textContent = text; }],
    ['data-i18n-placeholder', (el, text) => el.setAttribute('placeholder', text)],
    ['data-i18n-aria', (el, text) => { el.setAttribute('aria-label', text); el.setAttribute('title', text); }],
  ];
  for (const [attribute, apply] of targets) {
    root.querySelectorAll(`[${attribute}]`).forEach(el => apply(el, t(el.getAttribute(attribute))));
  }
}

async function loadDictionary(code) {
  const response = await fetch(`/i18n/${code}.json`, { cache: 'no-cache' });
  return response.json();
}

function renderSwitches() {
  document.querySelectorAll('[data-lang-switch]').forEach(box => {
    box.setAttribute('role', 'group');
    box.setAttribute('aria-label', t('common.language'));
    box.innerHTML = LANGS.map(code =>
      `<button type="button" lang="${code}" data-lang="${code}" aria-pressed="${code === lang}">${code.toUpperCase()}</button>`
    ).join('');
    box.querySelectorAll('button').forEach(button => button.addEventListener('click', () => {
      localStorage.setItem(LANG_KEY, button.dataset.lang);
      location.reload(); // every list and message is rendered again in the new language
    }));
  });
}

export async function initI18n() {
  const code = detectLang(localStorage.getItem(LANG_KEY), navigator.languages || [navigator.language]);
  const english = await loadDictionary('en');
  setDictionary(code, code === 'en' ? english : await loadDictionary(code), english);
  document.documentElement.lang = code;
  applyI18n();
  renderSwitches();
}
