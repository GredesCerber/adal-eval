import { api, qs, qsa, openModal, closeModal, escapeHtml, fmtDate, parseUtc, icon, comboBox, initCommon, initPasswordToggles, toast, validateForm, setStatus, showError } from '/js/common.js';
import { initI18n, t, locale, formatNumber } from '/js/i18n.js';

await initI18n();
initCommon();
initPasswordToggles();

// ==================== AUTH ====================
const BASIC_KEY = 'sep.admin.basic';
function setBasic(b64) { sessionStorage.setItem(BASIC_KEY, b64); }
function getBasic() { return sessionStorage.getItem(BASIC_KEY) || ''; }
function clearBasic() { sessionStorage.removeItem(BASIC_KEY); }
// btoa takes one byte per character, so other alphabets go in as UTF-8 bytes.
function b64(user, pass) { return btoa(String.fromCharCode(...new TextEncoder().encode(`${user}:${pass}`))); }

async function adminReq(path, opts = {}) {
  return api(path, { ...opts, auth: 'admin', basic: getBasic() });
}

// The API pages at 200-300 rows by default; the tables and reports need every row.
const ALL_ROWS = 100000;

// Stops spreadsheet programs from running user text as a formula.
function safeCell(value) {
  const text = String(value);
  return typeof value === 'string' && /^[=+\-@\t\r]/.test(text) ? `'${text}` : text;
}

function csvCell(value) {
  return `"${safeCell(value).replace(/"/g, '""')}"`;
}

function debounce(fn, ms = 250) {
  let t;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}

// ==================== STATE ====================
let events = [];
let currentEventId = null;
let criteria = [];
let users = [];
let evalsViewMode = 'detail'; // 'detail' or 'report'
let criteriaCache = {}; // Cache criteria by event_id
let eventsSearch = '';
let eventsSort = 'id-desc';

// ==================== TABS ====================
function showTab(key) {
  qsa('.tabbtn[data-tab]').forEach(b => {
    b.classList.toggle('active', b.dataset.tab === key);
    b.setAttribute('aria-current', b.dataset.tab === key ? 'page' : 'false');
  });
  ['events', 'criteria', 'users', 'evals'].forEach(k => {
    const sec = qs(`#tab-${k}`);
    if (sec) sec.style.display = k === key ? '' : 'none';
  });
  
  // Скрываем/показываем глобальную панель выбора события
  const globalBar = qs('#globalEventBar');
  if (globalBar) {
    globalBar.style.display = key === 'events' ? 'none' : '';
  }
}

function requireEvent() {
  if (!currentEventId) {
    toast(t('admin.pickEventFirst'), 'error');
    return false;
  }
  return true;
}

function emptyRow(columns, text) {
  return `<tr class="empty"><td colspan="${columns}" class="muted">${escapeHtml(text)}</td></tr>`;
}

function badge(active) {
  return `<span class="badge ${active ? 'success' : 'muted'}">${escapeHtml(t(active ? 'admin.active' : 'admin.inactive'))}</span>`;
}

function iconButton(name, labelKey, data, extra = '') {
  const label = escapeHtml(t(labelKey));
  return `<button type="button" class="icon-btn ${extra}" ${data} aria-label="${label}" title="${label}">${icon(name)}</button>`;
}

// ==================== EVENTS ====================
async function loadEvents() {
  const status = qs('#eventsStatus');
  status.textContent = '...';
  try {
    events = await adminReq('/api/admin/events');
    renderEventsTable();
    updateGlobalEventSelect();
    status.textContent = t('admin.total', { count: events.length });
    qs('#globalEventStatus').textContent = '';
  } catch (e) {
    status.textContent = e.message;
  }
}

function codeCell(e) {
  if (e.join_code) {
    const origin = e.join_code_from_upgrade ? `<br><span class="muted">${escapeHtml(t('admin.codeFromUpgradeShort'))}</span>` : '';
    return `<div><span class="join-code">${escapeHtml(e.join_code)}</span>${origin}</div>`;
  }
  return `<span class="muted">${e.is_active ? escapeHtml(t('admin.noCode')) : '—'}</span>`;
}

function renderEventsTable() {
  const body = qs('#eventsBody');
  
  // Фильтрация по поиску
  let filtered = events;
  if (eventsSearch) {
    const q = eventsSearch.toLowerCase();
    filtered = events.filter(e => 
      e.name.toLowerCase().includes(q) || 
      (e.description || '').toLowerCase().includes(q)
    );
  }
  
  // Сортировка
  filtered = [...filtered].sort((a, b) => {
    switch(eventsSort) {
      case 'id-asc': return a.id - b.id;
      case 'id-desc': return b.id - a.id;
      case 'name-asc': return a.name.localeCompare(b.name, locale());
      case 'name-desc': return b.name.localeCompare(a.name, locale());
      default: return b.id - a.id;
    }
  });
  
  qs('#eventsStatus').textContent = t('admin.total', { count: filtered.length });
  body.innerHTML = filtered.map(e => `
    <tr>
      <td>${e.id}</td>
      <td>${escapeHtml(e.name)}</td>
      <td class="muted">${escapeHtml((e.description || '').slice(0, 40))}</td>
      <td>${badge(e.is_active)}</td>
      <td>${codeCell(e)}</td>
      <td class="muted">${e.participants_count ?? '—'}</td>
      <td class="muted">${fmtDate(e.created_at)}</td>
      <td>
        ${iconButton('list', 'nav.criteria', `data-crit="${e.id}"`)}
        ${iconButton('edit', 'common.edit', `data-edit="${e.id}"`)}
        ${iconButton('trash', 'common.delete', `data-del="${e.id}"`, 'danger')}
      </td>
    </tr>
  `).join('') || emptyRow(8, t('events.none'));
  
  // Кнопка критериев - переход на вкладку критериев с выбранным событием
  qsa('button[data-crit]', body).forEach(btn => btn.addEventListener('click', () => {
    const eventId = +btn.dataset.crit;
    selectEvent(eventId);
    showTab('criteria');
    qs('.tabbtn[data-tab="criteria"]').click();
  }));
  qsa('button[data-edit]', body).forEach(btn => btn.addEventListener('click', () => openEventModal(+btn.dataset.edit)));
  qsa('button[data-del]', body).forEach(btn => btn.addEventListener('click', () => deleteEvent(+btn.dataset.del)));
}

