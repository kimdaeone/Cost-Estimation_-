import { extract, stopEngine } from "./engine.js";
import { measure, quantityText, suggestedUnit } from "./measure.js";
import { approvedWorkbook } from "./workbook.js";

const el = id => document.getElementById(id);
function message(text, error = false) {
  el("feedback").classList.toggle("error", error);
  el("status").textContent = text;
}
const canvas = el("cad");
const ctx = canvas.getContext("2d");
const form = el("measure");
const field = name => form.elements.namedItem(name);
const drawn = new Map();
const selection = new Set();
const camera = { zoom: 1, x: 0, y: 0 };
let bounds;
let project;
let selectedRow;
let operation = 0;
let saveRevision = 0;
let drawingInProgress = false;

const db = new Promise((resolve, reject) => {
  const request = indexedDB.open("building-takeoff-browser", 1);
  request.onupgradeneeded = () => request.result.createObjectStore("workspace");
  request.onerror = () => reject(request.error);
  request.onsuccess = () => resolve(request.result);
});

async function storage(mode, value, digest) {
  const database = await db;
  return new Promise((resolve, reject) => {
    const transaction = database.transaction("workspace", mode);
    const store = transaction.objectStore("workspace");
    let request;
    if (mode === "readwrite") {
      const key = "drawing:" + value.drawing.source.sha256.toUpperCase();
      request = store.put(value, key);
      store.put(key, "current");
    } else if (digest) {
      request = store.get("drawing:" + digest.toUpperCase());
    } else {
      const pointer = store.get("current");
      pointer.onsuccess = () => {
        if (typeof pointer.result === "string") request = store.get(pointer.result);
        else request = pointer;
      };
    }
    transaction.oncomplete = () => resolve(request?.result);
    transaction.onabort = () => reject(transaction.error);
  });
}

function storageFailure() {
  message("브라우저에 저장할 수 없습니다. 도구에서 프로젝트 백업을 선택하세요.", true);
}

async function persist(text) {
  const revision = ++saveRevision;
  message(text);
  try {
    await storage("readwrite", project);
  } catch {
    if (revision === saveRevision) storageFailure();
  }
}

function validEntity(entity) {
  return entity && typeof entity.handle === "string" && typeof entity.type === "string" &&
    typeof entity.layer === "string" && Array.isArray(entity.points) &&
    entity.points.every(point => Array.isArray(point) && point.length === 2 && point.every(Number.isFinite));
}

function validate(candidate) {
  const drawing = candidate?.drawing;
  if (candidate?.version !== 1 || !drawing?.source || typeof drawing.source.fileName !== "string" ||
      !/^[a-f0-9]{64}$/i.test(drawing.source.sha256) || !Array.isArray(drawing.entities) ||
      !drawing.entities.every(validEntity) || !Array.isArray(candidate.rows) ||
      ![drawing.warnings, drawing.externalReferences, drawing.notifications, drawing.pendingItems]
        .every(entries => entries === undefined || (Array.isArray(entries) && entries.every(entry => entry != null)))) {
    throw new Error("프로젝트 백업 형식을 확인하세요.");
  }
  const handles = new Set(drawing.entities.map(entity => entity.handle));
  const ids = new Set();
  for (const row of candidate.rows) {
    if (!row || typeof row.id !== "string" || ids.has(row.id) ||
        ![row.item, row.scope, row.unit, row.formula].every(value => typeof value === "string") ||
        !Number.isFinite(row.quantity) || row.quantity <= 0 ||
        !["proposed", "approved", "rejected"].includes(row.status) ||
        !Array.isArray(row.handles) || !row.handles.length || !row.handles.every(handle => handles.has(handle))) {
      throw new Error("검토 행의 수량, 상태 또는 근거 객체를 확인하세요.");
    }
    ids.add(row.id);
  }
  return candidate;
}

