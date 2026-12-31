import { api, clearToken, fmtDate, openModal, closeModal, qs, qsa, escapeHtml, icon, comboBox, initCommon, initPasswordToggles, toast, setToken, validateForm, setFieldError, setStatus, showError } from '/js/common.js';
import { initI18n, t, formatNumber } from '/js/i18n.js';

await initI18n();
initCommon();
initPasswordToggles();

function debounce(fn, ms = 250) {
  let timer;
  return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), ms); };
}

let me = null;
let events = [];
let currentEvent = null;  // the joined event being rated
let criteria = [];        // of the current event; empty until they are loaded
let currentTarget = null;
let currentTargetName = null;
let dialogEvent = null;   // event and criteria the open rating dialog was built for
let dialogCriteria = [];
let dialogEvals = null;   // ratings shown in the open rating dialog, once loaded
let shownDetail = null;   // row behind the open details dialog
let confirmTexts = null;
let joiningEvent = null;  // event behind the open join dialog

// An answer is used only while no newer request of its kind has been sent.
const lastRequest = {};
function newRequest(kind) {
  const number = lastRequest[kind] = (lastRequest[kind] || 0) + 1;
  return () => number === lastRequest[kind];
}

// ==================== HELPERS ====================

function normalizeGroupValue(el) {
  if (!el) return '';
  const v = (el.value || '').replace(/\s+/g, '');
  if (v !== el.value) el.value = v;
  return v;
}

function showTab(key) {
  qsa('.tabbtn[data-tab]').forEach(b => {
    const active = b.dataset.tab === key;
    b.classList.toggle('active', active);
    if (active) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  });
  ['events', 'eval', 'results', 'profile'].forEach(k => {
    const sec = qs(`#tab-${k}`);
    if (sec) sec.style.display = k === key ? '' : 'none';
  });
}

function emptyRow(columns, text) {
  return `<tr class="empty"><td colspan="${columns}" class="muted">${escapeHtml(text)}</td></tr>`;
}

// Notes written by the demo data are not shown as comments.
function visibleComment(comment, limit) {
  const text = comment || '';
  return text.startsWith('Оценка от ') || text.startsWith('(seed)') ? '' : text.slice(0, limit);
}

// ==================== LOADING ====================

function showMe() {
  qs('#meLine').textContent = `${me.full_name} · ${me.group} · @${me.nickname}`;
  qs('#pFull').textContent = me.full_name;
  qs('#pGroup').textContent = me.group;
  qs('#pNick').textContent = me.nickname;
  qs('#pCreated').textContent = fmtDate(me.created_at);
  qs('#editFull').value = me.full_name;
  qs('#editGroup').value = me.group;
  qs('#editNick').value = me.nickname;
}

async function loadMe() {
  me = await api('/api/me');
  showMe();
}

async function loadEvents() {
  const status = qs('#eventsStatus');
  const grid = qs('#eventsGrid');
  const isLatest = newRequest('events');
  setStatus(status, t('common.loading'));
  if (!events.length) grid.innerHTML = '<div class="skeleton skeleton-card"></div>'.repeat(3);
  try {
    const list = await api('/api/events?active_only=false');
    if (!isLatest()) return;
    events = list;
    renderEventsGrid();
    updateCurrentEvent();
    setStatus(status, t('events.count', { count: events.length }));
  } catch (e) {
    if (!isLatest()) return;
    setStatus(status, '');
    grid.innerHTML = `<div class="empty-state error-state"><p>${escapeHtml(e.message)}</p>
      <button type="button" class="btn" id="retryEvents">${escapeHtml(t('common.retry'))}</button></div>`;
    qs('#retryEvents')?.addEventListener('click', loadEvents);
  }
}

function leaveText(id) {
  const event = events.find(e => e.id === id);
  return t(event?.needs_code ? 'events.leaveTextCode' : 'events.leaveText', { name: event?.name });
}

