import { t, hasKey, locale, dateOptions } from '/js/i18n.js';

const TOKEN_KEY = 'sep.jwt';
const THEME_KEY = 'sep.theme';

export function getToken() {
  return localStorage.getItem(TOKEN_KEY) || '';
}

export function setToken(token) {
  localStorage.setItem(TOKEN_KEY, token);
}

export function clearToken() {
  localStorage.removeItem(TOKEN_KEY);
}

export async function api(path, { method = 'GET', body = null, headers = {}, auth = 'user', basic = '' } = {}) {
  const h = { 'Accept': 'application/json', ...headers };
  if (body !== null && !(body instanceof FormData)) {
    h['Content-Type'] = 'application/json';
  }

  if (auth === 'user') {
    const token = getToken();
    if (token) h['Authorization'] = `Bearer ${token}`;
  }
  if (auth === 'admin' && basic) {
    h['Authorization'] = `Basic ${basic}`;
  }

  const res = await fetch(path, {
    method,
    headers: h,
    body: body === null ? null : (body instanceof FormData ? body : JSON.stringify(body))
  });

  const ct = res.headers.get('content-type') || '';
  const isJson = ct.includes('application/json');
  const data = isJson ? await res.json().catch(() => null)
    : ct.includes('spreadsheetml') ? await res.blob()
    : await res.text().catch(() => '');

  if (!res.ok) {
    const error = new Error(formatApiError(data, res.status));
    error.code = data?.code || '';
    throw error;
  }
  return data;
}

function validationMessage(item) {
  const field = String((item.loc || []).at(-1) ?? '');
  const key = `error.v.${item.type}`;
  const text = t(hasKey(key) ? key : 'error.v.invalid');
  return hasKey(`field.${field}`) ? `${t(`field.${field}`)}: ${text}` : text;
}

function formatApiError(data, status) {
  if (data && typeof data === 'object') {
    if (data.code && hasKey(`error.${data.code}`)) return t(`error.${data.code}`, data.params || {});
    if (Array.isArray(data.detail)) return data.detail.map(validationMessage).join('\n');
    if (typeof data.detail === 'string') return data.detail;
  }
  return t('error.http', { status });
}

export function qs(sel, root = document) {
  return root.querySelector(sel);
}

export function qsa(sel, root = document) {
  return Array.from(root.querySelectorAll(sel));
}

// The API sends UTC times without a zone suffix; without one the browser reads them as local.
export function parseUtc(iso) {
  const text = String(iso);
  return new Date(/(Z|[+-]\d\d:?\d\d)$/.test(text) ? text : `${text}Z`);
}

export function fmtDate(iso) {
  try {
    return parseUtc(iso).toLocaleString(locale(), dateOptions());
  } catch {
    return String(iso);
  }
}

export function icon(name) {
  return `<svg class="icon" aria-hidden="true"><use href="/icons.svg#${name}"/></svg>`;
}

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([type="hidden"]):not([disabled]), select, textarea';
const openers = new Map();

export function openModal(id) {
  const el = document.getElementById(id);
  qsa('input[id], textarea[id]', el).forEach(input => setFieldError(input, ''));
  if (!el.classList.contains('open')) openers.set(id, document.activeElement);
  // "Saved" from the previous dialog would cover the buttons of this one.
  toastContainer?.querySelectorAll('.toast.success').forEach(message => message.remove());
  el.classList.add('open');
  el.querySelector('.modal-content')?.focus();
}

export function closeModal(id) {
  const el = document.getElementById(id);
  if (!el.classList.contains('open')) return;
  el.classList.remove('open');
  openers.get(id)?.focus?.();
}

