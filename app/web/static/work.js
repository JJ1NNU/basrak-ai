/* ============================================================
   S5b 03 작업 — 0924 목업
   ------------------------------------------------------------
   · 남은 미검수(자동 처리 가능 + 직접 검수) · [▶ 작업 시작](W-2) · [N편 자동 처리](W-9 · N-1)
   · 선별 검수(W-40) · 최근 업로드(W-41) · 진행도 = 카메라 × 월 + 합계 막대(W-10 · 11 · 12 · 16 · 18)
   화면 코드는 여기, 공통 컴포넌트는 ui.js(확인 창 · 알림 띠 · 되돌리기), 판독 완료 카드는 notify.js.
   ============================================================ */
(function () {
  "use strict";
  const esc = (s) => ui.esc(s);
  const nf = (n) => Number(n || 0).toLocaleString();
  const $v = () => document.getElementById("view");
  const onWork = () => document.getElementById("wk2") != null;
  const W = { range: "6m", from: null, to: null };
  window.WORK = W;

  /* ---------------------------------------------------------------- 날짜 도우미 */
  const pad = (n) => String(n).padStart(2, "0");
  const ymOf = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}`;
  const md = (s) => (s || "").slice(5, 10);
  const mdhm = (s) => (s || "").slice(5, 16).replace("T", " ");
  function monthsBack(n, end) {
    const d = end ? new Date(+end.slice(0, 4), +end.slice(5, 7) - 1, 1) : new Date();
    const out = [];
    for (let i = n - 1; i >= 0; i--) out.push(ymOf(new Date(d.getFullYear(), d.getMonth() - i, 1)));
    return out;
  }
  function rangeMonths() {
    if (W.range === "custom" && W.from && W.to) {
      const out = []; let y = +W.from.slice(0, 4), m = +W.from.slice(5, 7);
      while (`${y}-${pad(m)}` <= W.to && out.length < 36) { out.push(`${y}-${pad(m)}`); m++; if (m > 12) { m = 1; y++; } }
      return out;
    }
    if (W.range === "year") { const y = new Date().getFullYear(); return monthsBack(new Date().getMonth() + 1).filter((x) => x.startsWith(String(y))); }
    return monthsBack(W.range === "12m" ? 12 : 6);
  }
  const RANGES = [["6m", "최근 6개월"], ["year", "올해"], ["12m", "최근 12개월"], ["custom", "직접 지정"]];

  /* ---------------------------------------------------------------- 작은 선택 메뉴 */
  let MENU = null;
  function menu(el, items, pick) {
    closeMenu();
    const r = el.getBoundingClientRect();
    MENU = document.createElement("div");
    MENU.className = "wmenu";
    MENU.innerHTML = items.map((x, i) => x.sep ? '<div class="sep"></div>'
      : `<div data-i="${i}" class="${x.on ? "on" : ""}">${esc(x.label)}${x.sub ? `<span>${esc(x.sub)}</span>` : ""}</div>`).join("");
    document.body.appendChild(MENU);
    MENU.style.left = Math.min(r.left, innerWidth - MENU.offsetWidth - 8) + "px";
    MENU.style.top = (r.bottom + MENU.offsetHeight + 4 > innerHeight ? r.top - MENU.offsetHeight - 2 : r.bottom + 2) + "px";
    MENU.style.minWidth = Math.max(150, r.width) + "px";
    MENU.querySelectorAll("[data-i]").forEach((d) => { d.onclick = () => { const it = items[+d.dataset.i]; closeMenu(); pick(it.value, it); }; });
    setTimeout(() => document.addEventListener("mousedown", menuOutside), 0);
  }
  function menuOutside(e) { if (MENU && !MENU.contains(e.target)) closeMenu(); }
  function closeMenu() { if (MENU) { MENU.remove(); MENU = null; } document.removeEventListener("mousedown", menuOutside); }
  window.WORK.menu = menu;

  /* ---------------------------------------------------------------- 화면 */
  /* C2: 올리기 도구 — 0927(사용자 14:23): 검수도 이 프로그램 안에서(서버 중계). 서버 업로드 번호로 그 묶음을 연다 */
  window.isAgent = () => !!(window.ENV && ENV.mode === "agent");
  W.openServer = (u, what) => {
    const sid = u && u.server_upload_id;
    if (what === "result" && sid) return notify.openResult(sid);
    return navigate("review", sid ? { upload: sid } : {});
  };

  /* 올리기 도구: 이 PC 업로드 줄의 검수 수 = 서버 업로드(server_upload_id)의 검수 수 */
  async function loadSrvReview() {
    if (!isAgent()) return;
    const su = await api(SRV("/api/uploads?limit=50")).catch(() => []);
    W.srvRev = Object.fromEntries((su || []).filter((x) => x.review).map((x) => [x.id, x.review]));
  }
  W.revOf = (u) => u.review || (u.server_upload_id && (W.srvRev || {})[u.server_upload_id]) || null;

  async function viewWork() {                                            // 0927: 올리기 도구도 같은 작업 화면(요약 · 진행도는 서버)
    const months = rangeMonths();
    const [s, ups, g] = await Promise.all([
      api("/api/work/summary"),
      api("/api/uploads?limit=10&active=1").catch(() => []),
      api(`/api/work/grid?from=${months[0]}&to=${months[months.length - 1]}`).catch(() => null), loadSrvReview()]);
    W.summary = s; W.uploads = ups; W.grid = g; W.months = months;
    const ap = s.pending ? s.auto / s.pending * 100 : 0;
    /* 0927b(사용자 17:54): 자리 바꿈 — 윗줄 [남은 미검수 · 작업 시작 | 최근 업로드], 가운데 [새로 영상을 수거해오셨나요? | 선별 검수하기],
       그 아래 업로드 진행(대기 중인 업로드 모두). 창 크기를 바꾸면 다른 탭처럼 함께 늘고 준다(폭 제한 없앰) */
    $v().innerHTML = `<div class="wk2" id="wk2">
      <div class="wk2-top">
        <div class="startcard">
          <div class="sc-l"><div class="sc-k">남은 미검수 영상</div>
            <div class="sc-v"><b class="m">${nf(s.pending)}</b><u>편</u></div>
            <div class="sc-sp">${s.pending ? `<div class="scs-a" style="width:${Math.max(ap, s.auto ? 18 : 0).toFixed(1)}%"><b class="m">${nf(s.auto)}</b> 자동 처리 가능</div>
              <div class="scs-b"><b class="m">${nf(s.direct)}</b> 직접 검수</div>` : ""}</div></div>
          <div class="sc-r">
            <button type="button" class="btn primary huge" id="wk-start"${s.pending ? "" : " disabled"}>작업 시작</button>
            <button type="button" class="btn" id="wk-auto"${s.auto ? "" : " disabled"}>${nf(s.auto)}편 자동 처리</button>
          </div>
        </div>
        <div class="card wk-recent"><div class="chead"><h3>최근 업로드</h3><div class="right"><span class="linkb" id="wk-upall">더보기 ›</span></div></div>
          <table class="wt"><thead><tr><th>업로드 시각</th><th>카메라</th><th class="num">영상 (사진)</th><th>상태</th><th class="num">미검수</th><th class="updel-h"></th></tr></thead>
          <tbody id="wk-uptable">${upRowsH(ups)}</tbody></table></div>
      </div>
      <div class="wk2-mid">
        <div id="wk-drop-slot"></div>
        <div class="card"><div class="chead"><h3>선별 검수하기</h3></div>
          <div style="padding:4px 10px 8px">${queueH(s)}</div></div>
      </div>
      <div id="wk-up-slot"></div>
      <div class="card"><div class="chead"><h3>진행도</h3><div class="right">
          <span class="wsel" id="wk-range"><b>${esc(rangeLabel(months))}</b></span></div></div>
        <div style="padding:6px 12px 8px" id="wk-grid">${gridH(g, months)}</div></div>
    </div>`;
    bind();
    if (W.afterRender) W.afterRender();     // 끌어다 놓기 · 업로드 진행 칸(뒤 단계에서 채움)
  }
  window.viewWork = viewWork;

  function rangeLabel(ms) { return ms.length ? `${ms[0]} ~ ${ms[ms.length - 1].slice(5)}` : "-"; }

  function queueH(s) {
    return [["법정보호종 추정", s.protected_pending, "dg", "protected"], ["AI 확신 70% 미만", s.lowconf_pending, "", "low"],
      ["보류함", s.hold, "wn", "hold"]].map((q) =>
      `<div class="wq" data-q="${q[3]}"><div class="wq-t"><b>${q[0]}</b></div>
        <b class="m wq-n ${q[2]}">${nf(q[1])}<u>편</u></b><span class="wq-go">검수</span></div>`).join("");
  }

  const ST = { pending_check: ["확인 대기", "warn"], waiting: ["업로드 대기", "run"], transferring: ["전송 중", "run"], organizing: ["정리 중", "run"],
               queued: ["판독 대기", "run"], inferring: ["AI 판독 중", "run"], done: ["완료", "ok"],
               error: ["오류", "warn"], stopped: ["판독 중지", "warn"] };
  function upStatusText(u) {
    const s = ST[u.status] || [u.status, ""];
    let t = s[0];
    const p = u.progress || {};
    const sd = p.send;                                                     // 0928(13:16): 프로그램이 서버로 보내는 중
    if (sd && sd.total && !u.uploaded_at && sd.done < sd.total && ["queued", "inferring", "stopped"].includes(u.status)) {
      return u.status === "stopped" ? ["전송 중지", s[1]]
        : [`전송 중 (${Math.round(sd.bytes_total ? sd.bytes_done / sd.bytes_total * 100 : sd.done / sd.total * 100)}%)`, (ST.transferring || ["", s[1]])[1]];
    }
    if (u.status === "inferring" && p.infer_total) t += ` (${Math.round(p.infer_done / p.infer_total * 100)}%)`;
    if (u.status === "transferring" && p.tx_total) t += ` (${Math.round(p.tx_done / p.tx_total * 100)}%)`;
    return [t, s[1]];
  }
  /* 0928(사용자 01:48): 줄마다 [삭제](업로드 완전 삭제) — 끝난 업로드(완료 · 오류 · 중지) · 확인 대기만. 올리는 중 · 판독 중은 흐리게 */
  const CAN_DEL = new Set(["done", "error", "stopped", "pending_check"]);
  function delCell(u) {
    return CAN_DEL.has(u.status) ? `<td class="updel"><span class="linkb dl" data-del="${u.id}" title="이 업로드를 완전히 삭제">삭제</span></td>`
      : '<td class="updel"><span class="sub" title="올리는 중 · 판독 중인 업로드는 끝난 뒤 지울 수 있습니다">—</span></td>';
  }
  function upRowsH(ups, all) {
    if (!ups || !ups.length) return '<tr><td colspan="6" class="empty">아직 올린 영상이 없습니다.</td></tr>';
    return (all ? ups : ups.slice(0, 5)).map((u) => {
      const [t, c] = upStatusText(u);
      /* 0928(사용자 15:26): 「오류」 = 실패한 파일이 있음 — 눌러서 실패 목록(빼기 · 다시 시도) */
      const fail = u.status === "error" && u.n_failed;
      return `<tr class="clk" data-up="${u.id}"><td class="m">${all ? esc((u.created_at || "").slice(0, 16).replace("T", " ")) : mdhm(u.created_at)}</td><td>${esc(u.camera_label || u.name || "")}</td>
        <td class="num m">${nf(u.n_videos)}${u.n_photos ? ` (${nf(u.n_photos)})` : ""}</td>
        <td>${fail ? `<span class="ust ${c} ustf" data-fail="${u.id}" title="실패한 파일 보기">${esc(t)} · 실패 ${nf(u.n_failed)}</span>` : `<span class="ust ${c}">${esc(t)}</span>`}</td><td class="num m">${W.revOf(u) ? nf(W.revOf(u).pending) : "—"}</td>${delCell(u)}</tr>`;
    }).join("");
  }
  /* 업로드 완전 삭제 — 영상 · 검수 결과 · 조사기록 · 서버 보관소 프레임 · 이 PC 앱 사본. 원본 폴더의 영상은 그대로 */
  async function purgeUpload(id) {
    const u0 = [...(W.uploads || []), ...(W.allUps || [])].find((x) => x.id === id);
    if (u0 && u0.status === "pending_check") { await W.discardUpload(id); return true; }
    let p;
    try { p = await api(`/api/uploads/${id}/purge`); } catch (e) { ui.error("지울 수 없습니다", e.message); return false; }
    const gone = p.server === "gone";
    const ok = await ui.confirm({ tone: "danger", title: "이 업로드를 완전히 삭제할까요?", ok: "완전히 삭제",
      html: `<div class="dlg-kv"><span>업로드</span><b>${esc(p.name || "")} <span class="sub m">${esc((p.created_at || "").slice(0, 16).replace("T", " "))}</span></b>
          <span>영상 (사진)</span><b class="m">${nf(p.n_videos)}${p.n_photos ? ` (${nf(p.n_photos)})` : ""}</b>
          <span>지울 조사기록</span><b class="m">${nf(p.observations)}건${p.confirmed ? ` <span class="sub">(확정한 영상 ${nf(p.confirmed)}편)</span>` : ""}</b></div>
        <p>이 업로드의 영상 · AI 판독 결과 · 검수 결과 · 조사기록을 ${isAgent() ? "서버와 이 PC에서 " : ""}모두 지웁니다${p.mb >= 1 ? ` (약 ${nf(Math.round(p.mb))}MB)` : ""}.
          <b>되돌릴 수 없습니다.</b></p>
        <p class="sub">원본 폴더의 영상 파일은 그대로입니다 — 다시 올리면 처음부터 판독합니다.${gone ? " 서버에서는 이미 지워졌습니다." : ""}</p>` });
    if (!ok) return false;
    try {
      const r = await api(`/api/uploads/${id}/purge`, { method: "POST", body: "{}" });
      ui.toast({ icon: "✓", title: "업로드를 완전히 삭제했습니다", sub: `영상 ${nf(r.videos || 0)}편 · 조사기록 ${nf(r.observations || 0)}건${r.freed_mb >= 1 ? ` · ${nf(Math.round(r.freed_mb))}MB 비움` : ""}` });
    } catch (e) { ui.error("지우지 못했습니다", e.message); return false; }
    if (document.getElementById("wk2")) window.viewWork();
    return true;
  }
  W.purgeUpload = purgeUpload;
  /* 0928(사용자 15:26): 실패 목록 — 파일마다 [빼기](없는 것으로) · [모두 빼기] · [다시 시도]. 실패가 더 없으면 「완료」 */
  async function failedDlg(id) {
    let d;
    try { d = await api(`/api/uploads/${id}`); } catch (e) { ui.error(e.message); return; }
    const list = () => (d.failed || []).length ? `<table class="t failt"><tr><th>파일</th><th>사유</th><th></th></tr>${d.failed.map((f) =>
      `<tr><td class="m">${esc(f.filename)}</td><td class="sub">${esc(f.error || "")}</td><td><span class="linkb" data-x="${f.id}">빼기</span></td></tr>`).join("")}</table>`
      : '<p class="sub">실패한 파일이 없습니다.</p>';
    const drop = async (ids) => {
      try {
        const r = await api(`/api/uploads/${id}/failed/dismiss`, { method: "POST", body: JSON.stringify({ file_ids: ids }) });
        d.failed = (d.failed || []).filter((f) => ids.length && !ids.includes(f.id));
        if (!ids.length) d.failed = [];
        if (r.status === "done") ui.toast({ title: "완료로 바꿨습니다", sub: `실패한 파일 ${nf(r.dismissed)}편을 뺐습니다` });
        return r;
      } catch (e) { ui.error(e.message); return null; }
    };
    const v = await ui.dialog({ tone: "warn", title: `실패한 파일 ${nf((d.failed || []).length)}편`, w: 620, cancelValue: null,
      html: `<div class="faillist">${list()}</div><p class="sub">빼면 이 업로드에 없는 것으로 봅니다(원본 파일은 그대로). 실패한 파일이 없으면 「완료」로 바뀝니다.</p>`,
      buttons: [{ label: "닫기", value: null }, { label: "다시 시도", value: "retry" }, { label: "모두 빼기", primary: true, value: "all" }],
      onOpen: (box, me) => {
        box.querySelector(".faillist").onclick = async (e) => {
          const x = e.target.closest("[data-x]"); if (!x) return;
          const r = await drop([+x.dataset.x]); if (!r) return;
          box.querySelector(".faillist").innerHTML = list();
          const h = box.querySelector(".dlg-h b"); if (h) h.textContent = `실패한 파일 ${nf(d.failed.length)}편`;
          if (!d.failed.length) me.close("gone");
        };
      } });
    if (v === "all") await drop([]);
    else if (v === "retry") {
      try { const r = await api(`/api/uploads/${id}/retry`, { method: "POST" }); ui.toast({ tone: "info", title: `실패한 ${nf(r.retried)}편을 다시 시도합니다` }); }
      catch (e) { ui.error(e.message); }
    }
    if (v && document.getElementById("wk2")) { W.focus = id; W.refresh(true); }
  }
  W.failedDlg = failedDlg;
  /* [더보기] — 모든 업로드 기록(새 것부터) · 줄을 누르면 그 업로드 검수 · [삭제] */
  async function allUploads() {
    let ups;
    try { ups = await api("/api/uploads?limit=1000"); } catch (e) { ui.error(e.message); return; }
    W.allUps = ups;
    const html = `<div class="upall"><table class="wt"><thead><tr><th>업로드 시각</th><th>카메라</th><th class="num">영상 (사진)</th><th>상태</th><th class="num">미검수</th><th class="updel-h"></th></tr></thead>
      <tbody>${upRowsH(ups, true)}</tbody></table></div>`;
    await ui.dialog({ icon: "≡", title: `모든 업로드 기록 — ${nf(ups.length)}건`, w: 760, html, cancelValue: null, buttons: [{ label: "닫기", value: null }],
      onOpen: (box, me) => {
        box.querySelector("tbody").onclick = async (e) => {
          const d = e.target.closest("[data-del]");
          if (d) {
            e.stopPropagation();
            if (await purgeUpload(+d.dataset.del)) { const tr = d.closest("tr"); if (tr) tr.remove(); }
            return;
          }
          const fl = e.target.closest("[data-fail]");
          if (fl) { e.stopPropagation(); me.close(null); failedDlg(+fl.dataset.fail); return; }
          const tr = e.target.closest("tr[data-up]");
          if (tr) { me.close(null); W.uploads = [...(W.uploads || []), ...ups.filter((x) => !(W.uploads || []).some((y) => y.id === x.id))]; openUpload(+tr.dataset.up); }
        };
      } });
  }
  window.WORK.upRowsH = upRowsH;
  window.WORK.upStatusText = upStatusText;

  /* 진행도 — 카메라 × 월 + 합계 막대. 칸 값 = 확정 비율(✓ · % · -), 판독 중인 카메라의 빈 칸은 「AI 판독 중」 */
  function gridH(g, months) {
    if (!g || !g.rows || !g.rows.length) return '<div class="wk-empty">등록된 카메라가 없습니다.</div>';
    const head = `<tr><th class="wcam"></th>${months.map((m) => `<th class="clk" data-m="${m}">${months.length > 6 ? m.slice(2).replace("-", ".") : (+m.slice(5)) + "월"}</th>`).join("")}<th class="sumh">합계</th></tr>`;
    const rows = g.rows.filter((r) => r.total.n || r.camera_id != null).map((r) => {
      const by = {}; r.cells.forEach((c) => { by[c.key] = c; });
      const lastM = r.cells.filter((c) => c.n && c.key).map((c) => c.key).sort().pop() || months[months.length - 1];   // 판독 중인 카메라: 마지막 촬영 달부터
      const cells = months.map((m) => {
        const c = by[m];
        if (!c || !c.n) return r.inferring && m >= lastM ? '<td class="mc run">AI 판독 중</td>' : '<td class="mc no">-</td>';
        const p = Math.round((c.auto + c.human) / c.n * 100);
        const cls = p === 100 ? "ok" : p === 0 ? "no" : "ing";
        return `<td class="mc ${cls} clk" data-c="${r.camera_id}" data-m="${m}" title="${esc(r.camera)} · ${m} — 확정 ${c.auto + c.human} / ${c.n}편 · 보류 ${c.hold}">${p === 100 ? "✓" : p + "%"}</td>`;
      }).join("");
      const t = r.total, tot = t.n || 1;
      const seg = [[t.auto, "au", "자동 처리", "auto"], [t.human, "hu", "작업자 검수", "human"], [t.pending, "re", "미검수", "pending"], [t.hold, "ho", "보류", "hold"]]
        .map((q) => q[0] ? `<i class="${q[1]}" style="width:${(q[0] / tot * 100).toFixed(1)}%" title="${q[2]} ${nf(q[0])}편" data-c="${r.camera_id}" data-s="${q[3]}"></i>` : "").join("");
      return `<tr><th class="wcam clk" data-c="${r.camera_id}">${esc(r.camera)}</th>${cells}
        <td class="mc sum"><div class="sumc"><div class="sbar">${seg}</div><span class="m">${nf(t.auto + t.human)}/${nf(t.n)}</span></div></td></tr>`;
    }).join("");
    return `<table class="wmini">${head}${rows}</table>
      <div class="wleg"><span><i class="au"></i>자동 처리</span><span><i class="hu"></i>작업자 검수</span><span><i class="re"></i>미검수</span><span><i class="ho"></i>보류</span></div>`;
  }

  /* ---------------------------------------------------------------- 동작 */
  const camQ = (c) => (c === "null" || c == null ? "0" : c);
  function bind() {
    const v = $v();
    v.querySelector("#wk-start").onclick = () => navigate("review", { status: "pending", sort: "shot" });          // W-2
    v.querySelector("#wk-auto").onclick = () => autoConfirm({});                                                 // W-9
    v.querySelectorAll(".wq").forEach((el) => {                                                                  // W-40
      el.onclick = () => {
        const q = el.dataset.q;
        if (q === "hold") return navigate("hold");
        navigate("review", q === "protected" ? { status: "pending", protected: 1, sort: "grade" } : { status: "pending", low_conf: 1, sort: "conf" });
      };
    });
    v.querySelector("#wk-upall").onclick = () => allUploads();                                                   // 0928 01:48
    v.querySelector("#wk-uptable").onclick = (e) => {                                                            // W-41
      const d = e.target.closest("[data-del]");
      if (d) { e.stopPropagation(); purgeUpload(+d.dataset.del); return; }
      const fl = e.target.closest("[data-fail]");
      if (fl) { e.stopPropagation(); failedDlg(+fl.dataset.fail); return; }
      const tr = e.target.closest("tr[data-up]");
      if (tr) openUpload(+tr.dataset.up);
    };
    v.querySelector("#wk-range").onclick = (e) => {                                                              // W-16
      menu(e.currentTarget, RANGES.map(([k, l]) => ({ value: k, label: l, on: W.range === k })), async (k) => {
        if (k === "custom") {
          const ms = rangeMonths();
          const a = await ui.prompt({ title: "진행도 기간", text: "시작 달 ~ 끝 달 (예: 2026-03 ~ 2026-09)" }, `${ms[0]} ~ ${ms[ms.length - 1]}`);
          if (a == null) return;
          const m = /(\d{4})-(\d{1,2})\s*~\s*(\d{4})-(\d{1,2})/.exec(a);
          if (!m) { ui.error("형식: 2026-03 ~ 2026-09"); return; }
          W.from = `${m[1]}-${pad(m[2])}`; W.to = `${m[3]}-${pad(m[4])}`;
          if (W.from > W.to) [W.from, W.to] = [W.to, W.from];
        }
        W.range = k; viewWork();
      });
    };
    v.querySelector("#wk-grid").onclick = (e) => {
      const t = e.target.closest("[data-c],[data-m]");
      if (!t) return;
      const c = t.dataset.c, m = t.dataset.m, s = t.dataset.s;
      if (s) {                                                                                                   // W-18
        if (s === "hold") return navigate("hold");
        const p = { camera: camQ(c), sort: "shot" };
        if (s === "pending") p.status = "pending"; else { p.status = "confirmed"; p.how = s; }
        return navigate("review", p);
      }
      if (c != null && m) return navigate("review", { camera: camQ(c), from: m, to: m, sort: "shot" });       // W-10
      if (c != null) return navigate("review", { camera: camQ(c), status: "pending", sort: "shot" });         // W-11
      if (m) return navigate("review", { from: m, to: m, sort: "shot" });                                     // W-12
    };
  }

  /* 최근 업로드 줄 — 판독이 끝난 묶음은 그 업로드 검수, 확인 대기는 확인 창, 나머지는 안내 */
  function openUpload(id) {
    const u = (W.uploads || []).find((x) => x.id === id);
    if (u && u.status === "pending_check" && W.openCheck) return W.openCheck(id);
    if (isAgent()) {
      if (u && u.server_upload_id) return navigate("review", { upload: u.server_upload_id });
      ui.toast({ tone: "info", title: "서버 판독이 시작되면 검수할 수 있습니다" }); return;
    }
    if (u && !u.run_id) { ui.toast({ tone: "info", title: "판독이 끝나면 검수할 수 있습니다" }); return; }
    navigate("review", { upload: id });
  }
  window.WORK.openUpload = openUpload;

  /* [N편 자동 처리](W-9 · 04-1 W-54) — 06 자동 처리 창(S5c) 전까지: 기본 조건(최소 확신 70% · 빈영상 포함 ·
     포유류 미포함) 그대로 N-1 확인 창 → 확정 → 알림 띠 묶음 [되돌리기] */
  /* W-9 · W-54 [N편 자동 처리] — S5c: 06 자동 처리 창(batch.js)을 연다(범위 = 그 업로드) */
  async function autoConfirm(p) {
    window.BATCH.open(p && p.upload_id ? { upload_id: p.upload_id } : {});
  }

  window.WORK.autoConfirm = autoConfirm;
})();

/* ============================================================
   S5b 업로드 진행 칸(W-20) — 확인 · 전송 · 정리 · 판독 대기 · AI 판독 · 완료
   [판독 중지](W-21 · N-3) · [이어서 판독] · ⚠ [실패 목록] [다시 시도] · 완료 [결과 요약](04-1) [검수 시작]
   진행 중이면 2초, 아니면 10초마다 GET /api/uploads 로 다시 그린다. 진행 중이던 묶음이 끝나면 판독 완료 카드를
   곧바로 띄우고(notify.poll) 수치 · 진행도를 다시 읽는다.
   ============================================================ */
(function () {
  "use strict";
  const W = window.WORK;
  const esc = (s) => ui.esc(s);
  const nf = (n) => Number(n || 0).toLocaleString();
  const mdhm = (s) => (s || "").slice(5, 16).replace("T", " ");
  const ACTIVE = ["waiting", "transferring", "organizing", "queued", "inferring"];     // 0927b: waiting = 업로드 대기
  const STEPS = ["확인", "전송", "정리", "판독 대기", "AI 판독", "완료"];
  const onWork = () => document.getElementById("wk2") != null;
  let timer = null;
  const hist = {};                 // 남은 시간 — 업로드 · 단계별 첫 표본 {t, v}

  function current() {
    const ups = W.uploads || [];
    return ups.find((u) => u.id === W.focus) || ups.find((u) => ACTIVE.includes(u.status) && u.status !== "waiting") ||
      ups.find((u) => u.status === "waiting") || ups.find((u) => u.status === "pending_check") || ups[0] || null;
  }
  /* 0928(사용자 13:16 「업로드 진행 현황 표시가 어긋남」): 프로그램(올리기 도구)은 이 PC 준비(해시 · 사본)가 끝난 뒤 서버로 보내는
     동안이 진짜 전송 — 그동안 「AI 판독 중」이 아니라 「전송」 단계 · 서버로 보낸 편 · 바이트(보내는 중인 편은 받은 만큼). 판독은 곁에 */
  const sendOf = (u) => {
    const s = (u.progress || {}).send;
    return s && s.total && !u.uploaded_at && ["queued", "inferring", "stopped"].includes(u.status) && s.done < s.total ? s : null;
  };
  W.sendOf = sendOf;
  function stageOf(u) {
    const p = u.progress || {};
    if (sendOf(u)) return 1;
    switch (u.status) {
      case "pending_check": return 0;
      case "waiting": return 1;
      case "transferring": return 1;
      case "organizing": return 2;
      case "queued": return 3;
      case "inferring": return 4;
      case "stopped": return p.tx_done < p.tx_total ? 1 : 4;
      default: return 5;
    }
  }
  /* 0927 #2: 예상 시간은 둘로 — 「업로드 남은 시간」(보내는 속도) · 「AI 판독 예상/남은 시간」(서버 편당 판독 초 × 남은 편) */
  const mins = (sec) => (sec < 60 ? "1분 미만" : `약 ${Math.round(sec / 60)}분`);
  function etaSec(u, key, done, total) {
    const k = u.id + key, now = Date.now();
    if (!hist[k] || done < hist[k].v) hist[k] = { t: now, v: done };
    const h = hist[k], rate = (done - h.v) / Math.max(1, (now - h.t) / 1000);
    if (!(rate > 0) || done >= total) return null;
    return (total - done) / rate;
  }
  const etaH = (label, sec, pre) => (sec == null ? "" : `<span class="eta${pre ? " pre" : ""}">${label} ${pre ? "예상" : "남은 시간"} <b class="m">${mins(sec)}</b></span>`);
  function aiLeft(u, measured) {
    const p = u.progress || {}, left = Math.max(0, (p.infer_total || p.tx_total || 0) - (p.infer_done || 0));
    if (!left) return null;
    return measured != null ? measured : (p.ai_spv ? left * p.ai_spv : null);
  }
  /* 0927 #3: 업로드 시작 → 업로드 완료 → AI 판독 완료 시각 */
  const hm = (t) => (t ? `<b class="m">${esc(t.slice(11, 16))}</b>` : '<b class="m nil">—</b>');
  function timesH(u) {
    if (u.status === "pending_check" || !u.started_at) return "";
    const fin = u.status === "done" || u.status === "error" ? u.finished_at : null;
    const tot = fin ? Math.max(1, Math.round((new Date(fin) - new Date(u.started_at)) / 60000)) : 0;
    return `<div class="up-t"><span>업로드 시작 ${hm(u.started_at)}</span><i>→</i><span>업로드 완료 ${hm(u.uploaded_at)}</span><i>→</i><span>AI 판독 완료 ${hm(fin)}</span>` +
      (tot ? `<span class="tot">총 ${nf(tot)}분</span>` : "") + (u.organize ? `<span class="orgc" title="확정할 때마다 원본 이름 · 폴더를 바꿉니다">원본 자동 정리${u.n_organized ? ` ${nf(u.n_organized)}편` : ""}</span>` : "") + "</div>";
  }
  const mb = (b) => (b / 1048576 >= 1000 ? (b / 1073741824).toFixed(1) + "GB" : (b / 1048576).toFixed(1) + "MB");
  /* 0928(사용자 #13): 파일 수 대신 영상 · 사진을 나눠서 — 「영상 N개 · 사진 M개」, 진행은 「영상 n / N · 사진 n / M」 */
  W.vpText = (v, p) => `영상 ${nf(v)}개${p ? ` · 사진 ${nf(p)}개` : ""}`;
  W.vpPair = (v, p) => `영상 ${nf(v[0])} / ${nf(v[1])}${p && p[1] ? ` · 사진 ${nf(p[0])} / ${nf(p[1])}` : ""}`;
  const txPair = (p) => (p.tx ? W.vpPair(p.tx.videos, p.tx.photos) : `${nf(p.tx_done)} / ${nf(p.tx_total)}편`);
  const infPair = (p) => (p.infer ? W.vpPair(p.infer.videos, p.infer.photos) : `${nf(p.infer_done)} / ${nf(p.infer_total)}편`);

  function panelH() {
    if (W.recvH) { const r = W.recvH(); if (r) return r; }      // 끌어다 놓은 파일을 받는 중(다음 커밋)
    const u = current();
    if (!u) return '<div class="upst" id="upstat"><div class="up-h"><b>업로드 진행</b><span class="sub">진행 중인 업로드가 없습니다</span></div></div>';
    const cur = stageOf(u), p = u.progress || {}, st = u.status;
    const bad = st === "stopped" || st === "error";
    const steps = STEPS.map((s, i) => {
      const done = i < cur || (cur === 5 && st === "done");
      const now = i === cur && !done;
      return `<span class="us${done ? " done" : ""}${now ? " now" : ""}${now && bad ? " stop" : ""}"><i>${done ? "✓" : now && st === "error" ? "!" : i + 1}</i>${s}</span>`;
    }).join('<span class="us-l"></span>');
    let pct = 0, line = "", btn = "";
    const rv = (W.revOf && W.revOf(u)) || { pending: 0, auto: 0 };
    const sd = sendOf(u);
    const sdPair = sd ? W.vpPair(sd.videos, sd.photos) : "";
    const infSide = () => (p.infer_done ? ` · AI 판독 ${infPair(p)}` : "");
    if (sd && st !== "stopped") {                                   // 서버로 보내는 중(판독은 서버가 곁에서)
      pct = sd.bytes_total ? sd.bytes_done / sd.bytes_total * 100 : (sd.done / sd.total * 100);
      /* 0928(사용자 15:38): 두 줄로 — 전송(편 · 용량) / AI 판독(편). 줄 안에서는 끊지 않는다 */
      line = `<span class="upl"><span><b>서버로 전송 중</b> ${sdPair} · ${mb(sd.bytes_done)} / ${mb(sd.bytes_total)}</span>` +
        `<span><b>AI 판독</b> ${infPair(p)}</span>${u.message ? `<span class="wn">${esc(u.message)}</span>` : ""}` +
        `<span class="etas">${etaH("업로드", etaSec(u, "send", sd.bytes_done, sd.bytes_total))}${etaH("AI 판독", aiLeft(u), true)}</span></span>`;
      btn = `<button type="button" class="btn tiny" data-a="stop">판독 중지</button>`;
    } else if (sd) {                                                // 보내다 멈춤
      pct = sd.bytes_total ? sd.bytes_done / sd.bytes_total * 100 : 0;
      line = `<b class="wn">전송 중지</b> ${sdPair} 전송됨${infSide()}${u.message ? ` — ${esc(u.message)}` : ""}`;
      btn = (rv.pending ? `<button type="button" class="btn tiny" data-a="review">검수 시작</button>` : "") +
        `<button type="button" class="btn tiny primary" data-a="resume">이어서 판독</button>`;
    } else if (st === "pending_check") {
      pct = 0; line = `<b>확인 대기</b> 아직 올리지 않은 폴더 ${nf(p.pending_folders)}개 — 날짜 · 카메라를 확인해 주세요`;
      btn = `<button type="button" class="btn tiny" data-a="discard">업로드 지우기</button><button type="button" class="btn tiny primary" data-a="check">확인하러 가기</button>`;
    } else if (st === "waiting") {                                                  // 0927b: 업로드 대기열
      pct = 0; line = `<b>업로드 대기</b> 앞 업로드가 끝나면 시작합니다${p.wait_pos ? ` · 대기 ${nf(p.wait_pos)}번째` : ""}`;
      btn = `<button type="button" class="btn tiny" data-a="cancelwait">업로드 취소</button>`;
    } else if (st === "transferring") {
      pct = p.tx_total ? p.tx_done / p.tx_total * 100 : 0;
      line = `<b>전송 중</b> ${txPair(p)} · ${mb(p.bytes_done)} / ${mb(p.bytes_total)}</span><span class="etas">${etaH("업로드", etaSec(u, "tx", p.bytes_done, p.bytes_total))}${etaH("AI 판독", aiLeft(u), true)}`;
    } else if (st === "organizing") {
      pct = 100; line = `<b>정리 중</b> 카메라 × 촬영 날짜 배정 · 중복 건너뛰기 · 썸네일${u.n_dup ? ` · 건너뛴 중복 ${nf(u.n_dup)}편` : ""}`;
    } else if (st === "queued") {
      pct = 100; line = `<b>판독 대기</b> 앞 묶음 판독이 끝나면 시작${p.queue_pos ? ` · 대기 ${p.queue_pos}번째` : ""}</span><span class="etas">${etaH("AI 판독", aiLeft(u), true)}`;
      btn = `<button type="button" class="btn tiny" data-a="stop">판독 중지</button>`;
    } else if (st === "inferring") {
      pct = p.infer_total ? p.infer_done / p.infer_total * 100 : 0;
      line = `<b>AI 판독 중</b> ${infPair(p)}${u.message ? ` <span class="wn">${esc(u.message)}</span>` : ""}</span><span class="etas">${etaH("AI 판독", aiLeft(u, etaSec(u, "inf", p.infer_done, p.infer_total)))}`;
      btn = `<button type="button" class="btn tiny" data-a="stop">판독 중지</button>`;
    } else if (st === "stopped") {
      const tx = p.tx_done < p.tx_total;
      pct = tx ? (p.tx_total ? p.tx_done / p.tx_total * 100 : 0) : (p.infer_total ? p.infer_done / p.infer_total * 100 : 0);
      line = tx ? `<b class="wn">전송 중지</b> ${txPair(p)} 전송됨${u.message ? ` — ${esc(u.message)}` : ""}`
        : `<b class="wn">판독 중지</b> ${infPair(p)} 판독됨${u.message ? ` — ${esc(u.message)}` : ""}`;
      btn = (rv.pending ? `<button type="button" class="btn tiny" data-a="review">검수 시작</button>` : "") +
        `<button type="button" class="btn tiny primary" data-a="resume">이어서 판독</button>`;
    } else if (st === "error") {
      pct = 100;
      line = `<b class="wn">⚠ 오류</b> ${nf(u.n_failed)}편 실패${u.n_failed ? "" : ` — ${esc(u.message || "")}`}${rv.pending ? ` · 검수 가능 ${nf(rv.pending)}편` : ""}`;
      btn = (u.n_failed ? `<span class="linkb" data-a="failed">실패 목록</span><button type="button" class="btn tiny" data-a="retry">다시 시도</button>` : "") +
        (rv.pending ? `<button type="button" class="btn tiny primary" data-a="review">검수 시작</button>` : "");
    } else {
      pct = 100;
      line = `<b>완료</b> 검수 가능 ${nf(rv.pending)}편 · 자동 처리 가능 <span class="autoc m">${nf(rv.auto)}</span>${u.n_dup ? ` · 중복 ${nf(u.n_dup)}편 건너뜀` : ""}`;
      btn = `<span class="linkb" data-a="result">결과 요약</span><button type="button" class="btn tiny primary" data-a="review">검수 시작</button>`;
      if (isAgent()) {
        line = `<b>완료</b> 서버 판독 ${nf(u.n_done)}편${W.revOf(u) ? ` · 검수 가능 ${nf(rv.pending)}편` : ""}${u.n_dup ? ` · 중복 ${nf(u.n_dup)}편 건너뜀` : ""}`;
        btn = `<span class="linkb" data-a="result">결과 요약</span><button type="button" class="btn tiny primary" data-a="review">검수 시작</button>`;
      }
    }
    const others = (W.uploads || []).filter((x) => x.id !== u.id && (ACTIVE.includes(x.status) || x.status === "pending_check")).length;
    return `<div class="upst" id="upstat" data-up="${u.id}">
      <div class="up-h"><b>업로드 진행</b><span class="sub">${esc(u.camera_label || u.name || "")} · ${W.vpText(u.n_videos, u.n_photos)}<br>${mdhm(u.created_at)} 올림${others ? ` · 외 ${others}건` : ""}</span></div>
      <div class="us-row">${steps}</div>
      <div class="up-d"><div class="prog"><i class="s1" style="width:${pct.toFixed(1)}%"></i></div>
        <div class="up-f"><span>${line}</span><span class="up-btns">${btn}</span></div>${timesH(u)}</div></div>`;
  }

  /* 0927b(사용자 17:54): 대기 중인 모든 작업 — 진행 칸 아래 목록(받기 대기 · 업로드 대기 · 확인 대기 · 올리는 중 · 판독 중).
     줄을 누르면 위 진행 칸에 그 업로드를 크게 보인다.
     0928(사용자 10:21): 판독 중지한 업로드도 — 다른 업로드가 진행 칸을 차지하고 있어도 [이어서 판독]할 수 있게 */
  function waitListH(cur) {
    const ups = (W.uploads || []).filter((x) => (!cur || x.id !== cur.id) && (ACTIVE.includes(x.status) || x.status === "pending_check" || x.status === "stopped"));
    const rq = W.recvQ || [];
    if (!ups.length && !rq.length) return "";
    /* 0928(사용자 12:04): 작업 시작 시각 순서(아직 시작 전이면 올린 시각) — 끌어다 놓아 받기를 기다리는 것은 맨 뒤 */
    const at = (x) => x.started_at || x.created_at || "";
    ups.sort((a, b) => (at(a) < at(b) ? -1 : at(a) > at(b) ? 1 : a.id - b.id));
    const row = (st, cls, name, prog, n, when, btn, id) => `<div class="upq-r${id ? " clk" : ""}"${id ? ` data-up="${id}"` : ""}>
        <span class="ust ${cls}">${esc(st)}</span><b class="nm">${esc(name)}</b>${prog}<span class="n m">${n}</span><span class="t m">${when}</span><span class="b">${btn}</span></div>`;
    return `<div class="upq"><div class="upq-h">대기 중인 작업 <b class="m">${nf(ups.length + rq.length)}</b></div>` +
      ups.map((x) => {
        let [t, c] = W.upStatusText(x); const p = x.progress || {};
        t = t.replace(/ \(\d+%\)$/, "");                                                  // 0928(12:04): 진행률은 옆 진행 칸에
        if (x.status === "stopped" && p.tx_done < p.tx_total) t = "전송 중지";                  // 진행 칸과 같은 말
        const btn = x.status === "waiting" ? '<button type="button" class="btn tiny" data-a="cancelwait">업로드 취소</button>'
          : x.status === "pending_check" ? '<button type="button" class="btn tiny" data-a="check">확인하러 가기</button>'
          : x.status === "stopped" ? '<button type="button" class="btn tiny primary" data-a="resume">이어서 판독</button>' : "";
        return row(t + (x.status === "waiting" && p.wait_pos ? ` ${p.wait_pos}번째` : ""), c, x.camera_label || x.name || "", briefH(x), W.vpText(x.n_videos, x.n_photos),
          x.started_at ? `${mdhm(x.started_at)} 시작` : `${mdhm(x.created_at)} 올림`, btn, x.id);
      }).join("") +
      rq.map((q, i) => row("받기 대기", "run", q.label, briefH(null), q.k ? W.vpText(q.k.v, q.k.p) : `파일 ${nf(q.n)}개`, "", `<button type="button" class="btn tiny" data-q="${i}">취소</button>`, 0)).join("") + "</div>";
  }
  /* 0928(사용자 12:04): 대기 중인 작업 한 줄의 진행 — 단계(1~6, 진행 칸과 같은 단계) · 진행률 막대 · 수. 목록은 2초마다 다시 그림 */
  function briefH(u) {
    const bar = (pct, txt, stage, cls) => `<span class="upq-p${cls ? " " + cls : ""}"><i class="stg">${esc(stage)}</i>` +
      `<span class="pb"><i style="width:${Math.max(0, Math.min(100, pct || 0)).toFixed(1)}%"></i></span><span class="pt m">${txt}</span></span>`;
    if (!u) return bar(0, "—", "받기 전", "idle");
    const p = u.progress || {}, st = u.status, cur = stageOf(u), stage = `${cur + 1}/6 ${STEPS[cur]}`;
    const pc = (d, t) => (t ? Math.floor(d / t * 100) : 0);
    const sd = sendOf(u);
    if (sd) return bar(pc(sd.bytes_done, sd.bytes_total), `${pc(sd.bytes_done, sd.bytes_total)}% · ${nf(sd.done)}/${nf(sd.total)}`, stage, st === "stopped" ? "stop" : "");
    if (st === "pending_check") return bar(0, "—", stage, "idle");
    if (st === "waiting") return bar(0, p.wait_pos ? `${nf(p.wait_pos)}번째` : "—", stage, "idle");
    if (st === "transferring") return bar(pc(p.tx_done, p.tx_total), `${pc(p.tx_done, p.tx_total)}% · ${nf(p.tx_done)}/${nf(p.tx_total)}`, stage);
    if (st === "organizing") return bar(100, "100%", stage);
    if (st === "queued") return bar(0, p.queue_pos ? `${nf(p.queue_pos)}번째` : "—", stage, "idle");
    if (st === "inferring") { const t = p.infer_total || p.tx_total; return bar(pc(p.infer_done, t), `${pc(p.infer_done, t)}% · ${nf(p.infer_done)}/${nf(t)}`, stage); }
    if (st === "stopped") {
      const tx = p.tx_done < p.tx_total, d = tx ? p.tx_done : p.infer_done, t = tx ? p.tx_total : p.infer_total;
      return bar(pc(d, t), `${pc(d, t)}% · ${nf(d)}/${nf(t)}`, stage, "stop");
    }
    return bar(100, "100%", stage);
  }
  function paint() {
    const slot = document.getElementById("wk-up-slot");
    if (!slot) return;
    const rv = W.recvH ? W.recvH() : "";
    const u = rv ? null : current();
    slot.innerHTML = (rv || panelH()) + waitListH(u);
    const tb = document.getElementById("wk-uptable");
    if (tb && W.uploads) tb.innerHTML = W.upRowsH(W.uploads);
    const box = document.getElementById("upstat");
    if (box && !rv) box.onclick = (e) => { const a = e.target.closest("[data-a]"); if (a) act(a.dataset.a, +box.dataset.up); };
    const q = slot.querySelector(".upq");
    if (q) q.onclick = (e) => {
      const qi = e.target.closest("[data-q]"); if (qi) return W.dropQCancel && W.dropQCancel(+qi.dataset.q);
      const r = e.target.closest(".upq-r[data-up]"); if (!r) return;
      const a = e.target.closest("[data-a]");
      if (a) return act(a.dataset.a, +r.dataset.up);
      W.focus = +r.dataset.up; paint();                                              // 줄 → 위 진행 칸에
    };
  }
  W.paintPanel = paint;

  async function act(a, id) {
    const u = (W.uploads || []).find((x) => x.id === id) || {};
    const p = u.progress || {};
    try {
      if (a === "check") return W.openCheck ? W.openCheck(id) : null;
      if (a === "discard") return W.discardUpload(id);
      if (a === "cancelwait") {                                                          // 0927b: 업로드 대기 취소 — 한 번 더 묻는다
        const ok = await ui.confirm({ tone: "warn", title: "업로드를 취소할까요?", ok: "업로드 취소", cancel: "계속 기다리기",
          html: `<p><b>${esc(u.camera_label || u.name || "")}</b> · 영상 ${nf(u.n_videos)}편은 올리지 않고 「확인 대기」로 돌아갑니다.</p>` +
            '<p class="sub">나중에 [확인하러 가기]에서 다시 올리거나 지울 수 있습니다.</p>' });
        if (!ok) return;
        await api(`/api/uploads/${id}/cancel-wait`, { method: "POST" });
        ui.toast({ tone: "info", title: "업로드를 취소했습니다", sub: "확인 대기로 돌아갔습니다" });
      } else
      if (isAgent() && (a === "review" || a === "result")) return W.openServer(u, a);  // C2 — 서버 업로드 번호로
      if (a === "review") return navigate("review", { upload: id });
      if (a === "result") return notify.openResult(id);
      if (a === "stop") {                                                                   // W-21 · N-3
        const done = p.infer_done || 0, rest = Math.max((p.infer_total || 0) - done, 0);
        const ok = await ui.confirm({ tone: "danger", title: "AI 판독을 중지할까요?", ok: "판독 중지", cancel: "계속 판독",
          html: `<p>판독이 끝난 <b>${nf(done)}편</b>은 그대로 남고, 남은 <b>${nf(rest)}편</b>은 판독하지 않습니다.</p>` +
            '<p class="sub">나중에 [이어서 판독]할 수 있습니다.</p>' });
        if (!ok) return;
        await api(`/api/uploads/${id}/stop`, { method: "POST" });
        ui.toast({ tone: "info", title: "판독을 멈추는 중입니다", sub: "지금 판독 중인 영상까지 마치고 멈춥니다" });
      } else if (a === "resume") {
        await api(`/api/uploads/${id}/resume`, { method: "POST" });
        ui.toast({ tone: "info", icon: "▶", title: "이어서 판독합니다" });
      } else if (a === "retry") {
        const r = await api(`/api/uploads/${id}/retry`, { method: "POST" });
        ui.toast({ tone: "info", icon: "↻", title: `실패한 ${nf(r.retried)}편을 다시 시도합니다` });
      } else if (a === "failed") {
        await W.failedDlg(id);                                   // 0928(15:26): 빼기 · 다시 시도까지
        return;
      }
      W.focus = id;
      refresh(true);
    } catch (e) { ui.error(e.message); }
  }

  /* 다시 읽기 — 진행 중이던 묶음이 끝나면 판독 완료 카드 · 수치 · 진행도 */
  /* 0928(사용자 13:16 「진행 현황 표시가 어긋남」): 다시 읽기가 겹치면(단추 · 2초 타이머) 늦게 도착한 옛 응답이 새 응답을 덮지 않게 차례 번호 */
  let seq = 0;
  async function refresh(soon) {
    clearTimeout(timer);
    if (!onWork()) return;
    const my = ++seq;
    const before = {};
    (W.uploads || []).forEach((u) => { before[u.id] = u.status; });
    let got = null;
    try { got = await api("/api/uploads?limit=10&active=1"); } catch (e) {}
    if (my !== seq) return;                                               // 더 새 다시 읽기가 있음
    if (got) W.uploads = got;
    if (!onWork()) return;
    const finished = W.uploads.some((u) => ACTIVE.includes(before[u.id]) && !ACTIVE.includes(u.status));
    if (finished) {
      try { notify.poll(); } catch (e) {}
      if (!W.busy()) { W.focus = null; return window.viewWork(); }     // 수치 · 진행도까지 새로
    }
    paint();
    schedule(soon);
  }
  function schedule(soon) {
    clearTimeout(timer);
    const busy = (W.uploads || []).some((u) => ACTIVE.includes(u.status)) || (W.recvBusy && W.recvBusy());
    timer = setTimeout(() => refresh(), soon ? 800 : busy ? 2000 : 5000);
  }
  W.refresh = refresh;
  /* 창 · 메뉴 · 받기가 떠 있으면 화면 전체를 다시 그리지 않는다 */
  W.busy = () => !!(document.querySelector(".wk-ovwrap") || document.querySelector(".wmenu") || (W.recvBusy && W.recvBusy()));

  const prevAfter = W.afterRender;
  W.afterRender = () => { if (prevAfter) prevAfter(); paint(); schedule(); };
})();

/* ============================================================
   S5b 끌어다 놓기(W-3) — 폴더 · 영상 · 사진을 끌어다 놓거나 칸을 눌러 [폴더 고르기] · [파일 고르기].
   파일 내용을 그대로 나눠 보낸다(S4 POST /api/uploads/drop → …/{token}/files × N → …/finish, 경로 불필요).
   보내는 동안 업로드 진행 칸이 「받는 중」 진행 막대(n/N 파일 · 용량 · 남은 시간 · [취소]).
   다 받으면 03-1 설치 기간 확인 창(W.openCheck)을 연다.
   ============================================================ */
(function () {
  "use strict";
  const W = window.WORK;
  const nf = (n) => Number(n || 0).toLocaleString();
  const EXT = /\.(mp4|avi|mov|mkv|mpg|mpeg|wmv|m4v|jpe?g|png|tiff?|heic|bmp|webp)$/i;   // 서버 MEDIA_EXTS 와 같음
  const PHX = /\.(jpe?g|png|tiff?|heic|bmp|webp)$/i;                                   // 0928 #13: 사진(나머지는 영상)
  const kindN = (files) => { const p = files.filter((x) => PHX.test(x.f.name)).length; return { v: files.length - p, p }; };
  const MAX_N = 24, MAX_B = 64 * 1048576;      // 한 번에 보내는 양
  const mb = (b) => (b / 1048576 >= 1000 ? (b / 1073741824).toFixed(1) + "GB" : (b / 1048576).toFixed(1) + "MB");
  const onWork = () => document.getElementById("wk2") != null;

  function dropH() {
    return `<div class="drop" id="wk-drop" role="button" tabindex="0">
      <b>새로 영상을 수거해오셨나요?</b>
      <div class="s">폴더 · 영상 · 사진을 끌어다 놓아주세요.<br>여러 폴더를 한 번에 올릴 수 있습니다.</div></div>`;
  }
  function bindDrop() {
    const slot = document.getElementById("wk-drop-slot");
    if (!slot) return;
    slot.innerHTML = dropH();
    slot.querySelector("#wk-drop").onclick = (e) => {
      W.menu(e.currentTarget, [{ value: "dir", label: "폴더 고르기", sub: "카메라 폴더 여러 개도" },
                               { value: "files", label: "파일 고르기", sub: "영상 · 사진 여러 개" }], (k) => pick(k === "dir"));
    };
  }
  async function pick(dir) {
    if (dir && window.ENV && ENV.mode === "agent") {        // 0927b(사용자 17:54 #12): 윈도우 폴더 선택창 — 원본 자리를 알아야 원본을 정리한다
      let r = null;
      /* 0928(사용자 04:51): Ctrl · Shift 로 폴더 여러 개 → 한 업로드(윈도우 창은 같은 폴더 안에 나란히 있는 폴더만 함께 고름) */
      try { r = await api("/api/dialog/origin?multi=1&title=" + encodeURIComponent("올릴 폴더 선택 (Ctrl · Shift 로 여러 개)")); } catch (e) { r = null; }
      if (r && r.supported) {                                                   // 창을 닫으면(취소) 아무것도 안 함
        const ps = (r.paths && r.paths.length) ? r.paths : (r.path ? [r.path] : []);
        if (ps.length) uploadPath(ps);
        return;
      }
    }
    const inp = document.createElement("input");
    inp.type = "file"; inp.multiple = true; inp.style.display = "none"; inp.id = "wk-pick";
    if (dir) inp.setAttribute("webkitdirectory", "");
    else inp.accept = "video/*,image/*,.avi,.mts,.m4v,.wmv,.heic";
    inp.onchange = () => { receive([...inp.files].map((f) => ({ f, path: f.webkitRelativePath || f.name }))); inp.remove(); };
    document.body.appendChild(inp);
    inp.click();
  }
  W.pick = pick;
  /* 0927b #12: 경로로 올리기(이 PC 폴더) — 파일은 그 자리에서 읽고, 원본 정리는 그 폴더의 원본을 옮긴다 */
  async function uploadPath(path) {
    const ps = Array.isArray(path) ? path : [path];                           // 0928(04:51): 폴더 여러 개 = 한 업로드
    const t = ui.toast({ tone: "info", title: ps.length > 1 ? `폴더 ${ps.length}개를 읽는 중…` : "폴더를 읽는 중…", sub: ps.join(" · "), ms: 120000 });
    try {
      const u = await api("/api/uploads", { method: "POST", body: JSON.stringify(ps.length > 1 ? { paths: ps } : { path: ps[0] }) });
      if (t.el) t.el.remove();
      W.focus = u.id;
      if (W.openCheck && !W.ov) W.openCheck(u.id, u);
      if (onWork()) W.refresh(true);
    } catch (e) { if (t.el) t.el.remove(); ui.error("폴더를 올리지 못했습니다", e.message); }
  }
  W.uploadPath = uploadPath;

  /* 끌어다 놓기 — 폴더는 브라우저 항목(webkitGetAsEntry)으로 끝까지 읽는다. 놓는 순간에만 읽을 수 있어 먼저 받아 둔다 */
  document.addEventListener("dragover", (e) => {
    if (!onWork() || document.querySelector(".wk-ovwrap")) return;
    e.preventDefault();
    const z = document.getElementById("wk-drop"); if (z) z.classList.add("over");
  });
  document.addEventListener("dragleave", (e) => {
    const z = document.getElementById("wk-drop");
    if (z && (e.target === z || !e.relatedTarget)) z.classList.remove("over");
  });
  document.addEventListener("drop", (e) => {
    if (!onWork() || document.querySelector(".wk-ovwrap")) return;
    e.preventDefault();
    const z = document.getElementById("wk-drop"); if (z) z.classList.remove("over");
    const dt = e.dataTransfer, jobs = [];
    if (dt.items && dt.items.length) {
      for (const it of dt.items) {
        if (it.kind !== "file") continue;
        let entry = null; try { entry = it.webkitGetAsEntry ? it.webkitGetAsEntry() : null; } catch (er) {}
        jobs.push({ entry, file: it.getAsFile() });
      }
    } else [...dt.files].forEach((f) => jobs.push({ file: f }));
    readDropped(jobs);
  });
  function walk(entry, out) {
    return new Promise((res) => {
      if (entry.isFile) { entry.file((f) => { out.push({ f, path: entry.fullPath.replace(/^\/+/, "") }); res(); }, () => res()); return; }
      const rd = entry.createReader(), all = [];
      const more = () => rd.readEntries((es) => {
        if (!es.length) { Promise.all(all.map((x) => walk(x, out))).then(res); return; }
        all.push(...es); more();
      }, () => res());
      more();
    });
  }
  async function readDropped(jobs) {
    const out = [];
    for (const j of jobs) {
      if (j.entry) await walk(j.entry, out);
      else if (j.file) out.push({ f: j.file, path: j.file.name });
    }
    receive(out);
  }

  /* 0928(사용자 #12): 숨김 파일 · 숨김 폴더(「.」 · 「~$」로 시작 · 휴지통 · System Volume Information)는 받지 않는다.
     끌어다 놓은 파일은 브라우저가 윈도우 숨김 속성을 알려 주지 않으므로 [폴더 고르기]가 더 정확하다(속성까지 봄) */
  const HID = new Set(["$recycle.bin", "recycler", "recycled", "system volume information", ".trashes", ".spotlight-v100", ".fseventsd", ".temporaryitems"]);
  const hiddenPath = (p) => String(p || "").split("/").some((n) => n.startsWith(".") || n.startsWith("~$") || HID.has(n.toLowerCase()));
  /* 받기 — 조금씩 나눠 보내며 진행 막대. 0927b: 받는 중에 또 놓으면 「받기 대기」로 줄 세웠다가 앞 받기가 끝나면 이어서 */
  W.recvQ = W.recvQ || [];
  W.dropFiles = W.dropFiles || {};             // 0928(12:04): 업로드 id → Map(상대경로 → File) — 날짜 확인 뒤에 파일 내용을 보낼 때
  const qLabel = (files) => { const tops = [...new Set(files.map((x) => x.path.split("/")[0]))]; return tops.length === 1 && files[0].path.includes("/") ? tops[0] : W.vpText(kindN(files).v, kindN(files).p); };
  function nextRecv() {
    const q = W.recvQ.shift();
    if (q) setTimeout(() => (q.fill ? fill({ id: q.fill, name: q.label }) : receive(q.files)), 0);
    else if (W.paintPanel) W.paintPanel();
  }
  W.dropQCancel = async (i) => {
    const q = W.recvQ[i]; if (!q) return;
    if (!await ui.confirm({ tone: "warn", title: "업로드를 취소할까요?", ok: "업로드 취소", cancel: "계속 기다리기",
      html: `<p><b>${ui.esc(q.label)}</b> · ${q.k ? W.vpText(q.k.v, q.k.p) : `파일 ${nf(q.n)}개`}는 받지 않습니다.</p>` })) return;
    W.recvQ.splice(W.recvQ.indexOf(q), 1);
    ui.toast({ tone: "info", title: "받기 대기에서 뺐습니다", sub: q.label });
    if (W.paintPanel) W.paintPanel();
  };

  /* 0928(사용자 12:04 「업로드하기 전에 먼저 날짜 확인부터」): 끌어다 놓으면 파일마다 촬영 시각 · 빠른 지문에 필요한 몇 구간만 먼저 보낸다 —
     앞 64KB(사진 128KB · 그 밖 1MB) · 뒤 64KB · MP4 맨 위 상자 머리와 moov · AVI 맨 위 덩어리 머리와 hdrl(서버 mediameta 가 읽는 곳).
     그 부분으로 03-1 날짜 확인 창을 열고(폴더마다 첫 · 마지막 영상은 곧바로 통째로 — 첫 프레임을 봄), 나머지 파일 내용은 1 / 2 [다음] 뒤에 받는다 */
  const MP4X = /\.(mp4|mov|m4v|3gp|3g2)$/i, AVIX = /\.avi$/i, JPGX = /\.jpe?g$/i;
  const FPB = 65536, BOXMAX = 4 * 1048576;
  const tag = (v, o) => String.fromCharCode(v.getUint8(o), v.getUint8(o + 1), v.getUint8(o + 2), v.getUint8(o + 3));
  const rd = async (f, a, n) => new DataView(await f.slice(a, a + n).arrayBuffer());
  async function probeRanges(f) {
    const size = f.size, rs = [];
    const add = (a, n) => { n = Math.min(n, size - a); if (a >= 0 && n > 0) rs.push([a, n]); };
    add(0, MP4X.test(f.name) || AVIX.test(f.name) ? FPB : JPGX.test(f.name) ? 2 * FPB : 1048576);
    add(Math.max(0, size - FPB), FPB);
    try {
      if (MP4X.test(f.name)) {                                 // mediameta.read_mp4 — 맨 위 상자를 차례로(moov 안 mvhd)
        let pos = 0;
        for (let k = 0; k < 256 && pos + 8 <= size; k++) {
          const v = await rd(f, pos, 16); if (v.byteLength < 8) break;
          let bs = v.getUint32(0), hl = 8;
          if (bs === 1) { if (v.byteLength < 16) break; bs = v.getUint32(8) * 4294967296 + v.getUint32(12); hl = 16; }
          else if (bs === 0) bs = size - pos;
          if (bs < hl) break;
          add(pos, tag(v, 4) === "moov" ? Math.min(bs, BOXMAX) : 16);
          pos += bs;
        }
      } else if (AVIX.test(f.name)) {                          // mediameta.read_avi — 맨 위 덩어리를 차례로(movi 는 머리만)
        let pos = 12;
        for (let k = 0; k < 256 && pos + 8 <= size; k++) {
          const v = await rd(f, pos, 12); if (v.byteLength < 8) break;
          const cs = v.getUint32(4, true);
          const list = tag(v, 0) === "LIST" && v.byteLength >= 12 && tag(v, 8) !== "movi";
          add(pos, list ? Math.min(8 + cs, BOXMAX) : 12);
          pos += 8 + cs + (cs & 1);
        }
      }
    } catch (e) { /* 못 읽으면 앞 · 뒤만 — 서버는 수정 시각으로 */ }
    rs.sort((a, b) => a[0] - b[0]);
    const out = [];
    for (const [a, n] of rs) {
      const l = out[out.length - 1];
      if (l && a <= l[0] + l[1]) l[1] = Math.max(l[1], a + n - l[0]); else out.push([a, n]);
    }
    return out;
  }
  function setPhase(R, phase, items) {
    const k = kindN(items);
    Object.assign(R, { phase, n: items.length, nv: k.v, np: k.p, sentN: 0, sentV: 0, sentP: 0, sentB: 0, finishing: false,
                       bytes: phase === "probe" ? 0 : items.reduce((a, x) => a + x.f.size, 0), t0: Date.now(), retry: null });
  }
  /* 조금씩 나눠 보냄 → "ok" · "finish"(받은 것까지만) · "cancel" */
  async function sendAll(R, items) {
    const probe = R.phase === "probe";
    const maxN = probe ? 200 : MAX_N;
    let batch = [], size = 0;
    for (let i = 0; i <= items.length; i++) {
      const x = items[i];
      if (x && probe && !x.rs) { x.rs = await probeRanges(x.f); x.nb = x.rs.reduce((a, r) => a + r[1], 0); R.bytes += x.nb; }
      const nb = x ? (probe ? x.nb : x.f.size) : 0;
      if (batch.length && (!x || batch.length >= maxN || size + nb > MAX_B)) {
        const go = await sendRetry(R, batch);
        if (go !== "ok") return go;
        batch = []; size = 0;
      }
      if (x) { batch.push(x); size += nb; }
      if (R.cancel) return "cancel";
    }
    return "ok";
  }
  async function dropR(R) {                    // 업로드 취소 — 업로드를 만들었으면 업로드째(앱이 받아 둔 파일도) 지운다
    if (R.uid) { await api(`/api/uploads/${R.uid}`, { method: "DELETE" }).catch(() => {}); delete W.dropFiles[R.uid]; }
    else if (R.token) await api(`/api/uploads/drop/${R.token}`, { method: "DELETE" }).catch(() => {});
  }
  async function receive(list) {
    const files = list.filter((x) => EXT.test(x.f.name) && !hiddenPath(x.path || x.f.name));
    if (!files.length) {
      ui.toast({ tone: "warn", title: "영상 · 사진 파일이 없습니다", sub: "MP4 · MOV · AVI · JPG · PNG 파일을 올려 주세요" });
      return;
    }
    if (W.recv) {
      W.recvQ.push({ files, n: files.length, k: kindN(files), label: qLabel(files) });
      ui.toast({ tone: "info", title: "받기 대기에 올렸습니다", sub: `앞서 놓은 파일을 다 받은 뒤 이어서 받습니다 · 대기 ${W.recvQ.length}번째` });
      if (W.paintPanel) W.paintPanel();
      return;
    }
    const R = W.recv = { token: null, xhr: null, cancel: false, uid: null, total: files.reduce((a, x) => a + x.f.size, 0), allK: kindN(files) };
    setPhase(R, "probe", files);
    W.paintPanel && W.paintPanel();
    try {
      try {
        R.token = (await api("/api/uploads/drop", { method: "POST", body: JSON.stringify({ bytes: R.total, n: R.n, probe: true }) })).token;
      } catch (e) {
        if (e.status === 409 && e.detail && e.detail.code === "space") {          // 0928(03:03): 받기 전에 공간 확인
          W.recv = null; if (onWork()) W.paintPanel();
          /* 0928(사용자 04:31): 사본을 받아 둘 공간이 모자라면 한 번 알리고 곧바로 폴더 선택 창 — 폴더로 올리면 사본 없이 원래 폴더에서 읽는다 */
          const agent = window.ENV && ENV.mode === "agent";
          await ui.dialog({ tone: "warn", title: "이 PC 저장 공간이 모자랍니다", w: 540, modal: true, cancelValue: true,
            html: `<p>${ui.esc(e.message)}</p>` + (agent ? `<p class="sub">[확인]을 누르면 폴더 선택 창이 열립니다. 올릴 폴더를 고르면 사본을 만들지 않고 원래 폴더에서 바로 읽습니다.</p>` : ""),
            buttons: [{ label: "확인", primary: true, value: true }] });
          if (agent) await pick(true);
          nextRecv(); return;
        }
        throw e;
      }
      if ((await sendAll(R, files)) === "cancel") return;
      R.finishing = true; W.paintPanel && W.paintPanel();
      const u = await api(`/api/uploads/drop/${R.token}/finish`, { method: "POST" });
      R.uid = u.id;
      const map = W.dropFiles[u.id] = new Map(files.map((x) => [x.path, x.f]));
      const need = (u.drop_need || []).map((p) => ({ path: p, f: map.get(p) })).filter((x) => x.f);
      if (need.length) {                                                // 폴더마다 첫 · 마지막 영상 — 03-1 에서 첫 프레임을 본다
        setPhase(R, "ends", need); W.paintPanel && W.paintPanel();
        if ((await sendAll(R, need)) === "cancel") return;
      }
      W.recv = null;
      W.focus = u.id;
      if (W.openCheck && !W.ov) W.openCheck(u.id, u);                 // 다른 확인 창이 떠 있으면 「확인 대기」로 남긴다
      if (onWork()) W.refresh(true);
      nextRecv();
    } catch (e) {
      if (R.cancel) return;
      W.recv = null;
      if (R.token && !R.uid) api(`/api/uploads/drop/${R.token}`, { method: "DELETE" }).catch(() => {});
      await ui.dialog({ tone: "warn", title: "파일을 받지 못했습니다", w: 480, modal: true,
        html: `<p>${ui.esc(e.message || "")}</p>` + (R.uid ? '<p class="sub">날짜 확인은 확인 대기에서 이어서 할 수 있습니다.</p>' : ""),
        buttons: [{ label: "확인", primary: true, value: true }] });
      if (onWork()) W.refresh(true);
      nextRecv();
    }
  }

  /* 0928(12:04): 날짜 확인(1 / 2) 뒤 — 끌어다 놓은 파일 내용을 받고(아직 안 받은 것만) 확인한 뒤 2 / 2 로.
     화면을 새로 열어 브라우저가 파일을 잊었으면 같은 폴더(파일)를 다시 고르게 한다(경로 · 이름 · 크기로 맞춤) */
  async function fill(u) {
    if (W.recv) {
      if (!W.recvQ.some((q) => q.fill === u.id)) W.recvQ.push({ fill: u.id, n: u.drop_pending || 0, k: null, label: u.name || "" });
      ui.toast({ tone: "info", title: "받기 대기에 올렸습니다", sub: "앞서 받는 파일을 다 받은 뒤 이어서 받고 2 / 2 를 엽니다" });
      if (W.paintPanel) W.paintPanel();
      return;
    }
    let p;
    try { p = await api(`/api/uploads/${u.id}/drop-pending`); } catch (e) { ui.error("파일을 받지 못했습니다", e.message); return; }
    const map = W.dropFiles[u.id] || new Map();
    const items = (p.files || []).map((x) => ({ path: x.path, size: x.size, f: map.get(x.path) }));
    if (items.some((x) => !x.f || x.f.size !== x.size) && !(await repick(u, items, p.token))) return;
    const R = W.recv = { token: p.token, xhr: null, cancel: false, uid: u.id, allK: kindN(items) };
    setPhase(R, "fill", items);
    W.paintPanel && W.paintPanel();
    try {
      let go = "ok";
      if (items.length) go = await sendAll(R, items);
      if (go === "cancel") return;
      R.finishing = true; W.paintPanel && W.paintPanel();
      const v = await api(`/api/uploads/drop/${p.token}/filled`, { method: "POST", body: JSON.stringify({ give_up: go === "finish" }) });
      W.recv = null; delete W.dropFiles[u.id];
      W.focus = u.id;
      if (W.openCheck && !W.ov) W.openCheck(u.id, v);
      else ui.toast({ tone: "info", title: "파일을 다 받았습니다", sub: "확인 대기의 [확인하러 가기]로 2 / 2 를 이어서 합니다", ms: 6000 });
      if (onWork()) W.refresh(true);
      nextRecv();
    } catch (e) {
      if (R.cancel) return;
      W.recv = null;
      await ui.dialog({ tone: "warn", title: "파일을 받지 못했습니다", w: 480, modal: true,
        html: `<p>${ui.esc(e.message || "")}</p><p class="sub">받은 파일은 그대로 있습니다. 확인 대기의 [확인하러 가기]로 이어서 받습니다.</p>`,
        buttons: [{ label: "확인", primary: true, value: true }] });
      if (onWork()) W.refresh(true);
      nextRecv();
    }
  }
  W.dropFill = fill;
  function chooseFiles(dir) {
    return new Promise((res) => {
      const inp = document.createElement("input");
      inp.type = "file"; inp.multiple = true; inp.style.display = "none"; inp.id = "wk-repick";
      if (dir) inp.setAttribute("webkitdirectory", "");
      inp.onchange = () => { res([...inp.files].map((f) => ({ f, path: f.webkitRelativePath || f.name }))); inp.remove(); };
      inp.addEventListener("cancel", () => { res(null); inp.remove(); });
      document.body.appendChild(inp);
      inp.click();
    });
  }
  /* 다시 고른 파일이 처음 그 파일인지 — 날짜를 읽을 때 보낸 구간과 대조(이름 · 크기만 같은 다른 회차 파일을 올리지 않게) */
  async function verify(token, cand) {
    const good = new Set();
    for (let i = 0; i < cand.length; i += 200) {
      const part = cand.slice(i, i + 200), fd = new FormData(), meta = [];
      for (const c of part) {
        const rs = await probeRanges(c.f);
        fd.append("files", new Blob(rs.map(([a, n]) => c.f.slice(a, a + n))), c.f.name);
        meta.push({ rel_path: c.x.path, size: c.f.size, ranges: rs });
      }
      fd.append("meta", JSON.stringify(meta));
      const r = await fetch(`/api/uploads/drop/${token}/verify`, { method: "POST", body: fd, credentials: "same-origin" });
      if (!r.ok) throw new Error("파일을 대조하지 못했습니다");
      ((await r.json()).ok || []).forEach((p) => good.add(p));
    }
    return good;
  }
  async function repick(u, items, token) {
    for (;;) {
      const miss = items.filter((x) => !x.f || x.f.size !== x.size);
      if (!miss.length) return true;
      const v = await ui.dialog({ tone: "warn", title: "끌어다 놓은 파일을 다시 골라 주세요", w: 540, cancelValue: "later",
        html: `<p>날짜 확인 뒤에 받을 파일 ${nf(miss.length)}개를 이 화면이 더는 갖고 있지 않습니다(화면을 새로 열었거나 프로그램을 다시 켬).</p>
          <p class="sub">처음에 끌어다 놓은 폴더(또는 파일)를 다시 고르면 이어서 받습니다.</p>`,
        buttons: [{ label: "이 업로드 지우기", value: "del" }, { label: "나중에", value: "later" },
                  { label: "파일 고르기", value: "files" }, { label: "폴더 고르기", primary: true, value: "dir" }] });
      if (v === "del") { if (W.discardUpload) await W.discardUpload(u.id); return false; }
      if (v !== "files" && v !== "dir") return false;
      const got = await chooseFiles(v === "dir");
      if (!got || !got.length) continue;
      const byPath = new Map(got.map((y) => [y.path, y.f]));
      const byName = new Map();
      got.forEach((y) => { const k = y.f.name + "|" + y.f.size; byName.set(k, byName.has(k) ? null : y.f); });
      const cand = [];
      for (const x of miss) {
        let f = byPath.get(x.path);
        if (!f || f.size !== x.size) f = byName.get(x.path.split("/").pop() + "|" + x.size) || null;
        if (f) cand.push({ x, f });
      }
      let good;
      try { good = await verify(token, cand); } catch (e) { ui.error(e.message); continue; }
      let found = 0;
      cand.forEach((c) => { if (good.has(c.x.path)) { c.x.f = c.f; found++; } });
      if (!found) ui.toast({ tone: "warn", title: "고른 곳에서 파일을 찾지 못했습니다", sub: "처음에 끌어다 놓은 폴더를 고르세요", ms: 6000 });
    }
  }
  /* 0928(사용자 03:03 「18GB 쯤 올리다 경고 없이 끊김」): 전에는 한 번 실패하면 받은 파일을 모두 지우고 7초 알림만 띄웠다.
     이제 연결 문제는 스스로 몇 번 다시 보내고(2 · 5 · 10 · 20초), 그래도 안 되거나 공간이 모자라면 닫히지 않는 창으로 묻는다 —
     [다시 시도](받은 파일 그대로 · 멈춘 곳부터) · [받은 것까지만 올리기] · [업로드 취소](받은 파일 지움) */
  const RETRY_WAITS = [2, 5, 10, 20];
  async function sendRetry(R, batch) {
    let tries = 0;
    const b0 = R.sentB;
    for (;;) {
      try { R.sentB = b0; await send(R, batch); R.retry = null; return "ok"; }
      catch (e) {
        R.sentB = b0;
        if (R.cancel) return "cancel";
        const space = e.status === 409 && e.detail && e.detail.code === "space";
        const login = e.status === 401;
        if (!space && !login && tries < RETRY_WAITS.length && (!e.status || e.status >= 500)) {
          const w = RETRY_WAITS[tries++];
          R.retry = `연결이 끊겨 다시 보내는 중(${tries}번째 · ${w}초 뒤)`; W.paintPanel && W.paintPanel();
          await new Promise((r) => setTimeout(r, w * 1000));
          if (R.cancel) return "cancel";
          continue;
        }
        R.retry = "멈춤"; W.paintPanel && W.paintPanel();
        const got = R.sentN;
        const probe = R.phase === "probe";
        const v = await ui.dialog({ tone: "warn", title: space ? "이 PC 저장 공간이 모자라 받기가 멈췄습니다" : "파일 받기가 멈췄습니다",
          w: 540, modal: true, cancelValue: "retry",
          html: `<p>${ui.esc(login ? "로그인이 끊겼습니다 — 다시 로그인한 뒤 [다시 시도]를 누르세요" : e.message || "연결이 끊겼습니다")}</p>
            <div class="dlg-kv"><span>${probe ? "날짜를 읽은 파일" : "받은 파일"}</span><b class="m">${nf(got)} / ${nf(R.n)}개${probe ? "" : ` · ${mb(R.sentB)} / ${mb(R.bytes)}`}</b></div>
            <p class="sub">받은 파일은 그대로 있습니다. ${space ? "공간을 비운 뒤 " : ""}[다시 시도]하면 멈춘 곳부터 이어서 받습니다.</p>`,
          buttons: [{ label: "업로드 취소", value: "cancel" }, ...(got || R.phase === "ends" ? [{ label: "받은 것까지만 올리기", value: "finish" }] : []),
                    ...(space && window.ENV && ENV.mode === "agent" ? [{ label: "취소하고 폴더 고르기로 올리기", value: "pick" }] : []),
                    { label: "다시 시도", primary: true, value: "retry" }] });
        if (v === "retry") { tries = 0; R.retry = null; continue; }
        if (v === "finish") { R.retry = null; return "finish"; }
        const thenPick = v === "pick";
        R.cancel = true; W.recv = null;
        await dropR(R);
        ui.toast({ tone: "info", title: "업로드를 취소했습니다", sub: "받은 파일은 지웠습니다" });
        if (onWork()) W.refresh(true); else W.paintPanel && W.paintPanel();
        if (thenPick) pick(true); else nextRecv();
        return "cancel";
      }
    }
  }
  function send(R, batch) {
    const probe = R.phase === "probe";
    const nbOf = (x) => (probe ? x.nb : x.f.size);
    return new Promise((resolve, reject) => {
      const fd = new FormData();
      batch.forEach((x) => fd.append("files", probe ? new Blob(x.rs.map(([a, n]) => x.f.slice(a, a + n))) : x.f, x.f.name));
      fd.append("meta", JSON.stringify(batch.map((x) => (probe ? { rel_path: x.path, last_modified: x.f.lastModified, size: x.f.size, ranges: x.rs }
                                                               : { rel_path: x.path, last_modified: x.f.lastModified }))));
      const xhr = R.xhr = new XMLHttpRequest();
      const base = R.sentB, tot = batch.reduce((a, x) => a + nbOf(x), 0);
      xhr.open("POST", `/api/uploads/drop/${R.token}/${probe ? "probe" : "files"}`);
      xhr.upload.onprogress = (e) => { R.sentB = base + e.loaded * (tot / Math.max(e.total, 1)); tick(); };
      xhr.onload = () => {
        if (xhr.status === 401) { showLogin(); const er = new Error("로그인 필요"); er.status = 401; reject(er); return; }
        if (xhr.status >= 300) {
          let d = null; try { d = JSON.parse(xhr.responseText).detail; } catch (e) {}
          const m = d && typeof d === "object" && !Array.isArray(d) ? d.message : (typeof d === "string" ? d : xhr.statusText || "받기 실패");
          const er = new Error(m || "받기 실패"); er.status = xhr.status; er.detail = d; reject(er); return;
        }
        R.sentN += batch.length; R.sentB = base + tot;
        const bp = batch.filter((x) => PHX.test(x.f.name)).length; R.sentP += bp; R.sentV += batch.length - bp; tick();
        resolve();
      };
      xhr.onerror = () => reject(new Error("연결이 끊겼습니다"));
      xhr.onabort = () => reject(new Error("취소"));
      xhr.send(fd);
    });
  }
  let last = 0;
  function tick() { const t = Date.now(); if (t - last > 250) { last = t; W.paintPanel && W.paintPanel(); } }
  async function cancel() {
    const R = W.recv; if (!R) return;
    if (R.phase === "fill") {                  // 날짜 확인을 마친 업로드 — 멈추고 나중에 이어서 받거나, 업로드째 지운다
      const v = await ui.dialog({ tone: "warn", title: "파일 받기를 멈출까요?", w: 500, cancelValue: "go",
        html: `<p>받은 파일 ${nf(R.sentN)} / ${nf(R.n)}개</p><p class="sub">[나중에 받기]는 확인 대기로 남기고, [확인하러 가기]로 이어서 받습니다. 원래 폴더의 파일은 그대로입니다.</p>`,
        buttons: [{ label: "업로드 지우기", value: "del" }, { label: "나중에 받기", value: "later" }, { label: "계속 받기", primary: true, value: "go" }] });
      if ((v !== "del" && v !== "later") || W.recv !== R) return;
      R.cancel = true;
      try { R.xhr && R.xhr.abort(); } catch (e) {}
      W.recv = null;
      if (v === "del") { await dropR(R); ui.toast({ tone: "info", title: "업로드를 지웠습니다", sub: "받은 파일은 지웠습니다" }); }
      else ui.toast({ tone: "info", title: "확인 대기로 남겼습니다", sub: "[확인하러 가기]로 이어서 받습니다", ms: 6000 });
      if (onWork()) W.refresh(true); else W.paintPanel && W.paintPanel();
      nextRecv();
      return;
    }
    const ok = await ui.confirm({ tone: "warn", title: "업로드를 취소할까요?", ok: "업로드 취소", cancel: "계속 받기",       // 0927b: 한 번 더 묻는다
      html: `<p>받은 파일 ${nf(R.sentN)} / ${nf(R.n)}개는 지우고 올리지 않습니다.</p><p class="sub">원래 폴더의 파일은 그대로입니다.</p>` });
    if (!ok || W.recv !== R) return;
    R.cancel = true;
    try { R.xhr && R.xhr.abort(); } catch (e) {}
    W.recv = null;
    await dropR(R);
    ui.toast({ tone: "info", title: "업로드를 취소했습니다", sub: "받은 파일은 지웠습니다" });
    if (onWork()) W.refresh(true); else W.paintPanel && W.paintPanel();
    nextRecv();
  }

  /* 업로드 진행 칸 — 받는 중(날짜 읽는 중 → 첫 · 마지막 영상 → 1 / 2 뒤 파일 내용) */
  W.recvBusy = () => !!W.recv || !!(W.recvQ && W.recvQ.length);
  W.recvH = () => {
    const R = W.recv; if (!R) return "";
    const probe = R.phase === "probe";
    const pct = probe ? (R.n ? R.sentN / R.n * 100 : 0) : (R.bytes ? R.sentB / R.bytes * 100 : 0);
    const sec = (Date.now() - R.t0) / 1000, rate = R.sentB / Math.max(sec, 0.5);
    const left = rate > 0 && sec > 2 ? (R.bytes - R.sentB) / rate : null;
    const eta = probe || left == null ? "" : left < 60 ? " · 남은 시간 1분 미만" : ` · 남은 시간 약 ${Math.round(left / 60)}분`;
    const st = R.retry ? ` · <span style="color:var(--warn)">${ui.esc(R.retry)}</span>` : eta;
    const pair = W.vpPair([R.sentV, R.nv], [R.sentP, R.np]);
    const line = R.finishing ? (R.phase === "fill" ? "<b>마무리 중</b> 받은 파일을 확인합니다" : "<b>폴더 읽는 중</b> 촬영 날짜 · 카메라 이름을 확인합니다")
      : probe ? `<b>날짜 읽는 중</b> ${pair}${st}`
      : R.phase === "ends" ? `<b>첫 · 마지막 영상 받는 중</b> ${pair} · ${mb(R.sentB)} / ${mb(R.bytes)}${st}`
      : `<b>받는 중</b> ${pair} · ${mb(R.sentB)} / ${mb(R.bytes)}${st}`;
    const sub = R.phase === "fill" ? `날짜 확인 뒤 파일 받는 중` : `앱으로 가져오는 중`;
    const nv = W.vpText(R.allK.v, R.allK.p);
    return `<div class="upst" id="upstat" data-recv="1" data-phase="${R.phase}">
      <div class="up-h"><b>업로드 진행</b><span class="sub">끌어다 놓은 ${nv}<br>${sub}</span></div>
      <div class="up-d" style="flex:2.3"><div class="prog"><i class="s1" style="width:${pct.toFixed(1)}%"></i></div>
        <div class="up-f"><span>${line}</span><span class="up-btns">${R.finishing ? "" : `<button type="button" class="btn tiny" id="wk-recv-x">${R.phase === "fill" ? "받기 멈춤" : "업로드 취소"}</button>`}</span></div></div></div>`;
  };
  document.addEventListener("click", (e) => { if (e.target && e.target.id === "wk-recv-x") cancel(); });
  addEventListener("beforeunload", (e) => { if (W.recv || (W.recvQ && W.recvQ.length)) { e.preventDefault(); e.returnValue = ""; } });

  const prevAfter = W.afterRender;
  W.afterRender = () => { bindDrop(); if (prevAfter) prevAfter(); };
})();

/* ============================================================
   S5b 03-1 설치 기간 확인(1 / 2) — 올린 폴더마다 설치일 ~ 수거일을 달력으로(W-42 · W-47).
   이상 없는 폴더는 서버가 추정해 채워 두고, 이상이 있으면 비워 두고 오른쪽에 알린다. 한 폴더를 고르면
   「모든 폴더에 똑같이 적용할까요?」(N-15). 「첫 · 마지막 영상」 = 메타데이터상 가장 이른 · 늦은 영상 두 편의
   첫 프레임을 보고 찍힌 시각을 넣으면 그 두 날짜로 채우고, [다음] 때 메타데이터와 다르면 폴더 전체를 보정한다.
   모두 입력해야 [다음](W-44) → 04 업로드 전 확인(2 / 2). [×](W-45) = 올리지 않고 닫기(확인 대기로 남음).
   창 틀(W.ov) · 첫 · 마지막 영상 칸은 04 와 같이 쓴다.
   ============================================================ */
(function () {
  "use strict";
  const W = window.WORK;
  const esc = (s) => ui.esc(s);
  const nf = (n) => Number(n || 0).toLocaleString();
  const pad = (n) => String(n).padStart(2, "0");
  const ymd = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const md = (s) => (s || "").slice(5, 10);
  const ymdhm = (s) => (s || "").slice(0, 16).replace("T", " ");
  const WD = ["일", "월", "화", "수", "목", "금", "토"];
  W.steps = W.steps || {};

  /* ---------------------------------------------------------------- 창 틀 */
  W.org = W.org || {};                                           // 0927 #21: 업로드마다 원본 자동 정리 답(이 창 안에서만)
  async function openCheck(uid, u) {
    try { u = u && u.folders ? u : await api(`/api/uploads/${uid}`); } catch (e) { ui.error(e.message); return; }
    /* 0928(사용자 12:04 「업로드하기 전에 먼저 날짜 확인부터」): 날짜 확인(1 / 2)을 맨 먼저 — 같은 파일 경고 · 원본 자동 정리는
       1 / 2 [다음] 뒤(preAsk). 날짜를 이미 확인한 업로드(2 / 2 로 바로 열림)는 전처럼 여기서 먼저 묻는다 */
    const step = u.deploy_confirmed && W.steps.check ? "check" : "deploy";
    if (step === "check" && !(await preAsk(u))) return;
    if (step === "check" && needFill(u)) { W.dropFill(u); return; }   // 0928(12:04): 끌어다 놓은 파일 내용을 아직 받지 않음
    const dr = (W.drafts || {})[uid] || {};                           // 0928(사용자 01:20): 나중에 하기 — 넣던 값 · 경고 확인 그대로
    W.ov = { uid, u, step, cal: null, temp: dr.temp || {}, peek: {}, open: {}, chk: dr.chk || {} };
    render();
  }
  /* 이미 올린 파일 경고(한 번 · 0928 01:20) · 원본 자동 정리 물음 — false 면 업로드를 지웠음 */
  async function preAsk(u) {
    const uid = u.id;
    if (!u.started_at && !(W.dupSeen = W.dupSeen || {})[uid]) {
      W.dupSeen[uid] = true;
      if (!(await warnDups(u))) return false;
    }
    if (W.org[uid] === undefined && !u.started_at) W.org[uid] = await askOrganize(u);
    return true;
  }
  W.preAsk = preAsk;
  /* 0928(12:04): 날짜 확인을 먼저 한 끌어다 놓기 — 파일 내용을 다 받아야 2 / 2 로 */
  const needFill = (u) => !!(W.dropFill && (u.drop_pending || u.drop_filled === false));
  /* 0928(사용자 01:20 「똑같은 파일을 여러 번 업로드하면 감지하고 경고」): 이름 · 크기가 같은 파일을 이 PC · 서버에 이미 올렸으면
     폴더마다 알린다. [그래도 계속]이면 그대로(올릴 때 내용이 같은 파일은 건너뜀) · [이 업로드 지우기] */
  async function warnDups(u) {
    let d;
    try { d = await api(`/api/uploads/${u.id}/dups`); } catch (e) { return true; }
    if (!d || !d.total) return true;
    const when = (s) => (s ? `${s.slice(5, 10)} ${s.slice(11, 16)}` : "");
    const v = await ui.dialog({ tone: "warn", icon: "!", title: `이미 올린 파일이 있습니다 — ${nf(d.total)} / ${nf(d.files)}편`, w: 560, cancelValue: "go",
      html: `<table class="t"><tr><th>폴더</th><th class="num">겹친 파일</th><th>전에 올림</th></tr>${d.folders.map((f) => `<tr><td><b>${esc(f.name || "")}</b>
          <div class="sub m">${f.files.map(esc).join(", ")}${f.n > f.files.length ? " …" : ""}</div></td><td class="num">${nf(f.n)}편</td><td class="m">${esc(when(f.at))}${f.who ? `<div class="sub">${esc(f.who)}</div>` : ""}</td></tr>`).join("")}</table>
        <p class="sub">파일 지문(해시)이 같은 파일입니다. 그대로 올려도 내용이 같은 파일은 판독하지 않고 건너뜁니다.</p>`,
      buttons: [{ label: "이 업로드 지우기", value: "del" }, { label: "그래도 계속", primary: true, value: "go" }] });
    if (v === "del") { await discardUpload(u.id); return false; }
    return true;
  }
  /* 원본 영상 자동 정리 — 폴더를 올릴 때 한 번 묻는다. 이름 형식은 계정 설정(19 설정 › 원본 영상 정리) */
  /* 0927b(사용자 17:54 #12): 원본 정리 = 이 PC 사용자 원본(올린 폴더 · 고른 원본 폴더) — 앱 저장소 사본 · 서버 보관소는 정리하지 않는다.
     끌어다 놓은 파일은 원본 자리를 모르므로(브라우저가 경로를 주지 않음) 원본 폴더를 한 번 고른다 */
  async function askOrganize(u) {
    let ex = null;
    try { ex = (await api("/api/organize/preview")).examples[0]; } catch (e) {}
    const exH = ex ? `<div class="orgex"><span class="m">${esc(ex.orig)}</span><i>→</i><span class="m"><b>${esc(ex.dir)}\\</b>${esc(ex.name)}</span></div>` : "";
    const agent = window.ENV && ENV.mode === "agent";
    const known = u.orig_known || !!u.orig_root;         // 경로(orig_root)는 이 PC 프로그램에서만 옴 — 서버 · 한 PC 모드는 있다 · 없다만
    if (!known && u.source === "drop" && agent) return askOrigin(u, exH);
    if (!known) return false;                             // 원본 자리를 모름 — 정리할 원본이 없다
    const v = await ui.dialog({ icon: "↻", title: "원본 영상을 자동으로 정리할까요?", w: 520, cancelValue: false,
      html: `<p>결과를 확정할 때마다 올린 폴더의 원본 영상 이름을 바꾸고 종별 폴더로 옮깁니다.</p>` + exH +
        ((u.orig_roots || []).length > 1 ? `<p class="sub m">${u.orig_roots.map(esc).join("<br>")}</p>`
          : u.orig_root ? `<p class="sub m">${esc(u.orig_root)}</p>` : "") + `<p class="sub">이름 형식은 설정 › 원본 영상 정리에서 바꿀 수 있습니다.</p>`,
      buttons: [{ label: "사용 안 함", value: false }, { label: "사용", primary: true, value: true }] });
    return !!v;
  }
  /* 0928(사용자 01:20): 폴더 여러 개를 한 번에 끌어다 놓았으면 폴더마다 원본 폴더를 골라도 되고(찾은 것은 쌓임),
     그 폴더들이 든 위 폴더를 한 번 골라도 된다. 못 찾은 폴더가 남으면 [다른 원본 폴더 고르기…] · [이대로 사용] */
  async function askOrigin(u, exH) {
    let found = 0, total = 0, missing = [];
    const roots = new Set();
    const pick = async () => {
      let r = null;
      try { r = await api("/api/dialog/origin?title=" + encodeURIComponent("원본 영상 폴더 선택")); } catch (e) { ui.error(e.message); return null; }
      if (!r || !r.supported) { ui.error("폴더 선택 창을 열 수 없습니다"); return null; }
      if (!r.path) return "again";                         // 창을 닫음 → 다시 묻기
      try { return await api(`/api/uploads/${u.id}/origin`, { method: "POST", body: JSON.stringify({ path: r.path }) }); }
      catch (e) { ui.error(e.message); return "again"; }
    };
    for (;;) {
      const v = found
        ? await ui.dialog({ icon: "↻", title: `원본 ${nf(found)} / ${nf(total)}편을 찾았습니다`, w: 520, cancelValue: "use",
            html: `<p>아직 원본을 찾지 못한 ${missing.length ? `폴더: <b>${missing.map(esc).join(", ")}</b>` : `영상 ${nf(total - found)}편`}</p>
              <p class="sub">그 폴더의 원본 폴더를 더 고르거나, 찾은 것만 정리할 수 있습니다.</p>`,
            buttons: [{ label: "이대로 사용", value: "use" }, { label: "다른 원본 폴더 고르기…", primary: true, value: true }] })
        : await ui.dialog({ icon: "↻", title: "원본 영상을 자동으로 정리할까요?", w: 520, cancelValue: false,
            html: `<p>결과를 확정할 때마다 이 PC의 원본 영상 이름을 바꾸고 종별 폴더로 옮깁니다.</p>` + exH +
              '<p>끌어다 놓은 파일은 원본이 어디 있는지 알 수 없어 <b>원본 폴더</b>를 골라야 합니다.</p>' +
              (/폴더 \d+개$/.test(u.name || "") ? '<p class="sub">폴더를 여러 개 놓았으면 폴더마다 고르거나, 그 폴더들이 든 위 폴더를 고르세요.</p>' : "") +
              '<p class="sub">이름 형식은 설정 › 원본 영상 정리에서 바꿀 수 있습니다.</p>',
            buttons: [{ label: "사용 안 함", value: false }, { label: "원본 폴더 고르기…", primary: true, value: true }] });
      if (v === "use") break;
      if (!v) return false;
      const m = await pick();
      if (m === null) return found > 0;
      if (m === "again") continue;
      total = m.total; missing = m.missing || [];
      if (m.added) {
        found = m.matched; if (m.root) roots.add(m.root);
        u.orig_root = u.orig_root || m.root; u.orig_known = true;
        if (found >= total) break;
        continue;
      }
      ui.toast({ tone: "warn", title: "그 폴더에서 원본을 찾지 못했습니다", sub: "끌어다 놓은 폴더(또는 그 위 폴더)를 고르세요", ms: 7000 });
    }
    ui.toast({ title: `원본 ${nf(found)}편을 찾았습니다`, sub: (roots.size > 1 ? `원본 폴더 ${nf(roots.size)}곳` : (u.orig_root || "")) + (found < total ? ` · 못 찾은 ${nf(total - found)}편은 정리하지 않음` : ""), ms: 7000 });
    return true;
  }
  W.askOrganize = askOrganize;
  W.openCheck = openCheck;
  function folders() { return (W.ov.u.folders || []).filter((f) => f.status === "pending_check" || f.status === "confirmed"); }
  W.ovFolders = folders;
  async function reload() {
    if (!W.ov) return;
    try { W.ov.u = await api(`/api/uploads/${W.ov.uid}`); } catch (e) { ui.error(e.message); }
    render();
  }
  W.ovReload = reload;
  function close() {
    const el = document.querySelector(".wk-ovwrap"); if (el) el.remove();
    if (W.ov) (W.drafts = W.drafts || {})[W.ov.uid] = { temp: W.ov.temp, chk: W.ov.chk };
    W.ov = null;
    if (W.refresh) W.refresh(true);
  }
  W.ovClose = close;

  /* 확인 대기 업로드 지우기 — 되돌릴 수 없으므로 확인 창(DELETE /api/uploads/{id}, 올리기 전만) */
  async function discardUpload(uid) {
    let u;
    try { u = await api(`/api/uploads/${uid}`); } catch (e) { ui.error(e.message); return; }
    const fs = (u.folders || []).filter((f) => f.status === "pending_check" || f.status === "confirmed");
    const nv = fs.reduce((a, f) => a + f.n_videos, 0), np = fs.reduce((a, f) => a + f.n_photos, 0);
    const ok = await ui.confirm({ tone: "warn", title: "확인 대기 업로드를 지울까요?", ok: "업로드 지우기",
      html: `<div class="dlg-kv"><span>폴더</span><b>${nf(fs.length)}개</b><span>영상 (사진)</span><b>${nf(nv)}${np ? ` (${nf(np)})` : ""}</b></div>` +
        `<p>올리지 않은 채 지웁니다. ${u.source === "drop" ? "앱이 받아 둔 파일도 지우고, 원래 폴더의 파일은 그대로 둡니다." : "원래 폴더의 파일은 그대로입니다."}</p>` +
        '<p class="sub">되돌릴 수 없습니다 — 다시 올리려면 폴더를 다시 끌어다 놓으세요.</p>' });
    if (!ok) return;
    try {
      await api(`/api/uploads/${uid}`, { method: "DELETE" });
      ui.toast({ tone: "info", icon: "✓", title: "확인 대기 업로드를 지웠습니다", sub: `${u.name || ""} · 폴더 ${nf(fs.length)}개` });
      if (W.ov && W.ov.uid === uid) { const el = document.querySelector(".wk-ovwrap"); if (el) el.remove(); W.ov = null; }
      if (W.focus === uid) W.focus = null;
      if (document.getElementById("wk2")) window.viewWork();
    } catch (e) { ui.error(e.message); if (W.refresh) W.refresh(true); }
  }
  W.discardUpload = discardUpload;
  function render() {
    const o = W.ov; if (!o) return;
    if (!folders().length) { close(); return; }
    let wrap = document.querySelector(".wk-ovwrap");
    const keep = wrap && wrap.querySelector(".mb") ? wrap.querySelector(".mb").scrollTop : 0;
    if (!wrap) { wrap = document.createElement("div"); wrap.className = "wk-ovwrap"; document.body.appendChild(wrap); }
    wrap.innerHTML = (W.steps[o.step] || deployH)(o);
    const mb = wrap.querySelector(".mb"); if (mb) mb.scrollTop = keep;
    wrap.querySelector(".mh .x").onclick = close;
    wrap.onclick = (e) => onClick(e);
    wrap.querySelectorAll("img[data-thumb]").forEach((im) => {
      im.onerror = () => { im.parentNode.classList.add("noimg"); im.remove(); };
    });
    wrap.querySelectorAll("input.dnat").forEach((inp) => ui.shotInput(inp, onDate));   // 0928 01:20
    (W.ovAfter || []).forEach((fn) => fn(wrap));                                        // 0928(05:08): 2 / 2 영상별 입력 칸
  }
  W.ovRender = render;
  const HANDLERS = {};
  W.ovOn = (name, fn) => { HANDLERS[name] = fn; };
  function onClick(e) {
    const t = e.target.closest("[data-a]");
    if (!t) { if (W.ov && W.ov.cal && !e.target.closest(".calpop")) { W.ov.cal = null; render(); } return; }
    const h = HANDLERS[t.dataset.a];
    if (h) h(t, e);
  }
  document.addEventListener("keydown", (e) => {
    if (!W.ov || ui.open() || e.key !== "Escape") return;
    if (W.ov.cal) { W.ov.cal = null; render(); } else close();
  });
  ui.onUndo(() => { if (W.ov) reload(); });

  /* ---------------------------------------------------------------- 일별 분포 */
  const dayMs = 86400000;
  const dOf = (s) => new Date(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10));
  function sparkH(daily, win) {
    const keys = Object.keys(daily || {}).sort();
    if (!keys.length) return '<span class="dsw"><span class="dspark"></span><span class="dax"><i>촬영 시각 없음</i></span></span>';
    const d0 = dOf(keys[0]), d1 = dOf(keys[keys.length - 1]);
    const nd = Math.round((d1 - d0) / dayMs) + 1, total = keys.reduce((a, k) => a + daily[k], 0);
    const out = (k) => win && (k < win[0] || k > win[1]);
    /* 몇 편만 멀리 떨어진 경우 — 앞 한 칸 + 나머지 */
    if (nd > 120) {
      const cut = ymd(new Date(+d0 + 30 * dayMs));
      const head = keys.filter((k) => k < cut), tail = keys.filter((k) => k >= cut);
      const hn = head.reduce((a, k) => a + daily[k], 0);
      if (tail.length && hn < total * 0.5) {
        const t0 = dOf(tail[0]), t1 = dOf(tail[tail.length - 1]), nb = 23, per = ((t1 - t0) / dayMs + 1) / nb;
        const v = [hn], bad = [head.some(out)];
        for (let i = 0; i < nb; i++) { v.push(0); bad.push(false); }
        tail.forEach((k) => { const i = 1 + Math.min(nb - 1, Math.floor((dOf(k) - t0) / dayMs / per)); v[i] += daily[k]; if (out(k)) bad[i] = true; });
        return bars(v, bad, [md(keys[0]), md(tail[0]), md(tail[tail.length - 1])]);
      }
    }
    const bins = Math.min(24, nd), per = nd / bins, v = [], bad = [];
    for (let i = 0; i < bins; i++) { v.push(0); bad.push(false); }
    keys.forEach((k) => { const i = Math.min(bins - 1, Math.floor((dOf(k) - d0) / dayMs / per)); v[i] += daily[k]; if (out(k)) bad[i] = true; });
    const mid = ymd(new Date(+d0 + (d1 - d0) / 2));
    return bars(v, bad, [nd > 365 ? keys[0] : md(keys[0]), nd > 2 ? md(mid) : "", md(keys[keys.length - 1])]);
  }
  function bars(v, bad, ax) {
    const mx = Math.max(1, ...v);
    return `<span class="dsw"><span class="dspark">${v.map((n, i) => `<i style="height:${(n ? Math.max(8, n / mx * 100) : 0).toFixed(0)}%${bad[i] ? ";background:var(--danger)" : ""}"></i>`).join("")}</span>
      <span class="dax">${ax.map((t) => `<i>${esc(t)}</i>`).join("")}</span></span>`;
  }
  W.sparkH = sparkH;

  /* ---------------------------------------------------------------- 첫 · 마지막 영상 */
  function twoFramesH(o, f, ctx) {
    const e = f.ends || {};
    const items = [["첫 영상", e.first], ["마지막 영상", e.last]].filter((x) => x[1]);
    const box = items.map(([lab, x], j) => {
      const nometa = x.shot_src === "mtime" || !x.shot_at_original;
      const val = (o.temp["read" + f.id] || {})[j] || (x.shot_at || "").slice(0, 16);
      return `<div class="fx2"><div class="fx2-img" data-a="zoom" data-file="${x.id}" data-name="${esc(x.filename)}" title="눌러서 크게 보기">
          <img data-thumb src="/api/uploads/${o.uid}/files/${x.id}/thumb" alt="">
          <div class="fxmsg">첫 프레임을 만들 수 없습니다<span>이 형식은 미리보기를 못 합니다</span></div>
          <span class="fx-cap">${lab}</span></div>
        <div class="fx2-f"><b class="m">${esc(x.filename)}</b><span>메타데이터 ${nometa ? `없음 (파일 수정 시각 ${ymdhm(x.shot_at_original)})` : ymdhm(x.shot_at_original)}</span></div>
        <div class="fx2-in"><label>영상에 찍힌 시각</label><input class="inp dfield" type="datetime-local" data-read="${f.id}_${j}" value="${esc(val)}"></div></div>`;
    }).join("");
    const two = items.length > 1;
    const btn = ctx === "deploy" ? (two ? "이 두 날짜로 설치 기간 채우기" : "이 날짜로 설치일 채우기") : (two ? "두 시각으로 날짜 보정" : "이 시각으로 날짜 보정");
    const note = ctx === "deploy"
      ? "메타데이터상 가장 이른 영상과 가장 늦은 영상을 설치일과 수거일로 합니다. 오류로 날짜가 잘못되었다면 고쳐 넣으세요. <b>잘못 설정하면 결과 축적이 잘못 됩니다.</b>"
      : "두 영상 사이의 나머지 영상은 촬영 간격 비율대로(촬영 시각이 없으면 파일 순서대로) 두 시각 사이에 맞춥니다.";
    return `<div class="fx2wrap"><div class="fx2row">${box}</div>
      <div class="fx2-b"><span class="sub">${note}</span><button type="button" class="btn tiny primary" data-a="${ctx === "deploy" ? "fill" : "twopoint"}" data-f="${f.id}">${btn}</button></div></div>`;
  }
  W.twoFramesH = twoFramesH;
  function readTimes(f) {
    const box = document.querySelector(".wk-ovwrap");
    const a = box.querySelector(`[data-read="${f.id}_0"]`), b = box.querySelector(`[data-read="${f.id}_1"]`);
    const A = a && a.value, B = b ? b.value : A;
    if (!A || !B) { ui.toast({ tone: "warn", title: "날짜 · 시각을 넣어 주세요" }); return null; }
    if (B < A) { ui.toast({ tone: "warn", title: "마지막 영상 시각이 첫 영상보다 앞섭니다" }); return null; }
    W.ov.temp["read" + f.id] = [A, B];
    return [A, B];
  }
  W.readTimes = readTimes;
  W.ovOn("zoom", (t) => {
    ui.dialog({ icon: "▣", title: `${t.closest(".fx2") && t.querySelector(".fx-cap") ? t.querySelector(".fx-cap").textContent : ""} · ${t.dataset.name}`, w: 940,
      html: `<div class="fxzoom"><img src="/api/uploads/${W.ov.uid}/files/${t.dataset.file}/thumb" style="width:100%;display:block" alt=""></div>`,
      buttons: [{ label: "닫기", primary: true, value: true }] });
  });

  /* ---------------------------------------------------------------- 03-1 화면 */
  const fOf = (id) => folders().find((f) => f.id === +id);
  function period(o, f) {
    const t = o.temp[f.id] || {};
    return { a: t.a !== undefined ? t.a : f.deploy.installed, b: t.b !== undefined ? t.b : f.deploy.retrieved };
  }
  /* 0928(사용자 01:20): 설치 기간 = 윈도우 날짜 칸(다른 화면과 같게) — 달력에서 연도를 곧바로 넘기고 키보드로도 친다.
     전에 쓰던 손수 만든 달력은 창 안에서 잘려 보였다. 키보드로 치면 Enter · 칸을 떠날 때 한 번 저장(ui.shotInput) */
  function dfield(v, fid, which) {
    return `<input type="date" class="inp dfield dnat${v ? "" : " empty"}" data-f="${fid}" data-w="${which}" value="${esc(v ? v.slice(0, 10) : "")}" min="2000-01-01" max="2099-12-31">`;
  }
  function deployH(o) {
    const fs = folders();
    const filled = fs.filter((f) => { const p = period(o, f); return p.a && p.b; }).length;
    const need = fs.filter((f) => (f.deploy.notes || []).length);            // 0927 #1: 경고(설치 기간 밖 · 첫/마지막 영상)는 폴더마다 [확인]
    const chk = need.filter((f) => o.chk[f.id] === f.deploy.notes.map((n) => n.msg).join("|")).length;
    const ready = filled === fs.length && chk === need.length;
    const org = W.org[o.uid];
    const rows = fs.map((f) => {
      const p = period(o, f);
      const notes = f.deploy.notes || [], sig = notes.map((n) => n.msg).join("|"), ok = notes.length && o.chk[f.id] === sig;
      return `<tr class="${notes.length && !ok ? "alert" : ""}${o.peek[f.id] ? " open" : ""}">
        <td><b class="cam">${esc(f.camera || f.folder_name)}</b>${f.camera && f.folder_name !== f.camera ? ` <span class="sub fn">${esc(f.folder_name)}</span>` : ""}</td>
        <td><span class="din">${dfield(p.a, f.id, "a")}~${dfield(p.b, f.id, "b")}</span></td>
        <td>${sparkH(f.daily)}</td>
        <td class="num">${nf(f.n_videos)}${f.n_photos ? ` (${nf(f.n_photos)})` : ""}</td>
        <td>${notes.map((n) => `<span class="pill ${ok ? "" : "warn"}">${ok ? "✓" : "⚠"} ${esc(n.msg)}</span> `).join("")}
          <span class="linkb" data-a="peek" data-f="${f.id}">날짜가 왜 이렇게 설정되었나요? ${o.peek[f.id] ? "▴" : "▾"}</span></td>
        <td class="ctr">${notes.length ? `<span class="cbx${ok ? " on" : ""}" data-a="depchk" data-f="${f.id}" data-sig="${esc(sig)}" title="이상 없음">${ok ? "✓" : ""}</span>` : '<span class="sub">—</span>'}</td></tr>` +
        (o.peek[f.id] ? `<tr class="fixrow"><td colspan="6">${twoFramesH(o, f, "deploy")}</td></tr>` : "");
    }).join("");
    return `<div class="wkm" style="width:980px">
      <div class="mh"><h2>설치 기간 확인</h2><span class="sub">1 / 2</span>${org === undefined ? "" : `<span class="orgchip${org ? " on" : ""}" data-a="orgtog" title="확정할 때마다 원본 이름 · 폴더 바꾸기">원본 자동 정리 ${org ? "켬" : "끔"}</span>`}<button type="button" class="x" title="올리지 않고 닫기">×</button></div>
      <div class="mb"><p class="dcq">카메라 설치 기간을 확인해주세요.</p>
        <table class="wt dct"><thead><tr><th>카메라</th><th>설치 기간</th><th>일별 분포</th><th class="num">영상 (사진)</th><th></th><th class="ctr">확인</th></tr></thead><tbody>${rows}</tbody></table></div>
      <div class="mf"><span class="fsum">${need.length ? `경고 확인 <b class="m">${chk}</b> / ${need.length}` : `입력 <b class="m">${filled}</b> / ${fs.length}`}</span><button type="button" class="btn tiny dangerb" data-a="discard">이 업로드 지우기</button>
        <button type="button" class="btn" style="margin-left:auto" data-a="later" title="창을 닫고 나중에 이어서 합니다(작업 화면 [확인하러 가기])">나중에 하기</button>
        <button type="button" class="btn primary" data-a="next"${ready ? "" : " disabled"}>${ready ? "다음" : filled < fs.length ? "모두 입력 후 다음" : "경고 확인 후 다음"}</button></div></div>`;
  }
  W.steps.deploy = deployH;

  /* 설치일 · 수거일 칸을 바꿈 → 두 날짜가 다 있으면 저장(여러 폴더면 「모든 폴더에 똑같이 적용할까요?」 N-15) */
  async function onDate(inp) {
    const o = W.ov; if (!o) return;
    const f = fOf(inp.dataset.f); if (!f) return;
    const d = inp.value;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(d) || d < "2000-01-01") { ui.toast({ tone: "warn", title: "날짜를 다시 넣어 주세요", sub: "예: 2026-08-01" }); render(); return; }
    const tp = o.temp[f.id] = { ...period(o, f) };
    if (inp.dataset.w === "a") { tp.a = d; if (tp.b && tp.b < d) tp.b = null; }
    else if (tp.a && d < tp.a) { tp.b = tp.a; tp.a = d; } else tp.b = d;
    if (!tp.b || !tp.a) { render(); const nx = document.querySelector(`.wk-ovwrap input.dnat[data-f="${f.id}"][data-w="${tp.a ? "b" : "a"}"]`); if (nx) nx.focus(); return; }
    render();
    let all = false;
    if (folders().length > 1) {                                                     // N-15
      all = await ui.dialog({ icon: "?", title: "모든 폴더에 똑같이 적용할까요?", cancelValue: null,
        html: `<div class="dlg-kv one"><span>설치 기간</span><b>${esc(tp.a)} ~ ${esc(tp.b.slice(5))}</b></div>`,
        buttons: [{ label: "이 폴더만", value: false }, { label: "모든 폴더에 적용", primary: true, value: true }] });
      if (all === null) { delete o.temp[f.id]; render(); return; }
    }
    await saveDeploy(f, tp.a, tp.b, all);
  }
  async function saveDeploy(f, a, b, all, read) {
    const o = W.ov;
    try {
      o.u = await api(`/api/uploads/${o.uid}/folders/${f.id}/deploy`, { method: "PATCH",
        body: JSON.stringify({ installed_at: a, retrieved_at: b, apply_all: !!all,
          ...(read ? { read_first: read[0], read_last: read[1] } : {}) }) });
      if (all) o.temp = Object.fromEntries(Object.entries(o.temp).filter(([k]) => k.startsWith("read")));
      else delete o.temp[f.id];
      render();
      return true;
    } catch (e) {
      ui.error(e.message); delete o.temp[f.id]; render();
      return false;
    }
  }
  W.ovOn("discard", () => discardUpload(W.ov.uid));
  W.discardUpload = discardUpload;
  W.ovOn("peek", (t) => { const o = W.ov; o.peek[t.dataset.f] = !o.peek[t.dataset.f]; render(); });
  W.ovOn("fill", async (t) => {                                   // 첫 · 마지막 영상에 찍힌 날짜로 채우기
    const f = fOf(t.dataset.f), r = readTimes(f); if (!r) return;
    const e = f.ends || {};
    const diff = [[r[0], e.first], [r[1], e.last || e.first]].some(([v, x]) => x && Math.abs(new Date(v) - new Date((x.shot_at || "").slice(0, 16))) > 60000);
    if (await saveDeploy(f, r[0].slice(0, 10), r[1].slice(0, 10), false, r)) {
      W.ov.peek[f.id] = false; render();
      ui.toast({ title: `${f.camera || f.folder_name} 설치 기간 ${md(r[0])} ~ ${md(r[1])}`,
        sub: "첫 · 마지막 영상에 찍힌 날짜로 채웠습니다" + (diff ? " · [다음]에서 나머지 영상도 같은 비율로 맞춥니다" : "") });
    }
  });
  W.ovOn("later", () => {                                        // 0928(사용자 01:20): 날짜 입력을 미루고 창 닫기
    close();
    ui.toast({ tone: "info", title: "확인 대기로 남겼습니다", sub: "작업 화면 「업로드 진행」의 [확인하러 가기]로 이어서 합니다", ms: 6000 });
  });
  W.ovOn("depchk", (t) => { const o = W.ov; o.chk[t.dataset.f] = o.chk[t.dataset.f] === t.dataset.sig ? null : t.dataset.sig; render(); });
  W.ovOn("orgtog", () => { W.org[W.ov.uid] = !W.org[W.ov.uid]; render(); });
  W.ovOn("next", async () => {                                   // W-44
    const o = W.ov;
    try {
      o.u = await api(`/api/uploads/${o.uid}/deploy`, { method: "POST" });
      if (!W.steps.check) { close(); return; }
      if (!(await W.preAsk(o.u))) return;                          // 0928(12:04): 날짜 확인 다음에 같은 파일 경고 · 원본 자동 정리
      if (W.ov !== o) return;
      if (W.askFit) await W.askFit(o);                             // 0928(사용자 05:08): 설치 기간 밖 영상 — 기간에 맞게 조정할까요?
      if (W.ov !== o) return;
      if (needFill(o.u)) { close(); W.dropFill(o.u); return; }     // 0928(12:04): 끌어다 놓은 파일 내용은 날짜 확인 뒤에 받는다
      o.step = "check"; o.cal = null; o.peek = {}; o.open = {};
      folders().forEach((f) => { if (!f.can_confirm || !f.camera) o.open[f.id] = false; });
      const bad = folders().find((f) => !f.can_confirm); if (bad) o.open[bad.id] = true;
      render();
    } catch (e) { ui.error(e.message); }
  });
})();

/* ============================================================
   S5b 04 업로드 전 확인(2 / 2) — 폴더마다 점검 결과를 보고 확인 칸(W-33)을 누른다.
   기간 밖 영상이 남은 폴더 · 카메라를 모르는 폴더는 확인할 수 없다. 보정 = [제안 적용](W-46) 또는
   첫 · 마지막 영상에 찍힌 시각 직접 입력(W-35 · W-36, 두 시각 사이는 비율대로). 보정마다 알림 띠 [되돌리기].
   [확인한 k개만 올리기](W-37 → N-4) = 확인한 폴더만 올리고 나머지는 이 창에 남는다(새 확인 대기 업로드) ·
   [모두 올리기](W-38). [×](W-30) = 올리지 않고 닫기.
   ============================================================ */
(function () {
  "use strict";
  const W = window.WORK;
  const esc = (s) => ui.esc(s);
  const nf = (n) => Number(n || 0).toLocaleString();
  const md = (s) => (s || "").slice(5, 10);
  const ymd = (s) => (s || "").slice(0, 10);
  const folders = () => W.ovFolders();
  const fOf = (id) => folders().find((f) => f.id === +id);
  const KIND = { order_break: "도중에 시계가 바뀜", day_night: "밤낮 불일치", no_meta: "촬영 시각 정보 없음" };
  let SITES = null;

  function corrected(f) {
    const e = f.ends || {};
    return [e.first, e.last].some((x) => x && x.shot_at_original && x.shot_at && x.shot_at.slice(0, 16) !== x.shot_at_original.slice(0, 16));
  }
  /* 점검 결과 한 줄 — {cls, text, blocked, why} */
  function verdict(f) {
    const iss = f.issues || [];
    const blk = iss.filter((i) => i.level === "block"), fix = iss.filter((i) => i.level === "fix"), warn = iss.filter((i) => i.level === "warn");
    if (!f.camera) return { cls: "warn", text: "카메라 확인 필요", blocked: true, why: "카메라 확인 필요" };
    if (blk.length) return { cls: "warn", text: blk.map((i) => i.msg).join(" · ") + (blk.some((i) => i.suggest && i.suggest.offset_sec != null) ? " · 제안 있음" : ""), blocked: true, why: blk[0].msg };
    if (fix.length) return { cls: "warn", text: fix.map((i) => i.msg.split(" — ")[0]).join(" · ") + (fix.some((i) => i.suggest && i.suggest.offset_sec != null) ? " · 제안 있음" : ""), why: fix[0].msg };
    const extra = warn.map((i) => i.code === "gap" ? "14일 넘게 영상 없음" : i.msg).join(" · ");
    if (corrected(f)) return { cls: "fix", text: "보정함" + (extra ? " · " + extra : ""), fixed: true };
    return { cls: "ok", text: "✓ 날짜 일치" + (extra ? " · " + extra : "") };
  }
  function perText(f) {
    const e = f.ends || {}, a = e.first, b = e.last || e.first;
    const cur = f.shot_min ? `${ymd(f.shot_min)} ~ ${md(f.shot_max)}` : "—";
    if (a && corrected(f)) return `<s>${ymd(a.shot_at_original)} ~ ${md(b.shot_at_original)}</s> → ${cur}`;
    const nm = (f.issues || []).find((i) => i.code === "no_meta");
    if (nm && nm.n >= (f.n_videos + f.n_photos) && a) return `모두 ${ymd(a.shot_at_original)} ${(a.shot_at_original || "").slice(11, 16)}`;
    return cur;
  }
  function camH(f) {
    if (!f.camera) return `<span class="wsel warnsel" data-a="camsel" data-f="${f.id}"><b>카메라 선택</b></span>`;
    /* 0928(사용자 15:34): 별칭 · 이름 보정 표시 없음 — 폴더 경로에 카메라 이름이 분명할 때만 자동, 나머지는 고른다 */
    return `<b class="cam">${esc(f.camera)}</b> <span class="linkb sm" data-a="camsel" data-f="${f.id}">바꾸기</span>`;
  }
  function fixH(o, f) {
    const iss = (f.issues || []).filter((i) => i.level !== "warn" || i.code === "gap" || i.code === "already_stored");
    const all = f.n_videos + f.n_photos;
    const lines = iss.map((i) => {
      const kind = i.code === "out_of_range" ? (i.n >= all ? "카메라 시계 초기화" : "기간 밖") : KIND[i.code] || "";
      const files = (i.files || []).slice(0, 6).map((x) => esc(x.filename)).join(" · ") + ((i.files || []).length > 6 ? ` 외 ${i.n - 6}편` : "");
      const sug = i.suggest && i.suggest.offset_sec != null
        ? `<div class="fx-in"><span>자동 보정</span><b class="m">${esc(i.suggest.text)}</b><button type="button" class="btn tiny primary" data-a="sug" data-f="${f.id}" data-code="${i.code}">제안 적용</button></div>` : "";
      return `<div class="fx-t">${esc(i.msg)}${kind ? ` <span class="pill warn">${kind}</span>` : ""}${files && i.level !== "warn" ? `<div class="sub fx-files">${files}</div>` : ""}</div>${sug}`;
    }).join("");
    const oor = (f.issues || []).find((i) => i.code === "out_of_range");
    const fit = oor && f.deploy.installed ? `<div class="fx-in"><span>설치 기간</span><b class="m">${md(f.deploy.installed)} ~ ${md(f.deploy.retrieved)}</b>
        <button type="button" class="btn tiny primary" data-a="fitp" data-f="${f.id}">설치 기간에 맞게 조정</button></div>` : "";
    const op = (o.oddOpen || {})[f.id];
    return `<div class="fixwrap">${lines || '<div class="fx-t">첫 영상과 마지막 영상에 찍힌 시각을 확인하세요</div>'}${fit}
      <div class="fx-in"><span>영상별</span><span class="linkb" data-a="oddtog" data-f="${f.id}">설치 기간 밖 영상을 한 편씩 직접 입력 ${op ? "▴" : "▾"}</span></div>
      ${op ? oddH(o, f) : ""}
      <div class="fx-in"><span>직접 입력</span><span class="sub">첫 · 마지막 영상에 찍힌 날짜 · 시각을 넣으세요</span></div>
      ${W.twoFramesH(o, f, "check")}</div>`;
  }
  /* 0928(사용자 05:08): 설치 기간 밖 영상은 대개 카메라 오류로 날짜가 어긋난 것 — 첫 프레임을 보고 한 편씩 날짜 · 시각을 넣는다.
     넣으면 곧바로 그 영상만 고침(Enter · 달력 · 칸을 떠날 때) · 알림 띠 [되돌리기] */
  function oddH(o, f) {
    const d = (o.odd || {})[f.id];
    if (!d) return '<div class="oddw sub">불러오는 중…</div>';
    if (!d.items.length) return '<div class="oddw sub">설치 기간 밖 영상이 없습니다</div>';
    const hm = (s) => (s || "").slice(0, 16).replace("T", " ");
    const rows = d.items.map((x) => `<tr class="${x.out ? "alert" : ""}">
        <td><div class="oddimg" data-a="zoom" data-file="${x.id}" data-name="${esc(x.filename)}" title="눌러서 크게 보기"><img data-thumb src="/api/uploads/${o.uid}/files/${x.id}/thumb" alt=""></div></td>
        <td class="m">${esc(x.filename)}</td>
        <td class="m sm sub">${x.original ? hm(x.original) : "없음"}</td>
        <td class="m sm">${hm(x.at) || "—"}${x.out ? ' <span class="pill warn">기간 밖</span>' : x.fixed ? ' <span class="pill fix">고침</span>' : ""}</td>
        <td><input class="inp oddin" type="datetime-local" data-f="${f.id}" data-file="${x.id}" value="${esc((x.at || "").slice(0, 16))}"></td></tr>`).join("");
    return `<div class="oddw"><table class="wt oddt"><thead><tr><th></th><th>파일</th><th>메타데이터</th><th>지금</th><th>영상에 찍힌 날짜 · 시각</th></tr></thead><tbody>${rows}</tbody></table>
      ${d.total > d.items.length ? `<div class="sub">앞 ${nf(d.items.length)}편만 보입니다 (모두 ${nf(d.total)}편)</div>` : ""}</div>`;
  }
  function checkH(o) {
    const fs = folders(), k = fs.filter((f) => f.confirmed).length, n = fs.length;
    const rows = fs.map((f) => {
      const v = verdict(f);
      const win = f.deploy.installed ? [f.deploy.installed, f.deploy.retrieved] : null;
      return `<tr class="${v.cls === "warn" ? "alert" : ""}${o.open[f.id] ? " open" : ""}">
        <td class="m">${esc(f.folder_name)}</td><td>${camH(f)}</td>
        <td class="num">${nf(f.n_videos)}${f.n_photos ? ` (${nf(f.n_photos)})` : ""}</td>
        <td class="m sm sub">${md(f.deploy.installed)} ~ ${md(f.deploy.retrieved)}</td>
        <td class="m sm">${perText(f)}</td>
        <td>${W.sparkH(f.daily, win)}</td>
        <td><span class="pill ${v.cls} clk" data-a="toggle" data-f="${f.id}">${v.cls === "warn" ? "⚠ " : ""}${esc(v.text)} ${o.open[f.id] ? "▴" : "▾"}</span></td>
        <td style="text-align:center"><span class="cbx${f.confirmed ? " on" : ""}${v.blocked ? " blk" : ""}" data-a="chk" data-f="${f.id}"
          title="${v.blocked ? "먼저 날짜 · 카메라를 고쳐야 확인할 수 있습니다" : "맞음"}">${f.confirmed ? "✓" : ""}</span></td></tr>` +
        (o.open[f.id] ? `<tr class="fixrow"><td colspan="8">${fixH(o, f)}</td></tr>` : "");
    }).join("");
    return `<div class="wkm" style="width:1180px">
      <div class="mh"><h2>업로드 전 확인</h2><span class="sub">2 / 2</span>${W.org[o.uid] === undefined ? "" : `<span class="orgchip${W.org[o.uid] ? " on" : ""}" data-a="orgtog" title="확정할 때마다 원본 이름 · 폴더 바꾸기">원본 자동 정리 ${W.org[o.uid] ? "켬" : "끔"}</span>`}<button type="button" class="x" title="올리지 않고 닫기">×</button></div>
      <div class="mb"><table class="wt uct"><thead><tr><th>올린 폴더</th><th>카메라</th><th class="num">영상 (사진)</th><th>설치 기간</th>
        <th>촬영 기간 (메타데이터)</th><th>일별 분포</th><th>점검 결과</th><th style="text-align:center"><span class="chkall" data-a="chkall" title="모두 확인 · 모두 풀기"><span class="cbx${n && k === n ? " on" : ""}">${n && k === n ? "✓" : ""}</span>전체</span></th></tr></thead><tbody>${rows}</tbody></table></div>
      <div class="mf"><button type="button" class="btn" data-a="back1" title="설치 기간 확인(1 / 2)으로">이전</button><span class="fsum">확인 <b class="m">${k}</b> / ${n}</span><span class="sub">확인하지 않은 폴더는 업로드되지 않습니다.</span><button type="button" class="btn tiny dangerb" data-a="discard">이 업로드 지우기</button>
        <button type="button" class="btn" style="margin-left:auto" data-a="later" title="창을 닫고 나중에 이어서 합니다(작업 화면 [확인하러 가기])">나중에 하기</button>
        <button type="button" class="btn" data-a="upsome"${k && k < n ? "" : " disabled"}>확인한 ${k}개만 올리기</button>
        <button type="button" class="btn primary" data-a="upall"${k === n ? "" : " disabled"}>${k === n ? "모두 올리기" : "모두 확인 후 올리기"}</button></div></div>`;
  }
  W.steps.check = checkH;
  W.ovOn("back1", () => { const o = W.ov; o.step = "deploy"; o.peek = {}; W.ovRender(); });   // 0928(사용자 01:20): 2 / 2 → 1 / 2

  const toastFix = (f, r, msg) => ui.toast({ title: `${f.camera || f.folder_name} 날짜를 고쳤습니다`,
    sub: r.mode === "split" && r.split                                                  // 0927b: 시계가 다른 영상이 섞인 폴더
      ? `시계가 다른 영상이 섞여 있어 앞 ${nf(r.split.first)}편은 첫 영상, 뒤 ${nf(r.split.last)}편은 마지막 영상 기준으로만 옮겼습니다` +
        (r.split.kept ? ` · 가운데 ${nf(r.split.kept)}편은 그대로` : "") + " · 원래 값은 보관"
      : `${msg} · ${r.shot_min ? `${ymd(r.shot_min)} ~ ${md(r.shot_max)}` : ""} · 원래 값은 보관`, undo: { id: r.change_id, local: true }, ms: r.mode === "split" ? 9000 : undefined });
  W.ovOn("toggle", (t) => { const o = W.ov; o.open[t.dataset.f] = !o.open[t.dataset.f]; W.ovRender(); });
  W.ovOn("chk", async (t) => {                                                        // W-33
    const f = fOf(t.dataset.f), v = verdict(f);
    if (v.blocked) {
      ui.toast({ tone: "warn", title: "먼저 날짜 · 카메라를 고쳐 주세요", sub: `${f.folder_name} · ${v.why}` });
      W.ov.open[f.id] = true; W.ovRender(); return;
    }
    try {
      await api(`/api/uploads/${W.ov.uid}/folders/${f.id}`, { method: "PATCH", body: JSON.stringify({ confirm: !f.confirmed }) });
      if (!f.confirmed) W.ov.open[f.id] = false;
    } catch (e) { ui.error(e.message); }
    W.ovReload();
  });
  /* 0928(사용자 15:36): 확인 전체 선택 — 모두 확인돼 있으면 모두 풀고, 아니면 확인할 수 있는 폴더를 모두 확인(고쳐야 하는 폴더는 건너뜀) */
  W.ovOn("chkall", async () => {
    const fs = folders(), on = fs.length && fs.every((f) => f.confirmed);
    const todo = on ? fs : fs.filter((f) => !f.confirmed && !verdict(f).blocked);
    const skip = on ? [] : fs.filter((f) => !f.confirmed && verdict(f).blocked);
    for (const f of todo) {
      try { await api(`/api/uploads/${W.ov.uid}/folders/${f.id}`, { method: "PATCH", body: JSON.stringify({ confirm: !on }) }); }
      catch (e) { skip.push(f); }
    }
    if (!on) todo.forEach((f) => { W.ov.open[f.id] = false; });
    if (skip.length) {
      skip.forEach((f) => { W.ov.open[f.id] = true; });
      ui.toast({ tone: "warn", title: `${nf(skip.length)}개 폴더는 먼저 날짜 · 카메라를 고쳐 주세요`, sub: skip.slice(0, 3).map((f) => f.folder_name).join(" · ") + (skip.length > 3 ? " …" : "") });
    }
    W.ovReload();
  });
  W.ovOn("camsel", async (t) => {                                                     // W-34
    const f = fOf(t.dataset.f);
    try { SITES = (await api("/api/uploads/sites")).filter((s) => s.is_active !== 0); }   // 이 PC 카메라 번호 — 0927: 열 때마다(새로 추가한 지점도)
    catch (e) { if (!SITES) { ui.error(e.message); return; } }
    const items = SITES.map((s) => ({ value: s.id, label: s.folder_name, on: s.id === f.camera_id }));
    W.menu(t, items, async (cid, it) => {
      try {
        await api(`/api/uploads/${W.ov.uid}/folders/${f.id}`, { method: "PATCH", body: JSON.stringify({ camera_id: cid }) });
        ui.toast({ tone: "info", title: `${f.folder_name} → ${it.label}` });
      } catch (e) { ui.error(e.message); }
      W.ovReload();
    });
  });
  W.ovOn("sug", async (t) => {                                                        // W-46
    const f = fOf(t.dataset.f);
    try {
      const r = await api(`/api/uploads/${W.ov.uid}/folders/${f.id}/offset`, { method: "POST",
        body: JSON.stringify({ use_suggest: true, issue: t.dataset.code }) });
      toastFix(f, r, "제안 적용");
      if (r.check && r.check.can_confirm) W.ov.open[f.id] = false;
    } catch (e) { ui.error(e.message); }
    W.ovReload();
  });
  W.ovOn("twopoint", async (t) => {                                                   // W-35 · W-36
    const f = fOf(t.dataset.f), r0 = W.readTimes(f); if (!r0) return;
    try {
      const r = await api(`/api/uploads/${W.ov.uid}/folders/${f.id}/two-point`, { method: "POST",
        body: JSON.stringify({ first_at: r0[0], last_at: r0[1] }) });
      toastFix(f, r, "영상 속 시각 반영");
      delete W.ov.temp["read" + f.id];
      if (r.check && r.check.can_confirm) W.ov.open[f.id] = false;
    } catch (e) { ui.error(e.message); }
    W.ovReload();
  });
  /* 0928(사용자 05:08): 2 / 2 — 1 / 2 에서 넣은 설치 기간에 맞게 기간 밖 영상을 옮길지 묻는다(기간 안 영상은 그대로) */
  async function askFit(o, only) {
    const fs = folders().filter((f) => (!only || f.id === only) && f.deploy.installed && (f.issues || []).some((i) => i.code === "out_of_range"));
    if (!fs.length) return false;
    const n = (f) => (f.issues || []).filter((i) => i.code === "out_of_range").reduce((a, i) => a + i.n, 0);
    const ok = await ui.dialog({ icon: "?", title: "설치 기간에 맞게 날짜를 조정할까요?", w: 540, cancelValue: false,
      html: `<p>1 / 2에서 넣은 설치 기간 밖에 찍힌 영상이 있습니다.</p><ul class="dlg-l">${fs.map((f) =>
        `<li><b>${esc(f.camera || f.folder_name)}</b> ${md(f.deploy.installed)} ~ ${md(f.deploy.retrieved)} · 기간 밖 <b class="m">${nf(n(f))}</b>편</li>`).join("")}</ul>
        <p class="sub">기간 밖 영상만 설치 기간 안으로 옮기고, 기간 안 영상은 그대로 둡니다. 옮긴 뒤에도 영상별로 다시 고칠 수 있습니다.</p>`,
      buttons: [{ label: "직접 고칠게요", value: false }, { label: "조정", primary: true, value: true }] });
    if (!ok) return false;
    try {
      const r = await api(`/api/uploads/${o.uid}/fit-period`, { method: "POST", body: JSON.stringify({ folder_ids: fs.map((f) => f.id) }) });
      o.u = await api(`/api/uploads/${o.uid}`);
      ui.toast({ title: "설치 기간에 맞게 날짜를 조정했습니다", sub: `${r.folders.map((x) => x.name).join(" · ")} · ${nf(r.n)}편 · 영상별로 다시 고칠 수 있습니다 · 원래 값은 보관`,
        undo: r.change_id ? { id: r.change_id, local: true } : undefined, ms: 8000 });
      return true;
    } catch (e) { ui.error(e.message); return false; }
  }
  W.askFit = askFit;
  W.ovOn("fitp", async (t) => {
    const o = W.ov;
    if (await askFit(o, +t.dataset.f)) { await loadOdd(o); W.ovRender(); }
  });
  async function loadOdd(o, fid) {
    const ids = fid ? [fid] : Object.keys(o.oddOpen || {}).filter((k) => o.oddOpen[k]);
    o.odd = o.odd || {};
    await Promise.all(ids.map(async (k) => {
      try { o.odd[k] = await api(`/api/uploads/${o.uid}/folders/${k}/odd`); } catch (e) { o.odd[k] = { items: [], total: 0 }; }
    }));
  }
  W.ovOn("oddtog", async (t) => {
    const o = W.ov, k = t.dataset.f;
    o.oddOpen = o.oddOpen || {};
    o.oddOpen[k] = !o.oddOpen[k];
    W.ovRender();
    if (o.oddOpen[k]) { await loadOdd(o, k); if (W.ov === o) W.ovRender(); }
  });
  async function saveOdd(inp) {
    const o = W.ov; if (!o) return;
    const f = fOf(inp.dataset.f), v = inp.value;
    if (!f || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(v)) { ui.toast({ tone: "warn", title: "날짜 · 시각을 다시 넣어 주세요", sub: "예: 2026-08-01 06:30" }); return; }
    try {
      const r = await api(`/api/uploads/${o.uid}/folders/${f.id}/offset`, { method: "POST",
        body: JSON.stringify({ true_at: v, file_id: +inp.dataset.file, file_ids: [+inp.dataset.file] }) });
      const x = ((o.odd || {})[f.id] || { items: [] }).items.find((y) => y.id === +inp.dataset.file);
      ui.toast({ title: `${x ? x.filename : "영상"} 날짜를 고쳤습니다`, sub: `${v.replace("T", " ")} · 원래 값은 보관`, undo: { id: r.change_id, local: true } });
      o.u = await api(`/api/uploads/${o.uid}`);
      await loadOdd(o, f.id);
    } catch (e) { ui.error(e.message); }
    if (W.ov === o) W.ovRender();
  }
  (W.ovAfter = W.ovAfter || []).push((wrap) => wrap.querySelectorAll("input.oddin").forEach((inp) => ui.shotInput(inp, saveOdd)));
  ui.onUndo(async () => { const o = W.ov; if (o && o.oddOpen) { await loadOdd(o); if (W.ov === o) W.ovRender(); } });
  async function start(split, noCopy) {
    const o = W.ov, fs = folders(), sel = fs.filter((f) => f.confirmed), rest = fs.filter((f) => !f.confirmed);
    if (split && rest.length && !noCopy) {                                            // N-4
      const ok = await ui.confirm({ icon: "↑", title: `확인한 ${sel.length}개 폴더만 업로드합니다`, ok: `${sel.length}개 업로드`, cancel: "돌아가서 확인",
        html: `<p>아래 ${rest.length}개 폴더는 업로드되지 않습니다.</p><ul class="dlg-l">${rest.map((f) => {
          const v = verdict(f);
          return `<li><b>${esc(f.folder_name)}</b> ${esc(v.blocked || v.cls === "warn" ? v.why.split(" — ")[0] + " 확인 필요" : "확인 안 함")}</li>`; }).join("")}</ul>
          <p class="sub">남은 폴더는 이 창에 남고, 나중에 작업 화면 「업로드 진행」에서 다시 열 수 있습니다.</p>` });
      if (!ok) return;
    }
    try {
      const body = { split_rest: true };
      if (W.org[o.uid] !== undefined) body.organize = !!W.org[o.uid];                   // 0927 #21
      if (noCopy) body.no_copy = true;                                                  // 0928 #18
      const r = await api(`/api/uploads/${o.uid}/start`, { method: "POST", body: JSON.stringify(body) });
      if (r.rest_upload_id && W.org[o.uid] !== undefined) W.org[r.rest_upload_id] = W.org[o.uid];
      const cams = [...new Set(sel.map((f) => f.camera))].join(", ");
      ui.toast({ tone: "info", icon: "↑", title: "업로드를 시작했습니다",
        sub: `${cams} · ${nf(sel.reduce((a, f) => a + f.n_videos + f.n_photos, 0))}편 — 판독이 끝나면 알려 드립니다` +
          (window.ENV && ENV.mode === "agent" && o.u.source !== "drop" ? "\n원래 폴더에서 바로 읽습니다 — 다 보낼 때까지 USB · 외장 디스크를 빼지 마세요" : ""), ms: 9000 });
      W.focus = o.uid;
      if (r.rest_upload_id) { o.uid = r.rest_upload_id; o.open = {}; o.peek = {}; o.temp = {}; await W.ovReload(); }
      else W.ovClose();
      if (W.refresh) W.refresh(true);
    } catch (e) {
      if (e.status === 409 && e.detail && e.detail.code === "space" && !noCopy) {    // 0928 #18: 이 PC 공간 부족
        const gb = (b) => (b / 1073741824).toFixed(1) + "GB";
        const go = e.detail.can_ref && await ui.confirm({ tone: "warn", icon: "!", title: "이 PC 저장 공간이 모자랍니다", w: 500,
          ok: "복사하지 않고 올리기", cancel: "취소",
          html: `<div class="dlg-kv"><span>원본 복사에 필요</span><b>${gb(e.detail.need)}</b><span>남은 공간</span><b>${gb(e.detail.free)}</b></div>
            <p>원본을 이 PC 저장소에 복사하지 않고 <b>원본 폴더에서 바로</b> 프레임을 뽑아 보낼 수 있습니다.</p>
            <p class="sub">다 보낼 때까지 원본 폴더(외장 디스크 · USB)를 빼거나 옮기지 마세요.</p>` });
        if (go) return start(split, true);
        W.ovReload(); return;
      }
      ui.error(e.message); W.ovReload();
    }
  }
  W.ovOn("upsome", () => start(true));                                                // W-37
  W.ovOn("upall", () => start(false));                                                // W-38
})();
