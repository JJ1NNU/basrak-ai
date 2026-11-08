/* S5d: 13 모니터링 · 14 조건 설정 · 15 모니터링(홈에서) — 0924 목업 monitorFrame.
   한 응답(GET /api/stats/series)으로 도표 · 집계표 · 시간대별 표 · 타일. 조사기록(확정분)만 센다.
   주소 #monitor?row · col · value · range · from · to · site · species · group · daynight (+ back=home · hl=행 이름 = 15)
   [통계](M-13 · 63, 0927b 「자주 보는 통계」 → 「통계」) = GET · POST · DELETE /api/stats/presets. 도표 점(M-15) · 집계표 칸(M-20) ·
   [원자료 조회](M-22) · 시간대 칸(M-23, hour) → 11 조사기록(같은 조건). [집계표 내보내기](M-21) = GET /api/stats/export.xlsx.
   0927: 종 축은 세부 종(미동정 상위 분류군은 종 축에서 뺌, #17) · 행 「시간대」 · 값 「영상 비율」(선 그래프, y = 해당 시간대 영상 비율) ·
   아래 표 = 카메라 위치별 영상 수(세로 카메라 · 가로 세부 종, #18) · 집계표 숫자 가운데(#20) */
(function () {
  const M = (window.MONITOR = {});
  const esc = (s) => ui.esc(s == null ? "" : String(s));
  const nf = (n) => (n == null ? "—" : Number(n).toLocaleString("ko-KR", { maximumFractionDigits: 2 }));
  const EMPTY = "빈영상";
  const $v = () => document.getElementById("view");
  const PKEYS = ["row", "col", "value", "range", "from", "to", "site", "species", "group", "daynight"];
  const DEF = { row: "month", col: "species", value: "videos", range: "last12m", group: "mammal", daynight: "all" };
  const ROWS = [["day", "일"], ["month", "월"], ["season", "계절"], ["half", "반기"], ["year", "연"], ["hour", "시간대"], ["site", "카메라"],
                ["species", "종"], ["taxon", "분류군"], ["daynight", "주야"], ["confirmer", "확인자"]];
  const COLS = [["none", "없음"], ["species", "종"], ["taxon", "분류군"], ["site", "카메라"], ["daynight", "주야"], ["year", "연도"]];
  const VALS = [["videos", "영상 수"], ["individuals", "개체수"], ["species_n", "종 수"], ["daily_mean", "일평균"], ["ratio", "영상 비율"]];
  const RANGES = [["last12m", "최근 12개월"], ["last6m", "최근 6개월"], ["this_year", "올해"], ["last_year", "지난해"], ["all", "전체 기간"]];
  const GROUPS = [["all", "전체 종"], ["mammal", "포유류"], ["bird", "조류"], ["protected", "법정보호종"]];   // 0927b #13: 전체 종을 맨 앞
  const DN = [["all", "주야 전체"], ["day", "주간"], ["night", "야간"]];
  const TIME = ["day", "month", "season", "half", "year"];
  const PAL = ["var(--c1)", "var(--c2)", "var(--c3)", "var(--c4)", "var(--c5)", "var(--c6)"];
  const lab = (L, k) => (L.find((x) => x[0] === k) || [k, k])[1];
  const S = { p: {}, d: null };
  /* 0927b(사용자 17:54 #33): 조건 설정 창에서 사람이 고른 조회 범위(기간 · 카메라 · 종 · 주야)는 통계를 바꿔도 그대로 둔다.
     통계는 집계 기준(행 · 열 · 값)과 그 통계가 정한 범위만 바꾼다. [초기화]하면 비움 */
  const SCOPE = ["range", "from", "to", "site", "species", "group", "daynight"];
  /* 0928(사용자 #23): 카메라 위치별 영상 수 — 표만 포유류 · 조류 · 전체 종으로 바꿔 본다(위 조건의 종 구분과 따로, 이 창 안에서 기억) */
  const CAMG = [["mammal", "포유류"], ["bird", "조류"], ["all", "전체 종"]];
  const camG = () => S.camg || (["mammal", "bird", "all"].includes(cur().group) ? cur().group : "all");
  const USER = new Set();

  async function viewMonitor(p) {
    S.p = { ...(p || {}) };
    await DETAIL.species();
    S.cams = await activeSites();                                            // 0927b #27: 새로 등록한 조사지점도
    const q = {};
    PKEYS.forEach((k) => { if (S.p[k] != null && S.p[k] !== "") q[k] = S.p[k]; });
    q.cam_group = camG();
    let d, pr;
    try { [d, pr] = await Promise.all([api("/api/stats/series?" + new URLSearchParams(q)), api("/api/stats/presets").catch(() => [])]); }
    catch (e) { ui.error(e.message); return; }
    S.d = d; S.presets = pr || [];
    render();
  }
  window.viewMonitor = viewMonitor;
  const cur = () => ({ ...DEF, ...Object.fromEntries(PKEYS.filter((k) => S.p[k] != null && S.p[k] !== "").map((k) => [k, S.p[k]])) });
  function go(np) {
    const out = {};
    Object.entries(np).forEach(([k, v]) => { if (v != null && v !== "" && DEF[k] !== v) out[k] = v; });
    if (S.p.back) { out.back = S.p.back; }
    navigate("monitor", out);
  }

  /* ---------------------------------------------------------------- 조건 글 · 칸 → 조사기록 조건 */
  const camName = (id) => ((S.cams || []).find((c) => String(c.id) === String(id)) || {}).folder_name || id;
  const camId = (name) => ((S.cams || []).find((c) => c.folder_name === name) || {}).id;
  function condText() {
    const c = cur(), P = S.d.params || {};
    const per = P.from || P.to ? `${(P.from || "…").slice(0, 7)} ~ ${(P.to || "…").slice(0, 7)}` : "전체 기간";
    const cams = c.site ? String(c.site).split(",").map(camName).join(", ") : "카메라 전체";
    const who = c.species ? `<b class="hlsp">${esc(c.species)}</b>` : `<b>${esc(lab(GROUPS, c.group))}</b>`;
    return `<b>${esc(per)}</b> · ${esc(cams)} · ${who} · ${esc(lab(DN, c.daynight))}`;          // 0927b #34: 「— 월 × 종 · 영상 수」 뺌
  }
  function baseQ() {                                        // 조회 범위 → 조사기록 조건
    const c = cur(), P = S.d.params || {}, o = {};
    if (P.from) o.from = P.from; if (P.to) o.to = P.to;
    if (c.site) o.camera = c.site;
    if (c.species) o.species = c.species;
    if (c.group && c.group !== "all" && !c.species) o.group = c.group;
    if (c.daynight && c.daynight !== "all") o.daynight = c.daynight;
    if (!o.from && !o.to) o.all = 1;
    return o;
  }
  const SB = [["02-04", "봄"], ["05-05", "여름"], ["08-07", "가을"], ["11-07", "겨울"]];
  const dayBefore = (s) => { const d = new Date(s + "T00:00:00"); d.setDate(d.getDate() - 1); return d.toISOString().slice(0, 10); };
  const lastDay = (ym) => { const d = new Date(+ym.slice(0, 4), +ym.slice(5, 7), 0); return `${ym}-${String(d.getDate()).padStart(2, "0")}`; };
  function keyQ(dim, k) {                                   // 칸 이름 → 조건(null = 조사기록으로 좁힐 수 없음)
    if (k == null || dim === "none") return {};
    if (TIME.includes(dim)) {
      if (k === "날짜 없음") return { months: "none" };
      let f, t;
      if (dim === "day") f = t = k;
      if (dim === "month") { f = `${k}-01`; t = lastDay(k); }
      if (dim === "year") { f = `${k}-01-01`; t = `${k}-12-31`; }
      if (dim === "half") { const y = k.slice(0, 4); [f, t] = k.includes("상") ? [`${y}-01-01`, `${y}-06-30`] : [`${y}-07-01`, `${y}-12-31`]; }
      if (dim === "season") {
        const y = +k.slice(0, 4), i = SB.findIndex((s) => s[1] === k.slice(5)); if (i < 0) return null;
        f = `${y}-${SB[i][0]}`; t = dayBefore(i < 3 ? `${y}-${SB[i + 1][0]}` : `${y + 1}-${SB[0][0]}`);
      }
      return { from: f, to: t, _t: 1 };
    }
    if (dim === "hour") return /^\d{2}시$/.test(k) ? { hour: k.slice(0, 2) } : null;
    if (dim === "site") { const id = camId(k); return id ? { camera: String(id) } : null; }
    if (dim === "species") return k === "그 외" ? null : { species: k, group: "" };
    if (dim === "daynight") return k === "야간" ? { daynight: "night" } : k === "주간" ? { daynight: "day" } : null;
    if (dim === "taxon") return { taxon: k, group: "" };
    return null;                                             // 확인자
  }
  function drill(rk, ck, hour) {
    const c = cur();
    const a = rk === undefined ? {} : keyQ(c.row, rk), b = keyQ(c.col, ck);
    if (a === null || b === null) return false;
    const o = { ...baseQ() };
    if (hour) o.hour = hour;
    for (const x of [a, b]) {
      if (x._t) {                                            // 기간 칸은 조회 범위와 겹치는 곳만
        o.from = !o.from || x.from > o.from ? x.from : o.from; o.to = !o.to || x.to < o.to ? x.to : o.to; delete o.all;
      } else Object.assign(o, x);
    }
    delete o._t;
    Object.keys(o).forEach((k) => { if (o[k] === "") delete o[k]; });
    if (o.months) { delete o.from; delete o.to; delete o.all; }
    navigate("record", o);
    return true;
  }
  M.drill = drill; M.keyQ = keyQ;

  /* ---------------------------------------------------------------- 화면 */
  function render() {
    const d = S.d, c = cur();
    const title = `${lab(ROWS, c.row)}별 ${c.col === "none" ? "" : lab(COLS, c.col) + " "}${lab(VALS, c.value)}`;
    const home = S.p.back === "home";
    const pill = home && S.p.hl ? `<span class="pill navy">${esc((c.species ? c.species + " · " : "") + S.p.hl)}</span>` : "";
    const sameP = (a) => { const x = { ...DEF, ...a }; return PKEYS.every((k) => USER.has(k) || String(x[k] ?? "") === String(c[k] ?? "")); };
    const canShared = window.ME && ["approver", "admin"].includes(ME.role);
    $v().innerHTML = `<div class="hv mon">
      <div class="ph"><h3>모니터링</h3>
        <div class="right">${home ? '<button type="button" class="btn" data-a="home">홈으로</button>' : ""}
          <button type="button" class="btn" data-a="xlsx">집계표 내보내기</button>
          <button type="button" class="btn" data-a="raw">원자료 조회</button></div></div>
      <div class="mon-body">
        <div class="card mon-cond"><div class="qsum"><span class="qlab">현재 조건</span><span class="qtext">${condText()}</span>${pill}
            <div class="right"><button type="button" class="btn primary" data-a="cond">조건 설정</button>
              <button type="button" class="btn ghost" data-a="reset">초기화</button></div></div>
          <div class="saved"><span class="eyeb">통계</span>
            ${S.presets.map((x) => `<span class="schip${sameP(x.params) ? " on" : ""}" data-pr="${x.id}" title="${x.shared ? "모든 계정" : "내 것"}">${esc(x.name)}${x.mine || (x.shared && canShared) ? `<i class="del" data-del="${x.id}" title="지우기">×</i>` : ""}</span>`).join("")}
            <span class="schip add" data-a="save">＋ 현재 조건 저장</span></div></div>
        <div class="mon-grid">
          <div class="card mon-chart"><div class="chead"><h3>${esc(title)}</h3><div class="right">${legendH()}
              <button type="button" class="btn tiny" data-a="zoom">확대</button></div></div>
            <div class="cbody">${chartH()}</div></div>
          <div class="card mon-piv"><div class="chead"><h3>집계표</h3><span class="sub">${esc(lab(VALS, c.value))}${c.value === "daily_mean" && d.exposure_days ? ` · 카메라-일 ${nf(d.exposure_days)}` : ""}</span></div>
            <div class="pivwrap">${pivotH()}</div></div>
        </div>
        <div class="card mon-hm"><div class="chead"><h3>카메라 위치별 영상 수</h3><div class="right"><span class="vseg mcg">${CAMG.map(([k, l]) => `<span class="${camG() === k ? "on" : ""}" data-camg="${k}">${l}</span>`).join("")}</span></div></div>
          <div class="cbody">${camH()}</div></div>
        <div class="tiles mon-tiles" style="grid-template-columns:repeat(4,1fr)">
          <div class="tile"><div class="k">총 영상 (빈영상 포함)</div><div class="v">${nf(d.tiles.videos)}<u>편</u></div></div>
          <div class="tile"><div class="k">총 개체수</div><div class="v">${nf(d.tiles.individuals)}<u>개체</u></div></div>
          <div class="tile"><div class="k">종 수${c.species ? "" : ` (${esc(lab(GROUPS, c.group))})`}</div><div class="v">${nf(d.tiles.species_n)}<u>종</u></div></div>
          <div class="tile go" data-a="night"><div class="k">야간 비율<span class="ar nlk">야간영상만 보기</span></div><div class="v">${d.tiles.night_ratio == null ? "—" : nf(d.tiles.night_ratio)}<u>%</u></div></div>
        </div>
      </div></div>`;
    const v = $v().querySelector(".mon");
    v.onclick = onClick;
    bindChart(v.querySelector(".mon-chart .cbody"));
  }

  /* 도표 — 시간 행이면 꺾은선(끝에 직접 이름), 아니면 가로 누적 막대. 빈영상은 그리지 않는다 */
  const tok = (v) => { const m = /^var\((--[\w-]+)\)$/.exec(v); return m ? (getComputedStyle(document.documentElement).getPropertyValue(m[1]).trim() || "#2a78d6") : v; };
  const colorOf = (i, name) => tok(name === "그 외" ? "var(--c-etc)" : PAL[i % PAL.length]);   // SVG 속성에는 실제 색
  function legendH() {
    const s = S.d.chart.series; if (s.length < 2) return "";
    return `<span class="mlg">${s.map((x, i) => `<span><i style="background:${colorOf(i, x.name)}"></i>${esc(x.name)}</span>`).join("")}</span>`;
  }
  function niceMax(v) {
    if (v <= 0) return 1;
    const p = Math.pow(10, Math.floor(Math.log10(v))), n = v / p;
    return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p;
  }
  function chartH(big) {
    const ch = S.d.chart, x = ch.x || [], ser = ch.series || [];
    if (!x.length || !ser.length) return '<div class="wk-empty">조건에 맞는 확정 기록이 없습니다.</div>';
    if (ch.kind === "line") {                              // 날짜 없는 기록은 표에만(선이 끝에서 튀지 않게)
      const keep = x.map((k, i) => (k === "날짜 없음" ? -1 : i)).filter((i) => i >= 0);
      if (!keep.length) return '<div class="wk-empty">촬영 날짜가 있는 기록이 없습니다.</div>';
      return lineH(keep.map((i) => x[i]), ser.map((s) => ({ ...s, values: keep.map((i) => s.values[i]) })), big);
    }
    return barH(x, ser, big);
  }
  function lineH(x, ser, big) {
    const W = big ? 1100 : 760, H = big ? 460 : 300, L = 40, R = 104, T = cur().value === "ratio" ? 22 : 12, B = 26;
    const pw = W - L - R, ph = H - T - B, n = x.length;
    const mx = niceMax(Math.max(0, ...ser.flatMap((s) => s.values.map((v) => v || 0))));
    const X = (i) => L + (n === 1 ? pw / 2 : i * pw / (n - 1)), Y = (v) => T + ph - (v || 0) / mx * ph;
    const hl = S.p.hl != null ? x.indexOf(S.p.hl) : -1;
    let g = "";
    if (hl >= 0) g += `<rect x="${(X(hl) - pw / Math.max(1, n - 1) / 2).toFixed(1)}" y="${T}" width="${(pw / Math.max(1, n - 1)).toFixed(1)}" height="${ph}" fill="#E7F2EB"></rect>`;
    for (let k = 0; k <= 4; k++) {
      const v = mx * k / 4, y = Y(v);
      g += `<line x1="${L}" y1="${y.toFixed(1)}" x2="${L + pw}" y2="${y.toFixed(1)}" class="gl${k ? "" : " base"}"></line><text x="${L - 6}" y="${(y + 3.5).toFixed(1)}" text-anchor="end" class="ax">${nf(+v.toFixed(2))}</text>`;
    }
    const step = Math.ceil(n / (big ? 24 : 12));
    x.forEach((k, i) => { if (i % step === 0 || i === n - 1) g += `<text x="${X(i).toFixed(1)}" y="${T + ph + 16}" text-anchor="middle" class="ax${i === hl ? " on" : ""}">${esc(shortKey(k))}</text>`; });
    ser.forEach((s, j) => {
      const d = s.values.map((v, i) => `${i ? "L" : "M"}${X(i).toFixed(1)} ${Y(v).toFixed(1)}`).join(" ");
      g += `<path d="${d}" fill="none" stroke="${colorOf(j, s.name)}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"></path>`;
    });
    const ends = ser.map((s, j) => ({ j, y0: Y(s.values[n - 1]), y: Y(s.values[n - 1]) })).sort((a, b) => a.y - b.y);
    for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 12) ends[i].y = ends[i - 1].y + 12;
    let lim = T + ph;                                        // 아래로 밀린 이름은 축 위로 되돌림
    for (let i = ends.length - 1; i >= 0; i--) { if (ends[i].y > lim) ends[i].y = lim; lim = ends[i].y - 12; }
    ends.forEach((e) => {
      const s = ser[e.j];
      g += `<circle cx="${X(n - 1).toFixed(1)}" cy="${e.y0.toFixed(1)}" r="3.5" fill="${colorOf(e.j, s.name)}" stroke="#fff" stroke-width="2"></circle>
        <text x="${X(n - 1) + 8}" y="${(e.y + 3.5).toFixed(1)}" class="el">${esc(s.name)} <tspan class="ev">${nf(s.values[n - 1])}</tspan></text>`;
    });
    if (cur().value === "ratio") g += `<text x="${L}" y="${T - 2}" class="ax yt">해당 시간대 영상 비율(%)</text>`;
    g += `<line class="xh" x1="0" x2="0" y1="${T}" y2="${T + ph}" style="display:none"></line><g class="xhd"></g>`;
    g += `<rect class="hit" x="${L}" y="${T}" width="${pw}" height="${ph}" fill="transparent"></rect>`;
    M._geo = { kind: "line", X, Y, n, L, pw, T, ph, x, ser };
    return `<div class="mchart"><svg viewBox="0 0 ${W} ${H}" class="msvg" role="img" aria-label="도표">${g}</svg><div class="mtip" hidden></div></div>`;
  }
  function barH(x, ser, big) {
    const stackOk = S.d.params && cur().value !== "species_n";
    const rows = x.map((k, i) => ({ k, vals: ser.map((s) => s.values[i] || 0) }));
    const tot = rows.map((r) => (stackOk ? r.vals.reduce((a, b) => a + b, 0) : Math.max(0, ...r.vals)));
    const mx = niceMax(Math.max(0, ...tot));
    const bh = 18, gap = 8, L = 96, R = 60, W = big ? 1100 : 760, T = 4;
    const H = T + rows.length * (bh + gap) + 20, pw = W - L - R;
    let g = "";
    rows.forEach((r, i) => {
      const y = T + i * (bh + gap);
      g += `<text x="${L - 8}" y="${y + bh / 2 + 4}" text-anchor="end" class="ax"><title>${esc(r.k)}</title>${esc(cut(shortKey(r.k)))}</text>`;
      let x0 = L;
      (stackOk ? r.vals : [tot[i]]).forEach((v, j) => {
        if (!v) return;
        const w = Math.max(1, v / mx * pw);
        g += `<rect x="${x0.toFixed(1)}" y="${y}" width="${Math.max(1, w - 2).toFixed(1)}" height="${bh}" rx="2" fill="${stackOk ? colorOf(j, ser[j].name) : colorOf(0, "")}" data-r="${i}" data-s="${stackOk ? j : -1}"></rect>`;
        x0 += w;
      });
      g += `<text x="${x0 + 6}" y="${y + bh / 2 + 4}" class="ev">${nf(tot[i])}</text>`;
    });
    M._geo = { kind: "bar", x, ser };
    return `<div class="mchart"><svg viewBox="0 0 ${W} ${H}" class="msvg" role="img" aria-label="도표">${g}</svg><div class="mtip" hidden></div></div>`;
  }
  const cut = (t) => (String(t).length > 11 ? String(t).slice(0, 10) + "…" : t);
  const shortKey = (k) => (/^\d{4}-\d{2}$/.test(k) ? k.slice(2) : /^\d{4}-\d{2}-\d{2}$/.test(k) ? k.slice(5) : k);

  function bindChart(box) {                                 // 가로선 + 알림 칸(꺾은선) · 막대 알림 칸 · 누르면 조사기록(M-15)
    if (!box) return;
    const svg = box.querySelector(".msvg"), tip = box.querySelector(".mtip"); if (!svg) return;
    const geo = M._geo;
    const pt = (e) => { const r = svg.getBoundingClientRect(), vb = svg.viewBox.baseVal; return { x: (e.clientX - r.left) * vb.width / r.width, y: (e.clientY - r.top) * vb.height / r.height, r }; };
    const showTip = (e, html) => {
      tip.innerHTML = html; tip.hidden = false;
      const br = box.getBoundingClientRect();
      tip.style.left = Math.min(e.clientX - br.left + 14, br.width - tip.offsetWidth - 4) + "px"; tip.style.top = (e.clientY - br.top + 10) + "px";
    };
    if (geo.kind === "line") {
      const hit = svg.querySelector(".hit"), xh = svg.querySelector(".xh"), dots = svg.querySelector(".xhd");
      const idx = (e) => { const p = pt(e); return Math.max(0, Math.min(geo.n - 1, Math.round((p.x - geo.L) / (geo.pw / Math.max(1, geo.n - 1))))); };
      hit.onmousemove = (e) => {
        const i = idx(e), X = geo.X(i);
        xh.setAttribute("x1", X); xh.setAttribute("x2", X); xh.style.display = "";
        dots.innerHTML = geo.ser.map((s, j) => `<circle cx="${X}" cy="${geo.Y(s.values[i])}" r="4" fill="${colorOf(j, s.name)}" stroke="#fff" stroke-width="2"></circle>`).join("");
        const rows = geo.ser.map((s, j) => ({ s, j })).sort((a, b) => (b.s.values[i] || 0) - (a.s.values[i] || 0));
        const u = cur().value === "ratio" ? "%" : "";
        showTip(e, `<b>${esc(geo.x[i])}</b>${rows.map(({ s, j }) => `<div><i style="background:${colorOf(j, s.name)}"></i>${esc(s.name)}<span>${nf(s.values[i])}${u}</span></div>`).join("")}`);
      };
      hit.onmouseleave = () => { xh.style.display = "none"; dots.innerHTML = ""; tip.hidden = true; };
      hit.onclick = (e) => { const i = idx(e); if (!drill(geo.x[i], null)) ui.toast({ tone: "info", title: "이 칸은 조사기록으로 좁힐 수 없습니다" }); };
      hit.style.cursor = "pointer";
    } else {
      svg.querySelectorAll("rect[data-r]").forEach((r) => {
        const i = +r.dataset.r, j = +r.dataset.s, s = j >= 0 ? geo.ser[j] : null;
        r.onmousemove = (e) => showTip(e, `<b>${esc(geo.x[i])}</b>${s ? `<div><i style="background:${colorOf(j, s.name)}"></i>${esc(s.name)}<span>${nf(s.values[i])}</span></div>` : ""}`);
        r.onmouseleave = () => { tip.hidden = true; };
        r.onclick = () => { if (!drill(geo.x[i], s && s.name !== "그 외" ? s.name : null)) ui.toast({ tone: "info", title: "이 칸은 조사기록으로 좁힐 수 없습니다" }); };
        r.style.cursor = "pointer";
      });
    }
  }

  function pivotH() {
    const d = S.d, c = cur();
    if (!d.rows.length) return '<div class="wk-empty">없음</div>';
    const cols = c.col === "none" ? [] : d.cols;
    const hl = S.p.hl;
    const clk = (rk, ck) => keyQ(c.row, rk) !== null && keyQ(c.col, ck) !== null;
    return `<table class="piv"><thead><tr><th>${esc(lab(ROWS, c.row))}</th>${cols.map((k) => `<th class="num${k === EMPTY ? " emp" : ""}">${esc(k)}</th>`).join("")}<th class="num">합계</th></tr></thead>
      <tbody>${d.rows.map((rk, i) => `<tr class="${rk === hl ? "hi" : ""}"><td class="m">${esc(rk)}</td>${cols.map((ck, j) => {
        const v = d.cells[i][j];
        return `<td class="num${ck === EMPTY ? " emp" : ""}${v && clk(rk, ck) ? " ck" : ""}"${v && clk(rk, ck) ? ` data-r="${i}" data-c="${j}"` : ""}>${v ? nf(v) : ""}</td>`;
      }).join("")}<td class="num tot${clk(rk, null) ? " ck" : ""}"${clk(rk, null) ? ` data-r="${i}" data-c="-1"` : ""}>${nf(d.row_totals[i])}</td></tr>`).join("")}</tbody>
      <tfoot><tr class="sumrow"><td>합계</td>${cols.map((ck, j) => `<td class="num">${nf(d.col_totals[j])}</td>`).join("")}<td class="num">${nf(d.total)}</td></tr></tfoot></table>`;
  }

  /* 카메라 위치별 영상 수(#18) — 세로 카메라 · 가로 세부 종(많은 순 12). 칸을 누르면 그 카메라 · 종 조사기록 */
  function camH() {
    const t = S.d.cam_species; if (!t || !t.rows.length || !t.cols.length) return '<div class="wk-empty">없음</div>';
    const mx = Math.max(1, ...t.rows.flatMap((r) => r.values));
    const fill = (v) => { if (!v) return ""; const k = v / mx, l = 94 - k * 62; return `background:hsl(146,${22 + k * 26}%,${l}%);color:${l < 55 ? "#fff" : "var(--ink)"}`; };
    return `<div class="mcamw"><table class="hm mhm mcam"><thead><tr><th class="sp">카메라</th>${t.cols.map((k) => `<th>${esc(k)}</th>`).join("")}<th class="tt">합계</th></tr></thead>
      <tbody>${t.rows.map((r) => `<tr><th class="sp">${esc(r.name)}</th>${r.values.map((v, i) => `<td style="${fill(v)}"${v && camId(r.name) ? ` class="ck" data-cc="${esc(r.name)}" data-cs="${esc(t.cols[i])}"` : ""} title="${esc(r.name)} · ${esc(t.cols[i])} · ${nf(v)}편">${v || ""}</td>`).join("")}<td class="tt m">${nf(r.total)}</td></tr>`).join("")}</tbody></table></div>`;
  }

  /* ---------------------------------------------------------------- 동작 */
  async function onClick(e) {
    const t = e.target;
    const del = t.closest("[data-del]");
    if (del) {
      e.stopPropagation();
      const x = S.presets.find((p) => String(p.id) === del.dataset.del);
      const okk = await ui.confirm({ title: "통계에서 지울까요?", text: `「${x.name}」${x.shared ? " — 모든 계정에서 사라집니다" : ""}`, ok: "지우기", tone: x.shared ? "warn" : "" });
      if (!okk) return;
      try { await api(`/api/stats/presets/${x.id}`, { method: "DELETE" }); ui.toast({ title: `「${x.name}」 지웠습니다` }); viewMonitor(S.p); } catch (err) { ui.error(err.message); }
      return;
    }
    const cg = t.closest("[data-camg]");
    if (cg) { S.camg = cg.dataset.camg; return viewMonitor(S.p); }                          // 0928 #23
    const pr = t.closest("[data-pr]");
    if (pr) { const x = S.presets.find((p) => String(p.id) === pr.dataset.pr); if (x) return go(keepUser({ ...x.params })); }   // M-13 · 0927b #33
    const cc = t.closest("td[data-cc]");
    if (cc) { const o = { ...baseQ(), camera: String(camId(cc.dataset.cc)), species: cc.dataset.cs }; delete o.group; return navigate("record", o); }   // #18 칸 → 조사기록
    const cell = t.closest("td[data-r]");
    if (cell) { const d = S.d, j = +cell.dataset.c; return drill(d.rows[+cell.dataset.r], j >= 0 ? d.cols[j] : null); }   // M-20
    const a = t.closest("[data-a]"); if (!a) return;
    const k = a.dataset.a;
    if (k === "home") return navigate("home");                                                 // M-60
    if (k === "raw") return navigate("record", baseQ());                                       // M-22
    if (k === "xlsx") {                                                                        // M-21
      const q = {}; Object.entries(cur()).forEach(([kk, v]) => { if (v != null && v !== "") q[kk] = v; });
      location.href = "/api/stats/export.xlsx?" + new URLSearchParams(q);
      return ui.toast({ title: "집계표 엑셀을 내려받습니다", sub: a.closest(".mon").querySelector(".mon-chart h3").textContent });
    }
    if (k === "reset") { USER.clear(); return navigate("monitor", S.p.back ? { back: S.p.back } : {}); }   // M-12
    if (k === "night") { USER.add("daynight"); return go({ ...cur(), daynight: "night" }); }   // M-17
    if (k === "cond") return openCond();                                                       // M-1
    if (k === "save") return savePreset();                                                     // M-11
    if (k === "zoom") {                                                                        // M-14
      await ui.dialog({ icon: "◪", title: a.closest(".chead").querySelector("h3").textContent, w: 1160,
        html: `<div class="mon-zoom">${legendH()}<div class="cbody">${chartH(true)}</div></div>`,
        onOpen: (box) => bindChart(box.querySelector(".mon-zoom .cbody")),
        buttons: [{ label: "닫기", primary: true, value: null }] });
      return render();
    }
  }

  function keepUser(np) {                                   // 0927b #33: 사람이 고른 조회 범위는 통계를 바꿔도 그대로
    const c = cur();
    const has = (...ks) => ks.some((k) => USER.has(k));
    const put = (...ks) => ks.forEach((k) => { np[k] = c[k] == null ? "" : c[k]; });
    if (has("range", "from", "to")) put("range", "from", "to");       // 기간은 함께
    if (has("species", "group")) put("species", "group");
    if (has("site")) put("site");
    if (has("daynight")) put("daynight");
    return np;
  }

  async function savePreset() {
    const canShared = window.ME && ["approver", "admin"].includes(ME.role);
    const r = await ui.dialog({ icon: "＋", title: "현재 조건 저장", w: 380,
      html: `<input class="dlg-inp" name="n" placeholder="이름" autofocus>${canShared ? '<label class="mon-sh"><input type="checkbox" name="sh"> 모든 계정의 기본 템플릿으로</label>' : ""}`,
      onOpen: (box, me) => { const i = box.querySelector("[name=n]"); i.onkeydown = (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); me.primary(); } }; setTimeout(() => i.focus(), 0); },
      buttons: [{ label: "취소", value: null }, { label: "저장", primary: true,
        value: (box) => ({ name: box.querySelector("[name=n]").value.trim(), shared: !!(box.querySelector("[name=sh]") || {}).checked }) }] });
    if (!r || !r.name) return;
    const params = {}; Object.entries(cur()).forEach(([k, v]) => { if (v != null && v !== "") params[k] = v; });
    try { await api("/api/stats/presets", { method: "POST", body: JSON.stringify({ name: r.name, params, shared: r.shared }) }); ui.toast({ title: `「${r.name}」 저장했습니다` }); viewMonitor(S.p); }
    catch (e) { ui.error(e.message); }
  }

  /* 14 조건 설정 창 — ① 조회 범위(기간 · 카메라 · 종 · 주야) ② 집계 기준(행 · 열 · 값) → [적용](M-40) */
  function openCond() {
    document.querySelectorAll(".mon-drawer").forEach((x) => x.remove());
    const c = cur(), sp = window.__recSp || { mam: [], bird: [], other: [] };
    const cams = new Set(c.site ? String(c.site).split(",") : []);
    const sps = new Set(c.species ? String(c.species).split(",") : []);
    const custom = !!(c.from || c.to);
    const opt = (L, v) => L.map(([k, l]) => `<option value="${k}"${k === v ? " selected" : ""}>${esc(l)}</option>`).join("");
    const el = document.createElement("div");
    el.className = "mon-drawer";
    el.innerHTML = `<div class="dr-h"><b>조건 설정</b></div>
      <div class="dr-s"><div class="dr-t">① 조회 범위</div>
        <div class="dr-f"><label>기간</label><select class="inp" name="range">${opt(RANGES, custom ? "" : c.range)}<option value="custom"${custom ? " selected" : ""}>직접 지정</option></select></div>
        <div class="dr-f dr-cu"${custom ? "" : " hidden"}><label></label><div class="dr-row"><input type="month" class="inp" name="from" value="${esc((c.from || "").slice(0, 7))}"><span>~</span><input type="month" class="inp" name="to" value="${esc((c.to || "").slice(0, 7))}"></div></div>
        <div class="dr-f"><label>카메라</label><div class="chips">${(S.cams || []).map((x) => `<span class="chip${cams.has(String(x.id)) ? " on" : ""}" data-cam="${x.id}">${esc(x.folder_name)}</span>`).join("") || '<span class="sub">등록된 카메라 없음</span>'}</div></div>
        <div class="dr-f"><label>종</label><div class="chips">${GROUPS.map(([k, l]) => `<span class="chip${!sps.size && c.group === k ? " on" : ""}" data-grp="${k}">${l}</span>`).join("")}<span class="chip${sps.size ? " on" : ""}" data-grp="pick">종 직접 선택</span></div></div>
        <div class="dr-f dr-sp"${sps.size ? "" : " hidden"}><label></label><div class="dr-spl">${[["포유류", sp.mam], ["조류", sp.bird], ["기타", sp.other]].filter((g) => g[1].length).map(([g, L]) =>
          `<div><span class="sub">${g}</span>${L.map((n) => `<label><input type="checkbox" value="${esc(n)}"${sps.has(n) ? " checked" : ""}> ${esc(n)}</label>`).join("")}</div>`).join("")}</div></div>
        <div class="dr-f"><label>주야</label><select class="inp" name="daynight">${opt(DN, c.daynight)}</select></div></div>
      <div class="dr-s"><div class="dr-t">② 집계 기준</div>
        <div class="dr-f"><label>행 (세로)</label><select class="inp" name="row">${opt(ROWS, c.row)}</select></div>
        <div class="dr-f"><label>열 (가로)</label><select class="inp" name="col">${opt(COLS, c.col)}</select></div>
        <div class="dr-f"><label>값</label><select class="inp" name="value">${opt(VALS, c.value)}</select></div>
        <div class="dr-err sub" hidden>행과 열이 같습니다</div></div>
      <div class="dr-b"><button type="button" class="btn ghost" data-d="cancel">취소</button><button type="button" class="btn primary" data-d="apply">적용</button></div>`;
    document.querySelector(".hv.mon").appendChild(el);
    let grp = sps.size ? "pick" : c.group;
    const val = (n) => el.querySelector(`[name="${n}"]`).value;
    el.querySelector("[name=range]").onchange = (e) => { el.querySelector(".dr-cu").hidden = e.target.value !== "custom"; };
    el.onclick = (e) => {
      const cm = e.target.closest("[data-cam]"); if (cm) { const id = cm.dataset.cam; cams.has(id) ? cams.delete(id) : cams.add(id); cm.classList.toggle("on"); return; }
      const g = e.target.closest("[data-grp]");
      if (g) { grp = g.dataset.grp; el.querySelectorAll("[data-grp]").forEach((x) => x.classList.toggle("on", x === g)); el.querySelector(".dr-sp").hidden = grp !== "pick"; return; }
      const b = e.target.closest("[data-d]"); if (!b) return;
      if (b.dataset.d === "cancel") return el.remove();
      if (val("row") === val("col")) { el.querySelector(".dr-err").hidden = false; return; }
      const np = { row: val("row"), col: val("col"), value: val("value"), daynight: val("daynight"), site: [...cams].join(",") };
      if (val("range") === "custom") { np.range = ""; np.from = val("from"); np.to = val("to"); if (!np.from && !np.to) np.range = "all"; }
      else np.range = val("range");
      if (grp === "pick") { np.species = [...el.querySelectorAll(".dr-spl input:checked")].map((i) => i.value).join(","); np.group = "all"; if (!np.species) np.group = "mammal"; }
      else np.group = grp;
      SCOPE.forEach((k) => { if (String(np[k] ?? "") !== String(c[k] ?? "")) USER.add(k); });      // 0927b #33: 사람이 고른 범위
      el.remove();
      go(np);
    };
  }
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { const d = document.querySelector(".mon-drawer"); if (d && !document.querySelector(".ui-dlgwrap")) d.remove(); } });
})();