function renderEventsGrid() {
  const grid = qs('#eventsGrid');
  const query = (qs('#eventsSearch')?.value || '').trim().toLowerCase();
  const filtered = events.filter(e =>
    !query || e.name.toLowerCase().includes(query) || (e.description || '').toLowerCase().includes(query));
  const joinedFirst = (a, b) => Number(b.is_joined) - Number(a.is_joined);
  const active = filtered.filter(e => e.is_active).sort(joinedFirst);
  const inactive = filtered.filter(e => !e.is_active).sort(joinedFirst);

  setStatus(qs('#eventsStatus'), t('events.count', { count: filtered.length }));
  if (!filtered.length) {
    grid.innerHTML = `<p class="empty-state">${escapeHtml(t(events.length ? 'events.noMatch' : 'events.none'))}</p>`;
    return;
  }

  const action = (e) => {
    if (!e.is_active) return '';
    return e.is_joined
      ? `<button type="button" class="btn" data-leave="${e.id}">${escapeHtml(t('events.leave'))}</button>`
      : `<button type="button" class="btn primary" data-join="${e.id}">${escapeHtml(t('events.join'))}</button>`;
  };
  const renderCard = (e) => `
    <article class="event-card ${e.is_joined ? 'joined' : ''} ${e.is_active ? '' : 'inactive'}">
      <div class="event-card-header">
        <h3>${escapeHtml(e.name)}</h3>
        ${e.is_active ? '' : `<span class="badge muted">${escapeHtml(t('events.inactive'))}</span>`}
        ${e.is_joined ? `<span class="badge success">${escapeHtml(t('events.joined'))}</span>` : ''}
      </div>
      <p class="muted">${escapeHtml(e.description || t('events.noDescription'))}</p>
      <div class="event-card-footer">
        <span class="muted">${icon('users')} ${escapeHtml(t('events.participants', { count: e.participants_count }))}</span>
        ${action(e)}
      </div>
    </article>
  `;
  const section = (list, titleKey) => list.length
    ? `<h3 class="events-section-title">${escapeHtml(t(titleKey))}</h3><div class="events-section">${list.map(renderCard).join('')}</div>`
    : '';

  grid.innerHTML = section(active, 'events.active') + section(inactive, 'events.archive');

  qsa('button[data-join]', grid).forEach(btn => btn.addEventListener('click', () => {
    const event = events.find(e => e.id === +btn.dataset.join);
    if (event?.needs_code) openJoinModal(event);
    else confirmAction(
      () => [t('events.joinTitle'), t('events.joinText', { name: event?.name })], () => joinEvent(+btn.dataset.join));
  }));
  qsa('button[data-leave]', grid).forEach(btn => btn.addEventListener('click', () => confirmAction(
    () => [t('events.leaveTitle'), leaveText(+btn.dataset.leave)], () => leaveEvent(+btn.dataset.leave))));
}

function setCurrentEvent(event) {
  if (event?.id !== currentEvent?.id) {
    criteria = [];
    qs('#studentsBody').innerHTML = '';
  }
  currentEvent = event;
}

function updateCurrentEvent() {
  const joined = events.filter(e => e.is_active && e.is_joined);
  const evalNotActive = qs('#evalNotActive');
  const evalContent = qs('#evalContent');
  const evalSelect = qs('#evalEvent');

  if (joined.length > 0) {
    evalNotActive.style.display = 'none';
    evalContent.style.display = '';
    evalSelect.innerHTML = joined.map(e => `<option value="${e.id}">${escapeHtml(e.name)}</option>`).join('');
    setCurrentEvent(joined.find(e => e.id === currentEvent?.id) || joined[0]);
    evalSelect.value = currentEvent.id;
  } else {
    evalNotActive.style.display = '';
    evalContent.style.display = 'none';
    setCurrentEvent(null);
  }
  updateResultsEventSelect();
}

// Results are offered for the active events the user has joined.
function getResultsEvents() {
  return events.filter(e => e.is_joined && e.is_active);
}

function updateResultsEventSelect() {
  const input = qs('#resultsEventSearch');
  const hidden = qs('#resultsEvent');
  const available = getResultsEvents();

  renderResultsEventDropdown('');

  const wanted = +hidden.value || currentEvent?.id;
  const chosen = available.find(e => e.id === wanted) || (available.length === 1 ? available[0] : null);
  hidden.value = chosen ? chosen.id : '';
  input.value = chosen ? chosen.name : '';
  input.classList.toggle('has-value', Boolean(chosen));
}

