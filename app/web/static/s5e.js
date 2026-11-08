/* S5e: 16 AI 성장 기록 · 19 설정(19-1 디스플레이 · 베스트 컷 기준 · 읽기 전용 칸) · 20 마이페이지 — 0924 목업 그대로.
   API: GET /api/growth · GET /api/settings/info · GET · PUT /api/best/criteria · GET · PUT · DELETE /api/me/prefs(/{key}) ·
   GET /api/me/activity · 기준정보(0831 · S4 · 0926 API 그대로). 개인화 설정은 계정마다 서버에(결정 49). */
(function () {
  const esc = (s) => ui.esc(s == null ? "" : String(s));
  const nf = (n) => (n == null ? "—" : Number(n).toLocaleString("ko-KR"));
  const $v = () => document.getElementById("view");
  const pad2 = (n) => String(n).padStart(2, "0");
  const isAppr = () => typeof ME !== "undefined" && ME && ["approver", "admin"].includes(ME.role);
  const tile = (o) => `<div class="tile${o.go ? " go" : ""}"${o.go ? ` data-go="${esc(o.go)}"` : ""}><div class="k"><span class="kt">${o.k}</span>${o.go ? '<i class="ar">→</i>' : ""}</div>
      <div class="v">${o.v}${o.u ? `<u>${o.u}</u>` : ""}</div>${o.d ? `<div class="d">${o.d}</div>` : ""}</div>`;
  const selH = (opts, cur, cls) => `<select class="sel ${cls || ""}">${opts.map(([k, l]) => `<option value="${esc(k)}"${k === cur ? " selected" : ""}>${esc(l)}</option>`).join("")}</select>`;

  /* ================================================================ 16 AI 성장 기록 */
  const G = { period: "all" };
  const PERIODS = [["all", "전체 기간"], ["year", "올해"], ["6m", "최근 6개월"]];
  window.viewGrowth = async function () {
    let d;
    try { d = await api("/api/growth?period=" + G.period); } catch (e) { ui.error(e.message); return; }
    const rows = d.versions, t = d.tiles;
    const mxr = Math.max(7, ...rows.map((r) => r.wrong_rate || 0));
    const md = (s) => (s ? s.slice(5) : "");
    const tr = rows.map((r, i) => `<tr class="${r.current ? "now " : ""}clk" data-ver="${esc(r.version)}">
        <td><b class="m">${esc(r.version)}</b>${r.current ? '<span class="vtag use">사용 중</span>' : ""}${i === 0 ? '<span class="vtag prep">최초 배포</span>' : ""}</td>
        <td style="color:var(--sub)">${md(r.date)} ~ ${r.until ? md(r.until) : "지금"}</td><td>${nf(r.judged)}</td><td><b>${nf(r.fixed)}</b></td>
        <td><div class="gbar"><span class="t"><i style="width:${r.wrong_rate == null ? 0 : (r.wrong_rate / mxr * 100).toFixed(1)}%"></i></span><b>${r.wrong_rate == null ? "—" : r.wrong_rate.toFixed(1) + "%"}</b></div></td>
        <td>${r.auto_rate == null ? "—" : r.auto_rate + "%"}</td></tr>`).join("")
      || '<tr><td colspan="6" class="empty" style="padding:30px">아직 판독한 영상이 없습니다.</td></tr>';
    const dl = (v, down) => (v == null ? "" : `<small class="${(down ? v <= 0 : v >= 0) ? "dn2" : "up2"}">${v <= 0 ? "▼" : "▲"} ${Math.abs(v)}%p</small>`);
    $v().innerHTML = `<div class="pg5 gr5">
      <div class="p5-tbar"><h1>AI 성장 기록</h1><div class="right"><span class="sub">AI</span><b class="m" style="color:var(--ink)">${esc(d.current)}</b>${selH(PERIODS, G.period, "g-per")}</div></div>
      <div class="p5-body">
        <div class="tiles gtiles" style="grid-template-columns:repeat(4,1fr)">
          ${tile({ go: d.current, k: "AI가 틀린 비율", v: t.wrong_rate == null ? "—" : t.wrong_rate.toFixed(1) + "<u>%</u>" + dl(t.wrong_delta, true) })}
          ${tile({ k: "자동 처리 비율", v: t.auto_rate == null ? "—" : t.auto_rate + "<u>%</u>" + dl(t.auto_delta, false) })}
          ${tile({ k: "학습한 영상", v: nf(t.trained_videos), u: "편" })}${tile({ k: "학습한 종", v: nf(t.classes), u: "종" })}</div>
        <div style="display:grid;grid-template-columns:minmax(0,1.62fr) minmax(0,1fr);gap:var(--gap);flex:1;min-height:0">
          <div class="card"><div class="chead"><h3>버전별 성적</h3><span class="sub">AI가 틀린 비율 = 종 수정됨 ÷ 검수한 영상</span></div>
            <table class="gver"><tr><th>버전</th><th>사용 기간</th><th>판독한 영상</th><th>종 수정됨</th><th>AI가 틀린 비율</th><th>자동 처리 비율</th></tr>${tr}</table></div>
          <div class="card"><div class="chead"><h3>AI가 틀린 비율</h3></div><div class="cbody" style="padding:6px 12px 4px">${gChart(rows)}</div></div>
        </div></div></div>`;
    const root = document.querySelector(".gr5");
    root.querySelector(".g-per").onchange = (e) => { G.period = e.target.value; viewGrowth(); };
    root.onclick = (e) => {
      const r = e.target.closest("[data-ver]") || e.target.closest("[data-go]");
      if (r) navigate("scan", { ai_version: r.dataset.ver || r.dataset.go, fixed: 1 });       // 그 버전에서 종이 수정된 영상 → 07
    };
  };
  function gChart(rows) {
    const pts = rows.filter((r) => r.wrong_rate != null);
    if (!pts.length) return '<div class="empty" style="padding:60px 0">검수한 영상이 생기면 그려집니다.</div>';
    const w = 470, h = 330, L = 34, R = 20, T = 26, B = 44, pw = w - L - R, ph = h - T - B;
    const maxY = Math.max(8, Math.ceil(Math.max(...pts.map((r) => r.wrong_rate)) / 2) * 2);
    const X = (i) => (pts.length === 1 ? L + pw / 2 : L + 30 + i * (pw - 60) / (pts.length - 1)), Y = (v) => T + ph - v / maxY * ph;
    let g = "";
    for (let v = 0; v <= maxY; v += maxY / 4) {
      g += `<line x1="${L}" y1="${Y(v).toFixed(1)}" x2="${L + pw}" y2="${Y(v).toFixed(1)}" style="stroke:${v ? "var(--mist)" : "var(--line)"}" stroke-width="1"></line>
        <text x="${L - 6}" y="${(Y(v) + 3.5).toFixed(1)}" text-anchor="end" style="font-size:10px;font-family:var(--mono);fill:var(--sub)">${Math.round(v)}%</text>`;
    }
    g += `<path d="${pts.map((r, i) => (i ? "L" : "M") + X(i).toFixed(1) + " " + Y(r.wrong_rate).toFixed(1)).join(" ")}" fill="none" stroke="#B25E09" stroke-width="2" stroke-linejoin="round"></path>`;
    pts.forEach((r, i) => {
      g += `<circle cx="${X(i).toFixed(1)}" cy="${Y(r.wrong_rate).toFixed(1)}" r="5" fill="${r.current ? "#B25E09" : "#fff"}" stroke="#B25E09" stroke-width="2"></circle>
        <text x="${X(i).toFixed(1)}" y="${(Y(r.wrong_rate) - 11).toFixed(1)}" text-anchor="middle" style="font-size:12px;font-family:var(--mono);font-weight:600;fill:var(--ink)">${r.wrong_rate.toFixed(1)}%</text>
        <text x="${X(i).toFixed(1)}" y="${T + ph + 16}" text-anchor="middle" style="font-size:11px;font-family:var(--mono);fill:${r.current ? "var(--ink)" : "var(--sub)"};font-weight:${r.current ? 700 : 400}">${esc(r.version)}</text>
        <text x="${X(i).toFixed(1)}" y="${T + ph + 30}" text-anchor="middle" style="font-size:10px;font-family:var(--mono);fill:var(--sub)">${esc((r.date || "").slice(5))}</text>`;
    });
    return `<svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto;display:block" role="img" aria-label="버전별 AI가 틀린 비율">${g}</svg>`;
  }

  /* ================================================================ 19 설정 */
  const SET = (window.SET5 = { page: "species", q: "", dd: null, pick: null, info: null });
  const NAV_ALL = [["기준정보", [["species", "종 목록"], ["sites", "조사지점"], ["options", "선택 항목"], ["org", "기관 정보"]]],
    ["화면", [["display", "디스플레이"]]],
    ["판독", [["server", "판독 서버"], ["frames", "프레임 추출 기본값"], ["batchrule", "자동 처리 기준"]]],
    ["저장", [["storage", "저장 경로 · 서버 저장"], ["organize", "원본 영상 정리"], ["shotrule", "촬영일시 추출 규칙"], ["backup", "백업 · 정리"]]],
    ["운영", [["users", "사용자"], ["log", "기록"], ["best", "베스트 컷"], ["about", "프로그램 정보"]]]];
  /* 0928(사용자 #9): 사용자가 설정하는 것이 아닌 칸(보기만 하는 칸) · 베스트 컷 · 기록은 뺀다 — 남는 것 = 종 목록 · 조사지점 · 선택 항목 ·
     기관 정보 · 디스플레이 · 원본 영상 정리. 서버 웹(8010)에 관리자로 들어오면 전처럼 모두(관리 · 비상용) */
  const INFO_ONLY = new Set(["server", "frames", "batchrule", "storage", "shotrule", "backup", "users", "log", "best", "about"]);
  const fullNav = () => typeof ME !== "undefined" && ME && ME.role === "admin";     // 0928(사용자 15:39): 프로그램도 서버 화면과 같게
  const navList = () => NAV_ALL.map(([g, ps]) => [g, ps.filter(([k]) => fullNav() || !INFO_ONLY.has(k))]).filter(([, ps]) => ps.length);

  window.viewSettings = async function (page) {
    if (page) SET.page = page;
    const NAV = navList();
    if (!NAV.some(([, ps]) => ps.some(([k]) => k === SET.page))) SET.page = "species";     // 0928 #9: 뺀 칸이면 종 목록
    const p = SET.page;
    $v().innerHTML = `<div class="pg5 set5">
      <div class="p5-tbar"><h1>설정</h1><div class="right"><span class="pill">${esc(ME.role_label || ME.role)} · ${esc(ME.display_name)}</span></div></div>
      <div class="p5-split"><nav class="subnav">${NAV.map(([g, ps]) => `<div class="g">${g}</div>` + ps.map(([k, l]) => `<a class="${(p === k || (p === "sites" && false)) ? "on" : ""}" data-page="${k}">${l}</a>`).join("")).join("")}</nav>
        <div class="p5-body" id="set5-body"><div class="placeholder">불러오는 중…</div></div></div></div>`;
    document.querySelector(".set5 .subnav").onclick = (e) => { const a = e.target.closest("[data-page]"); if (a) { SET.pick = null; SET.dd = null; SET.od = null; viewSettings(a.dataset.page); } };
    try {
      if (p === "species") await speciesPage();                          // 0928 #21: 종 목록 · 조사지점을 다른 칸으로
      else if (p === "sites") await sitesPage();
      else if (p === "options") await mtOptions();
      else if (p === "org") await mtOrg();
      else if (p === "display") displayPage();
      else if (p === "best") await bestPage();
      else if (p === "organize") await organizePage();
      else if (p === "log") await logPage();
      else await infoPage(p);
    } catch (e) { ui.error(e.message); }
  };
  const body = () => document.getElementById("set5-body");

  /* ---- 기준정보: 종 목록 · 조사지점 — 0928(사용자 #21) 한 화면이던 것을 칸마다 따로 ---- */
  async function speciesPage() {
    body().innerHTML = '<div class="card" id="spcard"></div>';
    await mtSpecies();
  }
  async function sitesPage() {
    body().innerHTML = '<div class="card" id="sitecard"></div>';
    await mtSites();
  }
  window.mtSpecies = async function () {
    const el = document.getElementById("spcard"); if (!el) return viewSettings("species");
    const d = await api("/api/master/species?detail=1");        // 0927b #11: 모델이 아는 종 · 사용자가 추가한 종 · 조사기록에만 있는 이름
    window._spRows = d.items;
    if (window.KSL) KSL.setGroups(d.items);
    const k = d.ksl || {};
    const q = (SET.q || "").trim().toLowerCase();
    const ck = (s) => {
      if (s.sub_count != null) return `<span class="linkb" onclick="kslSubList('${ui.esc(s.name_ko)}')">세부 ${s.sub_count}종 보기 ›</span>`;
      const c = s.ksl || {};
      if (c.ok) return `<span class="kslck ok" title="KTSN ${esc(c.ktsn || "")}">✓ 일치</span>`;
      return `<span class="kslck no">⚠ ${esc(c.text || "")}</span>${c.kind === "sci" ? ` <span class="linkb small" onclick="editSp(${s.id},'sci_name','${ui.esc(c.sci)}')">맞추기</span>` : ""}`;
    };
    const rows = d.items.filter((s) => !q || [s.name_ko, s.sci_name, s.code].some((x) => String(x || "").toLowerCase().includes(q)));
    const known = rows.filter((s) => s.model !== false), added = rows.filter((s) => s.model === false);
    const free = (d.free || []).filter((f) => !q || [f.name_ko, f.sci_name].some((x) => String(x || "").toLowerCase().includes(q)));
    window._spFree = free;
    const head = '<tr><th>종명</th><th>학명</th><th>표준 목록</th><th>멸종위기등급</th><th>천연기념물</th><th>분야</th><th>모델 클래스명</th><th style="text-align:right">처리</th></tr>';
    const rowH = (s) => `<tr class="${s.is_active ? "" : "off"}">
        <td><input class="nm" value="${esc(s.name_ko)}" onchange="editSp(${s.id},'name_ko',this.value)" style="width:110px"></td>
        <td><input value="${esc(s.sci_name || "")}" onchange="editSp(${s.id},'sci_name',this.value)" style="width:210px;font-style:italic;color:var(--sub)"></td>
        <td>${ck(s)}</td>
        <td><select onchange="editSp(${s.id},'grade',this.value)">${d.grades.map((g) => `<option ${s.grade === g ? "selected" : ""}>${esc(g)}</option>`).join("")}</select></td>
        <td><input type="checkbox" ${s.natmon ? "checked" : ""} onchange="editSp(${s.id},'natmon',this.checked?1:0)"></td>
        <td><select onchange="editSp(${s.id},'field',this.value)">${d.fields.map((f) => `<option ${s.field === f ? "selected" : ""}>${esc(f)}</option>`).join("")}</select></td>
        <td class="mono" style="color:var(--sub)">${s.code ? esc(s.code) : '<span class="sub">— (학습 전)</span>'}</td>
        <td style="text-align:right"><button type="button" class="btn tiny" onclick="editSp(${s.id},'is_active',${s.is_active ? 0 : 1})">${s.is_active ? "숨기기" : "보이기"}</button></td></tr>`;
    const freeH = (f, i) => `<tr class="spfree"><td><b>${esc(f.name_ko)}</b><div class="sub">조사기록에 ${Number(f.n || 0).toLocaleString()}건 존재</div></td>
        <td><i style="color:var(--sub)">${esc(f.sci_name || "")}</i></td><td><span class="sub">—</span></td><td>${esc(f.grade || "해당없음")}</td><td>${f.natmon ? "O" : ""}</td>
        <td>${esc(f.field || "")}</td><td><span class="sub">— (학습 전)</span></td>
        <td style="text-align:right">${isAppr() ? `<button type="button" class="btn tiny" onclick="addFreeSp(${i})">종 목록에 추가</button>` : ""}</td></tr>`;
    el.innerHTML = `<div class="chead"><h3>종 목록</h3><div class="right">
        <input class="inp sp-q" style="width:150px" placeholder="종 검색…" value="${esc(SET.q || "")}">
        <button type="button" class="btn" onclick="addSpeciesRow()">＋ 종 추가</button>
        <button type="button" class="btn" data-a="spx">엑셀 내보내기</button></div></div>
      <div class="kslbar">기준 <b>${esc(k.ver || "")}</b><span class="muted">${esc(String(k.source || "").replace("국립생물자원관", "국립생물자원관(일부 수정)"))}</span>
        <span class="linkb" onclick="kslFixes()">수정 내역 ${(k.fixes || []).length}건</span>
        ${isAppr() ? '<button type="button" class="btn tiny" style="margin-left:auto" onclick="kslImport()">새 버전 불러오기</button>' : ""}</div>
      <div class="spsec"><b>AI 종 목록</b><span class="m">${known.length}</span></div>
      <table class="t sp-known">${head}${known.map(rowH).join("")}</table>
      <div class="spsec"><b>사용자가 추가한 종</b><span class="m">${added.length + free.length}</span><span class="sub">AI 모델이 모르는 종</span></div>
      ${added.length + free.length ? `<table class="t sp-added">${head}${added.map(rowH).join("")}${free.map(freeH).join("")}</table>` : '<div class="sub" style="padding:6px 2px 10px">없음</div>'}`;
    const qi = el.querySelector(".sp-q");
    qi.oninput = () => { SET.q = qi.value; clearTimeout(SET.qt); SET.qt = setTimeout(async () => { await mtSpecies(); const x = document.querySelector(".sp-q"); if (x) { x.focus(); x.setSelectionRange(x.value.length, x.value.length); } }, 250); };
    el.querySelector('[data-a="spx"]').onclick = () => {                                   // C-8 — 화면의 표를 그대로 CSV(엑셀에서 열림)
      const head = ["종명", "학명", "멸종위기등급", "천연기념물", "분야", "모델 클래스명", "사용"];
      const lines = [head].concat(d.items.map((s) => [s.name_ko, s.sci_name || "", s.grade || "", s.natmon ? "O" : "", s.field || "", s.code || "", s.is_active ? "" : "숨김"]));
      const csv = "﻿" + lines.map((r) => r.map((x) => `"${String(x).replace(/"/g, '""')}"`).join(",")).join("\r\n");
      const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" })); a.download = "종목록.csv"; a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
      ui.toast({ title: "종목록.csv 저장", sub: `${d.items.length}종` });
    };
  };
  window.mtSites = async function () {
    const el = document.getElementById("sitecard"); if (!el) return viewSettings("sites");
    if (window.activeSites) activeSites.reset();                              // 0927b #27: 조사기록 · 모니터링 · 검수 카메라 칸도 새로
    const [list, opt] = await Promise.all([api("/api/master/sites"), api("/api/master/options")]);
    window._siteRows = list;
    const types = (opt.grouped && opt.grouped.site_type) || ["탐방로", "비탐방로"];
    const miss = list.filter((s) => s.is_active && (s.pos_x == null || s.pos_y == null)).length;
    /* 0928(사용자 #3 · 03:09): 조사지점 추가 · 고치기 · 숨기기 · 삭제 모두 모든 계정(되돌리기 = 알림 띠 · Ctrl+Z) */
    const adm = true, ro = "";
    el.innerHTML = `<div class="chead"><h3>조사지점</h3><div class="right">
        <button type="button" class="btn primary" data-a="simp">조사지점 엑셀 등록</button>
        <button type="button" class="btn" onclick="addSiteRow()">＋ 지점 추가</button></div></div>
      <table class="t"><tr><th>지점 이름</th><th>대상지코드</th><th>대상지구분</th><th>위치 X (경도)</th><th>위치 Y (위도)</th><th>비고</th><th style="text-align:right">처리</th></tr>
      ${list.map((s) => `<tr class="${s.is_active ? "" : "off"}${s.is_active && (s.pos_x == null || s.pos_y == null) ? " alert" : ""}" data-site="${s.id}">
        <td><input class="nm" value="${esc(s.folder_name)}" onchange="editSite(${s.id},'folder_name',this.value)" style="width:120px;font-weight:600"${ro}></td>
        <td><input value="${esc(s.site_code || "")}" onchange="editSite(${s.id},'site_code',this.value)" style="width:110px;font-family:var(--mono)"${ro}></td>
        <td><select onchange="editSite(${s.id},'site_type',this.value)"${ro}>${types.map((t) => `<option ${s.site_type === t ? "selected" : ""}>${esc(t)}</option>`).join("")}</select></td>
        <td><input value="${s.pos_x ?? ""}" onchange="editSite(${s.id},'pos_x',this.value===''?null:+this.value)" style="width:96px;font-family:var(--mono)"${ro}></td>
        <td><input value="${s.pos_y ?? ""}" onchange="editSite(${s.id},'pos_y',this.value===''?null:+this.value)" style="width:96px;font-family:var(--mono)"${ro}></td>
        <td><input value="${esc(s.note || "")}" onchange="editSite(${s.id},'note',this.value)" style="width:120px"${ro}></td>
        <td style="text-align:right;white-space:nowrap">${adm ? `<button type="button" class="btn tiny" onclick="editSite(${s.id},'is_active',${s.is_active ? 0 : 1})">${s.is_active ? "숨기기" : "보이기"}</button>
          ` : ""}<button type="button" class="btn tiny" data-del="1" onclick="delSite(${s.id},'${ui.esc(s.folder_name)}')">삭제</button></td></tr>`).join("")
        || `<tr><td colspan="7" class="empty" style="padding:20px">등록된 지점이 없습니다.</td></tr>`}</table>
      ${miss ? `<div class="setnote warn">⚠ 위경도 미등록 지점 ${miss}곳. 해당 지점의 기록은 제출 양식의 위치 항목이 공란으로 출력됩니다.</div>` : ""}`;
    el.querySelector('[data-a="simp"]').onclick = siteImport;
  };
  async function siteImport() {                                                           // C-9 미리보기 → 적용(0927: 모든 계정 — 관리자가 아니면 새 지점만)
    const inp = document.createElement("input"); inp.type = "file"; inp.accept = ".xlsx,.xls,.csv";
    inp.onchange = async () => {
      const f = inp.files[0]; if (!f) return;
      const send = async (dry) => {
        const fd = new FormData(); fd.append("file", f); fd.append("dry_run", dry ? "true" : "false");
        const r = await fetch("/api/master/sites/import", { method: "POST", body: fd, credentials: "same-origin" });
        const j = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error((j.detail && (j.detail.message || j.detail)) || ("HTTP " + r.status));
        return j;
      };
      let pv; try { pv = await send(true); } catch (e) { return ui.error(e.message); }
      const li = pv.new.map((r) => `<li>＋ <b>${esc(r.folder_name)}</b> ${esc(r.site_code || "")} · ${r.pos_x ?? "—"}, ${r.pos_y ?? "—"}</li>`)
        .concat(pv.update.map((r) => `<li><b>${esc(r.folder_name)}</b> → ${Object.entries(r.changes).map(([k, c]) => `${esc(k)} ${esc(c.after)}`).join(" · ")}</li>`))
        .concat((pv.skipped || []).map((r) => `<li class="sub">— <b>${esc(r.folder_name)}</b> 건너뜀</li>`))
        .concat(pv.errors.map((r) => `<li style="color:var(--danger)">✕ ${r.line}줄 ${esc(r.folder_name)} — ${esc(r.errors.join(", "))}</li>`)).join("");
      const ok = await ui.dialog({ icon: "↑", title: "조사지점 엑셀 등록 — 미리보기", w: 560,
        html: `<p class="sub">${esc(f.name)}</p><div class="dlg-kv"><span>새 지점</span><b>${pv.new.length}</b><span>바뀔 지점</span><b>${pv.update.length}</b><span>오류</span><b>${pv.errors.length}</b><span>전체 행</span><b>${pv.rows}</b></div><ul class="dlg-l">${li}</ul>`,
        buttons: (!(pv.new.length + pv.update.length) || pv.errors.length) ? [{ label: "닫기", primary: true, value: false }]
          : [{ label: "취소", value: false }, { label: "적용", primary: true, value: true }] });
      if (!ok) return;
      try { const r = await send(false); if (r.undo_id) ui.pendUndo(r.undo_id, r.undo_label); ui.toast({ title: "조사지점을 등록했습니다", sub: `새 지점 ${pv.new.length} · 바뀐 지점 ${pv.update.length}` }); } catch (e) { return ui.error(e.message); }
      mtSites();
    };
    inp.click();
  }
  window.mtOptions = async function () {
    const d = await api("/api/master/options");
    const byKind = {};
    d.items.forEach((i) => (byKind[i.kind] = byKind[i.kind] || []).push(i));
    body().innerHTML = `<div class="grid3">${Object.entries(d.kinds).map(([k, label]) => `<div class="card"><div class="chead"><h3>${esc(label)}</h3></div>
      <table class="t"><tr><th>항목</th><th>순서</th><th>사용</th><th></th></tr>
      ${(byKind[k] || []).map((i) => `<tr class="${i.is_active ? "" : "off"}"><td><input value="${esc(i.value)}" style="width:120px" onchange="editOpt(${i.id},'value',this.value)"></td>
        <td><input type="number" value="${i.sort_order}" style="width:46px" onchange="editOpt(${i.id},'sort_order',+this.value)"></td>
        <td><input type="checkbox" ${i.is_active ? "checked" : ""} onchange="editOpt(${i.id},'is_active',this.checked?1:0)"></td>
        <td style="text-align:right"><button type="button" class="btn tiny" onclick="delOpt(${i.id},'${ui.esc(i.value)}')">삭제</button></td></tr>`).join("")}</table>
      <div class="cbody" style="display:flex;gap:6px;border-top:1px solid var(--line)"><input class="inp" id="op-${k}" placeholder="새 항목" style="width:120px"><button type="button" class="btn tiny" onclick="addOpt('${k}')">추가</button></div></div>`).join("")}</div>`;
  };
  window.mtOrg = async function () {
    const o = await api("/api/master/org");
    const keys = ["과제명", "사무소명", "대상지구분"];
    body().innerHTML = `<div class="card" style="max-width:560px"><div class="chead"><h3>기관 정보</h3><span class="sub">야장 엑셀의 고정 항목</span></div><div class="cbody">
      ${keys.map((k) => `<div class="crow"><span class="dl">${k}</span><input class="inp" id="og-${k}" value="${esc(o[k] || "")}" style="width:320px"${isAppr() ? "" : " disabled"}><span></span></div>`).join("")}
      <div style="display:flex;gap:6px;justify-content:flex-end;margin-top:8px"><span id="og-msg"></span><button type="button" class="btn primary" onclick="saveOrg()">저장</button></div></div></div>`;
  };

  /* ---- 19-1 디스플레이(내 계정에만 · 서버에 저장) ---- */
  const DS_DEF = () => JSON.parse(JSON.stringify(PREFS.DEF.display));
  function displayPage() {
    const d = SET.dd || (SET.dd = JSON.parse(JSON.stringify(PREFS.get("display"))));
    const sw = (on, k) => `<span class="switch" data-tog="${k}"><i class="track${on ? " on" : ""}"></i>${on ? "켬" : "끔"}</span>`;
    const seg = (opts, on, k) => `<span class="vseg">${opts.map((o, i) => `<span class="${i === on ? "on" : ""}" data-seg="${k}:${i}">${o}</span>`).join("")}</span>`;
    const row = (lab, ctl, note) => `<div class="dsrow"><span class="dl">${lab}</span><span class="dc">${ctl}</span>${note ? `<span class="dn">${note}</span>` : "<span></span>"}</div>`;
    const col = (n) => (d.colors || {})[n] || PREFS.defColor(n);
    const sps = (window._dsSp || []);
    const chips = sps.map((n) => `<span class="spc${SET.pick === n ? " on" : ""}" data-col="${esc(n)}"><i style="background:${col(n)}"></i>${esc(n)}</span>`).join("");
    const picker = SET.pick ? `<div class="cpick"><div class="cp-h"><b>${esc(SET.pick)}</b><span>박스 색</span><span class="x2" data-col="${esc(SET.pick)}">×</span></div>
      <div class="cpg">${PREFS.PAL.map((c) => `<i class="${c === col(SET.pick) ? "on" : ""}" style="background:${c}" data-pal="${c}"></i>`).join("")}</div><div class="cpn">붉은 계열은 확신 낮음 표시에만 씁니다.</div></div>` : "";
    const same = {}; sps.forEach((n) => { const c = col(n); same[c] = (same[c] || 0) + 1; });
    const dup = Object.values(same).some((x) => x > 1);
    const bw = [1, 2, 3][d.thick];
    const box = (sp, cf, x, y, w, h, pick) => `<div class="pvb${pick && d.pickHi ? " pick" : ""}" style="border-color:${col(sp)};border-width:${pick && d.pickHi ? bw + 1 : bw}px;left:${x}%;top:${y}%;width:${w}%;height:${h}%">
        ${d.label === 2 ? "" : `<span class="pvl"><span style="background:${col(sp)}">${esc(sp)}</span>${d.label === 0 ? `<b class="${d.lowRed && cf < 0.7 ? "lo" : ""}">${Math.round(cf * 100)}%</b>` : ""}</span>`}</div>`;
    const [s1, s2, s3] = [sps[0] || "고라니", sps[1] || "노루", sps[2] || "너구리"];
    const prev = `<div class="dsprev${d.font ? " fbig" : ""}"><div class="irbg${d.night ? ` nboost nb${d.nightLv}` : ""}"></div>
      ${d.box ? box(s1, 0.93, 22, 40, 20, 30, true) + box(s2, 0.64, 52, 46, 14, 20) + box(s3, 0.88, 74, 52, 11, 16) : ""}
      <div class="hud">${d.night ? '<span class="hudchip">야간 보정</span>' : ""}</div></div>
      <div class="dsfs" style="zoom:${d.font ? 1.15 : 1}"><b>검수 · 조사기록 · 모니터링</b><span class="m">2026-09-14 12:43 · ${esc(s1)} 1</span></div>`;   // 0928 #7: 글자 크기 미리보기
    body().innerHTML = `<div style="display:flex;gap:var(--gap);align-items:flex-start" class="ds5">
      <div style="flex:1.1;min-width:0;display:flex;flex-direction:column;gap:var(--gap)">
        <div class="card"><div class="chead"><h3>영상 보기</h3><span class="sub">내 계정에만 · 서버에 저장</span></div><div class="cbody">
          ${row("야간 영상 자동 보정", sw(d.night, "night") + seg(["약하게", "보통", "강하게"], d.nightLv, "nightLv"))}${row("박스 표시", sw(d.box, "box"))}
          ${row("박스 라벨", seg(["종 + 확신", "종만", "끔"], d.label, "label"))}${row("글자 크기", seg(["보통", "크게 (115%)"], d.font, "font"))}</div></div>
        <div class="card"><div class="chead"><h3>검출 박스</h3></div><div class="cbody">
          ${row("박스 굵기", seg(["얇게", "보통", "굵게"], d.thick, "thick"))}${row("고른 박스 강조", sw(d.pickHi, "pickHi"))}
          ${row("확신 낮음 표시", sw(d.lowRed, "lowRed"), '70% 미만이면 확신 숫자를 <b style="color:var(--danger)">붉게</b>')}</div></div>
        <div class="card" style="position:relative"><div class="chead"><h3>종별 박스 색</h3><div class="right">${dup ? '<span class="sub" style="color:var(--warn)">같은 색을 쓰는 종이 있습니다</span>' : ""}<span class="linkb" data-a="colreset">기본 설정으로</span></div></div>
          <div class="cbody"><div class="spcs">${chips}</div>${picker}</div></div></div>
      <div style="flex:1;min-width:0;display:flex;flex-direction:column;gap:var(--gap)">
        <div class="card"><div class="chead"><h3>미리보기</h3></div><div class="cbody">${prev}</div></div>
        <div style="display:flex;gap:6px;justify-content:flex-end"><button type="button" class="btn ghost" data-a="dsreset">처음 값으로</button><button type="button" class="btn primary" data-a="dssave">저장</button></div></div></div>`;
    if (!window._dsSp) DETAIL.species().then((L) => { window._dsSp = L.mam.concat(L.bird); if (SET.page === "display") displayPage(); });
    body().querySelector(".ds5").onclick = async (e) => {
      const t = e.target.closest("[data-tog]"), s = e.target.closest("[data-seg]"), c = e.target.closest("[data-col]"),
            pl = e.target.closest("[data-pal]"), a = e.target.closest("[data-a]");
      if (t) { d[t.dataset.tog] = !d[t.dataset.tog]; return displayPage(); }                             // C-12 · C-13 · C-14
      if (s) { const [k, i] = s.dataset.seg.split(":"); d[k] = +i; return displayPage(); }
      if (pl) { d.colors = { ...(d.colors || {}), [SET.pick]: pl.dataset.pal }; SET.pick = null; return displayPage(); }   // C-15
      if (c) { SET.pick = SET.pick === c.dataset.col ? null : c.dataset.col; return displayPage(); }
      if (!a) return;
      if (a.dataset.a === "colreset") { d.colors = {}; return displayPage(); }                          // C-16
      if (a.dataset.a === "dsreset") { SET.dd = DS_DEF(); return displayPage(); }                       // C-17
      if (a.dataset.a === "dssave") {                                                                   // C-18 — 열린 검수 화면에 바로
        const prev = JSON.parse(JSON.stringify(PREFS.get("display")));
        try {
          await PREFS.save("display", d);
          SET.dd = JSON.parse(JSON.stringify(PREFS.get("display")));
          ui.toast({ title: "디스플레이 설정을 저장했습니다", sub: "내 계정에만 · 어느 PC에서 로그인해도 같게",
            acts: [{ label: "되돌리기", fn: async () => { await PREFS.save("display", prev); SET.dd = null; if (SET.page === "display" && document.querySelector(".set5")) displayPage(); } }] });
          displayPage();
        } catch (err) { ui.error(err.message); }
      }
    };
  }

  /* ---- 저장 › 원본 영상 정리(0927 #21) — 내 계정. 폴더를 올릴 때 「사용」을 고른 업로드만, 확정할 때마다 올린 PC에서 ---- */
  const ORG_FOLDERS = [["{종}", "종별 폴더"], ["{분류}\\{종}", "분류 › 종"], ["{카메라}\\{종}", "카메라 › 종"]];
  const ORG_TOK = [["{지역}", "무등"], ["{카메라}", "평두메3"], ["{분류}", "포유류"], ["{종}", "고라니"], ["{날짜}", "20260914"], ["{시각}", "1243"], ["{원래 이름}", "IMG_0412"]];
  let orgTm = null;
  async function organizePage() {
    const saved = PREFS.get("organize");
    const d = SET.od || (SET.od = { ...saved });
    const dirty = ["fmt", "folder", "region"].some((k) => d[k] !== saved[k]);
    body().innerHTML = `<div style="display:flex;flex-direction:column;gap:var(--gap);max-width:900px" class="org5">
      <div class="card"><div class="chead"><h3>원본 영상 정리</h3><span class="sub">내 계정</span></div><div class="cbody orgset">
        <div class="field"><label>이름 형식</label><input class="inp mono" style="flex:1" value="${esc(d.fmt)}" data-o="fmt"></div>
        <div class="field"><label></label><div class="orgtok">${ORG_TOK.map(([t, x]) => `<span class="chip" data-tok="${esc(t)}">${esc(t)} <i>${esc(x)}</i></span>`).join("")}</div></div>
        <div class="field"><label>폴더</label><span class="vseg">${ORG_FOLDERS.map(([k, l]) => `<span class="${d.folder === k ? "on" : ""}" data-fold="${esc(k)}">${esc(l)}</span>`).join("")}</span></div>
        <div class="field"><label>{지역}</label><input class="inp" style="width:120px" value="${esc(d.region)}" data-o="region"></div>
      </div></div>
      <div class="card"><div class="chead"><h3>미리보기</h3><span class="sub org-err" style="color:var(--danger)"></span></div>
        <table class="t nw orgpv"><thead><tr><th>원래 이름</th><th>확정 결과</th><th>정리 뒤</th></tr></thead><tbody><tr><td colspan="3" class="sub">불러오는 중…</td></tr></tbody></table></div>
      <div style="display:flex;gap:6px;justify-content:flex-end"><button type="button" class="btn ghost" data-a="orgdef">처음 값으로</button><button type="button" class="btn primary" data-a="orgsave"${dirty ? "" : " disabled"}>저장</button></div></div>`;
    const box = body().querySelector(".org5");
    const preview = async () => {
      try {
        const r = await api("/api/organize/preview?" + new URLSearchParams({ fmt: d.fmt, folder: d.folder, region: d.region }));
        box.querySelector(".orgpv tbody").innerHTML = r.examples.map((x) => `<tr><td class="mono">${esc(x.orig)}</td><td>${esc(x.result)}</td><td class="mono"><b>${esc(x.dir)}\\</b>${esc(x.name)}</td></tr>`).join("");
        box.querySelector(".org-err").textContent = "";
        box.querySelector("[data-a=orgsave]").disabled = !["fmt", "folder", "region"].some((k) => d[k] !== PREFS.get("organize")[k]);
      } catch (e) { box.querySelector(".org-err").textContent = e.message; box.querySelector("[data-a=orgsave]").disabled = true; }
    };
    preview();
    box.oninput = (e) => { const k = e.target.dataset.o; if (!k) return; d[k] = e.target.value; clearTimeout(orgTm); orgTm = setTimeout(preview, 250); };
    box.onclick = async (e) => {
      const t = e.target.closest("[data-tok]"), f = e.target.closest("[data-fold]"), a = e.target.closest("[data-a]");
      if (t) { d.fmt = d.fmt + (d.fmt && !/_$/.test(d.fmt) ? "_" : "") + t.dataset.tok; return organizePage(); }
      if (f) { d.folder = f.dataset.fold; return organizePage(); }
      if (!a) return;
      if (a.dataset.a === "orgdef") { SET.od = { ...PREFS.DEF.organize }; return organizePage(); }
      if (a.dataset.a === "orgsave") {
        const prev = { ...PREFS.get("organize") };
        try {
          await PREFS.save("organize", { fmt: d.fmt, folder: d.folder, region: d.region });
          SET.od = null;
          ui.toast({ title: "원본 영상 이름 형식을 저장했습니다", sub: "다음 정리부터 · 내 계정에만",
            acts: [{ label: "되돌리기", fn: async () => { await PREFS.save("organize", prev); if (SET.page === "organize" && document.querySelector(".set5")) organizePage(); } }] });
          organizePage();
        } catch (err) { ui.error(err.message); }
      }
    };
  }

  /* ---- 운영 › 베스트 컷(A급 기준 — 결정 48, 변경은 작업자 (승인)) ---- */
  async function bestPage() {
    const [c, b] = await Promise.all([api("/api/best/criteria"), api("/api/best?half=all&limit=1")]);
    const ed = isAppr(), dis = ed ? "" : " disabled";
    const chk = (k, lab, on) => `<label class="chk"><input type="checkbox" data-k="${k}"${on ? " checked" : ""}${dis}> ${lab}</label>`;
    const num = (k, v, step, unit, note) => `<div class="crow"><span class="dl">${k[1]}</span><span><input class="inp m" type="number" data-n="${k[0]}" value="${v}" step="${step}" min="0"${dis}> ${unit}</span><span class="dn">${note}</span></div>`;
    body().innerHTML = `<div class="card" style="max-width:780px" id="bc5"><div class="chead"><h3>베스트 컷</h3><span class="sub">A급 영상 전부 · 개수 제한 없음</span>
        <div class="right"><span class="sub">${c.updated_at ? `${esc(c.updated_by || "")} · ${esc(c.updated_at.replace("T", " ").slice(0, 16))} 변경` : "가안 기준"}</span></div></div>
      <div class="cbody">
        <div class="crow"><span class="dl">대상</span><span>${chk("I", "멸종위기 I급", c.grades.includes("I"))}${chk("II", "멸종위기 II급", c.grades.includes("II"))}${chk("natmon", "천연기념물", c.natmon)}${chk("observe", "관찰종 포함", c.observe)}</span><span class="dn">확정 기록 · 세부 종 기준</span></div>
        ${num(["min_vconf", "AI 확신 (영상)"], Math.round(c.min_vconf * 100), 1, "% 이상", "영상 전체 AI 판정 확신")}
        ${num(["min_conf", "AI 확신 (박스)"], Math.round(c.min_conf * 100), 1, "% 이상", "그 종 박스 중 가장 높은 확신")}
        <div class="crow"><span class="dl">낮 영상</span><span>${chk("day_only", "낮 영상만", c.day_only)}</span><span class="dn">판독 때 잰 채도 15 이상</span></div>
        ${num(["min_secs", "동물 등장"], c.min_secs, 1, "초 이상", "그 종 박스가 있는 프레임 수(1초 1장)")}
        ${num(["min_vsharp", "선명도 (화면)"], c.min_vsharp, 10, "이상", "대표 프레임 전체 라플라시안 분산(짧은 변 480px)")}
        ${num(["min_sharp", "선명도 (개체)"], c.min_sharp, 10, "이상", "박스 영역 라플라시안 분산(짧은 변 160px)")}
        ${num(["min_short", "개체 크기"], Math.round(c.min_short * 100), 1, "% 이상", "박스 짧은 변 ÷ 화면 짧은 변")}
        <div class="crow"><span class="dl">가장자리에 잘린 개체</span><span>${chk("no_edge", "빼기", c.no_edge)}</span><span class="dn">박스가 화면 가장자리(1%)에 닿으면</span></div>
        <div class="crow"><span class="dl">지금</span><span class="m"><b>${nf(b.total)}</b>편 A급 · 법정보호종 확정 ${nf(b.candidates)}편 · 뺀 영상 ${nf(b.excluded)}편${b.pending ? ` · 계산 중 ${nf(b.pending)}편` : ""}</span><span></span></div>
        <div style="display:flex;gap:6px;justify-content:flex-end;margin-top:10px">${ed ? '<button type="button" class="btn ghost" data-a="def">가안으로</button><button type="button" class="btn primary" data-a="save">저장</button>' : '<span class="sub">기준은 작업자 (승인)만 바꿀 수 있습니다.</span>'}</div>
      </div></div>`;
    const card = document.getElementById("bc5");
    card.onclick = async (e) => {
      const a = e.target.closest("[data-a]"); if (!a) return;
      let v;
      if (a.dataset.a === "def") v = { ...c.default };
      else {
        const q = (k) => card.querySelector(`[data-k="${k}"]`).checked, n = (k) => +card.querySelector(`[data-n="${k}"]`).value;
        v = { grades: ["I", "II"].filter(q), natmon: q("natmon"), observe: q("observe"), no_edge: q("no_edge"),
              min_conf: n("min_conf") / 100, min_sharp: n("min_sharp"), min_short: n("min_short") / 100,
              min_vconf: n("min_vconf") / 100, day_only: q("day_only"), min_secs: n("min_secs"), min_vsharp: n("min_vsharp") };
      }
      if (!await ui.confirm({ tone: "warn", title: "베스트 컷 기준을 바꿀까요?", ok: "변경", html: "<p>모든 계정의 홈 · 베스트 컷에 함께 쓰입니다. 영상 · 조사기록은 바뀌지 않습니다.</p>" })) return;
      try { await api("/api/best/criteria", { method: "PUT", body: JSON.stringify(v) }); ui.toast({ title: "베스트 컷 기준을 바꿨습니다" }); bestPage(); }
      catch (err) { ui.error(err.message); }
    };
  }

  /* ---- 운영 › 기록(최근 변경 50건) ---- */
  async function logPage() {
    const d = await api("/api/changes?limit=50");
    body().innerHTML = `<div class="card" style="display:flex;flex-direction:column;min-height:0;flex:1"><div class="chead"><h3>기록</h3><span class="sub">최근 변경 50건</span></div>
      <div style="overflow:auto;flex:1"><table class="t"><tr><th>일시</th><th>누가</th><th>영상</th><th>변경</th></tr>
      ${d.items.map((l) => `<tr${l.undone_at ? ' class="off"' : ""}><td class="mono">${esc((l.at || "").replace("T", " ").slice(0, 16))}</td><td>${esc(l.actor || "")}</td><td class="mono">${esc(l.filename || "")}</td><td>${esc(l.text || "")}${l.undone_at ? " (되돌림)" : ""}</td></tr>`).join("")
        || '<tr><td colspan="4" class="empty" style="padding:20px">변경 기록이 없습니다.</td></tr>'}</table></div></div>`;
  }

  /* ---- 읽기 전용 칸(판독 서버 · 프레임 · 자동 처리 · 저장 · 촬영일시 · 백업 · 사용자 · 프로그램 정보) ---- */
  async function infoPage(p) {
    const i = SET.info = await api("/api/settings/info");
    const card = (t, inner) => `<div class="card" style="max-width:640px"><div class="chead"><h3>${t}</h3></div><div class="cbody">${inner}</div></div>`;
    const fm = (k, v) => `<div class="fm"><span>${k}</span><b class="t">${v}</b></div>`;
    const MODE = { server: "서버(GPU PC)", agent: "올리기 도구", local: "이 PC" };
    let h = "";
    if (p === "server") {
      const q = i.server.queue || {};
      h = card("판독 서버", fm("구성", esc(MODE[i.server.mode] || i.server.mode)) + fm("판독 작업자", nf(i.server.workers) + "개") +
        fm("판독 대기", `${nf(q.queued || 0)}편${q.running ? ` · 판독 중 ${nf(q.running)}` : ""}${q.failed ? ` · 실패 ${nf(q.failed)}` : ""}`) +
        fm("AI", esc(i.server.ai_version)) + fm("운영 시간", esc(i.server.hours)));
    } else if (p === "frames") {
      h = card("프레임 추출 기본값", fm("추출 간격", `초당 ${esc(i.frames.fps_sample)}프레임`) + fm("화질", `JPEG q${i.frames.jpeg_q}`) + fm("사진", esc(i.frames.photo)) +
        fm("밤낮 판정", `프레임 채도 중앙값 ${i.frames.night_sat} 미만이면 야간`));
    } else if (p === "batchrule") {
      const b = i.batchrule;
      h = card("자동 처리 기준", fm("최소 AI 확신", Math.round(b.min_conf * 100) + "%") + fm("빈영상", b.include_empty ? "포함" : "미포함") +
        fm("포유류", (b.include_mammal ? "포함" : "미포함") + " (자동 처리 창에서 바꿀 수 있음)") + fm("법정보호종", esc(b.protected)));
    } else if (p === "storage") {
      h = card("저장 경로 · 서버 저장", fm("프레임 보관소", esc(i.storage.archive || "—")) + fm("보관한 영상", nf(i.storage.archived_videos) + "편") +
        fm("원본 영상", esc(i.storage.originals)) + fm("검수 저장", "확정할 때마다 바로 서버에"));
    } else if (p === "shotrule") {
      h = card("촬영일시 추출 규칙", `<ol class="olist">${i.shotrule.map((x) => `<li>${esc(x)}</li>`).join("")}</ol><p class="sub" style="font-size:11px;margin:6px 0 0">파일 이름의 날짜는 쓰지 않고, 파일 번호 순서만 촬영 순서와 대조합니다.</p>`);
    } else if (p === "backup") {
      const b = i.backup;
      h = card("백업 · 정리", fm("마지막 백업", b ? esc(b.at.replace("T", " ").slice(0, 16)) : "없음") + (b ? fm("파일", esc(b.name)) + fm("백업 수", nf(b.count) + "개") : "") +
        '<p class="sub" style="font-size:11px;margin:6px 0 0">종 이름 변경 · 조사지점 엑셀 · 표준 목록 새 버전처럼 되돌릴 수 없는 변경 직전에 자동으로 백업합니다.</p>');
    } else if (p === "users") {
      h = `<div class="card"><div class="chead"><h3>사용자</h3><span class="sub">배포 계정 2개 + 개발자</span></div><table class="t"><tr><th>이름</th><th>아이디</th><th>권한</th><th>마지막 로그인</th></tr>
        ${i.users.map((u) => `<tr class="${u.active ? "" : "off"}"><td><b style="color:var(--ink)">${esc(u.name)}</b></td><td class="mono">${esc(u.username)}</td><td>${esc(u.role_label)}</td><td class="mono">${esc((u.last_login || "—").replace("T", " ").slice(0, 16))}</td></tr>`).join("")}</table></div>`;
    } else {
      h = card("프로그램 정보", fm("이름", esc(i.about.name)) + fm("버전", esc(i.about.version)) + fm("구성", esc(MODE[i.about.mode] || i.about.mode)) +
        fm("화면 기준", esc(i.about.ui)) + fm("종 목록 기준", esc(i.about.ksl || "—")));
    }
    body().innerHTML = h;
  }

  /* ================================================================ 20 마이페이지 */
  const ME5 = { period: "all", cap: null };
  const MP = [["all", "전체 기간"], ["year", "올해"], ["3m", "최근 3개월"]];
  window.viewProfile = async function () {
    let a, info;
    try { [a, info] = await Promise.all([api("/api/me/activity?period=" + ME5.period), api("/api/settings/info").catch(() => null)]); }
    catch (e) { ui.error(e.message); return; }
    const t = a.tiles || {};
    const me = info && info.users.find((u) => u.username === ME.username);
    const hmm = (m) => `${Math.floor((m || 0) / 60)}:${pad2(Math.round((m || 0) % 60))}`;
    const work = (a.sessions || []).map((s, i) => `<tr class="clk" data-s="${i}"><td><b style="color:var(--ink)">${esc(s.label)}</b></td><td class="mono">${esc(s.date.slice(5))}</td>
        <td class="mono">${esc(s.start)} → ${esc(s.end)}</td><td class="mono">${hmm(s.minutes)}</td><td class="num">${nf(s.videos)}</td><td class="num">${nf(s.hold)}</td><td class="num">${s.per_hour == null ? "—" : nf(s.per_hour)}</td></tr>`).join("")
      || '<tr><td colspan="7" class="empty" style="padding:30px">이 기간에 검수한 영상이 없습니다.</td></tr>';
    const keys = [["fprev"], ["fnext"], ["vprev"], ["vnext"], ["confirm"], ["hold"], ["next"], ["draw"], ["edit"], [null, "이전/다음 프레임(늘 됨)", "← →"], [null, "재생·정지", "Space"], [null, "되돌리기", "Ctrl + Z"], [null, "엑셀 저장", "Ctrl + S"]]
      .map(([id, lab, fixed]) => `<tr><td>${esc(id ? PREFS.KEY_LABEL[id] : lab)}</td><td style="text-align:right">${id
        ? `<span class="kbd clk${ME5.cap === id ? " cap" : ""}" data-key="${id}">${ME5.cap === id ? "키를 누르세요" : esc(PREFS.keyLabel(id))}</span>`
        : `<span class="kbd">${fixed}</span>`}</td></tr>`).join("");
    $v().innerHTML = `<div class="pg5 me5">
      <div class="p5-tbar"><h1>마이페이지</h1><div class="right"><button type="button" class="btn" data-a="logout">로그아웃</button></div></div>
      <div class="p5-body">
        <div class="grid3"><div class="card"><div class="chead"><h3>내 계정</h3></div><div class="cbody">
            <div class="fm"><span>이름</span><b class="t">${esc(ME.display_name)}</b></div><div class="fm"><span>아이디</span><b>${esc(ME.username || "")}</b></div>
            <div class="fm"><span>권한</span><b class="t">${esc(ME.role_label || ME.role)}</b></div><div class="fm"><span>소속</span><b class="t">${esc(ME.title || "무등산 센터")}</b></div>
            <div class="fm"><span>이번 로그인</span><b>${esc(me && me.last_login ? me.last_login.replace("T", " ").slice(5, 16) : "—")}</b></div>
            <div style="display:flex;gap:6px;margin-top:10px"><button type="button" class="btn" data-a="name">${ME.role === "admin" ? "이름 변경" : "이름 변경 요청"}</button><button type="button" class="btn" data-a="pw">비밀번호 변경</button></div></div></div>
          <div class="card" style="grid-column:span 2"><div class="chead"><h3>작업 실적</h3><div class="right">${selH(MP, ME5.period, "me-per")}<span class="linkb" data-a="stats">상세 통계 →</span></div></div>
            <div class="cbody"><div class="tiles" style="grid-template-columns:repeat(5,1fr)">${tile({ k: "검수 영상", v: nf(t.reviewed), u: "편" })}${tile({ k: "등재 기록", v: nf(t.obs_rows), u: "행" })}
              ${tile({ k: "보류 처리", v: nf(t.holds), u: "편", d: `미해결 ${nf(t.holds_open)}` })}${tile({ k: "시간당 처리", v: t.per_hour == null ? "—" : nf(t.per_hour), u: "편" })}
              ${tile({ k: "총 작업시간", v: hmm(t.work_minutes), d: MP.find((x) => x[0] === ME5.period)[1] })}</div></div></div></div>
        <div class="grid2" style="flex:1;min-height:0"><div class="card" style="display:flex;flex-direction:column;min-height:0"><div class="chead"><h3>작업 내역</h3><span class="sub">촬영 기간 · 카메라 기준 · 내 동작 사이 30분 넘게 쉬면 새 줄</span></div>
            <div style="overflow:auto;flex:1"><table class="t"><tr><th>검수한 영상</th><th>날짜</th><th>시작 → 완료</th><th>소요 시간</th><th style="text-align:right">검수</th><th style="text-align:right">보류</th><th style="text-align:right">시간당</th></tr>${work}</table></div>
            <div class="cbody" style="margin-top:auto;border-top:1px solid var(--line)"><div class="eyeb" style="margin-bottom:5px">달마다 검수 영상</div>${spark(a.monthly_reviewed || [])}</div></div>
          <div class="card"><div class="chead"><h3>단축키</h3><span class="sub">내 계정에 저장</span><div class="right"><button type="button" class="btn tiny" data-a="keyreset">기본값 복원</button></div></div>
            <table class="t"><tr><th>기능</th><th style="text-align:right">키</th></tr>${keys}</table></div></div>
      </div></div>`;
    const root = document.querySelector(".me5");
    root.querySelector(".me-per").onchange = (e) => { ME5.period = e.target.value; viewProfile(); };            // P-4
    root.onclick = async (e) => {
      const s = e.target.closest("[data-s]"), k = e.target.closest("[data-key]"), b = e.target.closest("[data-a]");
      if (s) {                                                                                                  // P-5
        const f = (a.sessions[+s.dataset.s] || {}).filter || {};
        return navigate("review", { status: "confirmed", ...(f.from ? { from: f.from.slice(0, 7), to: (f.to || f.from).slice(0, 7) } : {}), ...(f.camera && f.camera.length ? { camera: f.camera.join(",") } : {}) });
      }
      if (k) return capture(k.dataset.key);                                                                    // P-6
      if (!b) return;
      const x = b.dataset.a;
      if (x === "logout") return document.getElementById("logout-btn").click();                                // P-1
      if (x === "pw") return openPwChange(false);                                                              // P-3
      if (x === "stats") return navigate("monitor", { row: "confirmer", col: "none", group: "all", range: "all" });   // P-7
      if (x === "keyreset") { try { await PREFS.reset("keys"); ui.toast({ title: "단축키를 기본값으로 되돌렸습니다" }); } catch (err) { ui.error(err.message); } return viewProfile(); }   // P-8
      if (x === "name") {                                                                                      // P-2
        const n = await ui.prompt({ title: ME.role === "admin" ? "이름 변경" : "이름 변경 요청", text: ME.role === "admin" ? "" : "관리자 승인을 거쳐 바뀝니다." }, ME.display_name);
        const name = (n || "").trim(); if (!name || name === ME.display_name) return;
        try {
          if (ME.role === "admin") { await api("/api/me/name", { method: "PATCH", body: JSON.stringify({ display_name: name }) }); ME.display_name = name; paintUser(); ui.toast({ title: "이름을 바꿨습니다" }); }
          else { await api("/api/me/name-request", { method: "POST", body: JSON.stringify({ display_name: name }) }); ui.toast({ title: "이름 변경을 요청했습니다", sub: "관리자 승인 뒤 바뀝니다" }); }
        } catch (err) { ui.error(err.message); }
        return viewProfile();
      }
    };
  };
  function capture(id) {
    ME5.cap = id; viewProfile();
    const h = async (e) => {
      if (["Shift", "Control", "Alt", "Meta", "CapsLock", "HangulMode", "Process"].includes(e.key)) return;
      e.preventDefault(); e.stopPropagation(); removeEventListener("keydown", h, true);
      ME5.cap = null;
      if (e.key === "Escape") return viewProfile();
      const key = e.key === "Enter" ? "Enter" : /^Key[A-Z]$/.test(e.code) ? e.code.slice(3) : /^Digit\d$/.test(e.code) ? e.code.slice(5) : null;
      if (!key) { ui.toast({ tone: "warn", title: "쓸 수 없는 키입니다", sub: "글자 · 숫자 · Enter" }); return viewProfile(); }
      try { await PREFS.save("keys", { [id]: key }); ui.toast({ title: "단축키를 바꿨습니다", sub: `${PREFS.KEY_LABEL[id]} → ${key} · 내 계정에 저장` }); }
      catch (err) { ui.toast({ tone: "warn", title: err.message }); }
      viewProfile();
    };
    addEventListener("keydown", h, true);
  }
  function spark(rows) {
    if (!rows.length) return '<div class="sub" style="font-size:11px">기록 없음</div>';
    const w = 300, h = 34, v = rows.map((r) => r.count), mx = Math.max(1, ...v);
    const X = (i) => (v.length === 1 ? w / 2 : 2 + i * (w - 4) / (v.length - 1)), Y = (n) => h - 3 - n / mx * (h - 8);
    return `<svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" aria-label="달마다 검수 영상"><path d="${v.map((n, i) => (i ? "L" : "M") + X(i).toFixed(1) + " " + Y(n).toFixed(1)).join(" ")}" fill="none" stroke="#1E4632" stroke-width="1.6"></path>
      <circle cx="${X(v.length - 1).toFixed(1)}" cy="${Y(v[v.length - 1]).toFixed(1)}" r="2.6" fill="#1E4632"></circle>${rows.map((r, i) => `<title>${esc(r.month)} ${r.count}편</title>`).join("")}</svg>`;
  }
})();
