import { api, dialog, esc, field, input, options, select, toast } from "./app.js";

// Keep the focused geometry independent from the span or callout used to explain it.
export function reversePanel(host, drawing, show) {
  const audit = drawing.reverse;
  const {faces, holes, counts, overlaps} = audit;
  const byBody = i => faces.filter(f => f.id.startsWith("B" + (i + 1) + ".")).map(f => f.id);
  const pairs = overlaps.map(({solid_indices: [a,b], volume_mm3}, i) => ({
    id: "pair-" + i, label: `实体 ${a+1} 与 ${b+1} · ${volume_mm3} mm³`,
    faces: byBody(a), second: byBody(b), annotations: [], reason: "实体交叠",
  }));
  const items = [...pairs, ...holes, ...faces];
  const problems = holes.filter(h => h.gaps.length);
  const groups = [
    ["实体交叠", pairs],
    ["待核对孔", problems],
    ["缺少依据", faces.filter(f => f.status === "missing")],
    ["尺寸推导", faces.filter(f => f.status === "derived")],
    ["已核对孔", holes.filter(h => !h.gaps.length)],
    ["直接关联", faces.filter(f => f.status === "direct")],
  ].filter(([, list]) => list.length);
  const total = audit.assembly ?
    audit.pairs == null ? "旧图版未记录干涉检查" : `已查 ${audit.pairs} 对实体　交叠 ${pairs.length} 对` :
    [`直接关联 ${counts.direct || 0} 面`, counts.derived && `尺寸推导 ${counts.derived} 面`,
      counts.missing && `待核对 ${counts.missing} 面`,
      holes.length && `孔型核对 ${holes.length - problems.length} / ${holes.length}`].filter(Boolean).join("　");
  host.className = "reverse-check";
  host.innerHTML = `<strong>几何反查</strong><span>${esc(total)}</span>
    <select id="reverse-target" aria-label="从模型反查尺寸">
      <option value="">定位几何</option>
      ${groups.map(([title,list]) => `<optgroup label="${title} · ${list.length}">
        ${options(list.map((item,i) => [item.id,`${i+1}　${item.label || item.reason}${item.gaps?.length ? " · 待核对" : ""}`]))}
      </optgroup>`).join("")}
    </select><button type="button" id="review-geometry">设计确认</button>
    <small aria-live="polite"></small>`;
  const picker = host.querySelector("select");
  const detail = host.querySelector("small");
  let target;
  function sync(item) {
    target = item;
    picker.value = item?.id || "";
    const id = item?.id || "drawing";
    const note = drawing.decisions.find(d => d.feature === id && d.binding === drawing.binding);
    const message = item ? [item.label, item.reason, ...(item.gaps || [])].filter(Boolean).join(" · ") : "";
    detail.textContent = [message, note && `${note.author} · ${note.action === "geometry_change" ? "建议修订" : "已核对"} · ${note.note}`]
      .filter(Boolean).join("　");
    detail.hidden = !detail.textContent;
  }
  picker.onchange = () => show(items.find(i => i.id === picker.value));
  host.querySelector("#review-geometry").onclick = () => {
    const id = target?.id || "drawing";
    const title = target?.label || target?.reason || "本图版";
    dialog("设计确认 · " + esc(title),
      '<p>记录名义几何的复核依据。原图和自动核验结果保持不变。</p><div class="form-grid">' +
      field("", "复核人", input("author", "", "text", "required maxlength=80")) +
      field("", "意见", select("action", [["geometry_change","建议修订"],["geometry_confirmed","已核对设计依据"]])) +
      field("", "复核依据", '<textarea required name="note" maxlength="1000" rows="3"></textarea>', true) + '</div>',
      "保存复核意见", async values => {
        const note = await api("drawings/" + encodeURIComponent(drawing.id) + "/geometry-review",
          {...values, feature:id, binding:drawing.binding});
        drawing.decisions.unshift(note);
        sync(target);
        toast("已记录本图版的复核意见");
      });
  };
  sync(null);
  return {sync, find: id => items.find(i => i.id === id)};
}