function make(tag, value) {
  const node = document.createElement(tag);
  if (value != null) node.textContent = value;
  return node;
}

function button(label, action) {
  const node = make("button", label);
  node.addEventListener("click", action);
  return node;
}

function resizeDrawing() {
  if (el("project").hidden) return;
  const { width, height } = canvas.getBoundingClientRect();
  const density = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * density);
  canvas.height = Math.round(height * density);
  draw();
}

function view() {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  const { left, right, bottom, top } = bounds;
  const scale = Math.min((width - 36) / (right - left || 1), (height - 36) / (top - bottom || 1)) * camera.zoom;
  const x = left / 2 + right / 2, y = bottom / 2 + top / 2;
  return ([px, py]) => [(px - x) * scale + width / 2 + camera.x, (y - py) * scale + height / 2 + camera.y];
}

function draw() {
  ctx.setTransform(canvas.width / (canvas.clientWidth || 1), 0, 0, canvas.height / (canvas.clientHeight || 1), 0, 0);
  ctx.clearRect(0, 0, canvas.clientWidth, canvas.clientHeight);
  if (!bounds) return;
  const at = view();
  ctx.font = "12px system-ui";
  for (const entity of drawn.values()) {
    if (!selection.has(entity.handle)) paint(entity, at, false);
  }
  for (const handle of selection) {
    const entity = drawn.get(handle);
    if (entity) paint(entity, at, true);
  }
}

function paint(entity, at, active) {
  const { points } = entity;
  const [x, y] = at(points[0]);
  ctx.strokeStyle = active ? "#ffdb76" : "#8ba7af";
  ctx.fillStyle = ctx.strokeStyle;
  ctx.lineWidth = active ? 2.8 : 0.8;
  if (points.length === 1) {
    if (active) {
      ctx.beginPath();
      ctx.arc(x, y, 6, 0, Math.PI * 2);
      ctx.stroke();
    } else if (!entity.text) {
      ctx.fillRect(x - 2, y - 2, 4, 4);
    }
    if (typeof entity.text === "string") {
      ctx.font = active ? "bold 15px sans-serif" : "12px sans-serif";
      ctx.fillStyle = active ? "#ffe6a3" : "#c4d5d9";
      const label = entity.text.slice(0, 90);
      if (active) {
        ctx.strokeStyle = "#19333b";
        ctx.lineWidth = 4;
        ctx.strokeText(label, x + 8, y - 8);
      }
      ctx.fillText(label, x + (active ? 8 : 0), y - (active ? 8 : 0));
    }
    return;
  }
  ctx.beginPath();
  ctx.moveTo(x, y);
  for (let i = 1; i < points.length; i++) ctx.lineTo(...at(points[i]));
  ctx.stroke();
}

function refit() {
  Object.assign(camera, { zoom: 1, x: 0, y: 0 });
  draw();
}

function pointsBound(entities = drawn.values()) {
  let left = Infinity, bottom = Infinity, right = -Infinity, top = -Infinity;
  for (const { points } of entities) {
    for (const [x, y] of points) {
      left = Math.min(left, x);
      right = Math.max(right, x);
      bottom = Math.min(bottom, y);
      top = Math.max(top, y);
    }
  }
  return Number.isFinite(left) ? { left, right, bottom, top } : null;
}

function renderObjects() {
  const query = el("search").value.trim().toLocaleLowerCase();
  const fragment = document.createDocumentFragment();
  let matches = 0;
  for (const { handle, layer, type, text, blockName } of drawn.values()) {
    const label = [handle, type, layer, blockName, text].filter(Boolean).join(" · ");
    if (query && !label.toLocaleLowerCase().includes(query)) continue;
    matches++;
    if (matches > 200) continue;
    const entry = make("li");
    const control = make("label");
    const checkbox = make("input");
    checkbox.type = "checkbox";
    checkbox.value = handle;
    checkbox.checked = selection.has(handle);
    control.append(checkbox, " " + label);
    entry.append(control);
    fragment.append(entry);
  }
  if (!matches) fragment.append(make("li", "표시할 객체가 없습니다."));
  if (matches > 200) fragment.append(make("li", `검색 결과 ${matches.toLocaleString()}개 중 200개 표시`));
  el("objects").replaceChildren(fragment);
}

