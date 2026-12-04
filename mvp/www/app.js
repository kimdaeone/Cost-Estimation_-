"use strict";
const el = id => document.getElementById(id);
const labels = {proposed:"제안", approved:"승인", rejected:"반려"};
const phases = {before:"공사 전", after:"공사 후", both:"공사 전·후", unknown:""};
const scopeKinds = {index:"목록", plan:"평면도", elevation:"입면도", section:"단면도", detail:"상세도", installation:"설치도"};
let project = null;
let selected = null;
let busy = false;
let whole = false;
let camera = null;
let planPreview = null;
let searchHit = null;
let definitions = new Map();
let hits = [];
let hitIndex = 0;
let previewWhole = false;
const korean = new Intl.NumberFormat("ko-KR",{maximumFractionDigits:6});
const metersPerUnit = {mm:.001, cm:.01, m:1, in:.0254, ft:.3048};
const headerUnits = {Millimeters:"밀리미터 (mm)", Centimeters:"센티미터 (cm)", Meters:"미터 (m)", Inches:"인치 (in)", Feet:"피트 (ft)", Unitless:"미지정"};
const inventoryStatuses = {complete:"표 항목 확인", incomplete:"누락 항목 확인 필요", conflict:"서로 다른 표기 확인 필요"};
const inventoryFields = {item:"구분", material:"재질", shape:"형태", spec:"규격"};

