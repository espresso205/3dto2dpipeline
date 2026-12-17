import { api, dialog, esc, field, input, select, toast } from "./app.js";

export function designPanel(target, r) {
  const state = r.design;
  if (state.blockers.length) {
    target.innerHTML = "<p>请先补齐图纸并通过核验，再填写加工要求。</p>" +
      (state.bores ? `<a target="_blank" class="btn" href="/v1/drawings/${encodeURIComponent(r.id)}/bore-review.pdf">孔位复核表 · ${state.bores} 处 ↗</a>` : "");
    return;
  }
  const path = "drawings/" + encodeURIComponent(r.id) + "/design";
  const doc = state.record;
  const fields = [
    ["material", "材料牌号及供货状态"], ["tolerance", "未注公差及依据"],
    ["interfaces", "基准、配合与形位要求"], ["surface", "表面粗糙度与处理"],
    ["process", "热处理及其他工艺"], ["author", "编制人"],
  ];
  const refresh = data => {
    r.design = data;
    designPanel(target, r);
  };
  target.innerHTML = `<p>${doc.reviewer ? "已由 " + esc(doc.reviewer) + " 复核，投产前仍需正式放行。" :
    state.token ? "已保存，待人工复核。" : "请按设计依据补充材料、公差和工艺要求。"}</p>
    <div class="drawing-links"><button id="edit-design" class="btn">${state.token ? "修改加工要求" : "填写加工要求"}</button>
    ${state.token ? '<a id="design-pdf" class="btn" target="_blank" href="/v1/' + path + '.pdf?token=' + state.token + '">技术要求与图纸 PDF ↗</a>' : ""}
    ${state.token && !doc.reviewer ? '<button id="sign-design" class="primary">复核签名</button>' : ""}</div>`;
  target.querySelector("#edit-design").onclick = () => {
    dialog("加工要求", '<div class="form-grid">' +
      fields.map(([key, title]) => field("", title, input(key, doc[key], "text",
        'required maxlength="' + (key === "author" ? 20 : 80) + '"'), true)).join("") +
      '</div><h3>单项尺寸偏差（可选，mm）</h3><div id="limits"></div>' +
      '<button type="button" id="add-limit">添加偏差</button>' +
      '<p class="muted">未单列的尺寸按未注公差处理。保存后需要重新复核。</p>',
      "保存加工要求", async (data, form) => {
        const limits = [...form.querySelectorAll(".limit-row")].map(row => ({
          key: row.querySelector("select").value,
          low: row.querySelector(".low").valueAsNumber, high: row.querySelector(".high").valueAsNumber,
        }));
        const values = Object.fromEntries(fields.map(([key]) => [key, data[key]]));
        refresh(await api(path, {...values, limits, binding: r.binding, token: state.token}));
        toast("加工要求已保存");
      });
    function add(row = {}) {
      const el = document.createElement("div");
      el.className = "limit-row";
      const options = state.choices.map(c => [c.key, c.label + "　" + c.value + " mm"]);
      el.innerHTML = field("", "图示尺寸", select("dim", options, row.key)) +
        ["low", "high"].map((key, i) => field("", i ? "上偏差" : "下偏差",
          input(key, row[key], "number", 'required class="' + key + '" step="0.000001"'))).join("") +
        '<button type="button" aria-label="删除偏差">移除</button>';
      el.querySelector("button").onclick = () => el.remove();
      document.querySelector("#limits").append(el);
    }
    document.querySelector("#add-limit").onclick = () => add();
    (doc.limits || []).forEach(add);
  };
  const sign = target.querySelector("#sign-design");
  if (sign) sign.onclick = () => {
    const summary = fields.map(([key, title]) => "<p>" + title + "　" + esc(doc[key]) + "</p>").join("");
    const limits = doc.limits.map(d => {
      const c = state.choices.find(v => v.key === d.key);
      return "<p>" + esc(c.label) + "　" + c.value + " mm　下偏差 " + d.low + "　上偏差 " + d.high + "</p>";
    }).join("");
    dialog("复核加工要求", summary + limits +
      field("", "复核人", input("reviewer", "", "text", "required maxlength=20"), true) +
      '<p><label><input name="confirmed" type="checkbox" required> 我已核对原图、尺寸公差、工艺及设计依据。</label></p>' +
      '<p class="muted">此处记录本机人工复核，投产仍须正式放行。</p>',
      "确认复核", async data => {
        refresh(await api(path + "/sign", {token:state.token, reviewer:data.reviewer, confirmed:data.confirmed==="on"}));
        toast("复核已记录");
      });
  };
}
