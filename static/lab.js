"use strict";

const byId = (id) => document.getElementById(id);
const config = JSON.parse(byId("app-config").textContent);
const fieldLabels = {
  batch_id: "批次 ID", record_id: "检验记录 ID", inspection_date: "检验日期",
  decision: "已有判定", result_state: "结果状态", stage: "检验阶段",
  confirmation_status: "确认状态", value_mg_kg: "检测值 (mg/kg)", external_code: "外部短号",
  category: "品类", supplier_id: "供应商编号", supplier_name: "供应商", record_count: "检验记录",
};
const ledgerFields = ["batch_id", "external_code", "category", "supplier_id", "supplier_name", "record_count"];
const recordFields = ["record_id", "inspection_date", "stage", "confirmation_status", "value_mg_kg", "result_state", "decision"];
const panels = {query: "智能查询", ledger: "批次台账", association: "批次记录关联", retrieval: "报告语义检索", modules: "扩展功能"};
const role = () => byId("role").value;
let activePanel = "query";
const models = config.models;
let model = models[config.model];
let candidate = null;
let queryVersion = 0;
let workspaceVersion = 0;
let ledgerVersion = 0;
let detailVersion = 0;
let working = false;
let ledgerPage = 1;
let ledgerFilters = {q: "", supplier: ""};
let attempts = [];

async function requestJSON(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  });
  const type = response.headers.get("content-type") || "";
  if (!type.includes("application/json")) throw new Error("暂时无法读取服务响应，请重试。");
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "请求失败，请重试。");
  return result;
}

function scopedPath(path, filters = {}) {
  return path + "?" + new URLSearchParams({role: role(), ...filters});
}

function notice(id, message = "", failed = false) {
  const item = byId(id);
  item.textContent = message;
  item.classList.toggle("error", failed);
}

function emptyMessage(id, message) {
  const text = document.createElement("p");
  text.className = "empty";
  text.textContent = message;
  byId(id).replaceChildren(text);
}

function renderTable(id, columns, rows, options = {}) {
  if (!rows.length) {
    emptyMessage(id, options.empty || "没有符合查询条件的记录。");
    return;
  }
  const table = document.createElement("table");
  const heading = table.createTHead().insertRow();
  const body = table.createTBody();
  const keys = columns.map((key) => key.toLowerCase());
  for (const [i, key] of keys.entries()) {
    const cell = document.createElement("th");
    cell.scope = "col";
    cell.textContent = fieldLabels[key] || columns[i];
    heading.append(cell);
  }
  const recordIndex = keys.indexOf("record_id");
  for (const row of rows) {
    const line = body.insertRow();
    if (options.highlight && row[recordIndex] === options.highlight) line.classList.add("highlight");
    row.forEach((value, index) => {
      const key = keys[index];
      const cell = line.insertCell();
      if (options.batchLinks && key === "batch_id" && typeof value === "string") {
        const link = document.createElement("button");
        link.type = "button";
        link.className = "cell-link";
        link.textContent = value;
        link.addEventListener("click", () => openBatch(value, row[recordIndex]));
        cell.append(link);
      } else if (key === "decision" && value) {
        const badge = document.createElement("span");
        badge.className = value === "不合格" ? "decision fail" : "decision";
        badge.textContent = value;
        cell.append(badge);
      } else {
        cell.textContent = value ?? (key === "decision" ? "无判定" : "—");
      }
    });
  }
  byId(id).replaceChildren(table);
}

function renderExamples() {
  const subjects = {
    s01: ["S01", "B01"],
    course: ["S02", "B02"],
    extended: ["S03", "B03-05"],
  }[role()];
  byId("query-examples").hidden = !subjects;
  if (!subjects) return;
  for (const button of document.querySelectorAll(".example")) {
    button.textContent = button.dataset.question.replace("{supplier}", subjects[0]).replace("{batch}", subjects[1]);
  }
}

function renderModel() {
  byId("model-provider").value = model.provider;
  byId("active-model-label").textContent = model.label;
  byId("model-vendor").textContent = model.vendor + " · " + model.label;
  const credentialNames = {spark: "Spark Lite APIPassword", glm: "智谱 API Key", openrouter: "OpenRouter API Key"};
  byId("credential-label").textContent = credentialNames[model.provider];
  byId("model-dot").classList.toggle("off", !model.verified);
  byId("model-control").textContent = model.verified ? "模型已连接" : "模型连接";
  byId("model-state-text").textContent = model.verified ? "连接已验证" :
    model.configured ? "已配置密钥，待验证" : "尚未配置密钥";
  byId("query-hint").textContent = model.configured
    ? "生成的 SQL 经确认后以当前角色只读执行。"
    : "先配置模型连接，即可生成候选 SQL。";
}

function updateQueryButtons() {
  byId("generate").disabled = working || role() === "guest";
  byId("run").disabled = working || !candidate || !byId("reviewed").checked || !byId("candidate-sql").value.trim();
  byId("export").disabled = attempts.length === 0;
}