function renderResultsEventDropdown(filter) {
  const dropdown = qs('#resultsEventDropdown');
  const currentVal = +qs('#resultsEvent').value || null;
  const available = getResultsEvents();
  const filtered = available.filter(e => !filter || e.name.toLowerCase().includes(filter.toLowerCase()));

  if (!filtered.length) {
    const key = available.length ? 'common.nothingFound' : 'results.noEvents';
    dropdown.innerHTML = `<div class="searchable-no-results">${escapeHtml(t(key))}</div>`;
    return;
  }

  dropdown.innerHTML = filtered.map(e => `
    <button type="button" role="option" aria-selected="${e.id === currentVal}" class="searchable-option${e.id === currentVal ? ' selected' : ''}" data-id="${e.id}">${escapeHtml(e.name)}</button>
  `).join('');

  qsa('.searchable-option', dropdown).forEach(opt => {
    opt.addEventListener('click', () => selectResultsEvent(+opt.dataset.id));
  });
}

function selectResultsEvent(eventId) {
  const evt = getResultsEvents().find(e => e.id === eventId);
  if (!evt) return;
  const input = qs('#resultsEventSearch');
  input.focus(); // before closing: focusing the box opens the list
  qs('#resultsEvent').value = eventId;
  input.value = evt.name;
  input.classList.add('has-value');
  qs('#resultsEventDropdown').classList.remove('open');
  loadResults();
}

function initResultsEventSelect() {
  const input = qs('#resultsEventSearch');
  const dropdown = qs('#resultsEventDropdown');
  const box = input.parentElement;
  comboBox(input, dropdown);

  const restore = () => {
    dropdown.classList.remove('open');
    const evt = getResultsEvents().find(e => e.id === +qs('#resultsEvent').value);
    input.value = evt ? evt.name : '';
  };
  const open = () => {
    renderResultsEventDropdown('');
    dropdown.classList.add('open');
  };

  input.addEventListener('focus', () => { input.value = ''; open(); });
  input.addEventListener('click', () => open());
  input.addEventListener('input', () => {
    renderResultsEventDropdown(input.value);
    dropdown.classList.add('open');
  });
  // Stays open while the keyboard moves through the options.
  box.addEventListener('focusout', (e) => { if (!box.contains(e.relatedTarget)) restore(); });
  box.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { restore(); return; }
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    e.preventDefault();
    const options = qsa('.searchable-option', dropdown);
    const next = options.indexOf(document.activeElement) + (e.key === 'ArrowDown' ? 1 : -1);
    (options[next] || input).focus();
  });
}

// After joining or leaving: another event may be the current one, on any tab.
async function reloadEventData() {
  await loadEvents();
  await loadCriteria();
  await loadStudents();
  if (qs('#tab-results').style.display !== 'none') await loadResults();
}

async function afterJoining() {
  toast(t('events.joinedToast'), 'success');
  await reloadEventData();
}

async function joinEvent(eventId) {
  try {
    await api(`/api/events/${eventId}/join`, { method: 'POST' });
    await afterJoining();
  } catch (e) {
    if (e.code !== 'join_code_required') {
      toast(e.message, 'error');
      return;
    }
    // A code was set after the list was loaded.
    await loadEvents();
    const event = events.find(x => x.id === eventId);
    if (event?.needs_code) openJoinModal(event);
    else toast(e.message, 'error');
  }
}

function showJoinText() {
  qs('#joinText').textContent = t('events.joinCodeText', { name: joiningEvent.name });
}

function openJoinModal(event) {
  joiningEvent = event;
  showJoinText();
  qs('#joinCode').value = '';
  setStatus(qs('#joinStatus'), '');
  openModal('joinModal');
  qs('#joinCode').focus();
}

async function submitJoinCode(submit) {
  submit.preventDefault();
  if (!validateForm(qs('#joinForm'))) return;
  const status = qs('#joinStatus');
  const event = joiningEvent;
  setStatus(status, '');
  try {
    await api(`/api/events/${event.id}/join`, { method: 'POST', body: { code: qs('#joinCode').value } });
    if (joiningEvent === event) closeModal('joinModal');
    await afterJoining();
  } catch (e) {
    if (joiningEvent !== event) toast(e.message, 'error');
    else showError(status, e, { join_code_wrong: qs('#joinCode'), join_code_required: qs('#joinCode') });
  }
}

