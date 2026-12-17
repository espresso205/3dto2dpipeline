import { $, api, badge, button, current, date, feedback, dialog, esc, field, fmt, hero, options,
  route, select, states, statusBadge, table } from "./app.js";
import { bindActions, recordActions, recycleBin } from "./record-management.js";

const kinds = {
  drawing_trial: "图纸复原与 Fusion 重开",
  step_submission: "候选 STEP 评分", formal: "Fusion 正式盲测", same_account: "Fusion 同账号试运行",
  connection_probe: "本机连接检测", model_probe: "模型与 Fusion 只读诊断",
  historical_probe: "历史连接探针", historical_score: "历史评分",
};
const stages = {
  configuration: "读取协调器配置", desktop_lease: "获取桌面租约", mcp_handshake: "MCP 握手",
  model_smoke: "模型只读连通性检查",
  cad_connection: "连接 CAD", probe: "等待连接探针回执", cleanup: "结束连接检测", preflight: "检查执行环境", dispatching: "派发任务",
  modeling: "读图建模", trusted_reopen_running: "重开候选文件", trusted_exported: "可信 STEP 已导出",
  trusted_export_failed: "可信导出失败", evaluation_complete: "评分已完成", no_result: "尚无结果",
};
const metricNames = { shape: "形状", dimension: "尺寸", mass: "质量分布" };
const activeStates = new Set(["starting", "running", "queued", "preparing", "modeling", "scoring", "dispatching", "preflight", "cancelling", "cancel_requested"]);

function kind(run) {
  if (run.kind) return run.kind;
  if (run.protocol === "step-reconstruction/1") return "step_submission";
  if (typeof run.formal === "boolean") return run.formal ? "formal" : "same_account";
  return "";
}
function stage(value) {
  return stages[value] || states[value] || "待确认";
}
function fields(rows) {
  return '<dl class="run-facts">' + rows.filter(([, value]) => value != null && value !== "")
    .map(([label, value]) => '<div><dt>' + esc(label) + '</dt><dd>' + esc(value) + '</dd></div>').join("") + '</dl>';
}
function pct(value) {
  return value == null ? "未测量" : fmt(100 * value) + "%";
}
function reason(run) {
  const message = run.detail || "";
  if (run.stage === "desktop_lease") return "桌面租约已由其他请求持有，本次检测停在握手之前。";
  if (message.includes("strict_gt_isolation=false")) return "预检报告当前执行账户与真值文件共享权限，未达到正式盲测的隔离要求。";
  if (message.includes("strict native tool exclusion")) return "协调器要求禁用原生工具。当前 Codex 适配器保留原生工具，正式评测停在预检。";
  if (message.includes("MCP initialize")) return "Fusion 桥接未确认 MCP initialize 请求，连接结果待现场核对。";
  return message;
}
function nextStep(run) {
  if (run.refresh_error) return "恢复管理接口后刷新此记录，核对最新回执。";
  if ((run.detail || "").includes("strict native tool exclusion"))
    return "可用 Codex 做同账号试运行，或选择支持禁用原生工具的适配器并配置独立评测账户。";
  if (run.stage === "desktop_lease" || (run.detail || "").includes("MCP initialize") ||
      run.state === "unknown" || run.state === "reconciliation_required")
    return "请桌面维护者核对原请求、租约归属和 Fusion 桥接状态。待原请求有结论后，再检查本机连接。";
  if ((run.detail || "").includes("strict_gt_isolation=false"))
    return "正式盲测需配置独立运行账户或虚拟机。如需在当前桌面诊断，可选择同账号试运行。";
  if (["blocked", "failed"].includes(run.state))
    return kind(run) === "step_submission" ? "核对题号和候选 STEP 的有效性，再提交修正后的文件。"
      : "按失败原因核对协调器配置和执行环境，再检查本机连接。";
  if (["connection_probe", "model_probe", "historical_probe"].includes(kind(run)))
    return "开始建模前，请选择支持的冻结快照和执行方式。";
  if (["completed", "evaluation_complete"].includes(run.state)) return "可下载候选文件和评分证据复核结果。";
  return kind(run) === "step_submission" ? "本地评分完成后，页面会显示几何、数量和位姿得分。"
    : "刷新状态以查看插件返回的逐题进度。";
}

