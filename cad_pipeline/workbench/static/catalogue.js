import {
  $,
  api,
  button,
  current,
  date,
  dialog,
  esc,
  field,
  hero,
  input,
  options,
  select,
  statusBadge,
  toast,
} from "./app.js";

const selection = new Set(JSON.parse(sessionStorage.drawings || "[]"));
function toggle(id, on) {
  if (on) selection.add(id);
  else selection.delete(id);
  sessionStorage.drawings = JSON.stringify([...selection]);
}
export function pickDrawing(id) {
  toggle(id, true);
  toast("图版已选入题包");
}
const links = (s) => `<a class="btn" href="/v1/releases/${encodeURIComponent(s.id)}/public.zip">仅题面 ↓</a>
  ${s.schema === "step-benchmark/1" ? `<a class="btn primary" href="/v1/releases/${encodeURIComponent(s.id)}/paired.zip">题面与 GT ↓</a>` : ""}`;

export async function libraryPage(key, token) {
  const { parts, admission } = await api("library");
  if (!current(token)) return;
  const filters = (values) => [...new Set(values)].sort().map((v) => [v, v]);
  $("#app").innerHTML =
    hero(
      "零件库",
      `<span>准入线 ${admission.minimum} / 100</span><span>${parts.length} 件模型</span><span>${parts.filter((p) => p.kind === "assembly").length} 件装配</span>`,
      '<a class="btn" href="#sources">采集模型</a><a class="btn primary" id="pack-count" href="#datasets"></a>',
    ) +
    `<div class="body catalogue"><div class="collection-bar"><div id="kinds" class="segments"></div>
    <label class="library-search"><span aria-hidden="true">⌕</span><input id="search" placeholder="搜索模型名称、来源或图号" aria-label="搜索模型"></label></div>
    <div class="filter-row">
    ${field("", "零件族", select("family", [["", "全部零件族"], ...filters(parts.map((p) => p.family))]))}
    ${field("", "特征", select("feature", [["", "全部特征"], ...filters(parts.flatMap((p) => p.features))]))}
    ${field(
      "",
      "复原难度",
      select("difficulty", [
        ["", "全部分数"],
        ["admit", "达到准入线"],
        ["below", "低于准入线"],
        ["70", "70 分及以上"],
      ]),
    )}
    ${field(
      "",
      "审查状态",
      select("state", [
        ["", "全部状态"],
        ["approved", "审图通过"],
        ["eligible", "可打包"],
        ["returned", "待修图"],
        ["pending", "待 AI 审查"],
        ["rejected", "几何退回"],
      ]),
    )}
    ${field(
      "",
      "排序",
      select("sort", [
        ["eligible", "难例优先 · 分类展示"],
        ["easy", "难度升序"],
        ["hard", "难度降序"],
        ["new", "最新处理"],
        ["old", "最早处理"],
      ]),
    )}
    </div><div class="collection-count"><span id="part-count"></span><button class="link" id="pick-visible">选择本页可打包图版</button></div>
    <div class="part-grid" id="cards"></div><div id="pager" class="pager"></div></div>`;
  let kind = "all",
    page = 0,
    visible = [];
  function count() {
    $("#pack-count").textContent = "打包所选（" + selection.size + "）";
  }
  function paint() {
    $("#kinds").innerHTML = [
      ["all", "全部"],
      ["part", "零件"],
      ["assembly", "装配体"],
    ]
      .map(
        ([id, label]) => `<button data-kind="${id}" class="${kind === id ? "active" : ""}">${label}</button>`,
      )
      .join("");
    document.querySelectorAll("[data-kind]").forEach(
      (b) =>
        (b.onclick = () => {
          kind = b.dataset.kind;
          page = 0;
          paint();
        }),
    );
    const value = (n) => document.querySelector('[name="' + n + '"]').value;
    const q = $("#search").value.trim().toLowerCase(),
      sort = value("sort");
    const filtered = parts.filter(
      (p) =>
        (kind === "all" || p.kind === kind) &&
        (!value("family") || value("family") === p.family) &&
        (!value("feature") || p.features.includes(value("feature"))) &&
        (!value("difficulty") ||
          (value("difficulty") === "admit"
            ? p.assessment?.admitted
            : value("difficulty") === "below"
              ? p.assessment?.admitted === false
              : p.difficulty >= 70)) &&
        (!value("state") ||
          (value("state") === "eligible"
            ? p.eligible
            : value("state") === (p.current?.review || p.status))) &&
        [p.name, p.path, p.origin, p.sha, ...p.versions.map((v) => v.id)].join(" ").toLowerCase().includes(q),
    );
    filtered.sort((a, b) => {
      if (sort === "easy" || sort === "hard")
        return (
          ((a.difficulty ?? (sort === "hard" ? -1 : 101)) - (b.difficulty ?? (sort === "hard" ? -1 : 101))) *
          (sort === "easy" ? 1 : -1)
        );
      if (sort === "eligible" && !!a.eligible !== !!b.eligible)
        return Number(b.eligible) - Number(a.eligible);
      if (sort === "eligible" && a.difficulty !== b.difficulty)
        return (b.difficulty ?? -1) - (a.difficulty ?? -1);
      return (
        (a.updated || "").localeCompare(b.updated || "") * (sort === "old" ? 1 : -1) ||
        a.name.localeCompare(b.name)
      );
    });
    if (sort === "eligible") {
      const leaders = new Map();
      for (const part of filtered)
        if (part.eligible && !leaders.has(part.family)) leaders.set(part.family, part.sha);
      const top = new Set(leaders.values());
      filtered.sort((a, b) => Number(top.has(b.sha)) - Number(top.has(a.sha)));
    }
    const pages = Math.max(1, Math.ceil(filtered.length / 15));
    page = Math.min(page, pages - 1);
    visible = filtered.slice(page * 15, page * 15 + 15);
    $("#part-count").textContent = filtered.length + " 件";
    $("#cards").innerHTML =
      visible
        .map((p) => {
          const r = p.current,
            url = r ? "/v1/drawings/" + encodeURIComponent(r.id) + "/assets/" : "";
          const preview = r
            ? `<div class="paired-preview"><figure><img loading="lazy" src="${url}model-preview.png" alt="${esc(p.name)}三维模型"><figcaption>模型</figcaption></figure><figure><img loading="lazy" src="${url}sheet-1.png" alt="第 1 页工程图"><figcaption>图纸 · ${r.pages} 页</figcaption></figure></div>`
            : '<div class="part-empty">尚无有效图版</div>';
          return `<article class="part-card"><a class="card-open" href="${r ? "#review/" + encodeURIComponent(r.id) : "#sources"}">${preview}
      <div class="part-info"><div class="spread"><small>${esc(p.family)}</small><b class="level" title="${esc(p.difficulty_reasons.join(" · "))}">${p.difficulty != null ? "难度 " + p.difficulty + " / 100" : "待定级"}</b></div>
      <h2>${esc(p.name)}</h2><p>${esc(p.features.join(" · ") || p.detail || "待识别")}</p></div></a>
      <div class="part-foot">${statusBadge(r?.review || p.status)}${r ? `<label><input type="checkbox" data-pick="${esc(r.id)}" ${selection.has(r.id) ? "checked" : ""} ${p.eligible ? "" : "disabled"}> 选入题包</label>` : ""}</div></article>`;
        })
        .join("") || '<p class="empty">没有匹配的模型。</p>';
    document.querySelectorAll("[data-pick]").forEach(
      (b) =>
        (b.onchange = () => {
          toggle(b.dataset.pick, b.checked);
          count();
        }),
    );
    $("#pager").innerHTML =
      `<button id="prev" ${page === 0 ? "disabled" : ""}>上一页</button><span>${page + 1} / ${pages}</span><button id="next" ${page + 1 >= pages ? "disabled" : ""}>下一页</button>`;
    $("#prev").onclick = () => {
      page--;
      paint();
    };
    $("#next").onclick = () => {
      page++;
      paint();
    };
    count();
  }
  $(".catalogue").oninput = (e) => {
    if (e.target.matches("select,#search")) {
      page = 0;
      paint();
    }
  };
  $("#pick-visible").onclick = () => {
    visible.filter((p) => p.eligible).forEach((p) => toggle(p.current.id, true));
    paint();
  };
  const sha = sessionStorage.getItem("imported-model");
  if (sha) {
    $("#search").value = sha;
    sessionStorage.removeItem("imported-model");
  }
  paint();
}