function updateGlobalEventSelect() {
  const input = qs('#globalEventSearch');
  const hidden = qs('#globalEvent');
  const dropdown = qs('#eventDropdown');
  const prev = currentEventId;
  
  // Заполняем dropdown
  renderEventDropdown('');
  
  // Восстанавливаем выбранное значение
  if (prev && events.some(e => e.id === prev)) {
    const evt = events.find(e => e.id === prev);
    hidden.value = prev;
    input.value = evt.name;
    input.classList.add('has-value');
  } else if (events.length === 1) {
    hidden.value = events[0].id;
    input.value = events[0].name;
    input.classList.add('has-value');
    currentEventId = events[0].id;
  } else {
    input.value = '';
    input.classList.remove('has-value');
  }
}

function renderEventDropdown(filter) {
  const dropdown = qs('#eventDropdown');
  const hidden = qs('#globalEvent');
  const currentVal = +hidden.value || null;
  
  const filtered = events.filter(e => 
    !filter || e.name.toLowerCase().includes(filter.toLowerCase())
  );
  
  if (filtered.length === 0) {
    dropdown.innerHTML = `<div class="searchable-no-results">${escapeHtml(t('common.nothingFound'))}</div>`;
    return;
  }
  
  dropdown.innerHTML = filtered.map(e => `
    <div role="option" id="event-option-${e.id}" aria-selected="${e.id === currentVal}" class="searchable-option${e.id === currentVal ? ' selected' : ''}" data-id="${e.id}">
      ${escapeHtml(e.name)}${e.is_active ? '' : `<span class="option-badge">${escapeHtml(t('admin.inactive'))}</span>`}
    </div>
  `).join('');
  
  // Клики по опциям
  qsa('.searchable-option', dropdown).forEach(opt => {
    opt.addEventListener('click', () => selectEvent(+opt.dataset.id));
  });
}

function selectEvent(eventId) {
  const input = qs('#globalEventSearch');
  const hidden = qs('#globalEvent');
  const dropdown = qs('#eventDropdown');
  
  const evt = events.find(e => e.id === eventId);
  if (evt) {
    hidden.value = eventId;
    input.value = evt.name;
    input.classList.add('has-value');
    currentEventId = eventId;
    dropdown.classList.remove('open');
    
    // Обновляем данные на текущей вкладке
    const activeTab = qs('.tabbtn.active[data-tab]')?.dataset.tab;
    if (activeTab === 'criteria') loadCriteria();
    if (activeTab === 'evals') loadEvals();
  }
}

function initSearchableEventSelect() {
  const input = qs('#globalEventSearch');
  const dropdown = qs('#eventDropdown');
  const hidden = qs('#globalEvent');
  
  if (!input || !dropdown) return;
  comboBox(input, dropdown);
  
  let savedValue = '';
  
  // Открытие при фокусе - очищаем ввод для удобного поиска
  input.addEventListener('focus', () => {
    savedValue = input.value;
    if (input.value) {
      input.value = '';
      input.classList.remove('has-value');
    }
    renderEventDropdown('');
    dropdown.classList.add('open');
  });
  
  input.addEventListener('click', () => dropdown.classList.add('open'));

  // Фильтрация при вводе
  input.addEventListener('input', () => {
    renderEventDropdown(input.value);
    dropdown.classList.add('open');
  });
  
  // При потере фокуса - восстанавливаем если ничего не выбрано
  input.addEventListener('blur', () => {
    dropdown.classList.remove('open');
    setTimeout(() => {
      if (!input.value && savedValue && currentEventId) {
        const evt = events.find(e => e.id === currentEventId);
        if (evt) {
          input.value = evt.name;
          input.classList.add('has-value');
        }
      }
    }, 200);
  });
  
  // Закрытие при клике вне
  document.addEventListener('click', (e) => {
    if (!e.target.closest('.searchable-select')) {
      dropdown.classList.remove('open');
      // Восстанавливаем значение если пусто
      if (!input.value && currentEventId) {
        const evt = events.find(e => e.id === currentEventId);
        if (evt) {
          input.value = evt.name;
          input.classList.add('has-value');
        }
      }
    }
  });
  
  // Навигация клавишами
  input.addEventListener('keydown', (e) => {
    const opts = qsa('.searchable-option', dropdown);
    const highlighted = qs('.searchable-option.highlighted', dropdown);
    let idx = Array.from(opts).indexOf(highlighted);
    
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (idx < opts.length - 1) idx++;
      else idx = 0;
      opts.forEach((o, i) => o.classList.toggle('highlighted', i === idx));
      opts[idx]?.scrollIntoView({ block: 'nearest' });
      if (opts[idx]) input.setAttribute('aria-activedescendant', opts[idx].id);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (idx > 0) idx--;
      else idx = opts.length - 1;
      opts.forEach((o, i) => o.classList.toggle('highlighted', i === idx));
      opts[idx]?.scrollIntoView({ block: 'nearest' });
      if (opts[idx]) input.setAttribute('aria-activedescendant', opts[idx].id);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const toSelect = highlighted || opts[0];
      if (toSelect) selectEvent(+toSelect.dataset.id);
    } else if (e.key === 'Escape') {
      dropdown.classList.remove('open');
    }
  });
}

