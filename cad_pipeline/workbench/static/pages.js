import {
  $,
  api,
  badge,
  button,
  current,
  date,
  detail,
  esc,
  field,
  feedback,
  fmt,
  hero,
  input,
  select,
  states,
  statusBadge,
  toast,
} from "./app.js";
import { samplingPanel } from "./review-actions.js";
import { removeRecord, recycleBin } from "./record-management.js";

export { libraryPage, datasetPage } from "./catalogue.js";

function jobCard(job) {
  const { fetch = {}, convert = {}, review = {} } = job.progress || {};
  const count = counts => Object.values(counts).reduce((sum, n) => sum + n, 0);
  const outcomes = counts => Object.entries(counts).map(([state, n]) => esc(states[state] || state) + " " + n).join("　");
  const activeStage = {fetch: "正在抓取与查重", convert: "正在转换", review: "正在逐页审图"}[job.active_stage];
  const busy = ["queued", "running"].includes(job.state);
  const sourceNames = {browser: "网页采集", github: "仓库采集", upload: "本机导入", examples: "本地样例", CLI: "命令行批次"};
  let title = job.request.filename || job.request.repo || sourceNames[job.source] || "采集批次";
  if (job.request.url) {
    try { title = new URL(job.request.url).hostname; } catch { title = "网页采集"; }
  }
  const outputs = (job.outputs || []).map(row => {
    const model = `<a href="#parts${row.state === "approved" ? "" : "/processing"}" data-imported="${esc(row.sha)}">查看零件</a>`;
    const revision = row.revision ? `<a href="#review/${encodeURIComponent(row.revision)}">${row.state === "returned" ? "查看退回原因与修图" : "打开审图"}</a>` : "";
    const origin = row.source_page || row.download_url ? `<details><summary>查看文件来源</summary>
      ${[["来源页面",row.source_page],["下载地址",row.download_url],["压缩包内文件",row.archive_member],["文件摘要",row.source_sha256 || row.sha]]
        .filter(([, value]) => value).map(([label, value]) => `<p>${label}　${esc(value)}</p>`).join("")}</details>` : "";
    return `<div class="job-output"><strong>${esc(row.name)}</strong> ${statusBadge(row.state)}
      <div class="drawing-links">${model}${revision}</div>${feedback(row.reason, "本件仍有待处理项")}${origin}</div>`;
  }).join("");
  return `<section class="record batch-result" data-job="${esc(job.id)}"><div class="spread">
    <b>${esc(title)}</b>${activeStage && job.state === "running" ? badge(activeStage, "wait") : statusBadge(job.state)}</div>
    <small>${date(job.created)}</small><dl class="job-progress">
    <div><dt>抓取</dt><dd>${count(fetch)} 项</dd></div><div><dt>查重</dt><dd>复用 ${fetch.reused || 0}　几何重复 ${fetch.duplicate || 0}</dd></div>
    <div><dt>转换</dt><dd>${outcomes(convert) || "0 件"}</dd></div><div><dt>审图</dt><dd>${outcomes(review) || "0 件"}</dd></div></dl>
    ${feedback(job.detail, "本次采集未完成")}
    ${outputs}<div class="management-row"><details><summary>批次报告</summary>${detail({编号:job.id, 来源:job.request.url || job.request.filename || job.request.repo, 结果:job.result, 最近日志:job.last_event?.[0]})}</details>
    ${busy ? "" : `<button type="button" class="link danger" data-remove-job="${esc(job.id)}">删除</button>`}</div></section>`;
}

