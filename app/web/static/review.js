/* S5c: 05 개별 검수 · 05-1 목록 정렬 · 05-2 박스 그리기 — 0924 목업 screenReviewOne · rvRail.
   조건 주소: #review?status · camera · from · to · species · protected · low_conf · mammal · q · how · upload_id · batch_id · sort · id
   API(S4 · S3): GET /api/videos · GET /api/videos/{id} · GET /api/videos/{id}/frames/{i}.jpg · PATCH /api/videos/{id}/review ·
   PATCH /api/videos/{id}/shot · PATCH · DELETE /api/detections/{id} · POST /api/videos/{id}/detections · POST /api/me/last-review. 새 API 없음.
   0927: 종 창 하나(박스 왼쪽 클릭 · 최종 결과 종 칸 — KSL.pickSpecies) · 박스 오른쪽 클릭 = 세부 종 · 상위 분류군을 고르면 세부 종 창을 이어서 ·
   세부 종을 안 고르고 확정하면 경고 · 영상은 동물이 처음 보이는 프레임부터 · 박스 라벨은 세부 종 이름 */
(function () {
  const esc = (s) => ui.esc(s == null ? "" : String(s));
  const nf = (n) => Number(n || 0).toLocaleString("ko-KR");
  const EMPTY = "빈영상";
  const R = (window.REVIEW1 = { p: {}, items: [], fold: new Set(), speed: 1 });
  const SORTS = [["species", "종", "기본"], ["shot", "오래된 것부터"], ["shot_desc", "최근 것부터"],
                 ["conf", "AI 확신 낮은 것부터"], ["camera", "카메라"], ["name", "파일 이름"], ["grade", "보호 등급 높은 것부터"]];
  const SERVER_SORT = { species: "shot", shot: "shot", shot_desc: "shot", conf: "conf", camera: "shot", name: "name", grade: "grade" };
  const COND = ["status", "camera", "from", "to", "species", "protected", "low_conf", "mammal", "q", "how", "upload_id", "batch_id"];
  const STATUS = [["", "전체"], ["pending", "검수 필요"], ["confirmed", "검수 완료"], ["hold", "보류"]];
  const REASONS = [["quality", "화질 불량"], ["partial", "일부만 촬영됨"], ["count", "개체수 판정 어려움"], ["other", "메모 없음"]];
  const WD = "일월화수목금토";
  const $v = () => document.getElementById("view");
  const col = (sp) => PREFS.color(sp);                             // S5e: 종별 박스 색 = 19-1 디스플레이(계정별 서버 저장)
  /* S5e: 보기 설정(야간 보정 · 박스 · 라벨) = 19-1 디스플레이 값 그대로 — 여기서 바꾸면 계정 설정도 바뀐다.
     정렬(05-1)도 계정에 저장(PREFS review.sort). 브라우저 저장소는 쓰지 않는다 */
  Object.defineProperty(R, "view", { get() { const d = PREFS.get("display"); return { night: d.night, box: d.box, label: d.label !== 2 }; } });
  const K = (id) => PREFS.keyLabel(id);

  /* ---------------------------------------------------------------- 목록 */
  function primary(it) {
    const f = (it.final || [])[0];
    if (f) return { sp: f.species, n: f.count };
    const sp = (it.ai || {}).species || EMPTY;
    return { sp, n: sp === EMPTY ? 0 : (((it.ai || {}).counts || {})[sp] || 1) };
  }
  function fieldOf(sp) {
    const L = R.sp || { mam: [], bird: [] };
    return L.mam.includes(sp) ? "포유류" : L.bird.includes(sp) ? "조류" : sp === EMPTY ? EMPTY : "기타";
  }

  async function viewReviewOne(p) {
    p = { ...(p || {}) };
    if (p.upload && !p.upload_id) { p.upload_id = p.upload; delete p.upload; }
    if (p.id && !COND.some((k) => p[k] != null)) {              // #video?id=N · #review?id=N — 그 영상이 든 카메라 · 달
      try {
        const v = await api(`/api/videos/${p.id}`);
        if (v.camera_id != null) p.camera = v.camera_id;
        if (v.shot_at) { p.from = p.to = v.shot_at.slice(0, 7); }
      } catch (e) {}
    }
    if (!COND.some((k) => p[k] != null) && !p.id) p.status = "pending";   // 메뉴로 들어오면 검수 필요만
    R.p = p;
    const saved = PREFS.get("review").sort;
    R.sort = SERVER_SORT[p.sort] ? p.sort : (SERVER_SORT[saved] ? saved : "species");
    R.sp = await DETAIL.species();
    R.cams = await activeSites();                                            // 0927b #27: 새로 등록한 조사지점도
    const want = p.id ? +p.id : (R.cur || null);
    R.cur = null; R.v = null;
    $v().innerHTML = shellH();
    bindShell();
    await loadList(want);
  }
  window.viewReviewOne = viewReviewOne;

  async function loadList(want) {
    const q = { sort: SERVER_SORT[R.sort] };
    for (const k of COND) if (R.p[k] != null && R.p[k] !== "" && k !== "mammal") q[k] = R.p[k];
    const tok = (R.tok = (R.tok || 0) + 1);
    let d;
    try { d = await apiAll("/api/videos", q, 20000, () => tok !== R.tok); } catch (e) { ui.error(e.message); return; }
    if (!d || tok !== R.tok) return;                       // 불러오는 사이 조건이 바뀜
    let items = d.items;
    if (R.p.mammal) items = items.filter((it) => fieldOf(primary(it).sp) === "포유류");
    if (R.sort === "shot_desc") items = items.slice().reverse();
    R.items = items; R.total = d.total; R.counts = d.counts || {};
    R.byId = new Map(items.map((it) => [it.id, it]));
    buildGroups();
    renderRail();
    renderBar();
    const first = (want && R.byId.has(want)) ? want : (R.order.find((id) => R.byId.get(id).status === "pending") || R.order[0]);
    if (first) await openVideo(first); else renderEmpty();
  }
  R.reload = () => loadList(R.cur);

  function buildGroups() {
    const g = new Map();
    const keyOf = {
      species: (it) => primary(it).sp,
      shot: (it) => (it.shot_at || "").slice(0, 10) || "",
      shot_desc: (it) => (it.shot_at || "").slice(0, 10) || "",
      camera: (it) => it.camera || "",
    }[R.sort] || (() => null);
    R.items.forEach((it) => { const k = keyOf(it); if (!g.has(k)) g.set(k, []); g.get(k).push(it); });
    let groups = [...g.entries()];
    if (R.sort === "species") groups.sort((a, b) => (a[0] === EMPTY) - (b[0] === EMPTY) || b[1].length - a[1].length);
    if (R.sort === "camera") groups.sort((a, b) => (a[0] === "") - (b[0] === "") || a[0].localeCompare(b[0], "ko"));
    R.groups = groups;
    R.order = groups.flatMap(([k, list]) => list.map((it) => it.id));
  }
  function groupLabel(k) {
    if (R.sort === "species") return k;
    if (R.sort === "camera") return k || "카메라 미지정";
    if (!k) return "촬영일 없음";
    const d = new Date(k + "T00:00:00");
    return `${k.slice(5)} (${WD[d.getDay()]}) 촬영`;
  }

  /* ---------------------------------------------------------------- 틀 */
  function shellH() {
    return `<div class="rv5" id="rv5">
      <div class="rv5-bar"></div>
      <div class="rv5-work">
        <aside class="rv5-rail"><div class="rv5-flt"></div><div class="rv5-tree"></div><div class="rv5-stat"></div></aside>
        <section class="rv5-main"><div class="placeholder">불러오는 중…</div></section>
      </div>
      <div class="rv5-dock"></div>
      <div class="rv5-keys"><span class="pill ok">실시간 저장</span><div class="right">
        <span><i class="kbd">${esc(K("fprev"))}</i><i class="kbd">${esc(K("fnext"))}</i> 프레임</span><span><i class="kbd">${esc(K("vprev"))}</i><i class="kbd">${esc(K("vnext"))}</i> 이전 · 다음 영상</span><span><i class="kbd">Space</i> 재생</span>
        <span><i class="kbd">${esc(K("confirm"))}</i> 확인</span><span><i class="kbd">${esc(K("hold"))}</i> 보류</span><span><i class="kbd">${esc(K("next"))}</i> 다음 검수대상</span>
        <span><i class="kbd">${esc(K("draw"))}</i> 박스 그리기</span><span><i class="kbd">박스 우클릭</i> 세부 종</span><span><i class="kbd">Ctrl+Z</i> 되돌리기</span></div></div>
    </div>`;
  }

  function renderBar() {
    const b = document.querySelector(".rv5-bar"); if (!b) return;
    const auto = R.counts.auto || 0;
    b.innerHTML = `${window.REVIEW_TABS ? REVIEW_TABS("review") : ""}
      <button type="button" class="tool" data-a="next">▲ 다음 검수대상</button>
      <button type="button" class="tool" data-a="batch">자동 처리${auto ? ` <i class="tb2">${nf(auto)}</i>` : ""}</button>
      <span class="tsep"></span>
      <button type="button" class="btn primary" data-a="ok"${R.v ? "" : " disabled"}>✓ 확인 (${esc(K("confirm"))})</button>
      <button type="button" class="btn warnb" data-a="hold"${R.v ? "" : " disabled"}>보류 (${esc(K("hold"))})</button>
      <div class="right"><div class="rv5-vset" title="보기 — 설정 › 디스플레이와 같은 값(내 계정에 저장)">
          <label class="vchip"><input type="checkbox" data-view="night"${R.view.night ? " checked" : ""}> 야간 보정</label>
          <label class="vchip"><input type="checkbox" data-view="box"${R.view.box ? " checked" : ""}> 박스</label>
          <label class="vchip"><input type="checkbox" data-view="label"${R.view.label ? " checked" : ""}> 라벨</label></div></div>`;
  }

  /* 왼쪽 목록: 필터 · 정렬 · 칩 · 묶음 · 원형 차트 */
  function chips() {
    const p = R.p, out = [];
    const st = STATUS.find((s) => s[0] === (p.status || ""));
    if (p.status && p.status !== "all") out.push(["status", st ? st[1] : p.status]);
    if (p.from || p.to) out.push(["from", p.from === p.to ? p.from : `${p.from || "…"} ~ ${p.to || "…"}`]);
    if (p.camera != null && p.camera !== "") {
      const names = String(p.camera).split(",").map((c) => c === "0" ? "카메라 미지정" : ((R.cams || []).find((x) => String(x.id) === c) || {}).folder_name || c);
      out.push(["camera", names.join(", ")]);
    }
    if (p.species) out.push(["species", p.species]);
    if (p.low_conf) out.push(["low_conf", "AI 확신 70% 미만"]);
    if (p.protected) out.push(["protected", "법정보호종"]);
    if (p.mammal) out.push(["mammal", "포유류만"]);
    if (p.how) out.push(["how", p.how === "auto" ? "자동 확정" : "작업자 검수"]);
    if (p.q) out.push(["q", `“${p.q}”`]);
    if (p.upload_id) out.push(["upload_id", "업로드 #" + p.upload_id]);
    if (p.batch_id) out.push(["batch_id", "자동 처리분"]);
    return out;
  }

  function renderRail() {
    const f = document.querySelector(".rv5-flt"); if (!f) return;
    const ch = chips();
    const sl = SORTS.find((s) => s[0] === R.sort);
    f.innerHTML = `<div class="rv5-fr">
        <button type="button" class="btn fbtn" data-a="flt">필터${ch.length ? ` <i class="fb">${ch.length}</i>` : ""}</button>
        <button type="button" class="sel sortsel" data-a="sort"><span class="sl">정렬</span> ${esc(sl ? sl[1] : "")} ▾</button></div>
      <div class="rv5-chips">${ch.map(([k, l]) => `<span class="chip x" data-x="${k}">${esc(l)} ✕</span>`).join("")}
        <span class="sub m">${nf(R.items.length)}편</span></div>`;
    renderTree();
    renderStat();
  }

  function rowH(it) {
    const pr = primary(it);
    const c = (it.ai || {}).conf;
    const lo = c != null && c < 0.7;
    const cur = it.id === R.cur;
    const st = cur ? ["검수 중", "now"] : it.status === "confirmed" ? ["확인", "ok"] : it.status === "hold" ? ["보류", "hold"] : ["검수 필요", ""];
    return `<div class="rv5-it${cur ? " on" : ""}" data-id="${it.id}">
      <span class="fn m">${esc((it.filename || "").replace(/\.[^.]+$/, ""))}${it.protected ? ' <b class="prot">※</b>' : ""}</span>
      <span class="cf m${lo ? " lo" : ""}">${c == null ? "—" : Math.round(c * 100) + "%"}</span>
      <span class="sp">${esc(((it.final || [])[0] || {}).sub_name || pr.sp)}${pr.sp !== EMPTY ? " " + nf(pr.n) : ""}${(it.final || []).length > 1 || (!(it.final || []).length && it.multi) ? " 외" : ""}</span>
      <span class="st ${st[1]}">${st[0]}</span></div>`;
  }

  function grpH(k, list) {
    const done = list.filter((x) => x.status !== "pending").length;
    const open = !R.fold.has(R.sort + ":" + k);
    return `<div class="rv5-grp" data-g="${esc(k)}">${open ? "▾" : "▸"} ${R.sort === "species" ? `<i class="gsw" style="background:${col(k)}"></i>` : ""}${esc(groupLabel(k))}<span class="cnt m">${nf(done)}/${nf(list.length)}</span></div>`;
  }
  /* 목록 줄: 묶음 머리 {g, list} · 영상 {it}. 접힌 묶음은 머리만 */
  function flatRows() {
    const rows = [];
    R.groups.forEach(([k, list]) => {
      if (k === null) { list.forEach((it) => rows.push({ it })); return; }
      rows.push({ g: k, list });
      if (!R.fold.has(R.sort + ":" + k)) list.forEach((it) => rows.push({ it }));
    });
    return rows;
  }
  const VS_MIN = 300;                                      // 이보다 많으면 보이는 줄만 그린다(가상 스크롤)
  function renderTree() {
    const t = document.querySelector(".rv5-tree"); if (!t) return;
    if (!R.items.length) { R.vs = null; t.innerHTML = '<div class="wk-empty">조건에 맞는 영상이 없습니다.</div>'; return; }
    const rows = flatRows();
    if (rows.length <= VS_MIN) {
      R.vs = null; t.onscroll = null; t.classList.remove("vs");
      t.innerHTML = rows.map((r) => (r.it ? rowH(r.it) : grpH(r.g, r.list))).join("");
      return;
    }
    const keep = R.vs && t.classList.contains("vs") ? t.scrollTop : 0;
    if (!R.rowH) {                                         // 줄 높이 한 번 재기(글자 크기 설정이 바뀌면 다시)
      t.innerHTML = rowH(R.items[0]) + grpH("가", []);
      R.rowH = { it: t.firstElementChild.offsetHeight || 36, g: t.lastElementChild.offsetHeight || 26 };
    }
    const top = new Float64Array(rows.length + 1);
    rows.forEach((r, i) => { top[i + 1] = top[i] + (r.it ? R.rowH.it : R.rowH.g); });
    R.vs = { rows, top, idx: new Map() };
    rows.forEach((r, i) => { if (r.it) R.vs.idx.set(r.it.id, i); });
    t.classList.add("vs");
    t.innerHTML = `<div class="rv5-stk"></div><div class="rv5-vs" style="height:${top[rows.length]}px"></div>`;
    t.scrollTop = keep;
    t.onscroll = () => { if (!R.vsRaf) R.vsRaf = requestAnimationFrame(() => { R.vsRaf = 0; paintRows(); }); };
    paintRows();
  }
  function rowAt(y) {                                      // y 위치의 줄 번호(이진 탐색)
    const top = R.vs.top; let lo = 0, hi = R.vs.rows.length - 1;
    while (lo < hi) { const m = (lo + hi + 1) >> 1; if (top[m] <= y) lo = m; else hi = m - 1; }
    return lo;
  }
  function paintRows() {
    const t = document.querySelector(".rv5-tree"); if (!t || !R.vs) return;
    const vs = t.querySelector(".rv5-vs"), stk = t.querySelector(".rv5-stk"); if (!vs) return;
    const { rows, top } = R.vs;
    const y0 = t.scrollTop, h = t.clientHeight || 600;
    const a = Math.max(0, rowAt(y0) - 15), b = Math.min(rows.length, rowAt(y0 + h) + 16);
    let html = "";
    for (let i = a; i < b; i++) {
      const r = rows[i];
      const el = r.it ? rowH(r.it) : grpH(r.g, r.list);
      html += el.replace(/^<div class="/, `<div style="top:${top[i]}px" class="`);
    }
    vs.innerHTML = html;
    let gi = rowAt(y0); while (gi > 0 && !rows[gi].g) gi--;  // 맨 위에 걸린 묶음 머리는 고정
    const g = rows[gi] && rows[gi].g != null ? rows[gi] : null;
    stk.innerHTML = g && top[gi] < y0 ? grpH(g.g, g.list) : "";
  }
  function revealRow(id) {
    const t = document.querySelector(".rv5-tree"); if (!t) return;
    if (!R.vs) { const row = t.querySelector(`.rv5-it[data-id="${id}"]`); if (row) row.scrollIntoView({ block: "nearest" }); return; }
    const i = R.vs.idx.get(id); if (i == null) return;
    const y = R.vs.top[i], h = R.vs.top[i + 1] - y, pad = R.rowH.g;
    if (y - pad < t.scrollTop) t.scrollTop = y - pad;
    else if (y + h > t.scrollTop + t.clientHeight) t.scrollTop = y + h - t.clientHeight;
    paintRows();
  }
  R.revealRow = revealRow;

  function donut(parts, label) {
    const tot = parts.reduce((a, p) => a + p.v, 0) || 1;
    let a0 = 0;
    const r = 20, C = 2 * Math.PI * r;
    const segs = parts.map((p) => {
      const len = p.v / tot * C;
      const s = `<circle r="${r}" cx="25" cy="25" fill="none" stroke="${p.c}" stroke-width="9" stroke-dasharray="${len} ${C - len}" stroke-dashoffset="${-a0}"${p.st != null ? ` data-st="${p.st}"` : ""}><title>${esc(p.t)}</title></circle>`;
      a0 += len; return s;
    }).join("");
    return `<svg viewBox="0 0 50 50" width="50" height="50" class="dn"><g transform="rotate(-90 25 25)">${segs}</g>
      ${label ? `<text x="25" y="28" text-anchor="middle">${esc(label)}</text>` : ""}</svg>`;
  }
  /* 전체 진행 띠(0924 목업 workSummary — 0927 사용자 결정으로 구현): 지금 범위(카메라 · 기간 · 종 조건, 상태 조건 빼고)의
     자동 확정 · 작업자 검수 · 미검수(자동 처리 가능) · 보류. 칸 · 범례를 누르면 그 상태만 */
  function renderDock() {
    const d = document.querySelector(".rv5-dock"); if (!d) return;
    const c = R.counts || {};
    const seg = [["자동 확정", c.confirmed_auto || 0, "var(--navy)", "confirmed"], ["작업자 검수", c.confirmed_human || 0, "#5F9A77", "confirmed"],
                 ["미검수", c.pending || 0, "var(--mist)", "pending"], ["보류", c.hold || 0, "var(--warn)", "hold"]];
    const tot = seg.reduce((p, q) => p + q[1], 0) || 1;
    d.innerHTML = `<div class="rv5-wsum"><b class="wt">전체 진행</b>
      <div class="wbar">${seg.map((x) => `<i data-ws="${x[3]}" title="${x[0]} ${nf(x[1])}편" style="width:${(x[1] / tot * 100).toFixed(1)}%;background:${x[2]}"></i>`).join("")}</div>
      <div class="wlg">${seg.map((x) => `<span data-ws="${x[3]}"><i style="background:${x[2]}"></i>${x[0]} <b class="m">${nf(x[1])}</b>${x[0] === "미검수" ? ` <span class="autoc">자동 처리 가능 <b class="m">${nf(c.auto || 0)}</b></span>` : ""}</span>`).join("")}</div></div>`;
    d.onclick = (e) => {
      const t = e.target.closest("[data-ws]"); if (!t) return;
      if (t.dataset.ws === "hold") return navigate("hold");
      navigate("review", { ...pick(R.p, COND), status: t.dataset.ws });
    };
  }

  function renderStat() {
    renderDock();
    const s = document.querySelector(".rv5-stat"); if (!s) return;
    const c = R.counts, tot = c.total || 0;
    const kinds = { 조류: 0, 포유류: 0, [EMPTY]: 0 };
    R.items.forEach((it) => { const f = fieldOf(primary(it).sp); if (f in kinds) kinds[f]++; });
    s.innerHTML = `<div class="dnrow">${donut([
        { v: c.confirmed || 0, c: "#1B7A43", t: `검수 완료 ${nf(c.confirmed)}편`, st: "confirmed" },
        { v: c.pending || 0, c: "#AEBCB3", t: `검수 필요 ${nf(c.pending)}편 (자동 처리 가능 ${nf(c.auto)})`, st: "pending" },
        { v: c.hold || 0, c: "#B25E09", t: `보류 ${nf(c.hold)}편`, st: "hold" }], tot ? Math.round((c.confirmed || 0) / tot * 100) + "%" : "")}
        <div class="dnl"><b>검수 진행</b><span><i style="background:#1B7A43"></i>검수 완료 ${nf(c.confirmed)}</span>
          <span><i style="background:#AEBCB3"></i>검수 필요 ${nf(c.pending)}</span><span><i style="background:#B25E09"></i>보류 ${nf(c.hold)}</span></div></div>
      <div class="dnrow">${donut([{ v: kinds.조류, c: "#3C7454", t: `조류 ${nf(kinds.조류)}편` },
        { v: kinds.포유류, c: "#93B9A1", t: `포유류 ${nf(kinds.포유류)}편` }, { v: kinds[EMPTY], c: "#CDD8D1", t: `빈영상 ${nf(kinds[EMPTY])}편` }], "")}
        <div class="dnl"><b>영상 구분</b><span><i style="background:#3C7454"></i>조류 ${nf(kinds.조류)}</span>
          <span><i style="background:#93B9A1"></i>포유류 ${nf(kinds.포유류)}</span><span><i style="background:#CDD8D1"></i>빈영상 ${nf(kinds[EMPTY])}</span></div></div>`;
  }

  /* 필터 창(R-38 · R-9 · R-10 · R-11 · R-12 · R-35 · R-46 · R-8 · R-36) */
  function openFilter() {
    closePops();
    const p = R.p;
    const sp = R.sp;
    const opt = (v, l, on) => `<option value="${esc(v)}"${on ? " selected" : ""}>${esc(l)}</option>`;
    const cam1 = p.camera != null ? String(p.camera).split(",")[0] : "";
    const el = document.createElement("div");
    el.className = "rv5-pop fpop";
    el.innerHTML = `<div class="fp-h"><b>필터</b></div>
      <div class="fp-s"><label>상태</label><div class="chips">${STATUS.map(([k, l]) => `<span class="chip${(p.status === "all" ? "" : (p.status || "")) === k ? " on" : ""}" data-st="${k}">${l}</span>`).join("")}</div></div>
      <div class="fp-s"><label>촬영 기간</label><div class="fp-row"><input type="month" class="inp" name="from" value="${esc(p.from || "")}"><span>~</span><input type="month" class="inp" name="to" value="${esc(p.to || "")}"></div></div>
      <div class="fp-s"><label>카메라 · 종</label><div class="fp-row">
        <select class="inp" name="camera">${opt("", "카메라 전체", !cam1)}${(R.cams || []).map((c) => opt(c.id, c.folder_name, String(c.id) === cam1)).join("")}${opt("0", "카메라 미지정", cam1 === "0")}</select>
        <select class="inp" name="species">${opt("", "종 전체", !p.species)}
          <optgroup label="포유류">${sp.mam.map((n) => opt(n, n, p.species === n)).join("")}</optgroup>
          <optgroup label="조류">${sp.bird.map((n) => opt(n, n, p.species === n)).join("")}</optgroup>
          ${sp.other.length ? `<optgroup label="기타">${sp.other.map((n) => opt(n, n, p.species === n)).join("")}</optgroup>` : ""}
          ${opt(EMPTY, EMPTY, p.species === EMPTY)}</select></div></div>
      <div class="fp-s"><label>세부 조건</label><div class="chips">
        <span class="chip${p.low_conf ? " on" : ""}" data-fl="low_conf">AI 확신 70% 미만</span>
        <span class="chip${p.protected ? " on" : ""}" data-fl="protected">법정보호종만</span>
        <span class="chip${p.mammal ? " on" : ""}" data-fl="mammal">포유류만</span></div></div>
      <div class="fp-s"><label>파일명 검색</label><input class="inp" name="q" value="${esc(p.q || "")}" placeholder="IMG_28…"></div>
      <div class="fp-f"><button type="button" class="btn ghost" data-f="clear">모두 해제</button><button type="button" class="btn primary" data-f="apply">적용</button></div>`;
    document.querySelector(".rv5-rail").appendChild(el);
    const st = { status: p.status === "all" ? "" : (p.status || ""), low_conf: !!p.low_conf, protected: !!p.protected, mammal: !!p.mammal };
    el.onclick = (e) => {
      e.stopPropagation();
      const s = e.target.closest("[data-st]");
      if (s) { st.status = s.dataset.st; el.querySelectorAll("[data-st]").forEach((x) => x.classList.toggle("on", x === s)); return; }
      const fl = e.target.closest("[data-fl]");
      if (fl) { st[fl.dataset.fl] = !st[fl.dataset.fl]; fl.classList.toggle("on", st[fl.dataset.fl]); return; }
      const b = e.target.closest("[data-f]"); if (!b) return;
      if (b.dataset.f === "clear") return go({ status: "" });
      const val = (n) => (el.querySelector(`[name="${n}"]`).value || "").trim();
      const np = { ...keep(), status: st.status, from: val("from"), to: val("to"), camera: val("camera"), species: val("species"), q: val("q"),
                   low_conf: st.low_conf ? 1 : "", protected: st.protected ? 1 : "", mammal: st.mammal ? 1 : "" };
      go(np);
    };
    el.querySelector('[name="q"]').onkeydown = (e) => { if (e.key === "Enter") el.querySelector('[data-f="apply"]').click(); };
  }
  const keep = () => { const o = {}; ["upload_id", "batch_id", "how"].forEach((k) => { if (R.p[k] != null) o[k] = R.p[k]; }); return o; };
  function go(np) {
    const out = {};
    Object.entries(np).forEach(([k, v]) => { if (v != null && v !== "") out[k] = v; });
    if (!COND.some((k) => out[k] != null)) out.status = "all";           // 모두 해제 = 전체(메뉴 기본 「검수 필요」와 구분)
    if (R.p.sort) out.sort = R.sort;
    navigate("review", out);
  }

  /* 정렬 창(05-1 · R-40 · R-41) — 필터와 따로, 고른 기준은 이 PC에 기억 */
  function openSort() {
    closePops();
    const el = document.createElement("div");
    el.className = "rv5-pop spop";
    el.innerHTML = `<div class="sp-h">목록 정렬 · 묶음</div>` + SORTS.filter((s) => s[0] !== "grade" || R.sort === "grade")
      .map(([k, l, d]) => `<div class="so${R.sort === k ? " on" : ""}" data-so="${k}"><i></i>${esc(l)}${d ? `<small>${d}</small>` : ""}</div>`).join("");
    document.querySelector(".rv5-rail").appendChild(el);
    el.onclick = async (e) => {
      e.stopPropagation();
      const s = e.target.closest("[data-so]"); if (!s) return;
      R.sort = s.dataset.so; PREFS.remember("review", { sort: R.sort });
      closePops();
      if (R.p.sort) { const p2 = { ...R.p }; delete p2.sort; return navigate("review", p2); }
      await loadList(R.cur);
    };
  }
  function closePops() { KSL.closeSp(); KSL.closeSub(); document.querySelectorAll(".rv5-pop, .rv5-bpop").forEach((x) => x.remove()); const vp = document.querySelector(".rv5-vpop"); if (vp) vp.hidden = true; }

  function bindShell() {
    const root = document.getElementById("rv5");
    root.addEventListener("click", onClick);
    root.addEventListener("change", onChange);
  }

  async function onClick(e) {
    const t = e.target;
    if (!t.closest(".rv5-pop, .rv5-vset, .rv5-stage") && !t.closest("[data-a='flt'],[data-a='sort']")) closePops();   // 무대 안 팝업은 무대가 닫는다
    const x = t.closest("[data-x]");
    if (x && x.closest(".rv5-chips")) { const p2 = { ...R.p }; delete p2[x.dataset.x]; if (x.dataset.x === "from") delete p2.to; delete p2.id; return go(p2); }
    const it = t.closest(".rv5-it");
    if (it) return openVideo(+it.dataset.id);
    const g = t.closest(".rv5-grp");
    if (g) { const k = R.sort + ":" + g.dataset.g; R.fold.has(k) ? R.fold.delete(k) : R.fold.add(k); return renderTree(); }
    const ds = t.closest("[data-st]");
    if (ds && ds.closest(".rv5-stat")) return go({ ...keep(), ...pick(R.p, ["from", "to", "camera", "species", "q", "low_conf", "protected", "mammal"]), status: ds.dataset.st });
    if (t.closest(".rv5-strip")) return;                              // 재생 막대는 bindStrip(누르기 · 끌기)
    const a = t.closest("[data-a]"); if (!a) return;
    const k = a.dataset.a;
    if (k === "flt") return document.querySelector(".rv5-rail .fpop") ? closePops() : openFilter();
    if (k === "sort") return document.querySelector(".rv5-rail .spop") ? closePops() : openSort();
    if (k === "next") return nextTarget();
    if (k === "batch") return window.BATCH && BATCH.open(pick(R.p, ["upload_id", "from", "to", "camera"]));
    if (k === "ok") return confirmCur();
    if (k === "hold") return holdCur();
    if (k === "draw") return setDraw(!R.draw);
    if (k === "orig") return window.openOriginal && openOriginal(R.v);
    if (k === "fprev") return step(-1);
    if (k === "fnext") return step(1);
    if (k === "play") return toggle();
    if (k === "rmx") { R.vd.items.splice(+a.dataset.i, 1); if (!R.vd.items.length) R.vd.items = [{ species: EMPTY, count: 0 }]; renderVerdict(); return showFrame(); }
    if (k === "vsub") return pickVerdictSub(+a.dataset.i, a);              // 0926: 세부 종 창
    if (k === "vsp") return pickVerdictSp(a, +a.dataset.i);
    if (k === "addsp") return pickVerdictSp(a, null);
  }
  /* 재생 막대 — 누른 자리의 프레임으로, 누른 채 끌면 따라감 */
  function bindStrip(el) {
    if (!el) return;
    const at = (x) => { const r = el.getBoundingClientRect(); return Math.max(0, Math.min(R.n - 1, Math.floor((x - r.left) / r.width * R.n))); };
    el.addEventListener("mousedown", (e) => {
      if (e.button !== 0 || !R.v) return;
      e.preventDefault();
      const go = (x) => { const i = at(x); if (i !== R.fi) { R.fi = i; showFrame(); } };
      go(e.clientX);
      const mv = (ev) => go(ev.clientX);
      const up = () => { removeEventListener("mousemove", mv); removeEventListener("mouseup", up); };
      addEventListener("mousemove", mv); addEventListener("mouseup", up);
    });
  }
  const pick = (o, ks) => { const r = {}; ks.forEach((k) => { if (o[k] != null && o[k] !== "") r[k] = o[k]; }); return r; };

  function onChange(e) {
    const t = e.target;
    if (t.dataset.view) {
      const k = t.dataset.view, on = t.checked;
      t.blur();                                                    // 누른 뒤에도 단축키(A · D · Space …)가 바로 되게
      const cur = PREFS.get("display");
      const patch = k === "label" ? { label: on ? (cur.label === 2 ? 0 : cur.label) : 2 } : { [k]: on };
      PREFS.save("display", patch).catch((err) => ui.error(err.message)).then(applyView);
      return;
    }
    if (t.classList.contains("rv5-speed")) { R.speed = +t.value; if (R.play) { stop(); toggle(); } return; }
    if (t.classList.contains("vd-cnt")) { const x = R.vd.items[+t.dataset.i || 0]; if (x) x.count = Math.max(0, parseInt(t.value || "0", 10) || 0); return; }
    if (t.classList.contains("vd-note")) { R.vd.note = t.value; return; }
  }

  /* ---------------------------------------------------------------- 영상 한 편 */
  function renderEmpty() {
    const m = document.querySelector(".rv5-main"); if (!m) return;
    stop(); R.cur = null; R.v = null;
    m.innerHTML = `<div class="wk-empty">${R.items.length ? "영상을 고르세요." : "조건에 맞는 영상이 없습니다."}</div>`;
    renderBar();
  }

  async function openVideo(id) {
    const wasPlaying = !!R.play;                                   // 0927b: 재생 중에 넘어가면 다음 영상도 재생, 멈춰 있었으면 멈춘 채로
    stop(); setDraw(false, true); closePops();
    let v;
    try { v = await api(`/api/videos/${id}`); } catch (e) { ui.error(e.message); return; }
    R.cur = id; R.v = v;
    R.n = Math.max(1, (v.frames || []).length || v.n_frames || 1);
    R.fi = firstAnimal(v);                                         // 0927 #14: 동물이 처음 보이는 프레임부터(0926 「늘 0프레임」을 되돌림)
    const it = R.byId.get(id) || {};
    R.vd = { items: initItems(it, v), note: "", touched: false };
    if (!(it.final || []).length && (v.frames || []).some((f) => (f.boxes || []).some((b) => b.sub && !b.deleted))) {
      try { const d = await api(`/api/videos/${id}/detections`); if (R.cur === id && (d.suggest_items || []).length) R.vd.items = fromSug(d.suggest_items); } catch (e) {}
    }
    renderMain();
    renderTree(); renderBar();
    revealRow(id);
    if (wasPlaying && R.cur === id) toggle();
    clearTimeout(R.lastT);
    R.lastT = setTimeout(() => api("/api/me/last-review", { method: "POST",
      body: JSON.stringify({ video_id: id, ctx: { label: chips().map((c) => c[1]).join(" · ") || "전체", params: pick(R.p, COND) } }) }).catch(() => {}), 800);
  }

  function firstAnimal(v) {
    const i = (v.frames || []).findIndex((f) => (f.boxes || []).some((b) => !b.deleted));
    return i > 0 ? i : 0;
  }
  window.REVIEW_FIRST = firstAnimal;

  function initItems(it, v) {
    if ((it.final || []).length) return it.final.map((f) => ({ species: f.species, count: f.count, sub: f.sub || "", sub_name: f.sub_name, grade: f.grade, natmon: f.natmon, sub0: f.sub || "" }));
    const ai = it.ai || {};
    if (!ai.species || ai.species === EMPTY) return [{ species: EMPTY, count: 0 }];
    const cs = Object.entries(ai.counts || {}).filter(([k, n]) => k !== EMPTY && n > 0).sort((a, b) => b[1] - a[1]);
    return cs.length ? cs.map(([k, n]) => ({ species: k, count: n })) : [{ species: ai.species, count: 1 }];
  }

  function renderMain() {
    const m = document.querySelector(".rv5-main"); if (!m || !R.v) return;
    const v = R.v;
    m.innerHTML = `<div class="rv5-ph"><h3 class="m">${esc(v.filename)}</h3><span class="sub">${esc(v.camera || (R.byId.get(v.id) || {}).camera || "")}</span>
        <div class="right"><button type="button" class="tool" data-a="orig" title="원본 영상 보기">원본 영상 보기</button>
          <button type="button" class="tool${R.draw ? " on" : ""}" data-a="draw">⊹ 박스 그리기 (${esc(K("draw"))})</button>
          <span class="sub m">${nf(R.order.indexOf(v.id) + 1)} / ${nf(R.order.length)}</span></div></div>
      <div class="rv5-stage${R.draw ? " drawing" : ""}"><div class="dt-fit rv5-fit"><img class="dt-img" alt=""><div class="rv5-boxes"></div></div>
        <div class="rv5-hud"><span class="hudchip m rv5-zm" hidden></span></div>
        ${R.draw ? '<div class="rv5-hint">끌어서 박스를 그리세요 · 다 그리면 종을 고릅니다 · <b>Esc</b> 그리기 끝내기</div>' : ""}</div>
      <div class="rv5-tr">
        <button type="button" class="tbtn" data-a="fprev" title="이전 프레임(←)">이전</button>
        <button type="button" class="tbtn rv5-play" data-a="play">${R.play ? "정지" : "재생"}</button>
        <button type="button" class="tbtn" data-a="fnext" title="다음 프레임(→)">다음</button>
        <div class="dt-strip rv5-strip">${stripH()}</div>
        <div class="rv5-spd"><select class="inp rv5-speed">${[0.5, 1, 2].map((s) => `<option value="${s}"${s === R.speed ? " selected" : ""}>${s}×</option>`).join("")}</select>
          <span class="rv5-inf m"><span class="rv5-fc"></span><span class="rv5-nc"></span></span></div></div>
      <div class="rv5-vd"></div>`;
    const im = m.querySelector(".dt-img");
    im.onload = fit;
    bindStage(m.querySelector(".rv5-stage"));
    bindStrip(m.querySelector(".rv5-strip"));
    showFrame();
    renderVerdict();
    applyView();
  }

  function stripH() {
    const fc = R.v.frame_counts || [];
    const mx = Math.max(1, ...fc);
    const jump = new Set();
    (R.v.jumps || []).forEach((j) => (j.hits || []).forEach((h) => jump.add(h.frame)));
    return Array.from({ length: R.n }, (_, i) => {
      const f = (R.v.frames || [])[i] || {};
      return `<i data-f="${i}" class="${i === R.fi ? "on" : ""}${jump.has(f.idx != null ? f.idx : i) ? " jp" : ""}" style="height:${Math.max(12, (fc[i] || 0) / mx * 100)}%"></i>`;
    }).join("");
  }

  /* 최종 결과 — 종마다 한 줄(종 · 개체수 · ✕), [＋ 종 추가]는 빈 줄을 하나 더. 빈영상은 한 줄만 */
  function renderVerdict() {
    const b = document.querySelector(".rv5-vd"); if (!b || !R.v) return;
    const v = R.v, it = R.byId.get(v.id) || {};
    const ai = it.ai || {};
    const aiTxt = !ai.species || ai.species === EMPTY ? EMPTY
      : Object.entries(ai.counts || {}).filter(([k, n]) => n > 0 && k !== EMPTY).map(([k, n]) => `${k} ${n}`).join(" · ") || ai.species;
    const shot = (v.shot_at || "").slice(0, 16);
    const items = R.vd.items, empty = items.length === 1 && items[0].species === EMPTY;
    const rows = items.map((x, i) => {
      return `<div class="vd-row" data-i="${i}"><i class="vd-sw" style="background:${x.species && x.species !== EMPTY ? col(x.species) : "var(--line)"}"></i>
        <button type="button" class="inp vd-sp pick" data-a="vsp" data-i="${i}" value="${esc(x.species || "")}">${x.species ? esc(x.species) : '<span class="ph">종 선택</span>'}</button>
        ${KSL.isGroup(x.species) ? `<span class="vd-sub">${KSL.chip(x, `data-a="vsub" data-i="${i}"`)}</span>` : ""}
        <input class="inp vd-cnt m" data-i="${i}" type="number" min="0" max="999" value="${x.species === EMPTY ? 0 : x.count}"${x.species === EMPTY ? " disabled" : ""} aria-label="개체수">
        ${items.length > 1 || (x.species && x.species !== EMPTY) ? `<button type="button" class="vd-rm" data-a="rmx" data-i="${i}" title="${items.length > 1 ? "이 종 빼기" : "이 종 빼기 — 빈영상으로"}">✕</button>` : '<span class="vd-rm0"></span>'}</div>`;
    }).join("");
    b.innerHTML = `<div class="vd-l"><div class="vd-hd"><span class="vt">최종 결과</span><span class="lb">개체수</span></div>
        ${rows}${empty ? "" : '<button type="button" class="vd-add" data-a="addsp">＋ 종 추가</button>'}</div>
      <div class="vd-r"><span class="vf"><label>촬영 일시</label><input class="inp vd-shot m" type="datetime-local" step="60" value="${esc(shot)}"></span>
        <span class="vf grow"><label>비고</label><input class="inp vd-note" value="${esc(R.vd.note)}" placeholder="판단 근거"></span>
        <span class="vai">AI 판정 <b class="m">${esc(aiTxt)}</b>${ai.conf != null ? ` <span class="sub m">${Math.round(ai.conf * 100)}%</span>` : ""}</span></div>`;
    ui.shotInput(b.querySelector(".vd-shot"), saveShot);                 // 0928 #22: 키보드로 치면 Enter · 칸을 떠날 때 한 번
  }

  /* 최종 결과 종 칸 → 종 창(박스와 같은 창, #15). 상위 분류군을 고르면 세부 종 창을 이어서(#12) */
  async function pickVerdictSp(el, i) {
    stop();
    const add = i == null, x = add ? null : R.vd.items[i];
    const ai = (R.byId.get(R.v.id) || {}).ai || {};
    const n = await KSL.pickSpecies(el, { at: "below", cur: x ? x.species || null : null, empty: add ? false : i === 0,
      title: add ? "종 추가" : "최종 결과" + (i ? ` · ${i + 1}번째 종` : ""), right: ai.species ? `AI ${ai.species}` : "",
      del: !add && (R.vd.items.length > 1 || (x && x.species && x.species !== EMPTY)) ? "이 종 빼기" : null, lists: R.sp });
    if (!n) return;
    if (n === "__del") { R.vd.items.splice(i, 1); if (!R.vd.items.length) R.vd.items = [{ species: EMPTY, count: 0 }]; renderVerdict(); return showFrame(); }   // 0927b: 마지막 종을 빼면 빈영상
    let at = i;
    if (n === EMPTY) { R.vd.items = [{ species: EMPTY, count: 0 }]; at = 0; }
    else if (R.vd.items.some((y, j) => j !== i && y.species === n && !y.sub)) { ui.toast({ tone: "info", title: `「${n}」은 이미 있습니다` }); return; }
    else if (add) { R.vd.items = R.vd.items.filter((y) => y.species && y.species !== EMPTY); R.vd.items.push({ species: n, count: 1 }); at = R.vd.items.length - 1; }
    else {
      if (x.species !== n) Object.assign(x, { sub: "", sub_name: null, grade: null, natmon: false });   // 종을 바꾸면 세부 종은 지운다
      x.species = n; if (!x.count) x.count = 1;
    }
    renderVerdict(); showFrame();
    if (n !== EMPTY && KSL.isGroup(n)) return pickVerdictSub(at);
    if (add) { const c = document.querySelector(`.rv5-vd .vd-cnt[data-i="${at}"]`); if (c && !c.disabled) { c.focus(); c.select(); } return; }   // [＋ 종 추가] 새 줄은 개체수 칸으로(전과 같음)
    const ae = document.activeElement;                                 // 0929(사용자 01:52): 종을 바꾸면 개체수 칸으로 커서를 옮기지 않음 — 개체수는 그대로, 커서는 풂
    if (ae && ae !== document.body && ae.blur) ae.blur();
  }
  /* 세부 종 창 — el 이 없으면 그 줄의 세부 종 칸에서 */
  async function pickVerdictSub(i, el) {
    const x = R.vd.items[i]; if (!x) return;
    el = el || document.querySelector(`.rv5-vd [data-a="vsub"][data-i="${i}"]`); if (!el) return;
    const r = await KSL.pickSub(el, x.species, x.sub || null);
    if (!r) return;
    const nsub = r.clear ? "" : r.ktsn;
    if (nsub === (x.sub || "")) return;
    if (R.vd.items.some((y, j) => j !== i && y.species === x.species && (y.sub || "") === nsub)) {
      return ui.toast({ tone: "info", title: `「${r.clear ? x.species : r.name_ko}」 줄이 이미 있습니다` });
    }
    const from = x.sub || "";
    if (r.clear) Object.assign(x, { sub: "", sub_name: null, grade: null, natmon: false });
    else Object.assign(x, { sub: r.ktsn, sub_name: r.name_ko, grade: r.grade, natmon: r.natmon });
    try {                                                              // 0927: 그 줄에 든 박스(같은 종 · 옛 세부 종)도 모두
      const b = await api(`/api/videos/${R.v.id}/boxes/sub`, { method: "PATCH", body: JSON.stringify({ species: x.species, from_sub: from, sub: nsub }) });
      if (b.n_boxes) { await afterBox(b.suggest_items); ui.toast({ title: `${x.species} → ${r.clear ? "동정 안 함" : r.name_ko}`, sub: `박스 ${b.n_boxes}개 · ` + (r.clear ? "" : [r.sci_name, KSL.gradeText(r) || "보호종 아님"].join(" · ")) + " — [확인]으로 저장", undo: b.undo_id, ms: 4000 }); return; }
    } catch (e) { ui.error(e.message); }
    renderVerdict(); showFrame();
    if (!r.clear) ui.toast({ tone: "info", title: `${x.species} → ${r.name_ko}`, sub: [r.sci_name, KSL.gradeText(r) || "보호종 아님"].join(" · ") + " — [확인]으로 저장", ms: 3000 });
  }

  async function saveShot(inp) {                                     // R-39 → N-14
    const v = R.v; if (!v || !inp.value) return;
    try {
      const r = await api(`/api/videos/${v.id}/shot`, { method: "PATCH", body: JSON.stringify({ shot_at: inp.value.length === 16 ? inp.value + ":00" : inp.value }) });
      v.shot_at = r.shot_at;
      const it = R.byId.get(v.id); if (it) it.shot_at = r.shot_at;
      ui.toast({ title: `${v.filename} 촬영 일시를 바꿨습니다`, sub: (r.shot_at || "").replace("T", " ").slice(0, 16), undo: r.change_id });
    } catch (e) { ui.error(e.message); const o = (v.shot_at || "").slice(0, 16); if (inp.resetShot) inp.resetShot(o); else inp.value = o; }
  }

  /* 확인(R-30) · 보류(R-31) — 끝나면 목록 순서대로 다음 검수 필요 영상 */
  function vdItems() {
    document.querySelectorAll(".rv5-vd .vd-cnt").forEach((c) => { const x = R.vd.items[+c.dataset.i]; if (x && x.species !== EMPTY) x.count = Math.max(0, parseInt(c.value || "0", 10) || 0); });
    R.vd.items = R.vd.items.filter((x) => x.species);                 // 종을 안 고른 빈 줄은 뺀다
    if (!R.vd.items.length) R.vd.items = [{ species: EMPTY, count: 0 }];
    const note = document.querySelector(".vd-note"); if (note) R.vd.note = note.value;
    return R.vd.items.map((x) => ({ species: x.species, count: x.species === EMPTY ? 0 : x.count,
      sub: x.sub || "", _name: x.sub_name || x.species }));          // 0927: 줄 = (종, 세부 종) — 세부 종은 늘 보낸다
  }
  async function confirmCur() {
    const v = R.v; if (!v || R.busy) return;
    vdItems();
    R.busy = true;
    const w = await KSL.warnSubs(R.vd.items);                          // 0927 #9: 세부 종을 안 고른 상위 분류군
    R.busy = false;
    if (w === null) return;
    if (w !== "go") return pickVerdictSub(w);
    const items = vdItems();
    if (items.some((x) => x.species !== EMPTY && x.count < 1)) return ui.error("개체수를 1 이상으로 넣어 주세요");
    R.busy = true;
    try {
      const r = await api(`/api/videos/${v.id}/review`, { method: "PATCH",
        body: JSON.stringify({ status: "confirmed", items, species: items[0].species, count: items[0].count, note: R.vd.note || null, source: "manual" }) });
      ui.toast({ title: `${v.filename} 확인`, sub: items.map((x) => x.species === EMPTY ? EMPTY : `${x._name} ${x.count}`).join(" · "), undo: r.undo_id });
      done(v.id, "confirmed", items);
    } catch (e) { ui.error(e.message); }
    R.busy = false;
  }
  async function holdCur() {
    const v = R.v; if (!v || R.busy) return;
    const r = await ui.choose({ title: "보류 사유를 골라 주세요", text: v.filename, options: REASONS.map(([k, l]) => ({ value: k, label: l })), memo: true, memoLabel: "메모(선택)" });
    if (!r) return;
    R.busy = true;
    try {
      const x = await api(`/api/videos/${v.id}/review`, { method: "PATCH",
        body: JSON.stringify({ status: "hold", hold_reason: r.value, hold_memo: r.memo || null, note: R.vd.note || null }) });
      ui.toast({ title: `${v.filename} 보류`, sub: REASONS.find((z) => z[0] === r.value)[1], undo: x.undo_id });
      done(v.id, "hold");
    } catch (e) { ui.error(e.message); }
    R.busy = false;
  }
  function done(id, st, items) {
    const it = R.byId.get(id);
    if (it) {
      const was = it.status || "pending";
      R.counts[was] = Math.max(0, (R.counts[was] || 0) - 1);
      R.counts[st] = (R.counts[st] || 0) + 1;
      if (st === "confirmed" && was !== "confirmed") R.counts.confirmed_human = (R.counts.confirmed_human || 0) + 1;   // 전체 진행 띠
      if (was === "pending" && st !== "pending" && it.auto_ok && R.counts.auto) R.counts.auto--;
      it.status = st;
      if (items) it.final = items.map((x, i) => {                         // 세부 종 표시 그대로 — 줄 = (종, 세부 종), 순서대로
        const y = R.vd.items[i] || {};
        return { species: x.species, count: x.count, sub: x.sub || null, sub_name: x.sub ? y.sub_name : null, grade: y.grade, natmon: y.natmon };
      });
    }
    try { refreshShell(); } catch (e) {}
    renderStat();
    const i = R.order.indexOf(id);
    const nxt = R.order.slice(i + 1).concat(R.order.slice(0, i)).find((x) => R.byId.get(x).status === "pending");
    if (nxt) openVideo(nxt);
    else { renderTree(); ui.toast({ tone: "info", title: "이 목록의 검수를 모두 마쳤습니다" }); }
  }

  /* 0927b(사용자 17:54): [원본 영상 보기] — 이 PC 의 원본 영상 파일을 윈도우 기본 동영상 프로그램으로(별도 창) */
  /* 0928(사용자 12:11 「서버에 원본까지 저장 → 원본 영상 보기를 서버에서」): 서버 화면은 서버 보관소 원본을 새 창에서(재생 · 받기).
     프로그램은 이 PC 원본 → 없으면 서버 원본을 받아 기본 동영상 프로그램으로 */
  window.openOriginal = async (v) => {
    if (!v) return;
    if (window.ENV && ENV.mode === "server") {
      const w = window.open("", "_blank");
      try {
        await api(`/api/videos/${v.id}/original?check=1`);
        if (w) w.location.href = `/api/videos/${v.id}/original`; else window.location.href = `/api/videos/${v.id}/original`;
      } catch (e) { if (w) w.close(); ui.error(e.message); }
      return;
    }
    const t = ui.toast({ tone: "info", title: "원본 영상을 여는 중…", ms: 120000 });
    try {
      const r = await api("/api/uploads/open-original", { method: "POST", body: JSON.stringify({ video_id: v.id, file_hash: v.file_hash || null }) });
      if (t && t.el) t.el.remove();
      ui.toast({ title: r.opened ? "원본 영상을 열었습니다" : "원본 영상을 찾았습니다", sub: r.name + (r.where === "서버" ? " · 서버에서 받음" : ""), ms: 3000 });
    } catch (e) { if (t && t.el) t.el.remove(); ui.error(e.message); }
  };

  /* 0927b: 이전 · 다음 영상(W · S) — 목록 순서대로 */
  function stepVideo(d) {
    if (!R.order || !R.order.length) return;
    const i = R.order.indexOf(R.cur), j = i < 0 ? 0 : i + d;
    if (j < 0 || j >= R.order.length) return ui.toast({ tone: "info", title: d < 0 ? "첫 영상입니다" : "마지막 영상입니다" });
    openVideo(R.order[j]);
  }
  R.stepVideo = stepVideo;

  /* ▲ 다음 검수대상(R-3 · F) — 검수 필요 중 보호종 · 여러 종 · AI 확신 낮은 순 */
  function nextTarget() {
    const cand = R.items.filter((x) => x.status === "pending" && x.id !== R.cur);
    if (!cand.length) return ui.toast({ tone: "info", title: "검수 필요 영상이 없습니다" });
    cand.sort((a, b) => (b.protected - a.protected) || (b.multi - a.multi) ||
      (((a.ai || {}).conf == null) - ((b.ai || {}).conf == null)) || (((a.ai || {}).conf || 0) - ((b.ai || {}).conf || 0)));
    openVideo(cand[0].id);
  }

  /* ---------------------------------------------------------------- 무대: 프레임 · 박스 · 박스 그리기 */
  const frameOf = () => (R.v.frames || [])[R.fi] || {};
  function fit() {
    const st = document.querySelector(".rv5-stage"), box = document.querySelector(".rv5-fit"), im = document.querySelector(".rv5-fit .dt-img");
    if (!st || !box || !R.v) return;
    const f = frameOf();
    const W = f.W || (im && im.naturalWidth) || 16, H = f.H || (im && im.naturalHeight) || 9;
    const k = Math.min((st.clientWidth - 8) / W, (st.clientHeight - 8) / H);
    box.style.width = Math.floor(W * k) + "px"; box.style.height = Math.floor(H * k) + "px";
    applyZoom();
  }
  addEventListener("resize", () => { if (document.getElementById("rv5")) fit(); });

  /* 0928(사용자 #1): 마우스 휠로 확대 · 축소 — 커서가 있는 곳을 중심으로(1~8배). 확대한 채 빈 곳을 끌면 옮긴다.
     영상이 바뀌면 처음 크기로. 박스 선 · 라벨은 확대해도 같은 굵기 · 크기(--iz) */
  const ZMAX = 8;
  function zoomOf() {
    const id = R.v && R.v.id;
    if (!R.zm || R.zm.vid !== id) R.zm = { vid: id, z: 1, x: 0, y: 0 };
    return R.zm;
  }
  function applyZoom() {
    const box = document.querySelector(".rv5-fit"); if (!box || !R.v) return;
    const zm = zoomOf(), W = box.offsetWidth, H = box.offsetHeight;
    if (zm.z <= 1) { zm.z = 1; zm.x = 0; zm.y = 0; }
    zm.x = Math.min(0, Math.max(W * (1 - zm.z), zm.x)); zm.y = Math.min(0, Math.max(H * (1 - zm.z), zm.y));   // 영상 밖으로 밀려나지 않게
    box.style.transformOrigin = "0 0";
    box.style.transform = zm.z > 1 ? `translate(${zm.x.toFixed(1)}px,${zm.y.toFixed(1)}px) scale(${zm.z.toFixed(3)})` : "";
    box.style.setProperty("--iz", (1 / zm.z).toFixed(4));
    const st = box.closest(".rv5-stage"); if (st) st.classList.toggle("zoomed", zm.z > 1);
    const zc = document.querySelector(".rv5-zm"); if (zc) { zc.hidden = zm.z <= 1; zc.textContent = `확대 ${Math.round(zm.z * 100)}%`; }
  }
  function onWheel(e) {
    const box = document.querySelector(".rv5-fit"); if (!box || !R.v || !e.deltaY) return;
    if (e.target.closest(".rv5-bpop, .sp-pop, .ksl-pop")) return;              // 박스 창 · 종 창 목록은 그대로 굴린다
    e.preventDefault();
    const zm = zoomOf(), r = box.getBoundingClientRect();
    const ox = r.left - zm.x, oy = r.top - zm.y;                               // 확대 전 영상 왼쪽 위
    const u = (e.clientX - ox - zm.x) / zm.z, v = (e.clientY - oy - zm.y) / zm.z;   // 커서 아래 영상 점
    const nz = Math.min(ZMAX, Math.max(1, zm.z * (e.deltaY < 0 ? 1.2 : 1 / 1.2)));
    if (nz === zm.z) return;
    zm.x = e.clientX - ox - u * nz; zm.y = e.clientY - oy - v * nz; zm.z = nz;
    applyZoom();
  }

  function boxesH(f) {
    if (!f || !f.W) return "";
    return (f.boxes || []).map((b, i) => {
      if (b.deleted) return "";
      const sp = b.final_ko || b.cls_ko || "";
      const c = b.cls_conf, low = c != null && c < 0.7 && !b.final_ko;
      const cl = col(sp);
      const x = b.x / f.W * 100, y = b.y / f.H * 100, w = b.w / f.W * 100, h = b.h / f.H * 100;
      return `<div class="dt-box rv5-box${b.det_id && b.det_id === R.selDet ? " pick" : ""}${b.det_id ? " act" : ""}" data-det="${b.det_id || ""}" data-bi="${i}" style="left:${x}%;top:${y}%;width:${w}%;height:${h}%;border-color:${cl}">
        <span class="dt-lb" style="background:${cl}">${esc(KSL.boxName(sp, b.sub_name))}${c != null && !b.added ? ` <b class="${low ? "lo" : ""}">${Math.round(c * 100)}%</b>` : ""}${b.added ? " (추가)" : ""}</span></div>`;
    }).join("");
  }

  function showFrame() {
    if (!R.v) return;
    const f = frameOf();
    const im = document.querySelector(".rv5-fit .dt-img"); if (im) im.src = `/api/videos/${R.v.id}/frames/${R.fi}.jpg`;
    const bx = document.querySelector(".rv5-boxes"); if (bx) bx.innerHTML = boxesH(f);
    const fc = document.querySelector(".rv5-fc"); if (fc) fc.textContent = `프레임 ${R.fi + 1} / ${R.n}`;
    const nc = document.querySelector(".rv5-nc");
    if (nc) { const live = (f.boxes || []).filter((b) => !b.deleted); const add = live.filter((b) => b.added).length;
      nc.textContent = `검출 ${live.length - add}${add ? ` · 직접 그림 ${add}` : ""}`; }
    document.querySelectorAll(".rv5-strip i").forEach((el, i) => el.classList.toggle("on", i === R.fi));
    const bp = document.querySelector(".rv5-stage .rv5-bpop"); if (bp && !bp.dataset.keep) bp.remove();
    if (R.boxPop) KSL.closeSp();                                     // 박스 종 창은 프레임이 바뀌면 닫는다
    fit();
  }
  function step(d) {
    if (!R.v) return;
    let i = R.fi + d;
    if (i >= R.n) i = R.play ? 0 : R.n - 1;
    if (i < 0) i = 0;
    R.fi = i; showFrame();
  }
  function stop() { if (R.play) { clearInterval(R.play); R.play = null; const b = document.querySelector(".rv5-play"); if (b) b.textContent = "재생"; } }
  function toggle() {
    if (!R.v) return;
    if (R.play) return stop();
    for (let i = 0; i < R.n; i++) { const im = new Image(); im.src = `/api/videos/${R.v.id}/frames/${i}.jpg`; }
    R.play = setInterval(() => { if (!R.v) return stop(); R.fi = (R.fi + 1) % R.n; showFrame(); }, 1000 / R.speed);   // 끝나면 처음부터 반복
    const b = document.querySelector(".rv5-play"); if (b) b.textContent = "정지";
  }
  function applyView() {
    const st = document.querySelector(".rv5-stage"); if (!st) return;
    const d = PREFS.get("display"), nt = !!(d.night && R.v && R.v.is_night);   // 야간 영상에만 자동 보정(C-12)
    st.classList.toggle("night", nt);
    ["nb0", "nb1", "nb2"].forEach((c, i) => st.classList.toggle(c, nt && d.nightLv === i));
    st.classList.toggle("nobox", !d.box);
    st.classList.toggle("nolabel", d.label === 2);
  }

  function setDraw(on, quiet) {
    R.draw = !!on;
    const st = document.querySelector(".rv5-stage");
    if (quiet) return;
    if (on) { stop(); if (R.v && !R.view.box) PREFS.save("display", { box: true }).then(applyView).catch(() => {}); }
    closePops();
    if (st) renderMain();
  }

  /* 박스 팝업(R-17 · R-18 · R-19 · R-20) · 새 박스(R-43 · R-44 · R-45) */
  const spListH = (sel) => KSL.spGridH(R.sp, sel);                 // 0927: 종 창과 같은 목록(자주 고른 종 맨 위)
  const spRowH = (sp) => `<div class="bp-r"><span>종</span><span class="sel"><span class="cv">${sp ? esc(sp) : '<span class="ph">종 선택</span>'}</span></span></div>`;
  function boxNo(f, bi) { return (f.boxes || []).slice(0, bi + 1).filter((x) => !x.deleted).length; }
  function popAt(el, html) {
    document.querySelectorAll(".rv5-bpop:not(.sp-pop)").forEach((x) => x.remove());
    const st = document.querySelector(".rv5-stage"), fitb = document.querySelector(".rv5-fit");
    const p = document.createElement("div");
    p.className = "rv5-bpop";
    p.innerHTML = html;
    st.appendChild(p);
    const sr = st.getBoundingClientRect(), br = el.getBoundingClientRect();
    let left = br.right - sr.left + 8;
    if (left + 222 > sr.width) left = Math.max(4, br.left - sr.left - 222);
    p.style.left = left + "px";
    p.style.top = Math.max(4, Math.min(br.top - sr.top, sr.height - p.offsetHeight - 4)) + "px";
    p.onmousedown = (e) => e.stopPropagation();
    return p;
  }
  async function askName() {
    const n = await KSL.findName();
    return n && n.trim() ? n.trim() : null;
  }
  async function openBoxPop(el) {
    const f = frameOf(), b = (f.boxes || [])[+el.dataset.bi]; if (!b || !b.det_id) return;
    stop();
    R.selDet = b.det_id;
    document.querySelectorAll(".rv5-box").forEach((x) => x.classList.toggle("pick", x === el));
    const sp = b.final_ko || b.cls_ko || "";
    const c = b.cls_conf, low = c != null && c < 0.7 && !b.final_ko;
    R.boxPop = true;
    const n = await KSL.pickSpecies(el, { cur: sp, title: `개체 #${boxNo(f, +el.dataset.bi)}`, lo: low,
      right: b.added ? "직접 그림" : c != null ? Math.round(c * 100) + "% 확신" : "", del: "개체 삭제", lists: R.sp });
    R.boxPop = false;
    const unpick = () => { R.selDet = null; document.querySelectorAll(".rv5-box.pick").forEach((x) => x.classList.remove("pick")); };
    if (!n || n === sp) return unpick();
    try {
      if (n === "__del") {
        const r = await api(`/api/detections/${b.det_id}?similar=1`, { method: "DELETE" });   // 0929(사용자 01:08): 비슷한 위치의 박스도 함께
        ui.toast({ title: r.n_boxes > 1 ? `개체를 삭제했습니다 · 비슷한 위치 박스 ${r.n_boxes}개` : "개체를 삭제했습니다", sub: "AI 학습 후보(오검출)로 담았습니다", undo: r.undo_id });
        return await afterBox(r.suggest_items, true);
      }
      const r = await api(`/api/detections/${b.det_id}`, { method: "PATCH", body: JSON.stringify({ species: n }) });
      ui.toast({ title: `개체 종을 바꿨습니다`, sub: `${sp} → ${n}${r.n_boxes > 1 ? ` · 같은 개체 박스 ${r.n_boxes}개` : ""}`, undo: r.undo_id });
      await afterBox(r.suggest_items);
      if (KSL.isGroup(n)) { const nb = findBox(b.det_id); if (nb) boxSub(nb.box, nb.el); }   // 상위 분류군 → 세부 종 창을 이어서(#12)
    } catch (err) { ui.error(err.message); }
  }
  /* 박스 오른쪽 클릭 = 그 박스(개체)의 세부 종 — 0927 12:49 사용자 결정: 박스마다 따로(한 영상에 참매 · 새매).
     같은 개체(트랙)의 박스는 모두 같이. 최종 결과 줄은 (종, 세부 종)마다 박스 기준으로 다시 */
  async function boxSub(b, el) {
    const sp = b.final_ko || b.cls_ko || "";
    if (!KSL.isGroup(sp)) return ui.toast({ tone: "info", title: `${sp}은 세부 종이 없습니다`, sub: "종을 고치려면 박스를 왼쪽 클릭하세요" });
    if (!b.det_id) return;
    stop();
    const r = await KSL.pickSub(el, sp, b.sub || null);
    if (!r) return;
    const nsub = r.clear ? "" : r.ktsn;
    const scope = await KSL.subScope(R.v.frames, sp, r.clear ? "동정 안 함" : r.name_ko);    // 0927b: 여러 개체면 모두에 적용할지
    if (!scope) return;
    if (nsub === (b.sub || "") && scope !== "all") return;
    try {
      const x = await api(`/api/detections/${b.det_id}`, { method: "PATCH", body: JSON.stringify({ sub: nsub, sub_scope: scope }) });
      ui.toast({ title: `개체 → ${r.clear ? `${sp} (동정 안 함)` : r.name_ko}`, sub: (r.clear ? "" : [r.sci_name, KSL.gradeText(r) || "보호종 아님"].join(" · ") + " · ")
        + (x.n_boxes > 1 ? `${x.scope === "all" ? `${sp} 박스` : "같은 개체 박스"} ${x.n_boxes}개 · ` : "") + "[확인]으로 저장", undo: x.undo_id, ms: 4000 });
      await afterBox(x.suggest_items);
    } catch (e) { ui.error(e.message); }
  }
  function findBox(det) {
    const f = frameOf(), i = (f.boxes || []).findIndex((x) => x.det_id === det);
    const el = document.querySelector(`.rv5-box[data-det="${det}"]`);
    return i >= 0 && el ? { box: f.boxes[i], el } : null;
  }
  /* suggest_items(0927) → 최종 결과 줄 */
  function fromSug(sug) {
    return (sug || []).filter((x) => x.count > 0 && x.species !== EMPTY).map((x) => ({ species: x.species, count: x.count,
      sub: x.sub || "", sub_name: x.sub_name || null, grade: x.grade || null, natmon: !!x.natmon }));
  }
  /* 박스를 고치면 영상 전체 판정(최종 결과 줄)도 박스 기준 제안대로(R-18) — 줄 = (종, 세부 종) */
  async function afterBox(sug, del) {
    R.selDet = null;
    try { const v = await api(`/api/videos/${R.v.id}`); R.v = v; } catch (e) {}
    const s = fromSug(sug);
    if (s.length) R.vd.items = s;
    else if (del) R.vd.items = [{ species: EMPTY, count: 0 }];       // 0929(사용자 01:21): 개체 삭제로 박스가 하나도 안 남으면 빈영상
    document.querySelectorAll(".rv5-bpop:not(.sp-pop)").forEach((x) => x.remove());
    showFrame(); renderVerdict();
    const st = document.querySelector(".rv5-strip"); if (st) st.innerHTML = stripH();
  }

  function bindStage(st) {
    st.addEventListener("wheel", onWheel, { passive: false });                   // 0928 #1
    st.addEventListener("mousedown", (e) => {                                    // 0928 #1: 확대한 채 빈 곳을 끌면 옮김
      const zm = zoomOf();
      if (R.draw || e.button !== 0 || zm.z <= 1 || e.target.closest(".rv5-box.act, .rv5-bpop, .rv5-new")) return;
      e.preventDefault();
      const x0 = e.clientX, y0 = e.clientY, zx = zm.x, zy = zm.y;
      let moved = false;
      const mv = (ev) => {
        if (!moved && Math.abs(ev.clientX - x0) + Math.abs(ev.clientY - y0) < 4) return;
        moved = true; st.classList.add("panning");
        zm.x = zx + ev.clientX - x0; zm.y = zy + ev.clientY - y0; applyZoom();
      };
      const up = () => {
        removeEventListener("mousemove", mv); removeEventListener("mouseup", up); st.classList.remove("panning");
        if (moved) { R.panned = true; setTimeout(() => { R.panned = false; }, 0); }   // 끈 뒤의 클릭은 창 닫기가 아님
      };
      addEventListener("mousemove", mv); addEventListener("mouseup", up);
    });
    st.addEventListener("contextmenu", (e) => {
      const b = e.target.closest(".rv5-box.act"); if (!b || R.draw) return;
      e.preventDefault(); stop();
      const bx = (frameOf().boxes || [])[+b.dataset.bi]; if (!bx) return;
      boxSub(bx, b);
    });
    st.addEventListener("click", (e) => {
      if (R.draw || R.panned) return;
      const b = e.target.closest(".rv5-box.act");
      if (b) { e.stopPropagation(); return openBoxPop(b); }
      if (!e.target.closest(".rv5-bpop")) { document.querySelectorAll(".rv5-bpop").forEach((x) => x.remove()); R.selDet = null;
        document.querySelectorAll(".rv5-box.pick").forEach((x) => x.classList.remove("pick")); }
    });
    st.addEventListener("mousedown", (e) => {
      if (!R.draw || e.button !== 0 || e.target.closest(".rv5-bpop")) return;
      const fitb = st.querySelector(".rv5-fit"), r = fitb.getBoundingClientRect();
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) return;
      e.preventDefault();
      document.querySelectorAll(".rv5-bpop, .rv5-new").forEach((x) => x.remove());
      const nb = document.createElement("div");
      nb.className = "rv5-new"; fitb.appendChild(nb);
      const x0 = e.clientX - r.left, y0 = e.clientY - r.top;
      const clamp = (v, m) => Math.max(0, Math.min(m, v));
      const upd = (ev) => {
        const x1 = clamp(ev.clientX - r.left, r.width), y1 = clamp(ev.clientY - r.top, r.height);
        R.drag = { x: Math.min(x0, x1) / r.width, y: Math.min(y0, y1) / r.height, w: Math.abs(x1 - x0) / r.width, h: Math.abs(y1 - y0) / r.height };
        Object.assign(nb.style, { left: R.drag.x * 100 + "%", top: R.drag.y * 100 + "%", width: R.drag.w * 100 + "%", height: R.drag.h * 100 + "%" });
      };
      const up = (ev) => {
        removeEventListener("mousemove", upd); removeEventListener("mouseup", up);
        upd(ev);
        if (!R.drag || R.drag.w * r.width < 6 || R.drag.h * r.height < 6) { nb.remove(); R.drag = null; return; }
        nb.innerHTML = "<b>새 개체</b>";
        newBoxPop(nb);
      };
      R.drag = null;
      addEventListener("mousemove", upd); addEventListener("mouseup", up);
    });
  }
  function newBoxPop(nb) {
    let picked = null;
    const nNow = ((frameOf() || {}).boxes || []).filter((x) => !x.deleted).length;
    const p = popAt(nb, `<div class="bp-h"><b>새 개체 #${nNow + 1}</b><span>직접 그림</span></div>${spRowH(null)}${spListH(null)}
      <div class="dnote">저장하면 AI 학습 후보(미검출 보완)로 자동 수집됩니다.</div>
      <div class="bp-b"><button type="button" class="btn tiny" data-bp="cancel">취소 (Esc)</button><button type="button" class="btn tiny primary" data-bp="save" disabled>저장 (Enter)</button></div>`);
    p.dataset.keep = "1";
    R.newPop = { save: () => save(), cancel: () => { p.remove(); nb.remove(); R.newPop = null; } };
    const save = async () => {
      if (!picked) return;
      const f = frameOf(), W = f.W || 1920, H = f.H || 1080, d = R.drag;
      const body = { frame_idx: f.idx != null ? f.idx : R.fi, x: Math.round(d.x * W), y: Math.round(d.y * H),
                     w: Math.max(1, Math.round(d.w * W)), h: Math.max(1, Math.round(d.h * H)), species: picked };
      try {
        const r = await api(`/api/videos/${R.v.id}/detections`, { method: "POST", body: JSON.stringify(body) });
        ui.toast({ title: `새 개체를 더했습니다 — ${picked}`, sub: "AI 학습 후보(미검출 보완)로 담았습니다", undo: r.undo_id });
        R.newPop = null; nb.remove();
        await afterBox(r.suggest_items);
        if (R.draw) setDraw(false);                                // 0929(사용자 01:09): 박스 하나를 치면 그리기 모드를 끝냄(다시 B)
      } catch (err) { ui.error(err.message); }
    };
    p.onclick = async (e) => {
      const s = e.target.closest("[data-sp]");
      if (s) {
        let n = s.dataset.sp;
        if (n === "__custom") { n = await askName(); if (!n) return; }
        picked = n;
        p.querySelectorAll(".spi").forEach((x) => x.classList.toggle("on", x === s));
        p.querySelector(".bp-r .cv").textContent = n;
        nb.querySelector("b").textContent = n;
        p.querySelector('[data-bp="save"]').disabled = false;
        nb.style.borderColor = col(n); nb.style.borderStyle = "solid";
        return;
      }
      const b = e.target.closest("[data-bp]"); if (!b) return;
      if (b.dataset.bp === "cancel") return R.newPop.cancel();
      if (b.dataset.bp === "save") return save();
    };
  }

  /* S5e: 설정 › 디스플레이를 저장하면 열린 검수 화면에 바로(C-18) */
  PREFS.on((k) => { if (k === "display" && document.getElementById("rv5")) { applyView(); showFrame(); } });

  /* ---------------------------------------------------------------- 단축키 */
  document.addEventListener("keydown", (e) => {
    if (!document.getElementById("rv5")) return;
    if (document.querySelector(".ui-dlgwrap, .dt-ovwrap, .bt-ovwrap, .wk-ovwrap, .sp-pop, .ksl-pop")) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const tag = (e.target.tagName || "").toLowerCase();
    const typing = (tag === "input" && !["checkbox", "radio", "button"].includes(e.target.type)) || tag === "select" || tag === "textarea";   // 0927b: 보기 칩(체크) 뒤에도 단축키
    if (e.key === "Escape") {
      if (R.newPop) { e.preventDefault(); return R.newPop.cancel(); }
      if (document.querySelector(".rv5-bpop, .rv5-pop")) { e.preventDefault(); return closePops(); }
      if (R.draw) { e.preventDefault(); return setDraw(false); }
      return;
    }
    if (e.key === "Enter") {
      if (R.newPop) { e.preventDefault(); return R.newPop.save(); }
      if (K("confirm") !== "Enter") return;
      if (typing && !e.target.classList.contains("vd-cnt") && !e.target.classList.contains("vd-note")) return;
      e.preventDefault(); if (typing) e.target.blur(); return confirmCur();
    }
    if (typing) return;
    const k = e.key.toLowerCase();
    if (e.key === "ArrowLeft" || PREFS.keyIs(e, "fprev")) { e.preventDefault(); step(-1); }          // 0927b: A · D(← → 도)
    else if (e.key === "ArrowRight" || PREFS.keyIs(e, "fnext")) { e.preventDefault(); step(1); }
    else if (PREFS.keyIs(e, "vprev")) { e.preventDefault(); stepVideo(-1); }                          // 0927b: W · S 영상
    else if (PREFS.keyIs(e, "vnext")) { e.preventDefault(); stepVideo(1); }
    else if (e.key === " ") { e.preventDefault(); toggle(); }
    else if (PREFS.keyIs(e, "confirm")) { e.preventDefault(); confirmCur(); }       // S5e: 단축키 = 계정 설정(마이페이지) · 0927b 기본 Z
    else if (PREFS.keyIs(e, "hold")) { e.preventDefault(); holdCur(); }
    else if (PREFS.keyIs(e, "next")) { e.preventDefault(); nextTarget(); }
    else if (PREFS.keyIs(e, "draw")) { e.preventDefault(); setDraw(!R.draw); }
  });
})();