let editingEventId = null;
let loadedCode = '';       // the code the open form started with

function showCodeOrigin(shown) {
  qs('#eCodeOrigin').hidden = !shown;
  qs('#eCode').dataset.hint = shown ? 'eCodeOrigin eCodeHint' : 'eCodeHint';
}

function openEventModal(id = null) {
  editingEventId = id;
  codeVersion += 1;
  codeChosen = false;
  qs('#eTitle').textContent = t(id ? 'admin.editEvent' : 'admin.newEvent');
  setStatus(qs('#eStatus'), '');
  
  if (id) {
    const e = events.find(x => x.id === id);
    qs('#eName').value = e?.name || '';
    qs('#eDesc').value = e?.description || '';
    qs('#eActive').checked = e?.is_active ?? true;
    qs('#ePublic').checked = e?.ratings_public ?? false;
    loadedCode = e?.join_code || '';
    qs('#eCode').value = loadedCode;
    showCodeOrigin(e?.join_code_from_upgrade);
  } else {
    qs('#eName').value = '';
    qs('#eDesc').value = '';
    qs('#eActive').checked = true;
    qs('#ePublic').checked = false;
    qs('#eCode').value = '';
    showCodeOrigin(false);
    suggestCode();
  }
  openModal('eventModal');
}

async function saveEvent(event) {
  event?.preventDefault();
  if (!validateForm(qs('#eventForm'))) return;
  const status = qs('#eStatus');
  setStatus(status, t('common.saving'));
  try {
    const body = {
      name: qs('#eName').value.trim(),
      description: qs('#eDesc').value.trim(),
      is_active: qs('#eActive').checked,
      ratings_public: qs('#ePublic').checked,
      join_code: qs('#eCode').value
    };

    // No suggestion arrived and nobody cleared the field: let the server make the code.
    if (!editingEventId && !body.join_code && !codeChosen) delete body.join_code;
    // Unchanged here: it may have changed since this page was loaded.
    if (editingEventId && body.join_code === loadedCode) delete body.join_code;
    const saved = editingEventId
      ? await adminReq(`/api/admin/events/${editingEventId}`, { method: 'PATCH', body })
      : await adminReq('/api/admin/events', { method: 'POST', body });
    closeModal('eventModal');
    if (saved?.join_code_created) toast(t('admin.codeCreated'), 'success', 12000);   // long enough to read
    else toast(t('common.saved'), 'success');
    await loadEvents();
  } catch (e) {
    showError(status, e, { join_code_invalid: qs('#eCode') });
  }
}

let codeVersion = 0;      // changes with every opened form and every edit of the field
let codeChosen = false;   // the administrator typed, erased or removed the code

async function suggestCode() {
  const version = codeVersion;
  try {
    const res = await adminReq('/api/admin/events/new-join-code');
    if (version !== codeVersion) return;
    qs('#eCode').value = res.join_code;
    showCodeOrigin(false);
  } catch (e) {
    if (version === codeVersion) setStatus(qs('#eStatus'), e.message, true);
  }
}

function codeEdited() {
  codeVersion += 1;
  codeChosen = true;
  showCodeOrigin(false);
}

function removeCode() {
  codeEdited();
  qs('#eCode').value = '';
}

async function deleteEvent(id) {
  if (!confirm(t('admin.confirmDeleteEvent'))) return;
  try {
    await adminReq(`/api/admin/events/${id}`, { method: 'DELETE' });
    toast(t('common.deleted'), 'success');
    if (currentEventId === id) currentEventId = null;
    await loadEvents();
  } catch (e) {
    toast(e.message, 'error');
  }
}

// ==================== КРИТЕРИИ ====================
async function loadCriteria() {
  if (!requireEvent()) {
    qs('#critBody').innerHTML = emptyRow(6, t('results.pickEvent'));
    return;
  }
  
  const status = qs('#critStatus');
  status.textContent = '...';
  try {
    criteria = await adminReq(`/api/admin/criteria?event_id=${currentEventId}`);
    renderCriteriaTable();
    status.textContent = t('admin.total', { count: criteria.length });
  } catch (e) {
    status.textContent = e.message;
  }
}

