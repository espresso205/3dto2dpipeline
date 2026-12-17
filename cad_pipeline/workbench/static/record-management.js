import { $, api, canPurge, date, dialog, esc, toast } from "./app.js";

const removal = {
  parts: ["零件", "将删除当前库存中的模型、全部图版、审图和修订记录。原始文件、共享样例源文件和其他库存不受影响。"],
  jobs: ["批次", "将删除批次报告、日志和临时上传文件。已入库的零件与图纸会保留。"],
  releases: ["题包", "将删除本版题面和标准文件副本。零件库和其他版本会保留。"],
  evaluations: ["评测记录", "将删除本次结果、候选文件和独有的评测附件。题包与其他评测会保留。"],
};

export function recordActions(key, name, permanentOnly = false) {
  if (permanentOnly && !canPurge) return "";
  return `<div class="record-actions" data-name="${esc(name)}">
    ${permanentOnly ? "" : `<button type="button" class="link" data-recycle="${esc(key)}">移入回收站</button>`}
    ${canPurge ? `<button type="button" class="link danger" data-purge="${esc(key)}">彻底删除</button>` : ""}</div>`;
}

export function bindActions(container, section, refresh) {
  const [label, effect] = removal[section];
  for (const control of container.querySelectorAll("[data-recycle], [data-purge]")) {
    control.onclick = () => {
      const permanent = control.hasAttribute("data-purge");
      const key = control.dataset.purge || control.dataset.recycle;
      const name = control.closest(".record-actions").dataset.name;
      const path = section + "/" + encodeURIComponent(key) + (permanent ? "/permanent" : "");
      dialog(permanent ? "彻底删除" + label : "移入回收站",
        `<p class="remove-name">${esc(name)}</p><p>${permanent ? effect : "移入回收站后，可在本页恢复。"}</p>` +
        (permanent ? '<p class="irreversible">此操作无法撤销。</p>' : ""),
        permanent ? "确认彻底删除" : "移入回收站", async () => {
          const result = await api(path, undefined, "DELETE");
          toast(permanent ? "已彻底删除" : "已移入回收站");
          await refresh(result);
        });
      if (permanent) {
        $("#dialog-actions [type=submit]").classList.add("destructive");
        $("#dialog-actions .cancel").focus();
      }
    };
  }
}

export function recycleBin(container, section, refresh) {
  container.innerHTML = '<details class="recycle"><summary>回收站</summary><div></div></details>';
  const panel = container.querySelector("details"), body = panel.querySelector("div");
  panel.ontoggle = async () => {
    if (!panel.open) return;
    try {
      const rows = await api("trash/" + section);
      body.innerHTML = rows.map(row => `<div class="management-row"><div><b>${esc(row.name)}</b>
        <small>${row.version ? esc(row.version) + "　" : ""}${date(row.deleted)}</small></div>
        <div class="record-actions"><button type="button" data-restore="${esc(row.id)}">恢复</button>${recordActions(row.id, [row.name, row.version].filter(Boolean).join(" "), true)}</div></div>`).join("") || "<p>回收站为空。</p>";
      bindActions(body, section, async () => {
        await refresh();
        if (panel.isConnected) await panel.ontoggle();
      });
      for (const button of body.querySelectorAll("[data-restore]")) button.onclick = async () => {
        button.disabled = true;
        try {
          await api("trash/" + section + "/" + encodeURIComponent(button.dataset.restore) + "/restore", {});
          toast("已恢复");
          await refresh();
          if (panel.isConnected) await panel.ontoggle();
        } catch (error) { toast(error.message); button.disabled = false; }
      };
    } catch (error) { body.textContent = error.message; }
  };
}
