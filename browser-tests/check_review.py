"""Exercise the static DWG review in the installed Chrome and Edge channels."""
import argparse
import base64
from collections import Counter
from contextlib import contextmanager, nullcontext
from functools import partial
import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
from threading import Event, Thread
from time import perf_counter
from urllib.parse import urljoin, urlsplit

from openpyxl import load_workbook
from playwright.sync_api import expect, sync_playwright
import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mvp"))
from server import Projects, build_extractor, workbook_bytes


@contextmanager
def serve(directory=ROOT / "web"):
    requests = []

    class Handler(SimpleHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.command, self.path))
            super().do_GET()

        def log_message(self, *_):
            pass

    class StaticServer(ThreadingHTTPServer):
        # Chromium opens multiple connections for the scripts, fonts and WASM assemblies.
        request_queue_size = 128

    with StaticServer(("127.0.0.1", 0), partial(Handler, directory=directory)) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", requests
        finally:
            server.shutdown()
            worker.join()


def milliseconds(start):
    return round((perf_counter() - start) * 1000, 1)


def mib(byte_count):
    return round(byte_count / 1024**2, 2)


def machine():
    cpu = platform.processor()
    if sys.platform == "win32":
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            cpu, _ = winreg.QueryValueEx(key, "ProcessorNameString")
    return {
        "os": platform.platform(), "cpu": cpu.strip(),
        "physical_cores": psutil.cpu_count(logical=False), "logical_cores": psutil.cpu_count(),
        "ram_mib": mib(psutil.virtual_memory().total),
    }


def process_tree_rss(process):
    try:
        processes = [process, *process.children(recursive=True)]
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        processes = [process]
    total = 0
    for child in processes:
        try:
            total += child.memory_info().rss
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return total


def large_open(browser, context, page, drawing):
    browser_cdp = browser.new_browser_cdp_session()
    page_cdp = context.new_cdp_session(page)
    processes = browser_cdp.send("SystemInfo.getProcessInfo")["processInfo"]
    pid, = [int(entry["id"]) for entry in processes if entry["type"] == "browser"]
    process = psutil.Process(pid)
    stopped = Event()
    rss_before = process_tree_rss(process)
    rss_samples = [rss_before]

    def collect_rss():
        while not stopped.wait(0.025):
            rss_samples.append(process_tree_rss(process))

    heap_before = page_cdp.send("Runtime.getHeapUsage")["usedSize"]
    page.evaluate("""() => {
        const samples = [];
        let previous = performance.now();
        const measurement = {samples, frame: 0};
        const tick = now => {
            samples.push(now - previous);
            previous = now;
            measurement.frame = requestAnimationFrame(tick);
        };
        window.takeoffFrameMeasurement = measurement;
        measurement.frame = requestAnimationFrame(tick);
    }""")
    sampler = Thread(target=collect_rss, daemon=True)
    sampler.start()
    try:
        start = perf_counter()
        page.locator("#drawing").set_input_files(drawing)
        expect(page.locator("#source")).to_have_text(drawing.name, timeout=120000)
        open_ms = milliseconds(start)
        frame_gaps = page.evaluate("""async () => {
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            const measurement = window.takeoffFrameMeasurement;
            cancelAnimationFrame(measurement.frame);
            delete window.takeoffFrameMeasurement;
            return measurement.samples;
        }""")
        heap_after = page_cdp.send("Runtime.getHeapUsage")["usedSize"]
        rss_after = process_tree_rss(process)
    finally:
        stopped.set()
        sampler.join()
        page_cdp.detach()
        browser_cdp.detach()
    return {
        "open_ui_ms": open_ms,
        "frame_samples": len(frame_gaps),
        "frame_gap_max_ms": round(max(frame_gaps), 1),
        "frames_over_50_ms": sum(gap > 50 for gap in frame_gaps),
        "page_js_heap_before_mib": mib(heap_before),
        "page_js_heap_after_mib": mib(heap_after),
        "browser_tree_rss_before_mib": mib(rss_before),
        "browser_tree_rss_peak_mib": mib(max(rss_after, *rss_samples)),
        "browser_tree_rss_after_mib": mib(rss_after),
    }


