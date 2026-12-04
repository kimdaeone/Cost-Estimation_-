"""Check a chosen work folder across two installed releases on Windows.

For a release rehearsal, use --old-dir and --new-dir with the loopback launcher.
For a public rollout, supply --repo owner/name. The test downloads the launcher,
approves a row and reports READY. Publish the next release after that message.
"""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

import psutil
from playwright.sync_api import expect, sync_playwright

from synthetic_drawing import create_drawing
from windows_release_user_flow import (
    FEED_PORT, ReleaseFeed, ThreadingHTTPServer, cells, digest, shortcut_target,
    start, stop_instance, wait_for_instance,
)


def latest(repo):
    request = Request(f"https://api.github.com/repos/{repo}/releases/latest",
                      headers={"Accept": "application/vnd.github+json", "User-Agent": "Takeoff-Release-QA"})
    with urlopen(request, timeout=20) as reply:
        return json.load(reply)


def export(page, path):
    page.locator("#openExport").click()
    with page.expect_download() as result:
        page.locator("#saveApproved").click()
    result.value.save_as(path)
    return cells(path)


def stop_from_page(page, instance):
    tools = page.locator("#tools")
    if not tools.evaluate("details => details.open"):
        tools.locator("summary").first.click()
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="실행기 종료").click()
    try:
        psutil.Process(instance["pid"]).wait(timeout=20)
    except psutil.NoSuchProcess:
        pass


def wait_next(repo, version, minutes):
    deadline = time.monotonic() + 60 * minutes
    while time.monotonic() < deadline:
        time.sleep(15)
        try:
            release = latest(repo)
        except URLError:
            continue
        if release["tag_name"].lstrip("v") != version:
            return release
    raise AssertionError("No second release appeared before timeout")


def connect_to_opened_page(pw, profile):
    port_file = profile / "DevToolsActivePort"
    deadline = time.monotonic() + 30
    while not port_file.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    port = int(port_file.read_text().splitlines()[0])
    browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
    context = browser.contexts[0]
    page = context.pages[0] if context.pages else context.wait_for_event("page")
    return browser, page