function renderSelection() {
  el("selection").textContent = "선택 " + selection.size.toLocaleString() + "개";
  el("clear").disabled = !selection.size;
  for (const checkbox of el("objects").querySelectorAll("input")) checkbox.checked = selection.has(checkbox.value);
  draw();
}

function toggle(handle) {
  detachRow();
  if (selection.has(handle)) selection.delete(handle);
  else selection.add(handle);
  renderSelection();
}

// Manual selection and an approved row must never point at different evidence.
function detachRow() {
  if (!selectedRow) return;
  selectedRow = undefined;
  el("rows").querySelector('[aria-pressed="true"]')?.setAttribute("aria-pressed", "false");
  renderEvidence();
}

const statusText = { approved: "승인", proposed: "제안", rejected: "반려" };

function renderEvidence() {
  el("evidence").hidden = !selectedRow;
  el("viewMode").disabled = !selectedRow;
  if (!selectedRow) return;
  const row = selectedRow;
  el("item").textContent = row.item;
  el("quantity").textContent = quantityText(row.quantity) + " " + row.unit;
  el("state").textContent = statusText[row.status];
  el("state").dataset.status = row.status;
  const facts = document.createDocumentFragment();
  for (const [label, value] of [["산식", row.formula], ["규격", row.spec], ["산출 범위", row.scope], ["검토 사항", row.note]]) {
    if (value) facts.append(make("dt", label), make("dd", value));
  }
  el("facts").replaceChildren(facts);
  el("objectFacts").textContent = row.handles.join(", ");
  el("approve").hidden = row.status === "approved";
  el("undo").hidden = row.status !== "approved";
}

function focusEvidence() {
  if (!selectedRow) return;
  const evidence = selectedRow.handles.map(handle => drawn.get(handle)).filter(Boolean);
  const extent = pointsBound(evidence);
  if (!extent) return;
  const width = extent.right - extent.left, height = extent.top - extent.bottom;
  const padding = (width || height) ? Math.max(width, height) * 0.2 : 50;
  bounds = { left: extent.left - padding, right: extent.right + padding,
    bottom: extent.bottom - padding, top: extent.top + padding };
  refit();
}

function selectRow(row, focus) {
  selectedRow = row;
  selection.clear();
  if (row) for (const handle of row.handles) if (drawn.has(handle)) selection.add(handle);
  for (const node of el("rows").children) node.setAttribute("aria-pressed", String(node.dataset.rowId === row?.id));
  renderEvidence();
  renderSelection();
  if (focus) focusEvidence();
}

function renderRows() {
  const fragment = document.createDocumentFragment();
  let approved = 0;
  for (const row of project.rows) {
    if (row.status === "approved") approved++;
    const entry = button("", () => selectRow(row, true));
    entry.className = "row";
    entry.dataset.rowId = row.id;
    entry.setAttribute("aria-pressed", String(row === selectedRow));
    const description = make("span");
    description.className = "quantity-description";
    description.append(make("b", [row.item, row.spec].filter(Boolean).join(" · ")), make("small", row.scope));
    const quantity = make("span", quantityText(row.quantity));
    quantity.className = "quantity-number";
    const state = make("span", statusText[row.status]);
    state.className = "tag";
    state.dataset.status = row.status;
    entry.append(description, quantity, make("span", row.unit), state);
    fragment.append(entry);
  }
  el("rows").replaceChildren(fragment);
  el("row-count").textContent = `승인 ${approved}개 / 전체 ${project.rows.length}개`;
  el("emptyQuantity").hidden = project.rows.length > 0;
  el("export").disabled = approved === 0;
  el("export-help").hidden = approved > 0;
  renderEvidence();
}