export async function sourcePage(key, t) {
  $("#app").innerHTML =
    hero("采集与转换", "<span>导入 STEP 或 STP，查看本批次的出图和审图结果</span>") +
    `<div class="body support"><form id="sync" class="card pad"><h2>新建批次</h2><div class="form-grid">
    ${field(
      "",
      "来源",
      select("source", [
        ["browser", "网页地址"],
        ["upload", "本机 STEP 文件"],
        ["github", "GitHub 仓库"],
        ["examples", "本地配对样例"],
      ]),
      true,
    )}
    ${field("", "选择 STEP 或 STP", '<input type="file" name="file" accept=".step,.stp">', true)}
    ${field("", "仓库", input("repo", "FreeCAD/FreeCAD-library"), true)}${field("", "目录", input("prefix", "/"), true)}
    ${field("", "提交、分支或标签", input("ref", "HEAD"), true)}
    ${field("", "数据集网址", input("url", "", "url", 'placeholder="https://…"'), true)}
    ${field("", "抓取数", input("fetch_count", 10, "number", 'min="0" required'))}${field("", "转换数", input("convert_count", 5, "number", 'min="0" required'))}</div>
    <details id="collection-options"><summary>更多采集选项</summary><div class="form-grid">
    ${field("", "类目关键词", input("keywords", "", "text", 'placeholder="弹簧, 法兰, 齿轮"'), true)}
    ${field("", "站内搜索", input("search", ""), true)}
    ${field(
      "",
      "页面发现",
      select("agent", [
        ["on", "智能体选择链接与翻页"],
        ["off", "识别 STEP 和翻页链接"],
      ]),
      true,
    )}
    ${field("", "并行进程", input("workers", 2, "number", 'min="1" required'))}</div>
    <p><label class="check"><input type="checkbox" name="fill">按成功数补足额度</label></p><p><label class="check"><input type="checkbox" name="retry_failed">重试失败或退回件</label></p></details>
    <details><summary>来源署名与许可</summary><div class="form-grid">${field("", "作者", input("source_author"))}${field("", "分发许可", input("source_license"))}${field("", "许可依据链接", input("license_url", "", "url"), true)}</div></details>
    <p>${field(
      "",
      "运行方式",
      select("cadence", [
        ["now", "立即运行"],
        ["daily", "每日定时"],
        ["interval", "按分钟间隔"],
      ]),
    )}</p>
    <p>${field("", "每天（北京时间）", input("daily_at", "09:00", "time"))}${field("", "间隔分钟", input("every_minutes", 60, "number", 'min="1" max="1439"'))}</p>
    <button class="primary" type="submit">启动批次</button><output id="sync-result"></output></form>
    <article class="card"><div class="panel-head"><h2>批次进度与结果</h2>${button("reload-jobs", "刷新")}</div><div id="jobs"></div><div id="job-trash"></div></article></div>
    <div class="body"><details class="card pad"><summary>管理定时采集任务</summary><div id="tasks"></div></details></div>`;
  const form = $("#sync");
  form.elements.source.onchange = () => {
    const source = form.elements.source.value;
    $("#collection-options").hidden = source === "upload";
    for (const [names, show] of [
      [["repo", "prefix", "ref"], source === "github"],
      [["url", "search", "agent"], source === "browser"],
      [["file"], source === "upload"],
      [["keywords", "fetch_count", "convert_count", "workers", "fill", "retry_failed", "cadence"], source !== "upload"],
    ]) {
      for (const name of names) {
        const control = form.elements[name];
        control.disabled = !show;
        control.closest("label").hidden = !show;
      }
    }
    form.elements.url.required = source === "browser";
    form.elements.file.required = source === "upload";
    form.elements.cadence.onchange();
  };
  form.elements.cadence.onchange = () => {
    const upload = form.elements.source.value === "upload";
    const cadence = upload ? "now" : form.elements.cadence.value;
    form.elements.daily_at.closest("label").hidden = cadence !== "daily";
    form.elements.every_minutes.closest("label").hidden = cadence !== "interval";
    form.querySelector("[type=submit]").textContent = upload ? "导入并转换" : cadence === "now" ? "启动批次" : "登记定时采集";
  };
  form.elements.source.onchange();
  let timer;
  async function refresh() {
    clearTimeout(timer);
    const [list, tasks] = await Promise.all([api("jobs"), api("schedules")]);
    if (!current(t)) return;
    $("#tasks").innerHTML =
      tasks
        .filter((s) => s.active)
        .map(
          (s) => `<div class="record"><b>${esc(s.request.url || s.request.repo || s.request.source)}</b>
      <small>${s.request.every_minutes ? "每 " + s.request.every_minutes + " 分钟" : "每天 " + esc(s.request.daily_at) + "（北京时间）"}　抓取 ${s.request.fetch_count}　转换 ${s.request.convert_count}</small>
      <button data-task="${esc(s.id)}" data-action="run">立即执行</button> <button data-task="${esc(s.id)}" data-action="remove">停用</button></div>`,
        )
        .join("") || '<div class="empty">尚无定时任务。</div>';
    document.querySelectorAll("[data-task]").forEach(
      (b) =>
        (b.onclick = async () => {
          await api("schedules/" + b.dataset.task + "/" + b.dataset.action, {});
          await refresh();
        }),
    );
    $("#jobs").innerHTML = list.length
      ? list.map(jobCard).join("")
      : '<div class="empty">尚无批次记录。</div>';
    for (const control of document.querySelectorAll("[data-remove-job]")) {
      control.onclick = () => removeRecord("jobs", control.dataset.removeJob, "批次记录", refresh);
    }
    document
      .querySelectorAll("[data-imported]")
      .forEach((a) => (a.onclick = () => sessionStorage.setItem("imported-model", a.dataset.imported)));
    if (list.some((j) => ["running", "queued"].includes(j.state)))
      timer = setTimeout(() => {
        if (current(t)) refresh();
      }, 2000);
  }
  form.onsubmit = async (e) => {
    e.preventDefault();
    const b = form.querySelector("[type=submit]");
    b.disabled = true;
    try {
      const v = Object.fromEntries(new FormData(form));
      if (v.source === "upload") {
        const body = new FormData();
        body.set("file", form.elements.file.files[0]);
        body.set("author", v.source_author);
        body.set("license", v.source_license);
        body.set("evidence", v.license_url);
        const response = await fetch("/v1/imports", { method: "POST", body });
        const job = await response.json();
        if (!response.ok) throw Error(job.detail);
        $("#sync-result").textContent = "已加入队列，可在批次记录查看进度";
        await refresh();
        return;
      }
      const request = {
        request_id: crypto.randomUUID(),
        repo: v.repo,
        prefix: v.prefix,
        ref: v.ref,
        fetch_count: +v.fetch_count,
        convert_count: +v.convert_count,
        workers: +v.workers,
        fill: !!v.fill,
        retry_failed: !!v.retry_failed,
        url: v.url,
        search: v.search,
        keywords: v.keywords,
        agent: v.agent !== "off",
        source_license: v.source_license,
        source_author: v.source_author,
        license_url: v.license_url,
      };
      if (v.cadence === "now") await api(`sources/${v.source}/sync`, request);
      else
        await api("schedules", {
          ...request,
          source: v.source,
          daily_at: v.daily_at || "09:00",
          every_minutes: v.cadence === "interval" ? +v.every_minutes : 0,
        });
      await refresh();
      toast(v.cadence === "now" ? "批次已加入队列" : "已登记 Windows 后台任务");
    } catch (error) {
      $("#sync-result").textContent = error.message;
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
      "　当前待审 " +
      weekly.backlog +
      "　出图中位耗时 " +
      duration +
      "　重开导出 " +
      weekly.exports +
      "　主分测全 " +
      weekly.full_measurement +
      " / " +
      weekly.scored +
      "</p></article></div>",
  );
  const [agent, rule] = await Promise.all([api("settings/agent"), api("settings/admission")]);
  if (!current(t)) return;
  $("#sync").parentElement.insertAdjacentHTML(
    "afterend",
    `<div class="body"><details class="card pad"><summary>采集与审图凭据、题包准入设置</summary><form id="agent-settings">
    ${field(
      "",
      "采集和审图凭据",
      select(
        "mode",
        [
          ["local", "本机 Codex 登录"],
          ["custom", "自定义 OpenAI API Key"],
        ],
        agent.mode,
      ),
    )}
    <div id="custom-agent">${field("", "视觉模型", input("model", agent.configured ? agent.model : "gpt-4.1"))}
    ${field("", "API Key", input("api_key", "", "password", 'autocomplete="new-password" placeholder="' + (agent.configured ? "已保存，留空沿用" : "输入密钥") + '"'))}</div>
    <p><button>保存凭据</button></p><output></output></form>
    <form id="admission-settings">${field("", "题包准入难度（1–100）", input("minimum", rule.minimum, "number", 'min="1" max="100" required'))}
    <p><button>保存准入线</button></p><output></output></form></details></div>`,
  );
  const settings = $("#agent-settings");
  settings.elements.mode.onchange = () =>
    ($("#custom-agent").hidden = settings.elements.mode.value === "local");
  settings.elements.mode.onchange();
  for (const [selector, save] of [
    [
      "#agent-settings",
      async (f) => {
        const values = Object.fromEntries(new FormData(f));
        await api("settings/agent", values);
        f.elements.api_key.value = "";
        return "凭据已保存";
      },
    ],
    [
      "#admission-settings",
      async (f) => {
        await api("settings/admission", { minimum: Number(f.elements.minimum.value) });
        return "准入线已更新";
      },
    ],
  ]) {
    const f = $(selector);
    f.onsubmit = async (e) => {
      e.preventDefault();
      const b = f.querySelector("button");
      b.disabled = true;
      try {
        f.querySelector("output").textContent = await save(f);
      } catch (err) {
        f.querySelector("output").textContent = err.message;
      } finally {
        b.disabled = false;
      }
    };
  }
  recycleBin($("#job-trash"), "jobs", refresh);
  $("#reload-jobs").onclick = refresh;
  await Promise.all([refresh(), samplingPanel($("#blind-panel"), () => current(t))]);
}

export { evaluationPage } from "./evaluation.js";
