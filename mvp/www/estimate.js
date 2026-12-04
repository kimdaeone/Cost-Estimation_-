"use strict";

const estimateTabs = ["quantityTab", "compositionTab", "pricesTab"];
const resourceCategories = {material:"재료비", labor:"노무비", expense:"경비"};
const resourceDrafts = new Map();
const resourceOrigins = new Map();
let estimateTab = 0;
let estimateRowId = null;
let currentQuantityRow = null;

function setEstimateTab(index, focus = false) {
  estimateTab = index;
  estimateTabs.forEach((id, tabIndex) => {
    const tab = el(id);
    const active = tabIndex === index;
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active ? 0 : -1;
    el(tab.getAttribute("aria-controls")).hidden = !active;
  });
  el("costSelection").hidden = index === 0 || !project?.rows.length;
  if (focus) el(estimateTabs[index]).focus();
}

function quantityFields() {
  return {trade:el("editTrade").value.trim(), item:el("editItem").value.trim(), scope:el("editQuantityScope").value.trim(),
    spec:el("editSpec").value.trim(), quantity:el("editQuantity").valueAsNumber, reason:el("quantityReason").value.trim()};
}

function syncQuantityReason() {
  const quantity = el("editQuantity").valueAsNumber;
  const changed = Number.isFinite(quantity) && quantity !== selectedRow()?.quantity;
  el("quantityReason").required = changed;
  el("quantityReasonField").hidden = !changed;
}

function estimateControls() {
  el("estimateDownload").disabled = busy || !project;
  el("estimateDownloadHelp").textContent = `산출 품목 ${project?.rows.length || 0}건을 저장합니다. 금액 합계에는 단가를 입력한 승인 품목만 포함합니다.`;
  el("costItem").disabled = busy;
  for (const form of ["quantityEdit", "compositionForm", "pricesForm"]) {
    for (const input of el(form).elements) input.disabled = busy || input.hasAttribute("data-inactive");
  }
  el("addResource").disabled = busy || (resourceDrafts.get(selectedRow()?.id)?.length || 0) >= 100;
}

function showQuantityEditor(row, reset) {
  el("quantityEditToggle").hidden = !row;
  if (!row) return;
  if (reset || !currentQuantityRow || ["id", "trade", "item", "scope", "spec", "quantity", "quantityOverrideReason"]
    .some(key => currentQuantityRow[key] !== row[key])) {
    if (currentQuantityRow?.id !== row.id || reset) el("quantityEditToggle").open = false;
    currentQuantityRow = row;
    el("editTrade").value = row.trade || "";
    el("editItem").value = row.item;
    el("editQuantityScope").value = row.scope || "";
    el("editSpec").value = row.spec || "";
    el("editQuantity").value = row.quantity ?? "";
    el("editQuantity").required = Number.isFinite(row.quantity);
    el("editQuantityUnit").textContent = row.unit ? "(" + row.unit + ")" : "";
    el("quantityReason").value = "";
    el("originalQuantity").textContent = Number.isFinite(row.originalQuantity)
      ? "원래 산출 수량 " + formatQuantity(row.originalQuantity) + " " + row.unit : "";
    syncQuantityReason();
  }
}

function rowEstimate(row) {
  return project.estimate?.rows?.find(entry => entry.rowId === row?.id)
    || project.estimate?.draftRows?.find(entry => entry.rowId === row?.id);
}

function showEstimate(reset = false) {
  if (reset) {
    resourceDrafts.clear();
    resourceOrigins.clear();
    estimateRowId = null;
    message("", false, "estimateFeedback");
    setEstimateTab(0);
  }
  const row = selectedRow();
  showQuantityEditor(row, reset);
  const itemSelect = el("costItem");
  itemSelect.replaceChildren(...project.rows.map(item =>
    new Option([item.item, item.scope, labels[item.status]].filter(Boolean).join(" · "), item.id)));
  itemSelect.value = row?.id || "";
  el("costSelection").hidden = estimateTab === 0 || !row;
  el("compositionForm").hidden = !row;
  el("compositionEmpty").hidden = !!row;
  if (row && !resourceDrafts.has(row.id)) {
    resourceOrigins.set(row.id, row.resources || []);
    resourceDrafts.set(row.id, structuredClone(row.resources || []));
    estimateRowId = null;
  }
  if (estimateRowId !== (row?.id || "")) {
    estimateRowId = row?.id || "";
    renderResources();
  }
  renderCatalog(row);
  const cost = rowEstimate(row);
  let summary = "품목을 승인하면 내역서 엑셀에 반영됩니다.";
  if (cost) {
    summary = cost.pricingStatus === "priced"
      ? "저장한 일위대가 " + formatQuantity(cost.unitRate) + "원"
      : "단가 확인 필요";
    if (Number.isFinite(cost.amount)) summary += " · 품목 금액 " + formatQuantity(cost.amount) + "원";
    if (row.status !== "approved") summary += " · 승인 후 내역 합계에 반영";
  }
  el("costSummary").textContent = summary;
}

