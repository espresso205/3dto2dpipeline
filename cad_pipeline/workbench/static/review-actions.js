import { $, api, button, dialog, esc, field, input, route, select, statusBadge, toast } from "./app.js";

export const reviewActive = task => ["queued", "running"].includes(task?.state);

export function reviewLabel(task, reviewed) {
  if (task?.state === "running" && task.phase === "repair") return "Agent 修图中";
  if (task?.state === "queued") return "AI 审图排队中";
  if (task?.state === "running") return "AI 审图中";
  if (task?.state === "failed") return "重试 AI 审图";
  return reviewed ? "重新 AI 审图" : "开始 AI 审图";
}

export async function startReview(control, key) {
  control.disabled = true;
  try {
    return await api("drawings/" + encodeURIComponent(key) + "/auto-review", {});
  } catch (error) {
    toast(error.message);
    control.disabled = false;
    return null;
  }
}

export function repairPanel(target, revision, active) {
  const tasks = revision.repair_tasks || [];
  if (revision.status !== "returned" && !tasks.length) return;
  const issues = [...new Set([revision.decisions.find(d => d.binding === revision.binding && d.action === "returned")?.note,
    revision.ai_review?.reason, ...(revision.ai_review?.issues || []),
    ...(revision.ai_review?.pages || []).flatMap(p => (p.issues || []).map(i => p.number + " 第 " + p.page + " 页　" + i)),
    ...revision.issues, ...revision.rows.flatMap(r => r.issues.map(i => r.label + "　" + i))].filter(Boolean))];
  const busy = task => ["queued", "repairing", "verifying"].includes(task.state);
  const readable = v => esc(String(v).replace(/\s+[·•]\s+/g, "，"));
  const list = rows => rows.map(v => `<p>${readable(v)}</p>`).join("");
  const fileLink = (job, name) => "/v1/repair-tasks/" + encodeURIComponent(job.id) + "/files/" +
    name.split("/").map(encodeURIComponent).join("/");
  let connection = "";
  function draw() {
    const task = tasks[0];
    const opened = target.querySelector("details.review-note")?.open || false;
    const activeRepair = task && busy(task);
    target.innerHTML = `${task ? '<div class="repair-state" role="status"><strong>' + esc(task.stage) + '</strong>' +
      (activeRepair ? '<progress aria-label="正在修图"></progress>' : task.upstream_revision || task.revision ? '<a href="#review/' + encodeURIComponent(task.upstream_revision || task.revision) + '">查看修订图版</a>' : '') + '</div>' : ""}
      <details class="review-note" ${opened ? "open" : ""}><summary>查看退回原因与自动修图记录</summary>${list(issues)}
      ${revision.status === "returned" && !task?.revision && (!task?.upstream_revision || task.state === "failed") ? button("repair-now", busy(task || {}) ? "刷新修图进度" : task?.state === "failed" ? "重试上游出图" : "上游重新出图", "primary") : ""}
      ${connection ? `<p role="status">${esc(connection)}</p>` : ""}
      ${tasks.map(job => `<div class="record">${statusBadge(job.state)}　${esc(job.stage)}
        ${job.agent ? `<details><summary>Agent 修图回执</summary><p>${esc(job.agent.transport)}　${esc(job.agent.engine)}</p>${list(job.agent.response?.issues || [])}
          ${job.agent.error ? `<p>${readable(job.agent.error)}</p>` : ""}</details>` : ""}
        ${job.geometry ? `<p>尺寸回读 ${esc(job.geometry.covered)} / ${esc(job.geometry.total)} 项　候选图纸 ${esc(job.geometry.pages)} 页</p>` : ""}
        ${job.visual ? `<p>逐页视觉复核　${esc(({approved:"通过",returned:"退回",pending:"等待有效回执",skipped:"几何核验未通过"})[job.visual.state] || job.visual.state)}</p>` : ""}
        ${job.failure_reason ? `<p class="reasons">${readable(job.failure_reason)}</p>` : ""}
        ${job.unresolved?.length ? `<details><summary>未解决项</summary>${list(job.unresolved)}</details>` : ""}
        ${job.revision ? `<a href="#review/${encodeURIComponent(job.revision)}">打开已复核子图版</a>` : ""}
        ${job.attempt_files ? `<details><summary>尝试文件</summary>${Object.keys(job.attempt_files).map(n => `<p><a href="${fileLink(job,n)}" target="_blank" rel="noopener">${esc(n)}</a></p>`).join("")}</details>` : ""}</div>`).join("")}</details>`;
    const start = target.querySelector("#repair-now");
    if (start) start.onclick = async () => {
      start.disabled = true;
      try {
        const job = busy(task || {}) ? await api("repair-tasks/" + encodeURIComponent(task.id)) :
          await api("drawings/" + encodeURIComponent(revision.id) + "/repair-tasks", task?.state === "failed" ? {retry_of: task.id} : {});
        if (!active()) return;
        if (tasks[0]?.id !== job.id) tasks.unshift(job);
        else tasks[0] = job;
        connection = "";
        draw();
        poll(job);
      } catch (e) { toast(e.message); start.disabled = false; }
    };
  }
  let timer;
  function poll(task) {
    clearTimeout(timer);
    if (!busy(task)) return;
    timer = setTimeout(async () => {
      if (!active()) return;
      try {
        const job = await api("repair-tasks/" + encodeURIComponent(task.id));
        if (!active() || tasks[0]?.id !== job.id) return;
        tasks[0] = job;
        connection = "";
      } catch (e) {
        if (!active() || tasks[0]?.id !== task.id) return;
        connection = "进度读取失败，正在重连　" + e.message;
      }
      draw();
      poll(tasks[0]);
    }, 1400);
  }
  draw();
  if (tasks.length) poll(tasks[0]);
}