def desktop_extract(extractor, drawing):
    output = drawing.with_suffix(".json")
    start = perf_counter()
    command = ["dotnet", extractor, drawing, output]
    with subprocess.Popen(command) as child:
        process = psutil.Process(child.pid)
        peak = 0
        while child.poll() is None:
            peak = max(peak, process_tree_rss(process))
            try:
                child.wait(timeout=0.025)
            except subprocess.TimeoutExpired:
                if perf_counter() - start > 180:
                    child.kill()
                    raise subprocess.TimeoutExpired(command, 180) from None
        if child.returncode:
            raise subprocess.CalledProcessError(child.returncode, command)
    elapsed = milliseconds(start)
    return json.loads(output.read_bytes()), {
        "desktop_extract_ms": elapsed,
        "desktop_extractor_tree_rss_peak_mib": mib(peak),
    }


def fixtures(temp, line_count):
    generator = ROOT / "mvp/tests/SyntheticDrawing/SyntheticDrawing.csproj"
    subprocess.run(["dotnet", "build", generator, "-c", "Release", "--nologo"], check=True)
    dll, = generator.parent.glob("bin/Release/*/SyntheticDrawing.dll")
    results = []
    for folder, name, extra, quantity in (
        ("small", "합성 도면.dwg", 0, 7),
        ("same-name", "합성 도면.dwg", 2, 11),
        ("large", "성능 도면.dwg", line_count, 7),
        ("manual", "수량 확인이 필요한 합성 도면.dwg", 0, 0),
    ):
        out = temp / folder / name
        out.parent.mkdir()
        subprocess.run(["dotnet", dll, out, str(extra), str(quantity)], check=True)
        results.append(out)
    return results


def export(page, target, selector):
    with page.expect_download() as event:
        page.locator(selector).click()
    download = event.value
    assert download.failure() is None
    download.save_as(target)
    return target


def excel_rows(source):
    with_book = load_workbook(source, read_only=True)
    try:
        sheet = with_book["승인 물량"]
        for row in list(sheet.rows)[1:]:
            assert all(cell.data_type != "f" for cell in row), "Drawing content became an Excel formula"
        return list(sheet.values)
    finally:
        with_book.close()


def capture(page, folder, name):
    if folder:
        page.screenshot(path=folder / f"{name}.png", animations="disabled")


def tools_layout(page, screen, channel, screenshots):
    toggle = page.locator("#tools > summary")
    panel = page.locator("#tools .tool-body")
    header = page.locator(".header")
    results = []
    expect(header).to_have_css("min-height", "56px")
    # 1152 × 720 CSS pixels gives the layout viewport of a 1440 × 900 window at 125%.
    for width, height in ((1440, 900), (1152, 720), (768, 1024), (390, 844), (320, 568), (667, 320)):
        page.set_viewport_size({"width": width, "height": height})
        for mode in ("light", "dark"):
            page.evaluate("window.scrollTo(0, 0)")
            before = header.bounding_box()
            main_before = page.locator("main").bounding_box()
            toggle.focus()
            page.keyboard.press("Enter")
            expect(panel).to_be_visible()
            page.locator(f'[data-theme-set="{mode}"]').click()
            expect(page.locator("html")).to_have_attribute("data-theme", mode)
            after = header.bounding_box()
            menu = panel.bounding_box()
            assert before and after and menu and main_before
            assert abs(after["height"] - before["height"]) <= 1, (screen, width, before, after)
            assert abs(page.locator("main").bounding_box()["y"] - main_before["y"]) <= 1
            assert menu["x"] >= 0 and menu["x"] + menu["width"] <= width + 1, (screen, width, menu)
            assert menu["y"] >= 0 and menu["y"] + menu["height"] <= height + 1, (screen, height, menu)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            for item in (toggle, page.locator(".brand"), page.locator(".header .work")):
                if item.is_visible():
                    rect = item.bounding_box()
                    center = rect["y"] + rect["height"] / 2
                    assert abs(center - (after["y"] + after["height"] / 2)) <= 2, (screen, width, rect)
            if width in (1440, 390) and channel == "chrome":
                capture(page, screenshots, f"{screen}-{width}-tools-{mode}")
            page.keyboard.press("Escape")
            expect(panel).to_be_hidden()
            expect(toggle).to_be_focused()
            toggle.click()
            page.mouse.click(2, height - 4)
            expect(panel).to_be_hidden()
            toggle.click()
            page.locator('[data-theme-set="auto"]').focus()
            page.keyboard.press("Tab")
            expect(panel).to_be_hidden()
            results.append({"width": width, "height": height, "theme": mode,
                            "header_closed_px": before["height"], "header_open_px": after["height"]})
    page.set_viewport_size({"width": 1280, "height": 720})
    return results