async function leaveEvent(eventId) {
  try {
    await api(`/api/events/${eventId}/leave`, { method: 'POST' });
    toast(t('events.leftToast'), 'success');
    await reloadEventData();
  } catch (e) {
    toast(e.message, 'error');
  }
}

async function loadCriteria() {
  if (!currentEvent) return;
  const eventId = currentEvent.id;
  const list = await api(`/api/events/${eventId}/criteria`);
  if (eventId === currentEvent?.id) criteria = list;
}

// The administrator removed this student while the page was open.
async function movedToAnotherEvent(lost) {
  await loadEvents();
  if (!currentEvent || currentEvent.id === lost) return false;
  try {
    await loadCriteria();
  } catch {
    return false;
  }
  await loadStudents();
  return true;
}

async function loadStudents() {
  if (!currentEvent) return;

  const eventId = currentEvent.id;
  const status = qs('#evalStatus');
  const isLatest = newRequest('students');
  setStatus(status, t('common.loading'));
  try {
    const q = qs('#studentQ').value.trim().toLowerCase();
    const group = normalizeGroupValue(qs('#studentGroup')).toLowerCase();
    const participants = await api(`/api/events/${eventId}/participants`);
    if (!isLatest() || eventId !== currentEvent?.id) return;

    // You cannot rate yourself, so you are not listed.
    const filtered = participants.filter(p => p.user_id !== me?.id
      && (!q || p.full_name.toLowerCase().includes(q) || p.nickname.toLowerCase().includes(q))
      && (!group || p.group.replace(/\s+/g, '').toLowerCase().includes(group)));

    const body = qs('#studentsBody');
    body.innerHTML = filtered.map(p => `
      <tr>
        <td>${escapeHtml(p.full_name)} <span class="muted">@${escapeHtml(p.nickname)}</span></td>
        <td>${escapeHtml(p.group)}</td>
        <td><button type="button" class="btn primary" data-open="${p.user_id}">${escapeHtml(t('eval.rate'))}</button></td>
      </tr>
    `).join('') || emptyRow(3, t(q || group ? 'common.nothingFound' : 'eval.nobody'));

    qsa('button[data-open]', body).forEach(btn => {
      btn.addEventListener('click', () => openStudentModal(+btn.dataset.open));
    });

    setStatus(status, t('events.participants', { count: filtered.length }));
  } catch (e) {
    if (!isLatest() || eventId !== currentEvent?.id) return;
    qs('#studentsBody').innerHTML = '';
    if (e.code === 'join_first' && await movedToAnotherEvent(eventId)) toast(e.message, 'error');
    else if (isLatest()) setStatus(status, e.message, true);
  }
}

// ==================== RATING DIALOG ====================

// Small scales are one tap on a row of numbers; larger ones are typed.
function scoreControl(c) {
  const max = Math.floor(c.max_score);
  if (max <= 10) {
    const options = Array.from({ length: max + 1 }, (_, n) =>
      `<label class="scale-option"><input type="radio" name="score-${c.id}" value="${n}" data-cid="${c.id}" data-max="${max}" /><span>${n}</span></label>`
    ).join('');
    const none = `<label class="scale-option"><input type="radio" name="score-${c.id}" value="" data-cid="${c.id}" data-max="${max}" checked aria-label="${escapeHtml(t('eval.skip'))}" /><span aria-hidden="true">—</span></label>`;
    return `<div class="scale">${none}${options}</div>`;
  }
  return `<div class="score-input-wrap">
      <input type="number" inputmode="numeric" step="1" min="0" max="${max}" data-cid="${c.id}" data-max="${max}" aria-label="${escapeHtml(c.name)}" />
      <span class="muted">/ ${max}</span>
    </div>`;
}

function buildScoreInputs() {
  return `<div class="score-inputs">${dialogCriteria.map(c => `
    <fieldset class="score-row">
      <legend>${escapeHtml(c.name)}</legend>
      ${c.description ? `<p class="muted">${escapeHtml(c.description)}</p>` : ''}
      ${scoreControl(c)}
    </fieldset>`).join('')}</div>`;
}

