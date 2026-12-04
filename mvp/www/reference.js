"use strict";
let referenceSheets = [];
let referenceProject;
const referenceFields = [
  ["first","시작 행","number"], ["last","끝 행","number"], ["scope","위치 열"],
  ["item","품목 열"], ["spec","규격 열"], ["quantity","수량 열"], ["unit","단위 열"],
  ["unitCell","단위가 빈 행에 적용할 원본 단위 셀"]
];
function referenceNode(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text ?? "";
  return node;
}
function referenceTable(container, headers) {
  const table = document.createElement("table");
  const head = table.createTHead().insertRow();
  headers.forEach(h => head.append(referenceNode("th", h)));
  container.replaceChildren(table);
  return table.createTBody();
}
function showReferencePreview() {
  const sheet = referenceSheets.find(s => s.name === el("referenceSheet").value);
  if (!sheet) return;
  const columns = sheet.rows[0]?.length || 0;
  const body = referenceTable(el("referencePreview"), ["행", ...Array.from({length:columns}, (_, i) => String.fromCharCode(65+i))]);
  sheet.rows.forEach((row, i) => {
    const tr = body.insertRow();
    [i+1,...row].forEach(v => tr.append(referenceNode("td",v)));
  });
}
function connectReference(entry, container) {
  container.replaceChildren();
  const select = document.createElement("select");
  select.setAttribute("aria-label", entry.cell + "에 연결할 산출 행");
  select.add(new Option("자동 대조", ""));
  project.rows.forEach(row => select.add(new Option([row.scope,row.item,row.spec,quantityLabel(row)].filter(Boolean).join(" · "), row.id)));
  select.value = entry.manual ? entry.drawingRowId : "";
  const save = referenceNode("button","연결 저장");
  save.type = "button";
  save.onclick = () => run(async () => {
    const response = await request(endpoint("/reference-link"),{method:"PUT",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({id:project.reference.id,cell:entry.cell,rowId:select.value || null})});
    show(await response.json());
    message("도면 행 연결을 저장했습니다.", false, "referenceFeedback");
  }, "연결 중입니다.", "referenceFeedback");
  container.append(select,save);
}
function showReference(reset) {
  if (reset && project.id !== referenceProject) {
    referenceProject = project.id;
    referenceSheets = [];
    el("referencePanel").open = false;
    el("referenceFile").value = "";
    el("referenceForm").hidden = true;
    el("referenceFeedback").textContent = "";
  }
  const ref = project.reference;
  el("referenceReplaceLabel").hidden = !ref;
  el("referenceReplace").required = Boolean(ref);
  const box = el("referenceResults");
  box.replaceChildren();
  el("referenceSource").textContent = ref ? ref.name + " · " + ref.sheet + " · " + ref.rows.length + "행" : "";
  if (!ref) return;
  const body = referenceTable(box, ["원본 셀", "위치 · 품목 · 규격", "기준 수량", "도면 수량", "차이 (도면−기준)", "대조 결과", "도면 행"]);
  const drawings = new Map(project.rows.map(row => [row.id,row]));
  const format = (n,unit) => n == null ? "—" : n.toLocaleString("ko-KR",{maximumFractionDigits:12}) + " " + (unit || "");
  for (const entry of ref.rows) {
    const tr = body.insertRow();
    const drawing = drawings.get(entry.drawingRowId);
    [entry.cell, [entry.scope,entry.item,entry.spec].filter(Boolean).join(" · "), format(entry.quantity,entry.unit),
      format(entry.drawingQuantity,drawing?.unit),format(entry.difference,entry.unit),entry.result].forEach(v => tr.append(referenceNode("td",v)));
    if (entry.unitCell) tr.cells[2].append(referenceNode("small","단위 셀 " + entry.unitCell));
    const cell = tr.insertCell();
    if (project.rows.length) {
      const button = referenceNode("button",entry.manual ? "연결 수정" : "행 지정");
      button.onclick = () => connectReference(entry,cell);
      cell.append(button);
    }
  }
}
document.addEventListener("DOMContentLoaded", () => {
  for (const [key,title,type] of referenceFields) {
    const label = referenceNode("label",title);
    const input = document.createElement("input");
    input.name = key; input.type = type || "text";
    input.required = ["first","last","item","quantity"].includes(key);
    if (type === "number") {input.min = "1"; input.step = "1";}
    else { input.maxLength = key === "unitCell" ? 10 : 3; input.placeholder = key === "unitCell" ? "예: E12" : "예: B"; }
    label.append(input);el("referenceFields").append(label);
  }
  function resetMapping() {
    for (const [key] of referenceFields) el("referenceForm").elements.namedItem(key).value = "";
    el("referenceReplace").checked = false;
    showReferencePreview();
  }
  el("referenceSheet").onchange = resetMapping;
  el("referenceFile").onchange = () => {
    const file = el("referenceFile").files[0];
    el("referenceForm").hidden = true;
    if (!file) return;
    run(async () => {
      const response = await request(endpoint("/reference-preview"), {method:"POST",headers:{"X-Filename":encodeURIComponent(file.name)},body:file});
      if (el("referenceFile").files[0] !== file) return;
      referenceSheets = await response.json();
      el("referenceSheet").replaceChildren(...referenceSheets.map(sheet => new Option(sheet.name,sheet.name)));
      resetMapping();
      el("referenceForm").hidden = false;
      message("시트와 열을 선택하세요. 소계 행은 대조 범위에서 제외하세요.", false, "referenceFeedback");
    }, "원본 시트를 읽는 중입니다.", "referenceFeedback");
  };
  el("referenceForm").onsubmit = event => {
    event.preventDefault();
    const file = el("referenceFile").files[0];
    if (!file) return;
    const form = event.currentTarget;
    const mapping = {sheet:el("referenceSheet").value, previousId:project.reference?.id ?? null};
    for (const [key,,type] of referenceFields) {
      const input = form.elements.namedItem(key);
      mapping[key] = type === "number" ? input.valueAsNumber : input.value.trim().toUpperCase();
    }
    run(async () => {
      const response = await request(endpoint("/reference-import"),{method:"POST",body:file,
        headers:{"X-Filename":encodeURIComponent(file.name),"X-Reference-Mapping":encodeURIComponent(JSON.stringify(mapping))}});
      show(await response.json());
      el("referenceForm").hidden = true;
      el("referenceFile").value = "";
      message("선택한 기준 산출서 범위를 저장했습니다.", false, "referenceFeedback");
    }, "대조하는 중입니다.", "referenceFeedback");
  };
});