function resourceInput(type, field, value, required = false) {
  const input = document.createElement("input");
  input.type = type;
  input.className = "resource-" + field;
  input.value = value ?? "";
  input.required = required;
  if (type === "number") {
    input.inputMode = "decimal";
    input.step = ".000001";
    input.min = "0";
    input.max = field === "usage" ? "1000000000" : "1000000000000";
  } else {
    input.maxLength = 500;
  }
  return input;
}

function resourceLabel(text, input) {
  const label = document.createElement("label");
  const caption = document.createElement("span");
  caption.textContent = text;
  label.append(caption, input);
  return label;
}

function resourceTable(container, headings) {
  const table = document.createElement("table");
  table.setAttribute("role", "table");
  const head = table.createTHead().insertRow();
  for (const title of headings) {
    const th = document.createElement("th");
    th.scope = "col";
    th.textContent = title;
    head.append(th);
  }
  container.replaceChildren(table);
  container.tabIndex = 0;
  return table.createTBody();
}

function resourceCell(row, content, className = "") {
  const cell = row.insertCell();
  cell.className = className;
  cell.append(content);
  return cell;
}

function renderResources() {
  const row = selectedRow();
  const draft = resourceDrafts.get(row?.id) || [];
  const calculated = rowEstimate(row)?.resources || [];
  const composition = el("compositionRows");
  const prices = el("priceRows");
  composition.replaceChildren();
  prices.replaceChildren();
  composition.hidden = !draft.length;
  el("pricesForm").hidden = !draft.length;
  el("pricesEmpty").hidden = !!draft.length;
  el("pricesEmpty").textContent = row ? "일위대가표에서 구성을 추가하세요." : "물량산출서에서 품목을 선택하거나 추가하세요.";
  if (!draft.length) return;
  const compositionBody = resourceTable(composition, ["구분", "구성 이름", "단위", "소요량", "자원 단가 (원)", "구성 금액 (원)", "관리"]);
  const pricesBody = resourceTable(prices, ["구성 이름 · 단위", "입력 방식", "금액 · 기준수량", "단가 근거", "적용 단가 (원)"]);
  for (const [index, resource] of draft.entries()) {
    const group = compositionBody.insertRow();
    const resourceNumber = "구성 " + (index + 1);
    const category = document.createElement("select");
    category.className = "resource-category";
    for (const [value, text] of Object.entries(resourceCategories)) category.add(new Option(text, value));
    category.value = resource.category;
    const name = resourceInput("text", "name", resource.name, true);
    const unit = resourceInput("text", "unit", resource.unit, true);
    const usage = resourceInput("number", "usage", resource.usage, true);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "삭제";
    remove.setAttribute("aria-label", resourceNumber + " 삭제");
    remove.onclick = () => {
      draft.splice(index, 1);
      renderResources();
      estimateControls();
      (composition.querySelectorAll(".resource-name")[index] || el("addResource")).focus();
    };
    resourceCell(group, resourceLabel("구분", category), "resource-category-cell");
    resourceCell(group, resourceLabel("구성 이름", name), "resource-name-cell");
    resourceCell(group, resourceLabel("단위", unit), "resource-unit-cell");
    resourceCell(group, resourceLabel("소요량", usage), "resource-number-cell");
    const unitRate = document.createElement("output");
    const formula = document.createElement("output");
    formula.className = "resource-formula";
    resourceCell(group, resourceLabel("자원 단가 (원)", unitRate), "resource-number-cell");
    resourceCell(group, resourceLabel("구성 금액 (원)", formula), "resource-number-cell");
    resourceCell(group, remove);

    const priceGroup = pricesBody.insertRow();
    const priceLegend = document.createElement("strong");
    resourceCell(priceGroup, resourceLabel("구성 이름 · 단위", priceLegend), "resource-name-cell");
    const price = resourceInput("number", "price", resource.unitPrice);
    const source = resourceInput("text", "source", resource.priceSource);
    const mode = document.createElement("select");
    mode.className = "resource-price-mode";
    mode.add(new Option("직접 입력", "direct"));
    mode.add(new Option("견적 환산", "quote"));
    mode.add(new Option("복수 견적 비교", "compare"));
    mode.value = resource.priceMode || (resource.offers?.length ? "compare" : resource.quoteAmount != null ? "quote" : "direct");
    const amount = resourceInput("number", "quote-amount", resource.quoteAmount);
    const quantity = resourceInput("number", "quote-quantity", resource.quoteQuantity);
    quantity.min = ".000001";
    quantity.max = "1000000000";
    const directLabel = resourceLabel("단가 (원)", price);
    const amountLabel = resourceLabel("견적금액 (원)", amount);
    const quantityLabel = resourceLabel("견적 기준수량", quantity);
    const applied = document.createElement("output");
    applied.className = "resource-applied";
    const saved = row.resources?.[index];
    const matches = saved && mode.value === (saved.offers?.length ? "compare" : saved.quoteAmount != null ? "quote" : "direct")
      && JSON.stringify(saved.offers || []) === JSON.stringify(resource.offers || [])
      && saved.selectedOffer === resource.selectedOffer && ["category", "name", "unit", "usage", "unitPrice", "priceSource", "quoteAmount", "quoteQuantity"]
      .every(key => (saved[key] ?? null) === (resource[key] ?? null));
    const rate = matches ? calculated[index]?.appliedUnitPrice : null;
    const cost = matches ? calculated[index]?.extendedCost : null;
    applied.textContent = unitRate.textContent = Number.isFinite(rate) ? formatQuantity(rate) : "—";
    formula.textContent = Number.isFinite(cost) ? formatQuantity(cost) : "—";
    const invalidate = () => {
      applied.textContent = unitRate.textContent = formula.textContent = "—";
    };
    const updateMode = () => {
      const comparison = mode.value === "compare";
      const quoted = mode.value === "quote";
      for (const [label, input] of [[directLabel, price], [amountLabel, amount], [quantityLabel, quantity]]) {
        const active = !comparison && (input === price ? !quoted : quoted);
        label.hidden = !active;
        input.toggleAttribute("data-inactive", !active);
        input.disabled = !active || busy;
      }
      amount.required = quantity.required = quoted;
      source.required = !comparison && (quoted || price.value !== "");
      source.toggleAttribute("data-inactive", comparison);
      source.disabled = comparison || busy;
    };
    const priceLabel = () => {
      priceLegend.textContent = [resource.name || resourceNumber,
        resource.unit && "(" + resource.unit + ")"].filter(Boolean).join(" · ");
    };
    priceLabel();
    updateMode();
    resourceCell(priceGroup, resourceLabel("입력 방식", mode), "resource-mode-cell");
    const inputs = document.createElement("div");
    inputs.className = "resource-price-inputs";
    inputs.append(directLabel, amountLabel, quantityLabel);
    resourceCell(priceGroup, inputs, "resource-quote-cell");
    resourceCell(priceGroup, resourceLabel("단가 근거", source), "resource-source-cell");
    resourceCell(priceGroup, resourceLabel("적용 단가 (원)", applied), "resource-number-cell");
    category.onchange = () => { resource.category = category.value; invalidate(); priceLabel(); };
    name.oninput = () => { resource.name = name.value; invalidate(); priceLabel(); };
    unit.oninput = () => { resource.unit = unit.value; invalidate(); priceLabel(); };
    usage.oninput = () => { resource.usage = usage.valueAsNumber; invalidate(); };
    mode.onchange = () => {
      resource.priceMode = mode.value;
      renderResources();
      estimateControls();
      prices.querySelectorAll(".resource-price-mode")[index].focus();
    };
    price.oninput = () => {
      resource.unitPrice = price.valueAsNumber;
      invalidate();
      updateMode();
    };
    amount.oninput = () => { resource.quoteAmount = amount.valueAsNumber; invalidate(); };
    quantity.oninput = () => { resource.quoteQuantity = quantity.valueAsNumber; invalidate(); };
    source.oninput = () => { resource.priceSource = source.value; invalidate(); };
    if (mode.value === "compare") renderOffers(pricesBody, resource, index, invalidate);
  }
}