function scoring(run) {
  const result = run.result || {}, type = kind(run);
  if (type === "step_submission")
    return "<section><h3>候选与标准 STEP</h3>" + fields([
      ["候选文件", run.candidate_name || "candidate.step"],
    ]) + "<h3>本地几何评分</h3>" + (run.score != null ? fields([
      ["总分", fmt(run.score) + " / 100"], ["几何交并比", pct(result.geometry_iou)],
      ["实体数量得分", pct(result.quantity)], ["装配位姿交并比", pct(result.placement_iou)],
      ["候选实体数", result.candidate_count], ["标准实体数", result.reference_count],
    ]) : "<p>尚无几何评分回执</p>") + "</section>";
  if (type === "historical_score")
    return "<section><h3>存档候选与评分</h3>" + fields([
      ["总分", fmt(run.score) + " / 100"], ["主分测量覆盖", pct(run.coverage)],
      ...(run.metrics || []).map((metric) => [metricNames[metric] || metric, pct(run.module_scores?.[metric])]),
    ]) + "</section>";
  if (["connection_probe", "model_probe", "historical_probe"].includes(type)) return "";
  const cases = run.case_evidence || result.cases || [], files = run.files || [];
  const count = run.cases?.length ?? cases.length;
  const complete = cases.filter((r) => r.state === "evaluation_complete" || r.state === "completed").length;
  return "<section><h3>建模、导出与评分</h3>" + fields([
    ["完成题数", complete + " / " + count], ["已存档候选 F3D", files.filter((f) => f.endsWith(".f3d")).length],
    ["可信重开 STEP", files.filter((f) => f.endsWith("reopened.step")).length],
    ["取得评分", cases.filter((r) => r.final_score != null).length + " / " + count],
    ["批次平均分", run.score == null ? "尚无评分回执" : fmt(run.score) + " / 100"],
  ]) + (cases.length ? '<details class="run-case"><summary>查看各题阶段和分数</summary>' +
    table(["题目", "阶段", "得分（百分制）"], cases.map((r) => '<tr><td>' + esc(r.case || r.case_id) + '</td><td>' +
      esc(stage(r.failure_stage || r.state)) + '</td><td>' +
      (r.final_score == null ? "待评分" : fmt(r.final_score * 100)) + '</td></tr>').join("")) + "</details>" : "") + "</section>";
}

function runDetail(run) {
  const type = kind(run), probe = ["connection_probe", "model_probe", "historical_probe"].includes(type);
  const header = '<div class="spread"><h2>' + esc(run.title || kinds[type]) + '</h2><div class="actions">' + statusBadge(run.state) +
    (!activeStates.has(run.state) ? recordActions(run.id, [run.case_name || run.title || kinds[type], date(run.created)].filter(Boolean).join("　")) : "") + "</div></div>";
  const fileLabels = { "candidate.step": "复原 STEP", "candidate.f3d": "Fusion 源文件",
    "reopened.step": "重开导出的 STEP", "report.md": "评分报告" };
  const files = (run.files || []).filter(f => !/\.(json|log)$/i.test(f)).map((f) => '<a class="btn" href="/v1/evaluations/' +
    encodeURIComponent(run.id) + '/files/' + encodeURIComponent(f) + '" download>' + esc(fileLabels[f] || f) + '</a>').join("");
  if (type === "drawing_trial") {
    const m = run.sampled_geometry;
    const measurement = (number) => number === 0 ? "0" : Number(number).toPrecision(4);
    return header + '<p><a href="#review/' + encodeURIComponent(run.revision) + '">' + esc(run.case_name) +
      '　查看复原所用图纸</a></p>' + fields([
      ["读图输入", run.pages + " 页 PNG、" + (run.drawing_files - run.pages) + " 份 DXF"],
      ["最大外表面偏差", measurement(m.maximum_exterior_deviation_mm) + " mm"],
      ["体积偏差", measurement(m.relative_volume_delta_percent) + "%"],
      ["得分", "本次未计分"],
    ]) + '<div class="drawing-links">' + files + '</div>';
  }
  const issues = reason(run), cases = run.cases?.join("、") || run.case || (run.revision && "Q01");
  const statusFields = fields([
    ["题目", cases ? cases + (run.case_name ? "　" + run.case_name : "") : null],
    ["题包", run.release], ["时间", date(run.created)],
    ["当前阶段", activeStates.has(run.state) ? stage(run.stage || run.state) : null],
    ["检测进度", probe ? stage(run.last_completed_stage) : null],
    ["使用模型", run.reported_model || run.requested_model],
  ]);
  return header + statusFields +
    feedback(issues, "运行遇到问题，请检查输入和连接") +
    (run.refresh_error ? '<p class="run-issue">刷新失败，正在显示上次结果。</p>' : '') +
    (["failed", "blocked", "unknown", "reconciliation_required"].includes(run.state) ? '<p class="review-note">' + esc(nextStep(run)) + '</p>' : '') +
    scoring(run) + (files ? '<div class="drawing-links">' + files + '</div>' : '') +
    (run.plugin_job_id ? '<div class="actions">' + button("refresh-run", "刷新运行状态") +
      (activeStates.has(run.state) ? button("cancel-run", "取消运行") : "") + '</div>' : '') +
    '<output id="run-feedback" role="status"></output>';
}