function message(text, isError = false, target = "feedback") {
  el(target).textContent = text;
  el(target).classList.toggle("error", isError);
}
function selectedRow() { return project?.rows.find(row => row.id === selected); }
function controls() {
  const row = selectedRow();
  const approvedCount = project?.rows.filter(r => r.status === "approved").length || 0;
  el("viewMode").disabled = busy || !row;
  for (const id of ["choose","replace","json","coverage"]) el(id).disabled = busy;
  el("excel").disabled = el("saveApproved").disabled = busy || !approvedCount;
  el("approvedHelp").textContent = approvedCount ? `승인한 ${approvedCount}건의 수량과 근거를 저장합니다.` : "물량을 승인하면 저장할 수 있습니다.";
  el("nextProposal").disabled = busy || !project?.rows.some(r => r.status === "proposed" && r.id !== selected);
  el("exportHelp").textContent = approvedCount ? "승인한 " + approvedCount + "건을 엑셀에 저장합니다." : "품목을 승인하면 엑셀로 저장할 수 있습니다.";
  el("excel").title = approvedCount ? "" : "품목을 승인하면 엑셀로 저장할 수 있습니다.";
  el("approve").disabled = busy || !row || row.status === "approved" || !Number.isFinite(row.quantity);
  el("reject").disabled = busy || !row || row.status === "rejected";
  el("undo").disabled = busy;
  el("editScope").disabled = busy || !row;
  const scope = el("editScope").value.trim();
  el("saveScope").disabled = busy || !row || !scope || scope === row.scope;
  const lengthValid = updateLengthTotal();
  el("addCount").disabled = busy || !picked.size || !lengthValid;
  el("undo").hidden = !row || row.status === "proposed";
  const scopeId = el("planScope").value;
  el("planScope").disabled = busy;
  el("planPreview").disabled = busy || !scopeId;
  el("applyPlanView").disabled = busy || !scopeId || scopeId === project?.planViewOverride;
  el("undoPlanView").disabled = busy;
  for (const button of document.querySelectorAll("#rows > button, #inventoryItems .inventory-quantity")) button.disabled = busy;
  estimateControls();
}
function endpoint(suffix = "") { return "/api/projects/" + encodeURIComponent(project.id) + suffix; }
async function request(url, options) {
  const workspace = document.querySelector('meta[name="takeoff-workspace"]');
  if (workspace) options = {...options, headers:{...options?.headers, "X-Takeoff-Workspace":workspace.content}};
  const res = await fetch(url, options);
  if (!res.ok) {
    let detail = "";
    try { const data = await res.json(); detail = typeof data.error === "string" ? data.error : data.message; } catch {}
    throw new Error(detail || "처리에 실패했습니다. 파일과 연결 상태를 확인한 뒤 다시 시도하세요.");
  }
  return res;
}
async function run(task, progress, target) {
  if (busy) return;
  busy = true; controls(); message(progress, false, target);
  try { await task(); } catch (error) { message(error.message || "처리에 실패했습니다. 다시 시도하세요.", true, target); }
  finally { busy = false; controls(); }
}
function show(data, reset = false) {
  project = data;
  if (reset) {
    clearMapSearch();
    camera = null;
    planPreview = null;
    setWide(false);
    resetCount();
    el("inventoryQuery").value = "";
    for (const id of ["warn", "manual", "tools"]) el(id).open = false;
  }
  refreshPicks();
  if (el("manual").open) searchObjects();
  const rows = project.rows;
  if (reset || !rows.some(r => r.id === selected)) { selected = rows[0]?.id ?? null; whole = false; }
  el("upload").hidden = true;
  el("exports").hidden = false; el("workspace").hidden = false;
  el("welcome").hidden = true;
  el("drawing").textContent = project.name;
  const headerUnit = project.source?.units || project.units;
  el("drawingUnitHint").textContent = headerUnit ? "DWG 헤더 단위는 ‘" + (headerUnits[headerUnit] || headerUnit) + "’입니다. 원본 모형 공간에서 단위를 확인한 후 선택하세요." : "원본 모형 공간의 단위를 확인하세요.";
  showScopeChoices();
  showPlanView(reset);
  showPending();
  showInventory();
  el("jumpRows").textContent = "산출 품목 " + rows.length;
  const pendingCount = project.pendingItems?.length || 0;
  el("jumpPending").hidden = !pendingCount;
  el("jumpPending").textContent = "근거 부족 " + pendingCount;
  el("jumpInventory").textContent = "부재표 " + new Set(project.scheduleInventory?.map(entry => entry.item)).size + "종";
  const approved = rows.filter(r => r.status === "approved").length;
  el("count").textContent = "산출 행 " + rows.length + "건 · 승인 " + approved + "건 · 근거 부족 " + pendingCount + "건";
  el("quantityColumns").hidden = !rows.length;
  el("rows").replaceChildren();
  el("emptyQuantity").hidden = rows.length > 0;
  showQuantityTotals();
  for (const row of rows) {
    const button = document.createElement("button");
    button.type = "button"; button.className = "row";
    button.dataset.rowId = row.id;
    const name = document.createElement("b");
    name.textContent = row.item;
    const description = document.createElement("span");
    description.className = "quantity-description";
    description.append(name);
    if (row.spec) {
      const spec = document.createElement("small");
      spec.textContent = row.spec;
      description.append(spec);
    }
    const source = document.createElement("small");
    const method = row.quantityOverrideReason ? "수량 수정" : ({
      "manual-count":"객체 계수", "straight-length":"직선 실측", "rectangular-area":"치수 입력",
      "boundary-area":"닫힌 경계 실측"
    })[row.method] || (row.method ? "직접 산출" : "도면 자동 산출");
    source.textContent = [row.trade, row.scope, method].filter(Boolean).join(" · ");
    description.append(source);
    const quantity = document.createElement("strong");
    quantity.className = "quantity-number";
    quantity.textContent = Number.isFinite(row.quantity) ? formatQuantity(row.quantity) : "확인 필요";
    const unit = document.createElement("span");
    unit.textContent = row.unit || "—";
    const state = document.createElement("span");
    state.className = "tag"; state.dataset.status = row.status; state.textContent = labels[row.status] || row.status;
    button.append(description, quantity, unit, state);
    button.setAttribute("aria-pressed", String(row.id === selected));
    button.setAttribute("aria-controls","evidence");
    button.onclick = () => chooseRow(row.id, true);
    el("rows").append(button);
  }
  const warnings = project.warnings || [];
  el("warn").hidden = !warnings.length;
  el("warnTitle").textContent = "읽기 주의 사항 " + warnings.length + "건";
  el("warnings").replaceChildren(...warnings.map(w => {
    const li = document.createElement("li"); li.textContent = w; return li;
  }));
  showEvidence();
  showEstimate(reset);
  showReference(reset);
  if (reset && project.planViewOverride) {
    const saved = planViewOptions().find(option => option.scopeId === project.planViewOverride);
    if (saved) previewPlanView(saved);
  }
  controls();
}
for (const link of document.querySelectorAll(".review-nav a")) {
  link.onclick = event => {
    event.preventDefault();
    setWide(false);
    if (link.id !== "jumpManual") setEstimateTab(0);
    const target = document.querySelector(link.hash);
    if (target === el("manual")) target.open = true;
    const focus = target === el("manual") ? target.querySelector("summary") : target;
    focus.focus();
    focus.scrollIntoView({block:"start"});
  };
}
el("startManual").onclick = () => el("jumpManual").click();
el("openExport").onclick = () => el("exportDialog").showModal();
el("saveApproved").onclick = () => {
  el("exportDialog").close();
  el("excel").click();
};
el("nextProposal").onclick = () => {
  const rows = project.rows;
  const index = rows.findIndex(row => row.id === selected);
  const next = [...rows.slice(index + 1), ...rows.slice(0, index)].find(row => row.status === "proposed");
  if (next) chooseRow(next.id, true);
};
function chooseRow(id, focusEvidence) {
  selected = id; whole = false; camera = null; planPreview = null; clearMapSearch();
  for (const button of el("rows").children) button.setAttribute("aria-pressed", String(button.dataset.rowId === id));
  showEvidence();
  showEstimate();
  controls();
  if (focusEvidence && !el("quantityPanel").hidden) el("item").focus();
}
function showScopeChoices() {
  const options = (project.scopes || []).filter(scope => scope.title).map(scope => {
    const option = document.createElement("option");
    option.value = scope.title;
    option.label = [phases[scope.phase], scopeKinds[scope.kind], scope.handle && "객체 " + scope.handle].filter(Boolean).join(" · ");
    return option;
  });
  el("scopeChoices").replaceChildren(...options);
}
function linkedMemberCodes() {
  return new Set(project.rows.filter(row => row.memberCode && Number.isFinite(row.quantity))
    .map(row => row.memberCode));
}
function planViewOptions() { return project?.planViewOptions || []; }
function planViewLabel(option) {
  return [option.title, option.sheetTitle, option.handle && "객체 " + option.handle].filter(Boolean).join(" · ");
}
function showPlanView(reset) {
  const options = planViewOptions();
  const saved = options.find(option => option.scopeId === project.planViewOverride);
  const details = el("planView"), select = el("planScope");
  const previous = reset ? "" : select.value;
  const linked = linkedMemberCodes();
  const missing = (project.scheduleInventory || []).some(entry => !linked.has(entry.item));
  details.hidden = !options.length;
  el("planViewUnavailable").hidden = Boolean(options.length) || !missing;
  el("planViewMissing").hidden = !missing;
  if (reset) {
    details.open = Boolean(saved) || (Boolean(options.length) && missing);
    message("", false, "planViewFeedback");
  }
  select.replaceChildren(new Option("평면도 선택", ""), ...options.map(option =>
    new Option(planViewLabel(option), option.scopeId)));
  select.value = options.some(option => option.scopeId === previous) ? previous : saved?.scopeId || "";
  el("undoPlanView").hidden = !project.planViewOverride;
  el("planViewSaved").textContent = saved ? "적용된 평면도 · " + planViewLabel(saved) : "자동 선택 사용 중";
}
function previewPlanView(option) {
  const [minX,minY,maxX,maxY] = option.bounds;
  const canvas = el("cad");
  clearMapSearch();
  planPreview = option;
  camera = {
    cx:(minX + maxX) / 2,
    cy:(minY + maxY) / 2,
    scale:Math.min(canvas.clientWidth / (maxX - minX), canvas.clientHeight / (maxY - minY)) / 1.12
  };
  draw();
}
function savePlanView(scopeId) {
  if (!project || scopeId === (project.planViewOverride ?? null)) return;
  const previous = new Map(project.rows.map(row => [row.id, JSON.stringify(row)]));
  message("");
  run(async () => {
    const response = await request(endpoint("/plan-view"), {
      method:"PUT", headers:{"Content-Type":"application/json"}, body:JSON.stringify({scopeId})
    });
    const data = await response.json();
    const affected = data.rows.filter(row => previous.get(row.id) !== JSON.stringify(row));
    const removed = previous.size - data.rows.filter(row => previous.has(row.id)).length;
    if (affected.length) selected = affected[0].id;
    show(data);
    const saved = planViewOptions().find(option => option.scopeId === project.planViewOverride);
    el("planScope").value = saved?.scopeId || "";
    if (saved) previewPlanView(saved);
    else fitMap(false);
    const changes = affected.length || removed
      ? `추가·변경 ${affected.length}건 · 제외 ${removed}건.` : "산출 품목에 변경이 없습니다.";
    message(`${saved ? "구조 평면도를 적용했습니다." : "자동 선택으로 되돌렸습니다."} ${changes}`, false, "planViewFeedback");
    requestAnimationFrame(() => el("planScope").focus());
  }, "구조 평면도의 물량을 확인하고 있습니다.", "planViewFeedback");
}
el("planScope").onchange = () => {
  if (planPreview && planPreview.scopeId !== el("planScope").value) fitMap(false);
  message("", false, "planViewFeedback");
  controls();
};
el("planPreview").onclick = () => {
  const option = planViewOptions().find(candidate => candidate.scopeId === el("planScope").value);
  if (!option) return;
  previewPlanView(option);
  message("선택한 평면도 경계를 표시했습니다.", false, "planViewFeedback");
  el("cad").focus();
};
el("planViewForm").onsubmit = event => {
  event.preventDefault();
  const scopeId = el("planScope").value;
  if (scopeId) savePlanView(scopeId);
};
el("undoPlanView").onclick = () => savePlanView(null);
el("planViewManual").onclick = event => {
  event.preventDefault();
  setWide(false);
  el("manual").open = true;
  el("manual").querySelector("summary").focus();
};
function showQuantityTotals() {
  const container = el("quantityTotals");
  container.replaceChildren();
  const totals = project.quantityTotals || [];
  if (!totals.length) {
    container.textContent = "승인한 수량이 없습니다.";
    return;
  }
  for (const group of totals) {
    const line = document.createElement("div");
    const label = document.createElement("span");
    const value = document.createElement("strong");
    label.textContent = [group.trade || "공종 미지정", group.item, group.spec].filter(Boolean).join(" · ");
    value.textContent = formatQuantity(group.quantity) + " " + group.unit;
    line.append(label, value);
    container.append(line);
  }
  const priced = project.estimate.rows.filter(row => Number.isFinite(row.amount)).length;
  const price = document.createElement("p");
  price.textContent = "단가 입력 완료 " + priced + "건 / 승인 " + project.estimate.rows.length + "건 · " +
    (priced ? "금액 소계 " + korean.format(project.estimate.subtotal) + "원" : "금액 산출 대기");
  container.append(price);
  for (const trade of project.tradeAmounts || []) {
    const item = document.createElement("p");
    const amount = trade.priced ? korean.format(trade.amount) + "원" : "금액 산출 대기";
    item.textContent = (trade.trade || "공종 미지정") + " · " + amount + " · 단가 입력 완료 " + trade.priced + "/" + trade.rows + "건";
    container.append(item);
  }
}
function showPending() {
  const items = project.pendingItems || [];
  const scopeTitles = new Map((project.scopes || []).map(scope => [scope.id, scope.title]));
  const visibleHandles = new Set(drawableObjects().map(object => object.handle));
  el("pending").hidden = !items.length;
  el("pendingItems").replaceChildren(...items.map(item => {
    const li = document.createElement("li");
    const details = document.createElement("details");
    const heading = document.createElement("summary");
    const reason = document.createElement("p");
    const evidence = document.createElement("p");
    heading.textContent = item.item;
    reason.textContent = item.reason;
    evidence.className = "caption";
    evidence.textContent = scopeTitles.get(item.scope) || item.scope || "";
    evidence.hidden = !evidence.textContent;
    li.append(details);
    details.append(heading, reason, evidence);
    if (item.handles?.some(handle => visibleHandles.has(handle))) {
      const view = document.createElement("details");
      const label = document.createElement("summary");
      label.textContent = "도면에서 근거 위치 확인";
      const canvas = document.createElement("canvas");
      canvas.setAttribute("role", "img");
      canvas.setAttribute("aria-label", item.item + " 근거 위치");
      const caption = document.createElement("p");
      caption.className = "caption";
      view.append(label, canvas, caption);
      details.append(view);
      view.ontoggle = () => {
        if (!view.open) return;
        const {highlighted} = drawCad(canvas, new Set(item.handles), false);
        caption.textContent = `노란색은 이 품목의 근거 위치입니다. 근거 객체 ${item.handles.length}개 중 ${highlighted.length}개를 표시했습니다.`;
      };
    }
    if (item.handles?.length) {
      const refs = document.createElement("details");
      refs.className = "object-refs";
      const summary = document.createElement("summary");
      summary.textContent = "근거 객체 " + item.handles.length + "개";
      const numbers = document.createElement("p");
      numbers.textContent = item.handles.join(", ");
      refs.append(summary, numbers);
      details.append(refs);
    }
    return li;
  }));
}
function showInventory() {
  const entries = project?.scheduleInventory || [];
  const term = el("inventoryQuery").value.trim().toLocaleLowerCase();
  const complete = entries.filter(entry => entry.status === "complete").length;
  const designations = new Set(entries.map(entry => entry.item)).size;
  const linked = linkedMemberCodes();
  const withoutQuantity = new Set(entries.filter(entry => !linked.has(entry.item)).map(entry => entry.item)).size;
  el("inventoryCoverage").textContent = entries.length
    ? `인식한 기호 ${designations}종 · 규격 조합 ${entries.length}건 · 셀 누락 또는 충돌 ${entries.length - complete}건 · 자동 수량 미연결 기호 ${withoutQuantity}종. 표 밖 자재와 미인식 표는 이 수에 포함되지 않습니다.`
    : "지원하는 형식의 부재표를 찾지 못했습니다. 도면 목록과 원본의 표·주기를 확인하세요.";
  const found = entries.filter(entry => [entry.item, entry.material, entry.shape, entry.spec]
    .some(value => value?.toLocaleLowerCase().includes(term)));
  el("inventoryResult").textContent = term ? `검색 결과 ${found.length}건` : "";
  const items = document.createDocumentFragment();
  for (const entry of found) {
    const li = document.createElement("li");
    const actions = document.createElement("div");
    actions.className = "actions";
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = entry.item + " 도면에서 찾기";
    button.onclick = () => {
      el("mapTerm").value = entry.item;
      searchMap(entry.occurrences?.[0]?.handles?.[0]);
      el("mapTerm").focus();
    };
    actions.append(button);
    const info = document.createElement("p");
    info.textContent = `재질 ${entry.material || "미확인"} · 형태 ${entry.shape || "미확인"} · 규격 ${entry.spec || "미확인"}`;
    const status = document.createElement("p");
    status.className = "caption";
    status.textContent = inventoryStatuses[entry.status] || "확인 필요";
    const conflicts = entry.conflictingFields?.map(field => inventoryFields[field]).filter(Boolean);
    if (conflicts?.length) status.textContent += " · " + conflicts.join(", ");
    const candidates = project.rows.filter(row => row.memberCode === entry.item && Number.isFinite(row.quantity) &&
      (row.quantityKind === "plan-position" || (entry.status === "complete" && row.unit === "m")) &&
      entry.occurrences.some(occurrence => row.scheduleHandles?.includes(occurrence.handles[0])));
    if (candidates.length === 1) {
      const quantity = document.createElement("button");
      quantity.type = "button";
      quantity.className = "inventory-quantity";
      quantity.disabled = busy;
      quantity.textContent = "연결 산출 보기";
      quantity.setAttribute("aria-label", entry.item + " 연결 산출 보기");
      quantity.setAttribute("aria-controls", "evidence");
      quantity.onclick = () => chooseRow(candidates[0].id, true);
      actions.append(quantity);
    } else {
      status.textContent += " · 설치 위치와 수량 확인 필요";
    }
    li.append(actions, info, status);
    items.append(li);
  }
  el("inventoryItems").replaceChildren(items);
}
el("inventoryQuery").oninput = showInventory;
function formatQuantity(value) {
  return value > 0 && value < .000001 ? value.toExponential(3) : korean.format(value);
}
function quantityLabel(row) {
  return Number.isFinite(row.quantity) ? formatQuantity(row.quantity) + " " + row.unit : "확인 필요";
}
function showEvidence() {
  const row = selectedRow();
  el("evidence").hidden = !row;
  if (!row) { draw(); return; }
  el("item").textContent = row.item;
  el("quantity").textContent = quantityLabel(row);
  el("state").dataset.status = row.status;
  el("scopeEditor").open = false;
  el("editScope").value = row.scope || "";
  el("scopeHelp").hidden = row.status === "proposed";
  el("state").textContent = "검토 상태 · " + (labels[row.status] || row.status);
  const facts = [["범위",row.scope],["규격",row.spec],["산식",row.formula],["수량 수정 사유",row.quantityOverrideReason],["검토 사항",row.note],
    ["상세 도면",row.fabricationReferences?.map(ref => `${ref.title} (${ref.handle})`).join(", ")]];
  el("facts").replaceChildren();
  for (const [key,value] of facts) {
    if (!value) continue;
    const dt = document.createElement("dt"), dd = document.createElement("dd");
    dt.textContent = key; dd.textContent = value; el("facts").append(dt,dd);
  }
  el("objectDetails").open = false;
  el("objectDetails").hidden = !row.lineHandles?.length && !row.handles?.length;
  el("objectFacts").replaceChildren();
  for (const [label, handles] of [["측정한 선",row.lineHandles], ["객체 번호",row.handles]]) {
    if (!handles?.length) continue;
    const dt = document.createElement("dt"), dd = document.createElement("dd");
    dt.textContent = label;
    dd.textContent = handles.join(", ");
    el("objectFacts").append(dt, dd);
  }
  draw();
}
function draw() {
  const row = selectedRow();
  if (!project) return;
  el("viewMode").disabled = !row || busy;
  const handles = searchHit ? (definitions.get(searchHit.handle) || [searchHit]).map(g => g.handle) : row?.handles || [];
  const active = searchHit && !definitions.has(searchHit.handle) ? searchHit.handle : "";
  const measured = searchHit ? [] : row?.measureHandles || row?.lineHandles || [];
  const {highlighted, hasGeometry} = drawCad(el("cad"), new Set(handles), whole || !handles.length,
    active, searchHit ? 4000 : 100, new Set(measured));
  const legend = el("legend");
  if (!hasGeometry) {
    legend.textContent = "표시할 도형이 없습니다. 객체 번호와 원본 DWG를 확인하세요.";
  } else if (planPreview) {
    legend.textContent = "흰색 점선은 선택한 구조 평면도의 경계입니다. 노란색은 품목의 근거 객체입니다.";
  } else {
    legend.textContent = searchHit && definitions.has(searchHit.handle) ? "노란색은 같은 부재표 행의 문자입니다." : searchHit ? "흰색 표시는 검색한 문자의 위치입니다." : !row ? "도면에서 설치 위치와 표기를 확인하세요." : highlighted.length ? "굵은 노란 선과 원은 선택한 품목의 근거 객체입니다." : "이 품목의 근거 도형이 없습니다. 원본 DWG에서 객체 번호를 확인하세요.";
  }
}
function drawableObjects() {
  return (project?.geometry || []).filter(g => g.visible !== false && g.points?.length);
}
function drawCad(canvas, handles, showWhole, activeHandle = "", pointSpan = 100, measureHandles = new Set()) {
  const objects = drawableObjects();
  const highlighted = objects.filter(g => handles.has(g.handle));
  const active = highlighted.find(g => g.handle === activeHandle);
  const view = {highlighted, active, hasGeometry:objects.length > 0};
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (!width || !height) return view;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = width * dpr; canvas.height = height * dpr;
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr,dpr);
  const measured = highlighted.filter(g => measureHandles.has(g.handle));
  const focus = showWhole || !highlighted.length ? objects : active ? [active] : measured.length ? measured : highlighted;
  let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
  for (const object of focus) for (const [x,y] of object.points) {
    if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
    x1 = Math.min(x1,x); x2 = Math.max(x2,x); y1 = Math.min(y1,y); y2 = Math.max(y2,y);
  }
  if (!Number.isFinite(x1)) return {...view, hasGeometry:false};
  const padding = showWhole ? 1.12 : 1.6;
  const spanX = x2 - x1, spanY = y2 - y1;
  let scale = Math.min(width/(padding * (spanX || spanY || pointSpan)),height/(padding * (spanY || spanX || pointSpan)));
  let cx = (x1+x2)/2, cy = (y1+y2)/2;
  if (canvas.id === "cad") {
    camera ??= {cx, cy, scale};
    ({cx, cy, scale} = camera);
  }
  const sx = x => width/2+(x-cx)*scale, sy = y => height/2-(y-cy)*scale;
  function stroke(list, color, lineWidth, pointRadius = 0) {
    ctx.beginPath(); ctx.strokeStyle = color; ctx.lineWidth = lineWidth;
    for (const g of list) {
      const points = g.points;
      if (!points.length) continue;
      if (points.every(([x])=>sx(x)<0) || points.every(([x])=>sx(x)>width) || points.every(([,y])=>sy(y)<0) || points.every(([,y])=>sy(y)>height)) continue;
      const x = sx(points[0][0]), y = sy(points[0][1]);
      if (points.length===1) { if (pointRadius) {ctx.moveTo(x+pointRadius,y);ctx.arc(x,y,pointRadius,0,Math.PI*2);} continue; }
      ctx.moveTo(x,y);
      for (let i=1;i<points.length;i++) ctx.lineTo(sx(points[i][0]),sy(points[i][1]));
    }
    ctx.stroke();
  }
  stroke(objects, "#8ba7af", .8);
  if (canvas.id === "cad") {
    ctx.fillStyle = "#c4d5d9";
    ctx.font = "12px sans-serif";
    const occupied = new Set();
    for (const g of objects) {
      if (!g.text || handles.has(g.handle)) continue;
      const x = sx(g.points[0][0]), y = sy(g.points[0][1]);
      if (x < 0 || x > width || y < 12 || y > height) continue;
      const slot = Math.floor(x/100) + "," + Math.floor(y/20);
      if (occupied.has(slot)) continue;
      occupied.add(slot);
      ctx.fillText(g.text.slice(0,60),x,y,200);
    }
  }
  stroke(highlighted, "#ffdb76", 2.8, 6);
  if (active) stroke([active], "#fff", 4, 9);
  if (canvas.id === "cad" && planPreview) {
    const [minX,minY,maxX,maxY] = planPreview.bounds;
    ctx.save();
    ctx.strokeStyle = "#fff";
    ctx.lineWidth = 1.5;
    ctx.setLineDash([6,4]);
    ctx.strokeRect(sx(minX),sy(maxY),(maxX-minX)*scale,(maxY-minY)*scale);
    ctx.restore();
  }
  if (!showWhole) {
    ctx.fillStyle="#ffe6a3"; ctx.font="bold 15px sans-serif";
    const occupied=[];
    for (const g of (active ? [active] : highlighted).filter(g=>g.text || g === active)) {
      const px = sx(g.points[0][0]), py = sy(g.points[0][1]);
      if (px < 0 || px > width || py < 0 || py > height) continue;
      const txt=(g === active ? g.handle + " " + (g.text || "") : g.text).replace(/\s+/g," ").trim().slice(0,36);
      const labelWidth=Math.min(ctx.measureText(txt).width,width-18);
      const x=Math.max(6,Math.min(width-labelWidth-6,sx(g.points[0][0])+8));
      let y=Math.max(24,Math.min(height-12,sy(g.points[0][1])-8));
      while (occupied.some(o=>Math.abs(o-y)<20) && y<height-28) y+=21;
      occupied.push(y); ctx.strokeStyle="#19333b";ctx.lineWidth=4;ctx.strokeText(txt,x,y,width-18);ctx.fillText(txt,x,y,width-18);
    }
  }
  return view;
}
el("choose").onclick = el("replace").onclick = () => el("file").click();
el("file").onchange = () => {
  const file = el("file").files[0]; el("file").value="";
  if (!file) return;
  if (!/\.dwg$/i.test(file.name)) {message("DWG 파일을 선택하세요.",true);return;}
  run(async()=>{
    const res = await request("/api/drawings",{method:"POST",headers:{"Content-Type":"application/octet-stream","X-Filename":encodeURIComponent(file.name)},body:file});
    show(await res.json(),true);
    const url = new URL(window.location.href);
    url.searchParams.set("project", project.id);
    url.searchParams.delete("row");
    url.searchParams.delete("sheet");
    history.replaceState(null, "", url);
    message(""); el("drawing").tabIndex=-1;el("drawing").focus();
  },"도면을 읽고 산출 근거를 찾고 있습니다.");
};
async function review(status) {
  const row = selectedRow();
  if (!row) return;
  const trigger = document.activeElement;
  let saved = false;
  await run(async()=>{
    const res = await request(endpoint("/review"),{method:"PUT", headers:{"Content-Type":"application/json"},body:JSON.stringify({rowId:row.id,status})});
    show(await res.json()); message(row.item+" 품목을 "+labels[status]+" 상태로 저장했습니다.");
    saved = true;
  },"검토 결과를 저장하고 있습니다.");
  if (saved && (document.activeElement === trigger || document.activeElement === document.body)) {
    el(status === "proposed" ? "approve" : "undo").focus();
  }
}
el("approve").onclick = ()=>review("approved");
el("reject").onclick = ()=>review("rejected");
el("undo").onclick = ()=>review("proposed");
el("editScope").oninput = controls;
el("scopeForm").onsubmit = event => {
  event.preventDefault();
  const row = selectedRow();
  const scope = el("editScope").value.trim();
  if (!row || !scope || scope === row.scope) return;
  run(async () => {
    const response = await request(endpoint("/scope"), {
      method: "PUT",
      headers: {"Content-Type":"application/json"},
      body: JSON.stringify({rowId:row.id, scope})
    });
    show(await response.json());
    message("산출 범위를 저장했습니다. 품목을 다시 검토하세요.");
    el("item").tabIndex = -1;
    el("item").focus();
  }, "산출 범위를 저장하고 있습니다.");
};
function clearMapSearch() {
  searchHit = null;
  hits = [];
  definitions.clear();
  el("mapTerm").value = "";
  el("mapResult").textContent = "";
  el("nextHit").hidden = true;
}
function focusHit() {
  searchHit = hits[hitIndex];
  camera = null;
  planPreview = null;
  whole = false;
  el("mapResult").textContent = (hitIndex+1) + " / " + hits.length + " · " + searchHit.handle + " · " + searchHit.text;
  const cells = definitions.get(searchHit.handle);
  el("mapResult").textContent += cells ? " · 부재표 후보 · " + cells.slice(1).map(g=>g.text).join(" / ") : " · 설치 여부 미확인";
  draw();
}
function searchMap(preferredHandle) {
  const term = el("mapTerm").value.trim().toLocaleLowerCase();
  if (!term) return;
  const objects = drawableObjects();
  definitions = new Map();
  const byHandle = new Map(objects.map(g => [g.handle, g]));
  for (const entry of project.scheduleInventory || []) {
    if (entry.item.toLocaleLowerCase() !== term) continue;
    for (const occurrence of entry.occurrences) {
      const [handle] = occurrence.handles;
      const alternativeHandles = Object.values(occurrence.cellCandidates || {}).flatMap(cells => cells.map(cell => cell.handle));
      const keys = new Set([...occurrence.handles, ...alternativeHandles]);
      const cells = Array.from(keys, key => byHandle.get(key)).filter(Boolean);
      if (byHandle.has(handle)) definitions.set(handle, cells);
    }
  }
  hits = objects.filter(g => g.text?.toLocaleLowerCase().includes(term));
  hits.sort((a,b) => Number(definitions.has(b.handle)) - Number(definitions.has(a.handle)));
  hitIndex = Math.max(0, hits.findIndex(g => g.handle === preferredHandle));
  el("nextHit").hidden = hits.length < 2;
  if (hits.length) focusHit();
  else {
    searchHit = null;
    el("mapResult").textContent = "일치하는 도면 문자를 찾지 못했습니다.";
    draw();
  }
}
el("mapSearch").onsubmit = event => { event.preventDefault(); searchMap(); };
el("nextHit").onclick = () => { hitIndex = (hitIndex+1) % hits.length; focusHit(); };
function setWide(wide) {
  el("workspace").classList.toggle("map-only", wide);
  el("layoutMode").setAttribute("aria-pressed", String(wide));
  el("layoutMode").textContent = wide ? "물량과 함께 보기" : "도면 전체 화면";
}
el("layoutMode").onclick = () => setWide(!el("workspace").classList.contains("map-only"));
function fitMap(all) {
  camera = null;
  planPreview = null;
  whole = all;
  clearMapSearch();
  draw();
}
el("viewMode").onclick = () => {
  fitMap(false);
  if (!narrow.matches && !el("quantityPanel").hidden && !el("workspace").classList.contains("map-only")) {
    el("evidence").scrollIntoView({block:"start"});
  }
};
el("fit").onclick = () => fitMap(true);
const mapCanvas = el("cad");
let frame = 0;
function redrawMap() {
  if (!frame) frame = requestAnimationFrame(() => { frame = 0; draw(); });
}
function zoomMap(factor, x = 0, y = 0) {
  if (!camera) return;
  const previous = camera.scale;
  camera.scale = Math.min(1e5, Math.max(1e-8, previous * factor));
  camera.cx += x * (1/previous - 1/camera.scale);
  camera.cy -= y * (1/previous - 1/camera.scale);
  redrawMap();
}
el("zoomIn").onclick = () => zoomMap(1.5);
el("zoomOut").onclick = () => zoomMap(1/1.5);
mapCanvas.addEventListener("wheel", e => {
  e.preventDefault();
  const rect = mapCanvas.getBoundingClientRect();
  zoomMap(e.deltaY < 0 ? 1.25 : .8, e.clientX-rect.left-rect.width/2, e.clientY-rect.top-rect.height/2);
}, {passive:false});
let drag = null;
mapCanvas.onpointerdown = e => {
  if (!camera || e.button !== 0 || drag) return;
  drag = {id:e.pointerId,x:e.clientX,y:e.clientY};
  mapCanvas.setPointerCapture(e.pointerId);
};
mapCanvas.onpointermove = e => {
  if (!drag || drag.id !== e.pointerId || !camera) return;
  camera.cx -= (e.clientX-drag.x)/camera.scale;
  camera.cy += (e.clientY-drag.y)/camera.scale;
  drag.x=e.clientX; drag.y=e.clientY;
  redrawMap();
};
mapCanvas.onlostpointercapture = () => { drag = null; };
mapCanvas.onkeydown = e => {
  const delta = {ArrowLeft:[-60,0],ArrowRight:[60,0],ArrowDown:[0,-60],ArrowUp:[0,60]}[e.key];
  if (!delta || !camera) return;
  e.preventDefault();
  camera.cx += delta[0]/camera.scale; camera.cy += delta[1]/camera.scale;
  redrawMap();
};
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && el("workspace").classList.contains("map-only")) {
    setWide(false); el("layoutMode").focus();
  }
});
function download(kind, target) {
  run(async()=>{
    const response = await request(endpoint("/"+kind));
    const blob = await response.blob(), url = URL.createObjectURL(blob);
    const link=document.createElement("a"); link.href=url;
    const extensions = {excel:"-승인물량.xlsx", coverage:"-전체검토표.xlsx", json:"-추출.json", estimate:"-내역서.xlsx"};
    link.download=project.name.replace(/\.dwg$/i,"")+extensions[kind];
    document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),60000);
    message("파일 다운로드를 시작했습니다.", false, target);
  },"파일을 준비하고 있습니다.", target);
}
for (const kind of ["json", "excel", "coverage"]) el(kind).onclick = () => download(kind);
const picked = new Set();
function resetCount() {
  picked.clear();
  el("manualFeedback").textContent = "";
  previewWhole = false;
  el("countForm").reset();
  showMethod();
  el("manual").open = false;
}
function measurement() {
  return {widthMm:el("widthMm").valueAsNumber, lengthMm:el("lengthMm").valueAsNumber, count:el("areaCount").valueAsNumber};
}
function updateAreaTotal() {
  const {widthMm, lengthMm, count} = measurement();
  const total = widthMm * lengthMm * count / 1000000;
  const valid = ["widthMm", "lengthMm", "areaCount"].every(id => el(id).validity.valid);
  el("areaTotal").textContent = valid ? "산출 면적 " + formatQuantity(total) + " m²" : "";
}
function isMeasurableLine(object) {
  return object.type === "Line" && object.points.length === 2 && object.lineElevationChange === 0 &&
    (object.points[0][0] !== object.points[1][0] || object.points[0][1] !== object.points[1][1]);
}
function updateLengthTotal() {
  if (el("countForm").elements.method.value !== "length") {
    el("lengthTotal").textContent = "";
    return true;
  }
  const chosen = drawableObjects().filter(object => picked.has(object.handle) && isMeasurableLine(object));
  const unit = el("drawingUnit").value;
  let total = 0;
  for (const {points: [[x1, y1], [x2, y2]]} of chosen) total += Math.hypot(x2 - x1, y2 - y1);
  const meters = total * metersPerUnit[unit];
  const valid = picked.size === chosen.length && Number.isFinite(meters) && meters > 0;
  const output = el("lengthTotal");
  if (picked.size !== chosen.length) output.textContent = "길이를 잴 수 없는 객체를 선택 목록에서 해제하세요.";
  else if (valid) output.textContent = `직선 ${chosen.length}개 · ${formatQuantity(total)} ${unit} · 예상 길이 ${formatQuantity(meters)} m`;
  else if (chosen.length && !unit) output.textContent = "단위를 선택하면 예상 길이를 표시합니다.";
  else output.textContent = "";
  return valid;
}
function showMethod() {
  const method = el("countForm").elements.method.value;
  const area = method === "area", length = method === "length", boundary = method === "boundary";
  el("areaFields").disabled = !area;
  el("areaFields").hidden = !area;
  el("lengthFields").disabled = !length && !boundary;
  el("lengthFields").hidden = !length && !boundary;
  el("modelMeasureTitle").textContent = boundary ? "면적을 확인한 측정면" : "모형 공간 길이 확인";
  el("modelMeasureConfirmation").textContent = boundary ? "선택한 경계가 실제 시공면을 나타내며, 모형 공간의 단위를 확인했습니다."
    : "선택한 선들이 이 뷰에서 실제 부재 길이를 나타내며, 원본 모형 공간의 단위를 확인했습니다.";
  const descriptions = {
    area:"원본 도면에서 근거 객체를 선택하세요. 같은 규격의 직사각형 부재는 실제 면에서 확인한 치수와 수량을 입력하세요.",
    boundary:"하나의 수평 시공면을 선택하세요. 직선으로 닫힌 해치·폴리선 또는 외곽 직선을 선택할 수 있습니다. 구멍이 있거나 곡선이 포함된 면은 원본에서 확인하세요.",
    count:"실제 부재 한 개마다 대표 객체 하나를 선택하세요. 도면 위치를 확인한 뒤 품목을 추가하세요.",
    length:"실제 길이가 보이는 뷰에서 부재마다 길이를 대표하는 모형 공간의 직선(LINE)을 선택하세요. 겹쳐 그린 선이나 같은 부재의 양쪽 선을 중복 선택하지 마세요."
  };
  el("methodHelp").textContent = descriptions[method];
  if (area) updateAreaTotal();
  if (project) { searchObjects(); controls(); }
}
function drawPreview() {
  if (!project || !el("manual").open) return;
  const handle = el("previewHandle").value;
  el("previewMode").disabled = !picked.size;
  el("previewMode").textContent = previewWhole ? "선택 위치 보기" : "전체 보기";
  const {highlighted, active, hasGeometry} = drawCad(el("countCad"), picked, previewWhole || !picked.size, handle, 2000);
  let caption = hasGeometry ? "검색 결과에서 객체를 선택하면 도면에 표시됩니다." : "도면에 표시할 객체가 없습니다.";
  if (highlighted.length) caption = "굵은 노란 선과 원은 선택한 객체입니다.";
  if (active) {
    const [x, y] = active.points[0];
    caption = "흰색 표시 · 객체 " + active.handle + " · 첫 점 X " + korean.format(x) + ", Y " + korean.format(y);
    if (highlighted.length > 1) caption += " · 노란색은 나머지 선택 객체입니다.";
  }
  if (el("previewLegend").textContent !== caption) el("previewLegend").textContent = caption;
}
function refreshPicks(preferred = el("previewHandle").value) {
  const box = el("picks");
  const select = el("previewHandle");
  box.replaceChildren();
  select.replaceChildren(new Option("선택한 객체 모두", ""));
  select.disabled = !picked.size;
  el("pickCount").textContent = picked.size ? picked.size + "개 선택" : "선택한 객체가 없습니다.";
  for (const handle of picked) {
    select.add(new Option(handle, handle));
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = handle + " 해제";
    button.setAttribute("aria-label", "객체 " + handle + " 선택 해제");
    button.onclick = () => {
      const index = [...box.children].indexOf(button);
      picked.delete(handle);
      const checkbox = [...el("results").querySelectorAll("input")].find(input => input.value === handle);
      if (checkbox) checkbox.checked = false;
      refreshPicks();
      (box.children[index] || box.lastElementChild || el("query")).focus();
    };
    box.append(button);
  }
  select.value = picked.has(preferred) ? preferred : "";
  if (!picked.size) previewWhole = false;
  controls();
  drawPreview();
}
function searchObjects() {
  const term=el("query").value.trim().toLocaleLowerCase();
  const box=el("results");box.replaceChildren();
  const length = el("countForm").elements.method.value === "length";
  const objects = drawableObjects();
  const boundary = el("countForm").elements.method.value === "boundary";
  const eligible = length ? objects.filter(isMeasurableLine) : boundary ? objects.filter(g => Number.isFinite(g.boundaryElevation)) : objects;
  if (boundary && !eligible.length && project.extractionVersion < 4) {
    el("searchHint").textContent = "닫힌 경계를 확인하려면 원본 DWG를 다시 여세요.";
    return;
  }
  if (length && !eligible.length && objects.some(g => g.type === "Line" && g.lineElevationChange === undefined)) {
    el("searchHint").textContent = "선의 높이 정보를 확인하려면 원본 DWG를 다시 여세요.";
    return;
  }
  const hits=eligible.filter(g=>[g.handle,g.layer,g.blockName,g.text].some(v=>typeof v==="string" && v.toLocaleLowerCase().includes(term)));
  el("searchHint").textContent=hits.length+"건 중 "+Math.min(30,hits.length)+"건 표시"+(hits.length>30?" · 검색어로 범위를 좁히세요.":"");
  for (const g of hits.slice(0,30)) {
    const label=document.createElement("label");const input=document.createElement("input");input.type="checkbox";input.checked=picked.has(g.handle);
    input.value = g.handle;
    input.onchange = () => {
      if (input.checked) {
        picked.add(g.handle);
        previewWhole = false;
        refreshPicks(g.handle);
      } else {
        picked.delete(g.handle);
        refreshPicks();
      }
    };
    const text=document.createElement("span");
    text.textContent=[g.handle,g.type,g.layer,g.blockName,g.text].filter(Boolean).join(" · ");
    label.append(input,text);box.append(label);
  }
}
el("query").oninput=searchObjects;
el("manual").ontoggle=()=>{if(el("manual").open){searchObjects();drawPreview();}};
el("previewHandle").onchange = () => {
  previewWhole = false;
  drawPreview();
};
el("previewMode").onclick = () => {
  previewWhole = !previewWhole;
  drawPreview();
};
for (const method of el("countForm").elements.method) method.onchange = showMethod;
for (const id of ["widthMm", "lengthMm", "areaCount"]) el(id).oninput = updateAreaTotal;
el("drawingUnit").onchange = controls;
el("countForm").onsubmit=event=>{
  event.preventDefault();if (!picked.size) return;
  const body={item:el("countItem").value.trim(),scope:el("countScope").value.trim(),spec:el("countSpec").value.trim(),handles:[...picked]};
  const method = el("countForm").elements.method.value;
  if (method === "area") Object.assign(body, measurement(), {planeConfirmed:el("planeConfirmed").checked});
  if (method === "boundary") body.measurementMode = "boundary";
  if (method === "length" || method === "boundary") Object.assign(body, {drawingUnit:el("drawingUnit").value, view:el("lengthView").value.trim(), planeConfirmed:el("lengthConfirmed").checked});
  run(async()=>{
    const previous=new Set(project.rows.map(row=>row.id));
    const response=await request(endpoint("/"+(method === "boundary" ? "area" : method)),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    const updated=await response.json();
    selected=updated.rows.find(row=>!previous.has(row.id))?.id || updated.rows.at(-1)?.id;
    whole=false;camera=null;clearMapSearch();resetCount();setEstimateTab(0);show(updated);
    message("선택한 객체로 품목을 추가했습니다. 도면 근거를 확인하세요.");
    el("item").tabIndex=-1;el("item").focus();
  },"선택한 객체를 저장하고 있습니다.", "manualFeedback");
};
showMethod();
new ResizeObserver(draw).observe(el("cad"));
new ResizeObserver(drawPreview).observe(el("countCad"));
const narrow = matchMedia("(max-width:800px)");
initEstimate();
const startParams = new URLSearchParams(location.search);
const stored = startParams.get("project");
if (stored) run(async () => {
  const response = await request("/api/projects/" + encodeURIComponent(stored));
  show(await response.json(), true);
  const rowId = startParams.get("row");
  if (project.rows.some(row => row.id === rowId)) chooseRow(rowId, false);
  const tab = ["quantity", "composition", "prices"].indexOf(startParams.get("sheet"));
  if (tab >= 0) setEstimateTab(tab);
  message("");
}, "도면을 열고 있습니다.");