function saveResources(event) {
  event.preventDefault();
  const row = selectedRow();
  if (!row) return;
  const compositionForm = el("compositionForm");
  const pricesForm = el("pricesForm");
  if (!compositionForm.checkValidity()) {
    setEstimateTab(1);
    compositionForm.reportValidity();
    return;
  }
  if (!pricesForm.checkValidity()) {
    setEstimateTab(2);
    pricesForm.reportValidity();
    return;
  }
  const resources = resourceDrafts.get(row.id).map(value => {
    const quoted = value.priceMode ? value.priceMode === "quote" : value.quoteAmount != null;
    const compared = value.priceMode ? value.priceMode === "compare" : !!value.offers?.length;
    const master = (project.assemblies || []).flatMap(entry => entry.resources).find(r => r.catalogId === value.catalogId);
    const link = master && ["name","unit","category"].every(k => value[k] === master[k]) ? {catalogId:value.catalogId} : {};
    const offer = compared ? {offers:value.offers, selectedOffer:value.selectedOffer, selectionReason:value.selectionReason} : {};
    return {...link, ...offer, category:value.category, name:value.name.trim(), unit:value.unit.trim(), usage:value.usage,
      unitPrice:!compared && !quoted && Number.isFinite(value.unitPrice) ? value.unitPrice : null,
      quoteAmount:!compared && quoted ? value.quoteAmount : null, quoteQuantity:!compared && quoted ? value.quoteQuantity : null,
      priceSource:value.priceSource.trim()};
  });
  run(async () => {
    const response = await request(endpoint("/unit-price"), {method:"PUT", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({rowId:row.id, resources, previousResources:resourceOrigins.get(row.id) || []})});
    const updated = await response.json();
    resourceDrafts.delete(row.id);
    show(updated);
    message("구성과 단가를 저장했습니다.", false, "estimateFeedback");
    el(estimateTabs[estimateTab]).focus();
  }, "구성과 단가를 저장하고 있습니다.", "estimateFeedback");
}

