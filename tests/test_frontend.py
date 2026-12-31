"""Checks for the browser scripts, run in Node with a stubbed DOM."""
from __future__ import annotations

import base64
import io
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from openpyxl import load_workbook

NODE = shutil.which("node")
HARNESS = Path(__file__).parent / "js" / "harness.mjs"
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")


def run_js(tmp_path: Path, script: str, snippet: str):
    # A fixed non-UTC zone: on UTC runners local and UTC parsing would look the same.
    snippet_file = tmp_path / "snippet.js"
    snippet_file.write_text(snippet, encoding="utf-8")
    proc = subprocess.run([NODE, str(HARNESS), script, str(snippet_file)],
                          capture_output=True, text=True, encoding="utf-8", timeout=60,
                          env=dict(os.environ, TZ="Asia/Tokyo"))
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_report_view_escapes_external_participant_names(tmp_path):
    html = run_js(tmp_path, "admin.js", """
        const evaluation = { id: 1, target_user_id: null, target_name: 'x" onmouseover="alert(1)', scores: [] };
        renderEvalsReport([evaluation], [], qs('#evalsStatus'));
        return qs('#evalsBody').innerHTML;
    """)
    assert 'onmouseover="alert(1)' not in html
    assert "&quot; onmouseover=" in html


def test_the_excel_button_saves_the_workbook_of_the_server(tmp_path):
    seen = run_js(tmp_path, "admin.js", """
        currentEventId = 7;
        const workbook = { size: 1 };
        const seen = { paths: [], names: [], same: [], messages: [] };
        const type = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
        fetch = async (path) => { seen.paths.push(path); return { ok: true, headers: { get: () => type }, blob: async () => workbook }; };
        URL.createObjectURL = (file) => { seen.same.push(file === workbook); return 'blob:test'; };
        document.body.appendChild = (link) => seen.names.push(link.download);
        toast = (text) => seen.messages.push(text);
        await exportExcel();
        evalsViewMode = 'report';
        await exportExcel();
        const refusal = { code: 'nothing_to_export', detail: 'x' };
        fetch = async () => ({ ok: false, status: 404, headers: { get: () => 'application/json' }, json: async () => refusal });
        await exportExcel();
        return seen;
    """)
    assert seen["paths"] == [f"/api/admin/evaluations/export/table?event_id=7&view={view}&lang=en" for view in ("detail", "report")]
    assert seen["names"] == ["ratings_event_7.xlsx", "report_event_7.xlsx"]
    assert seen["same"] == [True, True]
    assert seen["messages"] == ["Export finished", "Export finished", "There is nothing to export"]


def test_admin_lists_are_not_cut_at_the_default_page_size(tmp_path):
    paths = run_js(tmp_path, "admin.js", """
        currentEventId = 1;
        const seen = [];
        adminReq = async (path) => { seen.push(path); return path.includes('users') ? { items: [], total: 0 } : []; };
        await loadEvals();
        await exportExcel();
        await loadUsers();
        return seen;
    """)
    listed = [p for p in paths if "/evaluations?" in p or "/users?" in p]
    assert listed and all("limit=100000" in p for p in listed), listed


def test_password_reset_is_sent_in_the_body(tmp_path):
    calls = run_js(tmp_path, "admin.js", """
        const calls = [];
        prompt = () => 'new-password-1';
        adminReq = async (path, opts) => { calls.push({ path, body: opts.body }); return {}; };
        await resetPassword(5);
        return calls;
    """)
    assert calls == [{"path": "/api/admin/users/5/reset-password", "body": {"new_password": "new-password-1"}}]


def test_timestamps_without_a_zone_are_read_as_utc(tmp_path):
    same = run_js(tmp_path, "common.js", """
        return fmtDate('2030-01-01T12:00:00') === new Date('2030-01-01T12:00:00Z').toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' });
    """)
    offset = run_js(tmp_path, "common.js", "return new Date(2030, 0, 1).getTimezoneOffset();")
    assert offset == -540, "the test zone was not applied"
    assert same


def test_you_are_not_offered_to_rate_yourself(tmp_path):
    html = run_js(tmp_path, "app.js", """
        me = { id: 1 };
        currentEvent = { id: 1 };
        api = async () => [
          { user_id: 1, full_name: 'Myself Example', nickname: 'me', group: 'G' },
          { user_id: 2, full_name: 'Other Example', nickname: 'other', group: 'G' },
        ];
        await loadStudents();
        return qs('#studentsBody').innerHTML;
    """)
    assert "Other Example" in html and "Myself Example" not in html


