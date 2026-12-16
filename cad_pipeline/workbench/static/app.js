import { viewModel } from "./model.js";
import { pickDrawing } from "./catalogue.js";
import { editCredit, repairPanel, reviewActive, reviewLabel, startReview } from "./review-actions.js";
import { libraryPage, sourcePage, datasetPage, evaluationPage } from "./pages.js";

export const $ = (s) => document.querySelector(s);
export const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
export const fmt = (n) => (n == null ? "—" : Number(Number(n).toFixed(3)).toString());
export const date = (s) => (s ? new Date(s).toLocaleString("zh-CN", { hour12: false }) : "—");
const featureLabel = name => ({
  "Envelope X":"外形长度", "Envelope Y":"外形宽度", "Envelope Z":"外形高度",
  bore:"孔径与位置", "outer cylinder":"外圆", plane:"台阶", slot:"长圆槽", radius:"轮廓圆弧",
  sphere:"球面", "Bore depth":"孔深",
})[name] || name.replace(/^BOM /, "零件明细 ");
export async function api(path, body, method = body === undefined ? "GET" : "POST") {
  const response = await fetch(
    "/v1/" + path,
    body === undefined
      ? { method }
      : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
  );
  const data = await response.json();
  if (!response.ok)
    throw Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail ?? data));
  return data;
}
export const states = {
  no_step: "未发现 STEP",
  no_valid_step: "未获得有效 STEP",
  access_denied: "需要访问权限",
  source_unavailable: "来源访问失败",
  scan_incomplete: "仍有页面待扫描",
  up_to_date: "该提交已处理",
  fetch_disabled: "已跳过抓取",
  approved: "审图通过",
  pending: "待审图",
  mechanical_checks_passed: "机械检查通过",
  needs_revision: "需修订",
  needs_input: "需补充输入",
  review_unavailable: "审查回执不可用",
  returned: "待修图",
  withdrawn: "已撤回",
  converted: "已出图",
  failed: "失败",
  rejected: "几何退回",
  queued: "排队中",
  running: "运行中",
  completed: "已完成",
  blocked: "待处理",
  unknown: "连接待核",
  interrupted: "已中断",
  repairing: "修图中", verifying: "核验中", preflight: "预检中", dispatching: "派发中",
  starting: "启动中", cancelled: "已取消", canceled: "已取消", preparing: "准备中", ready: "就绪",
  modeling: "建模中", scoring: "评分中", pending_review: "待审图", fetched: "已抓取",
  reused: "已复用", duplicate: "几何重复", skipped: "已跳过", deferred: "待重试",
  candidate_frozen: "候选已冻结", exported: "已导出", reconciliation_required: "待现场核对",

};
export const badge = (label, kind = "") => `<span class="badge ${kind}">${esc(label)}</span>`;
export const statusBadge = (state) =>
  badge(
    states[state] ?? state,
    ["approved", "completed", "converted"].includes(state)
      ? "good"
      : ["failed", "blocked", "withdrawn", "rejected"].includes(state)
        ? "bad"
        : "wait",
  );
export const button = (id, label, cls = "") =>
  `<button type="button" id="${id}" class="${cls}">${label}</button>`;
export const hero = (title, meta, actions = "", code = "") =>
  `<div class="hero"><div class="hero-top"><div>${code ? `<div class="code">${esc(code)}</div>` : ""}<h1>${esc(title)}</h1></div><div class="actions">${actions}</div></div><div class="meta">${meta}</div></div>`;
export const field = (name, label, control, wide = false) =>
  `<label class="${wide ? "wide" : ""}">${label}${control}</label>`;
export const input = (key, val = "", type = "text", props = "") =>
  `<input name="${key}" type="${type}" value="${esc(val)}" ${props}>`;
export const options = (rows, chosen) =>
  rows
    .map(([v, l]) => `<option value="${esc(v)}" ${v === chosen ? "selected" : ""}>${esc(l)}</option>`)
    .join("");