let dialogRequest = 0;

async function openStudentModal(targetId, targetName = null) {
  const request = ++dialogRequest;
  dialogEvent = currentEvent;
  dialogCriteria = criteria;
  dialogEvals = null;
  currentTarget = targetId;
  currentTargetName = targetName;
  qs('#mTitle').textContent = targetName || '';
  qs('#mSub').textContent = t('eval.hint');
  qs('#mHead').innerHTML = '';
  qs('#mBody').innerHTML = '';
  qs('#mForm').innerHTML = '';
  qs('#mComment').value = '';
  setStatus(qs('#mStatus'), t('common.loading'));
  setStatus(qs('#mAddStatus'), '');
  openModal('studentModal');

  try {
    if (!dialogCriteria.length) {
      const list = await api(`/api/events/${dialogEvent.id}/criteria`);
      if (request !== dialogRequest) return;
      dialogCriteria = list;
    }
    if (targetId) {
      const participants = await api(`/api/events/${dialogEvent.id}/participants`);
      if (request !== dialogRequest) return;
      qs('#mTitle').textContent = participants.find(p => p.user_id === targetId)?.full_name || `#${targetId}`;
    }
    const evals = await api(targetId
      ? `/api/students/${targetId}/evaluations?event_id=${dialogEvent.id}`
      : `/api/events/${dialogEvent.id}/evaluations?${new URLSearchParams({ target_name: targetName })}`);
    if (request !== dialogRequest) return;

    qs('#mForm').innerHTML = buildScoreInputs();
    const mine = evals.find(e => e.rater_id === me?.id);
    if (mine?.scores) {
      const map = Object.fromEntries(mine.scores.map(s => [String(s.criterion_id), Math.round(s.score)]));
      qsa('#mForm input[data-cid]').forEach(input => {
        const score = map[input.dataset.cid];
        if (input.type === 'radio') input.checked = String(score ?? '') === input.value;
        else input.value = score !== undefined ? String(score) : '';
      });
      qs('#mComment').value = mine.comment || '';
    }
    qs('#mSubmit').textContent = t(mine ? 'eval.update' : 'eval.submit');

    dialogEvals = evals;
    renderRatings(evals);
  } catch (e) {
    if (request === dialogRequest) setStatus(qs('#mStatus'), e.message, true);
  }
}

function renderRatings(evals) {
  if (!evals.length) {
    qs('#mHead').innerHTML = '';
    qs('#mBody').innerHTML = '';
    setStatus(qs('#mStatus'), t('eval.noRatings'));
    return;
  }
  qs('#mHead').innerHTML = `
    <tr>
      <th>${escapeHtml(t('common.rater'))}</th>
      ${dialogCriteria.map(c => `<th>${escapeHtml(c.name)}</th>`).join('')}
      <th>${escapeHtml(t('common.total'))}</th>
    </tr>
  `;
  qs('#mBody').innerHTML = evals.map(e => {
    const byCid = Object.fromEntries((e.scores || []).map(s => [String(s.criterion_id), Math.round(s.score)]));
    const values = dialogCriteria.map(c => byCid[String(c.id)]);
    const comment = visibleComment(e.comment, 40);
    return `
      <tr>
        <td>${escapeHtml(e.rater_full_name)}<br>
          <span class="muted">${escapeHtml(fmtDate(e.created_at))}${comment ? ` · ${escapeHtml(comment)}` : ''}</span></td>
        ${values.map(v => `<td>${v ?? '—'}</td>`).join('')}
        <td><b>${values.reduce((sum, v) => sum + (v ?? 0), 0)}</b></td>
      </tr>
    `;
  }).join('');
  setStatus(qs('#mStatus'), t('eval.ratings', { count: evals.length }));
}

