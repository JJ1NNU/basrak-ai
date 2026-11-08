/* S5c: 영상 상세 창(08 결과 일람 · 10 보류함 · 12 조사기록 공용) — 0924 목업 detailWin.
   프레임 = 보관소(GET /api/videos/{id}/frames/{i}.jpg, 옛 영상은 깨끗한 프레임) 연속 재생, 박스는 화면이 그린다
   (라벨 「종 확신%」, 확신 70% 미만은 숫자만 붉게, 박스 색 = 종). 오른쪽 칸(side)은 부르는 화면이 채운다.
   DETAIL.open({ id, ctx:"보류함", sub, side:(v, api)=>html, bind:(box, v, api)=>{}, nav:{ pos, prev, next, label } })
   0927b: + cls(창 모양) · keep(바깥 눌러도 안 닫힘) · vP(미리 받은 영상 Promise) · saveHint(박스 고친 뒤 알림 끝말) · onEdit(fields — box = 박스 기준 줄 전부) ·
   onShot(촬영 일시를 고친 뒤) · DETAIL.shotField(촬영 일시) = 오른쪽 칸의 촬영 일시 칸
   api = { close(), reload(), fields() → {species, count} } · 종 · 개체수 칸 = DETAIL.spField(v)
   0927: 종 칸 = 박스 · 개별 검수와 같은 종 창(KSL.pickSpecies, 칸은 <button value>) · 상위 분류군이면 세부 종 창을 이어서 ·
   동물이 처음 보이는 프레임부터 · 박스 라벨은 세부 종 이름. DETAIL.warnSubs(dapi) — 저장 전 세부 종 경고
   0927 12:49 사용자 결정: 상세 창 박스도 모두 고친다 — 왼쪽 클릭 = 종 창(같은 개체 모두 · [개체 삭제]), 오른쪽 클릭 = 그 개체의
   세부 종. 박스를 고치면 오른쪽 결과 칸이 박스 기준(종 · 세부 종마다)으로 바뀌고 [수정 저장]으로 저장한다.
   fields() 의 rest = 둘째 줄부터(박스 기준), boxEdited = 박스를 고쳤는지 */