export const select = (name, rows, chosen) => `<select name="${name}">${options(rows, chosen)}</select>`;
export const detail = (v) => `<pre class="detail">${esc(JSON.stringify(v, null, 2))}</pre>`;
export function feedback(value, fallback = "处理未完成") {
  const message = String(value || "").trim();
  if (!message) return "";
  const technical = /(?:[a-z]:[\\/]|Traceback|Command ['"]|quota exceeded|^\[(?:stage|fetch|review|convert)\]|#[A-F\d]{2,}\b)/im;
  if (message.length <= 110 && !technical.test(message)) return `<p>${esc(message)}</p>`;
  const issue = message.split(/[；\n]/).find(line =>
    line.length < 78 && /[\u3400-\u9fff]/.test(line) && !technical.test(line));
  const summary = /quota exceeded|用量不足/i.test(message)
    ? "本机 AI 用量暂不可用，审图尚未完成"
    : /timed out|TimeoutExpired|调用超时/i.test(message) ? "本机 Agent 响应超时" : issue || fallback;
  return `<p>${esc(summary)}</p><details class="feedback-detail"><summary>查看详细原因</summary><pre class="detail">${esc(message)}</pre></details>`;
}
export const table = (headers, body) =>
  `<div class="tablewrap"><table><thead><tr>${headers.map((t) => `<th>${t}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table></div>`;
export function toast(text) {
  const e = $("#toast");
  e.textContent = text;
  e.style.display = "block";
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (e.style.display = "none"), 3300);
}
export function dialog(title, body, submit, callback) {
  const d = $("#modal"),
    form = $("#dialog-form");
  $("#dialog-title").textContent = title;
  $("#dialog-body").innerHTML = body;
  $("#dialog-error").textContent = "";
  $("#dialog-actions").innerHTML =
    `<button type="button" class="cancel">取消</button><button class="primary" type="submit">${esc(submit)}</button>`;
  $(".cancel").onclick = () => d.close();
  $("#dialog-close").onclick = () => d.close();
  form.onsubmit = async (e) => {
    e.preventDefault();
    const b = form.querySelector("[type=submit]");
    b.disabled = true;
    try {
      await callback(Object.fromEntries(new FormData(form)), form);
      d.close();
    } catch (err) {
      $("#dialog-error").textContent = err.message;
    } finally {
      b.disabled = false;
    }
  };
  d.showModal();
}
const nav = [
  ["parts", "零件库", "▤"],
  ["review", "审图工作台", "⌖"],
  ["sources", "采集与转换", "⇄"],
  ["datasets", "评测题包", "▱"],
  ["runs", "评测记录", "▥"],
];
let model,
  observer,
  routeToken = 0;
export let activeRoute = "";
export function takeToken() {
  return routeToken;
}
export function current(t) {
  return t === routeToken;
}
export async function route(preferredTab) {
  const t = ++routeToken;
  model?.dispose();
  model = null;
  observer?.disconnect();
  if ($("#modal").open) $("#modal").close();
  $("#app").textContent = "正在载入…";
  let [page, key, section] = (location.hash.slice(1) || "parts").split("/");
  activeRoute = page;
  const title = nav.find((n) => n[0] === page)?.[1] ?? "工作区";
  $("#nav").innerHTML = nav
    .map(
      ([id, label, icon]) =>
        `<a class="nav-item ${id === page ? "active" : ""}" href="#${id}${id === "review" ? "/" + (sessionStorage.lastDrawing || "Q01-r03") : ""}"><span class="glyph">${icon}</span>${label}</a>`,
    )
    .join("");
  $("#breadcrumb").innerHTML = `工作区 &nbsp; / &nbsp; <b>${title}</b>`;
  try {
    if (page === "review") await reviewPage(key || "Q01-r03", t,
      typeof preferredTab === "string" ? preferredTab : ({ ai: "AI 审图", runs: "复原评测" }[section] || "图纸核验"));
    else
      await (
        { parts: libraryPage, sources: sourcePage, datasets: datasetPage, runs: evaluationPage }[page] ??
        libraryPage
      )(key, t);
  } catch (e) {
    if (current(t))
      $("#app").innerHTML =
        `<div class="empty error">${esc(e.message)}　<a href="#review/Q01-r03">返回工作台</a></div>`;
  }
}
async function reviewPage(key, t, initialTab) {
  const r = await api(`drawings/${encodeURIComponent(key)}/review`);
  if (!current(t)) return;
  const upstream = r.upstream_review;
  sessionStorage.lastDrawing = key;
  const base = `/v1/drawings/${encodeURIComponent(key)}/assets/`;
  let selected = r.rows.find((v) => v.id === "bore_d") || r.rows[0],
    page = 1,
    tab = upstream && !["修订历史", "来源与许可"].includes(initialTab) ? "上游审查" : initialTab,
    expanded = false,
    zoom = 1,
    pan = [0, 0],
    cut = false,
    refMode = false;
  const revisionSelect = `<select id="revision" aria-label="切换图版">${options(
    r.versions.sort((a, b) => Number(b.version) - Number(a.version)).map((v) => [v.id, "图版 " + v.version]),
    key,
  )}</select>`;
  const facts = r.facts;
  const nativeFile = ["drawing-prt.zip", "drawing.prt"].find(name => r.files.includes(name));
  const pages = r.documents.flatMap((d) =>
    d.pages.map((_, i) => upstream ? d.number : d.number + "　" + (i + 1) + " / " + d.pages.length),
  );
  const pdfUrl = r.policy === "benchmark-a4" ? `/v1/drawings/${encodeURIComponent(key)}/print.pdf` : base + (r.files.includes("with-profile.pdf") ? "with-profile.pdf" : "drawing.pdf");
  const meta = `<span>${esc(r.family)}</span><span>${r.pages} 页工程图</span>${statusBadge(r.status)}`;
  $("#app").innerHTML =
    hero(
      r.name,
      meta,
      revisionSelect + (upstream ? (nativeFile ? button("new-rev", "从 STEP 重新出图") : "") :
        (r.files.includes("drawing.pdf") ? button("rerun-ai", reviewLabel(r.ai_task, !!r.ai_review), r.status === "pending" ? "primary" : "") : "") +
        button("new-rev", "新建修订") +
        button("decision", "人工抽检")),
    ) +
    `<div class="body"><section id="review-progress" class="review-progress" aria-live="polite" hidden></section><div id="repair-panel"></div><div class="panels"><article class="panel"><div class="panel-head"><h2>三维模型</h2><small>毫米</small></div>
  <div class="stage model" id="mesh"><span class="stage-message">正在读取实体网格…</span><span class="axis-key">X　Y　Z</span><div class="overlay">${button("front", "正视")}${button("slice", "剖切")}${button("reset", "复位")}</div><input class="slice" id="plane" aria-label="剖切位置" type="range" min="0" max="100" value="50" hidden></div>
  <div class="panel-foot"><span>${[["个实体", facts.solids ?? facts.solid_count], ["个面", facts.faces ?? facts.face_count]].filter(([, n]) => n != null).map(([unit, n]) => esc(n) + " " + unit).join("　")}</span><b id="face-label"></b></div></article>
  <article class="panel"><div class="panel-head"><h2>二维图纸</h2><div class="paper-actions">${upstream ? "" : button("ref", "参考投影")}<select id="page" aria-label="选择图页">${options(
    Array.from({ length: r.pages }, (_, i) => [i + 1, pages[i] || "第 " + (i + 1) + " 页"]),
    1,
  )}</select></div></div>
  <div class="stage paper-stage" id="paper-stage"><div class="paper" id="paper"><img id="sheet" draggable="false" alt="当前图版工程图"><div id="marks"></div></div></div>
  <div class="panel-foot"><div class="paper-actions">${button("zoom-out", "−")}${button("fit", "整页")}${button("zoom-in", "＋")}</div><span>${upstream ? '<a id="sheet-png" target="_blank">原始 PNG</a>　' : ""}${nativeFile ? '<a id="sheet-svg" download>SVG ↓</a>　' : ""}<a id="drawing-dxf" href="${base}drawing.dxf" download>下载 DXF</a>　${r.files.includes("drawing.pdf") ? `<a href="${pdfUrl}" target="_blank">${upstream || r.policy === "benchmark-a4" ? "打开完整 PDF" : "打开 PDF"} ↗</a>` : ""}</span></div></article></div>
  <article class="card"><div id="tabs" class="tabbar"></div><div id="tab-content"></div></article></div>`;
  if (!upstream) repairPanel($("#repair-panel"), r, () => current(t));
  if (
    !upstream &&
    (r.policy !== "benchmark-a4" || r.ai_review?.state === "approved") &&
    r.classification.assessment.admitted &&
    r.status === "approved" &&
    r.credit &&
    r.credit.distributable !== false
  ) {
    $(".hero .actions").insertAdjacentHTML("beforeend", button("pick-revision", "选入题包"));
    $("#pick-revision").onclick = () => pickDrawing(r.id);
  }
  $("#breadcrumb").innerHTML = '<a href="#parts">零件库</a>　/　<b>审图工作台</b>';
  $("#revision").onchange = (e) => {
    location.hash = "review/" + e.target.value;
  };
  if ($("#decision")) $("#decision").onclick = () =>
    dialog(
      "记录人工抽检",
      `<div class="form-grid">${field(
        "",
        "抽检结果",
        select("action", [
          ["approved", "符合规范"],
          ["returned", "发现问题，交给 Agent 修图"],
          ["withdrawn", "撤回分发"],
        ]),
      )}${field("", "审图人", input("author", localStorage.reviewer || "", "text", "required"))}${field("", "图页", input("page", page, "number", `min="1" max="${r.pages}" required`))}${field("", "特征", select("feature", [["", "整页"], ...r.rows.map((v) => [v.id, v.label])], selected?.id))}${field("", "审图依据", '<textarea name="note" rows="3"></textarea>', true)}</div>`,
      "保存抽检记录",
      async (v) => {
        localStorage.reviewer = v.author;
        await api(`drawings/${key}/reviews`, { ...v, page: +v.page, binding: r.binding });
        await route();
      },
    );
  const reviewControl = $("#rerun-ai");
  let progressError = "";
  function showProgress() {
    const job = r.ai_task;
    const panel = $("#review-progress");
    panel.hidden = !job || job.state === "idle";
    if (!panel.hidden) {
      const active = reviewActive(job);
      const steps = ["等待处理", "核对模型", "逐页审图", "修图复核"];
      const index = {queued: 0, geometry: 1, visual: 2, repair: 3}[job.phase] ?? 0;
      const since = Date.parse(job.started || job.created);
      const seconds = Number.isFinite(since) ? Math.max(0, Math.floor((Date.now() - since) / 1000)) : 0;
      const label = active ? job.stage || reviewLabel(job) :
        job.state === "failed" ? "审图中断，可重试" : job.stage || (job.state === "returned" ? "本版未通过复核" : "已完成审图");
      const child = job.result_revision && job.result_revision !== key;
      panel.innerHTML = `<div class="spread"><strong>${esc(label)}</strong><small>${active ? "已用 " + seconds + " 秒" : date(job.finished)}</small></div>
        ${active ? '<ol class="review-steps">' + steps.map((v,i) => '<li class="' + (i === index ? 'now' : i < index ? 'done' : '') + '">' + v + '</li>').join("") + '</ol>' : ""}
        ${job.pages_total ? `<span>已读 ${job.pages_done || 0} / ${job.pages_total} 页</span>` : ""}
        ${active ? '<progress aria-label="正在处理"></progress>' : ""}
        ${child ? `<a class="btn primary" href="#review/${encodeURIComponent(job.result_revision)}/ai">打开修订图版</a>` : ""}
        ${feedback(progressError || job.reason, "图纸仍有待修项")}`;
    }
    if (reviewControl) {
      reviewControl.textContent = reviewLabel(r.ai_task, !!r.ai_review);
      reviewControl.disabled = reviewActive(r.ai_task);
    }
    if (tab === "AI 审图") drawTab();
  }
  function pollReview() {
    if (!reviewActive(r.ai_task)) return;
    setTimeout(async () => {
      if (!current(t)) return;
      try {
        const job = await api("drawings/" + encodeURIComponent(key) + "/auto-review");
        if (!current(t)) return;
        r.ai_task = job;
        progressError = "";
        if (!reviewActive(job)) {
          await route(tab);
          return;
        }
      } catch (error) {
        if (!current(t)) return;
        progressError = "正在重新读取进度　" + error.message;
      }
      showProgress();
      pollReview();
    }, 1200);
  }
  if (reviewControl) {
    showProgress();
    reviewControl.onclick = async () => {
      const previous = r.ai_task;
      r.ai_task = {state: "queued", phase: "queued", stage: "正在提交审图任务", created: new Date().toISOString()};
      tab = "AI 审图";
      showProgress();
      const job = await startReview(reviewControl, key);
      if (!current(t)) return;
      if (!job) { r.ai_task = previous; showProgress(); return; }
      r.ai_task = job;
      showProgress();
      pollReview();
    };
    pollReview();
  }
  if ($("#new-rev"))
    $("#new-rev").onclick = () =>
      dialog(
        "新建图纸修订",
        `<div class="form-grid">${
          r.policy === "benchmark-a4"
            ? field(
                "",
                "目标图号",
                select(
                  "number",
                  r.documents.map((d) => [d.number, d.number]),
                ),
                true,
              )
            : ""
        }${upstream ? "" : field("", "替换 DXF（可选）", '<input type="file" name="drawing" accept=".dxf">', true)}${field("", "修订说明", '<textarea required name="note" rows="3"></textarea>', true)}</div><p class="muted">${upstream ? "通过 NX 7.5 从原始 STEP 生成新图版，保留当前图版和全部历史。" : "留空时使用上游制图流程从源 STEP 重新出图。"}</p>`,
        "生成修订",
        async (v, f) => {
          const file = f.elements.drawing?.files[0];
          let dxf = null;
          if (file) {
            dxf = await new Promise((res, rej) => {
              const rd = new FileReader();
              rd.onload = () => res(rd.result.split(",")[1]);
              rd.onerror = rej;
              rd.readAsDataURL(file);
            });
          }
          const out = await api(`drawings/${key}/revisions`, {
            binding: r.binding,
            note: v.note,
            number: v.number,
            dxf,
          });
          location.hash = "review/" + out.id;
        },
      );
  function highlight(row, changePage = true) {
    selected = row;
    model?.highlight(row?.faces || []);
    if (changePage && row?.marks?.length) {
      page = row.marks[0].page;
      $("#page").value = String(page);
    }
    $("#face-label").textContent = row?.faces.length ? row.faces.map((id) => "F" + id).join("　") : "";
    drawSheet();
    drawTab();
  }
  function drawSheet() {
    const img = $("#sheet");
    const doc = r.documents.find((d) => d.pages.includes(`sheet-${page}.png`));
    if (doc?.svg && $("#sheet-svg")) $("#sheet-svg").href = base + encodeURIComponent(doc.svg);
    if (doc?.dxf) {
      $("#drawing-dxf").href = base + doc.dxf.split("/").map(encodeURIComponent).join("/");
      $("#drawing-dxf").textContent = doc.number + " DXF ↓";
    }
    img.src = base + (refMode ? `reference-${page}.png` : `sheet-${page}.png`);
    if (upstream) $("#sheet-png").href = img.src;
    const paint = () => {
      const stage = $("#paper-stage"),
        paper = $("#paper");
      const ratio = (img.naturalWidth || 297) / (img.naturalHeight || 210);
      const w = Math.min(stage.clientWidth - 14, (stage.clientHeight - 12) * ratio);
      paper.style.width = w + "px";
      paper.style.height = w / ratio + "px";
      paper.style.transform = `translate(${pan[0]}px,${pan[1]}px) scale(${zoom})`;
    };
    img.onload = paint;
    paint();
    $("#marks").innerHTML = refMode
      ? ""
      : r.rows
          .flatMap((row) =>
            row.marks
              .filter((m) => m.page === page)
              .map((m) => {
                const [x, y, w, h] = m.rect;
                return `<button class="hot ${m.kind === "CIRCLE" ? "circle" : "dim"} ${row.id === selected?.id ? "sel" : ""}" data-feature="${esc(row.id)}" title="${esc(row.label)} #${esc(m.handle)}" style="left:${x * 100}%;top:${y * 100}%;width:${w * 100}%;height:${h * 100}%"></button>`;
              }),
          )
          .join("");
    for (const b of document.querySelectorAll("[data-feature]"))
      b.onclick = () =>
        highlight(
          r.rows.find((v) => v.id === b.dataset.feature),
          false,
        );
  }
  function drawTab() {
    const tabs = upstream ? ["上游审查", "修订历史", "来源与许可"] : [
      ...(r.files.includes("drawing.pdf") || r.ai_review ? ["AI 审图"] : []),
      "图纸核验",
      "图框与打印",
      "修订历史",
      "复原评测",
      "来源与许可",
    ];
    $("#tabs").innerHTML = tabs
      .map(
        (v) =>
          `<button data-tab="${v}" class="${v === tab ? "active" : ""}">${v} ${v === "图纸核验" ? `<span class="count">${r.covered}/${r.total}</span>` : ""}</button>`,
      )
      .join("");
    for (const b of document.querySelectorAll("[data-tab]"))
      b.onclick = () => {
        tab = b.dataset.tab;
        drawTab();
      };
    const content = $("#tab-content");
    if (tab === "上游审查") {
      const list = entries => entries.map(v => `<li>${esc(v)}</li>`).join("");
      const coverage = upstream.feature_coverage;
      const rules = upstream.rule_checks?.rules || [];
      const placement = upstream.layout_check;
      const featureState = {direct:"直接标注", derived:"尺寸链推导", attachment:"需附件", missing:"待补充"};
      const result = {solid_verified:"按图示尺寸复建，已比对实体", profile_required:"复建需原大轮廓", dimensions_checked:"已核对图示尺寸", partial:"局部标注，不能据此完整复建"};
      const featureReview = coverage ? `<div class="record">
        <b>${esc(result[coverage.mode])}</b>
        <p>源模型共 ${esc(coverage.face_count)} 个面。已核对 ${esc(coverage.resolved)} / ${esc(coverage.total)} 组特征。</p>
        ${coverage.unresolved ? `<p>待补充</p><ul>${list(coverage.features.filter(f => f.status === "missing").map(f =>
           f.label + "　" + f.id + (f.face_count ? "　" + f.face_count + " 个面" : "")))}</ul>` : ""}
        <details><summary>特征与标注</summary><ul>${list(coverage.features.map(f =>
          [f.label, f.id, featureState[f.status], f.dimensions.join("、")].filter(Boolean).join("　")))}</ul></details>
        <p><a target="_blank" href="${base}intent.json">出图前特征清单</a>　<a target="_blank" href="${base}step.json">面与邻接关系</a></p>
        ${placement?.method === "NX UF + PDF" ? `<p>检查了 ${esc(placement.attempts)} 版排版，选用第 ${esc(placement.selected)} 版。初始冲突 ${esc(placement.initial)} 处，剩余 ${esc(placement.remaining)} 处。</p>` : ""}
        <details><summary>GB/T 条款筛查 · ${rules.filter(r => r.status==="passed").length} 项通过</summary>
          <ul>${list(rules.map(r => [r.label, r.standard, r.clause, ({passed:"通过", review:"需复核", not_applicable:"未应用"})[r.status]].join("　")))}</ul>
          <p>仅检查所列项目，仍需人工签审。</p></details></div>` : "";
      const verdicts = [
        ["机械检查", upstream.mechanical_checks_passed], ["完整审查", upstream.complete_review_passed],
        ["原生 CAD 验证", upstream.native_validation_passed], ["制造放行", upstream.manufacturing_release],
      ];
      content.innerHTML = `<div class="record"><b>${statusBadge(upstream.status)}　<code>${esc(upstream.status)}</code></b>
        <p>${verdicts.map(([label, passed]) => label + "　" + (passed ? "是" : "否")).join("　·　")}</p>
        <p>${upstream.needs_human_review ? "需要人工复核。 " : ""}${coverage ? "" : "完整特征覆盖率未知。"}</p>
        ${nativeFile ? `<p>NX 7.5 重开后独立核对了 <b>${esc(upstream.dimensions_verified)} / ${esc(upstream.dimension_count)}</b> 项图示尺寸。</p>
          <p><a href="${base}${nativeFile}" download>下载原生 PRT${nativeFile.endsWith(".zip") ? " 包" : ""}</a>　<a href="${base}drawing-dxf.zip" download>全部 DXF</a></p>
          ${r.files.includes("with-profile.pdf") ? `<p><a href="${base}with-profile.pdf" download>下载单页 PDF（含原大轮廓附件）</a></p>` : ""}
          ${r.files.includes("rebuilt.step") && !r.files.includes("profile.dxf") ? `<p>已按图示尺寸复建并对比实体。　<a href="${base}rebuilt.step" download>复建 STEP</a></p>` : ""}
          ${r.files.includes("profile.dxf") ? `<p>精确复建请使用原大样条轮廓和图示宽度。</p><p><a href="${base}profile.dxf" download>原大轮廓 DXF</a>　<a href="${base}rebuilt.step" download>复建 STEP</a></p>` : ""}
          <p><a href="${base}feature-graph.json" target="_blank">特征与尺寸对照</a>　<a href="${base}nx-check.json" target="_blank">NX 回读</a></p>` : ""}
        <a href="${base}upstream-review.json" target="_blank">打开原始上游审查回执 ↗</a></div>
        ${featureReview}
        ${upstream.issues.length ? '<div class="record"><b>审查发现</b><ul>' + list(upstream.issues.map(i =>
          [i.code, i.file, i.message].filter(Boolean).join("　"))) + '</ul></div>' : ""}
        ${upstream.questions.length ? '<div class="record"><b>待确认</b><ul>' + list(upstream.questions.map(q => q.prompt)) + '</ul></div>' : ""}
        <div class="record"><b>未覆盖的检查</b><ul>${list(upstream.uncovered_checks)}</ul></div>
        <details class="record"><summary>检查明细</summary><ul>${list(upstream.checks.map(c =>
          [c.check, c.file, c.status].filter(Boolean).join("　")))}</ul><p>${esc(upstream.scope)}</p></details>`;
    } else if (tab === "AI 审图") {
      const a = r.ai_review;
      const job = r.ai_task;
      const progress = progressError || (reviewActive(job) ? reviewLabel(job) :
        job?.state === "failed" ? "AI 审图未完成　" + job.reason : "");
      content.innerHTML = progress ? '<div class="record" role="status">' + feedback(progress, "AI 审图未完成") + '</div>' : "";
      if (!a) {
        if (!progress) content.innerHTML = '<p class="record">此图版等待首次 AI 审图。</p>';
        return;
      }
      if (reviewActive(job)) return;
      content.innerHTML +=
        '<div class="record"><b>' +
        (a.engine === "openai-api" ? "OpenAI API" : "Codex CLI") +
        "　自动审图</b>　" +
        statusBadge(a.state) +
        "<small>" +
        date(a.finished || a.started) +
        "　已审 " + a.pages.length + " 页</small>" +
        feedback([a.reason, ...a.issues].filter(Boolean).join("；"), "图纸仍有待修项") +
        "</div>" +
        a.pages
          .map(
            (p) =>
              '<div class="record"><b>' +
              esc(p.number) +
              "　第 " +
              p.page +
              " 页</b><p>" +
              esc(p.observed) +
              "</p><small>" +
              esc(p.issues.join("　")) +
              "</small></div>",
          )
          .join("");
    } else if (tab === "图纸核验") {
      const rows = [...r.rows];
      rows.sort((a, b) => Number(b.id === "bore_d") - Number(a.id === "bore_d"));
      let show = expanded ? rows : rows.slice(0, 6);
      if (selected && !show.includes(selected)) show = [selected, ...show.slice(1)];
      content.innerHTML =
        table(
          ["核对项", "模型实测 / mm", "图面读数", "审查状态"],
          show
            .map(
              (v) =>
                `<tr data-row="${esc(v.id)}" class="${selected?.id === v.id ? "selected" : ""}"><td><b>${esc(featureLabel(v.label))}</b></td><td class="num">${(v.values_mm?.length ? v.values_mm.map(fmt).join(" / ") : fmt(v.expected))}</td><td>${esc(v.display || "—")}</td><td>${v.issues.length ? badge("待处理", "wait") : badge("一致", "good")}</td></tr>`,
            )
            .join(""),
        ) +
        `<div class="cardfoot spread">${selected ? '<details><summary>所选项依据</summary><p>' + esc(selected.view) + '　' + esc(selected.handles.map(h => "#" + h).join("、")) + '</p>' + esc(selected.issues.join("　")) + '</details>' : ""}${rows.length > 6 ? button("expand", expanded ? "收起" : "显示全部 " + rows.length + " 项", "link") : ""}</div>`;
      for (const tr of content.querySelectorAll("tr[data-row]"))
        tr.onclick = () => highlight(r.rows.find((v) => v.id === tr.dataset.row));
      if ($("#expand"))
        $("#expand").onclick = () => {
          expanded = !expanded;
          drawTab();
        };
    } else if (tab === "图框与打印") {
      content.innerHTML =
        `<div class="toolbar">DXF　<code>${r.dxf_sha256.slice(0, 20)}…</code></div>` +
        table(
          ["布局", "幅面", "比例", "设计说明"],
          r.format_report.pages
            .map(
              (p) =>
                `<tr><td>${esc(p.layout)}</td><td>${esc(p.fields?.FORMAT || (p.paper_mm ?? r.format_report.paper_mm ?? []).join(" × "))}</td><td>${esc(p.fields?.SCALE || facts.paper_scale || "—")}</td><td>${esc([p.fields?.DESC_1, p.fields?.DESC_2].filter(Boolean).join(" "))}</td></tr>`,
            )
            .join(""),
        ) +
        `<div class="cardfoot">${esc(r.issues.join("　") || "摘要与当前图纸一致")}</div>`;
    } else if (tab === "修订历史") {
      content.innerHTML =
        r.versions
          .map(
            (v) =>
              `<a class="record ${v.id === key ? "active" : ""}" href="#review/${esc(v.id)}">图版 ${esc(v.version)}<small>${esc((v.note || "").replace(/repair-[a-f0-9]+/gi, ""))}</small></a>`,
          )
          .join("") +
        r.decisions
          .map(
            (d) =>
              `<div class="record">${statusBadge(d.action)}　${esc(d.author)}　${esc(d.note)}<small>${date(d.created)}　第 ${d.page} 页</small></div>`,
          )
          .join("");
    } else if (tab === "来源与许可") {
      content.innerHTML =
        '<div class="record"><b>' +
        esc(r.source_path) +
        "</b><small>" +
        esc(r.source) +
        "　" +
        esc(r.commit) +
        "</small><p>" +
        esc(r.credit?.author || "作者待核") +
        "　" +
        esc(r.credit?.license || "许可待核") +
        "</p><p>" +
        esc(r.credit?.evidence || "") +
        "</p>" +
        button("edit-credit", "编辑署名与许可") +
        '　<a href="' +
        base +
        'source.step">下载源 STEP</a></div>';
      $("#edit-credit").onclick = () => editCredit(r);
    } else
      content.innerHTML = r.runs.length
        ? r.runs
            .map(
              (v) =>
                `<a class="record" href="#runs/${esc(v.id)}">${esc(v.title)}　${statusBadge(v.state)}　${v.kind === "drawing_trial" ? esc(v.sampled_geometry.rays) + " 条采样射线" : v.score == null ? "" : fmt(v.score) + " / 100"}</a>`,
            )
            .join("")
        : '<div class="empty">本图版待评测。<a href="#runs">查看评测记录 →</a></div>';
  }
  $("#page").onchange = (e) => {
    page = +e.target.value;
    pan = [0, 0];
    drawSheet();
  };
  if ($("#ref")) $("#ref").onclick = () => {
    refMode = !refMode;
    $("#ref").textContent = refMode ? "返回图纸" : "参考投影";
    drawSheet();
  };
  $("#zoom-in").onclick = () => {
    zoom = Math.min(4, zoom * 1.35);
    drawSheet();
  };
  $("#zoom-out").onclick = () => {
    zoom = Math.max(1, zoom / 1.35);
    if (zoom === 1) pan = [0, 0];
    drawSheet();
  };
  $("#fit").onclick = () => {
    zoom = 1;
    pan = [0, 0];
    drawSheet();
  };
  let dragging;
  const paperStage = $("#paper-stage");
  paperStage.onpointerdown = (e) => {
    if (zoom > 1 && !e.target.closest("button")) {
      dragging = [e.clientX - pan[0], e.clientY - pan[1]];
      paperStage.setPointerCapture(e.pointerId);
    }
  };
  paperStage.onpointermove = (e) => {
    if (dragging) {
      pan = [e.clientX - dragging[0], e.clientY - dragging[1]];
      drawSheet();
    }
  };
  paperStage.onpointerup = () => (dragging = null);
  observer = new ResizeObserver(drawSheet);
  observer.observe(paperStage);
  $("#reset").onclick = () => {
    model?.reset();
    cut = false;
    $("#plane").hidden = true;
    $("#slice").classList.remove("active");
    model?.section(false);
  };
  $("#front").onclick = () => model?.front();
  $("#slice").onclick = () => {
    cut = !cut;
    $("#plane").hidden = !cut;
    $("#slice").classList.toggle("active", cut);
    model?.section(cut, +$("#plane").value);
  };
  $("#plane").oninput = (e) => model?.section(true, +e.target.value);
  highlight(selected, false);
  try {
    const mesh = await api(`drawings/${key}/assets/mesh.json`);
    if (!current(t)) return;
    model = viewModel($("#mesh"), mesh, (id) => {
      const row =
        r.rows.find((v) => v.id === "bore_d" && v.faces.includes(id)) ||
        r.rows.find((v) => v.faces.includes(id));
      if (row) highlight(row);
      else {
        model.highlight([id]);
        $("#face-label").textContent = "F" + id;
      }
    });
    $(".stage-message").remove();
    model.highlight(selected?.faces || []);
  } catch (err) {
    if (current(t)) $(".stage-message").textContent = "三维预览暂不可用。";
    console.error(err);
  }
}
window.addEventListener("hashchange", route);
window.addEventListener("unhandledrejection", (e) => toast(e.reason?.message || "操作未完成"));
route();
