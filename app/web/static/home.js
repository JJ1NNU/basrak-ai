/* S5e: 01 홈 · 02 베스트 컷 상세 창 — 0924 목업 SCREENS.home · OVS.bestcut 그대로.
   GET /api/home(한 번) · GET /api/best?limit=4(A급 = 결정 48, 마지막 반기) · 펼치면 GET /api/weather · /api/notices.
   H-1 이어서 검수 · H-2 작업 탭 · H-7 · H-8 · H-4 · H-5 타일 · H-12 · H-13 법정보호종 · H-17 · H-18 베스트 컷 ·
   H-25 · H-26 · H-32 · H-33 도표(점에 올리면 카메라별, 누르면 15 모니터링) · H-22 날씨 · 공지(펼침은 계정에 저장)
   02: H-40 반기 · H-41 종 · H-42 닫기 · H-43 ◀ ▶(← →) · H-44 영상 목록 · H-45 · H-49 재생(보관소 프레임) ·
   H-46 [베스트 컷에서 삭제](되돌리기) · H-48 [해당 영상 검수]. [해당 영상 저장]은 없음(결정 27). */
(function () {
  const esc = (s) => ui.esc(s == null ? "" : String(s));
  const nf = (n) => Number(n || 0).toLocaleString("ko-KR");
  const WD = "일월화수목금토";
  const ymd = (t) => (t ? t.slice(0, 10) : "");
  const hm = (t) => (t ? t.slice(11, 16) : "");
  const mdhm = (t) => (t ? `${t.slice(5, 10)} ${t.slice(11, 16)}` : "—");
  const wday = (t) => { try { return WD[new Date(t.slice(0, 10) + "T00:00:00").getDay()]; } catch (e) { return ""; } };
  const pct = (c) => (c == null ? "—" : Math.round(c * 100) + "%");
  const GRADE = (g) => (g === "I" ? "멸종위기 I급" : g === "II" ? "멸종위기 II급" : g === "천연기념물" ? "천연기념물" : g === "관찰종" ? "관찰종" : "");
  const GSHORT = (g, nm) => [g === "I" ? "I급" : g === "II" ? "II급" : g === "관찰종" ? "관찰종" : "", nm ? "천연기념물" : ""].filter(Boolean).join(" ");
  const COLS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300"];
  const $v = () => document.getElementById("view");
  const H = (window.HOME = { d: null, best: null });

  /* ---------------------------------------------------------------- 01 홈 */
  window.viewHome = async function () {
    const tok = (H.tok = (H.tok || 0) + 1);
    let d, b;
    try { [d, b] = await Promise.all([api("/api/home"), api("/api/best?limit=4").catch(() => ({ items: [], total: 0 }))]); }
    catch (e) { ui.error(e.message); return; }
    if (tok !== H.tok) return;
    H.d = d; H.best = b;
    render();
  };

  function tile(o) {
    return `<div class="tile${o.go ? " go" : ""}"${o.go ? ` data-go="${o.go}"` : ""}><div class="k"><span class="kt">${o.k}</span>${o.go ? '<i class="ar">→</i>' : ""}</div>
      <div class="v">${o.v}${o.u ? `<u>${o.u}</u>` : ""}${o.x || ""}</div>${o.d ? `<div class="d">${o.d}</div>` : ""}</div>`;
  }
  function miniRing(p) {
    const r = 11, C = 2 * Math.PI * r, L = C * p / 100;
    return `<svg class="mr-s" viewBox="0 0 30 30" width="30" height="30"><circle cx="15" cy="15" r="11" fill="none" stroke="#2B5A40" stroke-width="6"></circle>
      <circle cx="15" cy="15" r="11" fill="none" stroke="#1baf7a" stroke-width="6" stroke-dasharray="${L.toFixed(2)} ${(C - L).toFixed(2)}" transform="rotate(-90 15 15)"><title>자동 처리 가능 ${p}%</title></circle></svg>`;
  }

  function render() {
    const d = H.d, t = d.tiles, r = d.resume, today = new Date();
    const td = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
    const ap = t.pending ? Math.round(t.auto / t.pending * 1000) / 10 : 0;
    const prot = d.prot.items.map((v) => `<div class="pq${v.grade === "I" ? " g1" : ""}" data-vid="${v.id}">
        <span class="sp">${esc(v.species)}</span>${v.grade ? `<span class="gr">${esc(GRADE(v.grade))}</span>` : ""}
        <span class="cf">${v.conf != null ? "AI " + pct(v.conf) + " 확신" : ""}</span>
        <span class="wh">${esc(v.camera || "카메라 미지정")} | <span class="m">${esc(mdhm(v.shot_at))}</span></span><span class="go">검수</span></div>`).join("")
      || '<div class="empty" style="padding:18px 6px">미검수 법정보호종 영상이 없습니다.</div>';
    const cuts = (H.best.items || []).map((v, i) => `<div class="bcut" data-best="${i}">
        <div class="bpic" style="background-image:url('/api/videos/${v.video_id}/frames/${v.frame_idx || 0}.jpg')">${v.is_night ? '<span class="tg">야간</span>' : '<span class="tg day">주간</span>'}</div>
        <div class="bi"><b>${esc(v.species)}</b>${GSHORT(v.grade, v.natmon) ? `<span class="gr">${esc(GSHORT(v.grade, v.natmon))}</span>` : ""}</div>
        <div class="bm">${esc(v.camera || "")}</div><div class="bm m">${esc(v.shot_at ? ymd(v.shot_at) + " " + hm(v.shot_at) : "촬영일시 없음")}</div></div>`).join("")
      || '<div class="empty" style="grid-column:1/-1;padding:28px 6px">아직 베스트 컷(A급 법정보호종 영상)이 없습니다.</div>';
    const refOpen = !!(PREFS.get("home") || {}).ref;
    $v().innerHTML = `<div class="pg5 home5">
      <div class="p5-tbar"><h1>안녕하세요, ${esc(ME.display_name)}님</h1>
        <div class="right"><span class="pill ok">서버 저장 완료</span><span class="sub m">${td} (${WD[today.getDay()]})</span></div></div>
      <div class="p5-body">
        <div class="resume">
          <div><b>마지막 검수: ${esc(r.label || "검수할 영상 없음")}</b><div class="sub">${r.label ? `${nf(r.total)}편 중 ${nf(r.reviewed)}편 검수 완료` : "새 영상을 올리면 여기서 이어서 검수합니다"}</div></div>
          <div class="acts"><button type="button" class="btn primary big" data-a="resume"${r.label || r.video_id ? "" : " disabled"}>이어서 검수하기</button>
            <button type="button" class="btn" data-a="work">작업 탭으로</button></div></div>
        <div class="tiles" style="grid-template-columns:repeat(4,1fr)">
          ${tile({ go: "pending", k: "남은 미검수 영상", v: nf(t.pending), u: "편",
            x: `<span class="mring">${miniRing(ap)}<span class="mr-l"><span><i class="au"></i>자동 처리 가능 <b class="m">${nf(t.auto)}</b></span><span><i class="mn"></i>직접 검수 <b class="m">${nf(t.direct)}</b></span></span></span>` })}
          ${tile({ go: "hold", k: "보류함", v: nf(t.hold), u: "편" })}
          ${tile({ go: "done", k: "누적 관측 영상 수", v: nf(t.confirmed), u: "편" })}
          ${tile({ go: "species", k: "전체 관측 종", v: nf(t.species), u: "종" })}
        </div>
        <div style="display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.18fr);gap:var(--gap)">
          <div class="card"><div class="chead"><h3>법정보호종이 찍힌 것 같아요!</h3>
              ${d.prot.total ? `<span class="pill dg" style="font-size:10px;padding:0 7px">미검수 ${nf(d.prot.total)}편</span>` : ""}
              <div class="right">${d.prot.total ? `<span class="linkb" data-a="protall">${nf(d.prot.total)}편 차례로 검수 →</span>` : ""}</div></div>
            <div class="cbody" style="padding:4px 10px 6px"><div class="pqlist">${prot}</div></div></div>
          <div class="card"><div class="chead"><h3>베스트 컷</h3><div class="right">${H.best.total ? '<span class="linkb" data-best="0">자세히 →</span>' : ""}</div></div>
            <div class="cbody"><div class="bcuts">${cuts}</div></div></div>
        </div>
        <div class="grid2">
          <div class="card"><div class="chead"><h3>종 분포 변화</h3><div class="right"><span class="linkb" data-mon="all">모니터링에서 자세히 →</span></div></div>
            <div class="cbody" style="padding:8px 10px 6px"><div class="hchart" data-chart="all">${chart("all")}</div></div></div>
          <div class="card"><div class="chead"><h3>법정보호종 분포 변화</h3><div class="right"><span class="linkb" data-mon="prot">모니터링에서 자세히 →</span></div></div>
            <div class="cbody" style="padding:8px 10px 6px"><div class="hchart" data-chart="prot">${chart("prot")}</div></div></div>
        </div>
        <div class="ref-head"><span class="eyeb">참고 — 날씨 · 공지</span><span class="rule"></span><span class="fold" data-a="ref">${refOpen ? "접기 ▴" : "펼치기 ▾"}</span></div>
        ${refOpen ? `<div class="grid2 refbox"><div class="card"><div class="chead"><h3>무등산 날씨</h3><span class="sub">오늘</span></div><div class="cbody refw" id="h5-wx"><span class="sub">불러오는 중…</span></div></div>
          <div class="card"><div class="chead"><h3>공지</h3></div><div class="cbody refw" id="h5-nt"><span class="sub">불러오는 중…</span></div></div></div>` : ""}
      </div></div>`;
    bind();
    if (refOpen) loadRef();
  }

  /* 6개월 도표 — 목업 trendChart(오른쪽 끝 이름표 · 큰 값 숫자 · 점에 올리면 카메라별) */
  function series(kind) {
    const c = H.d.charts[kind] || { series: [] };
    const out = c.series.map((s, i) => ({ name: s.species, c: COLS[i % COLS.length], v: s.values, cams: s.cams }));
    if (c.others) out.push({ name: `그 외 ${c.others.n}종`, c: "#AEBCB3", v: c.others.values, cams: c.others.cams, dash: true });
    return out;
  }
  const niceMax = (v) => { for (const s of [4, 8, 12, 16, 20, 30, 40, 60, 80, 100, 120, 160, 200, 300, 400, 600, 800, 1000]) if (v <= s) return s; return Math.ceil(v / 500) * 500; };
  function chart(kind) {
    const ser = series(kind), months = H.d.months || [];
    if (!ser.length || !months.length) return '<div class="empty" style="padding:50px 0">확정된 기록이 없습니다.</div>';
    const mx = niceMax(Math.max(4, ...ser.map((s) => Math.max(...s.v))));
    const ticks = [0, mx / 4, mx / 2, mx * 3 / 4, mx].map((x) => Math.round(x * 10) / 10);
    const lab = Math.round(mx * 0.66), n = months.length;
    const w = 548, h = 282, L = 34, R = 92, T = 18, B = 30, pw = w - L - R, ph = h - T - B;
    const X = (i) => L + i * pw / Math.max(1, n - 1), Y = (v) => T + ph - v / mx * ph;
    let g = "";
    months.forEach((m, i) => {
      g += `<line x1="${X(i).toFixed(1)}" y1="${T}" x2="${X(i).toFixed(1)}" y2="${T + ph}" style="stroke:var(--mist)" stroke-width="1"></line>
        <text x="${X(i).toFixed(1)}" y="${T + ph + 15}" text-anchor="middle" style="font-size:10.5px;fill:var(--body)">${+m.slice(5)}월</text>`;
    });
    ticks.forEach((v) => {
      g += `<line x1="${L}" y1="${Y(v).toFixed(1)}" x2="${L + pw}" y2="${Y(v).toFixed(1)}" style="stroke:${v === 0 ? "var(--line)" : "var(--mist)"}" stroke-width="1"></line>
        <text x="${L - 7}" y="${(Y(v) + 3.5).toFixed(1)}" text-anchor="end" style="font-size:9.5px;font-family:var(--mono);fill:var(--sub)">${v}</text>`;
    });
    g += `<text x="0" y="${T - 7}" style="font-size:9.5px;fill:var(--silver)">영상 수 (편)</text>`;
    ser.forEach((s, si) => {
      g += `<path d="${s.v.map((v, i) => (i ? "L" : "M") + X(i).toFixed(1) + " " + Y(v).toFixed(1)).join(" ")}" fill="none" stroke="${s.c}" stroke-width="2" ${s.dash ? 'stroke-dasharray="4 3" ' : ""}stroke-linejoin="round" stroke-linecap="round"></path>`;
      s.v.forEach((v, i) => {
        g += `<circle cx="${X(i).toFixed(1)}" cy="${Y(v).toFixed(1)}" r="2.8" fill="${s.c}" style="stroke:var(--card)" stroke-width="1.5"></circle>`;
        if (!s.dash) g += `<circle class="pt" data-tp="${si}:${i}" cx="${X(i).toFixed(1)}" cy="${Y(v).toFixed(1)}" r="8" fill="transparent"></circle>`;
        if (v >= lab && !s.dash) g += `<text x="${X(i).toFixed(1)}" y="${(Y(v) - 7).toFixed(1)}" text-anchor="middle" style="font-size:9px;font-family:var(--mono);fill:${s.c}">${v}</text>`;
      });
    });
    const ends = ser.map((s, k) => ({ k, y0: Y(s.v[n - 1]), y: Y(s.v[n - 1]) })).sort((a, b) => a.y - b.y);
    for (let j = 1; j < ends.length; j++) if (ends[j].y - ends[j - 1].y < 11) ends[j].y = ends[j - 1].y + 11;
    ends.forEach((e) => {
      const s = ser[e.k];
      g += `<path d="M${(X(n - 1) + 4).toFixed(1)} ${e.y0.toFixed(1)} L${(X(n - 1) + 10).toFixed(1)} ${e.y.toFixed(1)}" fill="none" style="stroke:${s.c}" stroke-width="1.2"></path>
        <text x="${X(n - 1) + 13}" y="${(e.y + 3.5).toFixed(1)}" style="font-size:10.5px;fill:var(--ink)">${esc(s.name)} <tspan style="font-family:var(--mono);font-weight:600;fill:${s.dash ? "var(--sub)" : s.c}">${s.v[n - 1]}</tspan></text>`;
    });
    return `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="${kind === "prot" ? "법정보호종" : "종"} 분포 변화">${g}</svg>`;
  }

  let tipEl = null;
  function showTip(e, html) {
    if (!tipEl) { tipEl = document.createElement("div"); tipEl.className = "p5-tip"; document.body.appendChild(tipEl); }
    tipEl.innerHTML = html; tipEl.hidden = false;
    const x = Math.min(innerWidth - tipEl.offsetWidth - 10, e.clientX + 14), y = Math.min(innerHeight - tipEl.offsetHeight - 10, e.clientY + 12);
    tipEl.style.left = x + "px"; tipEl.style.top = y + "px";
  }
  const hideTip = () => { if (tipEl) tipEl.hidden = true; };

  function monFrom(kind, sp, month) {                               // H-25 · H-26 · H-32 · H-33 → 15 모니터링(홈에서)
    const ms = H.d.months || [];
    const p = { from: ms[0], to: ms[ms.length - 1], group: kind === "prot" ? "protected" : "all", back: "home" };
    if (sp) { p.species = sp; p.col = "site"; p.hl = `${+month.slice(5)}월`; }
    navigate("monitor", p);
  }

  function bind() {
    const root = document.querySelector(".home5"); if (!root) return;
    root.onclick = async (e) => {
      const a = e.target.closest("[data-a]"), go = e.target.closest("[data-go]"), pq = e.target.closest("[data-vid]"),
            bc = e.target.closest("[data-best]"), mon = e.target.closest("[data-mon]"), pt = e.target.closest("[data-tp]");
      if (pt) {
        const kind = pt.closest("[data-chart]").dataset.chart, [si, i] = pt.dataset.tp.split(":").map(Number), s = series(kind)[si];
        if (s && !s.dash) { hideTip(); monFrom(kind, s.name, H.d.months[i]); }
        return;
      }
      if (bc) return BEST.open(+bc.dataset.best || 0);
      if (mon) return monFrom(mon.dataset.mon);
      if (pq) return navigate("review", { status: "pending", protected: 1, sort: "grade", id: +pq.dataset.vid });    // H-13
      if (go) {
        const k = go.dataset.go;
        if (k === "pending") return navigate("review", { status: "pending", sort: "shot" });                    // H-7
        if (k === "hold") return navigate("hold");                                                               // H-8
        if (k === "done") return navigate("record");                                                             // H-4
        if (k === "species") return navigate("monitor", { group: "all", range: "all", row: "species", col: "none" });   // H-5
      }
      if (!a) return;
      const k = a.dataset.a;
      if (k === "resume") {                                                                                      // H-1
        const r = H.d.resume;
        if (r.ctx && r.ctx.params) return navigate("review", { ...r.ctx.params, ...(r.video_id ? { id: r.video_id } : {}) });
        return navigate("review", r.video_id ? { id: r.video_id } : { status: "pending", sort: "shot" });
      }
      if (k === "work") return navigate("work");                                                                 // H-2
      if (k === "protall") return navigate("review", { status: "pending", protected: 1, sort: "grade" });         // H-12
      if (k === "ref") { await PREFS.save("home", { ref: !(PREFS.get("home") || {}).ref }).catch((err) => ui.error(err.message)); return render(); }   // H-22
    };
    root.querySelectorAll(".hchart").forEach((box) => {
      box.onmousemove = (e) => {
        const pt = e.target.closest("[data-tp]"); if (!pt) return hideTip();
        const kind = box.dataset.chart, [si, i] = pt.dataset.tp.split(":").map(Number), s = series(kind)[si];
        if (!s) return hideTip();
        const cams = Object.entries(s.cams[i] || {}).sort((a, b) => b[1] - a[1]);
        const m = H.d.months[i];
        showTip(e, `<b>${esc(s.name)} · ${m.slice(0, 4)}년 ${+m.slice(5)}월 ${nf(s.v[i])}편</b>${cams.map(([c, n]) => `<div>${esc(c)}<span>${nf(n)}</span></div>`).join("") || '<div class="sub">기록 없음</div>'}<div class="sub">누르면 모니터링</div>`);
      };
      box.onmouseleave = hideTip;
    });
  }

  const WX = (c) => (c == null ? "" : c === 0 ? "맑음" : c <= 2 ? "구름 조금" : c === 3 ? "흐림" : c <= 48 ? "안개" : c <= 67 ? "비" : c <= 77 ? "눈" : c <= 82 ? "소나기" : c <= 86 ? "눈" : "뇌우");
  function loadRef() {
    const fill = (id, html) => { const el = document.getElementById(id); if (el) el.innerHTML = html; };
    api("/api/weather").then((w) => {
      if (!w || !w.ok || !w.current) return fill("h5-wx", '<span class="sub">날씨 정보를 가져오지 못했습니다 (인터넷 연결 확인).</span>');
      const d = w.daily || {};
      fill("h5-wx", `<span><b>${WX(w.current.weather_code)}</b> 지금 ${Math.round(w.current.temperature_2m)}°${d.temperature_2m_max ? ` · 최고 ${Math.round(d.temperature_2m_max[0])}° · 최저 ${Math.round(d.temperature_2m_min[0])}°` : ""}</span>
        ${d.precipitation_probability_max ? `<span>강수확률 ${d.precipitation_probability_max[0]}%</span>` : ""}<span class="sub">기상 자료 open-meteo</span>`);
    }).catch(() => fill("h5-wx", '<span class="sub">날씨 정보를 가져오지 못했습니다.</span>'));
    api("/api/notices").then((n) => {
      const it = (n && n.items) || [];
      fill("h5-nt", it.length ? it.slice(0, 4).map((x) => `<span><b>${esc((x.date || "").slice(5))}</b> <a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a></span>`).join("") : '<span class="sub">공지를 가져오지 못했습니다.</span>');
    }).catch(() => fill("h5-nt", '<span class="sub">공지를 가져오지 못했습니다.</span>'));
  }

  /* ---------------------------------------------------------------- 02 베스트 컷 상세 창 */
  const B = (window.BEST = { half: null, sp: null, idx: 0, d: null, fi: 0, play: null, rate: 1, noVid: new Set() });
  /* 0929(사용자 02:54): 베스트 컷은 원본 영상으로 — 서버 화면은 서버 보관소 원본, 프로그램 · 한 PC 는 이 PC 원본(없으면 서버에서 받아 둠).
     원본이 없거나 브라우저가 못 여는 형식(AVI 등)이면 전처럼 프레임(1초 1장)으로 */
  const origUrl = (v) => (window.ENV && ENV.mode === "server") ? `/api/videos/${v.video_id}/original`
    : `/api/uploads/original-file/${v.video_id}?h=${encodeURIComponent(v.file_hash || "")}`;
  const vidMode = (v) => v && !B.noVid.has(v.video_id);
  const vidEl = () => document.querySelector(".best5 .bc-vid");
  const halfLabel = (h) => (!h || h === "none" ? "날짜 없음" : `${h.slice(0, 4)} ${h.slice(4) === "H1" ? "상반기" : "하반기"}`);

  B.open = async (idx, opt) => {
    B.half = (opt && opt.half) || (H.best && H.best.half) || null; B.sp = null; B.idx = idx || 0;
    await B.load();
  };
  B.load = async () => {
    const q = new URLSearchParams(); if (B.half) q.set("half", B.half); if (B.sp) q.set("species", B.sp);
    try { B.d = await api("/api/best?" + q); } catch (e) { ui.error(e.message); return; }
    B.half = B.d.half;
    if (B.idx >= B.d.items.length) B.idx = Math.max(0, B.d.items.length - 1);
    B.fi = 0; stop(); drawOv();
  };
  const cur = () => (B.d && B.d.items[B.idx]) || null;
  const nFr = (v) => Math.max(1, v.n_frames || 1);
  function stop() { if (B.play) { clearInterval(B.play); B.play = null; } }
  function close() { stop(); const w = document.querySelector(".p5-ov.best5"); if (w) w.remove(); removeEventListener("keydown", onKey, true); }

  function stripH(v) {
    const n = nFr(v), bars = [];
    for (let i = 0; i < n; i++) bars.push(`<i class="${i === v.frame_idx ? "on" : ""}" style="height:${i === v.frame_idx ? 100 : 45}%"></i>`);
    return bars.join("") + `<span class="head" style="left:${(B.fi / Math.max(1, n - 1) * 100).toFixed(1)}%"></span>`;
  }
  function drawOv() {
    let w = document.querySelector(".p5-ov.best5");
    if (!w) { w = document.createElement("div"); w.className = "p5-ov best5"; document.body.appendChild(w); addEventListener("keydown", onKey, true); w.onclick = onClick; }
    const d = B.d, list = d.items, v = cur();
    const strip = list.map((x, i) => `<div class="bst${i === B.idx ? " on" : ""}" data-i="${i}" style="background-image:url('/api/videos/${x.video_id}/frames/${x.frame_idx || 0}.jpg')"><b>${esc(x.species)}</b><span class="dur">${fmtDur(x)}</span></div>`).join("");
    let body;
    if (!v) body = `<div class="emptyb">이 조건의 베스트 컷이 없습니다.${d.pending ? ` (선명도 계산 중 ${nf(d.pending)}편 — 잠시 뒤 다시 여세요)` : ""}</div>`;
    else {
      const playing = !!B.play, n = nFr(v);
      const g = GRADE(v.grade), legal = [g && g !== "관찰종" ? g : "", v.natmon ? "천연기념물" : ""].filter(Boolean).join(" · ");
      const stage = vidMode(v)
        ? `<div class="bcstage bcv"><video class="bc-vid" src="${origUrl(v)}" controls autoplay playsinline preload="auto"></video>
            <span class="bcnav l" data-nav="-1">이전</span><span class="bcnav r" data-nav="1">다음</span></div>`
        : `<div class="bcstage" data-a="play"><div class="dt-fit"><img class="bc-img" src="/api/videos/${v.video_id}/frames/${playing ? B.fi : (B.fi || v.frame_idx || 0)}.jpg" alt=""></div>
            <div class="hud"><span class="hudchip" id="bcTime">${fmtT(B.fi)} / ${fmtT(n - 1)}</span>${playing ? '<span class="hudchip">재생 중</span>' : ""}</div>
            <span class="bcnav l" data-nav="-1">이전</span><span class="bcnav r" data-nav="1">다음</span></div>
          <div class="plbar"><button type="button" class="tbtn" data-a="play">${playing ? "정지" : "재생"}</button><div class="strip" data-a="seek">${stripH(v)}</div>
            <select class="sel bc-rate">${[0.5, 1, 2].map((r) => `<option value="${r}"${r === B.rate ? " selected" : ""}>${r}×</option>`).join("")}</select></div>`;
      body = `<div class="bcl">
          ${stage}
          <div class="bstrip">${strip}</div></div>
        <div class="plside">
          <div class="sect"><h4>관측 정보</h4><div class="bctitle"><b>${esc(v.species)}</b><i>${esc(v.sci_name || "")}${v.group ? ` (${esc(v.group)})` : ""}</i></div>
            <div class="fm"><span>법정보호종 여부</span><b class="${legal ? "dgv" : "t"}">${esc(legal || "해당없음")}</b></div>
            <div class="fm"><span>개체수</span><b>${nf(v.count)}</b></div>
            <div class="fm"><span>촬영 일시</span><b>${v.shot_at ? `${ymd(v.shot_at)} (${wday(v.shot_at)}) ${hm(v.shot_at)}` : "—"}</b></div></div>
          <div class="sect"><h4>위치 정보</h4><div class="fm"><span>카메라</span><b class="t">${esc(v.camera || "미지정")}</b></div>
            <div class="fm"><span>위경도</span><b>${v.pos ? `${v.pos.y}, ${v.pos.x}` : "미등록"}</b></div>
            <div class="fm"><span>설치 기간</span><b>${v.deploy ? `${v.deploy.from.slice(5)} ~ ${v.deploy.to ? v.deploy.to.slice(5) : "지금"}` : "—"}</b></div></div>
          <div class="sect"><h4>판독 정보</h4><div class="fm"><span>AI 판정</span><b class="t">${esc(v.ai.species || "—")} (${pct(v.ai.conf)})</b></div>
            <div class="fm"><span>확인자</span><b class="t">${esc(v.confirmed_by || "—")}</b></div>
            <div class="fm"><span>영상</span><b class="lnk" data-a="play">${esc(v.filename)}</b></div></div>
        </div>`;
    }
    const sps = d.species || [];
    w.innerHTML = `<div class="p5m"><div class="mh"><h2>베스트 컷</h2><span class="sub">${nf(list.length)}편 중 ${list.length ? B.idx + 1 : 0}번째</span>
        <select class="sel bc-half" style="margin-left:12px">${(d.halves.length ? d.halves : [B.half || "none"]).map((h) => `<option value="${esc(h)}"${h === B.half ? " selected" : ""}>${esc(halfLabel(h))}</option>`).join("")}</select>
        <select class="sel bc-sp"><option value="">종 전체</option>${sps.map(([s, n]) => `<option value="${esc(s)}"${s === B.sp ? " selected" : ""}>${esc(s)} (${n})</option>`).join("")}</select>
        <button type="button" class="x" data-a="close" title="닫기">×</button></div>
      <div class="mb">${body}</div>
      <div class="mf">${v ? '<button type="button" class="btn ghost" data-a="del">베스트 컷에서 삭제</button><button type="button" class="btn primary" data-a="review" style="margin-left:auto">해당 영상 검수</button>' : ""}</div></div>`;
    w.querySelector(".bc-half").onchange = (e) => { B.half = e.target.value; B.sp = null; B.idx = 0; B.load(); };
    w.querySelector(".bc-sp").onchange = (e) => { B.sp = e.target.value || null; B.idx = 0; B.load(); };
    const rt = w.querySelector(".bc-rate"); if (rt) rt.onchange = (e) => { B.rate = +e.target.value; if (B.play) { stop(); play(); } };
    const on = w.querySelector(".bst.on"); if (on) on.scrollIntoView({ block: "nearest", inline: "nearest" });
    const ve = w.querySelector(".bc-vid");
    if (ve && v) {
      const id = v.video_id;
      ve.onerror = () => {                                            // 원본이 없음 · 못 여는 형식 → 프레임으로
        if (!cur() || cur().video_id !== id || B.noVid.has(id)) return;
        B.noVid.add(id);
        ui.toast({ tone: "info", title: "원본 영상을 재생할 수 없어 프레임으로 보여 드립니다", sub: v.filename, ms: 3000 });
        drawOv();
      };
    }
  }
  const fmtT = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  const fmtDur = (v) => fmtT(Math.max(0, (v.duration_sec != null ? Math.round(v.duration_sec) : nFr(v) - 1)));
  function showFrame() {
    const v = cur(); if (!v) return;
    const im = document.querySelector(".best5 .bc-img"); if (im) im.src = `/api/videos/${v.video_id}/frames/${B.fi}.jpg`;
    const t = document.getElementById("bcTime"); if (t) t.textContent = `${fmtT(B.fi)} / ${fmtT(nFr(v) - 1)}`;
    const s = document.querySelector(".best5 .strip"); if (s) s.innerHTML = stripH(v);
  }
  function play() {                                                  // H-49 · H-45 — 보관소 프레임 연속 재생(1초 1장)
    const v = cur(); if (!v) return;
    const ve = vidEl(); if (ve) { if (ve.paused) ve.play().catch(() => {}); else ve.pause(); return; }   // 0929: 원본 영상이면 재생 · 멈춤
    if (B.play) { stop(); return drawOv(); }
    const n = nFr(v);
    for (let i = 0; i < n; i++) { const im = new Image(); im.src = `/api/videos/${v.video_id}/frames/${i}.jpg`; }
    if (B.fi >= n - 1) B.fi = 0;
    B.play = setInterval(() => { if (!document.querySelector(".best5")) return stop(); B.fi = (B.fi + 1) % n; showFrame(); }, 1000 / B.rate);
    drawOv();
  }
  function nav(dx) { const n = B.d.items.length; if (!n) return; stop(); B.idx = (B.idx + dx + n) % n; B.fi = 0; drawOv(); }
  async function onClick(e) {
    const w = e.currentTarget;
    if (e.target === w) return close();
    const nv = e.target.closest("[data-nav]"); if (nv) { e.stopPropagation(); return nav(+nv.dataset.nav); }
    const st = e.target.closest(".bst"); if (st) { stop(); B.idx = +st.dataset.i; B.fi = 0; return drawOv(); }
    const sk = e.target.closest('[data-a="seek"]');
    if (sk) { const v = cur(), r = sk.getBoundingClientRect(); B.fi = Math.round(Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * (nFr(v) - 1)); return showFrame(); }
    const a = e.target.closest("[data-a]"); if (!a) return;
    const k = a.dataset.a, v = cur();
    if (k === "close") return close();
    if (k === "play") return play();
    if (k === "review" && v) { close(); return navigate("review", { id: v.video_id }); }    // H-48
    if (k === "del" && v) {                                                                               // H-46 · N-12
      try {
        const r = await api(`/api/best/${v.video_id}/exclude`, { method: "POST" });
        ui.toast({ title: "베스트 컷에서 삭제했습니다", sub: `${v.species} · ${v.filename} — 영상 · 기록은 그대로`, undo: r.undo_id });
        await B.load(); if (document.querySelector(".home5")) window.viewHome();
      } catch (err) { ui.error(err.message); }
    }
  }
  function onKey(e) {
    if (!document.querySelector(".best5") || document.querySelector(".ui-dlgwrap")) return;
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); return close(); }
    if (e.key === "ArrowLeft") { e.preventDefault(); e.stopPropagation(); return nav(-1); }
    if (e.key === "ArrowRight") { e.preventDefault(); e.stopPropagation(); return nav(1); }
    if (e.key === " ") { e.preventDefault(); e.stopPropagation(); return play(); }
  }
  ui.onUndo && ui.onUndo(() => { if (document.querySelector(".best5")) B.load(); if (document.querySelector(".home5")) window.viewHome(); });
})();
