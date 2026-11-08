/* S5c: 07 결과 일람 · 07-1(자동 처리분 필터) · 08 영상 상세(결과 일람에서) — 0924 목업 screenReviewScan · screenDetailScan.
   API(S4): GET /api/videos?status=confirmed(&batch_id · from · to · camera) · GET /api/changes?entity=video ·
   POST /api/observations/verify(사후 확인) · PATCH /api/videos/{id}/review(수정 · 보류로). 새 API 없음.
   주소: #scan · #scan?batch_id=…(06-1 [훑어보기]) · #scan?from=…&to=…
   0927 #8: 상자 = 세부 종이 있으면 세부 종끼리(머리에 상위 분류군), 세부 종을 안 고른 상위 분류군은 「세부 종 미동정」 */
(function () {
  const esc = (s) => ui.esc(s == null ? "" : String(s));
  const nf = (n) => Number(n || 0).toLocaleString("ko-KR");
  const mdhm = (t) => (t ? t.slice(5, 16).replace("T", " ") : "");
  const pct = (c) => (c == null ? "—" : Math.round(c * 100) + "%");
  const SC = (window.SCAN = { p: {}, items: [], flat: [] });
  const $v = () => document.getElementById("view");
  const EMPTY = "빈영상";
  const gk = (f) => f.sub_name || f.species;                           // 상자 열쇠 = 세부 종 · 없으면 종

  /* 한 영상의 AI 판정 · 확정 결과 · 무엇을 고쳤는지 */
  const subChanged = (f0, f) => f.sub !== undefined && (f.sub || "") !== (f0.sub || "");
  const subName = () => { const b = document.querySelector(".dt-ovwrap [data-a=dsub] b"); return b ? b.textContent : ""; };
  function judge(it) {
    const ai = it.ai || {};
    const aiSp = ai.species || EMPTY;
    const fin = (it.final && it.final.length) ? it.final : [{ species: aiSp, count: aiSp === EMPTY ? 0 : ((ai.counts || {})[aiSp] || 1) }];
    const f0 = fin[0];
    const aiCnt = aiSp === EMPTY ? 0 : ((ai.counts || {})[f0.species] || (ai.counts || {})[aiSp] || 1);
    /* 0929(사용자 00:23 「AI가 틀린 영상에 빈영상 → 동물이 반영 안 됨」): 전에는 it.species(확정 종까지 든 이름 목록)와 비교해
       빈영상 → 동물 · 종을 더한 영상이 「그대로」로 셌다. AI 판정 = 개체수 표의 종(없으면 대표 종) · 일괄 처리 방식(대표 종 + 개체수 표) 둘 중 하나와 같으면 그대로 */
    const key = (xs) => [...new Set(xs)].sort().join("|");
    const aiC = Object.entries(ai.counts || {}).filter(([k, n]) => k !== EMPTY && k !== "배경" && n > 0).map(([k]) => k);
    const a1 = aiSp === EMPTY ? [EMPTY] : (aiC.length ? aiC : [aiSp]);
    const a2 = aiSp === EMPTY ? [EMPTY] : [aiSp].concat(aiC);
    const finNames = key(fin.map((x) => x.species));
    const spFix = finNames !== key(a1) && finNames !== key(a2);
    const cntFix = !spFix && f0.species !== EMPTY && aiCnt !== f0.count;
    return { aiSp, aiCnt, fin, f0, spFix, cntFix };
  }
  SC.judge = judge;

  function tabsH(on) {
    return `<div class="rtabs"><span data-go="review" class="${on === "review" ? "on" : ""}">개별 검수</span>
      <span data-go="scan" class="${on === "scan" ? "on" : ""}">결과 일람</span>
      <span data-go="hold" class="${on === "hold" ? "on" : ""}">보류함</span></div>`;
  }
  window.REVIEW_TABS = tabsH;
  document.addEventListener("click", (e) => {
    const t = e.target.closest(".rtabs [data-go]"); if (t) navigateBack(t.dataset.go);      // 0927 #16: 탭마다 마지막 조건
  });

  async function viewScan(p) {
    SC.p = { ...(p || {}) };
    try { await DETAIL.species(); } catch (e) {}                       // 세부 종 상위 분류군(KSL.isGroup)
    const q = { status: "confirmed", sort: "shot" };
    for (const k of ["batch_id", "from", "to", "camera", "upload_id", "ai_version"]) if (SC.p[k]) q[k] = SC.p[k];
    const tok = (SC.tok = (SC.tok || 0) + 1);
    let d, ch;
    try { [d, ch] = await Promise.all([apiAll("/api/videos", q, 20000, () => tok !== SC.tok), api("/api/changes?entity=video&limit=300").catch(() => ({ items: [] }))]); }
    catch (e) { ui.error(e.message); return; }
    if (!d || tok !== SC.tok) return;
    SC.shown = SC.shown && SC.shownKey === JSON.stringify(q) ? SC.shown : {};         // 상자마다 펼친 장수(같은 조건이면 유지)
    SC.shownKey = JSON.stringify(q);
    if (SC.p.fixed) { d.items = d.items.filter((it) => judge(it).spFix); d.total = d.items.length; }   // S5e: 16 → 종이 수정된 영상만
    SC.items = d.items; SC.total = d.total;
    const ids = new Set(d.items.map((x) => x.id));
    SC.log = (ch.items || []).filter((c) => ids.has(c.video_id) && !c.batch_id && !c.undone_at && c.field === "review");
    /* 확정 결과(첫 종)별 상자 — 많은 종부터, 빈영상은 맨 뒤 */
    const groups = {};
    SC.base = {};
    d.items.forEach((it) => judge(it).fin.forEach((f) => { const k = gk(f); SC.base[k] = f.species; (groups[k] = groups[k] || []).push(it); }));   // 여러 종 영상은 종마다
    SC.groups = Object.entries(groups).sort((a, b) => (a[0] === EMPTY) - (b[0] === EMPTY) || b[1].length - a[1].length);
    const seen = new Set();
    SC.flat = SC.groups.flatMap((g) => g[1]).filter((it) => !seen.has(it.id) && seen.add(it.id));
    const js = d.items.map(judge);
    const st = { seen: d.items.length, sp: js.filter((j) => j.spFix).length, cnt: js.filter((j) => j.cntFix).length };
    const chips = [];
    if (SC.p.batch_id) chips.push(["batch_id", "자동 처리 " + batchLabel(SC.p.batch_id)]);
    if (SC.p.from || SC.p.to) chips.push(["from", `${SC.p.from || "…"} ~ ${SC.p.to || "…"}`]);
    if (SC.p.upload_id) chips.push(["upload_id", "업로드 #" + SC.p.upload_id]);
    if (SC.p.ai_version) chips.push(["ai_version", "AI " + SC.p.ai_version]);
    if (SC.p.fixed) chips.push(["fixed", "종이 수정된 영상"]);
    $v().innerHTML = `<div class="hv scan">
      <div class="ph">${tabsH("scan")}
        ${chips.map(([k, l]) => `<span class="chip x" data-x="${k}">${esc(l)} ✕</span>`).join("")}
        <span class="sub m">${nf(d.total)}편</span>
        <div class="right"><select class="inp" id="sc-range"><option value="">전체 기간</option>
          <option value="m0">이번 달</option><option value="m3">최근 3개월</option><option value="y">올해</option></select></div></div>
      <div class="scan-body">
        <aside class="scan-side">
          <div class="vstat"><h4>AI가 틀린 영상</h4>
            <div class="vbig"><b class="m">${nf(st.sp)}</b><u>편 / ${nf(st.seen)}편</u><span class="pc">${st.seen ? (st.sp / st.seen * 100).toFixed(1) : "0.0"}%</span></div>
            <div class="vbar">${barH(st)}</div>
            <div class="vlg"><span><i style="background:#93B9A1"></i>AI 판정 그대로 확정<b>${nf(st.seen - st.sp - st.cnt)}</b></span>
              <span><i style="background:#E0A33E"></i>종 수정<b>${nf(st.sp)}</b></span>
              <span><i style="background:#F3D39B"></i>개체수 수정<b>${nf(st.cnt)}</b></span></div></div>
          <div class="vlog"><h4>수정 기록</h4>${logH()}</div>
        </aside>
        <div class="scan-main${SC.box === false ? " nobb" : ""}">${SC.groups.length ? jumpH() + SC.groups.map(groupH).join("") : '<div class="wk-empty">확정된 영상이 없습니다.</div>'}</div>
      </div></div>`;
    const v = $v();
    v.querySelectorAll("img").forEach((im) => { im.onerror = () => im.remove(); });
    v.querySelector(".scan").onclick = onClick;
    v.querySelector("#sc-range").onchange = (e) => {
      const now = new Date(), y = now.getFullYear(), m = now.getMonth();
      const ym = (yy, mm) => { const d0 = new Date(yy, mm, 1); return `${d0.getFullYear()}-${String(d0.getMonth() + 1).padStart(2, "0")}`; };
      const k = e.target.value, p2 = { ...SC.p };
      delete p2.from; delete p2.to;
      if (k === "m0") p2.from = ym(y, m);
      if (k === "m3") p2.from = ym(y, m - 2);
      if (k === "y") p2.from = `${y}-01`;
      navigate("scan", p2);
    };
  }
  window.viewScan = viewScan;

  function batchLabel(b) {                   // auto-20260916T140512-3 → 09-16 14:05
    const m = /auto-(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})/.exec(b || "");
    return m ? `${m[2]}-${m[3]} ${m[4]}:${m[5]}` : b;
  }
  function barH(st) {
    const t = st.seen || 1, ok = st.seen - st.sp - st.cnt;
    return `<i style="width:${(ok / t * 100).toFixed(1)}%;background:#93B9A1"></i><i style="width:${Math.max(st.sp ? 1.2 : 0, st.sp / t * 100).toFixed(1)}%;background:#E0A33E"></i><i style="width:${Math.max(st.cnt ? 1.2 : 0, st.cnt / t * 100).toFixed(1)}%;background:#F3D39B"></i>`;
  }
  function logH() {
    if (!SC.log.length) return '<div class="sub">아직 없습니다.</div>';
    return SC.log.map((c, i) => `<div class="lgr${i >= 5 ? " hid" : ""}" data-v="${c.video_id}"><span class="fn m">${esc((c.filename || "").replace(/\.[^.]+$/, ""))}</span>
      <span class="ch">${esc(c.text || "")}</span><span class="m sub">${esc(mdhm(c.at))}</span></div>`).join("") +
      (SC.log.length > 5 ? `<span class="linkb" data-a="more">나머지 ${nf(SC.log.length - 5)}건 펼치기</span>` : "");
  }

  /* 바로가기 칩 줄 + [박스 표시](0924 목업 gjump · scanBox — 0927 사용자 결정으로 구현). 칩 = 상자(세부 종)마다 편수, 누르면 그 상자로 */
  function jumpH() {
    const col = (sp) => (window.PREFS ? PREFS.color(SC.base[sp] || sp) : "#999");
    return `<div class="sc-jump"><span class="gl">바로가기</span>${SC.groups.map(([sp, l]) => `<span class="gj" data-a="jump" data-sp="${esc(sp)}"><i style="background:${sp === EMPTY ? "var(--line)" : col(sp)}"></i>${esc(sp)} <b class="m">${nf(l.length)}</b></span>`).join("")}
      <span class="chip sc-boxt${SC.box === false ? "" : " on"}" data-a="boxt">박스 표시</span></div>`;
  }

  const PAGE = 48;                                         // 상자마다 먼저 그리는 장수 — 나머지는 [더 보기]
  function groupH([sp, list]) {
    const n = Math.min(list.length, SC.shown[sp] || PAGE);
    const base = SC.base[sp] || sp;
    const note = base !== sp ? base : window.KSL && KSL.isGroup(sp) ? "세부 종 미동정" : "";
    return `<section class="sgrp" data-sp="${esc(sp)}"><div class="sgh"><b>${esc(sp)}</b>${note ? `<span class="sub">${esc(note)}</span>` : ""}<span class="m sub">${nf(list.length)}편</span></div>
      <div class="sgrid">${list.slice(0, n).map((it) => cardH(it, sp)).join("")}</div>
      ${n < list.length ? `<span class="linkb sgmore" data-a="gmore">${nf(Math.min(PAGE * 4, list.length - n))}편 더 보기 <span class="sub">(남은 ${nf(list.length - n)}편)</span></span>` : ""}</section>`;
  }
  function cardH(it, sp) {
    const j = judge(it);
    const fx = j.fin.find((f) => gk(f) === sp) || j.f0;               // 이 상자의 종(세부 종)
    const th = (it.thumbs || []).find((t) => t.species === fx.species) || (it.thumbs || [])[0];
    const img = th && th.url ? th.url : `/api/videos/${it.id}/frames/0.jpg`;
    const low = it.ai && it.ai.conf != null && it.ai.conf < 0.7;
    const foot = j.spFix ? `<span class="mod">수정됨 <s>${esc(j.aiSp)}</s> → ${esc(j.f0.species)}</span>`
      : j.cntFix ? `<span class="mod">수정됨 개체수 <s>${nf(j.aiCnt)}</s> → ${nf(j.f0.count)}</span>`
      : `${it.how === "auto" ? "자동 확정" : "작업자 검수"}${it.verified ? '<span class="ok">✓ 확인</span>' : ""}`;
    const multi = j.fin.length > 1 ? ` <span class="sub">${j.fin.indexOf(fx) + 1}/${j.fin.length}</span>` : "";
    return `<div class="scard ${it.how || "auto"}" data-v="${it.id}">
      <div class="im"><img loading="lazy" src="${esc(img)}" alt="">${(th && th.boxes || []).map((b) => `<i class="bb" style="left:${(b.x * 100).toFixed(1)}%;top:${(b.y * 100).toFixed(1)}%;width:${(b.w * 100).toFixed(1)}%;height:${(b.h * 100).toFixed(1)}%"></i>`).join("")}
        <span class="fr">${esc((it.filename || "").replace(/\.[^.]+$/, ""))}</span>${it.shot_at ? `<span class="ts">${esc(mdhm(it.shot_at))}</span>` : ""}</div>
      <div class="rs"><span class="sp">${esc(gk(fx))}</span>${fx.species !== EMPTY ? `<span class="ct">${nf(fx.count)}</span>` : ""}${multi}${it.protected ? '<span class="prot">※</span>' : ""}
        <span class="cf${low ? " lo" : ""}">${j.aiSp === EMPTY ? "—" : pct(it.ai.conf)}</span></div>
      <div class="wy">${foot}<span class="edbtn" data-a="edit">수정</span></div></div>`;
  }

  async function onClick(e) {
    const x = e.target.closest("[data-x]");
    if (x) { const p2 = { ...SC.p }; delete p2[x.dataset.x]; if (x.dataset.x === "from") delete p2.to; return navigate("scan", p2); }
    const a = e.target.closest("[data-a]");
    if (a && a.dataset.a === "gmore") {                                                // 상자 더 보기
      const sec = a.closest(".sgrp"), sp = sec.dataset.sp, g = SC.groups.find((x) => x[0] === sp); if (!g) return;
      const n0 = Math.min(g[1].length, SC.shown[sp] || PAGE), n1 = Math.min(g[1].length, n0 + PAGE * 4);
      SC.shown[sp] = n1;
      sec.querySelector(".sgrid").insertAdjacentHTML("beforeend", g[1].slice(n0, n1).map((it) => cardH(it, sp)).join(""));
      sec.querySelectorAll(".sgrid img").forEach((im) => { if (!im.onerror) im.onerror = () => im.remove(); });
      if (n1 >= g[1].length) a.remove();
      else a.innerHTML = `${nf(Math.min(PAGE * 4, g[1].length - n1))}편 더 보기 <span class="sub">(남은 ${nf(g[1].length - n1)}편)</span>`;
      return;
    }
    if (a && a.dataset.a === "jump") {                                                 // 바로가기
      const sec = [...document.querySelectorAll(".scan-main .sgrp")].find((x) => x.dataset.sp === a.dataset.sp);
      if (sec) sec.scrollIntoView({ block: "start", behavior: "smooth" });
      return;
    }
    if (a && a.dataset.a === "boxt") {                                                 // 박스 표시 켜기 · 끄기(이 화면에서만)
      SC.box = SC.box === false; a.classList.toggle("on", SC.box !== false);
      document.querySelector(".scan-main").classList.toggle("nobb", SC.box === false);
      return;
    }
    if (a && a.dataset.a === "more") { document.querySelectorAll(".vlog .lgr.hid").forEach((el) => el.classList.remove("hid")); a.remove(); return; }
    const lg = e.target.closest(".lgr");
    if (lg) return openById(+lg.dataset.v);                                            // S-8: 수정 기록 → 상세
    const card = e.target.closest(".scard"); if (!card) return;
    const id = +card.dataset.v;
    if (a && a.dataset.a === "edit") return quickEdit(id, a);                          // S-34
    return openById(id);                                                               // S-20 → 08
  }

  /* S-34 썸네일 [수정] — 상세 창 없이 종 · 개체수만 */
  async function quickEdit(id) {
    const it = SC.items.find((x) => x.id === id); if (!it) return;
    await DETAIL.species();
    const j = judge(it);
    const r = await ui.dialog({ icon: "✎", title: `${it.filename} 수정`, w: 360, html: `<div class="dt-ovwrap-lite">${DETAIL.spField(j.f0.species, j.f0.count)}</div>`,
      buttons: [{ label: "취소", value: null }, { label: "수정 저장", primary: true,
        value: (box) => ({ species: box.querySelector(".dt-sp").value, count: +box.querySelector(".dt-cnt").value || 0 }) }] });
    if (!r || r.species === "__custom") return;
    await save(it, r);
    viewScan(SC.p);
  }

  async function save(it, f) {
    const j = judge(it);
    const first = { species: f.species, count: f.species === EMPTY ? 0 : f.count };
    if (f.sub !== undefined) first.sub = f.sub;                      // 0926: 세부 종('' = 지움)
    const rest = f.rest !== undefined ? f.rest : j.fin.slice(1).map((x) => ({ species: x.species, count: x.count, sub: x.sub || "" }));
    const items = [first].concat(rest);                                // 0927: 줄 = (종, 세부 종) — 세부 종도 함께
    const r = await api(`/api/videos/${it.id}/review`, { method: "PATCH", body: JSON.stringify({ status: "confirmed", items }) });
    const what = f.boxEdited ? "박스 기준으로 결과를 바꿨습니다" : f.species !== j.f0.species ? `${j.f0.species} → ${f.species}`
      : subChanged(j.f0, f) ? `세부 종 → ${f.sub ? subName() : "동정 안 함"}` : `개체수 ${nf(j.f0.count)} → ${nf(f.count)}`;
    ui.toast({ title: `${it.filename} 수정했습니다`, sub: what, undo: r && r.undo_id });
    return r;
  }

  /* ---------------------------------------------------------------- 08 영상 상세(결과 일람에서) */
  function openById(id) { const i = SC.flat.findIndex((x) => x.id === id); if (i >= 0) openDetail(i); }
  function openDetail(i) {
    const it = SC.flat[i]; if (!it) return;
    const j = judge(it);
    let edited = false;
    const kb = (id) => (window.PREFS ? ` (${PREFS.keyLabel(id)})` : "");
    const btnLbl = () => (edited ? "수정 저장" : (it.verified ? "✓ 확인됨 · 다음 영상" : "✓ 확인 · 다음 영상")) + kb("confirm");
    const clickS = (s) => { const b = document.querySelector(`.dt-ovwrap [data-s="${s}"]`); if (b && !b.disabled) b.click(); };
    DETAIL.open({
      id: it.id, ctx: "결과 일람",
      sub: [it.camera, it.shot_at ? it.shot_at.slice(0, 16).replace("T", " ") : null, it.duration_sec ? Math.round(it.duration_sec) + "초" : null,
            it.reviewer ? `${mdhm(it.reviewed_at)} ${it.reviewer} 확정` : null].filter(Boolean).join(" · "),
      nav: { pos: `${i + 1} / ${SC.flat.length}`, label: ["이전 영상", "다음 영상"],
             prev: i > 0 ? () => openDetail(i - 1) : null, next: i < SC.flat.length - 1 ? () => openDetail(i + 1) : null },
      onEdit: (f) => {
        edited = f.boxEdited || f.species !== j.f0.species || (f.species !== EMPTY && f.count !== j.f0.count) || subChanged(j.f0, f);
        const b = document.querySelector('.dt-ovwrap [data-s="main"]'); if (b) b.textContent = btnLbl();
        const d = document.querySelector(".dt-ovwrap .dt-diff");
        if (d) d.textContent = !edited ? "" : f.boxEdited ? "박스 기준으로 바뀜" : f.species !== j.f0.species ? `${j.f0.species} → ${f.species}`
          : subChanged(j.f0, f) ? `세부 종 → ${f.sub ? subName() : "동정 안 함"}` : `개체수 ${j.f0.count} → ${f.count}`;
      },
      keys: {                                                                          // 0929(사용자 00:24): 결과 일람에서도 단축키
        confirm: () => clickS("main"),                                                 // 확인 후 다음 = [✓ 확인 · 다음 영상] · 고쳤으면 [수정 저장]
        hold: () => clickS("hold"),                                                    // 보류 = [보류로 보내기]
        next: () => {                                                                  // 다음 검수대상 = 뒤쪽의 아직 확인 안 한 영상
          const j = SC.flat.findIndex((x, k) => k > i && x.verified === false);
          if (j >= 0) openDetail(j); else ui.toast({ title: "뒤에 확인하지 않은 영상이 없습니다", ms: 2000 });
        },
      },
      onShot: (r) => { it.shot_at = r.shot_at; },                                   // 0927b #31: 촬영 일시 고침
      side: () => `<div class="sect"><h4>확정 결과</h4>${DETAIL.spField(j.f0.species, j.f0.count, j.f0)}
          ${j.fin.length > 1 ? `<div class="fm dt-with"><span>함께 확정</span><b>${esc(j.fin.slice(1).map((x) => `${x.sub_name || x.species} ${x.count}`).join(" · "))}</b></div>` : ""}
          ${DETAIL.shotField(it.shot_at)}
          <div class="fm"><span>AI 판정</span><b>${esc(j.aiSp)}${j.aiSp !== EMPTY ? ` ${nf(j.aiCnt)}` : ""} (${pct(it.ai && it.ai.conf)})</b></div>
          <div class="fm"><span>확정 방식</span><b>${it.how === "auto" ? "자동 처리로 확정" : "작업자 검수"}</b></div>
          ${it.verified ? '<div class="fm"><span>사후 확인</span><b class="okv">✓ 확인됨</b></div>' : ""}</div>
        <div class="sect last"><h4>처리</h4>
          <button type="button" class="btn primary wide" data-s="main">${btnLbl()}</button><span class="dt-diff sub"></span>
          <span class="linkb sm" data-s="hold">보류로 보내기${kb("hold")}</span></div>`,
      bind: (side, v, dapi) => {
        side.onclick = async (e) => {
          const b = e.target.closest("[data-s]"); if (!b) return;
          if (b.dataset.s === "main") {
            b.disabled = true;
            try {
              if (edited) {                                                               // D-7 수정 저장
                if (!(await DETAIL.warnSubs(dapi))) { b.disabled = false; return; }         // 0927 #9
                await save(it, dapi.fields());
                const L = await api(`/api/videos?ids=${it.id}&limit=1`);
                if (L.items && L.items[0]) { SC.flat[i] = L.items[0]; Object.assign(it, L.items[0]); }
                openDetail(i);
              } else {                                                                    // D-7 사후 확인 → 다음
                if (!it.verified) {
                  const r = await api("/api/observations/verify", { method: "POST", body: JSON.stringify({ video_ids: [it.id] }) });
                  it.verified = true;
                  ui.toast({ title: `${it.filename} 확인했습니다`, undo: r.undo_id, ms: 3000 });
                }
                if (i < SC.flat.length - 1) openDetail(i + 1); else { DETAIL.close(); }
              }
            } catch (err) { b.disabled = false; ui.error(err.message); }
          }
          if (b.dataset.s === "hold") {                                                    // D-9 보류로 보내기
            const c = await ui.choose({ title: "보류 사유", options: [["quality", "화질 불량"], ["partial", "일부만 촬영됨"], ["count", "개체수 판정 어려움"], ["other", "메모 없음"]].map(([v2, l]) => ({ value: v2, label: l })), memo: true, memoLabel: "메모(선택)", ok: "보류함으로 보내기" });
            if (!c) return;
            const f = dapi.fields();
            try {
              const r = await api(`/api/videos/${it.id}/review`, { method: "PATCH", body: JSON.stringify({ status: "hold", species: f.species, count: f.count, hold_reason: c.value, hold_memo: c.memo || null }) });
              ui.toast({ title: `${it.filename} 보류함으로 보냈습니다`, undo: r.undo_id });
              SC.flat.splice(i, 1);
              if (SC.flat.length) openDetail(Math.min(i, SC.flat.length - 1)); else DETAIL.close();
            } catch (err) { ui.error(err.message); }
          }
        };
      },
      onClose: () => { if (document.querySelector(".hv.scan")) viewScan(SC.p); },
    });
  }
  SC.openDetail = openDetail;
  /* S5e: 단축키 「썸네일에서 수정」(기본 E, 마이페이지에서 바꿈) — 마우스를 올린 카드의 [수정] */
  document.addEventListener("keydown", (e) => {
    if (!document.querySelector(".hv.scan") || document.querySelector(".ui-dlgwrap, .dt-ovwrap, .sc-qe")) return;
    const tag = (e.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "select" || tag === "textarea" || e.ctrlKey || e.metaKey || e.altKey) return;
    if (!window.PREFS || !PREFS.keyIs(e, "edit")) return;
    const card = document.querySelector(".scard:hover"); if (!card) return;
    e.preventDefault();
    quickEdit(+card.dataset.v, card.querySelector(".edbtn"));
  });
})();