def test_a_failed_code_suggestion_never_creates_an_open_event(tmp_path):
    bodies = run_js(tmp_path, "admin.js", """
        const bodies = [];
        adminReq = async (path, opts) => {
          if (opts?.body) bodies.push(opts.body);
          throw new Error('offline');
        };
        openModal = () => {};
        openEventModal();
        qs('#eName').value = 'New event';
        await saveEvent();
        removeCode();
        await saveEvent();
        return bodies;
    """)
    assert ["join_code" in body for body in bodies] == [False, True]
    assert bodies[1]["join_code"] == ""


def test_a_late_code_suggestion_does_not_change_another_event(tmp_path):
    value = run_js(tmp_path, "admin.js", """
        let answer;
        adminReq = () => new Promise(resolve => { answer = resolve; });
        openModal = () => {};
        openEventModal();
        const late = answer;
        events = [{ id: 7, name: 'Old', join_code: 'KEEP99' }];
        openEventModal(7);
        late({ join_code: 'LATE22' });
        await Promise.resolve();
        await Promise.resolve();
        return qs('#eCode').value;
    """)
    assert value == "KEEP99"


def test_results_tell_a_student_without_events_to_join_one(tmp_path):
    html = run_js(tmp_path, "app.js", """
        me = { id: 1 };
        events = [{ id: 1, name: 'Not mine', is_active: true, is_joined: false }];
        await loadResults();
        return qs('#resultsBody').innerHTML;
    """)
    assert "Join one on the Events tab" in html


def test_losing_access_clears_the_list_and_refreshes_the_events(tmp_path):
    seen = run_js(tmp_path, "app.js", """
        me = { id: 1 };
        currentEvent = { id: 1 };
        events = [{ id: 1, name: 'Mine', is_active: true, is_joined: true }];
        qs('#studentsBody').innerHTML = '<tr><td>Other Example</td></tr>';
        api = async (path) => {
          if (path.includes('/participants')) throw Object.assign(new Error('Join the event first'), { code: 'join_first' });
          return [{ id: 1, name: 'Mine', is_active: true, is_joined: false, participants_count: 1 }];
        };
        await loadStudents();
        return { list: qs('#studentsBody').innerHTML, hint: qs('#evalNotActive').style.display,
                 content: qs('#evalContent').style.display, status: qs('#evalStatus').textContent };
    """)
    assert "Other Example" not in seen["list"]
    assert (seen["hint"], seen["content"]) == ("", "none")
    assert seen["status"] == "Join the event first"


def test_the_event_list_shows_codes_and_explains_the_ones_from_an_upgrade(tmp_path):
    html = run_js(tmp_path, "admin.js", """
        const base = { description: '', is_active: true, participants_count: 1, created_at: '2030-01-01T00:00:00' };
        events = [
          { ...base, id: 1, name: 'Older', join_code: 'AUTO22', join_code_from_upgrade: true },
          { ...base, id: 2, name: 'Newer', join_code: 'MINE22', join_code_from_upgrade: false },
          { ...base, id: 3, name: 'Open', join_code: null, join_code_from_upgrade: false },
        ];
        renderEventsTable();
        return qs('#eventsBody').innerHTML.split('</tr>').map(row => row.replace(/<[^>]*>/g, ' '));
    """)
    rows = {name: next(row for row in html if name in row) for name in ("Older", "Newer", "Open")}
    assert "AUTO22" in rows["Older"] and "added by the update" in rows["Older"]
    assert "MINE22" in rows["Newer"] and "added by the update" not in rows["Newer"]
    assert "Anyone may join" in rows["Open"]


def test_a_page_opened_before_the_code_appeared_asks_for_it(tmp_path):
    seen = run_js(tmp_path, "app.js", """
        const opened = [];
        openModal = (id) => opened.push(id);
        qs('#joinCode').focus = () => {};
        api = async (path) => {
          if (path.endsWith('/join')) throw Object.assign(new Error('Enter the join code'), { code: 'join_code_required' });
          return [{ id: 1, name: 'Older', is_active: true, is_joined: false, needs_code: true, participants_count: 1 }];
        };
        await joinEvent(1);
        return { opened, text: qs('#joinText').textContent };
    """)
    assert seen["opened"] == ["joinModal"]
    assert "Older" in seen["text"]


def test_leaving_an_event_with_a_code_warns_about_the_way_back(tmp_path):
    texts = run_js(tmp_path, "app.js", """
        events = [{ id: 1, name: 'Coded', needs_code: true }, { id: 2, name: 'Open', needs_code: false }];
        return [leaveText(1), leaveText(2)];
    """)
    assert "join code" in texts[0] and "Coded" in texts[0]
    assert "join code" not in texts[1] and "Open" in texts[1]


