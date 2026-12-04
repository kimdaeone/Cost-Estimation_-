"""Verify a Windows release install and update using a loopback GitHub release feed.

Build the bootstrap with its feed set to http://127.0.0.1:18954/releases/latest.
Pass the two release directories (ZIP and SHA256 assets), bootstrap EXE .
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

from openpyxl import load_workbook
from synthetic_drawing import create_drawing
from playwright.sync_api import expect, sync_playwright


ASSETS = {"takeoff-windows.zip", "takeoff-windows.sha256"}
FEED_PORT = 18954


class ReleaseFeed(BaseHTTPRequestHandler):
    def do_GET(self):
        server = self.server
        path = urlsplit(self.path).path
        if path == "/releases/latest":
            version = server.current
            root = f"http://127.0.0.1:{FEED_PORT}/{version}/"
            data = json.dumps({
                "tag_name": "v" + version, "draft": False, "prerelease": False,
                "assets": [{"name": n, "size": (server.releases[version] / n).stat().st_size,
                            "browser_download_url": root + n} for n in sorted(ASSETS)]
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            parts = path.strip("/").split("/")
            if len(parts) != 2 or parts[0] not in server.releases or parts[1] not in ASSETS:
                self.send_error(404)
                return
            file = server.releases[parts[0]] / parts[1]
            self.send_response(200)
            self.send_header("Content-Length", str(file.stat().st_size))
            self.end_headers()
            with file.open("rb") as src:
                shutil.copyfileobj(src, self.wfile)
        server.requests_seen.append(path)

    def log_message(self, *_):
        pass


def wait_for_instance(port, version):
    url = f"http://127.0.0.1:{port}"
    stop = time.monotonic() + 60
    while time.monotonic() < stop:
        try:
            with urlopen(url + "/api/local-instance", timeout=2) as response:
                info = json.load(response)
            if str(info["version"]).lstrip("v") == version:
                return url, info
        except (OSError, ValueError):
            pass
        time.sleep(.25)
    raise AssertionError(f"Port {port} did not serve version {version}")


def start(launcher, env, port, version):
    args = [str(launcher), "--", "--port", str(port), "--no-browser"]
    subprocess.run(args, env=env, check=True, timeout=180)
    return wait_for_instance(port, version)


def stop_instance(info, expected_home):
    # Only stop the executable created beneath this test's isolated LocalAppData.
    import psutil
    proc = psutil.Process(info["pid"])
    if Path(proc.exe()).name != "TakeoffApp.exe" or not Path(proc.exe()).resolve().is_relative_to(expected_home.resolve()):
        raise AssertionError("Unexpected test process " + str(proc.exe()))
    proc.terminate()
    proc.wait(timeout=20)


def shortcut_target(shortcut):
    assert shortcut.is_file(), shortcut
    command = "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:TAKEOFF_TEST_SHORTCUT); [Console]::OutputEncoding=[Text.UTF8Encoding]::new(); Write-Output $s.TargetPath"
    env = dict(os.environ, TAKEOFF_TEST_SHORTCUT=str(shortcut))
    return Path(subprocess.check_output(["powershell", "-NoProfile", "-Command", command], env=env,
                                        encoding="utf8").strip())


def cells(path):
    book = load_workbook(path, read_only=True)
    try:
        return list(book["승인 물량"].values)
    finally:
        book.close()


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(args):
    out = args.output.resolve()
    out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(prefix="적산-update-") as temp, ThreadingHTTPServer(
            ("127.0.0.1", FEED_PORT), ReleaseFeed) as feed, sync_playwright() as pw:
        with ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as reserve:
            app_port = reserve.server_port
        sandbox = Path(temp)
        drawing = create_drawing(sandbox)
        user_local, roaming = sandbox/"Local", sandbox/"Roaming"
        user_local.mkdir()
        roaming.mkdir()
        env = dict(os.environ, LOCALAPPDATA=str(user_local), APPDATA=str(roaming))
        # Strip development Python and .NET from PATH to check the bundled runtimes.
        env["PATH"] = os.pathsep.join(part for part in env["PATH"].split(os.pathsep)
                                      if "python" not in part.lower() and "dotnet" not in part.lower())
        packages = {"1.0.1": args.old_dir, "1.0.2": args.new_dir}
        feed.releases = packages
        feed.requests_seen = []
        feed.current = "1.0.1"
        thread = threading.Thread(target=feed.serve_forever, daemon=True)
        thread.start()
        home = user_local/"Takeoff"
        shortcut = roaming/"Microsoft/Windows/Start Menu/Programs/도면 적산.lnk"
        browser = pw.chromium.launch(channel="chrome")
        info = None
        try:
            base, info = start(args.launcher.resolve(), env, app_port, feed.current)
            first_pid = info["pid"]
            first_version = info["version"]
            installed = shortcut_target(shortcut)
            assert installed.is_file() and installed.resolve().is_relative_to(home.resolve()), installed
            page = browser.new_page(viewport={"width":1440, "height":960}, accept_downloads=True)
            page.set_default_timeout(30000)
            errors = []
            page.on("pageerror", lambda error: errors.append(error.stack or str(error)))
            page.goto(base)
            el = lambda id: page.locator("#" + id)
            with page.expect_file_chooser() as select:
                el("choose").click()
            select.value.set_files(drawing)
            expect(el("drawing")).to_have_text(drawing.name, timeout=120000)
            measured = page.evaluate("project.rows[0]")
            pid = page.evaluate("project.id")
            rid = measured["id"]
            el("rows").locator(f'[data-row-id="{rid}"]').click()
            el("approve").click()
            expect(el("state")).to_contain_text("승인")
            def snapshot():
                return page.evaluate("""id => { const r=project.rows.find(row=>row.id===id);
                    return {projectId: project.id, rowId: r.id, item: r.item, scope: r.scope,
                     quantity: r.quantity, unit: r.unit, formula: r.formula, status: r.status,
                     handles: r.handles, lineHandles: r.lineHandles, sourceSha256: project.source.sha256,
                     createdWithVersion: project.createdWithVersion, lastApprovalVersion: r.lastApprovalVersion}; }""", rid)
            def export(name):
                el("openExport").click()
                with page.expect_download() as result:
                    el("saveApproved").click()
                result.value.save_as(out/name)
                return cells(out/name)
            before = snapshot()
            assert before["quantity"] == 7 and before["status"] == "approved" and before["unit"] == "개소", before
            assert before["sourceSha256"] == digest(drawing) and before["handles"] and before["formula"]
            assert all(before[field].lstrip("v") == "1.0.1" for field in ("createdWithVersion", "lastApprovalVersion")), before
            x1 = export("업데이트전-승인물량.xlsx")
            assert len(x1) == 2 and x1[1][4:7] == (7, "개소", before["formula"]) and x1[1][9] == rid
            assert x1[1][-1] == before["lastApprovalVersion"]
            project_dir = home/"projects"/pid
            review_hash = digest(project_dir/"review.json")
            source_hash = digest(project_dir/"source.dwg")
            # Announce the new build while the user is still reviewing this project.
            feed.current = "1.0.2"
            subprocess.run([str(installed), "--check-only"], env=env, check=True, timeout=90)
            assert json.loads((home/"current.json").read_text("utf-8-sig"))["version"] == "v1.0.1"
            assert wait_for_instance(app_port, "1.0.1")[1]["pid"] == first_pid
            if not el("tools").evaluate("details => details.open"):
                el("tools").locator("summary").first.click()
            page.once("dialog", lambda dialog: dialog.accept())
            page.get_by_role("button",name="실행기 종료").click()
            import psutil
            try:
                psutil.Process(first_pid).wait(timeout=15)
            except psutil.NoSuchProcess:
                pass
            info = None
            page.close()
            base, info = start(installed, env, app_port, feed.current)
            second_pid = info["pid"]
            assert second_pid != first_pid
            page = browser.new_page(viewport={"width":1440, "height":960}, accept_downloads=True)
            page.on("pageerror", lambda error: errors.append(error.stack or str(error)))
            page.goto(base)
            el("tools").locator("summary").first.click()
            page.get_by_text("최근 프로젝트", exact=True).click()
            page.get_by_role("link", name=drawing.name).click()
            el("rows").locator(f'[data-row-id="{rid}"]').click()
            expect(el("state")).to_contain_text("승인")
            after = snapshot()
            assert after == before, (after,before)
            assert digest(project_dir/"review.json") == review_hash
            assert digest(project_dir/"source.dwg") == source_hash == before["sourceSha256"]
            x2 = export("업데이트후-승인물량.xlsx")
            assert x1 == x2, (x1, x2)
            el("evidence").scroll_into_view_if_needed()
            page.screenshot(path=out/"업데이트후-검토.png")
            for v in packages:
                for name in ASSETS:
                    assert f"/{v}/{name}" in feed.requests_seen, feed.requests_seen
            assert not errors, errors
            data = {"launcherSha256": digest(installed),
                    "releases": {v: digest(d/"takeoff-windows.zip") for v,d in packages.items()},
                    "serviceVersions": [first_version, info["version"]],
                    "before": before, "after": after, "reviewJsonSha256": review_hash,
                    "firstPid": first_pid, "secondPid": second_pid, "requests": feed.requests_seen,
                    "deferredWhileWorkWasOpen": True, "approvedWorkbookDataRows": len(x2)-1, "allWorkbookCellsEqual": True,
                    "screenshots": ["업데이트후-검토.png"], "browserErrors": errors}
            (out/"업데이트-시험.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf8")
            print(json.dumps(data, ensure_ascii=False))
        finally:
            if info:
                stop_instance(info, home)
            browser.close()
            feed.shutdown()
            thread.join(timeout=3)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("launcher", "old-dir", "new-dir", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    verify(parser.parse_args())
