(() => {
  const panel = byId("view-retrieval");
  const methods = {A: "A · 关键词", B: "B · 纯向量", C: "C · 结构化筛选与向量排序"};
  const ids = ["retrieve-batch", "retrieve-from", "retrieve-to", "retrieve-stage", "retrieve-status", "retrieve-question", "retrieve-comparison", "retrieve-expected"];
  const labels = new Map();
  let searchVersion = 0;
  let statusVersion = 0;
  let current = null;
  let runs = [];
  let elapsed = [];
  let indexReady = false;

  function clear() {
    searchVersion++;
    current = null;
    labels.clear();
    runs = [];
    elapsed = [];
    byId("retrieve-baselines").hidden = true;
    byId("retrieve-export").disabled = true;
    byId("retrieve-timing").textContent = "";
    emptyMessage("retrieve-results", "执行检索后显示结果和原文出处。");
    notice("retrieve-notice");
    byId("retrieve-submit").disabled = !indexReady;
  }

  async function loadIndex() {
    const version = ++statusVersion;
    const menu = byId("retrieve-batches");
    menu.replaceChildren();
    indexReady = false;
    byId("retrieve-submit").disabled = true;
    byId("retrieval-index").textContent = "正在读取索引状态…";
    try {
      const status = await requestJSON(scopedPath("/api/retrieval/status"));
      if (version !== statusVersion) return;
      for (const value of status.batches) menu.append(new Option(value));
      indexReady = Boolean(status.index?.indexed_at);
      const index = status.index;
      byId("retrieval-index").textContent = indexReady
        ? "索引就绪 · " + index.expected_count + " 段 · " + index.model + " · " + index.model_digest.slice(0, 12) + "。本地模型连接在检索时检查。"
        : "索引待构建 · 已索引 " + (index?.indexed_count ?? 0) + " 段。请运行案例四索引脚本。";
      byId("retrieve-submit").disabled = !indexReady;
    } catch (error) {
      if (version === statusVersion) byId("retrieval-index").textContent = error.message;
    }
  }

  function summary(code, hits, target) {
    const marked = hits.results.filter(row => labels.get(row.paragraph_id)?.value);
    const relevant = marked.filter(row => labels.get(row.paragraph_id).value === "relevant");
    const joint = relevant.filter(row => row.scope_match);
    const timing = elapsed.map(run => run[code]).filter(value => typeof value === "number").sort((a,b) => a-b);
    const mid = Math.floor(timing.length / 2);
    const median = timing.length % 2 ? timing[mid] : (timing[mid - 1] + timing[mid]) / 2;
    const metric = {
      annotated: marked.length, relevant: relevant.length, joint: joint.length,
      median_ms: timing.length ? Number(median.toFixed(1)) : null,
    };
    const relevantText = marked.length ? " · 已标注 " + marked.length + " · 内容相关 " + relevant.length + " · 两项兼顾 " + joint.length : "";
    target.textContent = "排序前 " + hits.candidate_count + " · 返回 " + hits.returned_count + " · 符合范围 " + hits.scope_hits
      + " · 未授权 " + hits.unauthorized_count + " · 耗时 " + hits.elapsed_ms + " ms"
      + (timing.length > 1 ? " · 耗时中位数 " + metric.median_ms + " ms" : "") + relevantText;
    return metric;
  }

  function updateLabel(id, value, rationale) {
    labels.set(id, {value, rationale});
    for (const row of document.querySelectorAll(".retrieve-result")) {
      if (row.dataset.paragraph === id) {
        row.querySelector("select").value = value;
        row.querySelector("input").value = rationale;
      }
    }
    for (const code of Object.keys(current.methods)) {
      const entry = document.querySelector('[data-method="' + code + '"] .retrieve-metrics');
      if (entry) summary(code, current.methods[code], entry);
    }
  }

  function renderMethods(target, codes) {
    target.replaceChildren();
    for (const code of codes) {
      const hits = current.methods[code];
      if (!hits) continue;
      const section = document.createElement("section");
      section.className = "retrieve-method";
      section.dataset.method = code;
      const heading = document.createElement("h3");
      heading.textContent = methods[code];
      const metrics = document.createElement("p");
      metrics.className = "retrieve-metrics muted small";
      summary(code, hits, metrics);
      section.append(heading, metrics);
      if (!hits.results.length) {
        const empty = document.createElement("p");
        empty.className = "empty";
        empty.textContent = "没有符合当前条件的段落。";
        section.append(empty);
      }
      for (const item of hits.results) {
        const row = document.createElement("article");
        row.className = "retrieve-result";
        row.dataset.paragraph = item.paragraph_id;
        const meta = document.createElement("p");
        meta.className = "small muted";
        meta.textContent = item.rank + ". " + item.paragraph_id + " · 报告 " + item.report_id + " · 批次 " + item.batch_id
          + " · " + item.report_date + " · " + item.stage + " · " + item.status
          + " · 分数 " + Number(item.score).toFixed(code === "A" ? 0 : 4);
        const flags = document.createElement("div");
        flags.className = "retrieve-tags";
        for (const flag of [item.scope_match ? "范围符合" : "范围不符", item.note].filter(Boolean)) {
          const tag = document.createElement("span");
          tag.className = "pill" + (flag === "范围符合" ? "" : " neutral");
          tag.textContent = flag;
          flags.append(tag);
        }
        const content = document.createElement("p");
        content.className = "retrieve-text";
        content.textContent = item.content;
        row.append(meta, flags, content);
        if (current.methods.A) {
          const group = document.createElement("div");
          group.className = "retrieve-label";
          const select = document.createElement("select");
          select.setAttribute("aria-label", item.paragraph_id + " 内容相关性");
          for (const [name, value] of [["未标注", ""], ["内容相关", "relevant"], ["内容不相关", "irrelevant"]]) {
            select.add(new Option(name, value));
          }
          const rationale = document.createElement("input");
          rationale.type = "text";
          rationale.maxLength = 300;
          rationale.placeholder = "标注依据";
          rationale.setAttribute("aria-label", item.paragraph_id + " 标注依据");
          select.value = labels.get(item.paragraph_id)?.value ?? "";
          rationale.value = labels.get(item.paragraph_id)?.rationale ?? "";
          select.addEventListener("change", () => updateLabel(item.paragraph_id, select.value, rationale.value));
          rationale.addEventListener("input", () => updateLabel(item.paragraph_id, select.value, rationale.value));
          group.append(select, rationale);
          row.append(group);
        }
        section.append(row);
      }
      target.append(section);
    }
  }

  function requestData() {
    return {
      role: role(), question: byId("retrieve-question").value.trim(),
      batch_id: byId("retrieve-batch").value.trim().toUpperCase(),
      from_date: byId("retrieve-from").value, to_date: byId("retrieve-to").value,
      stage: byId("retrieve-stage").value, status: byId("retrieve-status").value,
      comparison: byId("retrieve-comparison").checked,
    };
  }

  byId("retrieval-form").addEventListener("submit", async event => {
    event.preventDefault();
    const query = requestData();
    if (!query.question || !indexReady) return;
    const version = ++searchVersion;
    byId("retrieve-submit").disabled = true;
    notice("retrieve-notice", "正在筛选授权段落并检索。首次加载本地模型可能需要约一分钟，请等待…");
    try {
      const result = await requestJSON("/api/retrieval/search", query);
      if (version !== searchVersion) return;
      current = result;
      runs.push(result);
      elapsed.push(Object.fromEntries(Object.entries(result.methods).map(([key, value]) => [key, value.elapsed_ms])));
      byId("retrieve-timing").textContent = "授权后 " + result.authorized_count + " 段 · 已运行 " + runs.length + " 次";
      renderMethods(byId("retrieve-results"), ["C"]);
      byId("retrieve-baselines").hidden = !query.comparison;
      if (query.comparison) renderMethods(byId("retrieve-baselines-results"), ["A", "B"]);
      byId("retrieve-export").disabled = false;
      notice("retrieve-notice");
    } catch (error) {
      if (version === searchVersion) notice("retrieve-notice", error.message, true);
    } finally {
      if (version === searchVersion) byId("retrieve-submit").disabled = !indexReady;
    }
  });

  byId("retrieve-export").addEventListener("click", () => {
    if (!current) return;
    const metrics = Object.fromEntries(Object.entries(current.methods).map(([code, results]) =>
      [code, summary(code, results, document.querySelector('[data-method="' + code + '"] .retrieve-metrics'))]));
    const output = {query: requestData(), prelabels: byId("retrieve-expected").value,
      annotations: Object.fromEntries(labels), metrics, runs};
    const url = URL.createObjectURL(new Blob([JSON.stringify(output, null, 2)], {type: "application/json"}));
    const link = document.createElement("a");
    link.href = url;
    link.download = "case-04-retrieval.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });

  for (const id of ids) byId(id).addEventListener("input", clear);
  byId("role").addEventListener("change", () => {
    clear();
    byId("retrieve-batch").value = "";
    if (!panel.hidden) loadIndex();
  });
  window.addEventListener("trace:batch", event => {
    if (event.detail.target !== "retrieval") return;
    byId("retrieve-batch").value = event.detail.batch_id;
    byId("retrieve-from").value = byId("qa-from").value;
    byId("retrieve-to").value = byId("qa-to").value;
    byId("retrieve-question").value = "报告里有没有超标的描述？";
    clear();
  });
  window.addEventListener("hashchange", () => { if (!panel.hidden) loadIndex(); });
  if (!panel.hidden) loadIndex();
})();