function setApproval(approved) {
  if (!selectedRow) return;
  selectedRow.status = approved ? "approved" : "proposed";
  if (approved) selectedRow.lastApprovalVersion = "browser-preview-1";
  else delete selectedRow.lastApprovalVersion;
  renderRows();
  el(approved ? "undo" : "approve").focus({preventScroll:true});
  void persist(approved ? "검토한 수량을 승인했습니다." : "승인을 취소했습니다.");
}
el("approve").onclick = () => setApproval(true);
el("undo").onclick = () => setApproval(false);

function openProject(candidate, focusTitle = true) {
  project = candidate;
  selectedRow = undefined;
  el("welcome").hidden = el("upload").hidden = true;
  setMapOnly(false);
  el("manual").open = false;
  drawn.clear();
  selection.clear();
  for (const entity of candidate.drawing.entities) {
    if (entity.visible !== false && entity.points.length) drawn.set(entity.handle, entity);
  }
  bounds = pointsBound();
  const { fileName, version, units } = candidate.drawing.source;
  el("source").textContent = fileName;
  el("metadata").textContent = [version, units || "도면 단위 확인 필요", `표시 객체 ${drawn.size.toLocaleString()}개`].filter(Boolean).join(" · ");
  const warnings = (candidate.drawing.warnings || []).slice();
  if (!suggestedUnit(units)) warnings.push("DWG 단위를 확인할 수 없습니다. 길이와 면적을 계산하려면 도면에서 확인한 단위를 지정하세요.");
  for (const [type, count] of Object.entries(candidate.drawing.unsupported || {})) warnings.push(`미리보기 생략 · ${type} ${count}개`);
  for (const entry of candidate.drawing.externalReferences || []) warnings.push("외부참조 · " + entry.name);
  for (const entry of candidate.drawing.pendingItems || []) warnings.push([entry.item, entry.scope, entry.reason, entry.handles?.join(", ")].filter(Boolean).join(" · "));
  for (const entry of candidate.drawing.notifications || []) warnings.push([entry.type, entry.message].filter(Boolean).join(" · "));
  el("notices").hidden = !warnings.length;
  el("notices").open = false;
  el("notice-heading").textContent = `판독 알림 및 확인 사항 ${warnings.length.toLocaleString()}건`;
  el("warnings").replaceChildren(...warnings.slice(0, 200).map(warning => make("li", warning)));
  if (warnings.length > 200) el("warnings").append(make("li", "전체 판독 알림은 프로젝트 백업에서 확인할 수 있습니다."));
  form.reset();
  el("measure-error").textContent = "";
  el("measure-result").textContent = "";
  el("search").value = "";
  el("dimensions").hidden = true;
  el("project").hidden = false;
  el("backup").disabled = false;
  refit();
  renderObjects();
  resizeDrawing();
  renderSelection();
  renderRows();
  selectRow(project.rows[0], false);
  if (focusTitle) el("source").focus();
}

function overlap(row, prior) {
  if (prior.method !== row.method) return false;
  const shared = row.handles.some(handle => prior.handles.includes(handle));
  if (row.method === "straight-length") return shared;
  if (prior.item !== row.item || prior.scope !== row.scope) return false;
  return shared || (row.method === "boundary-area" && prior.boundaryKey === row.boundaryKey && prior.boundaryZ === row.boundaryZ);
}