function submitStep(packs, t) {
  const cases = packs.flatMap((s) => s.members.map((m) =>
    [s.id + "/" + m.case, s.name + " / " + s.version + "　" + m.case + "　" + m.name]));
  dialog("提交候选 STEP 评分", '<div class="form-grid">' + field("", "冻结题目", select("member", cases), true) +
    field("", "候选 STEP 文件", '<input type="file" required name="candidate" accept=".step,.stp">', true) + '</div>',
    "开始评分", async (v, f) => {
      const [release, caseId] = v.member.split("/"), body = new FormData();
      body.set("release", release);
      body.set("case", caseId);
      body.set("candidate", f.elements.candidate.files[0]);
      const res = await fetch("/v1/step-submissions", { method: "POST", body });
      const result = await res.json();
      if (!res.ok) throw Error(result.detail);
      if (current(t)) location.hash = "runs/" + result.id;
    });
}
function runtimeControls(config, id, modelLabel) {
  const choices = config.harnesses.filter((h) => h.available);
  if (!choices.length) return '<p class="run-issue">本机尚未找到候选 CLI。</p>';
  return '<div class="form-grid" id="' + id + '">' +
    field("", "运行端", select("provider", choices.map((h) => [h.id, h.name]), config.preferred_provider)) +
    field("", modelLabel, '<input name="model" required maxlength="160" list="' + id + '-models" autocomplete="off">' +
      '<datalist id="' + id + '-models"></datalist>') + '</div>';
}

function bindRuntime(config, id, modelSetting) {
  const controls = $("#" + id);
  if (!controls) return null;
  const cli = controls.querySelector("[name=provider]"), model = controls.querySelector("[name=model]");
  const change = () => {
    const choice = config.harnesses.find((h) => h.id === cli.value);
    controls.querySelector("datalist").innerHTML = options(choice.models.map((m) => [m, m]));
    model.value = choice[modelSetting] || choice.default_model || "";
    model.placeholder = cli.value === "opencode" ? "provider/model" : "输入模型标识";
  };
  cli.onchange = change;
  change();
  return () => {
    model.value = model.value.trim();
    if (!model.reportValidity()) return null;
    return { provider: cli.value, model: model.value };
  };
}

function launchModeling(releases, config, t) {
  dialog("用 Fusion 建模评测", runtimeControls(config, "modeling-runtime", "复原模型") + '<div class="form-grid">' +
    field("", "冻结题包",
      select("release", releases.map((s) => [s.id, s.name + " / " + s.version + "　" + s.members.length + " 题"])), true) +
    field("", "题目范围", select("split", [["all", "全部"], ["train", "训练"], ["validation", "验证"], ["test", "测试"]])) +
    field("", "坐标模式", select("mode", [["geometry", "几何对齐"], ["strict", "严格坐标"]])) +
    field("", "执行方式", '<select required name="formal"><option value="">选择执行方式</option>' +
      options([["yes", "独立环境正式盲测"], ["no", "同账号试运行"]]) + '</select>', true) +
    '</div>', "开始建模评测", async (v) => {
      const r = await api("evaluations", { ...v, model: v.model.trim(), formal: v.formal === "yes" });
      if (current(t)) location.hash = "runs/" + r.id;
    });
  bindRuntime(config, "modeling-runtime", "reconstruction_model");
}