def proposals(page, rectangle, screenshots):
    form = page.locator("#measure")
    scope = "합성 모형 공간"
    methods = (
        ("count", "선택 개수", 4, "개"),
        ("length", "선형 길이", 2.6, "m"),
        ("area", "=1+1", 0.36, "m²"),
    )
    for method, item, _, _ in methods:
        for handle in rectangle:
            page.locator(f'#objects input[value="{handle}"]').check()
        form.locator('[name="method"]').select_option(method)
        form.locator('[name="item"]').fill(item)
        form.locator('[name="scope"]').fill(scope)
        if method != "count":
            form.locator('[name="unit"]').select_option("mm")
            form.locator('[name="confirmed"]').check()
        if method == "area":
            page.locator(f'#objects input[value="{rectangle[-1]}"]').uncheck()
            form.locator('button[type="submit"]').click()
            expect(page.locator("#measure-error")).not_to_be_empty()
            capture(page, screenshots, "manual-area-error")
            expect(page.locator("#rows .row").filter(has_text=item)).to_have_count(0)
            page.locator(f'#objects input[value="{rectangle[-1]}"]').check()
        form.locator('button[type="submit"]').click()
        expect(page.locator("#rows .row").filter(has_text=item)).to_have_count(1, timeout=30000)
    return scope, methods


def mobile_manual_review(page, drawing, folder):
    page.set_viewport_size({"width": 390, "height": 844})
    page.locator("#tools > summary").click()
    page.locator('[data-theme-set="dark"]').click()
    page.keyboard.press("Escape")
    page.locator("#drawing").set_input_files(drawing)
    expect(page.locator("#source")).to_have_text(drawing.name)
    expect(page.locator("#rows .row")).to_have_count(0)
    expect(page.locator("#export")).to_be_disabled()
    page.locator("#startManual").scroll_into_view_if_needed()
    capture(page, folder, "mobile-empty-quantities")
    page.locator("#startManual").click()
    expect(page.locator("#search")).to_be_focused()
    form = page.locator("#measure")
    page.locator("#objects input").first.check()
    item = "독립 시험용 긴 부재 명칭 " * 4
    form.locator('[name="item"]').fill(item)
    form.locator('[name="scope"]').fill("수동 계수 시험 범위")
    form.locator('button[type="submit"]').click()
    expect(page.locator("#measure-result")).to_contain_text("1 개")
    page.locator("#jumpRows").click()
    expect(page.locator("#quantityList")).to_be_focused()
    row = page.locator("#rows .row")
    row.click()
    page.locator("#approve").click()
    expect(row.locator('.tag[data-status="approved"]')).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator("#evidence").scroll_into_view_if_needed()
    capture(page, folder, "mobile-approved-evidence")
    page.set_viewport_size({"width": 1280, "height": 720})