def test_saving_an_event_sends_the_code_only_when_it_was_changed_here(tmp_path):
    bodies = run_js(tmp_path, "admin.js", """
        const bodies = [];
        adminReq = async (path, opts) => { if (opts?.body) bodies.push(opts.body); return []; };
        openModal = closeModal = () => {};
        const older = { id: 7, name: 'Older', is_active: true, join_code: null };
        const save = async (change) => { events = [older]; openEventModal(7); change(); await saveEvent(); };
        await save(() => { qs('#eName').value = 'Renamed'; });
        await save(() => { qs('#eCode').value = 'MINE22'; codeEdited(); });
        older.join_code = 'MINE22';
        await save(removeCode);
        return bodies.map(body => body.join_code ?? 'left out');
    """)
    assert bodies == ["left out", "MINE22", ""]


def test_the_administrator_is_told_when_saving_created_a_code(tmp_path):
    texts = run_js(tmp_path, "admin.js", """
        const texts = [];
        toast = (text) => texts.push(text);
        openModal = closeModal = () => {};
        const save = async (answer) => {
          adminReq = async (path, opts) => opts?.body ? answer : [];
          events = [{ id: 7, name: 'Old', is_active: false, join_code: null }];
          openEventModal(7);
          await saveEvent();
        };
        await save({ ok: true, join_code_created: true });
        await save({ ok: true, join_code_created: false });
        return texts;
    """)
    assert "join code" in texts[0] and texts[1] == "Saved"


def test_opening_a_dialog_clears_finished_messages_that_would_cover_its_buttons(tmp_path):
    left = run_js(tmp_path, "common.js", """
        let shown = ['success', 'error'];
        toastContainer = {
          querySelectorAll: (selector) => shown.filter(type => selector.includes(type))
            .map(type => ({ remove() { shown = shown.filter(other => other !== type); } })),
        };
        const dialog = { classList: { contains: () => false, add() {} }, querySelector: () => null, querySelectorAll: () => [] };
        document.getElementById = () => dialog;
        openModal('eventModal');
        return shown;
    """)
    assert left == ["error"]


def test_the_report_average_leaves_out_switched_off_criteria(tmp_path):
    seen = run_js(tmp_path, "admin.js", """
        currentEventId = 1;
        evalsViewMode = 'report';
        const criteria = [{ id: 1, name: 'Quality', max_score: 10, active: true },
                          { id: 2, name: 'Old', max_score: 10, active: false }];
        const rating = (id, name, scores) => ({ id, target_user_id: id, target_full_name: name, target_group: 'G', rater_user_id: 9,
          scores: Object.entries(scores).map(([criterion_id, score]) => ({ criterion_id: +criterion_id, score })) });
        const ratings = [rating(1, 'First', { 1: 6, 2: 10 }), rating(2, 'Second', { 1: 8, 2: 1 }), rating(3, 'Third', { 2: 10 })];
        adminReq = async (path) => path.includes('criteria') ? criteria : ratings;
        await loadEvals();
        const rows = qs('#evalsBody').innerHTML.split('</tr>').slice(0, 3)
          .map(row => row.replace(/<[^>]*>/g, ' ').trim().split(/\\s+/));
        return rows;
    """)
    # number, name, group, both criteria, average, raters
    assert seen == [
        ["1", "Second", "G", "8.0", "1.0", "80.0%", "1"],
        ["2", "First", "G", "6.0", "10.0", "60.0%", "1"],
        ["3", "Third", "G", "—", "10.0", "—", "1"],
    ]


def test_the_report_groups_the_spellings_of_one_name(tmp_path):
    seen = run_js(tmp_path, "admin.js", """
        currentEventId = 1;
        evalsViewMode = 'report';
        const rating = (id, name, normalized, score) => ({ id, target_user_id: null, target_name: name,
          target_name_normalized: normalized, rater_user_id: id, rater_full_name: `Rater ${id}`,
          created_at: '2030-01-01T00:00:00', scores: [{ criterion_id: 1, score }] });
        const ratings = [rating(1, 'guest  speaker', 'guest speaker', 6), rating(2, 'Guest Speaker', 'guest speaker', 8),
                         rating(3, 'Another Guest', 'another guest', 5)];
        adminReq = async (path) => path.includes('criteria') ? [{ id: 1, name: 'Quality', max_score: 10, active: true }] : ratings;
        const rows = () => qs('#evalsBody').innerHTML.split('</tr>').slice(0, -1).map(row => row.replace(/<[^>]*>/g, ' ').replace(/\\s+/g, ' ').trim());
        await loadEvals();
        const report = rows();
        // "Details" of the row searches for its name in the list of single ratings.
        evalsViewMode = 'detail';
        qs('#evalQ').value = 'guest  speaker';
        await loadEvals();
        return { report, details: rows().length };
    """)
    assert seen["report"] == ["1 guest speaker — 7.0 70.0% 2", "2 Another Guest — 5.0 50.0% 1"]
    assert seen["details"] == 2