form.addEventListener("submit", async event => {
  event.preventDefault();
  const owner = project;
  const item = field("item").value.trim();
  const spec = field("spec").value.trim();
  const scope = field("scope").value.trim();
  const handles = [...selection];
  const submit = form.querySelector("button[type=submit]");
  if (submit.disabled) return;
  submit.disabled = true;
  el("measure-error").textContent = "";
  el("measure-result").textContent = "";
  try {
    if (!item || !scope) throw new Error("품목과 도면 위치를 입력하세요.");
    const result = await measure(handles.map(handle => drawn.get(handle)), field("method").value,
      field("unit").value, scope, field("confirmed").checked);
    if (owner !== project) return;
    const row = { ...result, item, spec, scope, handles, status: "proposed", id: crypto.randomUUID() };
    if (project.rows.some(prior => overlap(row, prior))) throw new Error("이미 선택한 근거가 기존 산출 행에 있습니다.");
    project.rows.push(row);
    renderRows();
    selectRow(row, false);
    el("measure-result").textContent = `${item} · ${quantityText(row.quantity)} ${row.unit} 제안을 추가했습니다.`;
    void persist("물량 제안을 추가했습니다.");
  } catch (error) {
    if (owner === project) el("measure-error").textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});

field("method").addEventListener("change", () => {
  el("dimensions").hidden = field("method").value === "count";
  field("unit").value ||= suggestedUnit(project.drawing.source.units);
  field("confirmed").checked = false;
});
el("objects").addEventListener("change", event => {
  if (event.target.matches("input[type=checkbox]")) toggle(event.target.value);
});
el("search").addEventListener("input", renderObjects);
el("clear").addEventListener("click", () => {
  detachRow();
  selection.clear();
  renderSelection();
});
function setMapOnly(wide) {
  el("workspace").classList.toggle("map-only", wide);
  el("layoutMode").setAttribute("aria-pressed", String(wide));
  el("layoutMode").textContent = wide ? "도면·물량 나란히 보기" : "도면 전체 화면";
}
el("layoutMode").onclick = () => setMapOnly(el("layoutMode").getAttribute("aria-pressed") !== "true");
el("viewMode").onclick = () => selectRow(selectedRow, true);
el("fit").onclick = () => { bounds = pointsBound(); refit(); };
function openManual() {
  setMapOnly(false);
  el("manual").open = true;
  el("manual").scrollIntoView({block:"start"});
  el("search").focus({preventScroll:true});
}
el("startManual").onclick = openManual;
el("jumpManual").onclick = event => { event.preventDefault(); openManual(); };
el("jumpRows").onclick = event => {
  event.preventDefault();
  setMapOnly(false);
  el("quantityList").focus();
  el("quantityList").scrollIntoView({block:"start"});
};
el("choose").onclick = el("replace").onclick = () => el("drawing").click();
el("restore-button").onclick = () => el("restore").click();
function zoom(factor) {
  camera.zoom = Math.max(0.25, Math.min(128, camera.zoom * factor));
  draw();
}
el("zoom-in").addEventListener("click", () => zoom(1.5));
el("zoom-out").addEventListener("click", () => zoom(1 / 1.5));
canvas.addEventListener("wheel", event => {
  event.preventDefault();
  zoom(event.deltaY < 0 ? 1.15 : 1 / 1.15);
}, { passive: false });
canvas.addEventListener("keydown", event => {
  const movement = { ArrowLeft:[40,0], ArrowRight:[-40,0], ArrowUp:[0,40], ArrowDown:[0,-40] }[event.key];
  if (!movement) return;
  event.preventDefault();
  camera.x += movement[0];
  camera.y += movement[1];
  draw();
});
let drag;
canvas.addEventListener("pointerdown", event => {
  canvas.setPointerCapture(event.pointerId);
  drag = { x: event.clientX, y: event.clientY, left: camera.x, top: camera.y, moved: false };
});
canvas.addEventListener("pointermove", event => {
  if (!drag) return;
  const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
  if (Math.hypot(dx, dy) > 3) drag.moved = true;
  if (!drag.moved) return;
  camera.x = drag.left + dx;
  camera.y = drag.top + dy;
  draw();
});
canvas.addEventListener("pointercancel", () => { drag = undefined; });
canvas.addEventListener("pointerup", event => {
  const previous = drag;
  drag = undefined;
  if (!bounds || !previous || previous.moved) return;
  const box = canvas.getBoundingClientRect();
  const x = event.clientX - box.left, y = event.clientY - box.top;
  const at = view();
  let closest = 9, handle;
  for (const entity of drawn.values()) {
    let [ax, ay] = at(entity.points[0]);
    for (let index = 0; index < entity.points.length; index++) {
      const [bx, by] = at(entity.points[index]);
      const dx = bx - ax, dy = by - ay;
      const fraction = Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy || 1)));
      const distance = Math.hypot(x - ax - fraction * dx, y - ay - fraction * dy);
      if (distance < closest) {
        closest = distance;
        handle = entity.handle;
      }
      ax = bx;
      ay = by;
    }
  }
  if (handle) toggle(handle);
});
new ResizeObserver(resizeDrawing).observe(canvas);

