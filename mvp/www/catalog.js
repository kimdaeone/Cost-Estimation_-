"use strict";

function catalogButton(label, action) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = label;
  button.onclick = action;
  return button;
}

function renderOffers(body, resource, index, invalidate) {
  if (!resource.offers?.length) {
    resource.offers = [{source:resource.priceSource || "", date:"", delivery:"",
      amount:resource.quoteAmount ?? resource.unitPrice ?? null, quantity:resource.quoteQuantity ?? 1}];
    resource.selectedOffer = 0;
  }
  const tr = body.insertRow();
  const cell = tr.insertCell();
  cell.colSpan = 5;
  const group = document.createElement("fieldset");
  group.className = "quote-comparison";
  const legend = document.createElement("legend");
  legend.textContent = resource.name + " 견적 비교 · 기준 단위 " + resource.unit;
  group.append(legend);
  resource.offers.forEach((offer, position) => {
    const line = document.createElement("div");
    line.className = "offer-line";
    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = "offer-" + index;
    radio.checked = position === resource.selectedOffer;
    radio.onchange = () => { resource.selectedOffer = position; invalidate(); };
    line.append(resourceLabel("견적 " + (position + 1) + " 적용", radio));
    const normalized = document.createElement("output");
    const update = () => {
      normalized.textContent = Number.isFinite(offer.amount) && offer.quantity > 0
        ? formatQuantity(offer.amount / offer.quantity) + "원/" + resource.unit : "—";
    };
    for (const [key,title,type] of [["source","견적 출처","text"],["date","견적일","date"],
      ["delivery","운반비 조건","text"],["amount","견적금액 (원)","number"],["quantity","기준수량 ("+resource.unit+")","number"]]) {
      const input = resourceInput(type, "offer-" + key, offer[key], true);
      if (key === "quantity") { input.min = ".000001"; input.max = "1000000000"; }
      input.oninput = () => { offer[key] = type === "number" ? input.valueAsNumber : input.value; update(); invalidate(); };
      line.append(resourceLabel(title,input));
    }
    update();
    line.append(resourceLabel("환산 단가",normalized));
    if (resource.offers.length > 1) line.append(catalogButton("견적 삭제", () => {
      resource.offers.splice(position,1);
      if (resource.selectedOffer === position) resource.selectedOffer = 0;
      else if (resource.selectedOffer > position) resource.selectedOffer--;
      renderResources(); estimateControls();
      const remaining = el("priceRows").querySelectorAll(`input[name="offer-${index}"]`);
      remaining[Math.min(position, remaining.length - 1)].focus();
    }));
    group.append(line);
  });
  const reason = resourceInput("text","offer-reason",resource.selectionReason,true);
  reason.oninput = () => { resource.selectionReason = reason.value; };
  group.append(resourceLabel("선택 이유",reason));
  if (resource.offers.length < 12) group.append(catalogButton("비교 견적 추가", () => {
    resource.offers.push({source:"",date:"",delivery:"",amount:null,quantity:1});
    renderResources(); estimateControls();
    const radios = el("priceRows").querySelectorAll(`input[name="offer-${index}"]`);
    radios[radios.length - 1].closest(".offer-line").querySelector(".resource-offer-source").focus();
  }));
  cell.append(group);
}

function selectedAssembly() {
  return (project?.assemblies || []).find(a => a.id === el("assemblySelect").value);
}

function selectAssembly() {
  const assembly = selectedAssembly();
  el("resourceSelect").replaceChildren();
  if (assembly) {
    if (assembly.unit === selectedRow()?.unit) el("resourceSelect").add(new Option("구성 전체", "all"));
    assembly.resources.forEach((r,i) => el("resourceSelect").add(new Option(r.name+" ("+r.unit+")", String(i))));
  }
  el("loadAssembly").disabled = !assembly;
}

function renderCatalog(row) {
  el("priceImpact").hidden = true;
  el("assemblyLibrary").hidden = !row;
  const assemblies = project.assemblies || [];
  const select = el("assemblySelect");
  const previous = select.value;
  select.replaceChildren(...assemblies.map(a => new Option(a.name+" · 품목 단위 "+a.unit,a.id)));
  if (assemblies.some(a => a.id === previous)) select.value = previous;
  selectAssembly();
  el("registerAssembly").disabled = !row?.resources?.length;
  const linked = new Map((row?.resources || []).filter(r => r.catalogId).map(r => [r.catalogId,r]));
  el("sharePrice").hidden = !linked.size;
  el("sharedResource").replaceChildren(...[...linked].map(([id,r]) => new Option(r.name+" ("+r.unit+")",id)));
}

