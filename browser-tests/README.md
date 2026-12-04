# Browser review checks

Use .NET 9, Python with Playwright and openpyxl, and installed Chrome and Edge. The runner starts both browser channels with temporary profiles and generates its own DWGs.

```powershell
python -m pip install playwright openpyxl psutil
dotnet publish browser-engine/BrowserEngine.csproj -c Release
python -X utf8 browser-tests/check_review.py --output browser-results.json
```

Use `--url https://example.com/browser/` to test a deployed static review page, `--channel chrome` or `--channel msedge` to select one browser, and `--engine-only` to compare raw extraction before running the review flow. The local run serves `web/` through a static loopback handler. Desktop comparisons use the repository extractor and an isolated temporary working folder.

The full check compares raw extraction and approved workbook values against the desktop, measures DWG open and extraction time, exercises manual count, length and area, checks approval and download with the browser offline, verifies reload and backup restoration, and checks for document transfer or API requests. The first UI open includes cold WASM initialization and rendering. The extraction measurements record the timed engine call. A fresh engine-only run initializes WASM on the small file before processing the larger file. The default large fixture adds 20,000 simple straight lines.

The large UI open records the longest interval between animation-frame callbacks and the count of intervals exceeding 50 ms in a headless foreground tab. The report includes page JavaScript heap usage before and after the open. This heap metric covers the page target and excludes the WASM worker and its linear memory. The report also samples the sum of resident working sets for the isolated browser process tree every 25 ms, including the worker, rendering processes, and other Chromium services. Shared memory can appear in multiple working sets. The reported peak is the largest sampled value. These measurements use the warmed browser from the preceding extraction checks.

The desktop RSS sample measures the standalone extractor process tree. It excludes the desktop launcher and UI.

The layout checks open the tools panel with the keyboard at six viewport sizes in both themes. They check panel bounds, header height, vertical alignment, main content position, Escape focus restoration, Tab dismissal and outside clicks. The 1152 × 720 viewport tests the layout width of a 1440 × 900 window at 125% zoom. Local runs also test the Windows app's original HTML. The mobile review opens a synthetic drawing with zero automatic candidates, adds a manual quantity, and approves it. Use `--screenshots <directory>` to retain images from the synthetic flow.