export async function evaluationPage(key, t) {
  const [list, releases, config] = await Promise.all([api("evaluations"), api("releases"), api("fusion/configuration")]);
  if (!current(t)) return;
  const selected = list.some(r => r.id === key) ? key : list[0]?.id;
  const run = selected ? await api("evaluations/" + encodeURIComponent(selected)) : null;
  if (!current(t)) return;
  const packs = releases.filter((s) => s.schema === "step-benchmark/1" && s.members?.length);
  const snapshots = releases.filter((s) => s.protocol?.startsWith("fusion-step-adapted-") && s.members?.length);
  const probe = list.find((r) => ["connection_probe", "model_probe"].includes(kind(r)));
  const entry = (r) => r.id === selected && run ? run : r;
  const listRows = list.map(entry);
  const support = "提交候选模型，或用 Fusion 从图纸重建模型";
  $("#app").innerHTML = hero("评测记录", '<span>' + support + '</span>',
    button("submit-step", "提交 STEP 评分", "primary") + button("launch", "用 Fusion 建模评测")) +
    '<div class="body evaluations"><details class="card pad"><summary>检查 Fusion 连接</summary><div class="spread">' +
    button("check-connection", "检查协调器连接") + '</div><p>' + (probe ? '<a href="#runs/' + encodeURIComponent(probe.id) +
      '">最近检测　' + date(probe.finished || probe.created) + '</a>　' + statusBadge(probe.state) +
      '　最后完成　' + esc(stage(probe.last_completed_stage)) : '当前工作区尚无本机连接检测。') + '</p>' +
    (config.configured ? runtimeControls(config, "fusion-runtime", "连接模型") + button("check-model", "用所选模型读取 Fusion") :
      "<p>尚未配置 Fusion 连接。</p>") +
    '<output id="connection-feedback" role="status"></output></details>' +
    (!packs.length || !snapshots.length ? '<p class="review-note">' + (!packs.length ? '先在<a href="#datasets">评测题包</a>冻结一份配对题包。' : '') +
      (!snapshots.length ? '暂时没有适合 Fusion 评测的题包。' : '') + '</p>' : '') +
    '<div class="support run-layout"><article class="card run-index"><div class="panel-head"><h2>运行记录</h2>' +
    badge(list.length + " 条") + '</div>' + (list.length ? '<label class="run-select">查看记录<select id="choose-run">' +
      options(listRows.map((r) => [r.id, (kinds[kind(r)] || r.title) + "　" + (r.case_name || "") + "　" + date(r.created)]), selected) +
      '</select></label>' : '') + '<div class="run-links">' + listRows.map((r) => '<a class="record' + (r.id === selected ? ' active' : '') +
      '" href="#runs/' + encodeURIComponent(r.id) + '"><div class="spread"><b>' + esc(kinds[kind(r)] || r.title) +
      '</b>' + statusBadge(r.state) + '</div><small>' + esc(r.case_name || r.release || "") +
      '　' + date(r.created) + '</small></a>').join("") + '</div><div id="run-trash"></div></article>' +
    '<article class="card pad" id="run-info">' + (run ? runDetail(run) :
      '尚无评测记录。可检查本机 Fusion 连接，或从冻结题包提交一份候选 STEP。') + '</article></div></div>';
  const refreshRecords = () => {
    if (key) history.replaceState(null, "", "#runs");
    return evaluationPage("", t);
  };
  recycleBin($("#run-trash"), "evaluations", refreshRecords);
  bindActions($("#run-info"), "evaluations", refreshRecords);
  $("#submit-step").disabled = !packs.length;
  $("#submit-step").onclick = () => submitStep(packs, t);
  const readRuntime = bindRuntime(config, "fusion-runtime", "default_model");
  $("#launch").disabled = !snapshots.length || !readRuntime;
  $("#launch").onclick = () => launchModeling(snapshots, config, t);
  if ($("#check-model")) {
    $("#check-model").disabled = !readRuntime;
    $("#check-model").onclick = async (event) => {
      const runtime = readRuntime(), control = event.currentTarget;
      if (!runtime) return;
      control.disabled = true;
      $("#connection-feedback").textContent = "正在启动 " + runtime.provider + " / " + runtime.model + " 并查询 Fusion 当前命令…";
      try {
        const result = await api("fusion/model-probes", runtime);
        if (current(t)) location.hash = "runs/" + result.id;
      } catch (error) {
        if (current(t)) $("#connection-feedback").textContent = error.message;
      } finally { control.disabled = false; }
    };
  }
  if ($("#choose-run")) $("#choose-run").onchange = (e) => { location.hash = "runs/" + e.target.value; };
  $("#check-connection").onclick = async (e) => {
    const control = e.currentTarget;
    control.disabled = true;
    $("#connection-feedback").textContent = "正在检查桌面租约和 Fusion 桥接连接…";
    try {
      const check = await api("fusion/connection-probes", {});
      if (current(t)) location.hash = "runs/" + check.id;
    } catch (error) {
      if (current(t)) $("#connection-feedback").textContent = error.message;
    } finally { control.disabled = false; }
  };
  if ($("#refresh-run")) $("#refresh-run").onclick = route;
  if ($("#cancel-run")) $("#cancel-run").onclick = async (event) => {
    const control = event.currentTarget;
    control.disabled = true;
    try {
      await api("evaluations/" + encodeURIComponent(run.id) + "/cancel", {});
      if (current(t)) await route();
    } catch (error) {
      if (current(t)) $("#run-feedback").textContent = error.message;
    } finally { control.disabled = false; }
  };
  if (run && kind(run) === "step_submission" && ["queued", "running"].includes(run.state))
    setTimeout(() => { if (current(t)) route(); }, 1800);
}
