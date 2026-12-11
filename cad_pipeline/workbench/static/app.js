import { viewModel } from "./model.js";
import { pickDrawing } from "./catalogue.js";
import { editCredit } from "./review-actions.js";
import { libraryPage, sourcePage, datasetPage, evaluationPage } from "./pages.js";

export const $ = (s) => document.querySelector(s);
export const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
export const fmt = (n) => (n == null ? "—" : Number(Number(n).toFixed(3)).toString());
export const date = (s) => (s ? new Date(s).toLocaleString("zh-CN", { hour12: false }) : "—");
export async function api(path, body) {
  const response = await fetch(
    "/v1/" + path,
    body === undefined
      ? {}
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
  );
  const data = await response.json();
  if (!response.ok)
    throw Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail ?? data));
  return data;
}
export const states = {
  approved: "审图通过",
  pending: "待审图",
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
};
export const badge = (label, kind = "") => `<span class="badge dot ${kind}">${esc(label)}</span>`;
export const statusBadge = (state) =>
  badge(
    states[state] ?? state,
    ["approved", "completed", "converted"].includes(state)
      ? "good"
      : ["failed", "withdrawn"].includes(state)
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
export async function route() {
  const t = ++routeToken;
  model?.dispose();
  model = null;
  observer?.disconnect();
  if ($("#modal").open) $("#modal").close();
  $("#app").textContent = "正在载入…";
  let [page, key] = (location.hash.slice(1) || "parts").split("/");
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
    if (page === "review") await reviewPage(key || "Q01-r03", t);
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
async function reviewPage(key, t) {
  const r = await api(`drawings/${encodeURIComponent(key)}/review`);
  if (!current(t)) return;
  sessionStorage.lastDrawing = key;
  const base = `/v1/drawings/${encodeURIComponent(key)}/assets/`;
  let selected = r.rows.find((v) => v.id === "bore_d") || r.rows[0],
    page = 1,
    tab = r.ai_review ? "AI 审图" : "尺寸核对",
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
  const pages = r.documents.flatMap((d) =>
    d.pages.map((_, i) => d.number + " · " + (i + 1) + " / " + d.pages.length),
  );
  const meta = `<span>${esc(r.source.split("/").pop())}</span><span>${esc(r.family)} · STEP</span><span>${r.pages} 张图页</span>${badge("模型有效", "good")}${statusBadge(r.status)} ${r.frozen ? badge("题包已冻结", "blue") : ""} ${r.runs.some((x) => x.score != null) ? badge("已有评测", "good") : badge("本版待评测")}`;
  $("#app").innerHTML =
    hero(
      r.name,
      meta,
      revisionSelect +
        (r.policy === "benchmark-a4" ? button("rerun-ai", "重新审核") : "") +
        button("new-rev", "新建修订") +
        button("decision", "人工抽检", "primary"),
      key.startsWith("Q01") ? "Q01  /  NEMA-17" : r.sha.slice(0, 12),
    ) +
    `<div class="body"><div class="panels"><article class="panel"><div class="panel-head"><h2>三维模型</h2><small>STEP　/　mm</small></div>
  <div class="stage model" id="mesh"><span class="stage-message">正在读取实体网格…</span><span class="axis-key">X · Y · Z</span><div class="overlay">${button("front", "正视")}${button("slice", "剖切")}${button("reset", "复位")}</div><input class="slice" id="plane" aria-label="剖切位置" type="range" min="0" max="100" value="50" hidden></div>
  <div class="panel-foot"><span>${facts.solids ?? facts.solid_count} 个实体　·　${facts.faces ?? facts.face_count} 个面</span><b id="face-label"></b></div></article>
  <article class="panel"><div class="panel-head"><h2>二维图纸</h2><div class="paper-actions"><button id="ref">参考投影</button><select id="page" aria-label="选择图页">${options(
    Array.from({ length: r.pages }, (_, i) => [i + 1, pages[i] || "第 " + (i + 1) + " 页"]),
    1,
  )}</select></div></div>
  <div class="stage paper-stage" id="paper-stage"><div class="paper" id="paper"><img id="sheet" draggable="false" alt="当前图版工程图"><div id="marks"></div></div></div>
  <div class="panel-foot"><div class="paper-actions">${button("zoom-out", "−")}${button("fit", "整页")}${button("zoom-in", "＋")}</div><span><a href="${base}drawing.dxf" download>DXF ↓</a>　${r.files.includes("drawing.pdf") ? `<a href="${base}drawing.pdf" target="_blank">PDF ↗</a>` : ""}</span></div></article></div>
  <article class="card"><div id="tabs" class="tabbar"></div><div id="tab-content"></div></article></div>`;
  $(".hero .meta").insertAdjacentHTML(
    "beforeend",
    `<span>复原难度 ${r.classification.difficulty} / 100 · 准入线 ${r.classification.assessment.minimum}</span>`,
  );
  const weights = r.classification.assessment.points;
  $(".hero .meta").insertAdjacentHTML(
    "beforeend",
    `<details><summary>评分依据</summary>拓扑 ${weights.topology}/27 · 曲面 ${weights.surfaces}/22 · 定形参数 ${weights.dimensions}/22 · 内环 ${weights.connectivity}/17 · 装配 ${weights.assembly}/12</details>`,
  );
  if (r.policy === "benchmark-a4") {
    const stage = $(".paper-stage").parentElement;
    stage.querySelector(".panel-foot > span").innerHTML = r.documents
      .map(
        (d) =>
          '<a href="' +
          base +
          encodeURIComponent(d.pdf) +
          '" target="_blank">' +
          esc(d.number) +
          " PDF ↗</a>",
      )
      .join("　");
  }
  if (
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
  $("#decision").onclick = () =>
    dialog(
      "审图处置",
      `<div class="form-grid">${field(
        "",
        "决定",
        select("action", [
          ["approved", "审图通过"],
          ["returned", "退回修订"],
          ["withdrawn", "撤回分发"],
        ]),
      )}${field("", "审图人", input("author", localStorage.reviewer || "", "text", "required"))}${field("", "图页", input("page", page, "number", `min="1" max="${r.pages}" required`))}${field("", "特征", select("feature", [["", "整页"], ...r.rows.map((v) => [v.id, v.label])], selected?.id))}${field("", "审图依据", '<textarea name="note" rows="3"></textarea>', true)}</div>`,
      "保存决定",
      async (v) => {
        localStorage.reviewer = v.author;
        await api(`drawings/${key}/reviews`, { ...v, page: +v.page, binding: r.binding });
        await route();
      },
    );
  if ($("#rerun-ai"))
    $("#rerun-ai").onclick = async () => {
      await api("drawings/" + key + "/auto-review", {});
      toast("已加入审核队列");
    };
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
        }${field("", "替换 DXF（可选）", '<input type="file" name="drawing" accept=".dxf">', true)}${field("", "修订说明", '<textarea required name="note" rows="3"></textarea>', true)}</div><p class="muted">留空时从本图版重新出图。新修订将重新渲染并回读尺寸。</p>`,
        "生成修订",
        async (v, f) => {
          const file = f.elements.drawing.files[0];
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
    $("#face-label").textContent = row?.faces.length ? row.faces.map((id) => "F" + id).join(" · ") : "";
    drawSheet();
    drawTab();
  }
  function drawSheet() {
    const img = $("#sheet");
    img.src = base + (refMode ? `reference-${page}.png` : `sheet-${page}.png`);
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
    const tabs = [
      ...(r.ai_review ? ["AI 审图"] : []),
      "尺寸核对",
      "图框与打印",
      "修订历史",
      "评测记录",
      "来源与许可",
    ];
    $("#tabs").innerHTML = tabs
      .map(
        (v) =>
          `<button data-tab="${v}" class="${v === tab ? "active" : ""}">${v} ${v === "尺寸核对" ? `<span class="count">${r.covered}/${r.total}</span>` : ""}</button>`,
      )
      .join("");
    for (const b of document.querySelectorAll("[data-tab]"))
      b.onclick = () => {
        tab = b.dataset.tab;
        drawTab();
      };
    const content = $("#tab-content");
    if (tab === "AI 审图") {
      const a = r.ai_review;
      content.innerHTML =
        '<div class="record"><b>' +
        (a.engine === "openai-api" ? "OpenAI API" : "Codex CLI") +
        " · 自动审图</b>　" +
        statusBadge(a.state) +
        "<small>" +
        date(a.finished || a.started) +
        " · 修图 " +
        a.attempt +
        " 轮</small><p>" +
        esc([a.reason, ...a.issues].filter(Boolean).join(" · ")) +
        "</p></div>" +
        a.pages
          .map(
            (p) =>
              '<div class="record"><b>' +
              esc(p.number) +
              " · 第 " +
              p.page +
              " 页</b><p>" +
              esc(p.observed) +
              "</p><small>" +
              esc(p.issues.join(" · ")) +
              "</small></div>",
          )
          .join("");
    } else if (tab === "尺寸核对") {
      const rows = [...r.rows];
      rows.sort((a, b) => Number(b.id === "bore_d") - Number(a.id === "bore_d"));
      let show = expanded ? rows : rows.slice(0, 6);
      if (selected && !show.includes(selected)) show = [selected, ...show.slice(1)];
      content.innerHTML =
        table(
          ["核对项", "模型实测 / mm", "图面读数", "DXF 实体", "审查状态"],
          show
            .map(
              (v) =>
                `<tr data-row="${esc(v.id)}" class="${selected?.id === v.id ? "selected" : ""}"><td><b>${esc(v.label)}</b></td><td class="num">${fmt(v.expected)}</td><td>${esc(v.display || "—")}</td><td class="num">${esc(
                  v.handles
                    .slice(0, 2)
                    .map((h) => "#" + h)
                    .join(" · ") || "—",
                )}</td><td>${v.issues.length ? badge("待处理", "wait") : badge("一致", "good")}</td></tr>`,
            )
            .join(""),
        ) +
        `<div class="cardfoot spread"><span>${selected ? esc(selected.view) + "　" + esc(selected.issues.join(" · ")) : ""}</span>${rows.length > 6 ? button("expand", expanded ? "收起" : "显示全部 " + rows.length + " 项", "link") : ""}</div>`;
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
        `<div class="cardfoot">${esc(r.issues.join(" · ") || "摘要与当前图纸一致")}</div>`;
    } else if (tab === "修订历史") {
      content.innerHTML =
        r.versions
          .map(
            (v) =>
              `<a class="record ${v.id === key ? "active" : ""}" href="#review/${esc(v.id)}">图版 ${esc(v.version)}　<code>${esc(v.id)}</code><small>${esc(v.note || v.parent || "")}</small></a>`,
          )
          .join("") +
        r.decisions
          .map(
            (d) =>
              `<div class="record">${statusBadge(d.action)}　${esc(d.author)}　${esc(d.note)}<small>${date(d.created)} · 第 ${d.page} 页</small></div>`,
          )
          .join("");
    } else if (tab === "来源与许可") {
      content.innerHTML =
        '<div class="record"><b>' +
        esc(r.source_path) +
        "</b><small>" +
        esc(r.source) +
        " · " +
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
                `<a class="record" href="#runs/${esc(v.id)}">${esc(v.title)}　${statusBadge(v.state)}　${v.score == null ? "" : fmt(v.score) + " / 100"}</a>`,
            )
            .join("")
        : '<div class="empty">本图版待评测。<a href="#runs">查看评测记录 →</a></div>';
  }
  $("#page").onchange = (e) => {
    page = +e.target.value;
    pan = [0, 0];
    drawSheet();
  };
  $("#ref").onclick = () => {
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
  const mesh = await api(`drawings/${key}/assets/mesh.json`);
  if (!current(t)) return;
  try {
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
    $(".stage-message").textContent = "三维预览需要 WebGL。";
    console.error(err);
  }
}
window.addEventListener("hashchange", route);
window.addEventListener("unhandledrejection", (e) => toast(e.reason?.message || "操作未完成"));
route();