function renderCriteriaTable() {
  const body = qs('#critBody');
  body.innerHTML = criteria.map(c => `
    <tr>
      <td>${c.id}</td>
      <td>${escapeHtml(c.name)}</td>
      <td>${Math.floor(c.max_score)}</td>
      <td class="muted">${escapeHtml((c.description || '').slice(0, 40))}</td>
      <td>${badge(c.active)}</td>
      <td>
        ${iconButton('edit', 'common.edit', `data-edit="${c.id}"`)}
        ${iconButton('trash', 'common.delete', `data-del="${c.id}"`, 'danger')}
      </td>
    </tr>
  `).join('') || emptyRow(6, t('admin.noCriteria'));
  
  qsa('button[data-edit]', body).forEach(btn => btn.addEventListener('click', () => openCritModal(+btn.dataset.edit)));
  qsa('button[data-del]', body).forEach(btn => btn.addEventListener('click', () => deleteCrit(+btn.dataset.del)));
}

let editingCritId = null;

function openCritModal(id = null) {
  if (!requireEvent()) return;
  editingCritId = id;
  qs('#cTitle').textContent = t(id ? 'admin.editCriterion' : 'admin.newCriterion');
  setStatus(qs('#cStatus'), '');
  
  if (id) {
    const c = criteria.find(x => x.id === id);
    qs('#cName').value = c?.name || '';
    qs('#cMax').value = c ? Math.floor(c.max_score) : 10;
    qs('#cDesc').value = c?.description || '';
    qs('#cActive').checked = c?.active ?? true;
  } else {
    qs('#cName').value = '';
    qs('#cMax').value = 10;
    qs('#cDesc').value = '';
    qs('#cActive').checked = true;
  }
  openModal('critModal');
}

async function saveCrit(event) {
  event?.preventDefault();
  if (!validateForm(qs('#critForm'))) return;
  const status = qs('#cStatus');
  setStatus(status, t('common.saving'));
  try {
    const body = {
      event_id: currentEventId,
      name: qs('#cName').value.trim(),
      max_score: +qs('#cMax').value,
      description: qs('#cDesc').value.trim(),
      active: qs('#cActive').checked
    };

    if (editingCritId) {
      await adminReq(`/api/admin/criteria/${editingCritId}`, { method: 'PATCH', body });
    } else {
      await adminReq('/api/admin/criteria', { method: 'POST', body });
    }
    invalidateCriteriaCache(currentEventId);
    closeModal('critModal');
    toast(t('common.saved'), 'success');
    await loadCriteria();
  } catch (e) {
    showError(status, e, { criterion_exists: qs('#cName') });
  }
}

async function deleteCrit(id) {
  if (!confirm(t('admin.confirmDeleteCriterion'))) return;
  try {
    await adminReq(`/api/admin/criteria/${id}`, { method: 'DELETE' });
    invalidateCriteriaCache(currentEventId);
    toast(t('common.deleted'), 'success');
    await loadCriteria();
  } catch (e) {
    toast(e.message, 'error');
  }
}

// ==================== ПОЛЬЗОВАТЕЛИ ====================
async function loadUsers() {
  const status = qs('#usersStatus');
  status.textContent = '...';
  try {
    const q = qs('#userQ').value.trim();
    const group = qs('#userGroup').value.replace(/\s+/g, '');
    const params = new URLSearchParams({ limit: ALL_ROWS });
    if (q) params.set('q', q);
    if (group) params.set('group', group);
    
    const res = await adminReq(`/api/admin/users?${params.toString()}`);
    users = res.items || [];
    renderUsersTable();
    status.textContent = t('admin.total', { count: res.total });
  } catch (e) {
    status.textContent = e.message;
  }
}

function renderUsersTable() {
  const body = qs('#usersBody');
  body.innerHTML = users.map(u => `
    <tr>
      <td>${u.id}</td>
      <td>${escapeHtml(u.full_name)}</td>
      <td>${escapeHtml(u.group)}</td>
      <td>@${escapeHtml(u.nickname)}</td>
      <td>${badge(u.is_active)}</td>
      <td>
        ${iconButton('edit', 'common.edit', `data-edit="${u.id}"`)}
        ${iconButton('key', 'admin.resetPassword', `data-reset="${u.id}"`)}
        ${iconButton('trash', 'common.delete', `data-del="${u.id}"`, 'danger')}
      </td>
    </tr>
  `).join('') || emptyRow(6, t('admin.noUsers'));
  
  qsa('button[data-edit]', body).forEach(btn => btn.addEventListener('click', () => openUserModal(+btn.dataset.edit)));
  qsa('button[data-reset]', body).forEach(btn => btn.addEventListener('click', () => resetPassword(+btn.dataset.reset)));
  qsa('button[data-del]', body).forEach(btn => btn.addEventListener('click', () => deleteUser(+btn.dataset.del)));
}

let editingUserId = null;

function openUserModal(id = null) {
  editingUserId = id;
  
  if (id) {
    const u = users.find(x => x.id === id);
    qs('#uTitle').textContent = t('admin.editUser');
    qs('#uFull').value = u?.full_name || '';
    qs('#uGrp').value = u?.group || '';
    qs('#uNick').value = u?.nickname || '';
    qs('#uActive').checked = u?.is_active ?? true;
    qs('#uPassGroup').style.display = 'none';
    qs('#uResetPass').style.display = '';
  } else {
    qs('#uTitle').textContent = t('admin.newUser');
    qs('#uFull').value = '';
    qs('#uGrp').value = '';
    qs('#uNick').value = '';
    qs('#uPass').value = '';
    qs('#uActive').checked = true;
    qs('#uPassGroup').style.display = '';
    qs('#uResetPass').style.display = 'none';
  }
  setStatus(qs('#uStatus'), '');
  openModal('userModal');
}

