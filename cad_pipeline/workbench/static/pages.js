import {
  $,
  api,
  badge,
  button,
  current,
  date,
  detail,
  dialog,
  esc,
  field,
  fmt,
  hero,
  input,
  options,
  route,
  select,
  states,
  statusBadge,
  table,
  toast,
} from "./app.js";
import { samplingPanel } from "./review-actions.js";

const stat = (label, n, filter) =>
  `<button class="stat" data-filter="${filter}"><small>${label}</small><strong>${n}</strong></button>`;
const cellLink = (id, text) => `<a href="#review/${encodeURIComponent(id)}">${esc(text)}</a>`;
const profiles = [
  ["mixed", "DXF 与逐页 PNG"],
  ["png", "仅逐页 PNG"],
  ["dxf", "仅 DXF"],
];
const splits = [
  ["all", "全部划分"],
  ["train", "训练集"],
  ["validation", "验证集"],
  ["test", "测试集"],
];
const splitName = (x) => splits.find(([k]) => x === k)?.[1] || x;

export async function libraryPage(key, t) {
  const lib = await api("library");
  if (!current(t)) return;
  const parts = lib.parts;
  const counts = {
    all: parts.length,
    approved: parts.filter((p) => p.current?.review === "approved").length,
    frozen: parts.filter((p) => p.versions.some((v) => v.frozen)).length,
    evaluated: parts.filter((p) => p.evaluated).length,
    unconverted: parts.filter((p) => !p.current).length,
  };
  $("#app").innerHTML =
    hero(
      "零件库",
      "<span>模型、图纸修订与来源</span>",
      `<a class="btn primary" href="#sources">采集零件</a>`,
    ) +
    `<div class="body"><div class="stats">${[
      ["全部零件", "all"],
      ["审图通过", "approved"],
      ["已有冻结题包", "frozen"],
      ["已评测", "evaluated"],
    ]
      .map(([l, k]) => stat(l, counts[k], k))
      .join("")}</div>
    <div class="card"><div class="filters"><input id="search" placeholder="搜索零件、摘要或来源" aria-label="搜索零件"><select id="family">${options([["", "全部零件族"], ...[...new Set(parts.map((p) => p.family))].map((s) => [s, s])])}</select><input id="since" type="date" aria-label="从日期筛选"><span id="part-count" class="muted"></span></div><div id="part-table"></div></div></div>`;
  let filter = "all";
  function paint() {
    const q = $("#search").value.toLowerCase(),
      f = $("#family").value,
      d = $("#since").value;
    const result = parts.filter(
      (p) =>
        (!f || p.family === f) &&
        (!d || p.updated.slice(0, 10) >= d) &&
        [p.name, p.sha, p.origin, p.path].some((v) => v.toLowerCase().includes(q)) &&
        (filter === "all" ||
          (filter === "approved" && p.current?.review === "approved") ||
          (filter === "frozen" && p.versions.some((v) => v.frozen)) ||
          (filter === "evaluated" && p.evaluated) ||
          (filter === "unconverted" && !p.current)),
    );
    $("#part-count").textContent = result.length + " 件";
    $("#part-table").innerHTML = table(
      ["零件", "来源 / 最近处理", "图版", "状态", "许可"],
      result
        .map(
          (p) =>
            `<tr><td>${p.current ? cellLink(p.current.id, p.name) : esc(p.name)}<br><small class="num">${p.sha.slice(0, 12)}</small>${p.snapshots.length ? "<br><small>" + esc(p.snapshots.join(" · ")) + "</small>" : ""}</td><td>${esc(p.origin.split("/").pop())}<br><small>${date(p.updated)}</small></td><td>${p.versions.map((v) => cellLink(v.id, "R" + v.version)).join("　") || "—"}</td><td>${statusBadge(p.current?.review || p.status)}${p.detail ? `<small> ${esc(p.detail)}</small>` : ""}</td><td>${esc(p.license || "待核")}</td></tr>`,
        )
        .join(""),
    );
  }
  $("#search").oninput = paint;
  $("#family").onchange = paint;
  $("#since").onchange = paint;
  document.querySelectorAll("[data-filter]").forEach(
    (b) =>
      (b.onclick = () => {
        filter = b.dataset.filter;
        paint();
      }),
  );
  paint();
}