// Escape closes the top dialog; Tab stays inside it.
function handleDialogKeys(e) {
  const dialog = qsa('.modal.open').at(-1);
  if (!dialog) return;
  if (e.key === 'Escape') {
    closeModal(dialog.id);
  } else if (e.key === 'Tab') {
    const items = qsa(FOCUSABLE, dialog).filter(el => el.offsetParent !== null);
    const first = items[0];
    const last = items.at(-1);
    const outside = !items.includes(document.activeElement);
    if (first && (e.shiftKey ? outside || document.activeElement === first : outside || document.activeElement === last)) {
      e.preventDefault();
      (e.shiftKey ? last : first).focus();
    }
  }
}

/* ========== Searchable select ========== */
export function comboBox(input, dropdown) {
  input.setAttribute('role', 'combobox');
  input.setAttribute('aria-controls', dropdown.id);
  input.setAttribute('aria-expanded', 'false');
  dropdown.setAttribute('role', 'listbox');
  // Safari does not focus buttons on click: keep focus in the box so the list survives until the click.
  dropdown.addEventListener('mousedown', e => e.preventDefault());
  if (typeof MutationObserver === 'undefined') return;
  new MutationObserver(() => input.setAttribute('aria-expanded', String(dropdown.classList.contains('open'))))
    .observe(dropdown, { attributes: true, attributeFilter: ['class'] });
}

/* ========== Focus after re-rendering ========== */
// Lists are redrawn as a whole and views are hidden: without this, keyboard focus drops to the page body.
function keepFocus() {
  let last = null;
  document.addEventListener('focusin', e => { last = e.target; });
  const shown = el => el && el.isConnected && el.offsetParent !== null;
  new MutationObserver(() => {
    if (!last || document.activeElement !== document.body || shown(last)) return;
    const names = { join: ['join', 'leave'], leave: ['leave', 'join'] };
    const same = Object.entries(last.dataset).filter(([name]) => name !== 'label')
      .flatMap(([name, value]) => (names[name] || [name]).map(n => `[data-${n}="${CSS.escape(value)}"]`));
    const target = [...same, '.tabbtn.active'].map(selector => qsa(selector).find(shown)).find(Boolean);
    last = null;
    target?.focus();
  }).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['style'] });
}

/* ========== Forms ========== */
export function setFieldError(input, message) {
  const note = document.getElementById(`${input.id}-error`);
  if (!note) return;
  note.textContent = message;
  note.hidden = !message;
  // data-hint: ids of the notes that always belong to this field.
  const describedBy = [message ? note.id : '', input.dataset.hint || ''].filter(Boolean).join(' ');
  if (message) input.setAttribute('aria-invalid', 'true');
  else input.removeAttribute('aria-invalid');
  if (describedBy) input.setAttribute('aria-describedby', describedBy);
  else input.removeAttribute('aria-describedby');
}

function fieldProblem(input) {
  const value = input.type === 'password' ? input.value : input.value.trim();
  if (input.required && !value) return t('form.required');
  if (value && input.minLength > 0 && value.length < input.minLength) return t('form.minLength', { count: input.minLength });
  if (input.type === 'number' && value && input.min && Number(value) < Number(input.min)) return t('form.min', { min: input.min });
  return '';
}

/** Shows a message next to every wrong field and focuses the first one. */
export function validateForm(form) {
  let first = null;
  qsa('input[id], textarea[id]', form).forEach(input => {
    const message = input.offsetParent === null ? '' : fieldProblem(input);
    setFieldError(input, message);
    if (message) {
      first = first || input;
      input.addEventListener('input', () => setFieldError(input, ''), { once: true });
    }
  });
  first?.focus();
  return !first;
}

export function setStatus(el, message, isError = false) {
  el.textContent = message;
  el.classList.toggle('error', isError);
}

/** A server error: next to the field it is about when known, else in the form status. */
export function showError(status, error, fields = {}) {
  const input = fields[error.code];
  if (input) {
    setStatus(status, '');
    setFieldError(input, error.message);
    input.focus();
    input.addEventListener('input', () => setFieldError(input, ''), { once: true });
  } else {
    setStatus(status, error.message, true);
  }
}

