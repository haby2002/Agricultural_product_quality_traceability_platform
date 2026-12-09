(() => {
  let version = 0, source = null, current = null, qaResult = null, busy = false;
  const states = {candidate: "待人工核验", pending: "待核", confirmed: "已确认，待关联", archive: "归档段，不生成记录"};
  function stateLabel(item) {
    return item.state === "confirmed" && (source?.batch_id || item.linked_batch_id)
      ? "已核验，已关联 " + (source?.batch_id || item.linked_batch_id) : states[item.state];
  }
  function download(value, name) {
    const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], {type: "application/json"}));
    const link = document.createElement("a"); link.href = url; link.download = name; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  function clearCandidate() {
    current = null; byId("extract-review").hidden = true;
    byId("extract-note").value = ""; notice("extract-checks");
  }
  function selectedParagraph() {
    return source?.paragraphs.find(p => p.paragraph_id === byId("extract-paragraph").value);
  }
  function showParagraph() {
    clearCandidate(); byId("extract-original").textContent = selectedParagraph()?.content || "";
  }
  function checks(result) {
    const text = [...result.errors, ...result.warnings];
    if (result.valid) text.unshift("字段与本段原文一致。标准化结果：" + JSON.stringify(result.normalized));
    notice("extract-checks", text.join("\n"), !result.valid);
  }
  function showCandidate(item) {
    current = item; byId("extract-review").hidden = false;
    byId("extract-candidate").value = JSON.stringify(item.reviewed_candidate || item.candidate, null, 2);
    byId("extract-raw").textContent = item.raw_output || (item.model_info.model === "manual/annotation" ? "人工标注，无模型原稿。" : "");
    byId("extract-note").value = item.review_note || "";
    byId("extract-state").textContent = stateLabel(item);
    byId("extract-model").textContent = "请求路由：" + item.model_info.requested_model + "；实际模型：" + item.model_info.model;
    checks(item.validation);
  }
  async function loadSource(sourceId, preserve = false) {
    const token = version;
    const result = await requestJSON(scopedPath("/api/extraction/sources/" + encodeURIComponent(sourceId)));
    if (token !== version) return;
    source = result.source; byId("extract-workspace").hidden = false;
    if (!preserve) {
      byId("extract-paragraph").replaceChildren(...source.paragraphs.map(p => new Option(p.paragraph_id, p.paragraph_id)));
      byId("extract-dictionary").textContent = JSON.stringify(result.dictionary, null, 2); showParagraph();
    }
    const history = byId("extract-history"); history.replaceChildren();
    for (const entry of result.history) {
      const paragraphId = entry.paragraph_id || entry.candidate?.paragraph_id;
      if (!source.paragraphs.some(p => p.paragraph_id === paragraphId)) continue;
      const button = document.createElement("button"); button.type = "button"; button.className = "button secondary";
      button.textContent = paragraphId + " · " + stateLabel(entry) + " · " + entry.created_at;
      button.addEventListener("click", () => { byId("extract-paragraph").value = paragraphId; showParagraph(); showCandidate(entry); });
      history.append(button);
    }
    if (!result.history.length) history.textContent = "尚无抽取记录。";
    notice("extract-notice");
  }
  async function working(task, id = "extract-notice") {
    if (busy) return;
    busy = true;
    const token = version;
    const panel = id === "qa-notice" ? byId("view-qa") : byId("view-extraction");
    for (const button of panel.querySelectorAll("button")) button.disabled = true;
    try { await task(token); } catch (error) { if (token === version) notice(id, error.message, true); }
    finally { busy = false; for (const button of panel.querySelectorAll("button")) button.disabled = false; }
  }
  byId("extract-source-form").addEventListener("submit", event => {
    event.preventDefault(); if (busy) return; version++; clearCandidate(); byId("extract-workspace").hidden = true;
    working(() => loadSource(byId("extract-source").value.trim().toUpperCase()));
  });
  byId("extract-paragraph").addEventListener("change", () => { version++; showParagraph(); });
  byId("extract-to-association").addEventListener("click", () => {
    if (!source) return;
    extractionTransfer = {source_id: source.source_id, role: role()};
    byId("association-search").value = source.source_id;
    byId("association-state").value = "";
    byId("association-filters").requestSubmit();
  });
  byId("extract-generate").addEventListener("click", () => working(async token => {
    const status = await requestJSON("/api/model?provider=openrouter");
    if (!status.configured) { openModel(); throw Error("请先连接OpenRouter；也可点击“先做人工标注”核对原文。"); }
    notice("extract-notice", "正在抽取并核验候选字段…");
    const item = await requestJSON("/api/extraction/generate", {role: role(), source_id: source.source_id, paragraph_id: selectedParagraph().paragraph_id});
    if (token !== version) return;
    await loadSource(source.source_id, true); showCandidate(item);
  }));
  byId("extract-manual").addEventListener("click", () => working(async token => {
    const item = await requestJSON("/api/extraction/manual", {role: role(), source_id: source.source_id, paragraph_id: selectedParagraph().paragraph_id});
    if (token !== version) return;
    await loadSource(source.source_id, true); showCandidate(item);
    notice("extract-notice", "已建立空白人工标注。按字段约定照录原文，不存在的字段留null；填写后核验保存。");
  }));
  for (const [id, confirm] of [["extract-pending", false], ["extract-confirm", true]]) {
    byId(id).addEventListener("click", () => working(async token => {
      if (!current) return;
      let candidate;
      try { candidate = JSON.parse(byId("extract-candidate").value); } catch { throw Error("候选JSON格式无效，请检查后重试。"); }
      const result = await requestJSON("/api/extraction/" + current.extraction_id + "/review", {
        role: role(), candidate, note: byId("extract-note").value.trim(), confirm,
      });
      if (token !== version) return;
      checks(result.validation);
      if (result.saved) { current.state = result.state; byId("extract-state").textContent = stateLabel(current); await loadSource(source.source_id, true); notice("extract-notice", confirm ? "核验结果已保存，可进入批次关联查看。" : "已保存待核，请按提示补充依据。"); }
      else notice("extract-notice", "候选未通过校验，已保留原记录，请修改或保存为待核。", true);
    }));
  }
  byId("extract-candidate").addEventListener("input", () => { byId("extract-state").textContent = "已修改，待重新核验"; notice("extract-checks"); });
  byId("extract-export").addEventListener("click", () => working(async token => {
    const result = await requestJSON(scopedPath("/api/extraction/export"));
    if (token === version) download(result, "case-01-reviewed.json");
  }));
  byId("extract-csv").addEventListener("click", () => {
    const link = document.createElement("a");
    link.href = scopedPath("/api/extraction/export", {format: "csv", subset: byId("extract-subset").value});
    link.download = "case-01-reviewed.csv"; link.click();
  });
  function renderQA(result) {
    qaResult = result; byId("qa-result").hidden = false;
    byId("qa-state").textContent = result.status; byId("qa-answer").textContent = result.answer;
    byId("qa-generation").textContent = result.generation || "";
    byId("qa-record").replaceChildren(); byId("qa-evidence").replaceChildren();
    if (result.record) {
      const fields = ["record_id", "report_id", "item", ...recordFields.slice(1), "unit"];
      renderTable("qa-record", fields, [fields.map(key => result.record[key])]);
    }
    for (const item of result.evidence) {
      const card = document.createElement("article"); card.className = "evidence-card";
      const title = document.createElement("h3"); title.textContent = item.record_id + " / " + item.report_id + " / " + item.paragraph_id;
      const text = document.createElement("blockquote"); text.textContent = item.content;
      card.append(title, text); byId("qa-evidence").append(card);
    }
    notice("qa-notice");
  }
  byId("qa-form").addEventListener("submit", event => {
    event.preventDefault(); if (busy) return; version++; const token = version;
    byId("qa-result").hidden = true; qaResult = null;
    working(async () => {
      notice("qa-notice", "正在读取复检记录并核对报告依据…");
      const result = await requestJSON("/api/qa/answer", {role: role(), batch_id: byId("qa-batch").value.trim().toUpperCase(),
        from_date: byId("qa-from").value, to_date: byId("qa-to").value, question: byId("qa-question").value.trim()});
      if (token === version) renderQA(result);
    }, "qa-notice");
  });
  byId("qa-export").addEventListener("click", () => { if (qaResult) download(qaResult, "case-05-answer.json"); });
  for (const id of ["qa-batch", "qa-from", "qa-to", "qa-question"]) byId(id).addEventListener("input", () => {
    version++; qaResult = null; byId("qa-result").hidden = true;
  });
  function examples() {
    byId("extract-examples").replaceChildren(); byId("qa-examples").replaceChildren();
    const extended = role() === "extended";
    const sources = extended ? ["D03-05-2", "D03-07-3"] : ["D03", "D10", "D08"];
    const batches = extended ? ["B03-05", "B03-14"] : ["B01", "B05", "B06", "B02"];
    if (role() === "guest") return;
    for (const id of sources) {
      const button = document.createElement("button"); button.type = "button"; button.className = "button secondary"; button.textContent = id;
      button.addEventListener("click", () => { byId("extract-source").value = id; byId("extract-source-form").requestSubmit(); });
      byId("extract-examples").append(button);
    }
    for (const id of batches) {
      const button = document.createElement("button"); button.type = "button"; button.className = "button secondary"; button.textContent = id;
      button.addEventListener("click", () => { byId("qa-batch").value = id; byId("qa-form").requestSubmit(); });
      byId("qa-examples").append(button);
    }
  }
  byId("role").addEventListener("change", () => {
    version++; source = null; qaResult = null; clearCandidate();
    byId("extract-workspace").hidden = true; byId("qa-result").hidden = true;
    byId("extract-source").value = ""; byId("qa-batch").value = "";
    notice("extract-notice"); notice("qa-notice"); examples();
  });
  window.addEventListener("trace:source", event => {
    byId("extract-source").value = event.detail.source_id;
    byId("extract-source-form").requestSubmit();
  });
  window.addEventListener("trace:batch", event => {
    if (event.detail.target !== "qa") return;
    byId("qa-batch").value = event.detail.batch_id;
    version++; qaResult = null; byId("qa-result").hidden = true;
    notice("qa-notice", "已带入所选批次，请确认时段后输入问题。");
  });
  window.addEventListener("hashchange", () => {
    if (location.hash === "#extraction" && source && !busy) working(() => loadSource(source.source_id, true));
  });
  examples();
})();