export async function sourcePage(key, t) {
  $("#app").innerHTML =
    hero("采集与转换", "<span>从固定提交抓取 STEP / STP，分批生成工程图</span>") +
    `<div class="body support"><form id="sync" class="card pad"><h2>新建批次</h2><div class="form-grid">
    ${field(
      "",
      "来源",
      select("source", [
        ["github", "GitHub 仓库"],
        ["examples", "本地配对样例"],
      ]),
      true,
    )}
    ${field("", "仓库", input("repo", "FreeCAD/FreeCAD-library"), true)}${field("", "目录", input("prefix", "Mechanical Parts/Mountings"), true)}
    ${field("", "提交、分支或标签", input("ref", "HEAD"), true)}
    ${field("", "抓取数", input("fetch_count", 10, "number", 'min="0" required'))}${field("", "转换数", input("convert_count", 5, "number", 'min="0" required'))}
    ${field("", "并行进程", input("workers", 2, "number", 'min="1" required'))}</div>
    <p><label class="check"><input type="checkbox" name="fill">按成功数补足额度</label></p><p><label class="check"><input type="checkbox" name="retry_failed">重试失败或退回件</label></p>
    <button class="primary" type="submit">启动批次</button></form><article class="card"><div class="panel-head"><h2>批次记录</h2>${button("reload-jobs", "刷新")}</div><div id="jobs"></div></article></div>`;
  const form = $("#sync");
  form.elements.source.onchange = () => {
    const local = form.elements.source.value === "examples";
    for (const n of ["repo", "prefix", "ref"]) form.elements[n].disabled = local;
  };
  async function refresh() {
    const list = await api("jobs");
    if (!current(t)) return;
    $("#jobs").innerHTML = list.length
      ? list
          .map(
            (j) =>
              `<div class="record"><div class="spread"><b>${esc(j.request?.repo || j.source)}</b>${statusBadge(j.state)}</div><small>${date(j.created)}　·　抓取 ${j.request.fetch_count}　转换 ${j.request.convert_count}</small><small>${esc(j.last_event?.[0] || j.detail || "")}</small>${j.result ? `<details><summary>批次报告</summary>${detail(j.result)}</details>` : ""}</div>`,
          )
          .join("")
      : '<div class="empty">尚无批次记录。</div>';
    if (list.some((j) => ["running", "queued"].includes(j.state)))
      setTimeout(() => {
        if (current(t)) refresh();
      }, 2000);
  }
  form.onsubmit = async (e) => {
    e.preventDefault();
    const b = form.querySelector("[type=submit]");
    b.disabled = true;
    try {
      const v = Object.fromEntries(new FormData(form));
      await api(`sources/${v.source}/sync`, {
        request_id: crypto.randomUUID(),
        repo: v.repo,
        prefix: v.prefix,
        ref: v.ref,
        fetch_count: +v.fetch_count,
        convert_count: +v.convert_count,
        workers: +v.workers,
        fill: !!v.fill,
        retry_failed: !!v.retry_failed,
      });
      await refresh();
      toast("批次已加入队列");
    } finally {
      b.disabled = false;
    }
  };
  $("#app").insertAdjacentHTML(
    "beforeend",
    '<div class="body"><article class="card" id="blind-panel"></article></div>',
  );
  const weekly = await api("metrics/weekly");
  if (!current(t)) return;
  const duration =
    weekly.median_conversion_seconds === null
      ? "尚无耗时记录"
      : fmt(weekly.median_conversion_seconds) + " 秒 / 件";
  $("#blind-panel").parentElement.insertAdjacentHTML(
    "beforebegin",
    '<div class="body"><article class="card pad"><h2>近七日生产记录</h2><p>冻结题净增 ' +
      (weekly.released - weekly.withdrawn) +
      "　·　当前待审 " +
      weekly.backlog +
      "　·　出图中位耗时 " +
      duration +
      "　·　重开导出 " +
      weekly.exports +
      "　·　主分测全 " +
      weekly.full_measurement +
      " / " +
      weekly.scored +
      "</p></article></div>",
  );
  $("#reload-jobs").onclick = refresh;
  await Promise.all([refresh(), samplingPanel($("#blind-panel"), () => current(t))]);
}