function initEstimate() {
  initCatalog();
  estimateTabs.forEach((id, index) => {
    const tab = el(id);
    tab.onclick = () => setEstimateTab(index);
    tab.onkeydown = event => {
      const last = estimateTabs.length - 1;
      const keys = {ArrowLeft:(index+last) % estimateTabs.length, ArrowRight:(index+1) % estimateTabs.length, Home:0, End:last};
      if (!(event.key in keys)) return;
      event.preventDefault();
      setEstimateTab(keys[event.key], true);
    };
  });
  el("costItem").onchange = () => chooseRow(el("costItem").value, false);
  el("estimateDownload").onclick = () => { el("exportDialog").close(); download("estimate", "estimateFeedback"); };
  el("editQuantity").oninput = syncQuantityReason;
  el("quantityEdit").onsubmit = event => {
    event.preventDefault();
    const row = selectedRow();
    if (!row) return;
    const fields = quantityFields();
    if (!Number.isFinite(fields.quantity) || fields.quantity === row.quantity) {
      delete fields.quantity;
      delete fields.reason;
    }
    run(async () => {
      const response = await request(endpoint("/quantity"), {method:"PUT", headers:{"Content-Type":"application/json"},
        body:JSON.stringify({rowId:row.id, ...fields})});
      show(await response.json());
      message("품목과 수량을 저장했습니다.", false, "estimateFeedback");
      el("quantityEditToggle").querySelector("summary").focus();
    }, "품목과 수량을 저장하고 있습니다.", "estimateFeedback");
  };
  el("addResource").onclick = () => {
    const draft = resourceDrafts.get(selectedRow()?.id);
    if (!draft || draft.length >= 100) return;
    draft.push({category:"material", name:"", unit:"", usage:null, unitPrice:null, priceSource:""});
    renderResources();
    estimateControls();
    el("compositionRows").querySelector("tr:last-child .resource-name")?.focus();
  };
  el("compositionForm").onsubmit = saveResources;
  el("pricesForm").onsubmit = saveResources;
}
