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

export { libraryPage, datasetPage } from "./catalogue.js";

export async function sourcePage(key, t) {
  $("#app").innerHTML =
    hero("采集与转换", "<span>从固定提交抓取 STEP / STP，分批生成工程图</span>") +
    `<div class="body support"><form id="sync" class="card pad"><h2>新建批次</h2><div class="form-grid">
    ${field(
      "",
      "来源",
      select("source", [
        ["github", "GitHub 仓库"],
        ["browser", "浏览器站点"],
        ["examples", "本地配对样例"],
      ]),
      true,
    )}
    ${field("", "仓库", input("repo", "FreeCAD/FreeCAD-library"), true)}${field("", "目录", input("prefix", "/"), true)}
    ${field("", "提交、分支或标签", input("ref", "HEAD"), true)}
    ${field("", "站点入口", input("url", "", "url", 'placeholder="https://…"'), true)}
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
    ${field("", "抓取数", input("fetch_count", 10, "number", 'min="0" required'))}${field("", "转换数", input("convert_count", 5, "number", 'min="0" required'))}
    ${field("", "并行进程", input("workers", 2, "number", 'min="1" required'))}</div>
    <p><label class="check"><input type="checkbox" name="fill">按成功数补足额度</label></p><p><label class="check"><input type="checkbox" name="retry_failed">重试失败或退回件</label></p>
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
    <button class="primary" type="submit">启动批次</button></form><div><article class="card"><div class="panel-head"><h2>定时采集</h2></div><div id="tasks"></div></article><article class="card"><div class="panel-head"><h2>批次记录</h2>${button("reload-jobs", "刷新")}</div><div id="jobs"></div></article></div></div>`;
  const form = $("#sync");
  form.elements.source.onchange = () => {
    const source = form.elements.source.value;
    for (const n of ["repo", "prefix", "ref", "url", "search", "agent"]) {
      const show = ["repo", "prefix", "ref"].includes(n) ? source === "github" : source === "browser";
      form.elements[n].disabled = !show;
      form.elements[n].closest("label").hidden = !show;
    }
    form.elements.url.required = source === "browser";
  };
  form.elements.source.onchange();
  form.elements.cadence.onchange = () => {
    const cadence = form.elements.cadence.value;
    form.elements.daily_at.closest("label").hidden = cadence !== "daily";
    form.elements.every_minutes.closest("label").hidden = cadence !== "interval";
    form.querySelector("[type=submit]").textContent = cadence === "now" ? "启动批次" : "登记后台定时任务";
  };
  form.elements.cadence.onchange();
  async function refresh() {
    const [list, tasks] = await Promise.all([api("jobs"), api("schedules")]);
    if (!current(t)) return;
    $("#tasks").innerHTML =
      tasks
        .filter((s) => s.active)
        .map(
          (s) => `<div class="record"><b>${esc(s.request.url || s.request.repo || s.request.source)}</b>
      <small>${s.request.every_minutes ? "每 " + s.request.every_minutes + " 分钟" : "每天 " + esc(s.request.daily_at) + "（北京时间）"}　·　抓取 ${s.request.fetch_count}　转换 ${s.request.convert_count}</small>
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
      ? list
          .map(
            (j) =>
              `<div class="record"><div class="spread"><b>${esc(j.request?.filename || j.request?.repo || j.source)}</b>${statusBadge(j.state)}</div><small>${date(j.created)}　·　抓取 ${j.request.fetch_count}　转换 ${j.request.convert_count}</small><small>${esc(j.last_event?.[0] || j.detail || "")}</small>${j.result?.model_sha256 ? `<p><a href="#parts" data-imported="${esc(j.result.model_sha256)}">查看导入模型</a></p>` : ""}${j.result ? `<details><summary>批次报告</summary>${detail(j.result)}</details>` : ""}</div>`,
          )
          .join("")
      : '<div class="empty">尚无批次记录。</div>';
    document
      .querySelectorAll("[data-imported]")
      .forEach((a) => (a.onclick = () => sessionStorage.setItem("imported-model", a.dataset.imported)));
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
  const [agent, rule] = await Promise.all([api("settings/agent"), api("settings/admission")]);
  if (!current(t)) return;
  $("#sync").parentElement.insertAdjacentHTML(
    "afterend",
    `<div class="body support"><article class="card pad"><h2>本机 STEP</h2><form id="local-step">
    ${field("", "选择一个模型", '<input required type="file" name="file" accept=".step,.stp">')}
    <details><summary>来源署名</summary>${field("", "作者", input("author"))}${field("", "分发许可", input("license"))}${field("", "许可依据", input("evidence"))}</details>
    <p><button class="primary">导入并转换</button></p><output></output></form></article>
    <article class="card pad"><h2>处理设置</h2><form id="agent-settings">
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
    <div id="custom-agent">${field("", "视觉模型", input("model", agent.model || "gpt-4.1"))}
    ${field("", "API Key", input("api_key", "", "password", 'autocomplete="new-password" placeholder="' + (agent.configured ? "已保存，留空沿用" : "输入密钥") + '"'))}</div>
    <p><button>保存凭据</button></p><output></output></form>
    <form id="admission-settings">${field("", "题包准入难度（1–100）", input("minimum", rule.minimum, "number", 'min="1" max="100" required'))}
    <p><button>保存准入线</button></p><output></output></form></article></div>`,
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
    [
      "#local-step",
      async (f) => {
        const res = await fetch("/v1/imports", { method: "POST", body: new FormData(f) });
        const row = await res.json();
        if (!res.ok) throw Error(row.detail);
        await refresh();
        return "已加入批次 " + row.id;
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
  $("#reload-jobs").onclick = refresh;
  await Promise.all([refresh(), samplingPanel($("#blind-panel"), () => current(t))]);
}

export async function evaluationPage(key, t) {
  const [list, releases] = await Promise.all([api("evaluations"), api("releases")]);
  if (!current(t)) return;
  const running = list.filter(
    (r) => r.plugin_job_id && !["completed", "failed", "blocked", "cancelled", "canceled"].includes(r.state),
  );
  const busy = running.length ? "已派发 " + running.length + " 个任务" : "平台当前无已派发任务";
  const selected = key || list[0]?.id;
  const run = selected ? await api("evaluations/" + encodeURIComponent(selected)) : null;
  if (!current(t)) return;
  $("#app").innerHTML =
    hero(
      "评测记录",
      "<span>Fusion 存档、重开导出与独立评分</span><span>" + busy + "</span>",
      button("launch", "Fusion 评测") + button("submit-step", "提交 STEP", "primary"),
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
  $("#submit-step").onclick = () => {
    const cases = releases
      .filter((s) => s.schema === "step-benchmark/1")
      .flatMap((s) =>
        s.members.map((m) => [
          s.id + "/" + m.case,
          s.name + " / " + s.version + " · " + m.case + " " + m.name,
        ]),
      );
    if (!cases.length) {
      toast("先从零件库选择图版并生成题包");
      return;
    }
    dialog(
      "提交候选 STEP",
      field("", "冻结题目", select("member", cases), true) +
        field("", "候选文件", '<input type="file" required name="candidate" accept=".step,.stp">', true),
      "开始评分",
      async (v, f) => {
        const [release, caseId] = v.member.split("/"),
          body = new FormData();
        body.set("release", release);
        body.set("case", caseId);
        body.set("candidate", f.elements.candidate.files[0]);
        const res = await fetch("/v1/step-submissions", { method: "POST", body }),
          result = await res.json();
        if (!res.ok) throw Error(result.detail);
        location.hash = "runs/" + result.id;
      },
    );
  };
  if (run?.protocol === "step-reconstruction/1" && ["queued", "running"].includes(run.state))
    setTimeout(() => {
      if (current(t)) route();
    }, 1800);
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
          releases
            .filter((s) => s.schema !== "step-benchmark/1")
            .map((s) => [s.id, s.name + " / " + s.version]),
        ),
        true,
      )}${field(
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