export async function datasetPage(key, t) {
  const [releases, lib] = await Promise.all([api("releases"), api("library")]);
  if (!current(t)) return;
  $("#app").innerHTML =
    hero("数据集", "<span>预览题包、按组切分与冻结发布</span>") +
    `<div class="body support"><form id="build" class="card pad"><h2>构建计划</h2><div class="form-grid">
    ${field("", "数据集名", input("dataset", "mechanical", "text", 'required pattern="[A-Za-z0-9_-]+"'), true)}
    ${field("", "零件族", select("family", [["", "全部零件族"], ...[...new Set(lib.parts.map((p) => p.family))].map((f) => [f, f])]))}
    ${field("", "输入媒介", select("input_profile", profiles))}${field("", "来源关键词", input("source"))}${field("", "许可", input("license"))}
    ${field("", "训练 / 验证 / 测试", input("ratios", "80/10/10"))}${field("", "切分种子", input("seed", 42, "number"))}
    ${field("", "最多页数（0 为不限）", input("max_pages", 0, "number", 'min="0"'))}${field("", "最多面数（0 为不限）", input("max_faces", 0, "number", 'min="0"'))}</div><button class="primary">预览计划</button></form>
    <article class="card"><div class="panel-head"><h2>发布预览</h2></div><div id="plan-result" class="empty">选择筛选条件后预览附件与分组。</div></article></div>
    <div class="body" style="padding-top:0"><article class="card"><div class="panel-head"><h2>已冻结版本</h2></div><div id="snapshots"></div></article></div>`;
  const snapshot = (s, i) => {
    const earlier = releases.slice(i + 1).find((v) => v.name === s.name),
      old = earlier?.members || [];
    const added = s.members.filter((m) => !old.some((o) => o.sha === m.sha)).length,
      removed = old.filter((o) => !s.members.some((m) => m.sha === o.sha)).length;
    const changed = s.members.filter((m) =>
      old.some((o) => o.sha === m.sha && o.binding !== m.binding),
    ).length;
    return `<div class="record"><div class="spread"><b>${esc(s.name)} / ${esc(s.version)}</b><a href="/v1/releases/${encodeURIComponent(s.id)}/public.zip">下载公开题包 ↓</a></div><small>${date(s.created)}　·　${s.members.length} 题　·　新增 ${added} / 替换 ${changed} / 移除 ${removed}</small><details><summary>成员与划分</summary>${s.members.map((m) => `<div>${cellLink(m.revision, m.case + "　" + m.name)}　${splitName(m.split)}</div>`).join("")}</details></div>`;
  };
  $("#snapshots").innerHTML =
    releases.map(snapshot).join("") || '<div class="empty">尚无发布版本。</div>';
  $("#build").onsubmit = async (e) => {
    e.preventDefault();
    const v = Object.fromEntries(new FormData(e.target));
    v.ratios = v.ratios.split("/").map(Number);
    v.seed = +v.seed;
    v.max_pages = +v.max_pages;
    v.max_faces = +v.max_faces;
    const p = await api("dataset-builds/preview", v);
    if (!current(t)) return;
    const result = $("#plan-result");
    result.className = "";
    result.innerHTML =
      `<div class="toolbar"><b>可用 ${p.members.length} 题　·　排除 ${p.excluded.length} 项</b>${p.members.length ? button("freeze", "冻结发布", "primary") : ""}</div>` +
      table(
        ["成员", "分组 / 划分", "公开附件顺序"],
        p.members
          .map(
            (m) =>
              `<tr><td>${cellLink(m.revision, m.name)}</td><td>${esc(m.group)}<br>${splitName(m.split)}</td><td>${[m.inputs.task, ...m.inputs.attachments].map((a) => esc(a.path)).join(" → ")}</td></tr>`,
          )
          .join(""),
      ) +
      `<div class="cardfoot"><details><summary>查看排除原因</summary>${p.excluded.map((x) => `<p>${esc(x.revision)}　${esc(x.reason)}</p>`).join("") || "无"}</details></div>`;
    const totals = p.members.reduce((a, m) => {
      a[m.family] = (a[m.family] || 0) + 1;
      return a;
    }, {});
    const info = document.createElement("div");
    info.className = "cardfoot";
    info.innerHTML =
      Object.entries(totals)
        .map(([k, n]) => esc(k) + " " + n)
        .join("　") +
      "　·　跨组冲突 " +
      p.conflicts.length +
      "　·　同组关联 " +
      p.group_links.length;
    result.prepend(info);
    for (const [i, row] of [...result.querySelectorAll("tbody tr")].entries()) {
      const b = document.createElement("button");
      b.textContent = "查看题面";
      row.lastElementChild.append(" ", b);
      b.onclick = async () => {
        const m = p.members[i],
          data = await api("dataset-builds/" + p.plan_id + "/" + m.case + "/task");
        dialog(
          m.case + " · 公开题面",
          '<pre class="detail">' +
            esc(data.text) +
            "</pre>" +
            data.inputs.attachments
              .map(
                (a) =>
                  '<p><a target="_blank" href="/v1/drawings/' +
                  encodeURIComponent(m.revision) +
                  "/assets/" +
                  encodeURIComponent(a.path) +
                  '">' +
                  esc(a.path) +
                  "</a> · " +
                  a.bytes +
                  " B</p>",
              )
              .join(""),
          "关闭",
          async () => {},
        );
      };
    }
    if ($("#freeze"))
      $("#freeze").onclick = () =>
        dialog(
          "冻结数据集",
          field("", "版本名", input("version", "v" + (releases.length + 1), "text", "required")),
          "冻结版本",
          async (f) => {
            await api(`datasets/${encodeURIComponent(v.dataset)}/releases`, {
              version: f.version,
              plan_id: p.plan_id,
              plan_digest: p.plan_digest,
            });
            await route();
            toast("数据集已冻结");
          },
        );
  };
}