export function editCredit(r) {
  const c = r.credit || {};
  dialog(
    "来源与分发许可",
    '<div class="form-grid">' +
      field("", "作者", input("author", c.author, "text", "required"), true) +
      field("", "许可", input("license", c.license, "text", "required")) +
      field(
        "",
        "分发用途",
        select(
          "distributable",
          [
            ["yes", "允许分发"],
            ["no", "停止分发"],
          ],
          c.distributable === false ? "no" : "yes",
        ),
      ) +
      field("", "逐件依据", input("evidence", c.evidence, "text", "required"), true) +
      field("", "派生改动", input("changes", c.changes), true) +
      "</div>",
    "保存许可",
    async (v) => {
      await api("models/" + r.sha + "/credit", { ...v, distributable: v.distributable === "yes" });
      await route();
    },
  );
}

export async function samplingPanel(target, active) {
  const records = await api("blind-reviews");
  if (!active()) return;
  target.innerHTML =
    '<div class="panel-head"><h2>工程图盲审</h2>' +
    button("new-sample", "抽取图页") +
    "</div>" +
    (records
      .map(
        (r) =>
          '<div class="record"><div class="spread"><b>' +
          r.reviewed +
          " / " +
          r.sheets.length +
          ' 张已审</b><a href="/v1/blind-reviews/' +
          esc(r.id) +
          '/sheets.zip">下载匿名图包 ↓</a></div>' +
          '<button data-import="' +
          esc(r.id) +
          '">导入审图记录</button></div>',
      )
      .join("") || '<div class="empty">从库存抽取图页，交给审图人填写随包表单。</div>');
  $("#new-sample").onclick = () =>
    dialog(
      "抽取盲审图页",
      '<div class="form-grid">' +
        field("", "图页数", input("count", 20, "number", 'min="1" max="100" required')) +
        field("", "随机种子", input("seed", 42, "number", "required")) +
        "</div>",
      "生成盲审包",
      async (v) => {
        await api("blind-reviews", { count: +v.count, seed: +v.seed });
        await samplingPanel(target, active);
      },
    );
  for (const b of target.querySelectorAll("[data-import]"))
    b.onclick = () =>
      dialog(
        "导入盲审记录",
        field("", "离线表单导出的 JSON", '<input type="file" name="report" accept=".json" required>'),
        "提交记录",
        async (_, form) => {
          const body = JSON.parse(await form.elements.report.files[0].text());
          await api("blind-reviews/" + b.dataset.import + "/responses", body);
          await samplingPanel(target, active);
          toast("已登记人工盲审结果");
        },
      );
}