function collectScores() {
  // Null removes a score, so it is sent only where the form opened with one and now says "Not rated".
  const mine = dialogEvals?.find(e => e.rater_id === me?.id);
  const saved = new Set((mine?.scores || []).map(s => s.criterion_id));
  const scores = [];
  qsa('#mForm input[data-cid]').forEach(input => {
    if (input.type === 'radio' && !input.checked) return;
    const value = input.value.trim();
    const criterionId = +input.dataset.cid;
    if (input.validity?.badInput) throw new Error(t('error.score_not_integer')); // its value reads as empty
    if (!value) {
      if (saved.has(criterionId)) scores.push({ criterion_id: criterionId, score: null });
      return;
    }
    const n = Number(value);
    const max = +input.dataset.max;
    if (!Number.isInteger(n)) throw new Error(t('error.score_not_integer'));
    if (n < 0 || n > max) throw new Error(t('error.score_range', { max }));
    scores.push({ criterion_id: criterionId, score: n });
  });
  if (scores.every(s => s.score === null)) throw new Error(t('error.no_scores'));
  return scores;
}

async function submitEvaluation(event) {
  event?.preventDefault();
  const status = qs('#mAddStatus');
  const request = dialogRequest;
  setStatus(status, t('common.saving'));
  try {
    const scores = collectScores();
    const comment = qs('#mComment').value;

    if (currentTarget) {
      await api(`/api/students/${currentTarget}/evaluate`, { method: 'POST', body: { event_id: dialogEvent.id, comment, scores } });
    } else {
      await api(`/api/events/${dialogEvent.id}/evaluate`, { method: 'POST', body: { target_name: currentTargetName, comment, scores } });
    }

    toast(t('eval.saved'), 'success');
    if (request === dialogRequest) closeModal('studentModal');
  } catch (e) {
    if (request === dialogRequest && qs('#studentModal').classList.contains('open')) setStatus(status, e.message, true);
    else toast(e.message, 'error'); // that form is gone
  }
}

// ==================== RESULTS ====================

async function loadResults() {
  const status = qs('#resultsStatus');
  const eventId = qs('#resultsEvent').value;
  const isLatest = newRequest('results');
  if (!eventId) {
    qs('#resultsHead').innerHTML = '';
    qs('#resultsBody').innerHTML = emptyRow(1, t(getResultsEvents().length ? 'results.pickEvent' : 'results.noEvents'));
    setStatus(status, '');
    return;
  }
  setStatus(status, t('common.loading'));

  try {
    const q = qs('#resultsQ').value.trim();
    const group = normalizeGroupValue(qs('#resultsGroup'));
    const params = new URLSearchParams({ event_id: eventId, sort: qs('#resultsSort').value, order: qs('#resultsOrder').value });
    if (q) params.set('q', q);
    if (group) params.set('group', group);

    const rows = await api(`/api/results?${params.toString()}`);
    if (!isLatest()) return;
    const criteriaKeys = rows.length ? Object.keys(rows[0].criteria) : [];
    const score = (v) => v === null ? '—' : formatNumber(v, 1);

    qs('#resultsHead').innerHTML = rows.length ? `
      <tr>
        <th>${escapeHtml(t('common.participant'))}</th>
        <th>${escapeHtml(t('common.group'))}</th>
        ${criteriaKeys.map(k => `<th>${escapeHtml(k)}</th>`).join('')}
        <th>${escapeHtml(t('results.averageTotal'))}</th>
        <th>${escapeHtml(t('results.raters'))}</th>
        <th></th>
      </tr>
    ` : '';

    qs('#resultsBody').innerHTML = rows.map((r, index) => `
      <tr>
        <td>${escapeHtml(r.display_name || r.student_full_name)} <span class="muted">${r.nickname ? `@${escapeHtml(r.nickname)}` : escapeHtml(t('results.external'))}</span></td>
        <td>${escapeHtml(r.group || '—')}</td>
        ${criteriaKeys.map(k => `<td>${score(r.criteria[k])}</td>`).join('')}
        <td><b>${score(r.overall_mean)}</b></td>
        <td>${r.raters_count}</td>
        <td><button type="button" class="btn" data-detail="${index}">${icon('list')}<span>${escapeHtml(t('results.open'))}</span></button></td>
      </tr>
    `).join('') || emptyRow(1, t(q || group ? 'common.nothingFound' : 'results.none'));

    qsa('button[data-detail]', qs('#resultsBody')).forEach(btn => {
      btn.addEventListener('click', () => openDetailModal(rows[+btn.dataset.detail], eventId));
    });

    setStatus(status, t('results.rows', { count: rows.length }));
  } catch (e) {
    if (isLatest()) setStatus(status, e.message, true);
  }
}

