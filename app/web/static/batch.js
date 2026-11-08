/* S5c: 06 자동 처리 창 · 06-1 자동 처리 완료(결과 검수 여부) — 0924 목업 screenReviewBatch · screenBatchDone.
   API(S4): GET /api/review/auto-preview · POST /api/review/auto-confirm · POST /api/batches/{id}/undo(ui.undo)
   · GET /api/videos?batch_id=… (06-1 종별 수). 부르는 곳: 작업 [N편 자동 처리](W-9) · 판독 완료 카드(W-54).
   BATCH.open({upload_id, from, to, camera}) — 범위를 주면 그 안에서만.
   0927 #7: 확정 전에 AI 판정이 상위 분류군(맹금류 · 오리과 …)인 영상은 세부 종을 한 편씩 고른다
   (auto-preview groups=1 → 「세부 종 고르기」 창 → auto-confirm subs). #6: 끝난 뒤 「빠르게 훑어볼까요?」
   0927b(사용자 17:54): 썸네일 한 줄 4장 · 한 번에 8장씩(더보기) · 다음 8장을 미리 받아 둠 · 세부 종 고르기 = 상세 창처럼 프레임 재생 ·
   박스 고치기(종 · 삭제 · 그 개체 세부 종) — 박스를 고친 영상은 박스 기준 결과로 확정(auto-confirm items) */