export async function evaluationPage(key, t) {
  const [list, releases] = await Promise.all([api("evaluations"), api("releases")]);
  if (!current(t)) return;
  const running = list.filter(
    (r) =>
      r.plugin_job_id && !["completed", "failed", "blocked", "cancelled", "canceled"].includes(r.state),
  );
  const busy = running.length ? "已派发 " + running.length + " 个任务" : "平台当前无已派发任务";
  const selected = key || list[0]?.id;
  const run = selected ? await api("evaluations/" + encodeURIComponent(selected)) : null;
  if (!current(t)) return;
  $("#app").innerHTML =
    hero(
      "评测记录",
      "<span>Fusion 存档、重开导出与独立评分</span><span>" + busy + "</span>",
      button("launch", "发起评测", "primary"),
    ) +
    `<div class="body support"><article class="card"><div class="panel-head"><h2>运行记录</h2></div>${list.map((r) => `<a class="record ${r.id === selected ? "active" : ""}" href="#runs/${esc(r.id)}"><div class="spread"><b>${esc(r.title)}</b>${statusBadge(r.state)}</div><small>${esc(r.revision || r.release)}　${date(r.created)}</small></a>`).join("")}</article>
    <article class="card pad" id="run-info">${
      !run
        ? "尚无评测记录"
        : `<div class="spread"><h2>${esc(run.title)}</h2>${run.score != null ? `<strong class="num">${fmt(run.score)} / 100</strong>` : statusBadge(run.state)}</div>
    <p><code>${esc(run.plugin_job_id || run.id)}</code></p>${run.detail ? `<p class="warn">${esc(run.detail)}</p>` : ""}<p>${esc(run.protocol || "")}　${esc(run.mode || "")}</p>
    ${run.coverage != null ? `<p>主分测量覆盖　<b>${fmt(run.coverage * 100)}%</b>　${esc(run.metrics.join(" / "))}</p>` : ""}
    ${(run.files || []).map((f) => `<a class="btn" href="/v1/evaluations/${esc(run.id)}/files/${esc(f)}">${esc(f)} ↓</a>`).join(" ")}
    ${Object.entries({
      实际输入: run.actual_inputs,
      冻结输入: run.inputs,
      存档回执: run.receipt,
      预检: run.preflight,
      运行状态: run.job_status,
      逐题附件与导出: run.case_evidence,
      评分: run.result,
    })
      .filter(([, v]) => v)
      .map(([k, v]) => `<details class="record"><summary>${k}</summary>${detail(v)}</details>`)
      .join("")}
    ${run.plugin_job_id ? button("refresh-run", "刷新状态") + button("cancel-run", "取消运行") : ""}`
    }</article></div>`;
  $("#launch").onclick = () => {
    if (!releases.length) {
      toast("先在数据集页冻结题包");
      return;
    }
    dialog(
      "发起 Fusion 评测",
      `<div class="form-grid">${field(
        "",
        "快照",
        select(
          "release",
          releases.map((s) => [s.id, s.name + " / " + s.version]),
        ),
        true,
      )}${field("", "划分", select("split", splits))}${field(
        "",
        "坐标模式",
        select("mode", [
          ["geometry", "geometry"],
          ["strict", "strict"],
        ]),
      )}${field(
        "",
        "执行环境",
        select("formal", [
          ["yes", "隔离环境正式盲测"],
          ["no", "同账号试运行"],
        ]),
        true,
      )}</div>`,
      "启动预检",
      async (v) => {
        const r = await api("evaluations", { ...v, formal: v.formal === "yes" });
        location.hash = "runs/" + r.id;
      },
    );
  };
  if ($("#refresh-run")) $("#refresh-run").onclick = route;
  if ($("#cancel-run"))
    $("#cancel-run").onclick = async () => {
      await api("evaluations/" + run.id + "/cancel", {});
      await route();
    };
}
