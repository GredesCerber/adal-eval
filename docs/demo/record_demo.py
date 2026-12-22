"""Record the README demo GIF (docs/demo/demo.gif) and docs/screenshots/*.png.

Dev-only tool, not a runtime or test dependency. In one virtual environment:

    pip install -r requirements.txt playwright
    playwright install chromium

and with ffmpeg on PATH, from the repository root:

    python docs/demo/record_demo.py

It creates a temporary database, fills it with scripts/init_db.py (fictional
people), starts its own server on a free port with generated secrets, records
and stops that server. The working database app.db is not used. The interface
is Russian only, so both READMEs use the same GIF.
"""
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

DEMO_DIR = Path(__file__).resolve().parent
ROOT = DEMO_DIR.parents[1]
SHOTS_DIR = ROOT / "docs" / "screenshots"
VIEWPORT = {"width": 1200, "height": 760}
GIF_WIDTH = 960
# The seed script's public demo account; the field stays masked on screen.
DEMO_USER, DEMO_PASSWORD = "ivanov", "password123"

# A drawn cursor: screenshots do not contain the system one.
CURSOR_JS = """
document.addEventListener('DOMContentLoaded', () => {
  const cursor = document.createElement('div');
  cursor.id = 'demo-cursor';
  cursor.innerHTML = '<svg width="22" height="30" viewBox="0 0 22 30">'
    + '<path d="M2 2 L2 24 L8 19 L12 28 L16 26 L12 17 L20 17 Z" fill="#111" stroke="#fff" stroke-width="2"/></svg>';
  Object.assign(cursor.style, {position: 'fixed', zIndex: 2147483647, pointerEvents: 'none',
    left: '600px', top: '400px'});
  document.body.appendChild(cursor);
  document.addEventListener('mousemove', e => {
    cursor.style.left = (e.clientX - 2) + 'px';
    cursor.style.top = (e.clientY - 2) + 'px';
  }, true);
});
"""


class Actor:
    """Mouse actions at a pace a viewer can follow; the GIF is built from screenshots."""

    def __init__(self, page, frames_dir):
        self.page = page
        self.frames_dir = frames_dir
        self.frames = []  # (file name, seconds)
        self.x, self.y = 600.0, 400.0

    def pause(self, seconds):
        name = f"{len(self.frames):04d}.png"
        self.page.screenshot(path=str(self.frames_dir / name), animations="disabled")
        self.frames.append((name, seconds))

    def move(self, locator):
        locator.scroll_into_view_if_needed()
        box = locator.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        start_x, start_y = self.x, self.y
        for i in range(1, 7):
            k = i / 6
            k = k * k * (3 - 2 * k)
            self.page.mouse.move(start_x + (x - start_x) * k, start_y + (y - start_y) * k)
            self.pause(0.06)
        self.x, self.y = x, y

    def click(self, locator, then=1.0):
        self.move(locator)
        locator.click()
        self.page.wait_for_load_state("networkidle")
        self.page.wait_for_timeout(350)  # panel and modal animations
        self.pause(then)

    def type(self, locator, text, then=0.3):
        self.move(locator)
        locator.click()
        locator.fill(text)
        self.pause(then)


def scenario(actor):
    page = actor.page
    actor.pause(0.6)
    actor.type(page.locator("#nickname"), DEMO_USER)
    actor.type(page.locator("#password"), DEMO_PASSWORD)
    actor.move(page.locator("#form button[type=submit]"))
    page.locator("#form button[type=submit]").click()
    page.wait_for_url("**/index.html")
    page.locator(".event-card").first.wait_for()
    page.wait_for_timeout(2500)  # let the login toast fade
    actor.pause(1.8)

    actor.click(page.locator('#mainNav [data-tab="eval"]'), then=1.2)
    row = page.locator("#studentsBody tr").filter(has_text="petrova")
    actor.click(row.locator("button"), then=1.6)
    for field, score in zip(page.locator("#mForm input").all(), ("9", "8", "10")):
        actor.type(field, score)
    actor.type(page.locator("#mComment"), "Отличная работа в команде", then=0.6)
    actor.click(page.locator("#mSubmit"), then=2.2)
    actor.click(page.locator("#mClose"), then=0.4)

    actor.click(page.locator('#mainNav [data-tab="results"]'), then=1.6)
    actor.move(page.locator("#resultsSort"))
    page.select_option("#resultsSort", "overall")
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(500)
    page.select_option("#resultsOrder", "desc")
    # Wait for the sorted table itself: the highest total goes first.
    page.locator("#resultsBody tr").first.filter(has_text="Петрова").wait_for()
    actor.pause(2.2)
    actor.click(page.locator("#resultsBody button[data-detail]").first, then=2.6)