function resetQuery() {
  queryVersion++;
  candidate = null;
  attempts = [];
  byId("candidate-card").hidden = true;
  byId("reviewed").checked = false;
  byId("result-count").textContent = "等待执行查询";
  emptyMessage("query-results", "执行后将在这里显示数据库结果。");
  notice("query-notice", role() === "guest" ? "访客没有查询权限。" : "", role() === "guest");
  notice("run-notice");
  updateQueryButtons();
}

async function loadWorkspace() {
  const version = ++workspaceVersion;
  const counters = ["supplier-count", "batch-count", "record-count"];
  for (const id of counters) byId(id).textContent = "—";
  const menu = byId("ledger-supplier");
  menu.replaceChildren(new Option("全部可见供应商", ""));
  try {
    const {suppliers, counts} = await requestJSON(scopedPath("/api/workspace"));
    if (version !== workspaceVersion) return;
    [suppliers.length, counts.batches, counts.records].forEach((value, i) => {
      byId(counters[i]).textContent = value.toLocaleString("zh-CN");
    });
    for (const supplier of suppliers) {
      menu.add(new Option(supplier.supplier_id + " · " + supplier.name, supplier.supplier_id));
    }
    menu.value = ledgerFilters.supplier;
  } catch (error) {
    if (version === workspaceVersion && role() !== "guest") notice("query-notice", error.message, true);
  }
}

async function loadLedger(page) {
  const version = ++ledgerVersion;
  byId("previous").disabled = true;
  byId("next").disabled = true;
  byId("ledger-total").textContent = "";
  notice("ledger-notice", "正在读取批次…");
  byId("ledger-table").replaceChildren();
  try {
    const result = await requestJSON(scopedPath("/api/batches", {...ledgerFilters, page}));
    if (version !== ledgerVersion) return;
    ledgerPage = result.page;
    const pages = Math.max(1, Math.ceil(result.total / result.page_size));
    notice("ledger-notice");
    renderTable("ledger-table", ledgerFields, result.rows.map((row) => ledgerFields.map((key) => row[key])), {
      batchLinks: true, empty: "没有符合筛选条件的批次。",
    });
    byId("ledger-total").textContent = "共 " + result.total + " 个批次 · 第 " + ledgerPage + " / " + pages + " 页";
    byId("previous").disabled = ledgerPage <= 1;
    byId("next").disabled = ledgerPage >= pages;
  } catch (error) {
    if (version === ledgerVersion) notice("ledger-notice", error.message, true);
  }
}

async function openBatch(batchId, selectedRecord) {
  const version = ++detailVersion;
  const dialog = byId("batch-dialog");
  byId("batch-title").textContent = "批次 " + batchId;
  byId("batch-meta").replaceChildren();
  byId("batch-records").replaceChildren();
  notice("detail-notice", "正在读取检验记录…");
  if (!dialog.open) dialog.showModal();
  try {
    const {batch, records} = await requestJSON(scopedPath("/api/batches/" + encodeURIComponent(batchId)));
    if (version !== detailVersion || !dialog.open) return;
    notice("detail-notice");
    for (const key of ["supplier_id", "supplier_name", "category", "external_code"]) {
      const pair = document.createElement("div");
      const name = document.createElement("dt");
      const value = document.createElement("dd");
      name.textContent = fieldLabels[key];
      value.textContent = batch[key] || "—";
      pair.append(name, value);
      byId("batch-meta").append(pair);
    }
    renderTable("batch-records", recordFields, records.map((row) => recordFields.map((key) => row[key])), {
      highlight: selectedRecord, empty: "这个批次没有可见的已确认检验记录。",
    });
  } catch (error) {
    if (version === detailVersion && dialog.open) notice("detail-notice", error.message, true);
  }
}

