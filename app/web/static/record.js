/* S5c · S5d: 조사기록 — 12 영상 상세(조사기록) · 11 조사기록 화면(S5d).
   12 = 영상 상세 창 공용 틀(detail.js)에 야장 한 행: 종 · 개체수를 고치면 [수정 저장](PATCH /api/observations/{id}),
   고친 것이 없으면 [✓ 확인](일괄 확정분은 사후 확인 POST /api/observations/verify). 다음 행으로 넘어가지 않는다.
   [변경 이력](GET /api/changes?video_id) · [개별 검수에서 열기](#review?id). 새 API 없음. */
(function () {
  const RC = (window.RECORD = window.RECORD || {});
  const esc = (s) => ui.esc(s == null ? "" : String(s));
  const nf = (n) => Number(n || 0).toLocaleString("ko-KR");
  const EMPTY = "빈영상";
  const md = (s) => (s ? String(s).slice(5, 10) : "");
  const dt = (s) => (s ? String(s).slice(0, 16).replace("T", " ") : "—");

  /* 12 — row: GET /api/observations 한 줄. o.onSaved(결과) = 표 다시 읽기 */
  RC.openDetail = function (row, o = {}) {
    if (!row || !row.video_id || row.has_video === false) { ui.toast({ tone: "info", title: "영상이 지워진 기록입니다" }); return; }
    let edited = false;
    const f0 = { species: row.species, count: row.count, sub: row.sub_ktsn || "" };
    const subCh = (f) => f.sub !== undefined && (f.sub || "") !== f0.sub;
    const lbl = () => (edited ? "수정 저장" : "✓ 확인");
    DETAIL.open({
      id: row.video_id, ctx: "조사기록",
      sub: [row.site, dt(row.shot_at), row.confirmed_at ? `${md(row.confirmed_at)} ${row.confirmed_by || ""} 확정` : null]
        .filter(Boolean).join(" · "),
      onEdit: (f) => {
        edited = f.boxEdited || f.species !== f0.species || (f.species !== EMPTY && f.count !== f0.count) || subCh(f);
        const b = document.querySelector('.dt-ovwrap [data-s="main"]'); if (b) b.textContent = lbl();
        const d = document.querySelector(".dt-ovwrap .dt-diff");
        if (d) d.textContent = !edited ? "" : f.boxEdited ? "박스 기준으로 바뀜" : f.species !== f0.species ? `${f0.species} → ${f.species}` : subCh(f) ? "세부 종 바꿈" : `개체수 ${f0.count} → ${f.count}`;
      },
      side: () => `<div class="sect"><h4>야장${row.no ? ` ${nf(row.no)}행` : ""}</h4>
          ${DETAIL.shotField(row.shot_at)}
          <div class="fm"><span>대상지</span><b class="tx">${esc(row.site || "미지정")}</b></div>
          ${DETAIL.spField(row.species, row.count, { sub: row.sub_ktsn, sub_name: row.sub_name, grade: row.grade, natmon: row.natmon })}
          <div class="fm"><span>학명 · 등급</span><b class="tx"><i>${esc(row.sci_name || "—")}</i> · ${esc(row.grade || "해당없음")}${row.natmon ? " · 천연기념물" : ""}</b></div>
          <div class="fm"><span>확인자</span><b class="tx">${esc(row.confirmed_by || "—")}${row.confirmed_at ? " · " + esc(md(row.confirmed_at)) : ""}</b></div>
          ${row.how === "auto" ? `<div class="fm"><span>확정 방식</span><b class="tx">자동 처리${row.verified ? " · ✓ 확인됨" : ""}</b></div>` : ""}</div>
        <div class="sect last"><h4>처리</h4>
          <button type="button" class="btn primary wide" data-s="main">${lbl()}</button><span class="dt-diff sub"></span>
          <div class="rc-acts"><button type="button" class="btn tiny ghost" data-s="log">변경 이력</button>
            <button type="button" class="btn tiny ghost" data-s="open">개별 검수에서 열기</button></div></div>`,
      bind: (side, v, dapi) => {
        side.onclick = async (e) => {
          const b = e.target.closest("[data-s]"); if (!b) return;
          const k = b.dataset.s;
          if (k === "log") return showLog(row);
          if (k === "open") { DETAIL.close(); return navigate("review", { id: row.video_id }); }
          if (k !== "main") return;
          b.disabled = true;
          try {
            if (edited) {                                                      // F-7 수정 저장 → 야장 반영
              if (!(await DETAIL.warnSubs(dapi))) { b.disabled = false; return; }   // 0927 #9
              const f = dapi.fields();
              if (f.species === "__custom") { b.disabled = false; return; }
              const body = { species: f.species, count: f.species === EMPTY ? 0 : f.count };
              if (subCh(f)) body.sub = f.sub;
              const r = f.boxEdited                                           // 0927: 박스를 고쳤으면 영상 전체 결과를 박스 기준 줄로
                ? await api(`/api/videos/${row.video_id}/review`, { method: "PATCH", body: JSON.stringify({ status: "confirmed", source: "manual",
                    items: [{ ...body, sub: f.sub || "" }].concat(f.rest || []) }) })
                : await api(`/api/observations/${row.id}`, { method: "PATCH", body: JSON.stringify(body) });
              const what = f.boxEdited ? "박스 기준으로 결과를 바꿨습니다" : f.species !== f0.species ? `${f0.species} → ${f.species}` : subCh(f) ? "세부 종 바꿈" : `개체수 ${nf(f0.count)} → ${nf(f.count)}`;
              ui.toast({ title: `${row.filename} 수정 저장`, sub: what, undo: r && r.undo_id });
              Object.assign(row, { id: r.id || row.id, species: f.species, count: body.count });
              f0.species = f.species; f0.count = body.count; if (body.sub !== undefined) f0.sub = body.sub; edited = false;
              if (o.onSaved) try { o.onSaved(r); } catch (err) {}
              dapi.reload();
            } else {                                                           // F-7 확인
              if (row.how === "auto" && !row.verified) {
                const r = await api("/api/observations/verify", { method: "POST", body: JSON.stringify({ video_ids: [row.video_id] }) });
                row.verified = true;
                ui.toast({ title: `${row.filename} 확인했습니다`, undo: r.undo_id, ms: 3000 });
                if (o.onSaved) try { o.onSaved(r); } catch (err) {}
              }
              DETAIL.close();
            }
          } catch (err) { b.disabled = false; ui.error(err.message); }
        };
      },
      onShot: (r) => { row.shot_at = r.shot_at; if (o.onSaved) try { o.onSaved(r); } catch (err) {} },   // 0927b #31
      onClose: o.onClose || null,
    });
  };

  /* F-8 변경 이력 — 이 영상의 판정 · 박스 · 촬영 일시 변경(누가 · 언제 · 무엇을) */
  async function showLog(row) {
    let d;
    try { d = await api(`/api/changes?video_id=${row.video_id}&limit=100`); } catch (e) { ui.error(e.message); return; }
    const items = d.items || [];
    const html = items.length ? `<div class="rc-log">${items.map((c) => `<div class="rl${c.undone_at ? " und" : ""}">
        <span class="m sub">${esc(dt(c.at))}</span><span class="who">${esc(c.actor || "—")}</span>
        <span class="tx">${esc(c.text || c.field || "")}${c.undone_at ? ` <i class="sub">(되돌림 ${esc(md(c.undone_at))})</i>` : ""}</span></div>`).join("")}</div>`
      : '<div class="sub">변경 이력이 없습니다.</div>';
    await ui.dialog({ icon: "↺", title: `${row.filename} 변경 이력`, w: 520, html, buttons: [{ label: "닫기", primary: true, value: null }] });
  }
  RC.showLog = showLog;
})();