def verify(args):
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    chrome = args.chrome.resolve()
    assert chrome.is_file(), chrome
    with tempfile.TemporaryDirectory(prefix="TakeoffWorkspace-") as temp, ExitStack() as stack:
        sandbox = Path(temp)
        local = sandbox / "Local"
        roaming = sandbox / "Roaming"
        workspace = sandbox / "개별 작업 폴더"
        for path in (local, roaming, workspace):
            path.mkdir()
        home = local / "Takeoff"
        shortcut = roaming / "Microsoft/Windows/Start Menu/Programs/도면 적산.lnk"
        env = dict(os.environ, LOCALAPPDATA=str(local), APPDATA=str(roaming))
        env["PATH"] = os.pathsep.join(p for p in env["PATH"].split(os.pathsep)
                                      if "python" not in p.lower() and "dotnet" not in p.lower())
        if args.repo:
            release = latest(args.repo)
            old = release["tag_name"].lstrip("v")
            launcher = sandbox / "TakeoffLauncher.exe"
            download = next(a for a in release["assets"] if a["name"] == launcher.name)
            with urlopen(download["browser_download_url"], timeout=60) as reply, launcher.open("wb") as dest:
                shutil.copyfileobj(reply, dest)
            if download.get("digest"):
                assert download["digest"] == "sha256:" + digest(launcher)
        else:
            launcher = args.launcher.resolve()
            old = "1.0.1"
            feed = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", FEED_PORT), ReleaseFeed))
            feed.releases = {old:args.old_dir, "1.0.2":args.new_dir}
            feed.current = old
            feed.requests_seen = []
            thread = threading.Thread(target=feed.serve_forever, daemon=True)
            thread.start()
            stack.callback(thread.join, 3)
            stack.callback(feed.shutdown)
        with ThreadingHTTPServer(("127.0.0.1", 0), ReleaseFeed) as reserve:
            port = reserve.server_port
        pw = stack.enter_context(sync_playwright())
        first_browser = pw.chromium.launch(channel="chrome")
        stack.callback(first_browser.close)
        base, info = start(launcher, env, port, old)
        active = [info]
        def stop_test_app():
            if active[0]:
                try:
                    stop_instance(active[0], home)
                except psutil.NoSuchProcess:
                    pass
        stack.callback(stop_test_app)
        installed = shortcut_target(shortcut)
        assert installed.resolve().is_relative_to(home.resolve())
        p = first_browser.new_page(viewport={"width":1440,"height":960}, accept_downloads=True)
        errors = []
        p.on("pageerror", lambda error: errors.append(str(error)))
        p.goto(base)
        p.locator("#workFolderOpen").click()
        expect(p.locator("#workFolderInput")).to_have_value(str(home / "projects"))
        p.locator("#workFolderInput").fill(str(workspace))
        with p.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/api/local-workspace")) as applied:
            p.locator("#workFolderApply").click()
        assert applied.value.ok, applied.value.status
        expect(p.locator("#workFolderCurrent")).to_contain_text(str(workspace))
        # Use the same folder for two different drawings to test selection of the last one.
        p.locator("#file").set_input_files(create_drawing(sandbox, "first.dwg"))
        expect(p.locator("#drawing")).to_have_text("first.dwg", timeout=90000)
        first_project = p.evaluate("project.id")
        p.locator("#replace").click()
        drawing = create_drawing(sandbox, "second.dwg")
        p.locator("#file").set_input_files(drawing)
        expect(p.locator("#drawing")).to_have_text(drawing.name, timeout=120000)
        pid = p.evaluate("project.id")
        assert first_project != pid
        row_id = p.evaluate("project.rows[0].id")
        row = f'#rows [data-row-id="{row_id}"]'
        p.locator(row).click()
        p.locator("#approve").click()
        expect(p.locator("#state")).to_contain_text("승인")
        saved = p.evaluate("id=>project.rows.find(r=>r.id===id)", row_id)
        assert saved["quantity"] == 7 and saved["lastApprovalVersion"].lstrip("v") == old
        before = export(p, output / "업데이트전.xlsx")
        assert before[1][4:7] == (7,"개소",saved["formula"])
        assert before[1][9] == row_id
        files = {"source.dwg", "project.json", "review.json"}
        hashes = {name:digest(workspace/pid/name) for name in files}
        assert not (home / "projects" / pid).exists()
        print("READY", old, pid, flush=True)
        if args.repo:
            new = wait_next(args.repo, old, args.wait_minutes)["tag_name"].lstrip("v")
        else:
            new = feed.current = "1.0.2"
        subprocess.run([installed, "--check-only"], env=env, check=True, timeout=90)
        assert json.loads((home / "current.json").read_bytes())["version"] == "v" + old
        stop_from_page(p, info)
        active[0] = None
        # Point the system browser launcher at an isolated Chrome profile. The application
        # itself supplies the URL; the test attaches to Chrome only after it opens.
        profile = sandbox / "test-chrome"
        env["BROWSER"] = (f'"{chrome.as_posix()}" --headless=new --no-first-run --no-default-browser-check '
                          f'--remote-debugging-port=0 "--user-data-dir={profile.as_posix()}" %s &')
        subprocess.run([installed, "--", "--port", str(port)], env=env, check=True, timeout=180)
        base, active[0] = wait_for_instance(port,new)
        browser, page = connect_to_opened_page(pw,profile)
        stack.callback(browser.close)
        page.on("pageerror", lambda error: errors.append(str(error)))
        expect(page.locator("#drawing")).to_have_text(drawing.name, timeout=30000)
        assert parse_qs(urlsplit(page.url).query)["project"] == [pid], page.url
        assert page.evaluate("project.id") == pid
        selected = page.evaluate("async()=>(await (await fetch('/api/local-workspace')).json())")
        assert Path(selected["path"]) == workspace
        page.locator(row).click()
        expect(page.locator("#state")).to_contain_text("승인")
        assert page.evaluate("id=>project.rows.find(r=>r.id===id)", row_id) == saved
        after = export(page, output / "업데이트후.xlsx")
        assert after == before
        assert hashes == {name:digest(workspace/pid/name) for name in files}
        assert not errors, errors
        page.set_viewport_size({"width":1440,"height":960})
        page.locator("#evidence").scroll_into_view_if_needed()
        page.screenshot(path=output/"작업폴더-업데이트후.png")
        proof = {"feed": args.repo or "loopback", "oldVersion":old, "newVersion":new,
                 "selectedFolderName":workspace.name, "firstProjectId":first_project, "reopenedProjectId":pid,
                 "browserOpenedByApp":True, "quantity":saved["quantity"], "unit":saved["unit"],
                 "formula":saved["formula"], "approvalVersion":saved["lastApprovalVersion"],
                 "approvedWorkbookCellsEqual":True, "sourceAndReviewHashes":hashes, "browserErrors":errors}
        (output/"작업폴더-검증.json").write_text(json.dumps(proof,ensure_ascii=False,indent=2),"utf8")
        print(json.dumps(proof,ensure_ascii=False), flush=True)
        stop_from_page(page,active[0])
        active[0] = None
        browser.new_browser_cdp_session().send("Browser.close")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo")
    for name in ("old-dir","new-dir","launcher"):
        parser.add_argument("--"+name,type=Path)
    parser.add_argument("--output",required=True,type=Path)
    parser.add_argument("--chrome",type=Path,default=Path(os.environ["ProgramFiles"])/"Google/Chrome/Application/chrome.exe")
    parser.add_argument("--wait-minutes",type=int,default=40)
    verify(parser.parse_args())