def compare_desktop_workbook(store, drawing, rectangle, scope, methods, browser_rows):
    project = store.create(drawing.name, drawing.read_bytes())
    for method, item, quantity, unit in methods:
        payload = dict(item=item, scope=scope, handles=rectangle, view=scope,
                       drawingUnit="mm", planeConfirmed=True, measurementMode="boundary")
        project = store.add_measurement(project["id"], payload, method)
        row = project["rows"][-1]
        assert (row["quantity"], row["unit"]) == (quantity, unit), row
    for row in project["rows"]:
        if row["item"] != "선택 개수":
            project = store.review(project["id"], row["id"], "approved")
    desktop_rows = excel_rows(io.BytesIO(workbook_bytes(project)))
    assert browser_rows[0] == desktop_rows[0]

    def quantities(rows):
        return {row[2]: (row[4], row[5], set(row[7].replace(" ", "").split(","))) for row in rows[1:]}

    assert quantities(browser_rows) == quantities(desktop_rows), (browser_rows, desktop_rows)
    assert all(row[13] for row in browser_rows[1:]), "Missing approval program version"
    desktop_by_item = {row[2]: row for row in desktop_rows[1:]}
    return {
        row[2]: [browser_rows[0][i] for i, values in enumerate(zip(row, desktop_by_item[row[2]]))
                 if values[0] != values[1]]
        for row in browser_rows[1:]
    }


def raw_probe(page, drawing, baseline):
    result = page.evaluate("""async ({name, contents}) => {
        const {extract} = await import(new URL('./engine.js', location.href));
        const file = new File([Uint8Array.fromBase64(contents)], name);
        const start = performance.now();
        const data = await extract(file);
        return {data, ms: Math.round((performance.now() - start) * 10) / 10};
    }""", {"name": drawing.name, "contents": base64.b64encode(drawing.read_bytes()).decode("ascii")})
    data = result.pop("data")
    assert data["source"]["sha256"].lower() == hashlib.sha256(drawing.read_bytes()).hexdigest()
    different = sorted(key for key in data.keys() | baseline.keys() if data.get(key) != baseline.get(key))
    assert not different, f"Extraction differs from desktop in {different}"
    return result["ms"]