function busy(value) {
  drawingInProgress = value;
  el("cancel").hidden = !value;
}
el("cancel").addEventListener("click", () => {
  operation++;
  busy(false);
  stopEngine();
  message("도면 판독을 취소했습니다.");
});
el("drawing").addEventListener("change", async event => {
  const [file] = event.target.files;
  event.target.value = "";
  if (!file) return;
  if (!/\.dwg$/i.test(file.name)) {
    message("DWG 파일을 선택하세요.", true);
    return;
  }
  const request = ++operation;
  if (drawingInProgress) stopEngine();
  busy(true);
  message(file.name + " 판독 중…");
  try {
    const drawing = await extract(file);
    if (request !== operation) return;
    if (drawing.source?.sha256.toUpperCase() === project?.drawing.source.sha256.toUpperCase()) {
      message("같은 도면의 기존 검토 상태를 열었습니다.");
      return;
    }
    const saved = await storage("readonly", undefined, drawing.source?.sha256).catch(() => undefined);
    if (request !== operation) return;
    if (saved) {
      openProject(validate(saved));
      void persist("이 도면의 기존 검토 상태를 열었습니다.");
      return;
    }
    const rows = (drawing.rows || []).map(row => ({ ...row, status: "proposed" }));
    openProject(validate({ version: 1, drawing, rows }));
    void persist("도면을 열었습니다.");
  } catch (error) {
    if (request === operation) message("도면을 읽을 수 없습니다. " + error.message + " 다른 DWG를 선택하거나 도구에서 Windows 실행기를 다운로드하세요.", true);
  } finally {
    if (request === operation) busy(false);
  }
});

function download(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = make("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

function filename(extension) {
  return project.drawing.source.fileName.replace(/\.dwg$/i, "") + extension;
}

el("backup").addEventListener("click", () => {
  download(new Blob([JSON.stringify(project)], { type: "application/json" }), filename(".takeoff.json"));
  message("프로젝트 백업을 다운로드했습니다.");
});
el("restore").addEventListener("change", async event => {
  const [file] = event.target.files;
  event.target.value = "";
  if (!file) return;
  const request = ++operation;
  if (drawingInProgress) stopEngine();
  busy(false);
  try {
    const restored = validate(JSON.parse(await file.text()));
    if (request !== operation) return;
    openProject(restored);
    void persist("백업에서 검토 상태를 복원했습니다.");
  } catch (error) {
    if (request === operation) message("백업을 복원할 수 없습니다. " + error.message, true);
  }
});
el("export").addEventListener("click", () => {
  download(approvedWorkbook(project), filename(".xlsx"));
  message("승인 물량 엑셀을 다운로드했습니다.");
});

try {
  const saved = await storage("readonly");
  if (saved && operation === 0) {
    openProject(validate(saved), false);
    void persist("이 브라우저에 저장한 검토를 복원했습니다.");
  }
} catch {
  if (operation === 0) message("저장된 검토를 읽을 수 없습니다. DWG 또는 프로젝트 백업을 열 수 있습니다.", true);
}