function detailParams(row, eventId) {
  return new URLSearchParams({ key: row.key, event_id: eventId });
}

async function openDetailModal(row, eventId) {
  const shown = shownDetail = { row, eventId };
  qs('#dSub').textContent = row.display_name || row.student_full_name;
  qs('#dHead').innerHTML = '';
  qs('#dBody').innerHTML = emptyRow(1, t('common.loading'));
  openModal('detailModal');

  try {
    const details = await api(`/api/results/detail?${detailParams(row, eventId).toString()}`);
    if (shown !== shownDetail) return;

    if (!details.length) {
      qs('#dBody').innerHTML = emptyRow(1, t('eval.noRatings'));
      return;
    }

    const names = Array.from(new Set(details.flatMap(d => Object.keys(d.scores))));
    qs('#dHead').innerHTML = `
      <tr>
        <th>${escapeHtml(t('common.rater'))}</th>
        ${names.map(k => `<th>${escapeHtml(k)}</th>`).join('')}
        <th>${escapeHtml(t('common.total'))}</th>
        <th>${escapeHtml(t('common.comment'))}</th>
        <th>${escapeHtml(t('common.date'))}</th>
      </tr>
    `;
    qs('#dBody').innerHTML = details.map(d => `
      <tr>
        <td>${escapeHtml(d.rater_full_name)}</td>
        ${names.map(k => `<td>${d.scores[k] ?? '—'}</td>`).join('')}
        <td><b>${Math.round(d.total_score)}</b></td>
        <td class="muted">${escapeHtml(visibleComment(d.comment, 200))}</td>
        <td class="muted">${escapeHtml(fmtDate(d.created_at))}</td>
      </tr>
    `).join('');
  } catch (e) {
    if (shown === shownDetail) qs('#dBody').innerHTML = emptyRow(1, e.message);
  }
}

// ==================== PROFILE ====================

async function updateProfile(event) {
  event.preventDefault();
  if (!validateForm(qs('#profileForm'))) return;
  const status = qs('#profileStatus');
  setStatus(status, t('common.saving'));
  try {
    const full_name = qs('#editFull').value.trim();
    const group = normalizeGroupValue(qs('#editGroup'));
    const nickname = qs('#editNick').value.trim();

    const body = {};
    if (full_name !== me.full_name) body.full_name = full_name;
    if (group !== me.group) body.group = group;
    if (nickname !== me.nickname) body.nickname = nickname;

    if (!Object.keys(body).length) {
      setStatus(status, t('profile.unchanged'));
      return;
    }

    const res = await api('/api/me', { method: 'PATCH', body });
    if (res.user) {
      me = res.user;
      showMe();
    }
    setStatus(status, t('profile.saved'));
  } catch (e) {
    showError(status, e, { nickname_taken: qs('#editNick') });
  }
}

async function changePassword(event) {
  event.preventDefault();
  if (!validateForm(qs('#passForm'))) return;
  const status = qs('#passStatus');
  setStatus(status, t('common.saving'));
  try {
    const old_password = qs('#oldPass').value;
    const new_password = qs('#newPass').value;
    const res = await api('/api/me/password', { method: 'POST', body: { old_password, new_password } });
    setToken(res.access_token);
    setStatus(status, t('profile.passwordChanged'));
    qs('#oldPass').value = '';
    qs('#newPass').value = '';
  } catch (e) {
    showError(status, e, { wrong_old_password: qs('#oldPass') });
  }
}

// ==================== CONFIRMATION ====================

let confirmCallback = null;

function showConfirmTexts() {
  const [title, text] = confirmTexts();
  qs('#confirmTitle').textContent = title;
  qs('#confirmText').textContent = text;
}

function confirmAction(texts, callback) {
  confirmTexts = texts;
  showConfirmTexts();
  confirmCallback = callback;
  openModal('confirmModal');
}

// ==================== LANGUAGE ====================

