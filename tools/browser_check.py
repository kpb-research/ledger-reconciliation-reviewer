"""Optional Playwright acceptance run. No public address, extensions or existing profile."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def service():
    proc = subprocess.Popen([sys.executable, "-ISB", str(ROOT/"reviewer.py"), "serve", "--port", "0"],
                            stdout=subprocess.PIPE, text=True)
    try:
        url = proc.stdout.readline().strip()
        assert url.startswith("http://127.0.0.1:") and url.endswith("/")
        yield url
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def run(browser, url, width, height, capture, short=False):
    problems = []
    ctx = browser.new_context(viewport={"width": width, "height": height}, has_touch=width < 600,
                              is_mobile=width < 600, service_workers="block", accept_downloads=True)

    def local(route):
        if route.request.url.startswith(url):
            route.continue_()
        else:
            problems.append("external request")
            route.abort()

    ctx.route("**/*", local)
    page = ctx.new_page()
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.on("console", lambda m: problems.append(m.text) if m.type == "error"
            and "422" not in m.text else None)
    page.set_default_timeout(12000)
    page.goto(url)
    q = page.locator

    def check(status, origin):
        expect(q("#summary")).to_be_visible()
        expect(q("#status")).to_have_text(status)
        expect(q("#origin")).to_have_text(origin)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert page.evaluate("""[...document.querySelectorAll('button,td,.term,.panel')].every(
            el=>el.scrollWidth<=el.clientWidth+1)""")

    def choose(name):
        q('[data-key="'+name+'"]').click()
        expect(q("#summary")).to_be_visible()

    def download(label):
        with page.expect_download() as wait:
            page.get_by_role("link", name=label, exact=True).click()
        return wait.value.path().read_bytes()

    def snap(name, full=False):
        if capture:
            page.screenshot(path=capture/f"{width}-{name}.png", full_page=full)

    check("MATCH", "Saved ZIP replayed")
    expect(q("#equation")).to_contain_text("−$145.00")
    expect(q("#hashes")).to_contain_text((ROOT/"saved/pin.txt").read_text().strip())
    expect(q("#revisions")).to_contain_text("PF UNKNOWN")
    if short:
        ctx.close()
        assert not problems, problems
        return
    snap("start", True)
    for name, filename in (("Review ZIP","review.zip"),("Replay JSON","replay.json"),("SHA-256","pin.txt")):
        assert download(name) == (ROOT/"saved"/filename).read_bytes()
    assert download("Source PDF").startswith(b"%PDF-")
    user_input = download("Input JSON")
    assert json.loads(user_input) == json.loads((ROOT/"cases/withdrawal.json").read_text())
    assert hashlib.sha256(user_input).hexdigest() in q("#details pre").first.text_content()
    page.get_by_role("link",name="Observed W1").click()
    assert page.url.endswith("#L7")
    expect(q("#L7")).to_contain_text("withdrawal")
    choose("unclassified")
    check("UNKNOWN", "Saved ZIP replayed")
    expect(q("#equation")).to_contain_text("+$80.00")
    expect(q("#L7")).to_contain_text("unclassified")
    expect(q("#delta")).to_contain_text("3/3")
    choose("missing")
    check("UNKNOWN", "Saved ZIP replayed")
    expect(q("#revisions div")).to_have_count(1)
    expect(q("#L8")).to_contain_text("UNKNOWN")
    choose("open")
    check("MATCH", "Ledger only")
    expect(q("#proof")).to_be_hidden()
    choose("gap")
    check("UNEXPLAINED", "Ledger only")
    expect(q("#equation")).to_contain_text("+$13.37")
    choose("no-loss")
    check("MATCH", "New ZIP replayed")
    expect(q("#revisions")).to_contain_text("$120.00 · PF UNKNOWN")
    choose("withdrawal")
    q("#movement").fill("-173.63")
    expect(q("#summary")).to_be_hidden()
    expect(q("#evidence")).to_be_hidden()
    q("#run").click()
    check("UNEXPLAINED", "Ledger only")
    expect(q("#equation")).to_contain_text("−$51.37")
    expect(q("#delta")).to_contain_text("3/3")
    q("#closing").fill("3906.37")
    q("#run").click()
    check("MATCH", "New ZIP replayed")
    expect(q("#equation")).to_contain_text("+$80.00")
    expect(q("#delta")).to_contain_text("3/3")
    package = download("Review ZIP")
    digest = download("SHA-256").decode().strip()
    assert hashlib.sha256(package).hexdigest() == digest
    assert digest != (ROOT/"saved/pin.txt").read_text().strip()
    q("#F2exit").fill("28.75")
    q("#run").click()
    check("UNEXPLAINED", "Ledger only")
    expect(q("#equation")).to_contain_text("+$78.00")
    expect(q("#delta")).to_contain_text("2/3")
    q("#closing").fill("3904.37")
    q("#run").click()
    check("MATCH", "New ZIP replayed")
    expect(q("#L4")).to_contain_text("28.75")
    snap("edited", True)
    q("#movement").fill("123.45")
    q("#run").click()
    expect(q("#notice")).to_contain_text("negative posting")
    expect(q("#summary")).to_be_hidden()
    q("#reset").click()
    check("MATCH", "Saved ZIP replayed")
    q("#test").click()
    expect(q("#controlState")).to_contain_text("10 checks passed")
    expect(q(".control")).to_have_count(10)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    snap("controls", True)
    ctx.close()
    assert not problems, problems


def main():
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if output:
        output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as home, sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=shutil.which("chromium"),
                                         env={"HOME":home, "PATH":os.environ["PATH"]})
        print("Chromium", browser.version)
        with service() as url:
            for width,height in [(1366, 900), (390, 844), (320, 640), (768, 1024)]:
                run(browser, url, width, height, output, short=width in (320,768))
                print(width,height,"PASS", "initial" if width in (320,768) else "walkthrough")
        browser.close()
        with service() as url:
            browser = driver.chromium.launch(executable_path=shutil.which("chromium"),
                                             env={"HOME":home, "PATH":os.environ["PATH"]})
            run(browser, url, 1366, 900, None, short=True)
            print("Restart + first saved review PASS")
            browser.close()


if __name__ == "__main__":
    main()
