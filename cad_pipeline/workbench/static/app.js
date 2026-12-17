import { viewModel } from "./model.js";
import { designPanel } from "./design.js";
import { reversePanel } from "./reverse.js";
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
export let canPurge = false;
export async function api(path, body, method = body === undefined ? "GET" : "POST") {
  const response = await fetch(
    "/v1/" + path,
    body === undefined
      ? { method }
      : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
  );
  canPurge = response.headers.get("X-Workbench-Purge") === "1";
  const data = await response.json();
  if (!response.ok)
    throw Error(response.status === 404 ? "记录已不存在，请刷新页面" :
      messageForUser(data.detail, "操作未完成，请检查输入后重试"));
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
  mechanical_checks_passed: "几何检查通过",
  geometry_confirmed: "已核对设计依据",
  geometry_change: "建议修订",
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
  idle: "空闲", pending_conversion: "待转换", evaluation_complete: "评分完成", passed: "通过", complete: "完成",
  candidate_frozen: "候选已冻结", exported: "已导出", reconciliation_required: "待现场核对",

};
export const badge = (label, kind = "") => `<span class="badge ${kind}">${esc(label)}</span>`;
export const statusBadge = (state) =>
  badge(
    states[state] ?? "待确认",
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
export function messageForUser(value, fallback) {
  if (typeof value !== "string") return fallback;
  if (/quota exceeded|用量不足/i.test(value)) return "本机 AI 用量暂不可用";
  if (/timed out|TimeoutExpired|调用超时/i.test(value)) return "处理超时，请重试";
  if (/Another pipeline is writing/.test(value)) return "正在处理其他批次，请稍后重试";
  if (/无有效闭合实体/.test(value)) return "未找到有效的闭合实体，请检查 STEP 文件。";
  const technical = /(?:[a-z]:[\\/]|Traceback|Command ['"]|\.py\b|https?:\/\/|\b[a-f0-9]{12,}\b|[a-z]+_[a-z]+|#[A-F\d]{2,}\b)/i;
  return value.trim().split(/[\n；]/).find(line =>
    line.length <= 120 && /[\u3400-\u9fff]/.test(line) && !technical.test(line)) || fallback;
}
export function feedback(value, fallback = "处理未完成") {
  return value ? '<p>' + esc(messageForUser(value, fallback)) + '</p>' : "";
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
        `<a class="nav-item ${id === page ? "active" : ""}" href="#${id}${id === "review" && sessionStorage.lastDrawing ? "/" + encodeURIComponent(sessionStorage.lastDrawing) : ""}"><span class="glyph">${icon}</span>${label}</a>`,
    )
    .join("");
  $("#breadcrumb").innerHTML = `工作区 &nbsp; / &nbsp; <b>${title}</b>`;
  try {
    if (page === "review" && !key) {
      const lib = await api("library");
      if (!current(t)) return;
      const first = lib.parts.find(p => p.current);
      if (first) location.replace("#review/" + encodeURIComponent(first.current.id));
      else location.replace("#parts/processing");
      return;
    }
    if (page === "review") await reviewPage(key, t,
      typeof preferredTab === "string" ? preferredTab : ({ ai: "AI 审图", runs: "复原评测" }[section] || "图纸核验"), section);
    else
      await (
        { parts: libraryPage, sources: sourcePage, datasets: datasetPage, runs: evaluationPage }[page] ??
        libraryPage
      )(key, t);
  } catch (e) {
    if (current(t))
      $("#app").innerHTML =
        `<div class="empty error">${esc(messageForUser(e.message, "加载失败，请刷新页面"))}　<a href="#parts">返回零件库</a></div>`;
  }
}
async function reviewPage(key, t, initialTab, initialMark) {
  const r = await api(`drawings/${encodeURIComponent(key)}/review`);
  if (!current(t)) return;
  const upstream = r.upstream_review;
  sessionStorage.lastDrawing = key;
  $("#nav .active").href = "#review/" + encodeURIComponent(key);
  const base = `/v1/drawings/${encodeURIComponent(key)}/assets/`;
  const linked = !!upstream && r.rows.some(v => v.targets);
  let selected = linked ? null : r.rows.find((v) => v.id === "bore_d") || r.rows[0],
    page = 1,
    tab = upstream && !["修订历史", "来源与许可"].includes(initialTab) ? "审图结果" : initialTab,
    expanded = false,
    zoom = 1,
    pan = [0, 0],
    cut = false,
    refMode = false;
  const revisionSelect = `<select id="revision" aria-label="切换图版" ${r.versions.length < 2 ? "hidden" : ""}>${options(
    r.versions.sort((a, b) => Number(b.version) - Number(a.version)).map((v) => [v.id, "图版 " + v.version]),
    key,
  )}</select>`;
  const facts = r.facts;
  const nativeFile = ["drawing-prt.zip", "drawing.prt"].find(name => r.files.includes(name));
  const pages = r.documents.flatMap((d) =>
    d.pages.map((_, i) => upstream ? "第 " + (r.documents.indexOf(d) + 1) + " 页" : d.number + "　" + (i + 1) + " / " + d.pages.length),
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
  <article class="panel"><div class="panel-head"><h2>二维图纸</h2><div class="paper-actions">${upstream ? "" : button("ref", "参考投影")}<select id="page" aria-label="选择图页" ${r.pages < 2 ? "hidden" : ""}>${options(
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
  let member = -1, related = [], picked = [], reverse, focus;
  const controls = document.createElement("div");
  if (linked) {
    controls.className = "geometry-controls";
    $(".panels").after(controls);
    if (r.reverse) {
      const host = document.createElement("div");
      controls.after(host);
      reverse = reversePanel(host, r, showEvidence);
    }
    $("#paper-stage").classList.add("linked-sheet");
    $("#paper-stage").parentElement.querySelector(".panel-head .paper-actions")
      .insertAdjacentHTML("afterbegin", '<button id="show-marks" aria-pressed="false">显示标注位置</button>');
    $("#show-marks").onclick = e => {
      const visible = $("#paper-stage").classList.toggle("show-marks");
      e.currentTarget.setAttribute("aria-pressed", visible);
      e.currentTarget.textContent = visible ? "隐藏标注位置" : "显示标注位置";
    };
  }
  function markLabel(row) {
    return row.label.replace(/^(孔径|沉孔直径)\s+(?:(\d+)X )?/, (_, name, count) =>
      name + " " + (count ? count + " × " : "") + "⌀");
  }
  function paintAnchors() {
    $("#paper .model-points")?.remove();
    if (!selected?.linked || !selected.anchors?.length || !selected.marks.some(m => m.page === page)) return;
    const points = selected.anchors.map(([x, y, diameter], i) => {
      if (member >= 0 && member !== i) return "";
      const size = diameter ? `max(5px, ${diameter * 100}%)` : `max(1.8px, ${8/zoom}px)`;
      return `<i class="${i === 1 && selected.kind === "span" ? "last" : ""}" style="left:${100*x}%;top:${100*y}%;width:${size}"></i>`;
    }).join("");
    $("#paper").insertAdjacentHTML("beforeend", `<div class="model-points" aria-hidden="true">${points}</div>`);
  }
  function fitPaper() {
    zoom = 1;
    pan = [0, 0];
    drawSheet();
  }
  function paintSelection() {
    if (!linked) return model?.highlight(selected?.faces || []);
    const row = selected;
    const targets = row?.targets || [];
    const span = row?.linked && row.kind === "span" && targets.length === 2;
    const group = row?.linked && !span && targets.length > 1;
    const faces = member >= 0 ? targets[member].faces : row?.faces || picked;
    if (focus) model?.highlight(picked, focus.second || [], true);
    else model?.highlight(faces, span ? targets[1].faces : [], member >= 0);
    $("#face-label").textContent = focus ? (focus.second ? "蓝色与橙色为交叠实体" : "选中几何") : span ? "蓝色起点　橙色终点" : "";
    const message = row ? (row.linked ? markLabel(row) : "此标注的关联面待核对") :
      focus?.reason || (picked.length ? "选中面暂无直接关联的标注" : "点选图纸标注或模型表面，查看对应几何");
    controls.innerHTML = `<span role="status">${esc(message)}</span>
      ${group && !focus ? `<select id="member" aria-label="选择重复特征"><option value="-1">全部 ${targets.length} 处</option>
        ${targets.map((t,i) => `<option value="${i}" ${member === i ? "selected" : ""}>第 ${i+1} 处</option>`).join("")}</select>` : ""}
      ${related.length > 1 ? `<select id="related" aria-label="此面的关联标注">${related.map(v =>
        `<option value="${esc(v.id)}" ${v.id === row.id ? "selected" : ""}>${esc(markLabel(v))}</option>`).join("")}</select>` : ""}
      <select id="find-mark" aria-label="按名称查找标注"><option value="">查找标注</option>${r.rows.map(v =>
        `<option value="${esc(v.id)}">${esc(markLabel(v))}</option>`).join("")}</select>
      ${row || picked.length || focus ? button("clear-mark", "取消选择") : ""}`;
    if ($("#member")) $("#member").onchange = e => {
      member = +e.target.value;
      paintSelection();
      if (row.anchors?.length && member >= 0) {
        const [x, y] = row.anchors[member];
        const paper = $("#paper");
        zoom = Math.max(zoom, 5);
        pan = [(0.5-x)*paper.clientWidth*zoom, (0.5-y)*paper.clientHeight*zoom];
        drawSheet();
      } else fitPaper();
    };
    if ($("#related")) $("#related").onchange = e => highlight(related.find(v => v.id === e.target.value), true, picked, focus);
    if ($("#clear-mark")) $("#clear-mark").onclick = () => { highlight(null, false); fitPaper(); };
    $("#find-mark").onchange = e => highlight(r.rows.find(v => v.id === e.target.value));
  }
  function showEvidence(item) {
    if (!item) { highlight(null, false); fitPaper(); return; }
    const candidates = r.rows.filter(row => item.annotations.includes(row.id));
    const row = candidates.find(v => v.kind === "pattern") || candidates.find(v => v.kind === "note") || candidates[0];
    highlight(row, true, item.faces || [item.id], item);
    if (!row) fitPaper();
  }
  function highlight(row, changePage = true, faceIds = [], evidence = null) {
    selected = row;
    focus = evidence;
    reverse?.sync(evidence);
    picked = faceIds;
    related = evidence ? r.rows.filter(v => evidence.annotations.includes(v.id)) :
      faceIds.length ? r.rows.filter(v => v.faces.some(id => faceIds.includes(id))) : [];
    member = row?.linked && row.kind !== "span" && row.targets.length > 1 ?
      row.targets.findIndex(t => t.faces.some(id => picked.includes(id))) : -1;
    if (changePage && row?.marks?.length) {
      page = row.marks[0].page;
      $("#page").value = String(page);
    }
    if (!linked) $("#face-label").textContent = row?.faces.length ? featureLabel(row.label) : "";
    paintSelection();
    if (linked && row?.marks.length && (changePage || zoom === 1)) {
      const [x,y,w,h] = row.marks[0].rect;
      const sheet = $("#paper");
      zoom = Math.min(7, Math.max(3, 0.38 / Math.max(w,h)));
      pan = [(0.5-x-w/2)*sheet.clientWidth*zoom, (0.5-y-h/2)*sheet.clientHeight*zoom];
    }
    drawSheet();
    if (!linked || !$("#tabs").children.length) drawTab();
  }
  function drawSheet() {
    if (!current(t)) return;
    const img = $("#sheet");
    const doc = r.documents.find((d) => d.pages.includes(`sheet-${page}.png`));
    if (doc?.svg && $("#sheet-svg")) $("#sheet-svg").href = base + encodeURIComponent(doc.svg);
    if (doc?.dxf) {
      $("#drawing-dxf").href = base + doc.dxf.split("/").map(encodeURIComponent).join("/");
      $("#drawing-dxf").textContent = "DXF ↓";
    }
    img.src = base + (refMode ? `reference-${page}.png` : `sheet-${page}.png`);
    if (upstream) $("#sheet-png").href = img.src;
    const paint = () => {
      if (!current(t) || !img.isConnected) return;
      const stage = $("#paper-stage"),
        paper = $("#paper");
      const ratio = (img.naturalWidth || 297) / (img.naturalHeight || 210);
      const w = Math.min(stage.clientWidth - 14, (stage.clientHeight - 12) * ratio);
      paper.style.width = w + "px";
      paper.style.height = w / ratio + "px";
      paper.style.transform = `translate(${pan[0]}px,${pan[1]}px) scale(${zoom})`;
      paper.style.setProperty("--mark-width", (1.5 / zoom) + "px");
    };
    img.onload = paint;
    paint();
    if (linked) paintAnchors();
    $("#marks").innerHTML = refMode
      ? ""
      : r.rows
          .flatMap((row) =>
            row.marks
              .filter((m) => m.page === page)
              .map((m) => {
                const [x, y, w, h] = m.rect;
                return `<button class="hot ${m.kind === "CIRCLE" ? "circle" : "dim"} ${row.id === selected?.id ? "sel" : related.includes(row) ? "related" : ""}" data-feature="${esc(row.id)}" aria-label="${esc(featureLabel(row.label))}" title="${esc(featureLabel(row.label))}" style="left:${x * 100}%;top:${y * 100}%;width:${w * 100}%;height:${h * 100}%"></button>`;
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
    const tabs = upstream ? ["审图结果", "修订历史", "来源与许可"] : [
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
    if (tab === "审图结果") {
      const coverage = upstream.feature_coverage;
      const result = {solid_verified: upstream.on_view ? "图示尺寸与源模型复建结果一致" : "几何复建通过", profile_required: "复建需附带原大轮廓",
        reconstruction_pending: "几何复建待复核",
        dimensions_checked: "已核对图示尺寸", partial: "仅标注部分特征，无法据此完整复建"};
      const bounds = facts.bounds_mm;
      const size = upstream.drawing_size_mm?.length === 3 ? upstream.drawing_size_mm.map(v => fmt(v)).join(" × ") :
        bounds?.length === 6 ? [0,1,2].map(i => fmt(bounds[i+3] - bounds[i])).join(" × ") : "";
      const gaps = [...new Set((coverage?.features || []).filter(f => f.status === "missing").map(f => f.label))];
      const issues = (upstream.issues || []).filter(i => !(i.code === "feature_gap" && gaps.length)
          && !(i.code === "envelope_only" && coverage?.mode === "partial"))
        .map(i => messageForUser(i.message, "有未确认的图纸信息，请人工复核。"));
      const prompts = r.design && !r.design.blockers.length ? [] : (upstream.questions || []).map(q => q.prompt).filter(Boolean);
      const geometry = upstream.geometry_only;
      const passed = (upstream.rule_checks?.rules || []).filter(rule => rule.status === "passed");
      const todo = [...new Set([...issues, ...(geometry ? [] : prompts)])];
      const details = [
        gaps.length ? `<p>待补标　${esc(gaps.slice(0, 6).join("、"))}${gaps.length > 6 ? "等" : ""}</p>` : "",
        todo.length ? `<ul>${todo.map(text => `<li>${esc(text)}</li>`).join("")}</ul>` : "",
        r.design ? '<div id="design-panel"></div>' : "",
      ].join("");
      const downloads = [
        [nativeFile, nativeFile?.endsWith(".zip") ? "NX 装配包" : "NX 图纸"],
        [r.pages > 1 && "drawing-dxf.zip", "全部 DXF"], ["profile.dxf", "原大轮廓 DXF"],
        ["rebuilt.step", "复建 STEP"], ["source.step", "源 STEP"],
      ].filter(([name]) => name === "source.step" || r.files.includes(name));
      content.innerHTML = `<div class="review-summary"><section><h3>图纸核验</h3>
        ${size ? `<p>外形尺寸　${esc(size)} mm</p>` : ""}
        ${nativeFile ? `<p>NX 7.5 重开核对　${esc(upstream.dimensions_verified)} / ${esc(upstream.dimension_count)} 项${upstream.on_view ? "图上关联尺寸" : "尺寸"}</p>` : ""}
        ${upstream.coordinate_rows ? `<p>轮廓与孔位表　已核对 ${esc(upstream.coordinate_rows)} 行</p>` : ""}
        <p>${esc(result[coverage?.mode] || "请人工核对图纸")}${geometry || upstream.manufacturing_release ? "" : "。尚未放行制造。"}</p>
        ${geometry && passed.length ? `<details><summary>通过 ${passed.length} 项制图检查</summary><ul>${passed.map(rule => `<li>${esc(rule.label)}</li>`).join("")}</ul></details>` : ""}
        <div class="drawing-links">${downloads.map(([name, label]) =>
          `<a class="btn" href="${base}${name}" download>${label} ↓</a>`).join("")}</div>
        </section>${details ? `<section><h3>${geometry ? "需要复核" : r.design && !r.design.blockers.length ? "加工要求" : "待确认"}</h3>${details}</section>` : ""}</div>`;
      if (r.design) designPanel($("#design-panel"), r);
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
        "自动审图</b>　" +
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
        `<div class="cardfoot spread">${selected ? '<details><summary>所选项依据</summary><p>' + esc(selected.view) + '</p>' + esc(selected.issues.join("　")) + '</details>' : ""}${rows.length > 6 ? button("expand", expanded ? "收起" : "显示全部 " + rows.length + " 项", "link") : ""}</div>`;
      for (const tr of content.querySelectorAll("tr[data-row]"))
        tr.onclick = () => highlight(r.rows.find((v) => v.id === tr.dataset.row));
      if ($("#expand"))
        $("#expand").onclick = () => {
          expanded = !expanded;
          drawTab();
        };
    } else if (tab === "图框与打印") {
      content.innerHTML =
        table(
          ["布局", "幅面", "比例", "设计说明"],
          r.format_report.pages
            .map(
              (p) =>
                `<tr><td>${esc(p.layout)}</td><td>${esc(p.fields?.FORMAT || (p.paper_mm ?? r.format_report.paper_mm ?? []).join(" × "))}</td><td>${esc(p.fields?.SCALE || facts.paper_scale || "—")}</td><td>${esc([p.fields?.DESC_1, p.fields?.DESC_2].filter(Boolean).join(" "))}</td></tr>`,
            )
            .join(""),
        ) +
        `<div class="cardfoot">${esc(r.issues.join("　") || "图框检查通过")}</div>`;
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
              `<div class="record">${statusBadge(d.action)}　${esc(d.author)}　${esc(d.note)}<small>${date(d.created)}　${d.action.startsWith("geometry_") ? esc(reverse?.find(d.feature)?.label || reverse?.find(d.feature)?.reason || "本图版") : "第 " + d.page + " 页"}</small></div>`,
          )
          .join("");
    } else if (tab === "来源与许可") {
      content.innerHTML =
        '<div class="record"><b>' +
        esc(r.source_path.split(/[\\/]/).pop()) +
        "</b><p>" +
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
                `<a class="record" href="#runs/${esc(v.id)}">${esc(v.title)}　${statusBadge(v.state)}　${v.score == null ? "" : fmt(v.score) + " / 100"}</a>`,
            )
            .join("")
        : '<div class="empty">本图版待评测。<a href="#runs">查看评测记录 →</a></div>';
  }
  $("#page").onchange = (e) => {
    page = +e.target.value;
    pan = [0, 0];
    if (linked) highlight(null, false);
    drawSheet();
  };
  if ($("#ref")) $("#ref").onclick = () => {
    refMode = !refMode;
    $("#ref").textContent = refMode ? "返回图纸" : "参考投影";
    drawSheet();
  };
  $("#zoom-in").onclick = () => {
    zoom = Math.min(linked ? 9 : 4, zoom * 1.35);
    drawSheet();
  };
  $("#zoom-out").onclick = () => {
    zoom = Math.max(1, zoom / 1.35);
    if (zoom === 1) pan = [0, 0];
    drawSheet();
  };
  $("#fit").onclick = fitPaper;
  let dragging;
  const paperStage = $("#paper-stage");
  if (linked) {
    paperStage.addEventListener("wheel", e => {
      e.preventDefault();
      const rect = paperStage.getBoundingClientRect();
      const next = Math.min(9, Math.max(1, zoom * Math.exp(-0.0015 * e.deltaY)));
      const pointer = [e.clientX-rect.left-rect.width/2, e.clientY-rect.top-rect.height/2];
      pan = next === 1 ? [0,0] : pointer.map((p,i) => p - (p-pan[i]) * next / zoom);
      zoom = next;
      drawSheet();
    }, { passive: false });
  }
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
  paperStage.onpointercancel = paperStage.onpointerup = () => (dragging = null);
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
  if (linked && initialMark) {
    const row = r.rows.find(v => v.id === initialMark);
    const item = reverse?.find(initialMark);
    const img = $("#sheet");
    if (row || item) {
      const reveal = () => { if (current(t)) item ? showEvidence(item) : highlight(row); };
      if (img.complete && img.naturalWidth) reveal();
      else img.addEventListener("load", reveal, {once:true});
    }
  }
  try {
    const mesh = await api(`drawings/${key}/assets/mesh.json`);
    if (!current(t)) return;
    model = viewModel($("#mesh"), mesh, (id) => {
      if (linked) {
        const evidence = id.map(k => reverse?.find(k)).find(Boolean);
        if (evidence && evidence.status !== "direct") {
          showEvidence(evidence);
          return;
        }
        const matches = r.rows.filter(v => v.faces.some(k => id.includes(k)));
        const row = matches.find(v => v.kind === "pattern") || matches.find(v => v.kind === "note") || matches[0];
        highlight(row, true, id);
        if (evidence) reverse.sync(evidence);
        return;
      }
      const row =
        r.rows.find((v) => v.id === "bore_d" && v.faces.includes(id)) ||
        r.rows.find((v) => v.faces.includes(id));
      if (row) highlight(row);
      else {
        model.highlight([id]);
        $("#face-label").textContent = "已选中面";
      }
    }, linked);
    $(".stage-message").remove();
    paintSelection();
  } catch (err) {
    if (current(t)) $(".stage-message").textContent = "三维预览暂不可用。";
    console.error(err);
  }
}
window.addEventListener("hashchange", route);
window.addEventListener("unhandledrejection", (e) => toast(e.reason?.message || "操作未完成"));
route();
