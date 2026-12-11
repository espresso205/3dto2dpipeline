import { $, api, button, dialog, esc, field, input, route, select, toast } from "./app.js";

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
          "<small>盲审包 " +
          esc(r.id) +
          "　·　种子 " +
          esc(r.request.seed) +
          '</small><button data-import="' +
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