export function initPasswordToggles() {
  qsa('[data-pass]').forEach(button => button.addEventListener('click', () => {
    const input = document.getElementById(button.dataset.pass);
    const show = input.type === 'password';
    input.type = show ? 'text' : 'password';
    button.setAttribute('aria-pressed', String(show));
    button.innerHTML = icon(show ? 'eye-off' : 'eye');
  }));
}

// On phones each row becomes a card; every cell needs its column's name.
function stackTables() {
  qsa('table.stack').forEach(table => {
    const label = () => {
      const heads = qsa('thead th', table).map(th => th.textContent.trim());
      qsa('tbody tr', table).forEach(row => Array.from(row.children).forEach((cell, i) => {
        cell.dataset.label = cell.colSpan > 1 ? '' : heads[i] || '';
      }));
    };
    new MutationObserver(label).observe(table, { childList: true, subtree: true });
    label();
  });
}

export function escapeHtml(s) {
  return String(s)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;');
}

/* ========== Theme management ========== */
export function initTheme() {
  const saved = localStorage.getItem(THEME_KEY);
  if (saved === 'dark' || saved === 'light') {
    document.documentElement.setAttribute('data-theme', saved);
  }
}

export function toggleTheme() {
  const current = document.documentElement.getAttribute('data-theme');
  const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
  let next;
  
  if (current === 'dark') {
    next = 'light';
  } else if (current === 'light') {
    next = 'dark';
  } else {
    next = prefersDark ? 'light' : 'dark';
  }
  
  document.documentElement.setAttribute('data-theme', next);
  localStorage.setItem(THEME_KEY, next);
  return next;
}

export function getTheme() {
  return document.documentElement.getAttribute('data-theme') || 
         (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
}

/* ========== Toast notifications ========== */
let toastContainer = null;

function ensureToastContainer() {
  if (!toastContainer) {
    toastContainer = document.createElement('div');
    toastContainer.className = 'toast-container';
    toastContainer.setAttribute('role', 'status'); // present before its first message, so it is announced
    document.body.appendChild(toastContainer);
  }
  return toastContainer;
}

export function toast(message, type = 'info', duration = 4000) {
  const container = ensureToastContainer();
  
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  if (type === 'error') el.setAttribute('role', 'alert');
  
  const icons = { success: 'check', error: 'alert', warn: 'alert', info: 'info' };

  el.innerHTML = `
    ${icon(icons[type] || icons.info)}
    <span>${escapeHtml(message)}</span>
    <button type="button" class="toast-close" aria-label="${escapeHtml(t('common.close'))}">${icon('close')}</button>
  `;

  const close = () => {
    el.style.animation = 'fadeIn .2s ease reverse';
    setTimeout(() => el.remove(), 200);
  };
  
  el.querySelector('.toast-close').onclick = close;
  container.appendChild(el);
  
  if (duration > 0) {
    setTimeout(close, duration);
  }
  
  return el;
}

/* ========== Init common ========== */
export function initCommon() {
  initTheme();
  const buttons = qsa('.theme-toggle');
  const paint = () => buttons.forEach(b => { b.innerHTML = icon(getTheme() === 'dark' ? 'sun' : 'moon'); });
  paint();
  buttons.forEach(b => b.addEventListener('click', () => { toggleTheme(); paint(); }));
  qsa('.modal [data-close]').forEach(b => b.addEventListener('click', () => closeModal(b.closest('.modal').id)));
  document.addEventListener('keydown', handleDialogKeys);
  stackTables();
  keepFocus();
  ensureToastContainer();
  // Messages already on screen follow the language; server messages in a form status are dropped.
  document.addEventListener('langchange', () => {
    qsa('[aria-invalid="true"]').forEach(input => setFieldError(input, fieldProblem(input)));
    qsa('.form-status').forEach(el => setStatus(el, ''));
  });
}
