/* S6: AI 관리(관리자 = 개발자) — 0924 목업 SCREENS.ai 그대로: 탭 학습 후보(17) · 학습 실행(18) · 모델 버전 · 판독 기록
   + 관리자 도구(계정 · 기록 · 운영 · 시스템 · 0831 모델 등록 · 실행 · 가져오기 · 제출 후보)는 뒤쪽 탭으로 그대로.
   API: /api/ai/*(app/api_ai.py). 학습 · 검증 · 적용은 GPU 서버 화면(서버 모드)에서만.
   A-1 선정 · A-2 제외 · A-3 후보 카드 · A-6 사유 · A-7 상태 · A-8 학습 실행으로 · A-9 영상 · A-10 비슷한 장면 · A-11 종 수정 ·
   A-20 기반 모델 · A-21 교체 규칙 · A-22 검증 자료 · A-23 학습 · 검증 시작 · A-24 적용(N-9) · A-25 적용 안 함 ·
   A-26 학습한 종 보기 · A-27 이 버전으로 되돌리기 */
(function () {
  const esc = (s) => ui.esc(s == null ? "" : String(s));
  const nf = (n) => (n == null ? "—" : Number(n).toLocaleString("ko-KR"));
  const pct = (c) => (c == null ? "—" : Math.round(c * 100) + "%");
  const $v = () => document.getElementById("view");
  const REASON_COL = { wrong: "#B42318", unsure: "#B25E09", newsp: "#7C5CC4", fp: "#58695F", miss: "#1D4ED8" };
  const REASON_SUB = { wrong: "AI 판정 종 ≠ 작업자 확정 종", unsure: "확신 70% 미만인데 같은 종으로 확정", newsp: "확정 종이 학습한 종 목록에 없음",
                       fp: "작업자가 박스를 삭제함", miss: "작업자가 직접 박스를 그림" };
  const STATUS = [["pending", "대기"], ["selected", "선정"], ["excluded", "제외"], ["trained", "학습 완료"]];
  const TABS = [["cand", "학습 후보"], ["train", "학습 실행"], ["versions", "모델 버전"], ["runs", "판독 기록"]];
  const OLD = [["users", "계정"], ["audit", "기록"], ["maint", "운영"], ["system", "시스템"], ["models", "모델 등록(0831)"],
               ["start", "실행 · 가져오기"], ["vector", "제출 후보(0831)"]];
  const PER = 12;
  const A = (window.AI5 = { tab: "cand", status: "pending", reason: null, species: null, from: null, page: 0, cur: null,
                             sel: new Set(), base: null, perOld: null, poll: null });
  const md = (t) => (t ? t.slice(5, 10) : "");

  window.viewAI = async function (p) {
    p = p || {};
    const tab = [...TABS, ...OLD].some(([k]) => k === p.tab) ? p.tab : "cand";
    A.tab = tab;
    stopPoll();
    let ov;
    try { ov = await api("/api/ai/overview"); } catch (e) { ui.error(e.message); return; }
    A.ov = ov;
    const old = OLD.find(([k]) => k === tab);
    if (old) {                                        // 0831 관리자 도구 — 그 화면을 그대로 그리고 머리 · 탭만 얹는다
      const sub = { vector: viewVector, models: viewModels, start: viewStart, users: viewUsers, audit: viewAudit,
                    maint: viewMaint, system: viewSystem }[tab];
      await sub();
      $v().insertAdjacentHTML("afterbegin", `<div class="pg5 ai5 ai5-old">${headH()}</div>`);
      bindTabs();
      return;
    }
    $v().innerHTML = `<div class="pg5 ai5">${headH()}<div class="p5-body" id="ai5-body"><div class="placeholder">불러오는 중…</div></div></div>`;
    bindTabs();
    try {
      if (tab === "cand") await candPage();
      else if (tab === "train") await trainPage();
      else if (tab === "versions") verPage();
      else await runsPage();
    } catch (e) { ui.error(e.message); }
  };
  const body = () => document.getElementById("ai5-body");

  function headH() {
    const ov = A.ov, act = (ov.versions || []).find((v) => v.name === ov.active);
    return `<div class="p5-tbar"><h1>AI 관리</h1><span class="pill navy" style="font-size:10px">관리자 전용</span>
        <div class="right">${ov.available ? `<span class="sub">사용 중</span><b class="m" style="color:var(--ink)">AI ${esc(ov.active || "—")}</b>
          <span class="sub">· 학습한 종 ${nf(ov.classes)} · 학습 데이터 ${nf(ov.n_total)}장</span>` : '<span class="sub">학습 · 적용은 GPU 서버 화면에서</span>'}</div></div>
      <div class="p5-tabs">${TABS.map(([k, l]) => `<span class="${A.tab === k ? "on" : ""}" data-tab="${k}">${l}${k === "cand" && ov.pending ? ` <i class="tb">${nf(ov.pending)}</i>` : ""}</span>`).join("")}
        <span class="sep"></span>${OLD.map(([k, l]) => `<span class="old${A.tab === k ? " on" : ""}" data-tab="${k}">${l}</span>`).join("")}</div>`;
  }
  function bindTabs() {
    document.querySelectorAll(".ai5 .p5-tabs [data-tab]").forEach((t) => { t.onclick = () => navigate("ai", { tab: t.dataset.tab }); });
  }
  function stopPoll() { if (A.poll) { clearInterval(A.poll); A.poll = null; } }

  /* ================================================================ 17 학습 후보 */
  async function candPage() {
    const q = new URLSearchParams({ status: A.status, limit: PER, offset: A.page * PER });
    if (A.reason) q.set("reason", A.reason);
    if (A.species) q.set("species", A.species);
    if (A.from) q.set("from", A.from);
    const d = await api("/api/ai/candidates?" + q);
    if (A.page && !d.items.length && d.total) { A.page = Math.max(0, Math.ceil(d.total / PER) - 1); return candPage(); }
    A.list = d;
    if (!d.items.some((x) => x.id === A.cur)) A.cur = d.items[0] ? d.items[0].id : null;
    const cnt = (r) => ((d.counts[A.status] || {})[r || "all"]) || 0;
    const stl = STATUS.find((s) => s[0] === A.status)[1];
    const rows = [[null, "전체 " + stl, null]].concat(Object.entries(d.reasons).map(([k, l]) => [k, l, REASON_SUB[k]])).map(([k, l, s]) =>
      `<div class="rsrow${(A.reason || null) === k ? " on" : ""}" data-reason="${k || ""}"><i style="background:${k ? REASON_COL[k] : "var(--navy)"}"></i>
        <span class="rn">${esc(l)}${s ? `<small>${esc(s)}</small>` : ""}</span><b class="m">${nf(cnt(k))}</b></div>`).join("");
    const nsel = d.items.filter((x) => A.sel.has(x.id)).length;
    const cards = d.items.map((c) => `<div class="ccard${c.id === A.cur ? " on" : ""}${c.status === "excluded" ? " ex" : ""}" data-c="${c.id}">
        <div class="cim" style="background-image:url('/api/ai/candidates/${c.id}/image?crop=1')">
          <span class="pick${A.sel.has(c.id) ? " on" : ""}" data-pick="${c.id}">${A.sel.has(c.id) ? "✓" : ""}</span>
          <span class="rsn" style="background:${REASON_COL[c.reason]}">${esc(c.reason_label)}</span></div>
        <div class="cinfo"><div class="cl"><b>${esc(c.label_ko)}</b>${c.status !== "pending" ? `<span class="pill" style="margin-left:auto;font-size:9.5px;padding:0 6px">${esc(c.status_label)}</span>` : ""}</div>
          <div class="cs">${c.reason === "miss" ? "AI 미검출 · 작업자가 직접 표시" : (c.ai_species && c.ai_species !== c.label_ko ? `AI <s>${esc(c.ai_species)}</s> · ` : "AI ") + (c.ai_conf != null ? pct(c.ai_conf) + " 확신" : "")}</div>
          <div class="cs">${esc(c.camera || "카메라 미지정")} · ${esc(md(c.shot_at || c.created_at))}</div></div></div>`).join("")
      || '<div class="empty" style="grid-column:1/-1;padding:40px">후보가 없습니다.</div>';
    const pages = Math.max(1, Math.ceil(d.total / PER));
    const opt = (list, cur) => list.map(([k, l]) => `<option value="${esc(k)}"${k === cur ? " selected" : ""}>${esc(l)}</option>`).join("");
    const y = new Date().getFullYear(), m3 = (() => { const t = new Date(); t.setMonth(t.getMonth() - 3); return t.toISOString().slice(0, 10); })();
    body().innerHTML = `<div class="ai5-cand">
      <div class="card" style="display:flex;flex-direction:column"><div class="chead"><h3>수집 사유</h3><span class="sub">${esc(stl)}</span></div><div class="rslist">${rows}</div>
        <div class="cbody" style="border-top:1px solid var(--line);display:flex;flex-direction:column;gap:5px">
          <select class="sel a-st">${opt(STATUS.map(([k, l]) => [k, "상태: " + l]), A.status)}</select>
          <select class="sel a-sp">${opt([["", "종 전체"]].concat(d.species.map((s) => [s, s === "background" ? "배경 (오검출)" : s])), A.species || "")}</select>
          <select class="sel a-fr">${opt([["", "전체 기간"], [m3, "최근 3개월"], [`${y}-01-01`, "올해"]], A.from || "")}</select></div>
        <div class="cbody" style="margin-top:auto;border-top:1px solid var(--line);font-size:10.5px;color:var(--sub);line-height:1.5">이미 학습된 장면과 ${Math.round(d.dup_sim * 100)}% 이상 비슷한 <b style="color:var(--ink)">${nf(d.dup_excluded)}장</b>은 중복으로 자동 제외했습니다.</div></div>
      <div class="card" style="display:flex;flex-direction:column;min-height:0"><div class="chead"><h3>학습 후보</h3><div class="right"><span class="sub"><b class="m" style="color:var(--ink)">${nsel}</b>장 선택</span>
          <button type="button" class="btn tiny primary" data-bulk="selected"${nsel ? "" : " disabled"}>선정</button><button type="button" class="btn tiny" data-bulk="excluded"${nsel ? "" : " disabled"}>제외</button></div></div>
        <div class="cgrid">${cards}</div>
        <div class="cbody" style="border-top:1px solid var(--line);display:flex;align-items:center;gap:10px;font-size:11px"><span class="sub">선정 누적 <b class="m" style="color:var(--ink)">${nf(d.selected)}</b>장 → [학습 실행] 탭에서 학습</span>
          <span class="sub m" style="margin-left:auto">${d.total ? `${A.page * PER + 1}–${Math.min(d.total, (A.page + 1) * PER)}` : 0} / ${nf(d.total)}</span>
          <button type="button" class="btn tiny" data-pg="-1"${A.page ? "" : " disabled"}>이전</button><button type="button" class="btn tiny" data-pg="1"${A.page < pages - 1 ? "" : " disabled"}>다음</button>
          <button type="button" class="btn tiny go" data-tab2="train">학습 실행으로</button></div></div>
      <div class="card" style="display:flex;flex-direction:column;min-height:0" id="ai5-det"></div></div>`;
    const root = body();
    root.querySelector(".a-st").onchange = (e) => { A.status = e.target.value; A.page = 0; A.sel.clear(); candPage(); };
    root.querySelector(".a-sp").onchange = (e) => { A.species = e.target.value || null; A.page = 0; candPage(); };
    root.querySelector(".a-fr").onchange = (e) => { A.from = e.target.value || null; A.page = 0; candPage(); };
    root.onclick = async (e) => {
      const pk = e.target.closest("[data-pick]"), cd = e.target.closest("[data-c]"), rs = e.target.closest("[data-reason]"),
            bk = e.target.closest("[data-bulk]"), pg = e.target.closest("[data-pg]"), t2 = e.target.closest("[data-tab2]");
      if (pk) { const id = +pk.dataset.pick; A.sel.has(id) ? A.sel.delete(id) : A.sel.add(id); return candPage(); }
      if (cd) { A.cur = +cd.dataset.c; root.querySelectorAll(".ccard").forEach((x) => x.classList.toggle("on", x === cd)); return detail(); }
      if (rs) { A.reason = rs.dataset.reason || null; A.page = 0; return candPage(); }
      if (bk) return decide([...A.sel].filter((id) => d.items.some((x) => x.id === id)), bk.dataset.bulk);   // A-1 · A-2 여러 장
      if (pg) { A.page += +pg.dataset.pg; return candPage(); }
      if (t2) return navigate("ai", { tab: "train" });                                                    // A-8
    };
    detail();
  }

  async function decide(ids, status) {
    if (!ids.length) return;
    let r;
    try { r = await api("/api/ai/candidates/decide", { method: "POST", body: JSON.stringify({ ids, status }) }); }
    catch (e) { return ui.error(e.message); }
    ids.forEach((id) => A.sel.delete(id));
    const lab = { selected: "선정", excluded: "제외", pending: "대기로" }[status];
    ui.toast({ title: `${r.changed}장을 ${lab}했습니다`, sub: status === "selected" ? "다음 학습에 씁니다" : status === "excluded" ? "학습에 쓰지 않습니다" : "",
      acts: [{ label: "되돌리기", fn: async () => {
        const by = {}; r.prev.forEach((p) => (by[p.status] = by[p.status] || []).push(p.id));
        for (const [st, xs] of Object.entries(by)) await api("/api/ai/candidates/decide", { method: "POST", body: JSON.stringify({ ids: xs, status: st }) }).catch(() => {});
        if (document.querySelector(".ai5-cand")) candPage();
      } }] });
    await refreshHead();
    candPage();
  }
  async function refreshHead() {
    try { A.ov = await api("/api/ai/overview"); const t = document.querySelector('.ai5 .p5-tabs [data-tab="cand"] .tb'); if (t) t.textContent = nf(A.ov.pending); } catch (e) {}
  }

  async function detail() {
    const box = document.getElementById("ai5-det"); if (!box) return;
    const c = (A.list.items || []).find((x) => x.id === A.cur);
    if (!c) { box.innerHTML = '<div class="empty" style="padding:40px">후보를 고르세요.</div>'; return; }
    const b = c.bbox || {}, W = b.W || 1, H = b.H || 1;
    const who = [c.confirmed_by, md(c.confirmed_at)].filter(Boolean).join(" ");
    box.innerHTML = `<div class="chead"><h3>후보 상세</h3><span class="pill dg" style="font-size:9.5px;padding:0 6px">${esc(c.reason_label)}</span></div>
      <div class="cbody" style="padding:8px"><div class="cdframe"><img src="/api/ai/candidates/${c.id}/image" alt="">
          <i class="cbx" style="left:${(b.x / W * 100).toFixed(1)}%;top:${(b.y / H * 100).toFixed(1)}%;width:${(b.w / W * 100).toFixed(1)}%;height:${(b.h / H * 100).toFixed(1)}%"><b>${esc(c.label_ko)}</b></i></div>
        <div class="fm"><span>AI 판정</span><b>${c.reason === "miss" ? "미검출" : `${esc(c.ai_species || "—")} · ${pct(c.ai_conf)}`}</b></div>
        <div class="fm"><span>작업자 확정</span><b>${esc(c.label_ko)}${who ? " · " + esc(who) : ""}</b></div>
        <div class="fm"><span>영상</span><b class="lnk" data-a="video">${esc((c.filename || "").replace(/\.[^.]+$/, ""))} · F${(c.frame_idx || 0) + 1}</b></div>
        <div class="fm"><span>위치 · 주야</span><b>${esc(c.camera || "미지정")} · ${c.is_night ? "야간" : "주간"}</b></div>
        ${c.note ? `<div class="fm"><span>메모</span><b class="t">${esc(c.note)}</b></div>` : ""}</div>
      <div class="cbody" style="border-top:1px solid var(--line);padding:8px"><div class="eyeb" style="margin-bottom:5px">현재 학습 데이터 중 가장 비슷한 장면</div>
        <div class="nns" id="ai5-nn">${[0, 1, 2, 3, 4].map(() => '<div class="nn"><div class="nim"></div><b>…</b><span class="m"></span></div>').join("")}</div>
        <div class="sub" style="font-size:10.5px;margin-top:5px;line-height:1.45" id="ai5-why"></div></div>
      <div class="cbody" style="margin-top:auto;border-top:1px solid var(--line);display:flex;gap:5px">
        <button type="button" class="btn tiny primary" style="flex:1" data-d="selected"${c.status === "selected" || c.status === "trained" ? " disabled" : ""}>선정</button>
        <button type="button" class="btn tiny" style="flex:1" data-d="excluded"${c.status === "excluded" || c.status === "trained" ? " disabled" : ""}>제외</button>
        <button type="button" class="btn tiny" style="flex:1" data-a="fix"${c.status === "trained" ? " disabled" : ""}>종 수정</button></div>`;
    box.onclick = async (e) => {
      const dd = e.target.closest("[data-d]"), a = e.target.closest("[data-a]");
      if (dd) return decide([c.id], dd.dataset.d);
      if (!a) return;
      if (a.dataset.a === "video") return navigate("review", { id: c.video_id });                         // A-9
      if (a.dataset.a === "fix") return fixLabel(c);                                                      // A-11
    };
    const cid = c.id;
    try {                                                                                                  // A-10
      const nb = await api(`/api/ai/candidates/${cid}/neighbors`);
      if (A.cur !== cid || !document.getElementById("ai5-nn")) return;
      document.getElementById("ai5-nn").innerHTML = nb.items.map((x) => `<div class="nn"><div class="nim"${x.img ? ` style="background-image:url('${esc(x.img)}')"` : ""}>${x.img ? "" : "<i>학습 장면</i>"}</div>
        <b>${esc(x.label_ko)}</b><span class="m">유사 ${Math.min(100, Math.round(x.sim * 100))}%</span></div>`).join("");
      const same = nb.items.filter((x) => x.label_ko === c.ai_species).length;
      document.getElementById("ai5-why").textContent =
        c.reason === "wrong" ? `비슷한 장면 ${nb.items.length}장 중 ${same}장이 ${c.ai_species}로 학습돼 있어 ${c.ai_species}로 판정됐습니다. 이 장면을 넣으면 교정 효과가 큽니다.`
        : c.reason === "unsure" ? "비슷한 장면이 같은 종이지만 확신이 낮았습니다. 이 장면을 넣으면 확신이 올라갑니다."
        : c.reason === "newsp" ? `학습한 종 목록에 없는 종입니다. ${A.ov.new_min || 20}장 이상 모인 뒤 학습하기를 권장합니다.`
        : c.reason === "fp" ? `배경을 ${c.ai_species || "동물"}로 잘못 잡은 장면입니다. 배경으로 넣으면 오검출이 줄어듭니다.`
        : "AI가 놓친 개체를 작업자가 직접 표시했습니다. 넣으면 비슷한 장면을 더 잘 찾습니다.";
    } catch (e) {
      const w = document.getElementById("ai5-why"); if (w) w.textContent = e.message;
    }
  }

  async function fixLabel(c) {
    const L = await DETAIL.species();
    const opts = L.mam.concat(L.bird, L.other).filter((n) => n !== c.label).map((n) => ({ value: n, label: n }))
      .concat(c.label !== "background" ? [{ value: "background", label: "배경 (오검출)" }] : []);
    const r = await ui.choose({ title: "확정 종 고치기", text: `${c.label_ko} → ? · 조사기록에도 반영됩니다`, options: opts, w: 560 });
    if (!r || !r.value) return;
    try {
      const x = await api(`/api/ai/candidates/${c.id}/label`, { method: "POST", body: JSON.stringify({ species: r.value }) });
      ui.toast({ title: "확정 종을 고쳤습니다", sub: `${c.label_ko} → ${r.value === "background" ? "배경" : r.value} · 조사기록에도 반영`, undo: x.undo_id || undefined });
    } catch (e) { return ui.error(e.message); }
    candPage();
  }

  /* ================================================================ 18 학습 실행 */
  async function trainPage() {
    const ov = A.ov;
    if (!ov.available || !ov.status.ready) {
      body().innerHTML = `<div class="card"><div class="empty" style="padding:60px">${ov.available ? "GPU 서버가 모델을 불러오는 중입니다 — 잠시 뒤 다시 여세요." : "학습 · 검증 · 적용은 GPU 서버 화면(서버 모드)에서만 합니다."}</div></div>${verTableH()}`;
      bindVer(); return;
    }
    const bases = ov.versions.filter((v) => v.status !== "candidate");
    A.base = A.base && bases.some((v) => v.name === A.base) ? A.base : ov.active;
    A.perOld = A.perOld || ov.per_old || 2;
    const [pl, tk] = await Promise.all([api(`/api/ai/plan?base=${encodeURIComponent(A.base)}&per_old=${A.perOld}`), api("/api/ai/task")]);
    const task = tk.task;
    const cand = ov.versions.filter((v) => v.status === "candidate").slice(-1)[0] || null;
    const running = task && !task.done;
    const rep = (task && task.done && task.result && task.result.report) || (cand && cand.report) || null;
    const newName = (task && task.version) || (cand && cand.name) || null;
    const few = pl.rows.filter((r) => r.few);
    const spRows = pl.rows.map((r) => `<tr${r.new ? ' class="alert"' : ""}><td><b style="color:var(--ink)">${esc(r.name)}</b>${r.new ? ' <span class="pill" style="font-size:9px;padding:0 5px;color:#7C5CC4;border-color:#CFC3EC">신규 종</span>' : ""}</td>
        <td class="num">${nf(r.current)}</td><td class="num" style="color:var(--ok)">+${nf(r.added)}</td><td class="num" style="color:var(--sub)">${r.removed ? "−" + nf(r.removed) : "—"}</td><td class="num" style="font-weight:600;color:var(--ink)">${nf(r.after)}</td></tr>`).join("")
      || '<tr><td colspan="5" class="empty" style="padding:20px">선정한 후보가 없습니다 — [학습 후보]에서 선정하세요.</td></tr>';
    const evRows = rep ? rep.rows.map((r) => { const col = r.diff == null ? "#7C5CC4" : r.diff < rep.warn ? "var(--danger)" : r.diff < 0 ? "var(--warn)" : "var(--ok)";
        return `<tr><td>${esc(r.name)}</td><td class="num">${r.base == null ? "—" : r.base.toFixed(1) + "%"}</td><td class="num" style="font-weight:600;color:var(--ink)">${r.cand == null ? "—" : r.cand.toFixed(1) + "%"}</td>
          <td class="num" style="color:${col};font-weight:600">${r.diff == null ? "신규" : (r.diff > 0 ? "+" : r.diff < 0 ? "−" : "") + Math.abs(r.diff).toFixed(1)}</td></tr>`; }).join("")
      : `<tr><td colspan="4" class="empty" style="padding:20px">${running ? "검증 중…" : "학습 · 검증을 시작하면 채워집니다."}</td></tr>`;
    const prog = task ? (task.total ? task.progress / task.total : task.done ? 1 : 0) : 0;
    const applied = cand == null && task && task.done && !task.error && task.result && ov.active === task.result.version;
    body().innerHTML = `<div class="ai5-train">
      <div class="card"><div class="chead"><h3>① 학습 구성</h3><span class="sub">선정된 후보 ${nf(pl.selected)}장</span></div>
        <div class="cbody" style="padding:8px 10px 4px"><div class="field"><label>기반 모델</label><select class="sel a-base">${bases.map((v) => `<option value="${esc(v.name)}"${v.name === A.base ? " selected" : ""}>AI ${esc(v.name)}</option>`).join("")}</select></div>
          <div class="field"><label>교체 규칙</label><select class="sel a-rule">${[1, 2, 3, 4].map((n) => `<option value="${n}"${n === +A.perOld ? " selected" : ""}>새 장면 ${n}장당 오래된 장면 1장 제거</option>`).join("")}</select></div></div>
        <table class="t" style="font-size:11.5px"><tr><th>종</th><th style="text-align:right">현재</th><th style="text-align:right">추가</th><th style="text-align:right">제거</th><th style="text-align:right">학습 후</th></tr>${spRows}</table>
        ${few.length ? `<div class="setnote warn">${few.map((r) => esc(r.name)).join(" · ")}는 ${few.map((r) => r.added).join(" · ")}장뿐입니다. 신규 종은 ${pl.new_min}장 이상 모인 뒤 학습하기를 권장합니다 (적용은 가능).</div>` : ""}</div>
      <div class="card"><div class="chead"><h3>② 검증</h3></div><div class="cbody" style="padding:8px 10px">
          <div class="fm"><span>검증 자료</span><b class="t">확정 개체 ${nf(rep ? rep.n : ov.eval_n)}장 (학습 미사용)</b></div>
          <div class="prog" style="margin:6px 0 3px"><i class="s1" style="width:${(prog * 100).toFixed(1)}%"></i></div>
          <div class="sub m" style="font-size:10px">${task ? (task.error ? `실패: ${esc(task.error)}` : running ? `${esc(task.stage_label)} ${nf(task.progress)}/${nf(task.total)}` : `끝 · ${esc((task.finished_at || "").replace("T", " ").slice(5, 16))}`) : cand ? `후보 ${esc(cand.name)} · ${esc((cand.created_at || "").slice(5, 16))}` : "아직 실행하지 않았습니다"}</div></div>
        <table class="t" style="font-size:11.5px"><tr><th>종</th><th style="text-align:right">${esc(rep ? rep.base : A.base)} (현재)</th><th style="text-align:right">${esc(newName || "후보")} (후보)</th><th style="text-align:right">변화</th></tr>${evRows}</table>
        <div class="cbody" style="border-top:1px solid var(--line);display:flex;align-items:baseline;gap:8px"><span class="eyeb">전체 정답률</span>
          <b class="m" style="font-size:18px;color:var(--ink)">${rep && rep.acc_base != null ? rep.acc_base.toFixed(1) + "%" : "—"} → ${rep && rep.acc_cand != null ? rep.acc_cand.toFixed(1) + "%" : running ? "…" : "—"}</b>
          ${rep && rep.acc_diff != null ? `<span class="m" style="color:${rep.acc_diff >= 0 ? "var(--ok)" : "var(--danger)"};font-weight:600">${rep.acc_diff >= 0 ? "▲" : "▼"} ${Math.abs(rep.acc_diff).toFixed(1)}</span>` : ""}</div></div>
      <div class="card" style="display:flex;flex-direction:column"><div class="chead"><h3>③ 적용</h3></div><div class="cbody" style="display:flex;flex-direction:column;gap:7px;flex:1">
          <button type="button" class="btn" style="width:100%" data-a="run"${running || !pl.selected ? " disabled" : ""}>${running ? "학습 · 검증 중…" : cand || (task && task.done) ? "학습 · 검증 다시 실행" : "학습 · 검증 시작"}</button>
          <div class="tiles" style="grid-template-columns:1fr"><div class="tile"><div class="k"><span class="kt">새 버전</span></div><div class="v">${esc(newName || nextName())}</div><div class="d">${cand ? "후보 · 적용 전" : applied ? "적용됨 · 사용 중" : "자동 부여 · 기존 버전은 그대로 보존"}</div></div></div>
          <div class="sub" style="font-size:10.5px;line-height:1.5">${rep ? (rep.drops.length ? `<b style="color:var(--danger)">${esc(rep.drops.join(" · "))}</b> 정답률이 ${Math.abs(rep.warn)}%p 넘게 떨어졌습니다. 적용 전에 확인하세요.` : rep.worst && rep.worst.diff < 0 ? `${esc(rep.worst.name)} −${Math.abs(rep.worst.diff).toFixed(1)}은 허용 범위(${rep.warn.toFixed(1)}) 안입니다.` : "정답률이 떨어진 종이 없습니다.") : "정답률이 떨어진 종이 있으면 적용 전에 표시됩니다."}</div>
          <button type="button" class="btn primary" style="width:100%;margin-top:auto" data-a="apply"${cand && !running ? "" : " disabled"}>${cand ? `${esc(cand.name)} 적용` : applied ? `${esc(task.result.version)} 적용됨` : "적용"}</button>
          <button type="button" class="btn ghost" style="width:100%" data-a="discard"${cand && !running ? "" : " disabled"}>적용 안 함</button></div></div></div>
      ${verTableH()}`;
    const root = body();
    root.querySelector(".a-base").onchange = (e) => { A.base = e.target.value; trainPage(); };                // A-20
    root.querySelector(".a-rule").onchange = (e) => { A.perOld = +e.target.value; trainPage(); };             // A-21
    root.querySelector(".ai5-train").onclick = async (e) => {
      const a = e.target.closest("[data-a]"); if (!a || a.disabled) return;
      if (a.dataset.a === "run") {                                                                            // A-23
        try { await api("/api/ai/train", { method: "POST", body: JSON.stringify({ base: A.base, per_old: A.perOld }) }); }
        catch (err) { return ui.error(err.message); }
        ui.toast({ tone: "info", icon: "i", title: "학습 · 검증을 시작했습니다", sub: "GPU 서버에서 돌고 있습니다 — 이 화면을 떠나도 계속됩니다" });
        return trainPage();
      }
      if (a.dataset.a === "apply") {                                                                          // A-24 · N-9
        const worst = rep && rep.worst;
        const ok = await ui.confirm({ icon: "✦", title: `${cand.name}을 적용할까요?`, ok: `${cand.name} 적용`,
          html: `<div class="dlg-kv one"><span>검증 정답률</span><b>${rep && rep.acc_base != null ? `${rep.acc_base.toFixed(1)}% → ${rep.acc_cand.toFixed(1)}%` : "검증 없음"}</b>
            <span>가장 많이 내린 종</span><b>${worst && worst.diff < 0 ? `${esc(worst.name)} −${Math.abs(worst.diff).toFixed(1)}%p` : "없음"}</b></div>
            <p>다음 판독부터 적용됩니다. 끝난 판독 결과는 바뀌지 않고, 모델 버전 표에서 언제든 되돌릴 수 있습니다.</p>` });
        if (!ok) return;
        try {
          const r = await api(`/api/ai/versions/${encodeURIComponent(cand.name)}/apply`, { method: "POST" });
          ui.toast({ title: `AI ${cand.name}을 적용했습니다`, sub: `다음 판독부터 씁니다 · 학습 완료 ${nf(r.trained)}장`,
            acts: [{ label: "되돌리기", fn: () => revert(r.previous, true) }] });
        } catch (err) { return ui.error(err.message); }
        return viewAI({ tab: "train" });
      }
      if (a.dataset.a === "discard") {                                                                        // A-25
        if (!await ui.confirm({ tone: "warn", title: `${cand.name}을 적용하지 않을까요?`, ok: "적용 안 함", text: "후보 버전을 지웁니다. 선정한 후보는 그대로 남습니다." })) return;
        try { await api(`/api/ai/versions/${encodeURIComponent(cand.name)}`, { method: "DELETE" }); ui.toast({ tone: "info", icon: "i", title: "적용하지 않았습니다", sub: "선정 상태는 유지합니다" }); }
        catch (err) { return ui.error(err.message); }
        return viewAI({ tab: "train" });
      }
    };
    bindVer();
    if (running) {
      A.poll = setInterval(async () => {
        if (!document.querySelector(".ai5-train")) return stopPoll();
        let t; try { t = (await api("/api/ai/task")).task; } catch (e) { return; }
        if (!t || t.done) { stopPoll(); if (t && t.error) ui.error("학습 · 검증 실패: " + t.error); else ui.toast({ title: "학습 · 검증이 끝났습니다", sub: t && t.result && t.result.report ? `전체 정답률 ${t.result.report.acc_base}% → ${t.result.report.acc_cand}%` : "" }); return viewAI({ tab: "train" }); }
        const p = t.total ? t.progress / t.total : 0, bar = document.querySelector(".ai5-train .prog i"), tx = document.querySelector(".ai5-train .prog + .sub");
        if (bar) bar.style.width = (p * 100).toFixed(1) + "%";
        if (tx) tx.textContent = `${t.stage_label} ${nf(t.progress)}/${nf(t.total)}`;
      }, 1000);
    }
  }
  function nextName() {
    const ks = (A.ov.versions || []).map((v) => /^v(\d+)\.(\d+)$/.exec(v.name)).filter(Boolean).map((m) => [+m[1], +m[2]]).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    const l = ks[ks.length - 1]; return l ? `v${l[0]}.${l[1] + 1}` : "v1.0";
  }

  /* ---------------------------------------------------------------- 모델 버전 */
  function verTableH() {
    const vs = (A.ov.versions || []).slice().reverse();
    const rows = vs.map((m) => {
      const use = m.name === A.ov.active, cand = m.status === "candidate";
      return `<tr><td class="mono"><b style="color:var(--ink)">${esc(m.name)}</b></td><td class="mono">${esc((m.created_at || "").slice(0, 10))}</td>
        <td class="num">${m.base ? "+" + nf(m.added) + (m.removed ? ` / −${nf(m.removed)}` : "") : "최초 배포"}</td><td class="num">${nf(m.n_total)}</td>
        <td class="num">${m.report && m.report.acc_cand != null ? m.report.acc_cand.toFixed(1) + "%" : m.eval && m.eval.acc != null ? m.eval.acc.toFixed(1) + "%" : "—"}</td>
        <td>${use ? '<span class="pill ok">사용 중</span>' : cand ? '<span class="pill warn">후보</span>' : '<span class="pill">예전 것</span>'}</td>
        <td style="text-align:right">${use || cand || !A.ov.available ? "" : `<button type="button" class="btn tiny" data-rev="${esc(m.name)}">이 버전으로 되돌리기</button>`}</td></tr>`;
    }).join("") || '<tr><td colspan="7" class="empty" style="padding:20px">GPU 서버 화면에서 보입니다.</td></tr>';
    return `<div class="card ai5-ver" style="flex:1;min-height:0"><div class="chead"><h3>모델 버전</h3><div class="right">${A.ov.available ? '<button type="button" class="btn tiny" data-a="species">학습한 종 보기</button>' : ""}</div></div>
      <table class="t"><tr><th>버전</th><th>만든 날</th><th style="text-align:right">추가 장면</th><th style="text-align:right">학습 데이터</th><th style="text-align:right">검증 정답률</th><th>상태</th><th style="text-align:right"></th></tr>${rows}</table></div>`;
  }
  function verPage() { body().innerHTML = verTableH(); bindVer(); }
  function bindVer() {
    const t = document.querySelector(".ai5-ver"); if (!t) return;
    t.onclick = async (e) => {
      const r = e.target.closest("[data-rev]"), a = e.target.closest('[data-a="species"]');
      if (r) return revert(r.dataset.rev);                                                                  // A-27
      if (a) return speciesDlg();                                                                           // A-26
    };
  }
  async function revert(name, quiet) {
    if (!name) return;
    if (!quiet && !await ui.confirm({ tone: "warn", icon: "!", title: `${name}로 되돌릴까요?`, ok: "되돌리기", text: `판독에 쓰는 모델을 ${name}로 바꿉니다. 어떤 버전도 지워지지 않습니다.` })) return;
    try { const r = await api(`/api/ai/versions/${encodeURIComponent(name)}/revert`, { method: "POST" }); ui.toast({ title: `AI ${name}로 되돌렸습니다`, acts: r.previous ? [{ label: "되돌리기", fn: () => revert(r.previous, true) }] : [] }); }
    catch (e) { return ui.error(e.message); }
    viewAI({ tab: A.tab });
  }
  async function speciesDlg() {
    let d; try { d = await api("/api/ai/versions/active/species"); } catch (e) { return ui.error(e.message); }
    await ui.dialog({ icon: "✦", title: `AI ${d.version}가 학습한 종 (${d.rows.filter((r) => r.code !== "background").length})`, w: 480,
      html: `<ul class="dlg-l cols2">${d.rows.map((r) => `<li><b>${esc(r.name)}</b> <span class="m sub">${esc(r.code)}</span> — ${nf(r.n)}장</li>`).join("")}</ul><p class="sub">학습 데이터 ${nf(d.n_total)}장</p>`,
      buttons: [{ label: "닫기", primary: true, value: true }] });
  }

  /* ---------------------------------------------------------------- 판독 기록 */
  async function runsPage() {
    const d = await api("/api/ai/runs");
    const st = { done: '<span class="pill ok">완료</span>', stopped: '<span class="pill warn">중지</span>', error: '<span class="pill warn">오류</span>' };
    body().innerHTML = `<div class="card" style="flex:1;min-height:0;display:flex;flex-direction:column"><div class="chead"><h3>판독 기록</h3><span class="sub">업로드 하나 = 판독 한 번</span></div>
      <div style="overflow:auto;flex:1"><table class="t"><tr><th>시작</th><th>카메라</th><th style="text-align:right">편수</th><th>촬영 기간</th><th>모델</th><th>상태</th></tr>
      ${d.items.map((u) => `<tr><td class="mono">${esc((u.created_at || "").replace("T", " ").slice(0, 16))}</td><td>${esc(u.cameras.join(" · ") || "—")}</td><td class="num">${nf(u.n)}</td>
        <td class="mono">${u.from ? `${md(u.from)} ~ ${md(u.to)}` : "—"}</td><td>${u.versions.length ? "AI " + esc(u.versions.join(" · ")) : "—"}</td><td>${st[u.status] || '<span class="pill">진행 중</span>'}</td></tr>`).join("")
        || '<tr><td colspan="6" class="empty" style="padding:30px">판독 기록이 없습니다.</td></tr>'}</table></div></div>`;
  }
})();