(function () {
  const D = (window.DETAIL = {});
  const esc = (s) => ui.esc(s == null ? "" : String(s));
  const nf = (n) => Number(n || 0).toLocaleString("ko-KR");
  const PAL = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#7c5cd6", "#00a3b4"];
  const colorOf = (sp) => (window.PREFS ? PREFS.color(sp) : PAL[0]);          // S5e: 종별 박스 색 = 19-1 디스플레이(계정별)
  let S = null;
  let SPECIES = null;

  async function species() {
    if (SPECIES) return SPECIES;
    try {
      const r = await api("/api/master/species");
      if (window.KSL) { KSL.setGroups(r.items); KSL.setFreq(r.freq); }   // 0926: 세부 종 상위 분류군 · 0927: 자주 고른 종
      const act = (r.items || []).filter((s) => s.is_active !== 0 && s.name_ko !== "배경" && s.name_ko !== "빈영상");
      SPECIES = { mam: act.filter((s) => s.field === "포유류").map((s) => s.name_ko),
                  bird: act.filter((s) => s.field === "조류").map((s) => s.name_ko),
                  other: act.filter((s) => s.field !== "포유류" && s.field !== "조류").map((s) => s.name_ko) };
    } catch (e) { SPECIES = { mam: [], bird: [], other: [] }; }
    return SPECIES;
  }
  D.species = species;
  D.colorOf = colorOf;

  /* 0926: 세부 종 칸 — 상위 분류군이면 [세부 종] (data-sub = 지금 KTSN, '' = 없음/지움) */
  const subFieldH = (sp, it) => (window.KSL && KSL.isGroup(sp)
    ? `<div class="field dt-subf"><label>세부 종</label>${KSL.chip(it || {}, `data-a="dsub" data-sub="${esc((it && it.sub) || "")}" data-sp="${esc(sp)}"`)}</div>` : "");
  /* 종 · 개체수 칸(E-5 · E-6 · F-5 · F-6 · D-5 · D-6) — 빈영상이면 개체수 0. sub = {sub, sub_name, grade, natmon} */
  D.spField = (sp, cnt, sub) => {
    return `<div class="field"><label>종</label><button type="button" class="inp dt-sp pick" value="${esc(sp || "")}">${sp ? esc(sp) : '<span class="ph">종 선택</span>'}</button></div>
      ${subFieldH(sp, sub)}<div class="field"><label>개체수</label><input class="inp dt-cnt m" type="number" min="0" max="999" value="${esc(cnt == null ? 1 : cnt)}"></div>`;
  };

  /* 0927b(사용자 17:54 #31): 상세 창에서 촬영 일시 고치기 — 바꾸면 곧바로 저장(PATCH /api/videos/{id}/shot, 05 와 같은 API ·
     조사기록 행도 함께) · 알림 [되돌리기]. 부른 화면은 o.onShot(결과)로 목록을 고친다 */
  D.shotField = (shot) => `<div class="fm dt-shotf"><span>촬영 일시</span><input class="inp dt-shotin m" type="datetime-local" step="60" value="${esc((shot || "").slice(0, 16))}"></div>`;
  async function saveShot(inp) {
    if (!S || !S.v || !inp.value) return;
    const v = S.v;
    const want = inp.value.slice(0, 16);
    if (want === (v.shot_at || "").slice(0, 16) || S.shotBusy === want) return;     // 같은 값 · 같은 값을 저장하는 중
    S.shotBusy = want;
    try {
      const r = await api(`/api/videos/${v.id}/shot`, { method: "PATCH", body: JSON.stringify({ shot_at: inp.value.length === 16 ? inp.value + ":00" : inp.value }) });
      if (S && S.v && S.v.id === v.id) S.v.shot_at = r.shot_at;
      ui.toast({ title: `${v.filename} 촬영 일시를 바꿨습니다`, sub: `${(r.before || "").replace("T", " ").slice(0, 16)} → ${(r.shot_at || "").replace("T", " ").slice(0, 16)}`, undo: r.change_id });
      if (S && S.o.onShot) try { S.o.onShot(r); } catch (e) {}
    } catch (e) { ui.error(e.message); const o = (v.shot_at || "").slice(0, 16); if (inp.resetShot) inp.resetShot(o); else inp.value = o; }
    finally { if (S && S.shotBusy === want) S.shotBusy = null; }
  }

  D.open = async function (o) {
    await species();
    const was = S ? { play: !!S.play, speed: S.speed } : null;    // 0927b: 재생 중에 이전/다음으로 넘어가면 그 영상도 재생
    if (S) { S.o.onClose = null; close(); }            // 이전/다음 — 창을 바꿀 뿐, 부른 화면을 다시 그리지 않는다
    S = { o, v: null, fi: 0, play: null, speed: was ? was.speed : 1, autoplay: !!(was && was.play) };
    const wrap = document.createElement("div");
    wrap.className = "dt-ovwrap" + (o.cls ? " " + o.cls : "");           // 0927b: cls = 창 모양(06 세부 종 고르기 「ssdt」)
    wrap.innerHTML = '<div class="dtm"><div class="placeholder">불러오는 중…</div></div>';
    document.body.appendChild(wrap);
    wrap.addEventListener("mousedown", (e) => { if (e.target === wrap && !o.keep) close(); });   // 0927b: keep = 바깥을 눌러도 닫지 않음(06 세부 종 고르기)
    document.addEventListener("keydown", onKey, true);
    await load();
  };

  async function load() {
    if (!S) return;
    let v;
    const url = `/api/videos/${S.o.id}`;                 // 0927b: vP = 미리 받아 둔 영상(06 세부 종 고르기가 다음 영상을 미리)
    try { v = await (S.o.vP ? S.o.vP.catch(() => api(url)) : api(url)); } catch (e) { ui.error(e.message); close(); return; }
    if (!S) return;
    S.v = v; S.boxItems = null;
    S.n = Math.max(1, (v.frames || []).length || v.n_frames || 1);
    S.fi = firstAnimal(v);                              // 0927 #14: 동물이 처음 보이는 프레임부터
    render();
    if (S.autoplay) { S.autoplay = false; toggle(); }
  }

  function close() {
    stop();
    const w = document.querySelector(".dt-ovwrap"); if (w) w.remove();
    document.removeEventListener("keydown", onKey, true);
    const cb = S && S.o.onClose; S = null;
    if (cb) try { cb(); } catch (e) {}
  }
  D.close = close;
  const apiObj = { close: () => close(), reload: () => load(),
                   fields: () => { const b = document.querySelector(".dt-ovwrap");
                     const sp = b.querySelector(".dt-sp"), c = b.querySelector(".dt-cnt"), su = b.querySelector(".plside [data-a=dsub], .dt-ovwrap-lite [data-a=dsub]");
                     return { species: sp ? sp.value : null, count: c ? Math.max(0, parseInt(c.value || "0", 10) || 0) : null,
                              sub: su ? su.dataset.sub : undefined,
                              rest: S && S.boxItems ? S.boxItems.slice(1).map((x) => ({ species: x.species, count: x.count, sub: x.sub || "" })) : undefined,
                              boxEdited: !!(S && S.boxItems), box: S && S.boxItems ? S.boxItems.slice() : undefined }; } };

  function onKey(e) {
    if (!S || document.querySelector(".ui-dlgwrap, .sp-pop, .ksl-pop:not(.inl)")) return;     // 0927b: 칸 안 세부 종 창(06)은 막지 않음
    const tag = (e.target.tagName || "").toLowerCase();
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); return; }
    if (tag === "input" || tag === "select" || tag === "textarea") return;
    const K = (id) => window.PREFS && PREFS.keyIs(e, id);
    if (e.key === "ArrowLeft" || K("fprev")) { e.preventDefault(); step(-1); }          // 0927b: A · D 프레임 · W · S 이전/다음 영상
    else if (e.key === "ArrowRight" || K("fnext")) { e.preventDefault(); step(1); }
    else if (K("vprev") && S.o.nav && S.o.nav.prev) { e.preventDefault(); S.o.nav.prev(); }
    else if (K("vnext") && S.o.nav && S.o.nav.next) { e.preventDefault(); S.o.nav.next(); }
    else if (e.key === " ") { e.preventDefault(); toggle(); }
    else if (S.o.keys && !e.ctrlKey && !e.metaKey && !e.altKey) {       // 0929(사용자 00:24): 부른 화면의 단축키(결과 일람 — 확인 · 보류 · 다음 검수대상)
      const id = Object.keys(S.o.keys).find((k) => K(k));
      if (id) { e.preventDefault(); if (!e.repeat) S.o.keys[id](); }
    }
  }

  function firstAnimal(v) {
    const i = (v.frames || []).findIndex((f) => (f.boxes || []).some((b) => !b.deleted));
    return i > 0 ? i : 0;
  }

  function frameUrl(i) { return `/api/videos/${S.v.id}/frames/${i}.jpg`; }

  function boxesSvg(f) {
    if (!f || !f.W) return "";
    return (f.boxes || []).map((b, i) => {
      if (b.deleted) return "";
      const sp = b.final_ko || b.cls_ko || "";
      const c = b.cls_conf, low = c != null && c < 0.7 && !b.final_ko;
      const col = colorOf(sp);
      const x = b.x / f.W * 100, y = b.y / f.H * 100, w = b.w / f.W * 100, h = b.h / f.H * 100;
      return `<div class="dt-box${b.det_id ? " act" : ""}${b.det_id && b.det_id === S.sel ? " pick" : ""}" data-det="${b.det_id || ""}" data-bi="${i}" style="left:${x}%;top:${y}%;width:${w}%;height:${h}%;border-color:${col}">
        <span class="dt-lb" style="background:${col}">${esc(KSL.boxName(sp, b.sub_name))}${c != null && !b.added ? ` <b class="${low ? "lo" : ""}">${Math.round(c * 100)}%</b>` : ""}${b.added ? " (추가)" : ""}</span></div>`;
    }).join("");
  }

  function stripH() {
    const fc = S.v.frame_counts || [];
    const mx = Math.max(1, ...fc);
    return Array.from({ length: S.n }, (_, i) =>
      `<i data-f="${i}" class="${i === S.fi ? "on" : ""}" style="height:${Math.max(12, (fc[i] || 0) / mx * 100)}%"></i>`).join("");
  }

  function render() {
    const w = document.querySelector(".dt-ovwrap .dtm"); if (!w || !S) return;
    const v = S.v, o = S.o;
    const f = (v.frames || [])[S.fi];
    const nav = o.nav;
    w.innerHTML = `<div class="mh"><span class="ctxtag">${esc(o.ctx || "")}</span><h2 class="m">${esc(v.filename)}</h2>
        <span class="sub">${esc(o.sub || "")}</span><button type="button" class="x" data-a="close" title="닫기(Esc)">×</button></div>
      <div class="mb pl">
        <div class="plstage${window.PREFS ? PREFS.nightClass(!!S.v.is_night) : ""}"><div class="dt-fit"><img class="dt-img" src="${frameUrl(S.fi)}" alt=""><div class="dt-boxes">${boxesSvg(f)}</div></div>
          <div class="hud"><span class="hudchip m">프레임 ${S.fi + 1} / ${S.n}</span></div></div>
        <div class="plside">${o.side ? o.side(v, apiObj) : ""}</div>
      </div>
      <div class="plbar">
        <button type="button" class="tbtn" data-a="prev" title="이전 프레임(←)">이전</button>
        <button type="button" class="tbtn" data-a="play">${S.play ? "정지" : "재생"}</button>
        <button type="button" class="tbtn" data-a="next" title="다음 프레임(→)">다음</button>
        <div class="dt-strip">${stripH()}</div>
        <select class="inp dt-speed">${[0.5, 1, 2].map((s) => `<option value="${s}"${s === S.speed ? " selected" : ""}>${s}×</option>`).join("")}</select>
        ${nav ? `<div class="tsep"></div><button type="button" class="btn tiny" data-a="nprev"${nav.prev ? "" : " disabled"}>${esc(nav.label[0])}</button>
          <span class="sub m">${esc(nav.pos || "")}</span>
          <button type="button" class="btn tiny" data-a="nnext"${nav.next ? "" : " disabled"}>${esc(nav.label[1])}</button>` : ""}
      </div>`;
    w.onclick = onClick;
    bindBoxes(w.querySelector(".plstage"));
    bindStrip(w.querySelector(".dt-strip"));
    const im = w.querySelector(".dt-img"); if (im) im.onload = fit;
    fit();
    const sp = w.querySelector(".dt-speed"); if (sp) sp.onchange = () => { S.speed = +sp.value; if (S.play) { stop(); toggle(); } };
    const cn = w.querySelector(".plside .dt-cnt"); if (cn && o.onEdit) cn.oninput = () => o.onEdit(apiObj.fields());
    if (o.bind) o.bind(w.querySelector(".plside"), v, apiObj);
    const si = w.querySelector(".plside .dt-shotin"); if (si) ui.shotInput(si, saveShot);   // 0927b #31 · 0928 #22: 키보드로 치면 Enter · 칸을 떠날 때 한 번
  }

  /* 프레임을 무대 크기에 맞춰 키운다(비율 그대로) — 박스 칸이 그림과 같은 크기라 좌표(%)가 그대로 맞는다 */
  function fit() {
    const w = document.querySelector(".dt-ovwrap"); if (!w || !S) return;
    const st = w.querySelector(".plstage"), box = w.querySelector(".dt-fit"), im = w.querySelector(".dt-img");
    if (!st || !box) return;
    const f = (S.v.frames || [])[S.fi] || {};
    const W = f.W || (im && im.naturalWidth) || 16, H = f.H || (im && im.naturalHeight) || 9;
    const sw = st.clientWidth - 8, sh = st.clientHeight - 8;
    const k = Math.min(sw / W, sh / H);
    box.style.width = Math.floor(W * k) + "px"; box.style.height = Math.floor(H * k) + "px";
  }
  addEventListener("resize", fit);

  function showFrame() {
    const w = document.querySelector(".dt-ovwrap"); if (!w || !S) return;
    const f = (S.v.frames || [])[S.fi];
    const im = w.querySelector(".dt-img"); if (im) im.src = frameUrl(S.fi);
    const bx = w.querySelector(".dt-boxes"); if (bx) bx.innerHTML = boxesSvg(f);
    const hc = w.querySelector(".hudchip"); if (hc) hc.textContent = `프레임 ${S.fi + 1} / ${S.n}`;
    w.querySelectorAll(".dt-strip i").forEach((el, i) => el.classList.toggle("on", i === S.fi));
  }
  function step(d) {
    if (!S) return;
    let i = S.fi + d;
    if (i >= S.n) i = S.play ? 0 : S.n - 1;
    if (i < 0) i = 0;
    S.fi = i; showFrame();
  }
  const playBtn = () => { const b = document.querySelector('.dt-ovwrap [data-a="play"]'); if (b) b.textContent = S && S.play ? "정지" : "재생"; };
  function stop() { if (S && S.play) { clearInterval(S.play); S.play = null; } playBtn(); }
  function toggle() {                                   // 재생 = 끝나면 처음부터 반복. 창을 다시 그리지 않는다(고치던 칸 유지)
    if (!S) return;
    if (S.play) return stop();
    for (let i = 0; i < S.n; i++) { const im = new Image(); im.src = frameUrl(i); }   // 미리 받아 둔다(깜빡임 방지)
    S.play = setInterval(() => { if (!S) return; S.fi = (S.fi + 1) % S.n; showFrame(); }, 1000 / S.speed);   // 1초 1장 = 실제 시간
    playBtn();
  }
  /* 재생 막대 — 누른 자리의 프레임으로, 누른 채 끌면 따라감 */
  function bindStrip(el) {
    if (!el) return;
    const at = (x) => { const r = el.getBoundingClientRect(); return Math.max(0, Math.min(S.n - 1, Math.floor((x - r.left) / r.width * S.n))); };
    el.addEventListener("mousedown", (e) => {
      if (e.button !== 0 || !S) return;
      e.preventDefault();
      const go = (x) => { if (!S) return; const i = at(x); if (i !== S.fi) { S.fi = i; showFrame(); } };
      go(e.clientX);
      const mv = (ev) => go(ev.clientX);
      const up = () => { removeEventListener("mousemove", mv); removeEventListener("mouseup", up); };
      addEventListener("mousemove", mv); addEventListener("mouseup", up);
    });
  }
  D.step = step;

  /* ---- 0927: 상세 창 박스 고치기(05 개별 검수와 같은 동작) ---- */
  const hint = () => (S && S.o.saveHint) || "[수정 저장]으로 결과 저장";          // 0927b: 06 세부 종 고르기 = 자동 확정 때 저장
  const boxOf = (el) => { const f = (S.v.frames || [])[S.fi] || {}; return (f.boxes || [])[+el.dataset.bi]; };
  const boxNo = (bi) => { const f = (S.v.frames || [])[S.fi] || {}; return (f.boxes || []).slice(0, bi + 1).filter((x) => !x.deleted).length; };
  function bindBoxes(st) {
    if (!st) return;
    st.addEventListener("click", (e) => { const el = e.target.closest(".dt-box.act"); if (el) { e.stopPropagation(); boxSpecies(el); } });
    st.addEventListener("contextmenu", (e) => { const el = e.target.closest(".dt-box.act"); if (!el) return; e.preventDefault(); boxSubPick(el); });
  }
  function mark(el) { S.sel = el ? +el.dataset.det : null; document.querySelectorAll(".dt-ovwrap .dt-box").forEach((x) => x.classList.toggle("pick", x === el)); }
  async function boxSpecies(el) {
    const b = boxOf(el); if (!b || !b.det_id) return;
    stop(); mark(el);
    const sp = b.final_ko || b.cls_ko || "", c = b.cls_conf;
    const n = await KSL.pickSpecies(el, { cur: sp, title: `개체 #${boxNo(+el.dataset.bi)}`, lo: c != null && c < 0.7 && !b.final_ko,
      right: b.added ? "직접 그림" : c != null ? Math.round(c * 100) + "% 확신" : "", del: "개체 삭제", lists: await species() });
    if (!S) return;
    mark(null);
    if (!n || n === sp) return;
    try {
      if (n === "__del") {
        const r = await api(`/api/detections/${b.det_id}`, { method: "DELETE" });
        ui.toast({ title: "개체를 삭제했습니다", sub: `AI 학습 후보(오검출)로 담았습니다 · ${hint()}`, undo: r.undo_id });
        return await afterBox(r.suggest_items);
      }
      const r = await api(`/api/detections/${b.det_id}`, { method: "PATCH", body: JSON.stringify({ species: n }) });
      ui.toast({ title: "개체 종을 바꿨습니다", sub: `${sp} → ${n}${r.n_boxes > 1 ? ` · 같은 개체 박스 ${r.n_boxes}개` : ""} · ${hint()}`, undo: r.undo_id });
      await afterBox(r.suggest_items);
      if (KSL.isGroup(n)) { const el2 = document.querySelector(`.dt-ovwrap .dt-box[data-det="${b.det_id}"]`); if (el2) boxSubPick(el2); }
    } catch (err) { ui.error(err.message); }
  }
  async function boxSubPick(el) {
    const b = boxOf(el); if (!b || !b.det_id) return;
    const sp = b.final_ko || b.cls_ko || "";
    if (!KSL.isGroup(sp)) return ui.toast({ tone: "info", title: `${sp}은 세부 종이 없습니다`, sub: "종을 고치려면 박스를 왼쪽 클릭하세요" });
    stop(); mark(el);
    const r = await KSL.pickSub(el, sp, b.sub || null);
    if (!S) return;
    mark(null);
    if (!r) return;
    const nsub = r.clear ? "" : r.ktsn;
    const scope = await KSL.subScope(S.v.frames, sp, r.clear ? "동정 안 함" : r.name_ko);    // 0927b: 여러 개체면 모두에 적용할지
    if (!scope || !S) return;
    if (nsub === (b.sub || "") && scope !== "all") return;
    try {
      const x = await api(`/api/detections/${b.det_id}`, { method: "PATCH", body: JSON.stringify({ sub: nsub, sub_scope: scope }) });
      ui.toast({ title: `개체 → ${r.clear ? `${sp} (동정 안 함)` : r.name_ko}`, sub: (x.n_boxes > 1 ? `${x.scope === "all" ? `${sp} 박스` : "같은 개체 박스"} ${x.n_boxes}개 · ` : "") + hint(), undo: x.undo_id, ms: 4000 });
      await afterBox(x.suggest_items);
    } catch (err) { ui.error(err.message); }
  }
  /* 박스를 고친 뒤 — 프레임 다시 받고, 오른쪽 결과 칸 = 박스 기준 줄(첫 줄은 칸, 둘째 줄부터 「함께」) */
  async function afterBox(sug) {
    if (!S) return;
    try { const v = await api(`/api/videos/${S.o.id}`); if (S) S.v = v; } catch (e) {}
    if (!S) return;
    const rows = (sug || []).filter((x) => x.count > 0 && x.species !== "빈영상");
    S.boxItems = rows.length ? rows : [{ species: "빈영상", count: 0, sub: "" }];
    const side = document.querySelector(".dt-ovwrap .plside");
    const first = S.boxItems[0], btn = side && side.querySelector(".dt-sp");
    if (btn) {
      btn.value = first.species; btn.textContent = first.species;
      const sf = side.querySelector(".dt-subf"); if (sf) sf.remove();
      if (KSL.isGroup(first.species)) btn.closest(".field").insertAdjacentHTML("afterend", subFieldH(first.species, first));
      const c = side.querySelector(".dt-cnt"); if (c) c.value = first.species === "빈영상" ? 0 : first.count;
      let rest = side.querySelector(".dt-rest");
      const txt = S.boxItems.slice(1).map((x) => `${x.sub_name || x.species} ${x.count}`).join(" · ");
      side.querySelectorAll(".dt-with").forEach((x) => (x.style.display = "none"));
      if (!rest && c) { c.closest(".field").insertAdjacentHTML("afterend", '<div class="fm dt-rest"><span>함께</span><b></b></div>'); rest = side.querySelector(".dt-rest"); }
      if (rest) { rest.style.display = txt ? "" : "none"; rest.querySelector("b").textContent = txt; }
    }
    showFrame();
    const sb = document.querySelector(".dt-ovwrap .dt-strip"); if (sb) sb.innerHTML = stripH();
    if (S.o.onEdit) S.o.onEdit(apiObj.fields());
  }

  /* 종 칸(상세 창 · 결과 일람 [수정] 창) → 종 창. 상세 창이면 상위 분류군을 고른 뒤 세부 종 창을 이어서(#12) */
  async function pickDt(btn) {
    stop();
    const box = btn.closest(".plside, .dt-ovwrap-lite") || document;
    const n = await KSL.pickSpecies(btn, { at: "below", cur: btn.value || null, empty: true, title: S ? "확정 결과" : "종",
      right: "", lists: await species() });
    if (!n || n === btn.value) return;
    btn.value = n; btn.textContent = n;
    const c = box.querySelector(".dt-cnt");
    if (c && n === "빈영상") c.value = 0; else if (c && +c.value === 0) c.value = 1;
    const sf = box.querySelector(".dt-subf");                      // 종을 바꾸면 세부 종은 지운다
    if (sf) sf.remove();
    if (KSL.isGroup(n)) btn.closest(".field").insertAdjacentHTML("afterend", subFieldH(n, {}));
    if (S && S.o.onEdit && box !== document && box.classList.contains("plside")) S.o.onEdit(apiObj.fields());
    if (S) showFrame();
    const chip = KSL.isGroup(n) && S && box.querySelector("[data-a=dsub]");
    if (chip) chip.click();
  }
  document.addEventListener("click", (e) => { const b = e.target.closest(".dt-sp.pick"); if (b) { e.preventDefault(); pickDt(b); } });

  /* 저장 전 경고 — 세부 종을 안 고른 상위 분류군(#9). true = 그대로 저장 */
  D.warnSubs = async (dapi) => {
    const f = dapi.fields();
    const w = await KSL.warnSubs([{ species: f.species, sub: f.sub }].concat((f.rest || []).map((x) => ({ ...x, sub_name: x.sub ? x.sub : null }))));
    if (w === "go") return true;
    if (w === 0) { const c = document.querySelector(".dt-ovwrap .plside [data-a=dsub]"); if (c) c.click(); }
    else if (w !== null) ui.toast({ tone: "info", title: "세부 종은 그 박스를 오른쪽 클릭해 고르세요" });   // 둘째 줄부터 = 박스 기준
    return false;
  };

  function onClick(e) {
    const t = e.target.closest("[data-a],[data-f]");
    if (!t || !S) return;
    if (t.closest(".dt-strip")) return;               // bindStrip
    const a = t.dataset.a;
    if (a === "dsub") {                                                  // 0926: 세부 종 창
      const cur = t.dataset.sub || null;
      KSL.pickSub(t, t.dataset.sp, cur).then((r) => {
        if (!r || !S) return;
        const it = r.clear ? {} : { sub: r.ktsn, sub_name: r.name_ko, grade: r.grade, natmon: r.natmon };
        t.outerHTML = KSL.chip(it, `data-a="dsub" data-sub="${esc(it.sub || "")}" data-sp="${esc(t.dataset.sp)}"`);
        if (S.o.onEdit) S.o.onEdit(apiObj.fields());
        showFrame();
      });
      return;
    }
    if (a === "close") return close();
    if (a === "prev") return step(-1);
    if (a === "next") return step(1);
    if (a === "play") return toggle();
    if (a === "nprev" && S.o.nav && S.o.nav.prev) return S.o.nav.prev();
    if (a === "nnext" && S.o.nav && S.o.nav.next) return S.o.nav.next();
  }
})();