/* ---------------------------------------------------------------- S5d: 11 조사기록
   왼쪽 기간(월) 체크(J-1) · [전체](J-5) · 빠른 기간(J-6) · 선택 요약 · [선택 해제](J-7) · [검수 화면](J-8)
   조건 줄 [⚙ 필터](J-9: 카메라 · 종 · 확인자 · 확정 방식 · 주야) · 칩 · [법정보호종 N](J-14) · 타일 4(J-16)
   야장 표: 표시 항목(J-18) · 정렬(J-19) · 촬영일자 → 개별 검수(J-2) · 종명(J-3) · 개체수(J-4) 표 안에서 수정 ·
   영상 이름 → 12(J-26) · [미리보기](J-23) · [엑셀 내보내기](J-24 · Ctrl+S → N-8). 표는 200행씩 이어 읽는다.
   API: GET /api/observations · PATCH /api/observations/{id} · GET /api/observations/export.xlsx (S4) · …/preview (S5d). */
(function () {
  const RC = window.RECORD;
  const esc = (s) => ui.esc(s == null ? "" : String(s));
  const nf = (n) => Number(n || 0).toLocaleString("ko-KR");
  const EMPTY = "빈영상";
  const $v = () => document.getElementById("view");
  /* S5e: 표시 항목(J-18) · 정렬은 계정에 저장(PREFS record — 서버), 브라우저 저장소는 쓰지 않는다 */
  const KEYS = ["months", "from", "to", "camera", "species", "group", "confirmed_by", "how", "daynight", "hour", "taxon"];
  const SORTS = [["shot", "촬영일 순"], ["site", "대상지 순"], ["species", "종 순"], ["confirmed", "확인일시 순"]];
  /* 표 칸 — 엑셀 16칸(+ 0926 천연기념물) 중 화면에 보일 것(J-18). 기본 = 목업 */
  const COLS = [
    ["no", "NO", 1, (r) => `<td class="num">${nf(r.no)}</td>`],
    ["date", "촬영일자", 1, (r) => `<td class="m"><span class="vlink" data-a="open" title="상세 창">${esc(r.shot_date || "—")}</span></td>`],   // 0927b #31: 날짜 → 상세 창
    ["time", "촬영시각", 1, (r) => `<td class="m">${esc(r.shot_time ? r.shot_time.slice(0, 5) : "")}</td>`],
    ["site", "대상지", 1, (r) => `<td class="ed" data-a="site" title="대상지 바꾸기">${esc(r.site || "미지정")}</td>`],   // 0927b #28
    ["code", "대상지코드", 0, (r) => `<td class="m">${esc(r.site_code || "")}</td>`],
    ["stype", "대상지구분", 0, (r) => `<td>${esc(r.site_type || "")}</td>`],
    ["field", "분야명", 0, (r) => `<td>${esc(r.field || "")}</td>`],
    ["sp", "종명", 1, (r) => `<td class="ed" data-a="sp"><b>${esc(r.sub_name || r.species)}</b>${r.sub_name ? `<span class="subsm">${esc(r.species)}</span>` : ""}${r.protected ? ' <span class="prot">※</span>' : ""}${window.KSL && KSL.isGroup(r.species) ? ` <span class="subsm vlink" data-a="rsub" title="세부 종">${r.sub_name ? "▾" : "세부 종 ▾"}</span>` : ""}</td>`],
    ["sci", "학명", 1, (r) => `<td class="sci" title="${esc(r.sci_name || "")}">${esc(r.sci_name || "")}</td>`],
    ["cnt", "개체수", 1, (r) => `<td class="num ed" data-a="cnt">${nf(r.count)}</td>`],
    ["grade", "등급", 1, (r) => `<td>${esc(r.grade || "해당없음")}</td>`],
    ["nat", "천연기념물", 1, (r) => `<td>${r.natmon ? "O" : ""}</td>`],
    ["pos", "위치 (경도·위도)", 1, (r) => `<td class="m">${r.pos_x != null ? esc(r.pos_x) + " · " + esc(r.pos_y) : ""}</td>`],
    ["who", "확인자", 1, (r) => `<td>${esc(r.confirmed_by || "")}${r.how === "auto" ? ' <span class="sub">자동</span>' : ""}</td>`],
    ["cat", "확인일시", 0, (r) => `<td class="m">${esc((r.confirmed_at || "").slice(0, 16).replace("T", " "))}</td>`],
    ["vid", "영상", 1, (r) => `<td class="m">${r.has_video ? `<span class="vlink" data-a="open">${esc((r.filename || "").replace(/\.[^.]+$/, ""))}</span>` : esc(r.filename || "")}</td>`],
  ];
  const S = { p: {}, items: [], total: 0, base: true, ex: new Set() };
  /* 0928(사용자 #14): 야장 행 체크 — 달(조건)을 고르면 불러온 모든 행이 체크된 채로. base = 모두 체크 상태에서 시작했는가,
     ex = 거기서 반대로 바꾼 행. 미리보기 · 엑셀 내보내기 · 선택 삭제 · 일괄 변경(#25)은 체크한 행만 */
  const isOn = (id) => S.base !== S.ex.has(id);
  const selN = () => (S.base ? Math.max(0, S.total - S.ex.size) : S.ex.size);
  const selBody = () => (S.base ? { exclude: [...S.ex] } : { ids: [...S.ex] });
  const allSel = () => S.base && !S.ex.size;
  function selAll(on) { S.base = !!on; S.ex = new Set(); paintSel(); }
  function paintSel() {
    document.querySelectorAll(".rec-t tbody input[data-ck]").forEach((c) => { c.checked = isOn(+c.dataset.ck); });
    const h = document.querySelector(".rec-t .rec-all");
    if (h) { h.checked = allSel(); h.indeterminate = !allSel() && selN() > 0; }
    const n = selN(), c = document.querySelector(".rec-seln");
    if (c) c.textContent = S.total ? `선택 ${nf(n)}건` : "";
    document.querySelectorAll('.rec-foot [data-a="pre"], .rec-foot [data-a="xlsx"], .rec-foot [data-a="del"]').forEach((b) => { b.disabled = !n; });
  }
  const NONE = "-";                     // 0927b #26: [선택 해제] = 기간을 하나도 고르지 않음(표 비움) — 서버에는 맞는 달이 없는 값

  function cols() {
    const on = PREFS.get("record").cols;
    return COLS.filter((c) => (on ? on.includes(c[0]) : c[2]));
  }
  const q = (extra) => {
    const o = {};
    KEYS.forEach((k) => { if (S.p[k] != null && S.p[k] !== "") o[k] = S.p[k]; });
    return { ...o, ...(extra || {}) };
  };
  const qs = (o) => new URLSearchParams(o).toString();
  const ym = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
  const monthName = (m) => (m && m !== "none" ? `${m.slice(0, 4)}년 ${+m.slice(5, 7)}월` : "날짜 없음");

  async function viewRecord(p) {
    S.p = { ...(p || {}) };
    S.base = true; S.ex = new Set();                                   // 0928 #14: 조건을 바꾸면 불러온 모든 행이 체크
    S.sort = SORTS.some((s) => s[0] === S.p.sort) ? S.p.sort : (SORTS.some((s) => s[0] === PREFS.get("record").sort) ? PREFS.get("record").sort : "shot");
    S.cams = await activeSites();                                            // 0927b #27: 새로 등록한 조사지점도
    await DETAIL.species();
    const noDate = !S.p.months && !S.p.from && !S.p.to && !S.p.all;
    let d;
    try { d = await api("/api/observations?" + qs(q({ sort: S.sort, limit: 200 }))); } catch (e) { ui.error(e.message); return; }
    const last = noDate && (d.months || []).find((m) => m.month && m.month !== "none");
    if (last) {                                                                // 처음 = 기록이 있는 마지막 달
      S.p.months = last.month;
      history.replaceState(history.state, "", "#record?" + qs(S.p));   // 0927: [← 뒤로] 순번(state) 유지
      try { d = await api("/api/observations?" + qs(q({ sort: S.sort, limit: 200 }))); } catch (e) { ui.error(e.message); return; }
    }
    S.items = d.items; S.total = d.total; S.sum = d.summary; S.months = d.months || [];
    render();
    if (S.p.obs) { const r = S.items.find((x) => x.id === +S.p.obs); if (r) RC.openDetail(r, { onSaved: reload }); }
  }
  window.viewRecord = viewRecord;
  function go(np) {
    const out = {};
    Object.entries(np).forEach(([k, v]) => { if (v != null && v !== "" && v !== false) out[k] = v; });
    navigate("record", out);
  }

  function chips() {
    const p = S.p, out = [];
    if (p.camera) out.push(["camera", String(p.camera).split(",").map((c) => ((S.cams || []).find((x) => String(x.id) === c) || {}).folder_name || c).join(", ")]);
    if (p.species) out.push(["species", p.species]);
    if (p.group && p.group !== "all") out.push(["group", { mammal: "포유류", bird: "조류", protected: "법정보호종" }[p.group] || p.group]);
    if (p.confirmed_by) out.push(["confirmed_by", String(p.confirmed_by) === String((window.ME || {}).id) ? "내가 확인" : "확인자 지정"]);
    if (p.how) out.push(["how", p.how === "auto" ? "자동 처리" : "작업자 검수"]);
    if (p.daynight) out.push(["daynight", p.daynight === "night" ? "야간" : "주간"]);
    if (p.taxon) out.push(["taxon", p.taxon]);
    if (p.hour) out.push(["hour", `${p.hour}~${String(+p.hour + 2).padStart(2, "0")}시`]);
    return out;
  }
  const allOn = () => !!S.p.all && !S.p.months && !S.p.from && !S.p.to;       // 0927b #26: [전체] = 모든 달에 체크
  function selSummary() {
    const p = S.p;
    if (p.months === NONE) return "선택 안 함";
    const ms = p.months ? String(p.months).split(",").sort() : [];
    if (ms.length === 1 && ms[0] === "none") return "날짜 없음";
    if (ms.length) return ms.length === 1 ? ms[0] : `${ms[0]} ~ ${ms[ms.length - 1].slice(ms[0].slice(0, 4) === ms[ms.length - 1].slice(0, 4) ? 5 : 0)}`;
    if (p.from || p.to) return `${p.from || "…"} ~ ${p.to || "…"}`;
    return "전체";
  }

  function render() {
    const ms = allOn() ? S.months.map((m) => m.month) : S.p.months ? String(S.p.months).split(",") : [];
    const now = new Date();
    const quick = [["m3", "최근 3개월"], ["y", "올해"], ["ly", "지난해"], ["custom", "직접 지정"]];
    const qon = S.p.from === ym(new Date(now.getFullYear(), now.getMonth() - 2, 1)) && !S.p.to ? "m3"
      : S.p.from === `${now.getFullYear()}-01` && !S.p.to ? "y" : S.p.from === `${now.getFullYear() - 1}-01` && S.p.to === `${now.getFullYear() - 1}-12` ? "ly"
      : (S.p.from || S.p.to) ? "custom" : "";
    const sm = S.sum || {};
    const cs = cols();
    const ch = chips();
    $v().innerHTML = `<div class="hv rec">
      <div class="ph"><h3>조사기록</h3></div>
      <div class="rec-body">
        <aside class="rec-side">
          <div class="chead"><h3>기간 선택</h3></div>
          <div class="rec-quick"><span class="chip${allOn() ? " on" : ""}" data-a="all">전체</span>${quick.map(([k, l]) => `<span class="chip${qon === k ? " on" : ""}" data-q="${k}">${l}</span>`).join("")}</div>
          <div class="rec-months">${S.months.length ? S.months.map((m) => `<div class="jobrow${ms.includes(m.month) ? " on" : ""}" data-m="${esc(m.month || "")}">
              <i class="cbx${ms.includes(m.month) ? " on" : ""}">${ms.includes(m.month) ? "✓" : ""}</i>
              <div class="jt"><b>${esc(monthName(m.month))}</b><span>${esc(m.camera_label || "")}</span></div><span class="jn m">${nf(m.n)}</span></div>`).join("")
            : '<div class="wk-empty">확정 기록이 없습니다.</div>'}</div>
          <div class="rec-selsum"><div class="eyeb">선택 요약</div>
            <div class="fm"><span>선택 기간</span><b class="m">${esc(selSummary())}</b></div>
            <div class="fm"><span>카메라</span><b>${nf(sm.cameras_n)}곳</b></div>
            <div class="fm"><span>기록 건수</span><b class="m">${nf(S.total)}</b></div>
            <div class="rec-sb"><button type="button" class="btn tiny" data-a="clear">전체 선택 해제</button>
              <button type="button" class="btn tiny" data-a="review">재검수하기</button></div></div>
        </aside>
        <div class="rec-main">
          <div class="qbar"><button type="button" class="btn fbtn" data-a="flt">필터${ch.length ? ` <i class="fb">${ch.length}</i>` : ""}</button>
            ${ch.map(([k, l]) => `<span class="chip x" data-x="${k}">${esc(l)} ✕</span>`).join("")}
            <div class="right"><span class="chip${S.p.group === "protected" ? " on" : ""}" data-a="prot">법정보호종 ${nf(sm.protected_rows)}</span></div></div>
          <div class="tiles" style="grid-template-columns:repeat(4,1fr)">
            <div class="tile"><div class="k">종 수</div><div class="v">${nf(sm.species_n)}<u>종</u></div></div>
            <div class="tile"><div class="k">개체수 합계</div><div class="v">${nf(sm.count_sum)}<u>개체</u></div></div>
            <div class="tile"><div class="k">관측 카메라</div><div class="v">${nf(sm.cameras_n)}<u>곳</u></div></div>
            <div class="tile go" data-a="prot"><div class="k">법정보호종<span class="ar">→</span></div><div class="v">${nf(sm.protected_rows)}<u>행</u></div></div></div>
          <div class="card rec-tcard">
            <div class="chead"><h3>야장</h3><div class="right">
              ${S.p.camera && S.total ? '<button type="button" class="sel" data-a="msite">대상지 모두 바꾸기</button>' : ""}
              <button type="button" class="sel" data-a="cols">표시 항목 ▾</button>
              <select class="inp rec-sort">${SORTS.map(([k, l]) => `<option value="${k}"${S.sort === k ? " selected" : ""}>${l}</option>`).join("")}</select>
              <span class="sub m rec-cnt"></span></div></div>
            <div class="rec-twrap"><table class="t nw rec-t"><thead><tr><th class="ck"><input type="checkbox" class="rec-all" title="모두 체크 · 모두 풀기 (Ctrl+A = 모두 체크)"></th>${cs.map((c) => `<th${["no", "cnt"].includes(c[0]) ? ' style="text-align:right"' : ""}>${esc(c[1])}</th>`).join("")}</tr></thead>
              <tbody></tbody></table>${S.items.length ? "" : '<div class="wk-empty">조건에 맞는 기록이 없습니다.</div>'}</div></div>
          <div class="rec-foot"><button type="button" class="btn dangerb" data-a="del">선택 삭제</button><span class="sub m rec-seln"></span>
            <span class="rec-fsp"></span><button type="button" class="btn" data-a="pre">미리보기</button><button type="button" class="btn inkb" data-a="xlsx">엑셀 내보내기</button></div>
        </div>
      </div></div>`;
    rows(true);
    const v = $v();
    v.querySelector(".rec").onclick = onClick;
    v.querySelector(".rec-t").addEventListener("change", (e) => {                 // 0928 #14 체크
      const t = e.target;
      if (t.classList.contains("rec-all")) return selAll(t.checked);
      if (t.dataset.ck) { const id = +t.dataset.ck; S.ex.has(id) ? S.ex.delete(id) : S.ex.add(id); paintSel(); }
    });
    v.querySelector(".rec-sort").onchange = (e) => { S.sort = e.target.value; PREFS.remember("record", { sort: S.sort }); go({ ...S.p, sort: S.sort }); };
    const tw = v.querySelector(".rec-twrap");
    tw.onscroll = () => { if (tw.scrollTop + tw.clientHeight > tw.scrollHeight - 200) more(); };
  }

  function rows(reset) {
    const tb = document.querySelector(".rec-t tbody"); if (!tb) return;
    const cs = cols();
    const from = reset ? 0 : tb.children.length;
    const html = S.items.slice(from).map((r, i) => `<tr class="${r.protected ? "prot" : ""}" data-i="${from + i}"><td class="ck"><input type="checkbox" data-ck="${r.id}"${isOn(r.id) ? " checked" : ""}></td>${cs.map((c) => c[3](r)).join("")}</tr>`).join("");
    if (reset) tb.innerHTML = html; else tb.insertAdjacentHTML("beforeend", html);
    const c = document.querySelector(".rec-cnt");
    if (c) c.textContent = S.total ? `1–${nf(S.items.length)} / ${nf(S.total)}` : "";
    paintSel();
  }
  async function more() {
    if (S.loading || S.items.length >= S.total) return;
    S.loading = true;
    try {
      const d = await api("/api/observations?" + qs(q({ sort: S.sort, limit: 200, offset: S.items.length })));
      S.items = S.items.concat(d.items); rows(false);
    } catch (e) {} finally { S.loading = false; }
  }
  async function reload() {
    const n = Math.max(200, S.items.length);
    try {
      const d = await api("/api/observations?" + qs(q({ sort: S.sort, limit: Math.min(n, 1000) })));
      S.items = d.items; S.total = d.total; S.sum = d.summary; S.months = d.months || S.months;
      const tw = document.querySelector(".rec-twrap"), top = tw ? tw.scrollTop : 0;
      render();
      const t2 = document.querySelector(".rec-twrap"); if (t2) t2.scrollTop = top;
    } catch (e) { ui.error(e.message); }
  }
  RC.reload = reload;

  async function onClick(e) {
    const t = e.target;
    if (!t.closest(".rec-pop") && !t.closest("[data-a=flt],[data-a=cols]")) document.querySelectorAll(".rec-pop").forEach((x) => x.remove());
    const x = t.closest("[data-x]");
    if (x) { const p2 = { ...S.p }; delete p2[x.dataset.x]; return go(p2); }
    const m = t.closest(".jobrow[data-m]");
    if (m) {                                                                         // J-1 여러 달을 고르면 합쳐서
      const ms = new Set(allOn() ? S.months.map((x) => x.month) : S.p.months && S.p.months !== NONE ? String(S.p.months).split(",") : []);
      ms.has(m.dataset.m) ? ms.delete(m.dataset.m) : ms.add(m.dataset.m);
      const p2 = { ...S.p, months: [...ms].sort().join(",") }; delete p2.from; delete p2.to; delete p2.all;
      if (!p2.months) p2.months = NONE;                                              // 0927b #26: 모두 풀면 아무것도 안 고름
      else if (S.months.length && S.months.every((x) => ms.has(x.month))) { delete p2.months; p2.all = 1; }   // 모두 고르면 = 전체
      return go(p2);
    }
    const qk = t.closest("[data-q]");
    if (qk) return quick(qk.dataset.q);
    const tr = t.closest("tr[data-i]");
    const a = t.closest("[data-a]");
    if (tr && a) {
      const r = S.items[+tr.dataset.i];
      if (a.dataset.a === "rv") return navigate("review", { id: r.video_id });          // J-2
      if (a.dataset.a === "site") return editSite(a, r);                                // 0927b #28
      if (a.dataset.a === "open") return RC.openDetail(r, { onSaved: reload });         // J-26 → 12
      if (a.dataset.a === "rsub") {                                                        // 0926: 세부 종
        const cur = r.sub_ktsn || null;
        return KSL.pickSub(a, r.species, cur).then((x) => {
          if (!x || (x.clear && !cur) || (x.ktsn && x.ktsn === cur)) return;
          const what = `${r.sub_name || r.species} → ${x.clear ? r.species : x.name_ko}`;
          return askBulk(r, `세부 종 → ${x.clear ? "동정하지 않음" : x.name_ko}`).then((b) => {
            if (b === null) return;
            if (b) return bulk({ sub: x.clear ? "" : x.ktsn, only_species: r.species }, `세부 종 → ${x.clear ? "동정하지 않음" : x.name_ko} (${r.species} 행만)`);
            save(r, { sub: x.clear ? "" : x.ktsn }, what);
          });
        });
      }
      if (a.dataset.a === "sp") return editSp(a, r);                                    // J-3
      if (a.dataset.a === "cnt") return editCnt(a, r);                                  // J-4
      return;
    }
    if (!a) return;
    const k = a.dataset.a;
    const p0 = { ...S.p }; delete p0.months; delete p0.from; delete p0.to; delete p0.all;
    if (k === "all") return go({ ...p0, all: 1 });                                     // J-5
    if (k === "clear") return go({ ...p0, months: NONE });                             // J-7 · 0927b #26: 모두 풀기
    if (k === "msite") return moveAll();                                               // 0927b #28
    if (k === "review") {                                                              // J-8
      const ms = S.p.months && S.p.months !== NONE ? String(S.p.months).split(",").filter((m) => m !== "none").sort() : [];   // 0927b: 「날짜 없음」은 범위에서 뺌
      const f = ms[0] || (S.p.from || "").slice(0, 7), to = ms[ms.length - 1] || (S.p.to || "").slice(0, 7);
      const rp = { status: "confirmed" };
      if (f) rp.from = f; if (to) rp.to = to; if (S.p.camera) rp.camera = S.p.camera; if (S.p.species) rp.species = S.p.species;
      if (S.p.group === "protected") rp.protected = 1;
      return navigate("review", rp);
    }
    if (k === "prot") return go({ ...S.p, group: S.p.group === "protected" ? "" : "protected" });   // J-14 · J-16
    if (k === "flt") return document.querySelector(".rec-pop.fpop") ? document.querySelector(".rec-pop.fpop").remove() : openFilter();
    if (k === "cols") return document.querySelector(".rec-pop.cpop") ? document.querySelector(".rec-pop.cpop").remove() : openCols(a);
    if (k === "xlsx") return exportXlsx();
    if (k === "pre") return preview();
    if (k === "del") return delRows();
  }

  async function preview() {                                                         // J-23 실제 출력될 표 그대로
    let d;
    try { d = await api("/api/observations/preview?" + qs(q()), { method: "POST", body: JSON.stringify(selBody()) }); } catch (e) { ui.error(e.message); return; }   // 0928 #14: 체크한 행만
    const html = `<div class="rec-pv-h"><b>${esc(d.name)}</b><span class="sub m">${nf(d.count)}행${d.count > d.rows.length ? ` · 앞 ${nf(d.rows.length)}행` : ""}</span></div>
      ${d.warnings.length ? `<div class="rec-pv-w">${d.warnings.slice(0, 3).map((w) => `<div>⚠ ${esc(w)}</div>`).join("")}${d.warnings.length > 3 ? `<div class="sub">외 ${nf(d.warnings.length - 3)}건</div>` : ""}</div>` : ""}
      <div class="rec-pv"><table class="xls"><thead><tr>${d.headers.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead>
        <tbody>${d.rows.map((r) => `<tr>${d.headers.map((h) => `<td${h === "학명" ? ' class="sci"' : ""}>${esc(r[h])}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
    const r = await ui.dialog({ icon: "▦", title: "야장 미리보기", w: 1180, html,
      buttons: [{ label: "닫기", value: null }, { label: "엑셀 내보내기", primary: true, value: "x" }] });
    if (r === "x") exportXlsx();
  }

  async function quick(k) {                                                          // J-6
    const now = new Date(), y = now.getFullYear();
    const p2 = { ...S.p }; delete p2.months; delete p2.all; delete p2.from; delete p2.to;
    if (k === "m3") p2.from = ym(new Date(y, now.getMonth() - 2, 1));
    if (k === "y") p2.from = `${y}-01`;
    if (k === "ly") { p2.from = `${y - 1}-01`; p2.to = `${y - 1}-12`; }
    if (k === "custom") {
      const r = await ui.dialog({ icon: "▦", title: "기간 직접 지정", w: 360,
        html: `<div class="rec-dr"><input type="date" class="inp" name="f" value="${esc(S.p.from && S.p.from.length === 10 ? S.p.from : "")}"><span>~</span>
          <input type="date" class="inp" name="t" value="${esc(S.p.to && S.p.to.length === 10 ? S.p.to : "")}"></div>`,
        buttons: [{ label: "취소", value: null }, { label: "적용", primary: true,
          value: (box) => ({ f: box.querySelector("[name=f]").value, t: box.querySelector("[name=t]").value }) }] });
      if (!r || (!r.f && !r.t)) return;
      if (r.f) p2.from = r.f; if (r.t) p2.to = r.t;
    }
    go(p2);
  }

  function openFilter() {                                                            // J-9
    const p = S.p, sp = DETAIL.SPECIES_CACHE || null;
    const cams = new Set(p.camera ? String(p.camera).split(",") : []);
    const opt = (v, l, on) => `<option value="${esc(v)}"${on ? " selected" : ""}>${esc(l)}</option>`;
    const L = window.__recSp || { mam: [], bird: [], other: [] };
    const el = document.createElement("div");
    el.className = "rec-pop fpop";
    el.innerHTML = `<div class="fp-h"><b>필터</b></div>
      <div class="fp-s"><label>카메라</label><div class="chips">${(S.cams || []).map((c) => `<span class="chip${cams.has(String(c.id)) ? " on" : ""}" data-cam="${c.id}">${esc(c.folder_name)}</span>`).join("")}</div></div>
      <div class="fp-s"><label>종</label><select class="inp" name="species">${opt("", "종 전체", !p.species)}
          <optgroup label="포유류">${L.mam.map((n) => opt(n, n, p.species === n)).join("")}</optgroup>
          <optgroup label="조류">${L.bird.map((n) => opt(n, n, p.species === n)).join("")}</optgroup>
          ${L.other.length ? `<optgroup label="기타">${L.other.map((n) => opt(n, n, p.species === n)).join("")}</optgroup>` : ""}</select>
        <div class="chips" style="margin-top:6px">${[["", "전체"], ["mammal", "포유류"], ["bird", "조류"], ["protected", "법정보호종"]].map(([k, l]) => `<span class="chip${(p.group || "") === k ? " on" : ""}" data-grp="${k}">${l}</span>`).join("")}</div></div>
      <div class="fp-s"><label>확인자 · 확정 방식</label><div class="chips">
        <span class="chip${p.confirmed_by ? " on" : ""}" data-me="1">내가 확인한 기록</span>
        ${[["", "전체"], ["human", "작업자 검수"], ["auto", "자동 처리"]].map(([k, l]) => `<span class="chip${(p.how || "") === k ? " on" : ""}" data-how="${k}">${l}</span>`).join("")}</div></div>
      <div class="fp-s"><label>주야</label><div class="chips">${[["", "전체"], ["day", "주간"], ["night", "야간"]].map(([k, l]) => `<span class="chip${(p.daynight || "") === k ? " on" : ""}" data-dn="${k}">${l}</span>`).join("")}</div></div>
      <div class="fp-f"><button type="button" class="btn ghost" data-f="clear">모두 해제</button><button type="button" class="btn primary" data-f="apply">적용</button></div>`;
    document.querySelector(".rec-main").appendChild(el);
    const st = { group: p.group || "", me: !!p.confirmed_by, how: p.how || "", dn: p.daynight || "" };
    const one = (sel, key, v) => { st[key] = v; el.querySelectorAll(sel).forEach((x) => x.classList.toggle("on", x.dataset[sel.slice(6, -1)] === v)); };
    el.onclick = (e) => {
      e.stopPropagation();
      const c = e.target.closest("[data-cam]"); if (c) { const id = c.dataset.cam; cams.has(id) ? cams.delete(id) : cams.add(id); c.classList.toggle("on"); return; }
      const g = e.target.closest("[data-grp]"); if (g) return one("[data-grp]", "group", g.dataset.grp);
      const h = e.target.closest("[data-how]"); if (h) return one("[data-how]", "how", h.dataset.how);
      const d = e.target.closest("[data-dn]"); if (d) return one("[data-dn]", "dn", d.dataset.dn);
      const m = e.target.closest("[data-me]"); if (m) { st.me = !st.me; m.classList.toggle("on", st.me); return; }
      const b = e.target.closest("[data-f]"); if (!b) return;
      const keepD = {}; ["months", "from", "to", "all", "sort"].forEach((k) => { if (S.p[k]) keepD[k] = S.p[k]; });
      if (b.dataset.f === "clear") return go(keepD);
      go({ ...keepD, camera: [...cams].join(","), species: el.querySelector("[name=species]").value, group: st.group,
           confirmed_by: st.me ? (window.ME || {}).id : "", how: st.how, daynight: st.dn });
    };
  }

  function openCols(btn) {                                                           // J-18
    const on = new Set(cols().map((c) => c[0]));
    const el = document.createElement("div");
    el.className = "rec-pop cpop";
    el.innerHTML = COLS.map((c) => `<label><input type="checkbox" value="${c[0]}"${on.has(c[0]) ? " checked" : ""}> ${esc(c[1])}</label>`).join("") +
      `<span class="linkb" data-dflt="1">처음 값으로</span>`;
    document.querySelector(".rec-tcard").appendChild(el);
    el.onclick = (e) => {
      e.stopPropagation();
      if (e.target.closest("[data-dflt]")) { PREFS.remember("record", { cols: null }); el.remove(); return render(); }
    };
    el.onchange = () => {
      const v = [...el.querySelectorAll("input:checked")].map((i) => i.value);
      PREFS.remember("record", { cols: v.length ? v : ["sp"] });
      const top = document.querySelector(".rec-twrap").scrollTop;
      render(); openCols(); document.querySelector(".rec-twrap").scrollTop = top;
    };
  }

  /* J-3 · J-4 표 안에서 수정 — 영상 판정 · 변경 이력도 함께(PATCH /api/observations/{id}) → 알림 띠 + [되돌리기] */
  function editSp(td, r) {
    if (td.querySelector("select")) return;
    const L = window.__recSp || { mam: [], bird: [], other: [] };
    const opt = (n) => `<option${n === r.species ? " selected" : ""}>${esc(n)}</option>`;
    const all = [...L.mam, ...L.bird, ...L.other];
    td.innerHTML = `<select class="inp rec-in"><optgroup label="포유류">${L.mam.map(opt).join("")}</optgroup><optgroup label="조류">${L.bird.map(opt).join("")}</optgroup>
      ${L.other.length ? `<optgroup label="기타">${L.other.map(opt).join("")}</optgroup>` : ""}${all.includes(r.species) ? "" : opt(r.species)}<option value="__custom">기타 (직접 입력)…</option></select>`;
    const s = td.querySelector("select"); s.focus();
    const done = () => rows(true);
    s.onblur = () => setTimeout(done, 150);
    s.onkeydown = (e) => { if (e.key === "Escape") done(); };
    s.onchange = async () => {
      let v = s.value;
      if (v === "__custom") { v = await KSL.findName(); v = (v || "").trim(); if (!v) return done(); }
      if (v === r.species) return done();
      const b = await askBulk(r, `종명 → ${v}`);
      if (b === null) return done();
      if (b) return bulk({ species: v }, `종명 → ${v}`);
      await save(r, { species: v }, `${r.species} → ${v}`);
    };
  }
  function editCnt(td, r) {
    if (td.querySelector("input")) return;
    td.innerHTML = `<input class="inp rec-in m" type="number" min="0" max="999" value="${esc(r.count)}">`;
    const i = td.querySelector("input"); i.focus(); i.select();
    let busy = false;
    const commit = async () => {
      if (busy) return; busy = true;
      const n = Math.max(0, parseInt(i.value || "0", 10) || 0);
      if (n === r.count) return rows(true);
      const b = await askBulk(r, `개체수 → ${nf(n)}`);
      if (b === null) return rows(true);
      if (b) return bulk({ count: n }, `개체수 → ${nf(n)}`);
      await save(r, { count: n }, `개체수 ${nf(r.count)} → ${nf(n)}`);
    };
    i.onkeydown = (e) => { if (e.key === "Enter") commit(); if (e.key === "Escape") { busy = true; rows(true); } };
    i.onblur = commit;
  }
  /* 0927b(사용자 17:54 #28): 대상지 바꾸기 — 표 칸(그 영상의 행 모두) · [대상지 모두 바꾸기](지금 조건 전부, 카메라를 거른 때).
     조사지점을 삭제하려면 남은 기록을 다른 지점으로 옮긴다(#29). 알림 [되돌리기] = 한 묶음 */
  const siteOpts = (cur) => (S.cams || []).map((c) => `<option value="${c.id}"${String(c.id) === String(cur) ? " selected" : ""}>${esc(c.folder_name)}</option>`).join("");
  function editSite(td, r) {
    if (td.querySelector("select")) return;
    const cur = (S.cams || []).find((c) => c.folder_name === r.site);
    td.innerHTML = `<select class="inp rec-in">${cur ? "" : `<option value="" selected>${esc(r.site || "미지정")}</option>`}${siteOpts(cur && cur.id)}</select>`;
    const s = td.querySelector("select"); s.focus();
    const done = () => rows(true);
    s.onblur = () => setTimeout(done, 150);
    s.onkeydown = (e) => { if (e.key === "Escape") done(); };
    s.onchange = async () => {
      if (!s.value || (cur && String(cur.id) === s.value)) return done();
      const to = (S.cams || []).find((c) => String(c.id) === s.value);
      const b = await askBulk(r, `대상지 → ${to ? to.folder_name : ""}`);
      if (b === null) return done();
      if (b) {
        try {
          const res = await api("/api/observations/site?" + qs(q()), { method: "POST", body: JSON.stringify({ ...selBody(), camera_id: +s.value }) });
          ui.toast({ title: "대상지를 바꿨습니다", sub: `→ ${res.site} · 영상 ${nf(res.videos)}편 · 기록 ${nf(res.rows)}건`, undo: res.undo_id, ms: 8000 });
          return reload();
        } catch (e) { ui.error(e.message); return done(); }
      }
      try {
        const res = await api(`/api/observations/${r.id}`, { method: "PATCH", body: JSON.stringify({ camera_id: +s.value }) });
        ui.toast({ title: `${r.filename} 대상지를 바꿨습니다`, sub: `${r.site || "미지정"} → ${res.site}${res.rows > 1 ? ` · 이 영상의 기록 ${nf(res.rows)}건` : ""}`, undo: res.undo_id });
        await reload();
      } catch (e) { ui.error(e.message); done(); }
    };
  }
  async function moveAll() {
    const from = String(S.p.camera).split(",").map((c) => ((S.cams || []).find((x) => String(x.id) === c) || {}).folder_name || c).join(", ");
    const to = await ui.dialog({ icon: "⇄", title: "대상지 모두 바꾸기", w: 440, cancelValue: null,
      html: `<p>지금 조건의 조사기록 <b>${nf(S.total)}건</b>(${esc(from)} · ${esc(selSummary())})의 대상지를 바꿉니다.</p>
        <div class="field"><label>바꿀 조사지점</label><select class="inp" name="to">${siteOpts(null)}</select></div>
        <p class="sub">한 영상의 기록은 모두 함께 바뀝니다.</p>`,
      buttons: [{ label: "취소", value: null }, { label: "바꾸기", primary: true, value: (box) => box.querySelector("[name=to]").value }] });
    if (!to) return;
    try {
      const res = await api("/api/observations/site?" + qs(q()), { method: "POST", body: JSON.stringify({ camera_id: +to }) });
      ui.toast({ title: "대상지를 바꿨습니다", sub: `${from} → ${res.site} · 영상 ${nf(res.videos)}편 · 기록 ${nf(res.rows)}건`, undo: res.undo_id, ms: 8000 });
      go({ ...S.p, camera: String(to) });
    } catch (e) { ui.error(e.message); }
  }

  async function save(r, body, what) {
    try {
      const res = await api(`/api/observations/${r.id}`, { method: "PATCH", body: JSON.stringify(body) });
      ui.toast({ title: `${r.filename} 수정 저장`, sub: what, undo: res && res.undo_id });
      await reload();
    } catch (e) { ui.error(e.message); rows(true); }
  }

  async function exportXlsx() {                                                      // J-24 → N-8 · 0928 #14: 체크한 행만
    const n = selN();
    if (!n) { ui.toast({ tone: "warn", title: "내보낼 행을 체크하세요" }); return; }
    try {
      const res = await fetch("/api/observations/export.xlsx?" + qs(q()), { method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(selBody()) });
      if (!res.ok) { let m = "HTTP " + res.status; try { m = (await res.json()).detail || m; } catch (e) {} throw new Error(m); }
      const blob = await res.blob();
      const cd = res.headers.get("content-disposition") || "", m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
      const name = m ? decodeURIComponent(m[1]) : `야장_${selSummary().replace(/ /g, "")}.xlsx`;
      const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name; document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 4000);
      ui.toast({ title: "야장 엑셀을 내려받았습니다", sub: `${name} · ${nf(n)}건` });
    } catch (e) { ui.error("엑셀을 만들지 못했습니다", e.message); }
  }
  /* 0928(사용자 #14): 선택 삭제 — 체크한 행을 야장에서 지운다(알림 [되돌리기] · 변경 이력) */
  async function delRows() {
    const n = selN(); if (!n) return;
    const ok = await ui.confirm({ tone: "warn", title: `체크한 조사기록 ${nf(n)}건을 삭제할까요?`, ok: "삭제",
      html: "<p>야장 · 엑셀 · 모니터링 통계에서 빠집니다.</p><p class=\"sub\">바로 뒤 알림의 [되돌리기] 또는 변경 이력에서 되돌릴 수 있습니다. 영상 · 검수 결과는 그대로입니다.</p>" });
    if (!ok) return;
    try {
      const r = await api("/api/observations/delete?" + qs(q()), { method: "POST", body: JSON.stringify(selBody()) });
      ui.toast({ title: `조사기록 ${nf(r.rows)}건을 삭제했습니다`, sub: `영상 ${nf(r.videos)}편`, undo: r.undo_id, ms: 8000 });
      S.base = true; S.ex = new Set();
      await reload();
    } catch (e) { ui.error(e.message); }
  }
  /* 0928(사용자 #25): 체크한 행이 여럿이고 고친 행도 체크돼 있으면 「체크한 N건 모두 바꿀까요?」 → [이 행만] · [N건 모두] */
  async function askBulk(r, what) {
    const n = selN();
    if (n < 2 || !isOn(r.id)) return false;
    const v = await ui.dialog({ icon: "?", title: `체크한 ${nf(n)}건 모두 바꿀까요?`, cancelValue: null,
      html: `<div class="dlg-kv one"><span>바꿀 값</span><b>${esc(what)}</b></div>`,
      buttons: [{ label: "이 행만", value: false }, { label: `${nf(n)}건 모두`, primary: true, value: true }] });
    return v;
  }
  async function bulk(body, what) {
    try {
      const res = await api("/api/observations/bulk?" + qs(q()), { method: "POST", body: JSON.stringify({ ...selBody(), ...body }) });
      ui.toast({ title: `${nf(res.rows)}건을 바꿨습니다`, sub: what + (res.skipped ? ` · 바꿀 수 없어 건너뜀 ${nf(res.skipped)}건${res.why && res.why[0] ? ` (${res.why[0].why})` : ""}` : ""), undo: res.undo_id, ms: 8000 });
      await reload();
    } catch (e) { ui.error(e.message); rows(true); }
  }
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && (e.key === "s" || e.key === "S") && document.querySelector(".hv.rec") && !document.querySelector(".dt-ovwrap, .ui-dlgwrap")) {
      e.preventDefault(); exportXlsx();
    }
    const tg = e.target, typing = tg && (tg.tagName === "INPUT" && tg.type !== "checkbox" || tg.tagName === "TEXTAREA" || tg.tagName === "SELECT" || tg.isContentEditable);
    if ((e.ctrlKey || e.metaKey) && (e.key === "a" || e.key === "A" || e.code === "KeyA") && !typing && document.querySelector(".hv.rec") && !document.querySelector(".dt-ovwrap, .ui-dlgwrap")) {
      e.preventDefault(); selAll(true);                                            // 0928 #14: Ctrl+A = 모두 체크
    }
  });
  /* 종 목록(필터 · 표 안 수정) — detail.js 가 불러 둔 것 */
  const _sp = DETAIL.species;
  DETAIL.species = async function () { const r = await _sp(); window.__recSp = r; return r; };
})();