async function catalogRequest(rowId, payload) {
  const response = await request(endpoint("/unit-price"), {method:"PUT", headers:{"Content-Type":"application/json"},
    body:JSON.stringify({rowId,...payload})});
  return response.json();
}

function initCatalog() {
  let preview;
  el("sharedResource").onchange = () => { el("priceImpact").hidden = true; };
  el("assemblySelect").onchange = selectAssembly;
  el("loadAssembly").onclick = () => {
    const assembly = selectedAssembly();
    const row = selectedRow();
    if (!assembly || !row) return;
    const draft = resourceDrafts.get(row.id);
    const value = el("resourceSelect").value;
    const incoming = value === "all" ? assembly.resources : [assembly.resources[Number(value)]];
    if (draft.length + incoming.length > 100) return message("자원은 100개까지 추가할 수 있습니다.", true, "estimateFeedback");
    for (const r of structuredClone(incoming)) {
      if (row.unit !== assembly.unit) r.usage = null;
      draft.push(r);
    }
    renderResources(); estimateControls();
    message("공통 구성을 불러왔습니다. 소요량을 확인한 후 구성을 저장하세요.", false, "estimateFeedback");
  };
  el("registerAssembly").onclick = () => {
    const row = selectedRow();
    const name = el("assemblyName").value.trim();
    if (!name) { el("assemblyName").focus(); return message("등록 이름을 입력하세요.",true,"estimateFeedback"); }
    run(async () => {
      const result = await catalogRequest(row.id,{operation:"saveAssembly",name});
      const draft = resourceDrafts.get(row.id);
      const saved = result.rows.find(r => r.id === row.id);
      // Preserve unsaved row edits. Bind only resources identical to the saved input.
      saved.resources.forEach((r,i) => {
        if (JSON.stringify(row.resources[i]) === JSON.stringify(draft[i])) draft[i].catalogId = r.catalogId;
      });
      resourceOrigins.set(row.id, saved.resources);
      show(result); el("assemblyName").value = "";
      message("프로젝트 공통 구성을 등록했습니다.",false,"estimateFeedback");
    },"구성을 등록하고 있습니다.","estimateFeedback");
  };
  el("previewPrice").onclick = () => {
    const row = selectedRow();
    const catalogId = el("sharedResource").value;
    run(async () => {
      const result = await catalogRequest(row.id,{operation:"previewPrice",catalogId});
      preview = {...result.pricePreview,catalogId,rowId:row.id};
      const box = el("impactRows"); box.replaceChildren();
      for (const impact of preview.impacts) {
        const check = document.createElement("input");
        check.type = "checkbox"; check.value = impact.rowId;
        const fmt = v => v == null ? "미산정" : formatQuantity(v)+"원";
        const diff = impact.before == null || impact.after == null ? "" : " · 차이 "+fmt(impact.after-impact.before);
        const label = document.createElement("label");
        label.append(check, " "+[impact.item,impact.scope,labels[impact.status]].filter(Boolean).join(" · ")+
          " / "+fmt(impact.before)+" → "+fmt(impact.after)+diff);
        box.append(label);
      }
      if (!preview.impacts.length) box.textContent = "변경할 다른 품목이 없습니다. 공통 구성의 단가를 갱신할 수 있습니다.";
      el("priceImpact").hidden = false;
      message("",false,"estimateFeedback");
    },"변경 금액을 확인하고 있습니다.","estimateFeedback");
  };
  el("cancelPrice").onclick = () => { preview = null; el("priceImpact").hidden = true; };
  el("applyPrice").onclick = () => {
    if (!preview) return;
    const {rowId,revision,catalogId} = preview;
    const targetIds = [...el("impactRows").querySelectorAll("input:checked")].map(i => i.value);
    for (const id of targetIds) {
      const draft = resourceDrafts.get(id);
      const saved = project.rows.find(r => r.id === id)?.resources || [];
      if (draft && JSON.stringify(draft) !== JSON.stringify(saved)) {
        return message("선택한 품목에 편집 중인 값이 있습니다. 먼저 구성과 단가를 저장하세요.",true,"estimateFeedback");
      }
    }
    run(async () => {
      const result = await catalogRequest(rowId,{operation:"applyPrice",catalogId,revision,targetIds});
      targetIds.forEach(id => resourceDrafts.delete(id));
      show(result);
      message("공통 구성과 선택한 "+targetIds.length+"개 품목의 단가를 변경했습니다.",false,"estimateFeedback");
    },"선택한 단가를 변경하고 있습니다.","estimateFeedback");
  };
}