def screenshots(browser, url, admin_login, admin_password):
    SHOTS_DIR.mkdir(parents=True, exist_ok=True)

    def shot(page, name):
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(4500)  # toasts and animations are gone
        page.screenshot(path=str(SHOTS_DIR / f"{name}.png"), animations="disabled")

    page = browser.new_context(base_url=url, viewport=VIEWPORT, locale="ru-RU").new_page()
    page.goto("/login.html")
    page.fill("#nickname", DEMO_USER)
    page.fill("#password", DEMO_PASSWORD)
    page.click("#form button[type=submit]")
    page.wait_for_url("**/index.html")
    page.locator(".event-card").first.wait_for()
    shot(page, "events")
    page.click('#mainNav [data-tab="eval"]')
    page.locator("#studentsBody tr").filter(has_text="petrova").locator("button").click()
    page.locator("#mForm input").first.wait_for()
    shot(page, "evaluate")
    page.click("#mClose")
    page.click('#mainNav [data-tab="results"]')
    page.locator("#resultsBody button[data-detail]").first.wait_for()
    shot(page, "results")

    page = browser.new_context(base_url=url, viewport=VIEWPORT, locale="ru-RU").new_page()
    page.goto("/admin.html")
    page.fill("#aLogin", admin_login)
    page.fill("#aPass", admin_password)
    page.click("#authForm button[type=submit]")
    page.locator("#eventsBody button[data-crit]").first.wait_for()
    shot(page, "admin-events")
    page.click('#adminNav [data-tab="evals"]')
    page.click("#globalEventSearch")
    page.locator("#eventDropdown .searchable-option").filter(has_text="Семестровая").click()
    page.click('.view-btn[data-view="report"]')
    page.locator("#evalsBody td strong").first.wait_for()
    shot(page, "admin-report")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for_server(server, url):
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        if server.poll() is not None:
            sys.exit("The server exited before it became ready.")
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=1):
                return
        except OSError:
            time.sleep(0.2)
    sys.exit("The server did not answer in time.")


def to_gif(frames, work_dir, target):
    # The concat demuxer ignores the last duration unless the last file is repeated.
    lines = [f"file '{name}'\nduration {seconds}" for name, seconds in frames]
    lines.append(f"file '{frames[-1][0]}'")
    playlist = work_dir / "frames.txt"
    playlist.write_text("\n".join(lines), encoding="utf-8")
    chain = (f"scale={GIF_WIDTH}:-1:flags=lanczos,split[a][b];"
             "[a]palettegen=stats_mode=full[p];[b][p]paletteuse=dither=none:diff_mode=rectangle")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-i", str(playlist),
                    "-vf", chain, "-fps_mode", "vfr", "-loop", "0", str(target)], check=True)


def main():
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg is not on PATH.")
    admin_login, admin_password = "demo-admin", secrets.token_urlsafe(12)
    with tempfile.TemporaryDirectory(prefix="adal-demo-", ignore_cleanup_errors=True) as tmp:
        work_dir = Path(tmp)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8",
                   DATABASE_URL=f"sqlite:///{(work_dir / 'demo.db').as_posix()}",
                   JWT_SECRET=secrets.token_urlsafe(32), ADMIN_LOGIN=admin_login,
                   ADMIN_PASSWORD=admin_password, CORS_ORIGINS="")
        subprocess.run([sys.executable, "scripts/init_db.py"], cwd=ROOT, env=env,
                       check=True, stdout=subprocess.DEVNULL)
        port = free_port()
        url = f"http://127.0.0.1:{port}"
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "backend.main:app", "--port", str(port), "--log-level", "warning"],
            cwd=ROOT, env=env,
        )
        try:
            wait_for_server(server, url)
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=["--lang=ru-RU"])
                # Screenshots first: the recorded scenario adds an evaluation.
                screenshots(browser, url, admin_login, admin_password)
                context = browser.new_context(base_url=url, viewport=VIEWPORT, locale="ru-RU")
                context.add_init_script(CURSOR_JS)
                page = context.new_page()
                actor = Actor(page, work_dir)
                page.goto("/login.html")
                page.wait_for_load_state("networkidle")
                scenario(actor)
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=10)
        target = DEMO_DIR / "demo.gif"
        to_gif(actor.frames, work_dir, target)
        seconds = sum(duration for _, duration in actor.frames)
        print(f"{target.name}: {target.stat().st_size / 1_000_000:.2f} MB, {seconds:.1f} s")


if __name__ == "__main__":
    main()