// Redraws what the scripts wrote; typed values, scores, the tab and open dialogs stay.
async function redraw() {
  const open = (id) => qs(`#${id}`).classList.contains('open');
  qs('#pCreated').textContent = fmtDate(me.created_at);
  if (events.length) {
    renderEventsGrid();
    updateCurrentEvent();
  } else {
    await loadEvents();
  }
  if (currentEvent) await loadStudents();
  if (qs('#tab-results').style.display !== 'none') await loadResults();
  if (open('studentModal')) {
    qs('#mSub').textContent = t('eval.hint');
    if (dialogEvals) {
      const typed = Object.fromEntries(qsa('#mForm input[data-cid]')
        .filter(input => input.type !== 'radio' || input.checked)
        .map(input => [input.dataset.cid, input.value]));
      qs('#mForm').innerHTML = buildScoreInputs();
      qsa('#mForm input[data-cid]').forEach(input => {
        const value = typed[input.dataset.cid];
        if (input.type === 'radio') input.checked = value === input.value;
        else input.value = value ?? '';
      });
      qs('#mSubmit').textContent = t(dialogEvals.some(e => e.rater_id === me?.id) ? 'eval.update' : 'eval.submit');
      setStatus(qs('#mAddStatus'), '');
      renderRatings(dialogEvals);
    }
  }
  if (open('detailModal') && shownDetail) await openDetailModal(shownDetail.row, shownDetail.eventId);
  if (open('confirmModal') && confirmTexts) showConfirmTexts();
  if (open('joinModal') && joiningEvent) showJoinText();
}

// ==================== BINDINGS ====================

function bindUi() {
  qsa('button[data-tab]').forEach(btn => {
    btn.addEventListener('click', async () => {
      showTab(btn.dataset.tab);
      if (btn.dataset.tab === 'results') await loadResults();
      if (btn.dataset.tab === 'eval') await Promise.all([loadCriteria(), loadStudents()]);
    });
  });

  qs('#logout').addEventListener('click', () => {
    clearToken();
    location.href = '/login.html';
  });

  qs('#evalEvent').addEventListener('change', async () => {
    const eventId = +qs('#evalEvent').value;
    setCurrentEvent(events.find(e => e.id === eventId) || null);
    await Promise.all([loadCriteria(), loadStudents()]);
  });

  qs('#eventsSearch').addEventListener('input', debounce(renderEventsGrid));
  qs('#reloadStudents').addEventListener('click', loadStudents);
  qs('#studentQ').addEventListener('input', debounce(loadStudents));
  qs('#studentGroup').addEventListener('input', debounce(loadStudents));

  qs('#externalForm').addEventListener('submit', (e) => {
    e.preventDefault();
    if (!validateForm(qs('#externalForm'))) return;
    const input = qs('#externalName');
    setFieldError(input, '');
    openStudentModal(null, input.value.trim());
  });

  initResultsEventSelect();
  qs('#resultsQ').addEventListener('input', debounce(loadResults));
  qs('#resultsGroup').addEventListener('input', debounce(loadResults));
  qs('#resultsSort').addEventListener('change', loadResults);
  qs('#resultsOrder').addEventListener('change', loadResults);

  qs('#profileForm').addEventListener('submit', updateProfile);
  qs('#passForm').addEventListener('submit', changePassword);
  qs('#evalForm').addEventListener('submit', submitEvaluation);
  qs('#joinForm').addEventListener('submit', submitJoinCode);
  qs('#joinCancel').addEventListener('click', () => closeModal('joinModal'));

  qs('#confirmCancel').addEventListener('click', () => closeModal('confirmModal'));
  qs('#confirmOk').addEventListener('click', async () => {
    closeModal('confirmModal');
    const callback = confirmCallback;
    confirmCallback = null; // before waiting: another question may be asked meanwhile
    await callback?.();
  });
}

// ==================== BOOTSTRAP ====================

async function bootstrap() {
  try {
    await loadMe();
  } catch {
    location.href = '/login.html';
    return;
  }
  bindUi();
  document.addEventListener('langchange', redraw);
  await loadEvents();
  await loadCriteria();
  showTab('events');
}

bootstrap();