async function saveUser(event) {
  event?.preventDefault();
  if (!validateForm(qs('#userForm'))) return;
  const status = qs('#uStatus');
  setStatus(status, t('common.saving'));
  try {
    const body = {
      full_name: qs('#uFull').value.trim(),
      group: qs('#uGrp').value.replace(/\s+/g, ''),
      nickname: qs('#uNick').value.trim(),
      is_active: qs('#uActive').checked
    };

    if (editingUserId) {
      await adminReq(`/api/admin/users/${editingUserId}`, { method: 'PATCH', body });
    } else {
      body.password = qs('#uPass').value;
      await adminReq('/api/admin/users', { method: 'POST', body });
    }
    closeModal('userModal');
    toast(t('common.saved'), 'success');
    await loadUsers();
  } catch (e) {
    showError(status, e, { nickname_taken: qs('#uNick') });
  }
}

async function resetPassword(id) {
  const np = prompt(t('admin.newPasswordPrompt'));
  if (!np || np.length < 6) {
    if (np) toast(t('form.minLength', { count: 6 }), 'error');
    return;
  }
  try {
    await adminReq(`/api/admin/users/${id}/reset-password`, { method: 'POST', body: { new_password: np } });
    toast(t('admin.passwordReset'), 'success');
  } catch (e) {
    toast(e.message, 'error');
  }
}

async function deleteUser(id) {
  if (!confirm(t('admin.confirmDeleteUser'))) return;
  try {
    await adminReq(`/api/admin/users/${id}`, { method: 'DELETE' });
    toast(t('common.deleted'), 'success');
    await loadUsers();
  } catch (e) {
    toast(e.message, 'error');
  }
}

// ==================== ОЦЕНКИ ====================

// One person in the report: an account, or a name typed for someone without one, in any spelling.
function targetKey(e) {
  return e.target_user_id || `name:${e.target_name_normalized ?? e.target_name ?? ''}`;
}

// Case and repeated spaces do not matter, as in normalize_full_name on the server.
function normalizeName(text) {
  return (text || '').trim().replace(/\s+/g, ' ').toLowerCase();
}

// Получение критериев с кэшированием
async function getCachedCriteria(eventId) {
  if (!criteriaCache[eventId]) {
    criteriaCache[eventId] = await adminReq(`/api/admin/criteria?event_id=${eventId}`);
  }
  return criteriaCache[eventId];
}

// Очистка кэша критериев при изменении
function invalidateCriteriaCache(eventId) {
  if (eventId) {
    delete criteriaCache[eventId];
  } else {
    criteriaCache = {};
  }
}

async function loadEvals() {
  if (!requireEvent()) {
    qs('#evalsHead').innerHTML = '';
    qs('#evalsBody').innerHTML = emptyRow(1, t('results.pickEvent'));
    return;
  }
  
  const status = qs('#evalsStatus');
  status.textContent = '...';
  
  try {
    const q = normalizeName(qs('#evalQ').value);
    const groupFilter = qs('#evalGroup').value.trim().toLowerCase();
    const params = new URLSearchParams({ event_id: currentEventId, limit: ALL_ROWS });
    
    // Загружаем параллельно
    const [evals, eventCriteria] = await Promise.all([
      adminReq(`/api/admin/evaluations?${params.toString()}`),
      getCachedCriteria(currentEventId)
    ]);
    
    // Фильтрация по поиску и группе
    let filtered = evals;
    if (q) {
      filtered = filtered.filter(e => {
        const targetName = e.target_full_name || e.target_name || '';
        const raterName = e.rater_full_name || '';
        return normalizeName(targetName).includes(q) || normalizeName(raterName).includes(q);
      });
    }
    if (groupFilter) {
      filtered = filtered.filter(e => {
        const group = (e.target_group || '').toLowerCase();
        return group.includes(groupFilter);
      });
    }
    
    if (evalsViewMode === 'report') {
      renderEvalsReport(filtered, eventCriteria, status, groupFilter);
    } else {
      renderEvalsDetail(filtered, eventCriteria, status);
    }
  } catch (e) {
    status.textContent = e.message;
    qs('#evalsBody').innerHTML = emptyRow(1, e.message);
  }
}

