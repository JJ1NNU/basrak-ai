/* 0926: 국가 표준 종목록(국가생물종목록) — 세부 종 창 · 종 찾기 창 · 보호 배지. 0926 목업(0926_세부종동정_목업.html).
   API: GET /api/ksl/sub?species · GET /api/ksl/search?q · (종 목록은 DETAIL.species 가 GET /api/master/species 로 읽어 KSL.setGroups)
   KSL.isGroup(종) · KSL.chip(item, attrs) · KSL.pickSub(el, 종, 지금 KTSN) → {ktsn,name_ko,…} | {clear:true} | null(닫음)
   KSL.find(title) → {name_ko,…} | {free:"이름"} | null · KSL.badges(row)
   0927: KSL.pickSpecies(el, {cur, title, right, empty, del}) → 종 이름 | "__del" | null — 박스 · 최종 결과 · 상세 창이 같은 종 창(#15).
   맨 위 「자주 고른 종」(GET /api/master/species freq, #10). 세부 종 창도 자주 고른 세부 종을 목록 맨 위에.
   KSL.pickSub(el, 종, KTSN, {inline: 칸}) — 칸 안에 넣어 쓰기(06 자동 처리 세부 종 고르기). KSL.warnSubs(items) — 확정 전 경고(#9) */
(function () {
  const K = (window.KSL = {});
  const esc = (s) => ui.esc(s == null ? "" : String(s));
  let GROUPS = new Set();
  const SUBS = {};                                            // 종 → /api/ksl/sub 응답(한 번 읽으면 둔다)
  let FREQ = [];
  K.setFreq = (f) => { FREQ = (f || []).map((x) => x.species); };
  K.setGroups = (items) => { GROUPS = new Set((items || []).filter((s) => s.sub_count != null && s.is_active !== 0).map((s) => s.name_ko)); };
  K.isGroup = (sp) => GROUPS.has(sp);
  K.badges = (r) => (r && r.grade && r.grade !== "해당없음" && r.grade !== "관찰종" ? `<i class="kb g${r.grade === "I" ? 1 : 2}">${esc(r.grade)}급</i>` : "") +
    (r && r.natmon ? '<i class="kb nt">천연기념물</i>' : "");
  K.gradeText = (r) => [r && r.grade && r.grade !== "해당없음" ? (r.grade === "관찰종" ? "관찰종" : `멸종위기 ${r.grade}급`) : "", r && r.natmon ? "천연기념물" : ""].filter(Boolean).join(" · ");

  /* 세부 종 칸 — item {species, sub, sub_name, grade, natmon}. 고르지 않았으면 점선 「고르기 (선택)」 */
  /* 박스 라벨 이름(0927 사용자 14:06) — 상위 분류군 박스에 세부 종을 골랐으면 「상위 분류군 · 세부 종」.
     왼쪽 클릭(종) · 오른쪽 클릭(세부 종) 가운데 무엇으로 고칠지 라벨만 보고 알 수 있게 */
  K.boxName = (sp, subName) => (subName && sp && K.isGroup(sp) ? `${sp} · ${subName}` : subName || sp || "");
  K.chip = (it, attrs) => {
    const on = !!(it && it.sub);
    return `<span class="subchip${on ? " on" : ""}" ${attrs || ""} title="${on ? "세부 종 바꾸기" : "세부 종 고르기 — 동정하지 않아도 됩니다"}">` +
      (on ? `<b>${esc(it.sub_name || "")}</b>${K.badges(it)}` : '<span class="ph">고르기 (선택)</span>') + '<span class="car">▾</span></span>';
  };

  async function sub(sp) {
    if (!SUBS[sp]) SUBS[sp] = await api("/api/ksl/sub?species=" + encodeURIComponent(sp));
    return SUBS[sp];
  }
  /* 0927b: 「자주 고른 종」 횟수는 확정할 때마다 늘어난다 — 목록은 받아 둔 것으로 곧바로 열고, 횟수는 창을 열 때마다 새로 받아 고친다
     (전에는 처음 한 번만 받아 프로그램을 껐다 켜기 전까지 그대로였음) */
  function freshFreq(sp, d, redraw) {
    api("/api/ksl/sub?species=" + encodeURIComponent(sp)).then((nd) => {
      SUBS[sp] = nd;
      if (JSON.stringify(nd.freq || []) !== JSON.stringify(d.freq || [])) { d.freq = nd.freq; redraw(); }
    }).catch(() => {});
  }
  K.forget = (sp) => { delete SUBS[sp]; };
  /* 0928(사용자 #15): 고를 때마다 「자주 고른 종」 +1 — 확정하기 전에도 · 창을 닫았다 열어도 · 프로그램을 껐다 켜도 쌓인다(계정마다 서버에) */
  function notePick(sp, k) {
    const c = SUBS[sp];
    if (c) {                                                   // 다음에 열 때 곧바로 보이게 먼저 고쳐 둔다
      const f = (c.freq || []).map((x) => ({ ...x })), i = f.findIndex((x) => x.ktsn === k);
      if (i >= 0) f[i].n += 1;
      else { const r = (c.rows || []).find((x) => x.ktsn === k); if (r) f.push({ ktsn: k, name_ko: r.name_ko, n: 1 }); }
      c.freq = f.sort((a, b) => b.n - a.n).slice(0, 8);
    }
    api("/api/ksl/pick", { method: "POST", body: JSON.stringify({ species: sp, ktsn: k }) })
      .then((r) => { if (r && r.ok && SUBS[sp]) SUBS[sp].freq = r.freq; }).catch(() => {});
  }

  const CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ";
  const cho = (s) => Array.from(s || "").map((ch) => { const c = ch.charCodeAt(0) - 0xAC00; return c >= 0 && c < 11172 ? CHO[Math.floor(c / 588)] : ch; }).join("");
  /* 0929(사용자 01:42): 초성 검색 — 한글 자판이 ㄱ + ㅅ 을 「ㄳ」으로 묶는다 → 낱자음으로 풀어서 찾고, 입력 칸 글자도 풀어 둔다 */
  const SPLIT = { "ㄳ": "ㄱㅅ", "ㄵ": "ㄴㅈ", "ㄶ": "ㄴㅎ", "ㄺ": "ㄹㄱ", "ㄻ": "ㄹㅁ", "ㄼ": "ㄹㅂ", "ㄽ": "ㄹㅅ", "ㄾ": "ㄹㅌ", "ㄿ": "ㄹㅍ", "ㅀ": "ㄹㅎ", "ㅄ": "ㅂㅅ" };
  const unjam = (s) => String(s || "").replace(/[ㄳㄵㄶㄺㄻㄼㄽㄾㄿㅀㅄ]/g, (c) => SPLIT[c]);
  K.unjam = unjam;
  function unjamInput(inp) {                                     // 글자를 짜는 중(조합 중)에는 건드리지 않는다 — 조합이 끝나면 풀어 둠
    const v = unjam(inp.value); if (v === inp.value) return;
    const p = (inp.selectionStart == null ? inp.value.length : inp.selectionStart) + v.length - inp.value.length;
    inp.value = v; try { inp.setSelectionRange(p, p); } catch (e) {}
  }
  K.unjamInput = unjamInput;
  function match(r, q) {
    q = unjam((q || "").trim().toLowerCase()); if (!q) return true;
    if (/^[ㄱ-ㅎ]+$/.test(q)) return cho(r.name_ko).includes(q);
    return r.name_ko.includes(q) || r.sci_name.toLowerCase().includes(q) || (r.fam_ko || "").includes(q);
  }

  /* 세부 종 창 — 검색(국명 · 학명 · 초성) · 보호종만 · 과 · 동정하지 않음 · 자주 고른 종 · 과별 목록(아종은 종 아래) */
  let openDone = null;                                         // 열린 세부 종 창(새로 열면 앞 창은 null 로 닫힘)
  K.closeSub = () => { if (openDone) openDone(null); };
  K.pickSub = async function (el, sp, cur, opts) {
    const inline = opts && opts.inline, undecided = !!(opts && opts.undecided);   // undecided = 아직 고르지 않음(「동정하지 않음」에 ✓ 없음)
    let d;
    const cached = !!SUBS[sp];
    try { d = { ...(await sub(sp)) }; } catch (e) { ui.error(e.message); return null; }
    K.closeSub();
    document.querySelectorAll(".ksl-pop").forEach((x) => x.remove());
    const fams = [...new Set(d.rows.map((r) => r.fam_ko))];
    const st = { q: "", only: false, fam: null, hi: 0 };
    const pop = document.createElement("div");
    pop.className = "ksl-pop" + (inline ? " inl" : "");
    (inline || document.body).appendChild(pop);
    return new Promise((resolve) => {
      const rank = (r) => { const q = unjam(st.q.trim().toLowerCase()), n = /^[ㄱ-ㅎ]+$/.test(q) ? cho(r.name_ko) : r.name_ko;
        return (n === q ? 0 : n.startsWith(q) ? 1 : 2) * 2 + (r.is_ssp ? 1 : 0); };
      const fqRows = () => (!st.q.trim() && !st.only && !st.fam ? (d.freq || []).map((f) => d.rows.find((r) => r.ktsn === f.ktsn)).filter(Boolean) : []);
      const fqN = () => Object.fromEntries((d.freq || []).map((f) => [f.ktsn, f.n]));       // 0927b: 새로 받은 횟수로
      const rows = () => {                                   // 0927 #10: 자주 고른 세부 종을 맨 위에(아래 과별 목록에서는 뺀다)
        const L = d.rows.filter((r) => match(r, st.q) && (!st.only || r.protected) && (!st.fam || r.fam_ko === st.fam));
        if (st.q.trim()) return L.map((r, i) => [rank(r), i, r]).sort((x, y) => x[0] - y[0] || x[1] - y[1]).map((x) => x[2]);
        const top = fqRows();
        return top.concat(L.filter((r) => !top.includes(r)));
      };
      function listH() {
        const L = rows();
        if (!L.length) return `<div class="kp-none">「${esc(st.q)}」 — ${esc(sp)} 안에 없는 이름입니다.<br>다른 분류군이면 종 칸의 <b>기타 (직접 입력)</b>에서 찾으세요.</div>`;
        let last = null;
        const nTop = fqRows().length;
        return L.map((r, i) => {
          const top = i < nTop;
          const head = top ? (i === 0 ? '<div class="kp-fam frq">자주 고른 종</div>' : "")
            : !st.q.trim() && (r.fam_ko !== last || i === nTop) ? `<div class="kp-fam">${esc(r.fam_ko)} <i>${esc(r.fam_lat || "")}</i></div>` : "";
          if (!top) last = r.fam_ko;
          const nest = r.is_ssp && r.parent_name && !top;
          return head + `<div class="kp-row${r.ktsn === cur ? " on" : ""}${i === st.hi ? " hi" : ""}${nest ? " ssp" : ""}" data-k="${esc(r.ktsn)}">
            <span class="nm">${nest ? `<span class="tree">└</span>` : ""}${esc(r.name_ko)}${nest ? `<span class="sspt">${esc(r.parent_name)}의 아종</span>` : (r.is_ssp ? '<span class="sspt">아종</span>' : "")}</span>
            <span class="sci">${esc(r.sci_name)}</span>${st.q.trim() ? `<span class="fm2">${esc(r.fam_ko)}</span>` : ""}${K.badges(r)}${top ? `<span class="fqn">${fqN()[r.ktsn]}회</span>` : ""}${r.ktsn === cur ? '<b class="ck">✓</b>' : ""}</div>`;
        }).join("");
      }
      function draw(keepQ) {
        pop.innerHTML = `<div class="kp-h"><b>${esc(d.species)}</b><span>세부 종 ${d.count} · 보호종 ${d.protected}</span><span class="src" title="${esc(d.note)}">국가생물종목록</span></div>
          <div class="kp-q"><input class="inp" placeholder="국명 · 학명 · 초성 (예: ㅊㅁ)" value="${esc(st.q)}"><span class="chip${st.only ? " on" : ""}" data-o="only">보호종만</span></div>
          ${fams.length > 1 && fams.length <= 6 ? `<div class="kp-fams"><span class="chip${!st.fam ? " on" : ""}" data-fam="">전체</span>${fams.map((f) => `<span class="chip${st.fam === f ? " on" : ""}" data-fam="${esc(f)}">${esc(f)}</span>`).join("")}</div>` : ""}
          <div class="kp-nosub${!cur && !undecided ? " on" : ""}" data-k="">동정하지 않음 <span>— ${esc(d.species)}로 기록${d.species === "맹금류" ? "(관찰종 · 보호종 추정)" : ""}</span>${!cur && !undecided ? '<b class="ck">✓</b>' : ""}</div>
          <div class="kp-list">${listH()}</div>
          <div class="kp-f"><span>↑↓ 이동 · Enter 선택 · Esc 닫기</span><span>학명 · 보호 등급 자동 입력</span></div>`;
        place();
        const inp = pop.querySelector("input");
        inp.oninput = (e) => { if (!e.isComposing) unjamInput(inp); st.q = inp.value; st.hi = 0; pop.querySelector(".kp-list").innerHTML = listH(); };
        inp.addEventListener("compositionend", () => setTimeout(() => { if (unjam(inp.value) !== inp.value) { unjamInput(inp); inp.oninput({}); } }, 0));
        if (!keepQ) setTimeout(() => inp.focus(), 0); else { inp.focus(); inp.setSelectionRange(inp.value.length, inp.value.length); }
      }
      function place() {
        if (inline) return;
        const r = el.getBoundingClientRect(), W = 440, H = pop.offsetHeight || 460;
        const x = Math.max(8, Math.min(r.left, innerWidth - W - 8));
        const up = r.bottom + H + 8 > innerHeight && r.top - H - 8 > 0;
        pop.style.left = x + "px"; pop.style.top = (up ? r.top - H - 4 : Math.min(r.bottom + 4, innerHeight - H - 8)) + "px";
      }
      function done(v) {
        if (openDone === done) openDone = null;
        pop.remove(); document.removeEventListener("mousedown", out, true); document.removeEventListener("keydown", key, true);
        resolve(v);
      }
      openDone = done;
      function pick(k) {
        if (k === "") return done({ clear: true });
        const r = d.rows.find((x) => x.ktsn === k) || (d.freq || []).find((x) => x.ktsn === k);
        const full = d.rows.find((x) => x.ktsn === k) || r;
        if (full) notePick(sp, k);
        done(full ? { ...full } : null);
      }
      const out = (e) => { if (!inline && !pop.contains(e.target)) done(null); };
      const key = (e) => {
        if (document.querySelector(".ui-dlgwrap")) return;
        if (inline && document.querySelector(".sp-pop, .ksl-pop:not(.inl)")) return;      // 0927b: 칸 안 창(06) — 박스 종 창 · 세부 종 창이 떠 있으면 그 창 키
        if (e.key === "Escape") { if (inline) return; e.preventDefault(); e.stopPropagation(); return done(null); }
        const L = rows();
        if (e.key === "ArrowDown" || e.key === "ArrowUp") {
          e.preventDefault(); e.stopPropagation();
          st.hi = Math.max(0, Math.min(L.length - 1, st.hi + (e.key === "ArrowDown" ? 1 : -1)));
          pop.querySelector(".kp-list").innerHTML = listH();
          const h = pop.querySelector(".kp-row.hi"); if (h) h.scrollIntoView({ block: "nearest" });
        } else if (e.key === "Enter") { if (inline && e.target.tagName === "BUTTON") return; e.preventDefault(); e.stopPropagation(); if (L[st.hi]) pick(L[st.hi].ktsn); }
      };
      pop.onclick = (e) => {
        const o = e.target.closest("[data-o]"); if (o) { st.only = !st.only; st.hi = 0; return draw(true); }
        const f = e.target.closest("[data-fam]"); if (f) { st.fam = f.dataset.fam || null; st.hi = 0; return draw(true); }
        const k = e.target.closest("[data-k]"); if (k) return pick(k.dataset.k);
      };
      document.addEventListener("keydown", key, true);            // 키는 바로(창이 뜨자마자 누른 Esc도)
      setTimeout(() => document.addEventListener("mousedown", out, true), 0);
      draw();
      if (cached) freshFreq(sp, d, () => { if (openDone === done) { const l = pop.querySelector(".kp-list"); if (l) l.innerHTML = listH(); } });
    });
  };

  /* ---------- 0927 #15 · #10: 종 창 하나(박스 · 최종 결과 · 상세 창) ---------- */
  const color = (n) => (window.PREFS ? PREFS.color(n) : "#8A9A90");
  /* 0927b(사용자 17:54): 왼쪽 클릭 종 창에서는 「자주 고른 종」을 뺀다 — 자주 고른 종은 오른쪽 클릭 세부 종 창에만 */
  K.spGridH = (L, sel, o) => {
    o = o || {};
    const it = (n) => `<span class="spi${n === sel ? " on" : ""}" data-sp="${esc(n)}"><i class="bpsw" style="background:${color(n)}"></i>${esc(n)}${n === sel ? " ✓" : ""}</span>`;
    const all = new Set([...L.mam, ...L.bird, ...L.other]);
    return `<div class="spwrap"><div class="splist">
      <span class="spg">포유류</span>${L.mam.map(it).join("")}<span class="spg">조류</span>${L.bird.map(it).join("")}
      ${L.other.length ? `<span class="spg">기타</span>${L.other.map(it).join("")}` : ""}
      ${sel && sel !== "빈영상" && !all.has(sel) ? it(sel) : ""}
      ${o.empty ? `<span class="spi${sel === "빈영상" ? " on" : ""}" data-sp="빈영상">빈영상${sel === "빈영상" ? " ✓" : ""}</span>` : ""}
      <span class="spi etc" data-sp="__custom">기타 (직접 입력)</span></div></div>`;
  };
  /* el 옆(side) 또는 아래(below)에 종 창. → 종 이름 | "__del" | null */
  K.pickSpecies = async function (el, o) {
    o = o || {};
    const L = o.lists || (window.DETAIL ? await DETAIL.species() : { mam: [], bird: [], other: [] });
    K.closeSp();
    const p = document.createElement("div");
    p.className = "rv5-bpop sp-pop";
    const cur = o.cur || null;
    p.innerHTML = `<div class="bp-h"><b>${cur && cur !== "빈영상" ? `<i class="bpsw" style="background:${color(cur)}"></i>` : ""}${esc(o.title || "종")}</b><span${o.lo ? ' class="lo"' : ""}>${esc(o.right || "")}</span></div>
      <div class="bp-r"><span>종</span><span class="sel"><span class="cv">${cur ? esc(cur) : '<span class="ph">종 선택</span>'}</span></span></div>
      ${K.spGridH(L, cur, { empty: o.empty })}
      <div class="bp-b">${o.del ? `<button type="button" class="btn tiny" data-bp="del">${esc(o.del)}</button>` : ""}<button type="button" class="btn tiny" data-bp="close">닫기</button></div>`;
    document.body.appendChild(p);
    const r = el.getBoundingClientRect(), W = p.offsetWidth, H = p.offsetHeight;
    let x, y;
    if (o.at === "below") {
      x = Math.max(8, Math.min(r.left, innerWidth - W - 8));
      y = r.bottom + H + 6 > innerHeight && r.top - H - 6 > 0 ? r.top - H - 4 : Math.min(r.bottom + 4, innerHeight - H - 8);
    } else {
      x = r.right + 8 + W <= innerWidth ? r.right + 8 : Math.max(8, r.left - W - 8);
      y = Math.max(8, Math.min(r.top, innerHeight - H - 8));
    }
    p.style.left = x + "px"; p.style.top = Math.max(8, y) + "px";
    const on = p.querySelector(".spi.on"); if (on) on.scrollIntoView({ block: "nearest" });
    return new Promise((resolve) => {
      let busy = false;
      const done = (v) => {
        if (spDone === done) spDone = null;
        p.remove(); document.removeEventListener("mousedown", out, true); document.removeEventListener("keydown", key, true);
        resolve(v);
      };
      spDone = done;
      const out = (e) => { if (!busy && !p.contains(e.target) && !e.target.closest(".ui-dlgwrap")) done(null); };
      const key = (e) => { if (!busy && e.key === "Escape") { e.preventDefault(); e.stopPropagation(); done(null); } };
      p.addEventListener("mousedown", (e) => e.stopPropagation());
      p.onclick = async (e) => {
        const s = e.target.closest("[data-sp]");
        if (s) {
          let n = s.dataset.sp;
          if (n === "__custom") { busy = true; n = await K.findName(); busy = false; if (!n || !n.trim()) return; n = n.trim(); }
          return done(n);
        }
        if (e.target.closest('[data-bp="del"]')) return done("__del");
        if (e.target.closest('[data-bp="close"]')) return done(null);
      };
      document.addEventListener("keydown", key, true);            // 키는 바로(창이 뜨자마자 누른 Esc도)
      setTimeout(() => document.addEventListener("mousedown", out, true), 0);
    });
  };
  let spDone = null;
  K.closeSp = () => { if (spDone) spDone(null); };

  /* 0927b(사용자 17:54): 박스 오른쪽 클릭 세부 종 — 그 종이 여러 개체면(한 프레임에 그 종 박스가 2개 넘게) 「모든 오리과에 적용할까요?」.
     frames = 영상 상세의 frames(박스 final_ko · cls_ko · deleted). → "auto"(한 개체 — 서버가 그 종 박스 모두) | "track"(이 개체만) |
     "all"(그 종 모두) | null(닫음) */
  K.subScope = async (frames, sp, name) => {
    let n = 0;
    (frames || []).forEach((f) => { const c = (f.boxes || []).filter((b) => !b.deleted && (b.final_ko || b.cls_ko) === sp).length; if (c > n) n = c; });
    if (n < 2) return "auto";
    return ui.dialog({ icon: "?", title: `이 영상에 ${sp} ${n}개체가 있습니다`, w: 460, cancelValue: null,
      html: `<p>이 영상의 ${esc(sp)} 박스를 모두 <b>「${esc(name)}」</b>(으)로 할까요?</p><p class="sub">[이 개체만]은 누른 박스와 같은 개체로 이어진 박스만 바꿉니다.</p>`,
      buttons: [{ label: "이 개체만", value: "track" }, { label: `모든 ${sp} (${n}개체)`, primary: true, value: "all" }] });
  };

  /* 확정 전 경고 — 세부 종을 안 고른 상위 분류군(#9). items [{species, sub}] →
     "go"(그대로 확정) | 고를 줄 번호(세부 종 고르기) | null(닫음) */
  K.warnSubs = async function (items) {
    const miss = (items || []).map((x, i) => [x, i]).filter(([x]) => K.isGroup(x.species) && !x.sub);
    if (!miss.length) return "go";
    return ui.dialog({ tone: "warn", icon: "!", title: "세부 종을 고르지 않았습니다", w: 420, cancelValue: null,
      primaryKey: "confirm",                        // 0929(사용자 01:18): 확인 후 다음 키(기본 Z)로 [그대로 확정] — Enter 도 그대로
      html: `<div class="dlg-kv one">${miss.map(([x]) => `<span>${esc(x.species)}</span><b>세부 종 미동정</b>`).join("")}</div>`,
      buttons: [{ label: "세부 종 고르기", value: miss[0][1] }, { label: "그대로 확정", primary: true, value: "go" }] });
  };

  /* 종 찾기 창(종 칸 「기타 (직접 입력)」) — 표준 목록 조류 · 포유류에서 고르면 학명 · 등급이 채워진다.
     목록에 없는 이름은 [그대로 쓰기] → {free} */
  K.find = async function (title, opt) {
    let hits = [], hi = 0, q = "", tm = null;
    let used = null, shown = 10;                        // 0929(사용자 01:41): 기타로 쓴 이름(opt.used) — 10개씩 · [더보기]
    const html = `<input class="inp wide ksl-q" placeholder="국명 · 학명 · 초성 — 예) 하늘다람쥐, Pteromys, ㅎㄴㄷ" autofocus>
      <div class="ksl-res"><div class="kp-none">국가생물종목록(조류 · 포유류)에서 찾습니다. 학명 · 보호 등급은 자동으로 채워집니다.</div></div>
      <div class="ksl-free sub"></div>`;
    return ui.dialog({ icon: "✎", title: title || "종 찾기 — 국가생물종목록", w: 560, html, cancelValue: null,
      buttons: [{ label: "취소", value: null }, { label: "고르기", primary: true, value: () => hits[hi] || null, check: () => !!hits[hi] }],
      onOpen: (box, me) => {
        const inp = box.querySelector(".ksl-q"), res = box.querySelector(".ksl-res"), fr = box.querySelector(".ksl-free");
        const usedH = () => `<div class="kp-uh sub">그동안 기타로 쓴 종</div>` + used.slice(0, shown).map((r, i) => `<div class="kp-row" data-u="${i}">
              <span class="nm">${esc(r.name_ko)}</span><span class="sci">${esc(r.sci_name || "")}</span>
              <span class="fm2">${r.free ? "표준 목록 외" : esc([r.cls, r.fam_ko].filter(Boolean).join(" · "))} · ${r.n}편</span>${r.free ? "" : K.badges(r)}</div>`).join("")
          + (used.length > shown ? `<span class="linkb kp-more" data-more="1">더보기 (${used.length - shown})</span>` : "");
        const draw = () => {
          res.innerHTML = !q ? (used && used.length ? usedH() : res.innerHTML) : hits.length ? hits.map((r, i) => `<div class="kp-row${i === hi ? " hi" : ""}" data-i="${i}">
              <span class="nm">${esc(r.name_ko)}${r.is_ssp ? `<span class="sspt">${r.parent_name ? esc(r.parent_name) + "의 " : ""}아종</span>` : ""}</span>
              <span class="sci">${esc(r.sci_name)}</span><span class="fm2">${esc(r.cls)} · ${esc(r.fam_ko || "")}</span>${K.badges(r)}</div>`).join("")
            : '<div class="kp-none">표준 목록에 없는 이름입니다.</div>';
          fr.innerHTML = q ? `<span class="linkb" data-free="1">목록에 없는 이름 「${esc(q)}」 그대로 쓰기</span> — 학명 · 등급이 비고 조사기록에 「표준 목록 외」로 남습니다` : "";
        };
        if (opt && opt.used) {
          api("/api/ksl/free-used").then((d) => { used = d.items || []; if (!q) draw(); }).catch(() => {});
        }
        inp.oninput = (e) => {
          if (!e || !e.isComposing) unjamInput(inp);                // 0929: 겹자음(ㄳ) → 낱자음(ㄱㅅ)
          q = unjam(inp.value.trim()); clearTimeout(tm);
          tm = setTimeout(async () => {
            if (!q) { hits = []; draw(); return; }
            try { hits = (await api("/api/ksl/search?q=" + encodeURIComponent(q))).items || []; } catch (e) { hits = []; }
            hi = 0; draw();
          }, 150);
        };
        inp.addEventListener("compositionend", () => setTimeout(() => { if (unjam(inp.value) !== inp.value) inp.oninput(null); }, 0));
        inp.onkeydown = (e) => {
          if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); hi = Math.max(0, Math.min(hits.length - 1, hi + (e.key === "ArrowDown" ? 1 : -1))); draw(); }   // Enter = [고르기]
        };
        box.addEventListener("click", (e) => {
          const r = e.target.closest(".kp-row[data-i]"); if (r) return me.close(hits[+r.dataset.i]);
          const u = e.target.closest(".kp-row[data-u]");
          if (u && used) { const x = used[+u.dataset.u]; return me.close(x.free ? { free: x.name_ko } : x); }
          if (e.target.closest("[data-more]") && used) { shown += 10; draw(); return; }
          if (e.target.closest("[data-free]") && q) me.close({ free: q });
        });
      } });
  };
  /* 종 칸 「기타 (직접 입력)」 → 이름(문자열) 또는 null */
  K.findName = async function () {
    const r = await K.find(null, { used: true });
    if (!r) return null;
    return r.free || r.name_ko;
  };
})();
