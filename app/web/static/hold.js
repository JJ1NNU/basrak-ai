/* S5c: 09 보류함(썸네일 카드) · 10 영상 상세(보류함에서) — 0924 목업 screenReviewHold · screenDetailHold.
   API(S4): GET /api/holds(reason · mine) · PATCH /api/holds/{id}(사유) · GET · POST …/replies · POST …/resolve ·
   GET /api/holds/export.xlsx. 판정은 [재검수] 창(10)에서만 — [판정 확정] = 보류 해제 뒤 다음 보류 영상. */
(function () {
  const esc = (s) => ui.esc(s == null ? "" : String(s));
  const nf = (n) => Number(n || 0).toLocaleString("ko-KR");
  const REASONS = [["quality", "화질 불량"], ["partial", "일부만 촬영됨"], ["count", "개체수 판정 어려움"], ["other", "메모 없음"]];
  const H = (window.HOLD = { reason: "", mine: false, items: [] });
  const mdhm = (t) => (t ? t.slice(5, 16).replace("T", " ") : "");
  const $v = () => document.getElementById("view");

  async function viewHold(p) {
    if (p && p.id) H.focus = +p.id;                   // 알림 링크 #hold?id=N → 그 보류를 바로 연다
    const q = new URLSearchParams({ limit: 500 });
    if (H.reason) q.set("reason", H.reason);
    if (H.mine) q.set("mine", 1);
    let d;
    try { d = await api("/api/holds?" + q.toString()); } catch (e) { ui.error(e.message); return; }
    H.items = d.items; H.counts = d.counts;
    const all = Object.values(d.counts || {}).reduce((a, b) => a + b, 0);
    $v().innerHTML = `<div class="hv">
      <div class="ph">${window.REVIEW_TABS ? REVIEW_TABS("hold") : "<h3>보류함</h3>"}<span class="sub m">${nf(d.total)}편</span>
        <div class="right">
          <select class="inp" id="hv-reason"><option value="">사유 전체 ${nf(all)}</option>
            ${REASONS.map(([k, l]) => `<option value="${k}"${H.reason === k ? " selected" : ""}>${l} ${nf((d.counts || {})[k])}</option>`).join("")}</select>
          <select class="inp" id="hv-mine"><option value="">요청 전체</option><option value="1"${H.mine ? " selected" : ""}>내가 요청한 것</option></select>
          <span class="linkb" id="hv-rec">조사기록 →</span></div></div>
      ${d.items.length ? `<div class="hgrid">${d.items.map(cardH).join("")}</div>` : '<div class="wk-empty">보류된 영상이 없습니다.</div>'}
      <div class="hv-foot"><span class="sub">경과 4일 이상은 주황색</span><span class="linkb" id="hv-exp">보류 목록 내보내기 →</span></div>
    </div>`;
    const v = $v();
    v.querySelector("#hv-reason").onchange = (e) => { H.reason = e.target.value; viewHold(); };          // B-14
    v.querySelector("#hv-mine").onchange = (e) => { H.mine = !!e.target.value; viewHold(); };            // B-15
    v.querySelector("#hv-rec").onclick = () => navigate("record");                                        // B-13
    v.querySelector("#hv-exp").onclick = () => {                                                         // B-25
      const q2 = new URLSearchParams(); if (H.reason) q2.set("reason", H.reason); if (H.mine) q2.set("mine", 1);
      location.href = "/api/holds/export.xlsx?" + q2.toString();
    };
    v.querySelectorAll(".hcard img").forEach((im) => { im.onerror = () => im.remove(); });
    v.querySelector(".hv").onclick = onClick;
    if (H.focus) { const i = H.items.findIndex((x) => x.id === H.focus); H.focus = null; if (i >= 0) openDetail(i); }
  }
  window.viewHold = viewHold;

  function cardH(h, i) {
    const v = h.video || {};
    const th = (v.thumbs || [])[0];
    const img = th && th.url ? th.url : (v.id ? `/api/videos/${v.id}/frames/0.jpg` : "");
    const sp = (v.ai || {}).species || "빈영상";
    return `<div class="hcard${v.protected ? " hprot" : ""}" data-i="${i}">
      <div class="him" data-a="open">${img ? `<img loading="lazy" src="${esc(img)}" alt="">` : ""}
        <span class="fr">${esc((v.filename || "").replace(/\.[^.]+$/, ""))}</span>
        <span class="ts">${esc(v.camera || "")}${v.shot_at ? " · " + esc(mdhm(v.shot_at)) : ""}</span>
        ${h.days != null ? `<span class="el${h.stale ? " late" : ""}">경과 ${h.days}일</span>` : ""}</div>
      <div class="hin">
        <div class="hl1"><span class="sub">AI 판정</span><b>${esc(sp)}${v.protected ? ' <span class="prot">※</span>' : ""}</b>
          <span class="rsn" data-a="reason" title="사유 바꾸기">${esc(h.reason_label || "")}</span></div>
        <div class="hmemo">${h.memo ? "“" + esc(h.memo) + "”" : '<span class="none">요청 메모 없음</span>'}</div>
        <div class="hl2"><span>요청 <b>${esc(h.requested_by || "")}</b></span><span class="m">${esc(mdhm(h.requested_at))}</span></div>
        ${h.last_reply ? `<div class="hrep" title="${esc(h.last_reply.body)}">↳ ${esc(h.last_reply.by || "")}: ${esc(h.last_reply.body)}${h.replies > 1 ? ` <span class="sub">외 ${h.replies - 1}</span>` : ""}</div>` : ""}
        <div class="hbt"><button type="button" class="btn tiny primary" data-a="open">재검수</button>
          <button type="button" class="btn tiny" data-a="reply">회신</button></div>
      </div></div>`;
  }

  async function onClick(e) {
    const t = e.target.closest("[data-a]"); if (!t) return;
    const card = t.closest(".hcard"); if (!card) return;
    const i = +card.dataset.i, h = H.items[i];
    if (t.dataset.a === "open") return openDetail(i);                                                   // B-20 · B-22
    if (t.dataset.a === "reply") return reply(h, () => viewHold());                                     // B-24
    if (t.dataset.a === "reason") {                                                                      // B-21
      const r = await ui.choose({ title: "보류 사유 바꾸기", options: REASONS.map(([k, l]) => ({ value: k, label: l })), value: h.reason,
                                  memo: true, memoLabel: "메모(선택)", memoValue: h.memo || "" });
      if (!r) return;
      try {
        const x = await api(`/api/holds/${h.id}`, { method: "PATCH", body: JSON.stringify({ reason: r.value, memo: r.memo }) });
        ui.toast({ title: "보류 사유를 바꿨습니다", sub: REASONS.find((z) => z[0] === r.value)[1], undo: x.undo_id });
        viewHold();
      } catch (err) { ui.error(err.message); }
    }
  }

  async function reply(h, after) {
    const body = await ui.prompt({ title: "회신 남기기", text: `${h.video ? h.video.filename : ""} — 요청자에게 의견을 남깁니다(보류는 그대로)`, ok: "회신" }, "");
    if (body == null || !body.trim()) return;
    try {
      await api(`/api/holds/${h.id}/replies`, { method: "POST", body: JSON.stringify({ body: body.trim() }) });
      ui.toast({ title: "회신을 남겼습니다", sub: h.requested_by ? `${h.requested_by}님에게 알림` : "" });
      if (after) after();
    } catch (e) { ui.error(e.message); }
  }

  /* ---------------------------------------------------------------- 10 영상 상세(보류함에서) */
  function openDetail(i) {
    const h = H.items[i]; if (!h) return;
    const v0 = h.video || {};
    const fin = (v0.final || [])[0];
    const ai = v0.ai || {};
    const sp0 = fin ? fin.species : (ai.species || "빈영상");
    const cnt0 = fin ? fin.count : (ai.species === "빈영상" ? 0 : ((ai.counts || {})[ai.species] || 1));
    let reps = [];
    DETAIL.open({
      id: v0.id, ctx: "보류함",
      sub: [v0.camera, v0.shot_at ? v0.shot_at.slice(0, 16).replace("T", " ") : null,
            v0.duration_sec ? Math.round(v0.duration_sec) + "초" : null].filter(Boolean).join(" · "),
      nav: { pos: `${i + 1} / ${H.items.length}`, label: ["이전 보류 영상", "다음 보류 영상"],
             prev: i > 0 ? () => openDetail(i - 1) : null, next: i < H.items.length - 1 ? () => openDetail(i + 1) : null },
      onShot: (r) => { v0.shot_at = r.shot_at; },                                   // 0927b #31: 촬영 일시 고침
      side: () => `<div class="sect hreq"><h4>보류 요청</h4>
          <div class="fm"><span>사유</span><b class="wn">${esc(h.reason_label || "")}</b></div>
          <div class="fm"><span>요청</span><b>${esc(h.requested_by || "")} · ${esc(mdhm(h.requested_at))}</b></div>
          ${h.memo ? `<div class="hmemo2">“${esc(h.memo)}”</div>` : ""}
          <div class="dt-reps"></div></div>
        <div class="sect"><h4>판정</h4>${DETAIL.spField(sp0, cnt0, fin)}${DETAIL.shotField(v0.shot_at)}
          <div class="fm"><span>AI 판정</span><b>${esc(ai.species || "빈영상")}${ai.species && ai.species !== "빈영상" ? ` ${nf((ai.counts || {})[ai.species] || 1)}` : ""}${ai.conf != null ? ` (${Math.round(ai.conf * 100)}%)` : ""}</b></div></div>
        <div class="sect last"><h4>처리</h4>
          <button type="button" class="btn primary wide" data-h="resolve">판정 확정</button>
          <button type="button" class="btn wide" data-h="reply">회신 남기기</button></div>`,
      bind: async (side, v, dapi) => {
        side.onclick = async (e) => {
          const b = e.target.closest("[data-h]"); if (!b) return;
          if (b.dataset.h === "reply") return reply(h, () => dapi.reload());                               // E-8
          if (b.dataset.h === "resolve") {                                                                 // E-7
            if (!(await DETAIL.warnSubs(dapi))) return;                                                    // 0927 #9
            const f = dapi.fields();
            b.disabled = true;
            try {
              const r = await api(`/api/holds/${h.id}/resolve`, { method: "POST",
                body: JSON.stringify({ items: [{ species: f.species, count: f.species === "빈영상" ? 0 : f.count, ...(f.sub !== undefined ? { sub: f.sub } : {}) }].concat(f.rest || []) }) });   // 0927: 박스 기준 둘째 줄부터
              ui.toast({ title: `${v.filename} 보류를 해제했습니다`, sub: `결과 확정: ${r.result || f.species}`, undo: r.undo_id });
              H.items.splice(i, 1);
              if (H.items.length) openDetail(Math.min(i, H.items.length - 1));
              else { DETAIL.close(); }
              if (document.querySelector(".hv")) viewHold();
              try { refreshShell(); } catch (err) {}
            } catch (err) { b.disabled = false; ui.error(err.message); }
          }
        };
        try {                                                   // 회신 목록(오래된 것부터)
          reps = await api(`/api/holds/${h.id}/replies`);
          const box = side.querySelector(".dt-reps");
          if (box && reps.length) box.innerHTML = reps.map((r) => `<div class="rep"><b>${esc(r.by || "")}</b> <span class="m sub">${esc(mdhm(r.at))}</span><div>${esc(r.body)}</div></div>`).join("");
        } catch (err) {}
      },
    });
  }
  H.openDetail = openDetail;
})();