// Детальный режим - каждая оценка отдельно
function renderEvalsDetail(filtered, eventCriteria, status) {
  qs('#evalsHead').innerHTML = `
    <tr>
      <th>${escapeHtml(t('common.participant'))}</th>
      <th>${escapeHtml(t('common.rater'))}</th>
      ${eventCriteria.map(c => `<th>${escapeHtml(c.name)}</th>`).join('')}
      <th>${escapeHtml(t('common.comment'))}</th>
      <th>${escapeHtml(t('common.date'))}</th>
      <th></th>
    </tr>
  `;
  
  qs('#evalsBody').innerHTML = filtered.map(e => {
    const scoreMap = {};
    (e.scores || []).forEach(s => { scoreMap[s.criterion_id] = s.score; });
    
    const targetName = e.target_full_name || e.target_name || '—';
    const raterName = e.rater_full_name || '—';
    
    // Убираем "Оценка от ..." из комментария
    let comment = (e.comment || '').slice(0, 30);
    if (comment.startsWith('Оценка от ') || comment.startsWith('(seed)')) {
      comment = '';
    }
    
    return `
      <tr>
        <td>${escapeHtml(targetName)}</td>
        <td>${escapeHtml(raterName)}</td>
        ${eventCriteria.map(c => {
          const v = scoreMap[c.id];
          return `<td>${v !== undefined ? Math.round(v) : '—'}</td>`;
        }).join('')}
        <td class="muted">${escapeHtml(comment)}</td>
        <td class="muted">${fmtDate(e.created_at)}</td>
        <td>${iconButton('trash', 'common.delete', `data-deleval="${e.id}"`, 'danger')}</td>
      </tr>
    `;
  }).join('') || emptyRow(eventCriteria.length + 5, t('eval.noRatings'));
  
  qsa('button[data-deleval]', qs('#evalsBody')).forEach(btn => {
    btn.addEventListener('click', () => deleteEval(+btn.dataset.deleval));
  });
  
  status.textContent = t('admin.total', { count: filtered.length });
}

// Режим отчёта - агрегированные данные по участникам
function renderEvalsReport(evals, eventCriteria, status, groupFilter = '') {
  // Группируем оценки по оцениваемому (target)
  const byTarget = {};
  
  evals.forEach(e => {
    const targetId = targetKey(e);
    const targetName = e.target_full_name || e.target_name || t('admin.external');
    const targetGroup = e.target_group || '—';
    
    if (!byTarget[targetId]) {
      byTarget[targetId] = {
        name: targetName,
        group: targetGroup,
        scores: {}, // criterion_id -> [scores]
        raters: new Set(),
        evalIds: []
      };
    }
    
    byTarget[targetId].raters.add(e.rater_user_id || e.id);
    byTarget[targetId].evalIds.push(e.id);
    
    (e.scores || []).forEach(s => {
      if (!byTarget[targetId].scores[s.criterion_id]) {
        byTarget[targetId].scores[s.criterion_id] = [];
      }
      byTarget[targetId].scores[s.criterion_id].push(s.score);
    });
  });
  
  // Вычисляем средние
  const report = Object.entries(byTarget).map(([id, data]) => {
    const avgScores = {};
    let totalSum = 0;
    let maxPossible = 0;
    
    eventCriteria.forEach(c => {
      const scores = data.scores[c.id] || [];
      if (scores.length > 0) {
        const avg = scores.reduce((a, b) => a + b, 0) / scores.length;
        avgScores[c.id] = avg;
        if (!c.active) return; // shown, but not counted: the students' results leave it out too
        totalSum += avg;
        maxPossible += c.max_score;
      }
    });
    
    // Общая средняя оценка (в процентах от максимума); null, если нет баллов по активным критериям
    const overallPercent = maxPossible > 0 ? (totalSum / maxPossible) * 100 : null;
    
    return {
      id,
      name: data.name,
      group: data.group,
      avgScores,
      ratersCount: data.raters.size,
      overallPercent,
      evalIds: data.evalIds
    };
  });
  
  // Сортируем по средней оценке (убывание)
  report.sort((a, b) => (b.overallPercent ?? -1) - (a.overallPercent ?? -1));
  
  // Определяем цвет по проценту
  function getScoreClass(percent) {
    if (percent >= 90) return 'score-90';
    if (percent >= 85) return 'score-85';
    if (percent >= 75) return 'score-75';
    if (percent >= 70) return 'score-70';
    if (percent >= 65) return 'score-65';
    if (percent >= 60) return 'score-60';
    return 'score-bad';
  }
  
  qs('#evalsHead').innerHTML = `
    <tr>
      <th>#</th>
      <th>${escapeHtml(t('common.participant'))}</th>
      <th>${escapeHtml(t('common.group'))}</th>
      ${eventCriteria.map(c => `<th title="${escapeHtml(c.name)} (≤ ${c.max_score})">${escapeHtml(c.name.slice(0, 15))}</th>`).join('')}
      <th>${escapeHtml(t('admin.averagePercent'))}</th>
      <th>${escapeHtml(t('results.raters'))}</th>
      <th></th>
    </tr>
  `;
  
  qs('#evalsBody').innerHTML = report.map((r, idx) => {
    const percentCell = r.overallPercent === null
      ? '<td class="muted">—</td>'
      : `<td class="${getScoreClass(r.overallPercent)}"><strong>${formatNumber(r.overallPercent, 1)}%</strong></td>`;
    
    return `
      <tr>
        <td class="muted">${idx + 1}</td>
        <td><strong>${escapeHtml(r.name)}</strong></td>
        <td class="muted">${escapeHtml(r.group)}</td>
        ${eventCriteria.map(c => {
          const v = r.avgScores[c.id];
          if (v === undefined) return '<td class="muted">—</td>';
          const cellPercent = (v / c.max_score) * 100;
          const cellClass = getScoreClass(cellPercent);
          return `<td class="${cellClass}">${formatNumber(v, 1)}</td>`;
        }).join('')}
        ${percentCell}
        <td class="muted">${r.ratersCount}</td>
        <td>${iconButton('search', 'results.details', `data-details="${escapeHtml(r.id)}"`)}</td>
      </tr>
    `;
  }).join('') || emptyRow(eventCriteria.length + 6, t('results.none'));
  
  // Кнопка подробнее - переключаем в детальный режим с фильтром по имени
  qsa('button[data-details]', qs('#evalsBody')).forEach(btn => {
    btn.addEventListener('click', () => {
      const targetId = btn.dataset.details;
      const targetData = report.find(r => r.id === targetId);
      if (targetData) {
        // Устанавливаем фильтр по имени и переключаем в детальный режим
        qs('#evalQ').value = targetData.name;
        evalsViewMode = 'detail';
        qsa('.view-btn[data-view]').forEach(b => {
          b.classList.toggle('active', b.dataset.view === 'detail');
          b.setAttribute('aria-pressed', String(b.dataset.view === 'detail'));
        });
        loadEvals();
      }
    });
  });
  
  status.textContent = `${t('events.participants', { count: report.length })}, ${t('eval.ratings', { count: evals.length })}`;
}

