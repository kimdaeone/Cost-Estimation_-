"""Check the packaged Windows review, pricing and export UI using an isolated project."""
import argparse
import json
import subprocess
import tempfile
import time
from pathlib import Path

from openpyxl import load_workbook
from playwright.sync_api import expect, sync_playwright

from synthetic_drawing import create_drawing


def check_layout(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), page.url


def save_book(page, button, path):
    page.locator("#openExport").click()
    expect(page.locator("#exportDialog")).to_be_visible()
    with page.expect_download() as event:
        page.locator(button).click()
    event.value.save_as(path)
    return load_workbook(path, read_only=True, data_only=True)


def audit(page, base, temp, mobile):
    project_folder = temp / "선택한 작업 폴더"
    project_folder.mkdir()
    drawing = create_drawing(temp, "독립 시험 도면.dwg")
    page.goto(base)
    expect(page.locator("#choose")).to_be_visible()
    page.locator("#tools > summary").click()
    page.locator('[data-theme-set="dark"]').click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.locator('[data-theme-set="light"]').click()
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    page.locator("#tools > summary").click()
    page.locator("#workFolderOpen").click()
    path = page.locator("#workFolderInput")
    expect(path).not_to_have_value("")
    expect(path).to_be_focused()
    path.fill(str(project_folder / "없는 폴더"))
    page.locator("#workFolderApply").click()
    expect(page.locator("#workFolderFeedback")).not_to_be_empty()
    path.fill(str(project_folder))
    page.locator("#workFolderApply").click()
    expect(page.locator("#workFolderCurrent")).to_contain_text(str(project_folder))
    check_layout(page)
    with page.expect_file_chooser() as chooser:
        page.locator("#choose").click()
    chooser.value.set_files(drawing)
    expect(page.locator("#drawing")).to_have_text(drawing.name, timeout=120000)
    page.locator("#rows .row").first.click()
    expect(page.locator("#quantity")).to_contain_text("7")
    page.locator("#objectDetails > summary").click()
    expect(page.locator("#objectFacts")).not_to_be_empty()
    page.locator("#layoutMode").click()
    expect(page.locator("#layoutMode")).to_have_attribute("aria-pressed", "true")
    page.locator("#layoutMode").click()
    page.locator("#openExport").click()
    expect(page.locator("#saveApproved")).to_be_disabled()
    page.keyboard.press("Escape")
    expect(page.locator("#openExport")).to_be_focused()
    page.locator("#approve").click()
    expect(page.locator("#state")).to_contain_text("승인")
    page.locator("#quantityTab").focus()
    page.keyboard.press("ArrowRight")
    expect(page.locator("#compositionTab")).to_be_focused()
    page.locator("#addResource").click()
    page.locator(".resource-name").fill("시험 자재")
    page.locator(".resource-unit").fill("개")
    page.locator(".resource-usage").fill("2")
    page.locator("#pricesTab").click()
    page.locator(".resource-price-mode").select_option("compare")
    page.get_by_role("button", name="비교 견적 추가").click()
    expect(page.locator(".resource-offer-source").nth(1)).to_be_focused()
    page.get_by_role("button", name="견적 삭제").last.click()
    expect(page.locator('input[name="offer-0"]').first).to_be_focused()
    page.locator(".resource-price-mode").select_option("quote")
    expect(page.locator(".resource-price-mode")).to_be_focused()
    page.locator(".resource-quote-amount").fill("3000")
    page.locator(".resource-quote-quantity").fill("3")
    page.locator(".resource-source").fill("독립 시험 견적")
    page.locator("#savePrices").click()
    expect(page.locator("#costSummary")).to_contain_text("14,000")
    check_layout(page)
    page.locator("#jumpRows").click()
    expect(page.locator("#quantityTab")).to_have_attribute("aria-selected", "true")
    approved = save_book(page, "#saveApproved", temp / "approved.xlsx")
    try:
        assert list(approved.active.values)[1][4:6] == (7, "개소")
    finally:
        approved.close()
    estimate = save_book(page, "#estimateDownload", temp / "estimate.xlsx")
    try:
        assert len(estimate.sheetnames) == 4, estimate.sheetnames
        assert any(14000 in row for row in estimate["내역서"].values)
    finally:
        estimate.close()
    page.reload()
    expect(page.locator("#state")).to_contain_text("승인")
    check_layout(page)
    # A user may leave the review controls while the save is still in flight.
    pending = []
    page.route("**/review", lambda route: pending.append(route))
    with page.expect_request(lambda req: req.method == "PUT" and req.url.endswith("/review")):
        page.locator("#undo").click()
    page.locator("#quantityTab").focus()
    pending[0].continue_()
    expect(page.locator("#state")).to_contain_text("제안")
    page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
    expect(page.locator("#quantityTab")).to_be_focused()
    print(f"Passed {'mobile' if mobile else 'desktop'} review, workspace, pricing and Excel")


def run(edition):
    with sync_playwright() as pw, pw.chromium.launch(channel="chrome") as browser:
        for width in (1440, 390):
            with tempfile.TemporaryDirectory(prefix="takeoff-desktop-ui-") as folder:
                # Windows can return a short TEMP alias. The app displays its resolved path.
                temp = Path(folder).resolve()
                state = temp / "state"
                proc = subprocess.Popen([edition / "TakeoffApp.exe", "--no-browser", "--port", "0",
                                         "--data-dir", state])
                try:
                    record = state / ".active.json"
                    deadline = time.monotonic() + 45
                    while not record.exists() and proc.poll() is None and time.monotonic() < deadline:
                        time.sleep(.1)
                    info = json.loads(record.read_bytes())
                    assert info["pid"] == proc.pid
                    context = browser.new_context(viewport={"width": width, "height": 900}, accept_downloads=True)
                    try:
                        page = context.new_page()
                        page.set_default_timeout(8000)
                        errors = []
                        page.on("pageerror", lambda error: errors.append(str(error)))
                        audit(page, info["url"], temp, width < 800)
                        assert not errors, errors
                    finally:
                        context.close()
                finally:
                    proc.terminate()
                    proc.wait(timeout=15)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("edition", type=Path)
    run(parser.parse_args().edition.resolve())