function showPanel() {
  const panel = window.location.hash.slice(1);
  activePanel = Object.hasOwn(panels, panel) ? panel : "query";
  byId("breadcrumb").textContent = panels[activePanel];
  for (const view of document.querySelectorAll(".view")) view.hidden = view.id !== "view-" + activePanel;
  for (const button of document.querySelectorAll(".nav-item")) {
    const active = button.dataset.panel === activePanel;
    button.classList.toggle("selected", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  if (activePanel === "ledger") loadLedger(ledgerPage);
}

function openModel() {
  notice("model-notice");
  if (!byId("model-dialog").open) byId("model-dialog").showModal();
}

window.addEventListener("hashchange", showPanel);
document.querySelectorAll(".nav-item").forEach((button) => {
  button.addEventListener("click", () => { window.location.hash = button.dataset.panel; });
});
document.querySelectorAll("[data-close]").forEach((button) => {
  button.addEventListener("click", () => byId(button.dataset.close).close());
});
byId("batch-dialog").addEventListener("close", () => { detailVersion++; });
byId("model-dialog").addEventListener("close", () => { byId("api-key").value = ""; });
byId("open-model").addEventListener("click", openModel);
byId("active-model-label").addEventListener("click", openModel);
byId("model-provider").addEventListener("change", (event) => {
  model = models[event.target.value];
  byId("api-key").value = "";
  notice("model-notice");
  resetQuery();
  renderModel();
});
byId("model-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  byId("test-model").disabled = true;
  byId("model-provider").disabled = true;
  notice("model-notice", "正在连接 " + model.label + "…");
  try {
    model = await requestJSON("/api/model/connection", {provider: model.provider, key: byId("api-key").value});
    models[model.provider] = model;
    byId("api-key").value = "";
    renderModel();
    notice("model-notice", model.label + " 连接成功。");
  } catch (error) {
    notice("model-notice", error.message, true);
  } finally {
    byId("test-model").disabled = false;
    byId("model-provider").disabled = false;
  }
});
byId("role").addEventListener("change", () => {
  if (byId("batch-dialog").open) byId("batch-dialog").close();
  resetQuery();
  renderExamples();
  ledgerFilters = {q: "", supplier: ""};
  ledgerPage = 1;
  byId("ledger-keyword").value = "";
  loadWorkspace();
  if (activePanel === "ledger") loadLedger(1);
});
byId("ledger-form").addEventListener("submit", (event) => {
  event.preventDefault();
  ledgerFilters = {q: byId("ledger-keyword").value.trim(), supplier: byId("ledger-supplier").value};
  loadLedger(1);
});
byId("previous").addEventListener("click", () => loadLedger(ledgerPage - 1));
byId("next").addEventListener("click", () => loadLedger(ledgerPage + 1));

byId("query-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (working || role() === "guest" || !byId("question").value.trim()) return;
  if (!model.configured) {
    openModel();
    return;
  }
  resetQuery();
  const version = queryVersion;
  const question = byId("question").value.trim();
  working = true;
  updateQueryButtons();
  notice("query-notice", "正在生成候选 SQL…");
  try {
    const response = await requestJSON("/api/generate", {role: role(), question, provider: model.provider});
    if (version !== queryVersion) return;
    model.verified = true;
    renderModel();
    if (response.clarification) {
      notice("query-notice", response.clarification);
      return;
    }
    candidate = {...response, question, role: role()};
    byId("candidate-model").textContent = response.model === response.requested_model
      ? model.label : response.model;
    byId("candidate-sql").value = response.sql;
    byId("model-raw").textContent = response.raw;
    byId("candidate-card").hidden = false;
    notice("query-notice");
    if (response.validation_error) notice("run-notice", response.validation_error, true);
    byId("candidate-sql").focus({preventScroll: true});
  } catch (error) {
    if (version === queryVersion) notice("query-notice", error.message, true);
  } finally {
    working = false;
    updateQueryButtons();
  }
});

for (const button of document.querySelectorAll(".example")) {
  button.addEventListener("click", () => {
    const question = byId("question");
    question.value = button.textContent;
    resetQuery();
    question.focus();
  });
}
byId("question").addEventListener("input", resetQuery);
byId("candidate-sql").addEventListener("input", () => {
  byId("reviewed").checked = false;
  notice("run-notice");
  updateQueryButtons();
});
byId("reviewed").addEventListener("change", updateQueryButtons);
byId("run").addEventListener("click", async () => {
  if (working || !candidate || !byId("reviewed").checked) return;
  const version = queryVersion;
  const sql = byId("candidate-sql").value.trim();
  working = true;
  byId("candidate-sql").readOnly = true;
  updateQueryButtons();
  notice("run-notice", "正在执行只读查询…");
  try {
    const result = await requestJSON("/api/run", {role: role(), sql, reviewed: true});
    if (version !== queryVersion) return;
    attempts.push({sql, executedAt: new Date().toISOString(), result});
    byId("result-count").textContent = "MySQL 返回 " + result.count + " 行";
    renderTable("query-results", result.columns, result.rows, {batchLinks: true});
    notice("run-notice", "查询已执行。");
  } catch (error) {
    if (version === queryVersion) {
      attempts.push({sql, executedAt: new Date().toISOString(), error: error.message});
      byId("result-count").textContent = "查询执行失败";
      emptyMessage("query-results", "请检查候选 SQL 后重新执行。");
      notice("run-notice", error.message, true);
    }
  } finally {
    byId("candidate-sql").readOnly = false;
    working = false;
    updateQueryButtons();
  }
});

byId("export").addEventListener("click", () => {
  if (!candidate || !attempts.length) return;
  const json = JSON.stringify({dataVersion: config.version, candidate, attempts}, null, 2);
  const url = URL.createObjectURL(new Blob([json], {type: "application/json"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = "trace-query-record.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

showPanel();
renderExamples();
renderModel();
resetQuery();
loadWorkspace();