@pytest.mark.parametrize("lower, higher, order", [
    # Both sets add up to 67 of 90, but dividing by three leaves the second one a hair higher.
    (((6, 6, 6), (6, 6, 7), (10, 10, 10)), ((6, 6, 6), (6, 7, 7), (9, 10, 10)), ["Second", "Guest", "First", "Third"]),
    # Both add up to 9 of 90; here the hair is gone once the averages are percentages, as the page sorts them.
    (((1, 1, 1), (2, 1, 1), (1, 1, 0)), ((0, 0, 0), (0, 0, 0), (3, 3, 3)), ["First", "Second", "Third", "Guest"]),
])
def test_the_exported_report_keeps_the_order_of_the_page_on_equal_averages(tmp_path, api, lower, higher, order):
    event = api.event(criteria=("Idea", "Quality", "Teamwork"))
    raters = [api.register(name) for name in ("ann", "ben", "cat")]
    first, second, third = (api.register(name, name.title()) for name in ("first", "second", "third"))
    api.join(event, *raters, first, second, third)

    def rate(target, marks):
        for i, rater in enumerate(raters):
            for criterion, row in zip(event["criteria"], marks):
                one = {**event, "criteria": [criterion]}
                r = (api.evaluate_name if isinstance(target, str) else api.evaluate)(rater, target, one, row[i])
                assert r.status_code == 200, r.text

    rate(first, lower)
    rate(second, higher)
    rate("Guest", higher)
    rate(third, lower)

    page = run_js(tmp_path, "admin.js", f"""
        currentEventId = {event["id"]};
        evalsViewMode = 'report';
        const criteria = {json.dumps(api.admin("GET", "/api/admin/criteria", params={"event_id": event["id"]}).json())};
        const ratings = {json.dumps(api.evaluations(event_id=event["id"]))};
        adminReq = async (path) => path.includes('criteria') ? criteria : ratings;
        await loadEvals();
        return qs('#evalsBody').innerHTML.match(/<strong>[^<%]+<\\/strong>/g).map(cell => cell.replace(/<[^>]*>/g, ''));
    """)
    r = api.admin("GET", "/api/admin/evaluations/export/table", params={"event_id": event["id"], "view": "report"})
    rows = load_workbook(io.BytesIO(r.content)).active.iter_rows(min_row=2, values_only=True)
    assert [row[1] for row in rows] == page == order


def test_admin_credentials_in_any_alphabet_are_sent_as_utf8(tmp_path):
    sent = run_js(tmp_path, "admin.js", "return [b64('admin', '\u043f\u0430\u0440\u043e\u043b\u044c-1'), b64('admin', 'plain-1')];")
    assert [base64.b64decode(value).decode("utf-8") for value in sent] == ["admin:\u043f\u0430\u0440\u043e\u043b\u044c-1", "admin:plain-1"]


def test_deleting_a_user_warns_about_the_ratings(tmp_path):
    asked = run_js(tmp_path, "admin.js", """
        const asked = [];
        confirm = (text) => { asked.push(text); return false; };
        await deleteUser(5);
        return asked;
    """)
    assert len(asked) == 1 and "ratings" in asked[0]


def test_deleting_a_criterion_warns_about_the_scores(tmp_path):
    asked = run_js(tmp_path, "admin.js", """
        const asked = [];
        confirm = (text) => { asked.push(text); return false; };
        await deleteCrit(5);
        return asked;
    """)
    assert len(asked) == 1 and "scores" in asked[0]