async function deleteEval(id) {
  if (!confirm(t('admin.confirmDeleteRating'))) return;
  try {
    await adminReq(`/api/admin/evaluations/${id}`, { method: 'DELETE' });
    toast(t('common.deleted'), 'success');
    await loadEvals();
  } catch (e) {
    toast(e.message, 'error');
  }
}

async function purgeAllEvals() {
  if (!requireEvent()) return;
  if (!confirm(t('admin.confirmPurge'))) return;
  
  try {
    await adminReq(`/api/admin/evaluations?event_id=${currentEventId}`, { method: 'DELETE' });
    toast(t('admin.purged'), 'success');
    await loadEvals();
  } catch (e) {
    toast(e.message, 'error');
  }
}

async function exportExcel() {
  if (!requireEvent()) return;
  try {
    const params = new URLSearchParams({ event_id: currentEventId, limit: ALL_ROWS });
    
    // Параллельная загрузка
    const [evals, eventCriteria] = await Promise.all([
      adminReq(`/api/admin/evaluations?${params.toString()}`),
      getCachedCriteria(currentEventId)
    ]);
    
    if (!evals.length) {
      toast(t('admin.nothingToExport'), 'error');
      return;
    }
    
    let csvContent;
    const BOM = '\uFEFF';
    
    if (evalsViewMode === 'report') {
      // Экспорт в режиме отчёта (агрегированные данные)
      const byTarget = {};
      evals.forEach(e => {
        const targetId = targetKey(e);
        const targetName = e.target_full_name || e.target_name || t('admin.external');
        const targetGroup = e.target_group || '—';
        
        if (!byTarget[targetId]) {
          byTarget[targetId] = { name: targetName, group: targetGroup, scores: {}, raters: new Set() };
        }
        byTarget[targetId].raters.add(e.rater_user_id || e.id);
        (e.scores || []).forEach(s => {
          if (!byTarget[targetId].scores[s.criterion_id]) byTarget[targetId].scores[s.criterion_id] = [];
          byTarget[targetId].scores[s.criterion_id].push(s.score);
        });
      });
      
      const headers = ['#', t('common.participant'), t('common.group'), ...eventCriteria.map(c => c.name), t('admin.averagePercent'), t('results.raters')];
      const rows = Object.values(byTarget).map((data, idx) => {
        const avgScores = {};
        let totalSum = 0, maxPossible = 0;
        eventCriteria.forEach(c => {
          const scores = data.scores[c.id] || [];
          if (scores.length) {
            const avg = scores.reduce((a, b) => a + b, 0) / scores.length;
            avgScores[c.id] = avg;
            if (!c.active) return;
            totalSum += avg;
            maxPossible += c.max_score;
          }
        });
        const overallPercent = maxPossible > 0 ? (totalSum / maxPossible) * 100 : null;
        
        return [
          idx + 1, data.name, data.group,
          ...eventCriteria.map(c => avgScores[c.id] !== undefined ? avgScores[c.id].toFixed(1) : ''),
          overallPercent === null ? '' : overallPercent.toFixed(1) + '%', data.raters.size
        ];
      });
      
      csvContent = BOM + [headers.map(csvCell).join(';'), ...rows.map(r => r.map(csvCell).join(';'))].join('\n');
    } else {
      // Экспорт детально
      const headers = [t('common.participant'), t('common.group'), t('common.rater'), ...eventCriteria.map(c => c.name), t('common.comment'), t('common.date')];
      const rows = evals.map(e => {
        const scoreMap = {};
        (e.scores || []).forEach(s => { scoreMap[s.criterion_id] = s.score; });
        
        return [
          e.target_full_name || e.target_name || '—',
          e.target_group || '—',
          e.rater_full_name || '—',
          ...eventCriteria.map(c => scoreMap[c.id] !== undefined ? Math.round(scoreMap[c.id]) : ''),
          e.comment || '',
          parseUtc(e.created_at).toLocaleString(locale())
        ];
      });
      
      csvContent = BOM + [headers.map(csvCell).join(';'), ...rows.map(r => r.map(csvCell).join(';'))].join('\n');
    }
    
    const filename = evalsViewMode === 'report' 
      ? `report_event_${currentEventId}.xls`
      : `ratings_event_${currentEventId}.xls`;
    
    const blob = new Blob([csvContent], { type: 'application/vnd.ms-excel;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(a.href);
    toast(t('admin.exported'), 'success');
  } catch (e) {
    toast(e.message, 'error');
  }
}

// ==================== БИНДИНГИ ====================
function bindUi() {
  // Tabs
  qsa('button[data-tab]').forEach(btn => {
    btn.addEventListener('click', async () => {
      showTab(btn.dataset.tab);
      if (btn.dataset.tab === 'events') await loadEvents();
      if (btn.dataset.tab === 'criteria') await loadCriteria();
      if (btn.dataset.tab === 'users') await loadUsers();
      if (btn.dataset.tab === 'evals') await loadEvals();
    });
  });

  // Инициализация searchable dropdown для событий
  initSearchableEventSelect();

  // Logout
  qs('#logout').addEventListener('click', () => {
    clearBasic();
    location.reload();
  });

  // События - поиск и сортировка
  qs('#eventQ')?.addEventListener('input', debounce(() => {
    eventsSearch = qs('#eventQ').value.trim();
    renderEventsTable();
  }));
  qs('#eventSort')?.addEventListener('change', () => {
    eventsSort = qs('#eventSort').value;
    renderEventsTable();
  });
  qs('#addEvent').addEventListener('click', () => openEventModal());
  qs('#eventForm').addEventListener('submit', saveEvent);
  qs('#eCodeNew').addEventListener('click', suggestCode);
  qs('#eCodeRemove').addEventListener('click', removeCode);
  qs('#eCode').addEventListener('input', codeEdited);
  qs('#eClose').addEventListener('click', () => closeModal('eventModal'));
  qs('#eCancel').addEventListener('click', () => closeModal('eventModal'));

  // Критерии
  qs('#addCrit').addEventListener('click', () => openCritModal());
  qs('#critForm').addEventListener('submit', saveCrit);
  qs('#cClose').addEventListener('click', () => closeModal('critModal'));
  qs('#cCancel').addEventListener('click', () => closeModal('critModal'));

  // Пользователи
  qs('#userQ').addEventListener('input', debounce(loadUsers));
  qs('#userGroup').addEventListener('input', debounce(loadUsers));
  qs('#reloadUsers').addEventListener('click', loadUsers);
  qs('#addUser').addEventListener('click', () => openUserModal());
  qs('#userForm').addEventListener('submit', saveUser);
  qs('#uClose').addEventListener('click', () => closeModal('userModal'));
  qs('#uCancel').addEventListener('click', () => closeModal('userModal'));
  qs('#uResetPass').addEventListener('click', () => {
    if (editingUserId) resetPassword(editingUserId);
  });

  // Оценки
  qs('#evalQ').addEventListener('input', debounce(loadEvals));
  qs('#evalGroup')?.addEventListener('input', debounce(loadEvals));
  qs('#reloadEvals').addEventListener('click', loadEvals);
  qs('#exportExcel').addEventListener('click', exportExcel);
  qs('#purgeEvals').addEventListener('click', purgeAllEvals);
  
  // Переключение режимов отображения оценок
  qsa('.view-btn[data-view]').forEach(btn => {
    btn.addEventListener('click', () => {
      qsa('.view-btn[data-view]').forEach(b => {
        b.classList.toggle('active', b === btn);
        b.setAttribute('aria-pressed', String(b === btn));
      });
      evalsViewMode = btn.dataset.view;
      loadEvals();
    });
  });
}

// ==================== LANGUAGE ====================
// Redraws what the script wrote; typed values, the tab and open dialogs stay.
async function redraw() {
  if (qs('#adminApp').style.display === 'none') return;
  const title = (id, editing, edit, add) => {
    if (qs(`#${id}`).closest('.modal').classList.contains('open')) qs(`#${id}`).textContent = t(editing ? edit : add);
  };
  title('eTitle', editingEventId, 'admin.editEvent', 'admin.newEvent');
  title('cTitle', editingCritId, 'admin.editCriterion', 'admin.newCriterion');
  title('uTitle', editingUserId, 'admin.editUser', 'admin.newUser');
  renderEventsTable();
  updateGlobalEventSelect();
  const tab = qs('.tabbtn.active[data-tab]')?.dataset.tab;
  if (tab === 'criteria') await loadCriteria();
  if (tab === 'users') await loadUsers();
  if (tab === 'evals') await loadEvals();
}

// ==================== AUTH ====================
function bindAuth() {
  qs('#authForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!validateForm(qs('#authForm'))) return;
    const status = qs('#authStatus');
    setStatus(status, t('auth.signingIn'));
    
    const login = qs('#aLogin').value.trim();
    const pass = qs('#aPass').value;
    
    try {
      setBasic(b64(login, pass));
      // Проверяем авторизацию
      await adminReq('/api/admin/users');
      
      qs('#authPanel').style.display = 'none';
      qs('#adminApp').style.display = '';
      status.textContent = '';
      toast(t('auth.signedIn'), 'success');
      
      await loadEvents();
      showTab('events');
    } catch (err) {
      clearBasic();
      showError(status, err);
    }
  });
}

function tryRestoreSession() {
  const b = getBasic();
  if (!b) return false;
  
  // Пробуем восстановить сессию
  adminReq('/api/admin/users')
    .then(() => {
      qs('#authPanel').style.display = 'none';
      qs('#adminApp').style.display = '';
      loadEvents();
      showTab('events');
    })
    .catch(() => {
      clearBasic();
    });
  
  return !!b;
}

// ==================== BOOTSTRAP ====================
bindAuth();
bindUi();
document.addEventListener('langchange', redraw);
tryRestoreSession();

