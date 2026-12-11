import { api, date, dialog, esc, toast } from "./app.js";

export function removeRecord(section, key, label, refresh) {
  dialog("删除" + label, "<p>移入回收站后，可在本页恢复。</p>", "移入回收站", async () => {
    await api(section + "/" + encodeURIComponent(key), undefined, "DELETE");
    toast("已移入回收站");
    await refresh();
  });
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
        <button type="button" data-restore="${esc(row.id)}">恢复</button></div>`).join("") || "<p>回收站为空。</p>";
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
