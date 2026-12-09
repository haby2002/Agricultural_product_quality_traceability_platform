(() => {
  const states = {ready: "可确认", pending: "待核", confirmed: "已关联"};
  const panel = byId("view-association");
  const dialog = byId("association-detail");
  const selection = new Set();
  let filters = {q: "", state: ""};
  let page = 1;
  let listVersion = 0;
  let detailVersion = 0;
  let detail = null;

  function renderSelection() {
    const button = byId("association-confirm");
    button.disabled = selection.size === 0;
    button.textContent = selection.size ? "确认所选关联（" + selection.size + "）" : "确认所选关联";
  }

  function renderRows(items) {
    const area = byId("association-table");
    if (!items.length) {
      emptyMessage("association-table", "没有符合筛选条件的来源。");
      return;
    }
    const table = document.createElement("table");
    const header = table.createTHead().insertRow();
    for (const label of ["选择", "来源 ID", "报告 ID", "供应商", "原始短号", "检验确认", "关联状态", "内部批次"]) {
      const th = document.createElement("th");
      th.scope = "col";
      th.textContent = label;
      header.append(th);
    }
    const body = table.createTBody();
    for (const item of items) {
      const row = body.insertRow();
      if (item.state === "ready") {
        const check = document.createElement("input");
        check.type = "checkbox";
        check.setAttribute("aria-label", "选择 " + item.source_id);
        check.addEventListener("change", () => {
          if (check.checked) selection.add(item.source_id);
          else selection.delete(item.source_id);
          renderSelection();
        });
        row.insertCell().append(check);
      } else {
        row.insertCell();
      }
      const link = document.createElement("button");
      link.type = "button";
      link.className = "cell-link";
      link.textContent = item.source_id;
      link.addEventListener("click", () => openSource(item.source_id));
      row.insertCell().append(link);
      for (const value of [item.report_id, item.supplier_hint, item.external_code, item.inspection_status, states[item.state],
        item.batch_id || (item.proposed_batch_id ? "建议 " + item.proposed_batch_id : "")]) {
        row.insertCell().textContent = value || "—";
      }
    }
    area.replaceChildren(table);
  }

  async function load(nextPage, message = "") {
    const version = ++listVersion;
    selection.clear();
    renderSelection();
    byId("association-prev").disabled = true;
    byId("association-next").disabled = true;
    byId("association-export").disabled = true;
    byId("association-table").replaceChildren();
    byId("association-total").textContent = "";
    notice("association-notice", "正在读取来源…");
    try {
      const result = await requestJSON(scopedPath("/api/associations", {...filters, page: nextPage}));
      if (version !== listVersion) return;
      page = result.page;
      const pages = Math.max(1, Math.ceil(result.total / result.page_size));
      renderRows(result.rows);
      byId("association-total").textContent = "共 " + result.total + " 条来源 · 第 " + page + " / " + pages + " 页";
      byId("association-prev").disabled = page <= 1;
      byId("association-next").disabled = page >= pages;
      byId("association-export").disabled = result.total === 0;
      notice("association-notice", message);
    } catch (error) {
      if (version === listVersion) notice("association-notice", error.message, true);
    }
  }

  function renderSource(item) {
    const meta = byId("association-details");
    meta.replaceChildren();
    const fields = {
      报告: item.report_id, 供应商线索: item.supplier_hint, 原短号: item.external_code,
      标准短号: item.normalized_code, 检验日期: item.inspection_date, 检验阶段: item.stage,
      检验确认: item.inspection_status, 关联状态: states[item.state], 已关联批次: item.batch_id,
    };
    for (const [key, value] of Object.entries(fields)) {
      const pair = document.createElement("div");
      const name = document.createElement("dt");
      name.textContent = key;
      const field = document.createElement("dd");
      field.textContent = value || "—";
      pair.append(name, field);
      meta.append(pair);
    }
    renderTable("association-methods", ["匹配规则", "推得批次", "与人工参照对照"],
      item.comparison.map(rule => [
        rule.name,
        rule.batch_id || (rule.top_candidate ? "待核，首选 " + rule.top_candidate : "待核"),
        rule.reference_rank ? rule.outcome + " · 人工参照第 " + rule.reference_rank + " 位" : rule.outcome,
      ]));
    const lines = [];
    if (item.evidence) lines.push("关联依据：" + item.evidence);
    if (item.state === "pending") lines.push(item.reason + "。" + item.required_evidence);
    if (item.candidates.length) lines.push("精确候选 " + item.candidates.map(batch => batch.batch_id).join("、"));
    if (item.ranking.length) lines.push("相似度候选 " + item.ranking.map(batch => batch.batch_id + "（" + batch.score + "）").join("、") + "。排序用于复核。");
    byId("association-candidates").textContent = lines.join("\n");
    const confirmed = (item.extractions || []).filter(row => row.state === "confirmed" && row.validation.valid);
    const sourceMode = extractionTransfer?.source_id === item.source_id && extractionTransfer.role === role();
    byId("association-extractions").textContent = confirmed.length
      ? "案例一已确认的候选：\n" + confirmed.map(row => row.paragraph_id + " · " + JSON.stringify(row.reviewed_candidate) + " · 标准化 " + JSON.stringify(row.validation.normalized)).join("\n")
      : sourceMode ? "此来源还没有案例一已确认的检测结果，请先完成抽取核验，再确认关联。" : "当前使用来源清单独立练习关联；也可先抽取本报告。";
    byId("association-to-query").disabled = !item.batch_id;
    const paragraphs = byId("association-paragraphs");
    paragraphs.replaceChildren();
    for (const paragraph of item.paragraphs) {
      const p = document.createElement("p");
      const id = document.createElement("strong");
      id.textContent = paragraph.paragraph_id + " ";
      p.append(id, document.createTextNode(paragraph.content));
      paragraphs.append(p);
    }
    byId("association-verified").value = item.review?.batch_id ?? item.batch_id ?? item.proposed_batch_id ?? "";
    byId("association-evidence").value = item.review?.evidence ?? "";
    byId("association-save-verified").disabled = item.state === "confirmed";
    byId("association-detail-data").hidden = false;
  }

  async function openSource(id, message = "") {
    const version = ++detailVersion;
    detail = null;
    byId("association-title").textContent = "来源 " + id;
    byId("association-detail-data").hidden = true;
    notice("association-detail-note", "正在读取报告出处…");
    if (!dialog.open) dialog.showModal();
    try {
      const result = await requestJSON(scopedPath("/api/associations/" + encodeURIComponent(id)));
      if (version !== detailVersion || !dialog.open) return;
      detail = result;
      renderSource(detail);
      notice("association-detail-note", message);
    } catch (error) {
      if (version === detailVersion) notice("association-detail-note", error.message, true);
    }
  }

  async function saveDetail(confirmation) {
    if (!detail) return;
    const id = detail.source_id;
    const currentRole = role();
    const batchId = byId("association-verified").value.trim();
    const evidence = byId("association-evidence").value.trim();
    if (!evidence || (confirmation && !batchId)) {
      notice("association-detail-note", confirmation ? "请填写已核验的批次 ID 和依据。" : "请填写人工核对依据。", true);
      return;
    }
    const reference = byId("association-save-review");
    const verified = byId("association-save-verified");
    reference.disabled = true;
    verified.disabled = true;
    try {
      const path = confirmation ? "/api/associations/confirm" : "/api/associations/" + encodeURIComponent(id) + "/review";
      await requestJSON(path, {role: currentRole, source_ids: [id], batch_id: batchId, evidence,
        require_extraction: extractionTransfer?.source_id === id && extractionTransfer.role === currentRole});
      if (currentRole !== role() || !dialog.open) return;
      if (confirmation) load(page, "关联已保存。");
      await openSource(id, confirmation ? "关联已保存。" : "人工参照已保存。");
    } catch (error) {
      if (currentRole === role() && dialog.open) notice("association-detail-note", error.message, true);
    } finally {
      reference.disabled = false;
      verified.disabled = !detail || detail.state === "confirmed";
    }
  }

  byId("association-filters").addEventListener("submit", event => {
    event.preventDefault();
    filters = {q: byId("association-search").value.trim(), state: byId("association-state").value};
    load(1);
  });
  byId("association-prev").addEventListener("click", () => load(page - 1));
  byId("association-next").addEventListener("click", () => load(page + 1));
  byId("association-confirm").addEventListener("click", async () => {
    const version = listVersion;
    const ids = [...selection];
    byId("association-confirm").disabled = true;
    try {
      const result = await requestJSON("/api/associations/confirm", {role: role(), source_ids: ids,
        require_extraction: ids.includes(extractionTransfer?.source_id) && extractionTransfer.role === role()});
      if (version === listVersion) load(page, "已确认 " + result.confirmed.length + " 条关联。");
    } catch (error) {
      if (version === listVersion) {
        notice("association-notice", error.message, true);
        renderSelection();
      }
    }
  });
  byId("association-export").addEventListener("click", async () => {
    try {
      const result = await requestJSON(scopedPath("/api/associations/export", filters));
      const url = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], {type: "application/json"}));
      const link = document.createElement("a");
      link.href = url;
      link.download = "case-02-associations.json";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      notice("association-notice", error.message, true);
    }
  });
  byId("association-save-review").addEventListener("click", () => saveDetail(false));
  byId("association-save-verified").addEventListener("click", () => saveDetail(true));
  byId("association-to-extraction").addEventListener("click", () => {
    if (!detail) return;
    const id = detail.source_id; dialog.close(); location.hash = "extraction";
    window.dispatchEvent(new CustomEvent("trace:source", {detail: {source_id: id}}));
  });
  byId("association-to-query").addEventListener("click", () => {
    if (!detail?.batch_id) return;
    byId("question").value = "查看批次 " + detail.batch_id + " 的已确认检验记录，按日期从新到旧排列";
    dialog.close(); resetQuery(); location.hash = "query";
    notice("query-notice", "已带入批次。案例三起读取教师统一快照，来源关联记录独立保留。");
  });
  dialog.addEventListener("close", () => { detailVersion++; });
  byId("role").addEventListener("change", () => {
    if (dialog.open) dialog.close();
    if (!panel.hidden) load(1);
  });
  window.addEventListener("hashchange", () => {
    if (!panel.hidden) {
      load(page);
      if (extractionTransfer?.role === role()) openSource(extractionTransfer.source_id);
    }
  });
  if (!panel.hidden) load(1);
})();
