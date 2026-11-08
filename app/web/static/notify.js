/* ============================================================
   S5a 앱 안 알림 — GET /api/notifications
   ------------------------------------------------------------
   · 판독 완료(infer_done · N-11 · 04-1): 누르지 않아도 오른쪽 아래에 뜨는 요약 카드
     (빈영상/동물 영상 · 종별 영상 수 막대 — 법정보호종은 붉은 막대 + ※ · 자동 처리 가능/직접 검수)
     [나중에] · [×] = 읽음(알림 목록에는 남음) · [자동 처리 N편] · [검수 시작 ▶] = 그 업로드만 걸린 검수
     창이 가려져 있으면 윈도우 알림 한 줄(「AI 판독 완료 · 173편」, 브라우저가 허락한 경우)
   · 회신 · 보류 해제 등 나머지: 알림 띠 + [보기]
   · 사이드바 「알림 N」 → 알림 목록(읽음 · 모두 읽음)
   30초마다 새 알림을 본다. 이번 화면에서 이미 띄운 알림은 다시 띄우지 않는다.
   ============================================================ */
(function () {
  "use strict";
  const esc = (s) => ui.esc(s);
  const SHOWN = new Set();
  let first = true, timer = null, card = null, panel = null;

  function linkOf(n) {
    const m = /^#(\w+)(?:\?(.*))?$/.exec(n.link || "");
    if (!m) return null;
    const p = {}; new URLSearchParams(m[2] || "").forEach((v, k) => { p[k] = v; });
    if (m[1] === "hold") return { id: "hold", params: {} };        // 보류함(S5c 전까지 목록)
    return { id: m[1], params: p };
  }
  const go = (n) => { const l = linkOf(n); if (l) navigate(l.id, l.params); };
  const read = (n) => n.id ? api(`/api/notifications/${n.id}/read`, { method: "POST" }).catch(() => {}).then(paintCount) : Promise.resolve();

  async function poll() {
    if (typeof ME === "undefined" || !ME) return;
    let d;
    try { d = await api("/api/notifications?unread=1&limit=20"); } catch (e) { return; }
    setCount(d.unread);
    const fresh = d.items.filter((n) => !SHOWN.has(n.id)).reverse();   // 오래된 것부터
    fresh.forEach((n) => SHOWN.add(n.id));
    for (const n of fresh) {
      if (n.kind === "infer_done") await showDone(n);
      else if (!first) ui.toast({ tone: "info", icon: "◉", title: n.body, ms: 8000,
        acts: n.link ? [{ label: "보기", fn: () => { read(n); go(n); } }] : [] });
    }
    first = false;
  }

  /* ---------------------------------------------------------------- 판독 완료 카드 */
  async function showDone(n) {
    const l = linkOf(n) || { params: {} };
    const uid = l.params.upload;
    let r = null;
    if (uid) { try { r = await api(SRV(`/api/uploads/${uid}/result`)); } catch (e) {} }   // 서버 업로드 번호(올리기 도구는 서버로)
    osNotify(r ? `AI 판독 완료 · ${r.total}편` : n.body);
    closeCard();
    card = document.createElement("div");
    card.className = "ndone";
    card.setAttribute("role", "status");
    const sp = r ? r.species : [];
    const mx = sp.length ? sp[0].n : 1;
    const span = r && r.shot_from ? `${r.shot_from.slice(5, 10)} ~ ${(r.shot_to || r.shot_from).slice(5, 10)}` : "";
    const epct = r && r.total ? (r.empty / r.total * 100) : 0;
    const apct = r && r.pending ? (r.auto / r.pending * 100) : 0;
    card.innerHTML = `
      <div class="nd-h"><b>AI 판독 완료</b><span class="x" title="닫기">×</span></div>
      <div class="nd-s">${esc(r ? [r.camera_label, span].filter(Boolean).join(" · ") : n.body)}</div>
      ${r ? `<div class="nd-b">
        <div class="nd-tot"><b>${r.total.toLocaleString()}</b>편 ${r.photos ? `<span class="sub" style="font-size:11px">(사진 ${r.photos} 포함)</span>` : ""}</div>
        <div class="nd-split">${r.empty ? `<div class="e" style="width:${Math.max(epct, 18).toFixed(1)}%">빈영상 <b>${r.empty}</b></div>` : ""}
          ${r.animal ? `<div class="a" style="flex:1">동물 영상 <b>${r.animal}</b></div>` : ""}</div>
        <div class="nd-rows">${sp.slice(0, 9).map((x) => `<div class="nd-row${x.protected ? " pr" : ""}">
          <span class="nm">${esc(x.name)}${x.protected ? '<span style="color:var(--danger)">※</span>' : ""}</span>
          <span class="tr"><i style="width:${(x.n / mx * 100).toFixed(1)}%"></i></span><span class="v">${x.n}</span></div>`).join("")}
          ${sp.length > 9 ? `<div class="nd-more sub">외 ${sp.length - 9}종</div>` : ""}</div>
        <div class="nd-auto"><span>자동 처리 가능 <b>${r.auto}</b></span>
          <span class="sb2"><i style="width:${apct.toFixed(0)}%;background:#1baf7a"></i><i style="flex:1;background:#2B5A40"></i></span>
          <span>직접 검수 <b>${r.direct}</b></span></div>
      </div>` : ""}
      <div class="nd-f">
        <button type="button" class="btn ghost" data-a="later">나중에</button>
        ${r && r.auto ? `<button type="button" class="btn" data-a="auto">자동 처리 ${r.auto}편</button>` : ""}
        <button type="button" class="btn primary" data-a="start">검수 시작</button>
      </div>`;
    document.body.appendChild(card);
    liftToasts();
    const done = () => { closeCard(); read(n); };
    card.querySelector(".x").onclick = done;
    card.querySelector('[data-a="later"]').onclick = done;
    card.querySelector('[data-a="start"]').onclick = async () => { done(); await navigate("review", uid ? { upload: uid } : {}); };
    const au = card.querySelector('[data-a="auto"]');
    if (au) au.onclick = async () => {        // W-54 — 06 자동 처리 창(S5c) 전까지: 그 업로드만 N-1 확인 창(work.js)
      done(); await window.WORK.autoConfirm({ upload_id: uid });
    };
  }
  function closeCard() { if (card) { card.remove(); card = null; } liftToasts(); }
  /* 알림 띠는 카드 위로 쌓는다 */
  function liftToasts() {
    document.documentElement.style.setProperty("--toast-bottom", card ? (card.offsetHeight + 28) + "px" : "18px");
  }
  function osNotify(text) {
    try {
      if (!document.hidden || !("Notification" in window)) return;
      if (Notification.permission === "granted") new Notification(text);
    } catch (e) {}
  }

  /* ---------------------------------------------------------------- 사이드바 알림 수 · 목록 */
  function setCount(n) {
    const el = document.getElementById("sb-noti");
    if (!el) return;
    el.querySelector("b").textContent = n ? String(n) : "";
    el.classList.toggle("has", !!n);
  }
  function paintCount() {
    return api("/api/notifications?unread=1&limit=1").then((d) => setCount(d.unread)).catch(() => {});
  }
  async function openList() {
    if (panel) { closeList(); return; }
    let d;
    try { d = await api("/api/notifications?limit=30"); } catch (e) { ui.error(e.message); return; }
    panel = document.createElement("div");
    panel.className = "noti-panel";
    const when = (t) => (t || "").slice(5, 16).replace("T", " ");
    panel.innerHTML = `<div class="np-h"><b>알림</b>${d.unread ? `<span class="linkb" data-a="all">모두 읽음</span>` : ""}<span class="x">×</span></div>
      <div class="np-b">${d.items.map((n) => `<div class="np-i${n.read_at ? "" : " new"}" data-id="${n.id}">
        <span class="np-t">${esc(n.body)}</span><span class="np-w m">${when(n.created_at)}</span></div>`).join("") ||
        '<div class="np-empty sub">알림이 없습니다.</div>'}</div>`;
    document.body.appendChild(panel);
    panel.querySelector(".x").onclick = closeList;
    const all = panel.querySelector('[data-a="all"]');
    if (all) all.onclick = async () => {
      await api("/api/notifications/read-all", { method: "POST" }).catch(() => {});
      closeList(); paintCount();
    };
    panel.querySelectorAll(".np-i").forEach((el) => {
      el.onclick = () => {
        const n = d.items.find((x) => String(x.id) === el.dataset.id);
        closeList(); if (!n.read_at) read(n); go(n);
      };
    });
    setTimeout(() => document.addEventListener("mousedown", outside), 0);
  }
  function outside(e) { if (panel && !panel.contains(e.target) && !e.target.closest("#sb-noti")) closeList(); }
  function closeList() { if (panel) { panel.remove(); panel = null; } document.removeEventListener("mousedown", outside); }

  /* 로그인 뒤 시작 — app.js enterApp 이 부른다 */
  function start() {
    SHOWN.clear(); first = true; closeCard(); closeList();
    const el = document.getElementById("sb-noti");
    if (el) el.onclick = openList;
    /* 윈도우 알림 허락은 사용자가 무언가를 누를 때 한 번만 묻는다 */
    try {
      if ("Notification" in window && Notification.permission === "default")
        document.addEventListener("click", () => { try { Notification.requestPermission(); } catch (e) {} }, { once: true });
    } catch (e) {}
    clearInterval(timer);
    poll();
    timer = setInterval(poll, 30000);
  }
  function stop() { clearInterval(timer); timer = null; closeCard(); closeList(); }
  /* S5b: 작업 화면 업로드 진행 칸 [결과 요약] — 닫은 판독 완료 카드를 다시 연다(W-20 · 04-1) */
  const openResult = (uid) => showDone({ id: null, link: `#review?upload=${uid}`, body: "AI 판독 완료" });
  window.notify = { start, stop, poll, showDone, openResult };
})();