(function () {
  const B = (window.BATCH = {});
  const nf = (n) => Number(n || 0).toLocaleString("ko-KR");
  const esc = (s) => ui.esc(s == null ? "" : String(s));
  const pct = (c) => (c == null ? "—" : Math.round(c * 100) + "%");
  const PAGE = 8;                       // 0927b: 한 번에 8장(한 줄 4장 × 2줄)
  let S = null;                         // 창 상태

  function qs(extra) {
    const p = new URLSearchParams();
    p.set("min_conf", (S.min / 100).toFixed(2));
    p.set("include_empty", S.empty ? 1 : 0);
    p.set("include_mammal", S.mammal ? 1 : 0);
    for (const k of ["upload_id", "from", "to", "camera"]) if (S.scope[k] != null && S.scope[k] !== "") p.set(k, S.scope[k]);
    for (const k in extra || {}) p.set(k, extra[k]);
    return p.toString();
  }

  B.open = async function (scope) {
    S = { scope: scope || {}, min: 70, empty: true, mammal: false, items: [], total: 0, comp: {}, pending: 0, off: new Set(), busy: false };
    const wrap = document.createElement("div");
    wrap.className = "bt-ovwrap";
    wrap.innerHTML = '<div class="btm" role="dialog" aria-modal="true"><div class="placeholder">불러오는 중…</div></div>';
    document.body.appendChild(wrap);
    wrap.addEventListener("click", onClick);
    wrap.addEventListener("input", onInput);
    wrap.addEventListener("change", onChange);
    document.addEventListener("keydown", onKey, true);
    await load(true);
  };

  function close() {
    const w = document.querySelector(".bt-ovwrap"); if (w) w.remove();
    document.removeEventListener("keydown", onKey, true);
    S = null;
  }
  B.close = close;
  function onKey(e) {
    if (!S || document.querySelector(".ui-dlgwrap, .bt-ss, .dt-ovwrap")) return;
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
  }

  async function load(reset) {
    if (!S) return;
    const off = reset ? 0 : S.items.length;
    const key = qs({ limit: PAGE, offset: off });
    const pre = !reset && S.next && S.next.key === key ? S.next.p : null;     // 0927b: 미리 받아 둔 다음 8장
    S.next = null;
    let r;
    try { r = await (pre ? pre.catch(() => api("/api/review/auto-preview?" + key)) : api("/api/review/auto-preview?" + key)); }
    catch (e) { ui.error(e.message); return; }
    if (!S || qs({ limit: PAGE, offset: off }) !== key) return;               // 그 사이 조건이 바뀌었으면 버림
    S.total = r.total; S.comp = r.composition || {}; S.pending = r.pending;
    S.items = reset ? r.items : S.items.concat(r.items);
    render();
    prefetch();
  }
  /* 0927b: [더보기]를 누르기 전에 다음 8장 목록과 썸네일을 미리 받아 둔다(누르면 곧바로) */
  function prefetch() {
    if (!S || S.items.length >= S.total) return;
    const key = qs({ limit: PAGE, offset: S.items.length });
    const p = api("/api/review/auto-preview?" + key);
    S.next = { key, p };
    p.then((r) => (r.items || []).forEach((it) => (it.thumbs || []).forEach((t) => { if (t.url) { const im = new Image(); im.src = t.url; } })))
      .catch(() => { if (S && S.next && S.next.p === p) S.next = null; });
  }

  const chosen = () => Math.max(0, S.total - [...S.off].length);

  function tileH(k, v, u) {
    return `<div class="tile"><div class="k"><span class="kt">${k}</span></div><div class="v"><b class="m">${v}</b><u>${u}</u></div></div>`;
  }

  /* 한 영상 = 종마다 썸네일 한 칸(K-5). 한 칸이라도 빼면 영상 전체가 빠진다 */
  function cardsH(it) {
    const th = (it.thumbs && it.thumbs.length) ? it.thumbs : [{ species: (it.species || ["빈영상"])[0], url: null, boxes: [], ai_count: null, ai_conf: it.ai && it.ai.conf }];
    const off = S.off.has(it.id);
    return th.map((t, k) => {
      const empty = t.species === "빈영상";
      const boxes = (t.boxes || []).map((b) => `<i class="bb" style="left:${(b.x * 100).toFixed(1)}%;top:${(b.y * 100).toFixed(1)}%;width:${(b.w * 100).toFixed(1)}%;height:${(b.h * 100).toFixed(1)}%"></i>`).join("");
      const cnt = empty ? "" : `<span class="ct">${nf(t.ai_count || (it.ai && it.ai.counts && it.ai.counts[t.species]) || 1)}</span>`;
      const low = !empty && t.ai_conf != null && t.ai_conf < 0.7;
      return `<div class="scard auto${off ? " off" : ""}" data-v="${it.id}" title="${esc(it.filename)}${it.camera ? " · " + esc(it.camera) : ""}">
        <div class="im">${t.url ? `<img loading="lazy" src="${esc(t.url)}" alt="">` : '<div class="noim"></div>'}${boxes}
          <span class="pick${off ? "" : " on"}" data-a="pick" data-v="${it.id}">${off ? "" : "✓"}</span>
          ${th.length > 1 ? `<span class="fr">${esc(it.filename.replace(/\.[^.]+$/, ""))} · ${k + 1}/${th.length}</span>` : ""}
          ${it.shot_at ? `<span class="ts">${esc(it.shot_at.slice(5, 16).replace("T", " "))}</span>` : ""}</div>
        <div class="rs"><span class="sp">${esc(t.species)}</span>${cnt}${it.protected ? '<span class="prot">※</span>' : ""}
          <span class="cf${low ? " lo" : ""}">${empty ? "—" : pct(t.ai_conf != null ? t.ai_conf : it.ai && it.ai.conf)}</span></div></div>`;
    }).join("");
  }

  function render() {
    const w = document.querySelector(".bt-ovwrap .btm"); if (!w || !S) return;
    const c = S.comp, n = chosen();
    const birds = (c.bird || 0) + (c.other || 0);
    const share = S.pending ? Math.round(S.total / S.pending * 100) : 0;
    const more = S.items.length < S.total;
    const sc = w.querySelector(".mb") ? w.querySelector(".mb").scrollTop : 0;
    w.innerHTML = `<div class="mh"><h2>자동 처리</h2><button type="button" class="x" data-a="close" title="닫기(Esc)">×</button></div>
      <div class="mb">
        <div class="bopt">
          <span class="ol">최소 AI 확신</span>
          <input type="range" class="brng" min="50" max="95" step="5" value="${S.min}" aria-label="최소 AI 확신"><b class="m">${S.min}%</b>
          <span class="ol" style="margin-left:14px">빈영상</span>
          <span class="vseg" data-seg="empty"><span data-v="0" class="${S.empty ? "" : "on"}">미포함</span><span data-v="1" class="${S.empty ? "on" : ""}">포함</span></span>
          <span class="ol" style="margin-left:14px">포유류</span>
          <span class="vseg" data-seg="mammal"><span data-v="0" class="${S.mammal ? "" : "on"}">미포함</span><span data-v="1" class="${S.mammal ? "on" : ""}">포함</span></span>
        </div>
        <div class="tiles" style="grid-template-columns:repeat(${S.mammal ? 4 : 3},1fr);margin:10px 0">
          ${tileH("조류 확정", nf(birds), "편")}${tileH("빈영상 확정", nf(c.empty), "편")}${S.mammal ? tileH("포유류 확정", nf(c.mammal), "편") : ""}
          ${tileH("자동 확정 대상", nf(S.total), `편 (미검수 ${nf(S.pending)}편 중 ${share}%)`)}
        </div>
        <div class="bph"><span class="eyeb">대상 미리보기</span>
          <div class="right"><span class="sub">AI 확신 낮은 것부터</span>${S.off.size ? '<span class="linkb" data-a="all">전체 선택</span>' : ""}</div></div>
        ${S.total ? `<div class="bgrid">${S.items.map(cardsH).join("")}</div>` : '<div class="wk-empty">조건에 맞는 미검수 영상이 없습니다.</div>'}
        ${more ? `<div class="bmore"><button type="button" class="btn" data-a="more">▾ 더보기</button><span class="sub">${nf(S.items.length)} / ${nf(S.total)}편</span></div>` : ""}
      </div>
      <div class="mf"><span class="fsum">자동 확정 <b class="m">${nf(n)}</b>편 / 제외 <b class="m">${nf(S.off.size)}</b>편</span>
        <span class="sub">실행 후 Ctrl+Z 로 되돌릴 수 있습니다.</span>
        <span style="margin-left:auto"></span>
        <button type="button" class="btn" data-a="close">취소</button>
        <button type="button" class="btn primary" data-a="run"${n && !S.busy ? "" : " disabled"}>${nf(n)}편 자동 확정</button></div>`;
    const mb = w.querySelector(".mb"); if (mb) mb.scrollTop = sc;
    w.querySelectorAll("img").forEach((im) => { im.onerror = () => { im.replaceWith(Object.assign(document.createElement("div"), { className: "noim" })); }; });
  }

  let tmr = null;
  function onInput(e) {
    if (!e.target.classList.contains("brng")) return;
    S.min = +e.target.value;
    const b = e.target.nextElementSibling; if (b) b.textContent = S.min + "%";
    clearTimeout(tmr); tmr = setTimeout(() => load(true), 250);           // K-11: 조정하면 목록이 곧바로 갱신
  }
  function onChange() {}

  async function onClick(e) {
    if (!S) return;
    if (e.target.classList.contains("bt-ovwrap")) return;
    const seg = e.target.closest(".vseg [data-v]");
    if (seg) {
      const k = seg.parentNode.dataset.seg, v = seg.dataset.v === "1";
      if (S[k] !== v) { S[k] = v; await load(true); }                      // K-12 · K-14
      return;
    }
    const t = e.target.closest("[data-a]");
    const card = e.target.closest(".scard");
    const a = t ? t.dataset.a : (card ? "pick" : null);
    if (!a) return;
    if (a === "close") return close();
    if (a === "more") return load(false);                                  // K-17
    if (a === "all") { S.off.clear(); return render(); }                   // K-16
    if (a === "pick") {                                                    // K-5
      const id = +(t ? t.dataset.v : card.dataset.v);
      if (S.off.has(id)) S.off.delete(id); else S.off.add(id);
      return render();
    }
    if (a === "run") return run();                                        // K-19
  }

  async function run() {
    const n = chosen();
    if (!n || S.busy) return;
    const c = S.comp;
    const gq = qs({ limit: 1, offset: 0, groups: 1 });
    const gP = api("/api/review/auto-preview?" + gq); gP.catch(() => {});   // 0927b: 세부 종 고를 영상 목록은 묻는 동안 미리 받는다
    const ok = await ui.confirm({ icon: "✓", title: `${nf(n)}편을 자동 확정할까요?`, ok: `${nf(n)}편 확정`,         // N-1
      html: `<div class="dlg-kv"><span>조류</span><b>${nf((c.bird || 0) + (c.other || 0))}</b><span>빈영상</span><b>${nf(c.empty)}</b>` +
        `<span>포유류</span><b>${S.mammal ? nf(c.mammal) : "미포함"}</b><span>제외</span><b>${nf(S.off.size)}</b></div>` +
        `<p>최소 확신 ${S.min}% · AI 판정 그대로 확정합니다. 확정 후 결과 일람에서 다시 볼 수 있고, <b>Ctrl+Z</b>로 되돌릴 수 있습니다.</p>` });
    if (!ok || !S) return;
    let subs = {}, items = null;
    try {                                                                // #7: 세부 종 한 편씩
      const g = await (qs({ limit: 1, offset: 0, groups: 1 }) === gq ? gP : api("/api/review/auto-preview?" + qs({ limit: 1, offset: 0, groups: 1 })));
      const q = [];
      (g.group_items || []).filter((it) => !S.off.has(it.id)).forEach((it) => (it.groups || []).forEach((x) => q.push({ it, sp: x.species, ct: x.count })));
      if (q.length) {
        const r = await subSeq(q, n); if (r === null || !S) return;
        subs = r.subs; items = r.items;                                  // 0927b: items = 박스를 고친 영상의 박스 기준 결과
      }
    } catch (e) { ui.error(e.message); return; }
    S.busy = true; render();
    const body = { min_conf: S.min / 100, include_empty: S.empty, include_mammal: S.mammal, exclude_ids: [...S.off], subs };
    if (items && Object.keys(items).length) body.items = items;
    const sc = S.scope;
    if (sc.upload_id) body.upload_id = +sc.upload_id;
    if (sc.from) body.date_from = sc.from;
    if (sc.to) body.date_to = sc.to;
    if (sc.camera) body.camera = String(sc.camera);
    let r;
    try { r = await api("/api/review/auto-confirm", { method: "POST", body: JSON.stringify(body) }); }
    catch (e) { S.busy = false; render(); ui.error(e.message); return; }
    close();
    if (window.WORK && WORK.refresh) try { WORK.refresh(true); } catch (e) {}
    if (document.getElementById("wk2") && window.viewWork) window.viewWork();
    done(r);
  }

  /* 06-1: 방금 확정한 묶음을 지금 검수할지 */
  async function done(r) {
    let per = r.per || null;                                              // 0927b: 서버가 종별 수를 함께 준다(목록을 다시 받지 않음)
    if (!per) {
      per = {};
      try {
        const L = await api(`/api/videos?batch_id=${encodeURIComponent(r.batch_id)}&limit=2000`);
        (L.items || []).forEach((it) => (it.final && it.final.length ? it.final : [{ species: "빈영상" }])
          .forEach((f) => { const k = f.sub_name || f.species; per[k] = (per[k] || 0) + 1; }));
      } catch (e) {}
    }
    const kv = Object.entries(per).sort((a, b) => b[1] - a[1])
      .map(([k, v]) => `<span>${esc(k)}</span><b>${nf(v)}</b>`).join("") + (r.excluded ? `<span>제외</span><b>${nf(r.excluded)}</b>` : "");
    const v = await ui.dialog({ icon: "✓", title: `${nf(r.confirmed)}편을 자동 확정했습니다`, w: 470,
      html: (kv ? `<div class="dlg-kv">${kv}</div>` : "") + `<p>방금 확정한 ${nf(r.confirmed)}편을 빠르게 훑어볼까요?</p>`,
      left: { label: "되돌리기" },
      buttons: [{ label: "나중에", value: "later" }, { label: "훑어보기", primary: true, value: "review" }] });
    if (v === "left") {                                                   // K-22 = Ctrl+Z 와 같음
      try { await ui.undo({ batch: r.batch_id }); } catch (e) {}
      return;
    }
    if (v === "review") return navigate("scan", { batch_id: r.batch_id });     // K-20 → 07-1(결과 일람 · 이번 묶음)
    ui.toast({ title: `${nf(r.confirmed)}편을 자동 확정했습니다`, sub: `남은 미검수 ${nf(r.review && r.review.pending)}편`,
      undo: { batch: r.batch_id, label: "자동 처리 묶음" }, ms: 8000 });
  }

  /* ---------------------------------------------------------------- 세부 종 고르기(#7)
     q = [{it, sp, ct}] (영상 × 상위 분류군). 고르면 다음으로. → {subs: {영상 id: {종: KTSN}}, items: {영상 id: [줄]}} | null(취소)
     0927b(사용자 17:54 #19): 상세 창(DETAIL)처럼 프레임을 재생하고 박스를 고친다 — 왼쪽 클릭 = 종 창(같은 개체 모두 · [개체 삭제]),
     오른쪽 클릭 = 그 개체의 세부 종. 주 기능은 그대로 오른쪽 칸의 세부 종 고르기. 박스를 고친 영상은 박스 기준 결과(items)로 확정 */
  function subSeq(q, n) {
    return new Promise((resolve) => {
      const st = { i: 0, pick: {}, edited: {}, boxes: {} };  // pick["vid|종"] = KTSN 정보 | null(동정 안 함) · edited[vid] = 박스를 고침
      const key = (x) => x.it.id + "|" + x.sp;
      const cache = new Map();                                // 영상 id → GET /api/videos/{id} Promise(다음 영상을 미리)
      const vP = (id) => {
        if (!cache.has(id)) { const p = api(`/api/videos/${id}`); p.catch(() => { if (cache.get(id) === p) cache.delete(id); }); cache.set(id, p); }
        return cache.get(id);
      };
      let closed = false, tok = 0;
      const finish = (v) => {
        if (closed) return;
        closed = true; tok++;
        KSL.closeSub();
        if (window.DETAIL) try { DETAIL.close(); } catch (e) {}
        resolve(v);
      };
      const gone = (x) => !!st.edited[x.it.id] && !(st.boxes[x.it.id] || []).some((y) => y.species === x.sp);   // 박스를 고쳐 그 종이 없어짐
      function counts() {
        let got = 0, none = 0, skip = 0;
        q.forEach((x) => { const v = st.pick[key(x)]; if (gone(x)) skip++; else if (v) got++; else if (v === null) none++; });
        return { got, none, skip, left: q.length - got - none - skip };
      }
      function sideH(x) {
        const it = x.it, k = st.pick[key(x)], N = q.length, c = counts();
        const th = (it.thumbs || []).find((t) => t.species === x.sp) || {};
        const r = k && k.name_ko ? k : null;
        const bx = st.edited[it.id] ? (st.boxes[it.id] || []) : null;
        const now = gone(x) ? `<span class="sub">박스를 고쳐 이 영상에 ${esc(x.sp)}가 없습니다</span>`
          : r ? `<b>${esc(x.sp)} → ${esc(r.name_ko)}</b> <i>${esc(r.sci_name || "")}</i>${KSL.badges(r)}`
          : k === null ? `<span class="sub">동정하지 않음 — ${esc(x.sp)}로 확정</span>` : '<span class="sub">아직 고르지 않음</span>';
        return `<div class="sect ssinfo">
            <div class="fm"><span>카메라 · 촬영</span><b>${esc(it.camera || "-")}${it.shot_at ? " · " + esc(it.shot_at.slice(0, 16).replace("T", " ")) : ""}</b></div>
            <div class="fm"><span>AI 판정</span><b>${esc(x.sp)} ${nf(x.ct)}${th.ai_conf != null ? " · " + pct(th.ai_conf) : ""}</b></div>
            ${bx ? `<div class="fm"><span>박스 기준</span><b>${bx.length ? esc(bx.map((y) => `${y.sub_name || y.species} ${nf(y.count)}`).join(" · ")) : "빈영상"}</b></div>` : ""}</div>
          <div class="sect"><div class="ssnow">${now}</div>
            <div class="ssprog"><i class="ok" style="width:${(c.got / N * 100).toFixed(1)}%"></i><i class="no" style="width:${((c.none + c.skip) / N * 100).toFixed(1)}%"></i></div>
            <div class="sslg"><span>고름 <b>${nf(c.got)}</b></span><span>동정 안 함 <b>${nf(c.none)}</b></span>${c.skip ? `<span>해당 없음 <b>${nf(c.skip)}</b></span>` : ""}<span>남음 <b>${nf(c.left)}</b></span></div></div>
          <div class="ssr"></div>
          <div class="sect last"><span class="fsum">세부 종 <b class="m">${nf(c.got)}</b> / ${nf(N)}</span>
            <button type="button" class="btn primary" data-s="done">${nf(n)}편 자동 확정</button></div>`;
      }
      function mountPicker(el, x) {
        const box = el.querySelector(".ssr"); if (!box || gone(x)) return;
        const my = ++tok, k = st.pick[key(x)];
        KSL.pickSub(box, x.sp, k && k.ktsn ? k.ktsn : null, { inline: box, undecided: k === undefined }).then((v) => {
          if (my !== tok || closed) return;
          if (!v) {                                         // 박스 오른쪽 클릭 세부 종 창이 이 칸을 닫았다 — 그 창이 닫히면 다시
            const again = () => { if (my !== tok || closed) return; if (document.querySelector(".ksl-pop:not(.inl), .sp-pop, .ui-dlgwrap")) return setTimeout(again, 250); mountPicker(el, x); };
            return setTimeout(again, 250);
          }
          st.pick[key(x)] = v.clear ? null : v;
          if (st.i < q.length - 1) open(st.i + 1); else paint();
        });
      }
      function bindSide(el, x) {
        el.onclick = (e) => { const b = e.target.closest("[data-s]"); if (b && b.dataset.s === "done") doneAll(); };
        mountPicker(el, x);
      }
      function paint() {                                    // 오른쪽 칸만 다시(박스를 고친 뒤 · 마지막 영상에서 고른 뒤)
        const el = document.querySelector(".dt-ovwrap.ssdt .plside"); if (!el || closed) return;
        tok++;
        el.innerHTML = sideH(q[st.i]); bindSide(el, q[st.i]);
      }
      function open(i) {
        if (closed) return;
        st.i = i; tok++;
        const x = q[i], N = q.length, nx = q[i + 1];
        const p = vP(x.it.id);
        if (nx && nx.it.id !== x.it.id) vP(nx.it.id);         // 다음 영상 미리
        DETAIL.open({ id: x.it.id, vP: p, ctx: "세부 종 고르기", sub: `${x.sp} · ${i + 1} / ${N}`, cls: "ssdt", keep: true,
          saveHint: "자동 확정 때 함께 저장",
          side: () => sideH(x), bind: (el) => bindSide(el, x),
          onEdit: (f) => {                                     // 박스를 고침 → 박스 기준 결과 줄
            st.edited[x.it.id] = true; cache.delete(x.it.id);
            st.boxes[x.it.id] = (f.box || []).filter((y) => y.species !== "빈영상" && y.count > 0);
            paint();
          },
          nav: { pos: `${i + 1} / ${N}`, label: ["이전", "건너뛰기"], prev: i ? () => open(i - 1) : null, next: i < N - 1 ? () => open(i + 1) : null },
          onClose: () => finish(null) });
      }
      async function doneAll() {
        const subs = {}, items = {};
        q.forEach((x) => { const v = st.pick[key(x)]; if (v && v.ktsn && !gone(x)) (subs[x.it.id] = subs[x.it.id] || {})[x.sp] = v.ktsn; });
        try {                                               // 박스를 고친 영상 — 지금 박스로 다시 셈(알림의 [되돌리기]까지 반영)
          await Promise.all(Object.keys(st.edited).map(async (vid) => {
            const d = await api(`/api/videos/${vid}/detections`);
            const rows = (d.suggest_items || []).filter((y) => y.species !== "빈영상" && y.count > 0)
              .map((y) => ({ species: y.species, count: y.count, sub: y.sub || (subs[vid] && subs[vid][y.species]) || "" }));
            items[vid] = rows.length ? rows : [{ species: "빈영상", count: 0 }];
          }));
        } catch (e) { ui.error(e.message); return; }
        finish({ subs, items });
      }
      open(0);
    });
  }
})();
