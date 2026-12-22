"""Checks for the browser scripts, run in Node with a stubbed DOM."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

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


def test_client_export_neutralises_spreadsheet_formulas(tmp_path):
    csv_text = run_js(tmp_path, "admin.js", """
        currentEventId = 1;
        adminReq = async (path) => path.includes('criteria')
          ? [{ id: 1, name: '=cmd', max_score: 10 }]
          : [{ id: 1, target_name: '=1+1', rater_full_name: '@SUM(A1)', comment: '-2+3',
               created_at: '2030-01-01T00:00:00', scores: [{ criterion_id: 1, score: 5 }] }];
        await exportExcel();
        return blobs[0];
    """)
    for dangerous in ('"=1+1"', '"@SUM(A1)"', '"-2+3"', ";=cmd"):
        assert dangerous not in csv_text
    assert "\"'=1+1\"" in csv_text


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
    assert "Join an event on the Events tab" in html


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
