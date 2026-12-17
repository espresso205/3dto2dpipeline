import {
  $,
  api,
  button,
  current,
  date,
  esc,
  field,
  hero,
  input,
  select,
  statusBadge,
  toast,
} from "./app.js";
import { reviewActive, reviewLabel, startReview } from "./review-actions.js";
import { bindActions, recordActions, recycleBin } from "./record-management.js";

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
const links = (s) => `<div class="drawing-links"><a class="btn" href="/v1/releases/${encodeURIComponent(s.id)}/public.zip">下载题面</a>
  ${s.schema === "step-benchmark/1" ? `<a class="btn" href="/v1/releases/${encodeURIComponent(s.id)}/paired.zip">下载题面与标准 STEP</a>` : ""}</div>`;

export async function libraryPage(key, token) {
  const processing = key === "processing";
  const { parts } = await api("library" + (processing ? "?scope=processing" : ""));
  if (!current(token)) return;
  const filters = (values) => [...new Set(values)].sort().map((v) => [v, v]);
  $("#app").innerHTML =
    hero(
      processing ? "图纸处理区" : "零件库",
      processing ? "待审图纸、修订与转换异常" : "已通过核验的图纸",
      '<a class="btn" href="#sources">采集模型</a><a class="btn primary" id="pack-count" href="#datasets"></a>',
    ) +
    `<div class="body catalogue"><nav class="collection-scope" aria-label="图纸状态"><a class="${!processing ? "chosen" : ""}" href="#parts">已入库</a><a class="${processing ? "chosen" : ""}" href="#parts/processing">处理中</a></nav>
    <div class="collection-bar"><div id="kinds" class="segments"></div>
    <label class="library-search"><span aria-hidden="true">⌕</span><input id="search" placeholder="搜索模型名称、来源或图号" aria-label="搜索模型"></label></div>
    <details class="filters-fold"><summary>筛选与排序</summary><div class="filter-row">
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
        ...(processing ? [["returned", "待修图"], ["pending", "待 AI 审查"], ["rejected", "几何退回"],
          ["needs_revision", "需修订"], ["needs_input", "需补充输入"], ["mechanical_checks_passed", "几何检查通过"]]
          : [["approved", "审图通过"], ["eligible", "可打包"]]),
      ]),
    )}
    ${field(
      "",
      "排序",
      select("sort", [
        ["eligible", "难例优先　分类展示"],
        ["easy", "难度升序"],
        ["hard", "难度降序"],
        ["new", "最新处理"],
        ["old", "最早处理"],
      ]),
    )}
    </div></details><div class="collection-count"><span id="part-count"></span><button class="link" id="pick-visible" ${processing ? "hidden" : ""}>选择本页可打包图版</button></div>
    <div class="part-grid" id="cards"></div><div id="pager" class="pager"></div></div>`;
  let kind = "all",
    page = 0,
    visible = [];
  function count() {
    $("#pack-count").textContent = selection.size ? "打包所选（" + selection.size + "）" : "评测题包";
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
      sort = value("sort"),
      pending = value("state") === "pending";
    const candidates = processing
      ? parts.flatMap(p => p.versions.length ? p.versions.map(v => ({ ...p, current: v, eligible: false, updated: v.updated })) : [p])
      : parts;
    const filtered = candidates.filter(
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
        [p.name, p.path, p.origin, p.sha, ...(pending ? [p.current] : p.versions)
          .flatMap(v => [v.id, v.recipe, ...(v.numbers || [])])].join(" ").toLowerCase().includes(q),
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
    $("#part-count").textContent = filtered.length + (pending ? " 个待审图版" : " 件");
    $("#cards").innerHTML =
      visible
        .map((p) => {
          const r = p.current,
            url = r ? "/v1/drawings/" + encodeURIComponent(r.id) + "/assets/" : "";
          const preview = r
            ? `<div class="paired-preview">${r.recipe ? "" : `<figure><img loading="lazy" src="${url}model-preview.png" alt="${esc(p.name)}三维模型"><figcaption>模型</figcaption></figure>`}<figure><img loading="lazy" src="${url}sheet-1.png" alt="第 1 页工程图"><figcaption>图纸　${r.pages} 页</figcaption></figure></div>`
            : '<div class="part-empty">尚无有效图版</div>';
          return `<article class="part-card"><a class="card-open" href="${r ? "#review/" + encodeURIComponent(r.id) : "#sources"}">${preview}
      <div class="part-info"><div class="spread"><small>${esc(p.family)}${processing && r ? "　图版 " + esc(r.version) : ""}</small></div>
      <h2>${esc(p.name)}</h2>${p.features.length ? `<p>${esc(p.features.slice(0, 4).join("　"))}</p>` : ""}</div></a>
      <div class="part-foot">${statusBadge(r?.review || p.status)}
      ${r?.can_review && r.review === "pending" ? (reviewActive(r.ai_task)
        ? `<a href="#review/${encodeURIComponent(r.id)}/ai">${reviewLabel(r.ai_task)}，查看进度</a>`
        : `<button type="button" class="primary" data-start-review="${esc(r.id)}">${reviewLabel(r.ai_task, false)}</button>`) : ""}
      ${r?.review === "returned" ? `<a href="#review/${encodeURIComponent(r.id)}">查看原因与修图</a>` : ""}
      ${r && p.eligible ? `<label><input type="checkbox" data-pick="${esc(r.id)}" ${selection.has(r.id) ? "checked" : ""}> 选入题包</label>` : ""}${recordActions(p.sha, p.name, true)}</div></article>`;
        })
        .join("") || '<p class="empty">没有匹配的模型。</p>';
    bindActions($("#cards"), "parts", ({ id, revisions }) => {
      for (const revision of revisions) toggle(revision, false);
      if (revisions.includes(sessionStorage.lastDrawing)) sessionStorage.removeItem("lastDrawing");
      const index = parts.findIndex(p => p.sha === id);
      if (index >= 0) parts.splice(index, 1);
      if (!sessionStorage.lastDrawing) $('#nav a[href^="#review"]').href = "#review";
      paint();
    });
    document.querySelectorAll("[data-start-review]").forEach(control => {
      control.onclick = async () => {
        const id = control.dataset.startReview;
        const job = await startReview(control, id);
        if (job && current(token)) location.hash = "review/" + encodeURIComponent(id) + "/ai";
      };
    });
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
  for (const id of selection) if (!revisions.has(id)) toggle(id, false);
  const rows = [...selection].map((id) => revisions.get(id)).filter(Boolean);
  const nextVersion = (name) => {
    const versions = releases.filter(pack => pack.name === name && /^v\d+$/.test(pack.version));
    return "v" + (1 + Math.max(0, ...versions.map(pack => Number(pack.version.slice(1)))));
  };
  const docList = (docs) => (docs || []).map(d => esc(d.number) + "（" + d.pages + " 页）").join("　");
  $("#app").innerHTML =
    hero(
      "评测题包",
      "<span>为二维图纸复原评测选择图版与标准 STEP</span>",
      '<a class="btn" href="#parts">选择零件</a>',
    ) +
    `<div class="body support"><form class="card pad" id="pack-form"><h2>所选图版（${rows.length}）</h2>
    ${rows.map(({ p, r }) => `<div class="spread pick-row"><div><a href="#review/${esc(r.id)}">${esc(p.name)}　图版 ${esc(r.version)}</a>
    <small>图号 ${esc(r.numbers.join("、"))}　共 ${r.pages} 页</small></div><button type="button" data-drop="${esc(r.id)}" class="link">移除</button></div>`).join("") || '<p><a href="#parts">前往零件库勾选图版</a></p>'}
    <div class="form-grid">${field("", "题包名称", input("dataset", "机械零件", "text", 'required maxlength="64" pattern="[㐀-鿿a-zA-Z0-9_\\-]{1,64}"'))}
    ${field("", "版本", input("version", nextVersion("机械零件"), "text", 'required pattern="[a-zA-Z0-9_.\\-]{1,48}"'))}
    ${field(
      "",
      "公开题面格式",
      select("format", [
        ["pdf", "每题一份 PDF（多图号合订）"],
        ["png", "逐页 PNG"],
        ["jpeg", "逐页 JPEG"],
      ]),
      true,
    )}</div>
    <p><label><input type="checkbox" name="include_dxf"> 同时附上可编辑 DXF</label></p>
    <button type="submit" class="primary" ${rows.length ? "" : "disabled"}>预览准入清单</button>
    <div id="pack-result" role="status"></div></form>
    <article class="card" id="snapshots"><div class="panel-head"><h2>已冻结题包</h2></div>${releases
      .map(
        (
          s,
        ) => `<div class="record pack-record"><div class="spread"><b>${esc(s.name)}　${esc(s.version)}</b>${recordActions(s.id, s.name + " " + s.version)}</div>
    <small>${s.members.length} 个图版　${date(s.created)}　${esc((s.settings?.format || "").toUpperCase())}</small>${links(s)}<details><summary>查看成员及图页</summary>
    ${s.members.map((m) => `<p><a href="#review/${esc(m.revision)}">${esc(m.case)}　${esc(m.name)}</a><small>${docList(m.documents)}</small></p>`).join("")}</details></div>`,
      )
      .join("") || '<p class="empty">冻结后可在这里下载和回看版本。</p>'}<div id="pack-trash"></div></article></div>`;
  const refreshPacks = () => datasetPage(key, token);
  recycleBin($("#pack-trash"), "releases", refreshPacks);
  bindActions($("#snapshots"), "releases", refreshPacks);
  document.querySelectorAll("[data-drop]").forEach(
    (b) =>
      (b.onclick = () => {
        toggle(b.dataset.drop, false);
        datasetPage(key, token);
      }),
  );
  const form = $("#pack-form");
  form.elements.dataset.onchange = () => { form.elements.version.value = nextVersion(form.elements.dataset.value); };
  const result = $("#pack-result");
  let generation = 0;
  form.oninput = () => { generation++; result.replaceChildren(); };
  form.onsubmit = async (e) => {
    e.preventDefault();
    const f = new FormData(e.target),
      b = e.target.querySelector("[type=submit]");
    const request = ++generation;
    b.disabled = true;
    result.textContent = "正在核对选定图版…";
    try {
      const plan = await api("dataset-builds/preview", {
        dataset: f.get("dataset"),
        revisions: rows.map((v) => v.r.id),
        format: f.get("format"),
        include_dxf: f.has("include_dxf"),
      });
      if (!current(token) || request !== generation) return;
      result.innerHTML = `<h3>准入结果</h3>${plan.members.map(m =>
        `<div class="pick-row"><b>${esc(m.case)}　${esc(m.name)}</b><small>准入通过　${docList(m.documents)}　共 ${m.pages} 页</small></div>`).join("")}
        ${plan.excluded.map(x => `<div class="pick-row reasons"><b>${esc(revisions.get(x.revision)?.p.name || "已失效的图版")}</b><small>排除原因　${esc(x.reason)}</small></div>`).join("")}
        ${plan.excluded.length ? "<p>移除排除项后可重新预览。</p>" : button("freeze-pack", "确认冻结题包", "primary")}`;
      const freeze = $("#freeze-pack");
      if (freeze) freeze.onclick = async () => {
        if (!form.reportValidity() || request !== generation) return;
        freeze.disabled = true;
        try {
          const snap = await api("datasets/" + encodeURIComponent(plan.settings.dataset) + "/releases", {
            plan_id: plan.plan_id, plan_digest: plan.plan_digest, version: f.get("version"),
          });
          if (!current(token)) return;
          await datasetPage(key, token);
          if (current(token)) $("#pack-result").innerHTML = `<p>已冻结 ${esc(snap.name)} ${esc(snap.version)}，共 ${snap.members.length} 题</p>${links(snap)}`;
        } catch (error) {
          toast(error.message);
          freeze.disabled = false;
        }
      };
    } catch (error) {
      if (request === generation) result.textContent = error.message;
    } finally {
      b.disabled = false;
    }
  };
}