def run_channel(pw, channel, review_url, temp, drawings, desktop, store, engine_only, screenshots):
    review_address = urlsplit(review_url)
    origin = f"{review_address.scheme}://{review_address.netloc}"
    fixture, other, large, manual = drawings
    parsed, desktop_small = desktop[0]
    parsed_large, desktop_large = desktop[2]
    rectangle = [entity["handle"] for entity in parsed["entities"] if entity["type"] == "Line"]
    with pw.chromium.launch(channel=channel) as browser:
        context = browser.new_context(accept_downloads=True, service_workers="block")
        request_events = []
        errors = []
        request_counts = Counter()

        def inspect_request(route):
            request = route.request
            address = urlsplit(request.url)
            if (f"{address.scheme}://{address.netloc}" != origin or request.method != "GET"
                    or request.post_data is not None or address.query or address.path.startswith("/api/")):
                request_events.append((request.method, request.url))
                route.abort()
                return
            request_counts[address.path] += 1
            route.continue_()

        context.route("**/*", inspect_request)
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(error.stack or str(error)))
        page.set_default_timeout(15000)
        page.goto(review_url)
        if engine_only:
            small_ms = raw_probe(page, fixture, parsed)
            large_ms = raw_probe(page, large, parsed_large)
            assert not request_events and not errors, (request_events, errors)
            assert any(url.endswith(".wasm") for url in request_counts), request_counts
            return {
                "browser": channel, "version": browser.version,
                "small": {"entities": len(parsed["entities"]), **desktop_small,
                          "browser_extract_ms": small_ms},
                "large": {"entities": len(parsed_large["entities"]), **desktop_large,
                          "browser_extract_ms": large_ms},
            }
        expect(page.locator("#choose")).to_be_visible()
        expect(page.locator(".workflow li")).to_have_count(3)
        expect(page.locator("#project")).to_be_hidden()
        header_checks = tools_layout(page, "browser", channel, screenshots)
        if review_address.hostname == "127.0.0.1":
            with serve(ROOT / "mvp" / "www") as (desktop_url, _):
                desktop_page = browser.new_page()
                desktop_page.goto(desktop_url)
                header_checks.extend(tools_layout(desktop_page, "desktop", channel, screenshots))
                desktop_page.close()
        await_fonts = page.evaluate("""async () => {
            await document.fonts.ready;
            return document.fonts.check('700 17px Pretendard');
        }""")
        assert await_fonts, "The product typeface did not load"
        page.locator("#tools > summary").click()
        for mode in ("dark", "light"):
            page.locator(f'[data-theme-set="{mode}"]').click()
            expect(page.locator("html")).to_have_attribute("data-theme", mode)
            button_color = "rgb(124, 134, 232)" if mode == "dark" else "rgb(85, 97, 204)"
            expect(page.locator("#choose")).to_have_css("background-color", button_color)
        page.locator('[data-theme-set="auto"]').click()
        for scheme in ("dark", "light"):
            page.emulate_media(color_scheme=scheme)
            expect(page.locator("html")).to_have_attribute("data-theme", scheme)
        page.locator("#tools > summary").click()
        start = perf_counter()
        page.locator("#drawing").set_input_files(fixture)
        expect(page.locator("#source")).to_have_text(fixture.name, timeout=120000)
        expect(page.locator("#rows")).to_contain_text("시험 철거", timeout=30000)
        initial_open_ms = milliseconds(start)
        canvas = page.locator("#cad")
        ledger = page.locator(".quantity-sheet")
        left, right = canvas.bounding_box(), ledger.bounding_box()
        assert left and right and left["x"] + left["width"] <= right["x"], "Expected drawing beside ledger"
        page.locator("#layoutMode").click()
        expect(page.locator("#layoutMode")).to_have_attribute("aria-pressed", "true")
        page.locator("#jumpRows").click()
        expect(page.locator("#quantityList")).to_be_focused()
        expect(ledger).to_be_visible()
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.set_viewport_size({"width": 1280, "height": 720})
        expect(page.locator("#export")).to_be_disabled()
        assert page.locator("#objects input").count() == len(parsed["entities"])
        row = page.locator("#rows .row").filter(has_text="시험 철거")
        row.click()
        capture(page, screenshots, f"{channel}-drawing-evidence")
        page.locator("#jumpManual").click()
        expect(page.locator("#objects input:checked")).to_have_count(1)
        page.locator("#clear").click()
        scope, methods = proposals(page, rectangle, screenshots if channel == "chrome" else None)

        # Approvals and file generation continue after connectivity is removed.
        context.set_offline(True)
        for item in ("시험 철거", "선형 길이", "=1+1"):
            row = page.locator("#rows .row").filter(has_text=item)
            row.click()
            page.locator("#approve").click()
            expect(row.locator('.tag[data-status="approved"]')).to_be_visible()
        xlsx = export(page, temp / f"{channel}.xlsx", "#export")
        browser_rows = excel_rows(xlsx)
        workbook_differences = compare_desktop_workbook(store, fixture, rectangle, scope, methods, browser_rows)
        page.locator("#tools > summary").click()
        backup = export(page, temp / f"{channel}.json", "#backup")
        snapshot = json.loads(backup.read_bytes())
        assert snapshot["drawing"]["source"]["sha256"].lower() == parsed["source"]["sha256"].lower()
        assert Counter(row["status"] for row in snapshot["rows"]) == {"approved": 3, "proposed": 1}
        context.set_offline(False)

        page.reload()
        expect(page.locator("#source")).to_have_text(fixture.name)
        expect(page.locator('#rows .tag[data-status="approved"]')).to_have_count(3)
        page.locator("#drawing").set_input_files(fixture)
        expect(page.locator("#status")).to_contain_text("기존 검토 상태")
        expect(page.locator('#rows .tag[data-status="approved"]')).to_have_count(3)
        page.locator("#drawing").set_input_files(large)
        page.locator("#cancel").click()
        expect(page.locator("#status")).to_contain_text("취소했습니다")
        expect(page.locator('#rows .tag[data-status="approved"]')).to_have_count(3)
        page.locator("#drawing").set_input_files(other)
        expect(page.locator("#rows")).to_contain_text("11")
        expect(page.locator("#export")).to_be_disabled()
        page.locator("#drawing").set_input_files({"name": "invalid.dwg", "mimeType": "application/octet-stream",
                                                 "buffer": b"not a DWG"})
        expect(page.locator("#status")).to_contain_text("읽을 수 없습니다")
        page.locator("#status").scroll_into_view_if_needed()
        capture(page, screenshots, f"{channel}-invalid-drawing")
        expect(page.locator("#rows")).to_contain_text("11")
        invalid_backup = temp / "invalid.json"
        invalid_backup.write_text("{}")
        page.locator("#restore").set_input_files(invalid_backup)
        expect(page.locator("#status")).to_contain_text("백업을 복원할 수 없습니다")
        expect(page.locator("#rows")).to_contain_text("11")
        page.locator("#drawing").set_input_files(fixture)
        expect(page.locator('#rows .tag[data-status="approved"]')).to_have_count(3)

        restored = browser.new_context(accept_downloads=True, service_workers="block")
        restored.route("**/*", inspect_request)
        empty = restored.new_page()
        empty.on("pageerror", lambda error: errors.append(error.stack or str(error)))
        empty.goto(review_url)
        expect(empty.locator("#project")).to_be_hidden()
        empty.locator("#restore").set_input_files(backup)
        expect(empty.locator('#rows .tag[data-status="approved"]')).to_have_count(3)
        restored_xlsx = export(empty, temp / f"{channel}-restored.xlsx", "#export")
        assert excel_rows(restored_xlsx) == browser_rows
        undone = empty.locator("#rows .row").filter(has_text="선형 길이")
        undone.click()
        empty.locator("#undo").click()
        expect(empty.locator("#approve")).to_be_visible()
        undone_xlsx = export(empty, temp / f"{channel}-undone.xlsx", "#export")
        assert len(excel_rows(undone_xlsx)) == len(browser_rows) - 1
        restored.close()

        small_ms = raw_probe(page, fixture, parsed)
        large_ms = raw_probe(page, large, parsed_large)
        large_metrics = large_open(browser, context, page, large)
        mobile_manual_review(page, manual, screenshots if channel == "chrome" else None)
        assert not request_events, request_events
        assert not errors, errors
        assert any(url.endswith(".wasm") for url in request_counts), request_counts
        return {
            "browser": channel, "version": browser.version,
            "small": {"bytes": fixture.stat().st_size, "entities": len(parsed["entities"]),
                      **desktop_small, "browser_extract_ms": small_ms,
                      "open_ui_ms": initial_open_ms},
            "large": {"bytes": large.stat().st_size, "entities": len(parsed_large["entities"]),
                      **desktop_large, "browser_extract_ms": large_ms,
                      **large_metrics},
            "approved_rows": len(browser_rows) - 1,
            "tools_layout_checks": header_checks,
            "excel_columns_different_from_desktop_by_item": workbook_differences,
            "static_asset_requests": sum(request_counts.values()),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", action="append", choices=("chrome", "msedge"))
    parser.add_argument("--url", help="Full HTTPS URL of the deployed browser review page, such as https://host/browser/")
    parser.add_argument("--engine-only", action="store_true", help="Compare raw extraction without review UI checks")
    parser.add_argument("--large-lines", type=int, default=20000)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--screenshots", type=Path, help="Save review screenshots from the synthetic test flow")
    options = parser.parse_args()
    if options.screenshots:
        options.screenshots.mkdir(parents=True, exist_ok=True)
    hosting = nullcontext((options.url, [])) if options.url else serve()
    with tempfile.TemporaryDirectory(prefix="takeoff-browser-test-") as directory, hosting as host, sync_playwright() as pw:
        temp = Path(directory)
        drawings = fixtures(temp, options.large_lines)
        extractor = build_extractor()
        desktop = [desktop_extract(extractor, drawing) for drawing in drawings]
        store = Projects(temp / "desktop-state", extractor)
        url, requests = host
        review_url = url if options.url else urljoin(url, "/browser/")
        results = [run_channel(pw, channel, review_url, temp, drawings, desktop, store, options.engine_only, options.screenshots)
                   for channel in options.channel or ("chrome", "msedge")]
        assert all(method == "GET" and not urlsplit(path).query and not path.startswith("/api/")
                   for method, path in requests), requests
        report = json.dumps({"machine": machine(), "browsers": results}, ensure_ascii=False, indent=2)
        if options.output:
            options.output.write_text(report + "\n", encoding="utf-8")
        print(report)


if __name__ == "__main__":
    main()