# Opens the rating dialog on inputs built from its real HTML; "choose" picks or types a value.
RATING_FORM = """
    let inputs = [];
    Object.defineProperty(qs('#mForm'), 'innerHTML', { set(html) {
      inputs = [...html.matchAll(/<input ([^>]*)>/g)].map(([, text]) => {
        const attribute = (name) => text.match(new RegExp(`(?:^| )${name}="([^"]*)"`))?.[1];
        return { type: attribute('type'), value: attribute('value') ?? '', checked: / checked( |$)/.test(text),
                 dataset: { cid: attribute('data-cid'), max: attribute('data-max') }, validity: { badInput: false } };
      });
    } });
    qsa = (selector) => selector === '#mForm input[data-cid]' ? inputs : [];
    const choose = (cid, value) => inputs.filter(i => +i.dataset.cid === cid).forEach(i => {
      if (i.type === 'radio') i.checked = i.value === value; else i.value = value;
    });
    const openForm = async (list, scores) => {
      me = { id: 1 };
      currentEvent = { id: 1 };
      criteria = list.map(([id, max_score]) => ({ id, name: `C${id}`, max_score }));
      openModal = () => {};
      const mine = { rater_id: 1, rater_full_name: 'Me', comment: '', created_at: '2030-01-01T00:00:00',
        scores: Object.entries(scores).map(([criterion_id, score]) => ({ criterion_id: +criterion_id, score })) };
      api = async (path) => path.includes('participants') ? [{ user_id: 2, full_name: 'Other' }] : mine.scores.length ? [mine] : [];
      await openStudentModal(2);
    };
    const sent = () => {
      try { return Object.fromEntries(collectScores().map(s => [s.criterion_id, s.score])); } catch (e) { return e.message; }
    };
"""


def test_not_rated_is_sent_as_null_only_for_an_earlier_score(tmp_path):
    seen = run_js(tmp_path, "app.js", RATING_FORM + """
        const out = {};
        await openForm([[1, 10], [2, 10], [3, 50], [4, 50]], { 1: 8, 2: 7, 3: 40, 4: 30 });
        out.unchanged = sent();
        choose(1, '');
        choose(3, '');
        out.taken_back = sent();
        choose(2, '');
        choose(4, '');
        out.nothing_left = sent();
        // No earlier rating, for example one made by name before this person joined.
        await openForm([[1, 10], [2, 10], [3, 50]], {});
        choose(2, '9');
        out.first_rating = sent();
        return out;
    """)
    assert seen == {
        "unchanged": {"1": 8, "2": 7, "3": 40, "4": 30},
        "taken_back": {"1": None, "2": 7, "3": None, "4": 30},
        "nothing_left": "Enter at least one score",
        "first_rating": {"2": 9},
    }


def test_a_confirmation_is_not_lost_while_the_previous_action_is_running(tmp_path):
    done = run_js(tmp_path, "app.js", """
        let press;
        qs('#confirmOk').addEventListener = (type, handler) => { press = handler; };
        openModal = closeModal = initResultsEventSelect = () => {};
        bindUi();
        const done = [];
        let answer;
        confirmAction(() => ['Join', ''], () => new Promise(resolve => { answer = () => { done.push('join'); resolve(); }; }));
        const first = press();
        confirmAction(() => ['Leave', ''], async () => { done.push('leave'); });
        answer();
        await first;
        await press();
        await press(); // nothing is waiting any more
        return done;
    """)
    assert done == ["join", "leave"]


def test_a_score_above_a_lowered_maximum_is_not_sent_unless_it_is_changed(tmp_path):
    seen = run_js(tmp_path, "app.js", RATING_FORM + """
        const out = {};
        await openForm([[1, 5], [2, 10]], { 1: 8, 2: 7 });
        out.opened = sent();
        // Changing the language redraws the form and must not choose "Not rated" either.
        for (const id of ['studentModal', 'detailModal', 'confirmModal', 'joinModal']) {
          qs(`#${id}`).classList.contains = () => id === 'studentModal';
        }
        loadEvents = loadStudents = async () => {};
        qs('#tab-results').style.display = 'none';
        const old = inputs;
        await redraw();
        if (inputs === old) throw new Error('the form was not redrawn');
        out.redrawn = sent();
        choose(1, '');
        out.not_rated = sent();
        return out;
    """)
    assert seen == {"opened": {"2": 7}, "redrawn": {"2": 7}, "not_rated": {"1": None, "2": 7}}


def test_an_unreadable_number_is_an_error_and_not_an_emptied_field(tmp_path):
    message = run_js(tmp_path, "app.js", RATING_FORM + """
        await openForm([[1, 10], [2, 50]], { 1: 8, 2: 40 });
        const field = inputs.find(i => i.type === 'number');
        field.value = '';  // what a browser reports for "4-"
        field.validity.badInput = true;
        return sent();
    """)
    assert message == "A score must be a whole number"