export async function datasetPage(key, token) {
  const [lib, releases] = await Promise.all([api("library"), api("releases")]);
  if (!current(token)) return;
  const revisions = new Map(lib.parts.flatMap((p) => p.versions.map((r) => [r.id, { p, r }])));
  const rows = [...selection].map((id) => revisions.get(id)).filter(Boolean);
  $("#app").innerHTML =
    hero(
      "评测题包",
      "<span>为二维图纸复原评测选择图版与标准 STEP</span>",
      '<a class="btn" href="#parts">选择零件</a>',
    ) +
    `<div class="body support"><form class="card pad" id="pack-form"><h2>所选图版（${rows.length}）</h2>
    ${rows.map(({ p, r }) => `<div class="spread pick-row"><a href="#review/${esc(r.id)}">${esc(p.name)} · 图版 ${esc(r.version)}</a><button type="button" data-drop="${esc(r.id)}" class="link">移除</button></div>`).join("") || '<p><a href="#parts">前往零件库勾选可打包图版 →</a></p>'}
    <div class="form-grid">${field("", "题包名称", input("dataset", "mechanical", "text", 'required pattern="[a-zA-Z0-9_-]{1,64}"'))}
    ${field("", "版本", input("version", "v" + (releases.length + 1), "text", 'required pattern="[a-zA-Z0-9_.-]{1,48}"'))}
    ${field(
      "",
      "公开题面格式",
      select("format", [
        ["pdf", "每图号一份 PDF"],
        ["png", "逐页 PNG"],
        ["jpeg", "逐页 JPEG"],
      ]),
      true,
    )}</div>
    <p><label><input type="checkbox" name="include_dxf"> 同时附上可编辑 DXF</label></p>
    <button type="submit" class="primary" ${rows.length ? "" : "disabled"}>生成题包</button><div id="pack-result" role="status"></div></form>
    <article class="card"><div class="panel-head"><h2>已冻结题包</h2></div>${releases
      .map(
        (
          s,
        ) => `<div class="record"><b>${esc(s.name)} / ${esc(s.version)}</b> ${s.admission ? "准入线 " + s.admission.minimum : "历史快照"}
    <small>${s.members.length} 个图版 · ${date(s.created)}</small><p>${links(s)}</p><details><summary>查看成员</summary>
    ${s.members.map((m) => `<p><a href="#review/${esc(m.revision)}">${esc(m.case)} · ${esc(m.name)}</a></p>`).join("")}</details></div>`,
      )
      .join("")}</article></div>`;
  document.querySelectorAll("[data-drop]").forEach(
    (b) =>
      (b.onclick = () => {
        toggle(b.dataset.drop, false);
        datasetPage(key, token);
      }),
  );
  $("#pack-form").onsubmit = async (e) => {
    e.preventDefault();
    const f = new FormData(e.target),
      b = e.target.querySelector("[type=submit]");
    b.disabled = true;
    try {
      const plan = await api("dataset-builds/preview", {
        dataset: f.get("dataset"),
        revisions: rows.map((v) => v.r.id),
        format: f.get("format"),
        include_dxf: f.has("include_dxf"),
      });
      if (plan.excluded.length)
        throw Error(plan.excluded.map((x) => x.revision + " · " + x.reason).join("；"));
      const snap = await api("datasets/" + encodeURIComponent(f.get("dataset")) + "/releases", {
        plan_id: plan.plan_id,
        plan_digest: plan.plan_digest,
        version: f.get("version"),
      });
      await datasetPage(key, token);
      $("#pack-result").innerHTML = `<p>已冻结 ${snap.members.length} 个图版</p>${links(snap)}`;
    } catch (error) {
      $("#pack-result").textContent = error.message;
    } finally {
      b.disabled = false;
    }
  };
}
