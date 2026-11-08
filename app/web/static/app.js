const $ = (s) => document.querySelector(s);
let ME = null;

/* S2(0922): 영상 단위 「동물 없음」 표기는 「빈영상」. 0831 까지는 「배경」으로 저장했으므로
   비교는 옛 표기도 함께 받는다(서버 이행 전 DB · 옛 캐시 대비). 저장 값은 EMPTY_SP 하나. */
const EMPTY_SP = "빈영상";
const isEmptySp = (s) => !s || s === EMPTY_SP || s === "배경" || s === "배경(동물 없음)" || s === "동물없음";
window.EMPTY_SP = EMPTY_SP; window.isEmptySp = isEmptySp;

/* 0927(사용자 14:23): 프로그램 하나로 — 올리기 도구(mode agent)는 /api 대부분을 서버로 중계한다(app/agent/proxy.py).
   서버 번호로 이 PC 경로(/api/uploads …)를 불러야 할 때 = SRV(path) → /api/remote/… */
window.SRV = (p) => (window.ENV && ENV.mode === "agent" ? p.replace(/^\/api\//, "/api/remote/") : p);
async function api(path, opts = {}) {
  const res = await fetch(path, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  if (res.status === 401) { showLogin(); throw new Error("로그인 필요"); }
  if (!res.ok) {
    /* S5a: 409(나중 변경 · 충돌) 등은 detail 이 {message, later…} 객체로 온다 — err.status · err.detail 로 넘긴다 */
    let msg = res.statusText, detail = null;
    try {
      const j = await res.json();
      detail = j.detail;
      if (detail && typeof detail === "object" && !Array.isArray(detail)) msg = detail.message || msg;
      else if (Array.isArray(detail)) msg = detail.map((x) => x.msg || "").join(" ") || msg;
      else if (detail) msg = detail;
    } catch (e) {}
    const err = new Error(msg);
    err.status = res.status; err.detail = detail;
    throw err;
  }
  const out = res.status === 204 ? null : await res.json();
  /* 0928(사용자 03:07): 기준정보 · 설정 변경도 되돌리기 — 응답에 undo_label 이 오면 바로 뒤 알림 띠에 [되돌리기](Ctrl+Z 도 됨).
     화면이 곧 자기 알림(「…저장했습니다」)을 띄우면 그 알림에 [되돌리기]를 붙이고, 없으면 이 글로 알림을 띄운다 */
  if (out && typeof out === "object" && out.undo_id && out.undo_label && window.ui && ui.pendUndo) ui.pendUndo(out.undo_id, out.undo_label);
  return out;
}

/* 0927b(사용자 17:54 #27): 사용 중인 조사지점 목록 — 조사기록 · 모니터링 · 검수의 카메라 칸. 전에는 화면마다 처음 한 번만 받아
   새로 등록한 조사지점이 프로그램을 다시 켜기 전까지 안 보였다. 15초 넘게 지났거나 설정에서 조사지점을 바꾸면 다시 받는다 */
const _SITES = { at: 0, p: null };
async function activeSites() {
  if (!_SITES.p || Date.now() - _SITES.at > 15000) {
    _SITES.at = Date.now();
    const p = _SITES.p = api("/api/master/sites").then((L) => (L || []).filter((c) => c.is_active !== 0));
    p.catch(() => { if (_SITES.p === p) _SITES.p = null; });
  }
  try { return await _SITES.p; } catch (e) { return []; }
}
activeSites.reset = () => { _SITES.p = null; };
window.activeSites = activeSites;

/* S5c: 목록 API(limit 최대 1,000)를 끝까지 — 1,000편 넘는 조건. {…첫 응답, items: 전체}
   max 편까지만(기본 20,000) · 도중에 조건이 바뀌면(isStale()) null */
async function apiAll(path, params, max = 20000, isStale = null) {
  const q = new URLSearchParams(params || {});
  q.set("limit", 1000); q.set("offset", 0);
  const d = await api(path + "?" + q.toString());
  let items = d.items || [];
  while (items.length < Math.min(d.total || 0, max)) {
    if (isStale && isStale()) return null;
    q.set("offset", items.length);
    const n = await api(path + "?" + q.toString());
    if (!n.items || !n.items.length) break;
    items = items.concat(n.items);
  }
  return { ...d, items };
}
window.apiAll = apiAll;

/* ---------- 로그인 ---------- */
function showLogin() {
  $("#login-screen").classList.remove("hidden");
  $("#app-screen").classList.add("hidden");
}
function showApp() {
  $("#login-screen").classList.add("hidden");
  $("#app-screen").classList.remove("hidden");
}

$("#lg-btn").onclick = doLogin;
$("#lg-pass").addEventListener("keydown", (e) => { if (e.key === "Enter") doLogin(); });

/* 0927(사용자 17:54): 회원가입 — 로그인 칸 아래 [회원가입] → 아이디 · 이름 · 비밀번호 → 만들면 곧바로 로그인(작업자 (승인) 계정) */
function showSignup(on) {
  document.querySelector("#login-screen .login-box:not(#su-box)").classList.toggle("hidden", on);
  $("#su-box").classList.toggle("hidden", !on);
  $("#su-err").textContent = ""; $("#lg-err").textContent = "";
  setTimeout(() => (on ? $("#su-user") : $("#lg-user")).focus(), 0);
}
$("#lg-su").onclick = () => showSignup(true);
$("#su-back").onclick = () => showSignup(false);
async function doSignup() {
  const u = $("#su-user").value.trim(), n = $("#su-name").value.trim(), p = $("#su-pass").value, p2 = $("#su-pass2").value;
  $("#su-err").textContent = "";
  if (!u || !n || !p) { $("#su-err").textContent = "아이디 · 이름 · 비밀번호를 모두 넣어 주세요"; return; }
  if (p !== p2) { $("#su-err").textContent = "비밀번호 확인이 다릅니다"; return; }
  const b = $("#su-btn"); b.disabled = true;
  try {
    await api("/api/signup", { method: "POST", body: JSON.stringify({ username: u, display_name: n, password: p }) });
    $("#lg-user").value = u; $("#lg-pass").value = p;
    ["#su-user", "#su-name", "#su-pass", "#su-pass2"].forEach((k) => { $(k).value = ""; });
    showSignup(false);
    await doLogin();
    if (ME) ui.toast({ icon: "✓", title: `${n} 계정을 만들었습니다`, sub: "작업자 (승인) 계정 · 비밀번호는 마이페이지에서 바꿀 수 있습니다" });
  } catch (e) { $("#su-err").textContent = e.message; }
  b.disabled = false;
}
$("#su-btn").onclick = doSignup;
$("#su-pass2").addEventListener("keydown", (e) => { if (e.key === "Enter") doSignup(); });

async function doLogin() {
  $("#lg-err").textContent = "";
  try {
    ME = await api("/api/login", {
      method: "POST",
      body: JSON.stringify({ username: $("#lg-user").value, password: $("#lg-pass").value }),
    });
    enterApp();
  } catch (e) { $("#lg-err").textContent = e.message; }
}

/* 로그아웃. C3: 서버가 원본이라 「보내지 않은 기록」 확인(N-10)은 없앴다 */
$("#logout-btn").onclick = async () => {
  await api("/api/logout", { method: "POST" });
  ME = null; showLogin();
  try { notify.stop(); } catch (e) {}
  try { history.replaceState(null, "", location.pathname); } catch (e) {}   // 다음 로그인은 홈부터
};

/* 0813: 프로그램 종료 — 창 없는 exe 모드에서는 이 버튼이 서버를 끄는 유일한 길이다 */
window.appQuit = async () => {
  if (!await ui.confirm({ title: "프로그램을 종료할까요?", text: "검수 내용은 이미 모두 저장되어 있습니다.", ok: "종료" })) return;
  window._quitting = true;
  try { await fetch("/api/system/shutdown", { method: "POST" }); } catch (e) {}
  document.body.innerHTML =
    '<div style="display:flex;height:100vh;align-items:center;justify-content:center;' +
    'font-size:17px;color:#666">프로그램이 종료되었습니다. 이 탭은 닫으셔도 됩니다.</div>';
  setTimeout(() => { try { window.close(); } catch (e) {} }, 400);
};

/* 0928(사용자 03:00): 프로그램 창을 [X]로 닫으면 프로그램은 뒤에서 계속 켜져 있다 — 이 PC 프로그램이 알림 창
   「창만 사라집니다 · [프로그램 종료]」를 띄운다(app/closewatch.py). 창이 켜져 있는 동안 2초마다 alive,
   닫힐 때 closing(새로 고침이면 곧바로 alive 가 다시 와서 알리지 않는다). [프로그램 종료] · [업데이트] 때는 보내지 않는다 */
function watchClose() {
  const ping = () => { fetch("/api/system/alive", { method: "POST", keepalive: true }).catch(() => {}); };
  ping(); setInterval(ping, 2000);
  addEventListener("pagehide", () => {
    if (window._quitting || window._updating) return;
    const recv = window.WORK && WORK.recvBusy && WORK.recvBusy() ? 1 : 0;
    try { navigator.sendBeacon("/api/system/closing?recv=" + recv, ""); } catch (e) {}
  });
}

/* S5a: 다크 테마는 없앴다 — 색은 style.css 의 디자인 토큰 한 곳 */
/* ---------- 0831 실행별 검수 v2 단축키 ----------
   S5e: 브라우저 저장소를 쓰지 않는다 — 확인 · 보류 · 다음 검수대상은 계정 단축키(마이페이지, 서버 저장), 나머지는 기본값 */
window.KEYDEF = [
  { id: "prev",    label: "이전 프레임",        def: "ArrowLeft",  scope: "검수" },
  { id: "next",    label: "다음 프레임",        def: "ArrowRight", scope: "검수" },
  { id: "play",    label: "재생 · 정지",        def: "Space",      scope: "검수" },
  { id: "confirm", label: "확인 · 저장",        def: "Enter",      scope: "검수" },
  { id: "hold",    label: "보류",              def: "h",          scope: "검수" },
  { id: "flag",    label: "다음 검수대상",      def: "f",          scope: "검수" },
  { id: "loop",    label: "구간 반복",          def: "l",          scope: "검수" },
  { id: "theater", label: "영화 모드",          def: "w",          scope: "검수" },
  { id: "label",   label: "박스 라벨 켜기/끄기", def: "b",          scope: "검수" },
  { id: "zoomin",  label: "확대",              def: "+",          scope: "검수" },
  { id: "zoomout", label: "축소",              def: "-",          scope: "검수" },
];
window.keyNorm = (k) => k === " " ? "Space" : (k && k.length === 1 ? k.toLowerCase() : k);
window.keyOf = (id) => {
  const acc = { confirm: "confirm", hold: "hold", flag: "next" }[id];
  if (acc && window.PREFS) { const k = PREFS.keyLabel(acc); return k.length === 1 ? k.toLowerCase() : k; }
  return (KEYDEF.find((x) => x.id === id) || {}).def;
};

/* 0811: 내보내기(결과) 화면에서 Ctrl+S = 엑셀 저장 */
addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && (e.key === "s" || e.key === "S")) {
    if (document.getElementById("rp-path")) { e.preventDefault(); saveReport(); }
  }
});

/* ---------- 셸 · 라우팅 (S5a) ----------
   메뉴 = 0924 목업: 홈 / 작업 / 검수 / 조사기록 / 모니터링 / AI 성장 기록 ─ (AI 관리 = 관리자만) · 설정 · 마이페이지.
   navigate(id, params) 한 곳에서 화면을 바꾸고 주소 #id?k=v 를 맞춘다(뒤로 가기 · 알림 링크 #review?upload=N).
   아직 새 화면이 없는 메뉴는 0831 화면을 그대로 연결한다(작업 = 작업 선택 · 검수 = 검수 v2 …, S5b~e 에서 교체). */
const LEVEL = { worker: 1, approver: 2, admin: 3 };
const MENUS = [
  { id: "home",     label: "홈",          ico: "◈" },
  { id: "work",     label: "작업",        ico: "▤" },
  { id: "review",   label: "검수",        ico: "◎", count: "hold" },
  { id: "record",   label: "조사기록",     ico: "▦" },
  { id: "monitor",  label: "모니터링",     ico: "◪" },
  { id: "growth",   label: "AI 성장 기록", ico: "↗" },
  { sep: true },
  { id: "ai",       label: "AI 관리",     ico: "✦", role: "admin", tag: "관리자" },
  { id: "settings", label: "설정",        ico: "⚙" },
  { id: "me",       label: "마이페이지",   ico: "◐" },
];
/* 화면 id → { menu: 켜질 메뉴, view, role, full: 화면 전체 사용 } · 옛 id 는 새 메뉴 아래로 */
const ROUTES = {
  home:     { menu: "home",     view: () => window.viewHome() },
  work:     { menu: "work",     view: () => window.viewWork() },        // S5b work.js
  start:    { alias: "ai", tab: "start" },
  run:      { menu: "ai",       view: () => viewRun(), role: "admin" },
  review:   { menu: "review",   view: (p) => window.viewReviewOne(p), full: true },   // S5c review.js — 05 개별 검수
  video:    { menu: "review",   view: (p) => window.viewReviewOne(p), full: true },
  review2:  { menu: "review",   view: (p) => openReview(p), full: true },          // 0831 실행별 검수 v2(실행 목록 · 학습 후보에서)
  hold:     { menu: "review",   view: (p) => window.viewHold(p) },       // S5c hold.js
  scan:     { menu: "review",   view: (p) => window.viewScan(p) },       // S5c scan.js — 07 결과 일람 · 07-1
  record:   { menu: "record",   view: (p) => window.viewRecord(p) },          // S5d record.js — 11 조사기록
  export:   { alias: "record" },
  monitor:  { menu: "monitor",  view: (p) => window.viewMonitor(p) },        // S5d monitor.js — 13 · 14 · 15
  growth:   { menu: "growth",   view: () => window.viewGrowth() },          // S5e s5e.js — 16 AI 성장 기록
  ai:       { menu: "ai",       view: (p) => viewAI(p), role: "admin" },
  vector:   { alias: "ai", tab: "vector" }, models: { alias: "ai", tab: "models" },
  users:    { alias: "ai", tab: "users" },  audit:  { alias: "ai", tab: "audit" },
  maint:    { alias: "ai", tab: "maint" },  system: { alias: "ai", tab: "system" },
  admin:    { alias: "ai" },
  settings: { menu: "settings", view: (p) => window.viewSettings(p && p.page) },   // S5e s5e.js — 19 · 19-1
  master:   { alias: "settings" },
  me:       { menu: "me",       view: () => window.viewProfile() },           // S5e s5e.js — 20
  profile:  { alias: "me" },
};
window.ROUTES = ROUTES;
let CUR_ROUTE = null;

/* 0928(사용자 #27): 프로그램 업데이트 — 서버에 새 판이 올라와 있으면 사이드바 [업데이트](로그인할 때 · 30분마다).
   누르면 이 PC 가 받아 설치 프로그램을 「--update」로 실행 → 프로그램이 꺼졌다가 새 판으로 다시 켜진다(기록 · 설정 그대로) */
async function checkUpdate(toast) {
  const el = $("#sb-upd"); if (!el || !(window.ENV && ENV.mode === "agent") || !ME) return;
  let d;
  try { d = await api("/api/app/update/check"); } catch (e) { return; }
  if (!d || !d.available) { el.hidden = true; return; }
  el.hidden = false;
  el.innerHTML = `<button type="button" title="지금 ${ui.esc(d.current || "")} → 새 버전 ${ui.esc(d.latest)}">새 버전으로 업데이트</button>`;
  el.querySelector("button").onclick = () => runUpdate(d);
  if (toast && !window._updToast) { window._updToast = true; ui.toast({ icon: "↑", title: "프로그램 새 버전이 있습니다", sub: `사이드바 [업데이트]를 누르면 설치합니다 (${d.latest})`, ms: 8000 }); }
}
async function runUpdate(d) {
  const c = await api("/api/app/update/check").catch(() => d);
  const ok = await ui.confirm({ icon: "↑", title: "프로그램을 새 버전으로 바꿀까요?", ok: "업데이트",
    html: `<div class="dlg-kv"><span>지금 버전</span><b class="m">${ui.esc(c.current || "—")}</b><span>새 버전</span><b class="m">${ui.esc(c.latest)}</b></div>
      <p>새 버전을 받아 설치한 뒤 프로그램이 <b>다시 켜집니다</b>(1~2분). 이 PC 기록 · 설정 · 원본 사본은 그대로입니다.</p>` +
      (c.busy ? '<p style="color:var(--warn)"><b>지금 올리는 중인 업로드가 있습니다.</b> 업데이트하면 잠시 멈췄다가 프로그램이 다시 켜지면 이어서 올립니다.</p>' : "") });
  if (!ok) return;
  try {
    ui.toast({ icon: "↓", title: "새 버전을 받는 중입니다…", ms: 60000 });
    window._updating = true;                              // 설치 프로그램이 이 프로그램을 끄고 다시 켠다 — 「창만 사라집니다」 알림 없음
    const r = await api("/api/app/update/start", { method: "POST", body: JSON.stringify({ force: !!c.busy }) }).catch((e) => { window._updating = false; throw e; });
    ui.toast({ icon: "↑", title: "새 버전을 설치합니다", sub: r.launched ? "프로그램이 곧 꺼졌다가 다시 켜집니다" : `받음 (${r.version})`, ms: 60000 });
  } catch (e) { ui.error("업데이트하지 못했습니다", e.message); }
}
setInterval(() => { try { checkUpdate(false); } catch (e) {} }, 30 * 60000);

function enterApp() {
  showApp();
  if (ME.must_change_pw) setTimeout(() => openPwChange(true), 400);
  paintUser();
  setTimeout(() => checkUpdate(true), 2500);                // 0928 #27
  const my = LEVEL[ME.role];
  $("#nav").innerHTML = MENUS.filter((m) => m.sep || LEVEL[m.role || "worker"] <= my).map((m) => m.sep   /* 0927: 올리기 도구도 메뉴 전부(서버 중계) */
    ? '<div class="sb-sep"></div>'
    : `<a data-id="${m.id}">${m.label}` +
      (m.count ? `<span class="cntb" data-count="${m.count}" title="보류함"></span>` : "") +
      (m.tag ? `<span class="tag">${m.tag}</span>` : "") + "</a>").join("");
  $("#nav").querySelectorAll("a:not([data-ext])").forEach((a) => { a.onclick = () => navigateBack(a.dataset.id, true); });
  const hb = $('#nav .cntb[data-count="hold"]');       // 검수 배지 = 보류함 수, 누르면 보류함
  if (hb) hb.onclick = (e) => { e.stopPropagation(); navigate("hold"); };
  refreshShell();
  try { notify.start(); } catch (e) {}          // 앱 안 알림(판독 완료 N-11 등) — notify.js
  const h = parseHash();
  NAV_I = 0; paintBack();                                  // [← 뒤로]는 로그인한 뒤 옮긴 화면부터
  try { history.replaceState({ i: 0 }, "", location.hash || location.pathname); } catch (e) {}
  /* S5e: 개인화 설정(디스플레이 · 단축키 · 정렬 · 표시 항목)을 계정에서 먼저 읽고 화면을 연다(결정 49) */
  PREFS.load().finally(() => navigate(h.id && ROUTES[h.id] ? h.id : "home", h.params, { replace: true }));   // 로그인 직후: 주소가 없으면 홈
}

/* 사이드바 사용자 칸 — 0928(사용자 #11): 「무등산 센터 · 작업자 (승인) 계정」 줄을 빼고 「작업자 OOO」(관리자 = 「관리자 OOO」) */
function paintUser() {
  const adm = ME.role === "admin";
  $("#who-role").textContent = adm ? "관리자" : "작업자";
  $("#who-name").textContent = ME.display_name;
  if (window.ENV && ENV.mode === "agent") {   // 0927: 올리기 도구 — 서버 자료(보낸 사람 · 내 요청 등)와 맞추려고 서버 계정 번호를 쓴다
    const lid = ME.local_id || ME.id;
    api("/api/remote/me").then((m) => { ME = { ...ME, ...m, local_id: lid }; $("#side-ip").textContent = m.ip || "-"; }).catch(() => {});
    return;
  }
  if (ME.ip) $("#side-ip").textContent = ME.ip;
  else api("/api/me").then((m) => { ME = { ...ME, ...m }; $("#side-ip").textContent = m.ip || "-"; }).catch(() => {});
}

/* 사이드바 숫자(보류 배지) · 서버 저장 표시 — 화면을 바꿀 때 · 1분마다 */
async function refreshShell() {
  try {
    const h = await api("/api/holds?limit=1");
    const el = $('#nav .cntb[data-count="hold"]');
    if (el) el.textContent = h.total ? String(h.total) : "";
  } catch (e) {}
  /* C3: 저장 위치 표시 — 서버(검수 결과가 바로 서버 DB에) · 올리기 도구(원본은 이 PC, 판독 · 검수는 서버) · 한 PC 앱 */
  const md = window.ENV && ENV.mode;
  /* 0928(사용자 15:39 「프로그램과 pro2026 사이트가 완전히 똑같이」): 서버 화면도 프로그램과 같은 문구 */
  $("#sb-sync").innerHTML = md === "server" || md === "agent" ? '<i class="sb-dot"></i>서버와 연동되었습니다.'           // 0927(사용자 17:54) 문구
    : '<i class="sb-dot"></i>이 PC에 저장됨';
}
window.refreshShell = refreshShell;
setInterval(() => { if (ME) refreshShell(); }, 60000);

function parseHash() {
  const h = decodeURIComponent((location.hash || "").replace(/^#/, ""));
  const [id, q] = h.split("?");
  const params = {};
  new URLSearchParams(q || "").forEach((v, k) => { params[k] = v; });
  return { id, params };
}
function hashOf(id, params) {
  const q = new URLSearchParams(params || {}).toString();
  return "#" + id + (q ? "?" + q : "");
}

/* 0927 #16: 메뉴 · 탭을 옮겼다 돌아오면 그 화면의 마지막 조건 그대로 — 화면을 떠날 때 주소(조건)를 기억한다(이 창 안에서만) */
const LAST_ROUTE = {}, LAST_MENU = {};
function rememberRoute() {
  if (!CUR_ROUTE) return;
  const h = parseHash();
  if (h.id !== CUR_ROUTE.id) return;
  LAST_ROUTE[h.id] = h.params;
  const m = (ROUTES[h.id] || {}).menu;
  if (m) LAST_MENU[m] = { id: h.id, params: h.params };
}
/* menu = 사이드바 메뉴(그 메뉴에서 마지막으로 본 화면 · 조건), 아니면 화면 id(탭) */
function navigateBack(id, menu) {
  rememberRoute();
  const s = menu ? LAST_MENU[(ROUTES[id] || {}).menu || id] : null;
  if (s) return navigate(s.id, s.params);
  return navigate(id, LAST_ROUTE[id] || {});
}
window.navigateBack = navigateBack;

/* 0927(사용자 17:54): [← 뒤로] — 사이드바 맨 위. 화면을 옮길 때마다 주소 기록에 몇 번째 화면인지(state.i)를 적어 두고,
   첫 화면이 아니면 누를 수 있다(누르면 브라우저 뒤로 가기 = 앞 화면 · 조건 그대로). Alt+← · 마우스 뒤로 단추도 같다 */
let NAV_I = 0;
function paintBack() { const b = $("#nav-back"); if (b) b.disabled = NAV_I <= 0; }
addEventListener("popstate", (e) => {
  NAV_I = (e.state && e.state.i) || 0;
  paintBack();
  try { if (window.DETAIL && document.querySelector(".dt-ovwrap")) DETAIL.close(); } catch (er) {}    // 떠 있는 상세 창은 닫는다
  try { if (window.BATCH && document.querySelector(".bt-ovwrap")) BATCH.close(); } catch (er) {}
});
$("#nav-back").onclick = () => { if (NAV_I > 0) history.back(); };

/* 화면 이동 — 메뉴 · 링크 · 알림 · 뒤로 가기가 모두 여기로 */
function navigate(id, params = {}, opt = {}) {
  rememberRoute();
  let r = ROUTES[id];
  if (r && r.alias) { if (r.tab) params = { tab: r.tab, ...params }; id = r.alias; r = ROUTES[id]; }
  if (!r) { id = "home"; r = ROUTES.home; params = {}; }
  if (r.role && LEVEL[ME.role] < LEVEL[r.role]) { id = "home"; r = ROUTES.home; params = {}; }
  const h = hashOf(id, params);
  if (location.hash !== h) {
    SKIP_HASH = h;
    if (opt.replace) history.replaceState({ i: NAV_I }, "", h);
    else { location.hash = h; NAV_I++; try { history.replaceState({ i: NAV_I }, "", h); } catch (e) {} }
    paintBack();
  }
  CUR_ROUTE = { id, params };
  $("#nav").querySelectorAll("a").forEach((a) => a.classList.toggle("on", a.dataset.id === r.menu));
  $("#view").classList.toggle("fullview", !!r.full);
  /* 0813: 전환 즉시 이전 화면을 비운다(검수 화면 폭이 남아 깜빡이던 문제) */
  $("#view").innerHTML = '<div class="placeholder">불러오는 중…</div>';
  if (!r.full) { try { r2pause(); } catch (e) {} }
  try { window.dispatchEvent(new CustomEvent("camtrap:navigate", { detail: CUR_ROUTE })); } catch (e) {}
  const out = r.view(params);
  refreshShell();
  return out;
}
window.navigate = navigate;
let SKIP_HASH = null;
addEventListener("hashchange", () => {
  if (!ME) return;
  if (SKIP_HASH === location.hash) { SKIP_HASH = null; return; }
  const h = parseHash();
  if (h.id) navigate(h.id, h.params, { replace: true });
});

/* 검수 화면 열기 — #review?upload=N(판독 완료 알림) · #video?id=N(보류 해제 알림)은 그 실행 · 영상으로.
   S5b: 작업 화면의 조건(#review?status=pending&sort=shot · camera · from · to · protected · low_conf · how)은
   05 개별 검수(S5c)가 받는다. 그 전까지는 다리 — 조건에 맞는 첫 영상(GET /api/videos)을 그 영상의 실행 검수 v2 에서 연다 */
const REVIEW_COND = ["status", "camera", "from", "to", "protected", "low_conf", "how", "species", "sort", "batch_id"];
async function openReview(p) {
  try {
    if (!p.upload && !p.id && REVIEW_COND.some((k) => p[k] != null)) {
      const q = new URLSearchParams();
      REVIEW_COND.forEach((k) => { if (p[k] != null) q.set(k, p[k]); });
      q.set("limit", "1");
      const r = await api("/api/videos?" + q.toString());
      const v = r.items && r.items[0];
      if (v && v.run_id) { R2.runId = v.run_id; R2.cur = -1; R2._openId = v.id; }
      else if (!v) ui.toast({ tone: "info", title: "조건에 맞는 영상이 없습니다" });
    } else if (p.upload) {
      const u = await api(SRV(`/api/uploads/${p.upload}`));
      if (u.run_id) { R2.runId = u.run_id; R2.cur = -1; }
    } else if (p.id) {
      const v = await api(`/api/videos/${p.id}`);
      R2.runId = v.run_id; R2.cur = -1; R2._openId = v.id;     // 검수 v2 가 목록을 읽은 뒤 이 영상을 연다
    }
  } catch (e) {}
  await viewReview2();
}

/* 되돌린 뒤 지금 화면을 다시 그린다(검수 화면은 목록 · 지금 영상만 다시 읽는다) */
ui.onUndo(async () => {
  try { activeSites.reset(); } catch (e) {}                  // 0928(03:07): 조사지점 · 개인 설정 되돌리기도 곧바로 보이게
  try { if (window.PREFS) await PREFS.load(); } catch (e) {}
  if (window.SET5) { SET5.dd = null; SET5.od = null; SET5.pick = null; }    // 설정 화면에서 고치던 값(되돌린 값으로 다시)
  if (!CUR_ROUTE) return;
  const r = ROUTES[CUR_ROUTE.id] || {};
  if (document.getElementById("rv5") && window.REVIEW1) {
    try { await REVIEW1.reload(); } catch (e) {}
  } else if (r.full && typeof reloadList === "function" && document.getElementById("rv2")) {
    const cur = R2.cur;
    try { await reloadList(false); if (cur >= 0) r2open(cur); } catch (e) {}
  } else {
    navigate(CUR_ROUTE.id, CUR_ROUTE.params, { replace: true });
  }
});

/* 아직 새 화면이 없는 메뉴 */
function viewSoon(name, stage) {
  $("#view").innerHTML = `<div class="soon"><h2>${name}</h2><p>이 화면은 다음 단계(${stage})에서 들어옵니다.</p></div>`;
}


/* S6: AI 관리(17 · 18 + 관리자 도구 탭) = ai.js 의 viewAI */

/* S5e: AI 관리 탭(모델 · 시스템)을 고친 뒤 같은 탭을 다시 그린다(예전에는 옛 설정 화면을 불렀다) */
window.reloadAI = () => { const h = parseHash(); viewAI(h.id === "ai" ? (h.params || {}) : {}); };

function viewTodo(id) {
  $("#view").innerHTML =
    `<div class="placeholder">[${id}] 화면은 다음 단계에서 만듭니다.</div>`;
}

/* ---------- 실행 ---------- */
let RUN_TIMER = null;

async function viewRun() {
  const [models, deps, runs, sys] = await Promise.all([
    api("/api/models"), api("/api/deps"), api("/api/runs?limit=10"), api("/api/system")]);
  const defIn = (sys.checks.find((c) => c.key === "video_root") || {}).path || "";
  const modeText = deps.mock_config ? "모의 모드(설정)"
    : (deps.can_real ? "실제 파이프라인 사용 가능" : "라이브러리 미설치 → 모의 모드");
  const missing = Object.entries(deps)
    .filter(([k, v]) => !["can_real","can_frames","mock_config"].includes(k) && !v)
    .map(([k]) => k);

  $("#view").innerHTML = `
    <h2 class="section">실행</h2>
    <div class="card">
      <div class="form-row">
        <label style="width:110px">입력 폴더</label>
        <input id="rn-in" style="flex:1" placeholder="영상이 들어있는 폴더">
        <button class="ghost" onclick="pickFolder('rn-in')">폴더 선택</button>
        <button class="ghost" onclick="scanIn()">확인</button>
      </div>
      <div class="form-row">
        <label style="width:110px">사용 모델</label>
        <select id="rn-model" style="min-width:280px">
          ${models.map((m) => `<option value="${m.id}" ${m.ok ? "" : "disabled"}>
            ${m.name} ${m.version} ${m.ok ? "" : "(파일 확인 필요)"}</option>`).join("")}
        </select>
      </div>
      <div class="form-row">
        <label style="width:110px">프레임</label>
        <select id="rn-frame">
          <option value="all">전체 (1초당 1장)</option>
          <option value="first">0번 프레임 1장만 (가장 빠름)</option>
        </select>
        <span class="muted small" id="rn-frame-hint"></span>
      </div>
      <div class="form-row">
        <button id="rn-go" onclick="startRun()">실행</button>
        <span id="rn-scan" class="muted"></span>
      </div>
      <div style="margin-top:8px">
        ${(deps.mock_config || !deps.can_real)
          ? `<div class="warnbar" style="margin:0">
               <b>모의(테스트) 모드 — 결과는 임의값입니다.</b>
               <div class="muted small">${modeText}${missing.length ? ` · 미설치: ${missing.join(", ")}` : ""}</div>
             </div>`
          : `<div class="muted small">처리 방식: <b>${modeText}</b></div>`}
      </div>
    </div>

    <div id="rn-progress"></div>

    <div class="card" style="margin-top:14px">
      <h3 style="margin-top:0">기존 결과 가져오기</h3>
      <div class="muted small" style="margin-bottom:8px">
        이미 처리해 둔 검출 결과 폴더(<code>summary.json</code> + <code>frames/</code>)를
        그대로 불러와 [② 검수] 화면에서 봅니다. 모의 모드에서도 <b>실제 결과</b>를 확인할 수 있습니다.
        이미지는 복사하지 않고 원본 폴더를 참조합니다.</div>
      <div class="form-row">
        <input id="im-path" style="flex:1" placeholder="결과 폴더 (예: C:/.../detect_result)">
        <button class="ghost" onclick="pickFolder('im-path')">폴더 선택</button>
        <button class="ghost" onclick="inspectImport()">확인</button>
        <button onclick="runImport()">가져오기</button>
      </div>
      <div id="im-res" class="muted small"></div>
    </div>

    <h3 class="section" style="margin-top:22px">최근 실행</h3>
    <table>
      <tr><th>번호</th><th>폴더</th><th>모델</th><th>진행</th><th>상태</th><th>실행자</th><th></th></tr>
      ${runs.map((r) => `<tr>
        <td>#${r.id}</td><td class="muted small">${hesc(r.folder_name || "")}</td>
        <td class="muted small">${r.import_path ? '<span class="pill ok">가져옴</span>'
          : `${r.model_name || "-"} ${r.model_version || ""}`}</td>
        <td>${r.done}/${r.total}</td>
        <td>${statusPill(r.status)}</td>
        <td class="muted small">${r.starter || "-"}<br>${(r.started_at||"").replace("T"," ")}</td>
        <td><button class="ghost" onclick="openRun(${r.id})">결과 보기</button></td>
      </tr>`).join("") || '<tr><td colspan="7" class="muted">실행 기록이 없습니다.</td></tr>'}
    </table>`;
  $("#rn-in").value = window._lastIn || defIn;
  const fmSel = $("#rn-frame");                       // 0826: 기본값은 config.yaml server.default_frame_mode
  if (fmSel && deps.default_frame_mode) fmSel.value = deps.default_frame_mode;
  const hint = $("#rn-frame-hint");
  if (hint) hint.textContent = (deps.mock_config || !deps.can_real)
    ? "모의 모드에서는 전체(최대 30장)를 권장합니다."
    : "CPU 추론이라면 '1장만'을 권장합니다.";
  if ($("#rn-in").value) scanIn();
  pollRun();
}

function statusPill(s) {
  const m = { done: ["ok","완료"], running: ["","진행중"], pending: ["","대기"],
              failed: ["no","실패"], canceled: ["no","취소"] }[s] || ["","" + s];
  return `<span class="pill ${m[0]}">${m[1]}</span>`;
}

window.scanIn = async () => {
  const p = $("#rn-in").value.trim();
  const r = await api("/api/videos/scan?path=" + encodeURIComponent(p));
  if (r.used_default) $("#rn-in").value = r.path;      // 비었으면 기본 폴더로 채움
  // 0811: 강조 없이 회색 글씨로 개수만
  $("#rn-scan").textContent = !r.exists
    ? "폴더 없음"
    : (r.count ? `영상 ${r.count}개` : "영상 파일 없음");
};

window.startRun = async () => {
  let input_dir = $("#rn-in").value.trim();
  // 0811: 경로가 비었거나 잘못됐으면 실행 대신 확인(스캔) 동작만 한다
  const chk = await api("/api/videos/scan?path=" + encodeURIComponent(input_dir));
  if (chk.used_default) { $("#rn-in").value = chk.path; input_dir = chk.path; }
  $("#rn-scan").textContent = !chk.exists
    ? "폴더 없음" : (chk.count ? `영상 ${chk.count}개` : "영상 파일 없음");
  if (!chk.exists || !chk.count) return;
  window._lastIn = input_dir;
  try {
    const r = await api("/api/runs", { method: "POST", body: JSON.stringify({
      // 사용 모델란은 화면에서 뺐다(작업 선택 화면). 셀렉트가 없으면 자동 선택 모델을 쓴다.
      model_id: +(($("#rn-model") && $("#rn-model").value) || window._defaultModelId || 0), input_dir,
      frame_mode: $("#rn-frame").value }) });
    $("#rn-go").disabled = true;
    $("#rn-scan").textContent = `시작 · ${r.total}개`;
    pollRun();
  } catch (e) { ui.error(e.message); }
};

async function pollRun() {
  clearInterval(RUN_TIMER);
  const tick = async () => {
    let r;
    try { r = await api("/api/runs/current"); } catch (e) { return; }
    const box = $("#rn-progress");
    if (!box) { clearInterval(RUN_TIMER); return; }
    if (!r.running) {
      clearInterval(RUN_TIMER);
      if (box.innerHTML) { box.innerHTML = ""; viewStart(); }
      return;
    }
    const pct = r.total ? Math.round((r.done / r.total) * 100) : 0;
    box.innerHTML = `
      <div class="card">
        <div><b>실행 #${r.id}</b> 진행 ${r.done} / ${r.total} (${pct}%)</div>
        <div class="bar"><div style="width:${pct}%"></div></div>
        <div class="muted small" style="margin-top:6px">${r.message || ""}</div>
        <div style="margin-top:8px"><button class="ghost" onclick="cancelRun()">중단</button></div>
      </div>`;
  };
  await tick();
  RUN_TIMER = setInterval(tick, 1500);
}

window.cancelRun = async () => {
  if (!await ui.confirm("실행을 중단할까요?")) return;
  await api("/api/runs/cancel", { method: "POST" });
};

window.openRun = (id) => { RV.runId = id; RV.idx = -1; navigate("review2"); };

/* ---------- 0831: 입력 폴더 후보(라디오) ----------
   서버 배포에서는 /api/browse(서버 파일시스템 전체 탐색)와 윈도우 폴더창을 쓸 수 없어서,
   관리자가 [설정 → 시스템]의 "영상 폴더 1 / 2"에 절대경로를 지정해 두고
   작업자는 그중 하나만 고른다. 서버(api.create_run)도 같은 목록으로 한 번 더 막는다. */
function hesc(s) {
  return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;")
    .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

async function loadRoots() {
  try {
    const r = await api("/api/videos/roots");
    return (r.roots || []).filter((x) => x.path);
  } catch (e) {
    /* 구버전 서버(exe 재빌드 전): 시스템 점검 목록에서 video_root* 만 추린다 */
    try {
      const sys = await api("/api/system");
      return sys.checks
        .filter((c) => c.key && c.key.indexOf("video_root") === 0 && c.path)
        .map((c) => ({ key: c.key, title: c.label, path: c.path, exists: c.exists,
                       label: c.path.split(/[\\/]/).filter(Boolean).pop() || c.path }));
    } catch (e2) { return []; }
  }
}

function rootPicker(roots) {
  if (!roots.length) return `<div class="warnbar" style="margin:0">
      <b>영상 폴더가 지정되지 않았습니다.</b>
      <div class="muted small">관리자가 [설정 → 시스템]의 <b>영상 폴더 1 / 영상 폴더 2</b> 에
        절대경로를 넣고 [경로 저장] 해야 합니다.</div></div>`;
  return roots.map((r, i) => `
    <label class="root-opt${r.exists ? "" : " off"}">
      <input type="radio" name="rn-root" value="${hesc(r.path)}"
        ${r.exists ? "" : "disabled"} onchange="pickRoot(this.value)">
      <span class="root-txt">
        <b>${hesc(r.label)}</b>
        <span class="muted small">${hesc(r.title || "")}</span>
        <div class="muted small root-path">${hesc(r.path)}</div>
      </span>
      <span class="pill${r.exists ? "" : " no"}" id="rn-cnt-${i}">${
        r.exists ? "확인 중" : "폴더 없음"}</span>
    </label>`).join("");
}

window.pickRoot = (p) => {
  $("#rn-in").value = p;
  window._lastIn = p;
  scanIn();
};

/* 후보 폴더는 클 수 있으니(rglob) 한 번에 하나씩 순서대로 센다 */
async function countRoots(roots) {
  for (let i = 0; i < roots.length; i++) {
    const cell = document.getElementById("rn-cnt-" + i);
    if (!cell || !roots[i].exists) continue;
    try {
      const s = await api("/api/videos/scan?path=" + encodeURIComponent(roots[i].path));
      cell.textContent = s.count ? `영상 ${s.count}개` : "영상 없음";
      cell.className = "pill" + (s.count ? " ok" : " no");
    } catch (e) { cell.textContent = "확인 실패"; cell.className = "pill no"; }
  }
}

/* ---------- 작업 선택 (로그인 직후 시작 화면, 0811 신설) ----------
   어떤 폴더의 작업을 이어갈지(최근 실행 내역) 고르거나,
   새 폴더를 업로드해 분석을 시작한다. 기존 [① 실행] 탭을 대신한다.
   - 확인 버튼 없음: 폴더를 고르거나 입력하면 자동으로 영상 개수만 표시
   - 사용 모델란 없음: 첫 번째 정상 모델을 자동 사용 */
async function viewStart() {
  const [models, deps, runs, roots] = await Promise.all([
    api("/api/models"), api("/api/deps"), api("/api/runs?limit=5"), loadRoots()]);
  const modeText = deps.mock_config ? "모의 모드(설정)"
    : (deps.can_real ? "실제 파이프라인 사용 가능" : "라이브러리 미설치 → 모의 모드");
  window._defaultModelId = (models.find((m) => m.ok) || models[0] || {}).id;

  /* 최근 실행 내역: 수정일자 = 마지막 검수 시각(없으면 실행 시각) · 진행도 = 확인/전체 */
  const rows = await Promise.all(runs.slice(0, 5).map(async (r) => {
    let confirmed = 0, total = r.total || 0, last = r.started_at || "";
    try {
      const s = await api(`/api/runs/${r.id}/summary`);
      confirmed = s.confirmed; total = s.total;
    } catch (e) {}
    try {
      const vids = await api(`/api/runs/${r.id}/videos`);
      const t = vids.filter((v) => v.reviewed_at).map((v) => v.reviewed_at).sort().pop();
      if (t) last = t;
    } catch (e) {}
    return { id: r.id, name: r.folder_name || "(폴더)", path: "",
             last, confirmed, total };
  }));
  rows.sort((a, b) => String(b.last).localeCompare(String(a.last)));

  $("#view").innerHTML = `
    <h2 class="section">새로 업로드하기</h2>
    <div class="card">
      <!-- 왼쪽: 입력 폴더·프레임 / 오른쪽: 폴더 선택 → 실행 → 영상 개수(회색) -->
      <div style="display:flex;gap:10px;align-items:flex-start">
        <div style="flex:1;display:flex;flex-direction:column;gap:8px">
          <!-- 0831: 임의 경로 입력·서버 폴더탐색 대신, 관리자가 지정한 폴더만 라디오로 고른다 -->
          <div class="form-row" style="margin:0;align-items:flex-start">
            <label style="width:110px;padding-top:5px">입력 폴더</label>
            <div id="rn-roots" style="flex:1;display:flex;flex-direction:column;gap:6px">
              ${rootPicker(roots)}
            </div>
          </div>
          <input id="rn-in" type="hidden">
          <div class="form-row" style="margin:0">
            <label style="width:110px">프레임</label>
            <select id="rn-frame">
              <option value="all">전체 (1초당 1장)</option>
              <option value="first">0번 프레임 1장만 (가장 빠름)</option>
            </select>
            <span class="muted small" id="rn-frame-hint"></span>
          </div>
        </div>
        <div style="display:flex;flex-direction:column;gap:8px;align-items:stretch;width:110px;flex:none">
          <button id="rn-go" onclick="startRun()">실행</button>
          <span id="rn-scan" class="muted small" style="text-align:center"></span>
        </div>
      </div>
      <div style="margin-top:8px">
        ${(deps.mock_config || !deps.can_real)
          ? `<div class="warnbar" style="margin:0">
               <b>모의(테스트) 모드 — 결과는 임의값입니다.</b>
               <div class="muted small">${modeText}</div>
             </div>`
          : `<div class="muted small">처리 방식: <b>${modeText}</b></div>`}
      </div>
    </div>

    <div id="rn-progress"></div>

    <div class="card" style="margin-top:14px">
      <h3 style="margin-top:0">기존 결과 가져오기</h3>
      <div class="muted small" style="margin-bottom:8px">
        이미 처리해 둔 검출 결과 폴더(<code>summary.json</code> + <code>frames/</code>)를
        그대로 불러와 [검수] 화면에서 봅니다. 이미지는 복사하지 않고 원본 폴더를 참조합니다.</div>
      <div style="display:flex;gap:10px;align-items:flex-start">
        <div style="flex:1">
          <div class="form-row" style="margin:0">
            <label style="width:110px">결과 폴더</label>
            <input id="im-path" style="flex:1;cursor:pointer" readonly
              placeholder="클릭해서 결과 폴더 선택" onclick="pickFolder('im-path')">
          </div>
          <div id="im-res" class="muted small" style="margin-top:8px"></div>
        </div>
        <div style="display:flex;flex-direction:column;gap:8px;align-items:stretch;width:110px;flex:none">
          <button onclick="runImport()">가져오기</button>
        </div>
      </div>
    </div>

    <h2 class="section" style="margin-top:24px">최근 실행 내역</h2>
    <table>
      <tr><th>이름</th>
        <th style="text-align:center;width:200px">수정일자</th>
        <th style="text-align:center;width:180px">진행도</th>
        <th style="width:64px"></th></tr>
      ${rows.map((w) => `<tr style="cursor:pointer" onclick="openHomeRun(${w.id})"
          title="클릭하면 이 폴더의 홈으로 이동합니다">
        <td>📁 <b>${w.name}</b><br><span class="muted small">${w.path}</span></td>
        <td class="muted nowrap" style="text-align:center">${String(w.last || "").replace("T", " ")}</td>
        <td class="nowrap" style="text-align:center;font-variant-numeric:tabular-nums">
          <b>${w.confirmed}</b> / ${w.total}</td>
        <td style="text-align:center" onclick="event.stopPropagation()">${ME && ME.role === "admin"
          ? `<button class="ghost tiny" onclick="delRunStart(${w.id},${w.confirmed})" title="이 실행의 결과를 삭제합니다">삭제</button>` : ""}</td>
      </tr>`).join("") || '<tr><td colspan="4" class="muted">실행 기록이 없습니다. 위에서 폴더를 지정해 시작하세요.</td></tr>'}
    </table>`;
  /* 0831: 라디오 초기 선택 — 지난번에 쓴 폴더가 목록에 있으면 그것, 없으면 첫 정상 폴더 */
  const radios = Array.from(document.querySelectorAll('input[name="rn-root"]'));
  const want = radios.find((b) => b.value === window._lastIn && !b.disabled)
            || radios.find((b) => !b.disabled);
  $("#rn-in").value = "";
  if (want) { want.checked = true; $("#rn-in").value = want.value; window._lastIn = want.value; }
  countRoots(roots);
  const fmSel = $("#rn-frame");                       // 0826: 기본값은 config.yaml server.default_frame_mode
  if (fmSel && deps.default_frame_mode) fmSel.value = deps.default_frame_mode;
  const hint = $("#rn-frame-hint");
  if (hint) hint.textContent = (deps.mock_config || !deps.can_real)
    ? "모의 모드에서는 전체(최대 30장)를 권장합니다."
    : "CPU 추론이라면 '1장만'을 권장합니다.";
  if ($("#rn-in").value) scanIn();
  pollRun();
}

/* 0826: 작업 선택 화면에서 실행 삭제 (관리자만 버튼이 보인다) */
window.delRunStart = async (id, confirmed) => {
  let msg = `실행 #${id} 을 삭제합니다.\n영상 결과와 프레임 이미지가 모두 지워집니다.`;
  if (confirmed) msg += `\n\n확인 완료된 영상이 ${confirmed}건 있습니다. 정말 삭제할까요?`;
  if (!await ui.confirm(msg)) return;
  if (confirmed && await ui.prompt('삭제하려면 "삭제" 를 입력하세요') !== "삭제") return;
  try {
    let r = await api(`/api/runs/${id}`, { method: "DELETE" });
    if (r && r.needs_confirm) {
      if (!await ui.confirm(r.error + "\n\n그래도 삭제할까요?")) return;
      r = await api(`/api/runs/${id}?force=true`, { method: "DELETE" });
    }
    if (r && r.ok === false) { ui.notice(r.error || "삭제 실패"); return; }
    if (window._homeRunId === id) window._homeRunId = null;
  } catch (e) { ui.error(e.message); return; }
  viewStart();
};

/* 최근 실행 내역 클릭 → 그 폴더(실행)를 선택한 채 홈으로 */
window.openHomeRun = (id) => {
  window._homeRunId = id;
  try { RV.runId = id; RV.idx = -1; } catch (e) {}
  try { R2.runId = id; R2.cur = -1; } catch (e) {}
  navigate("home");
};

/* --- 기존 결과 가져오기 --- */
window.inspectImport = async () => {
  const p = $("#im-path").value.trim();
  if (!p) { $("#im-res").textContent = "폴더 경로를 입력하세요"; return; }
  try {
    const r = await api("/api/import/inspect?path=" + encodeURIComponent(p));
    $("#im-res").innerHTML = !r.exists ? '<span class="pill no">폴더 없음</span>'
      : !r.summary ? '<span class="pill no">summary.json 없음</span>'
      : r.error ? `<span class="pill no">${r.error}</span>`
      : `<span class="pill ok">가져오기 가능</span> 영상 ${r.count}개`
        + (r.frames ? "" : ' · <b>frames 폴더 없음(이미지 표시 불가)</b>')
        + (r.already ? ` · 이미 실행 #${r.already} 로 가져왔습니다` : "");
  } catch (e) { $("#im-res").textContent = e.message; }
};

window.runImport = async () => {
  const p = $("#im-path").value.trim();
  if (!p) { inspectImport(); return; }               // 0811: 경로 없음 → 확인 동작
  try {
    const chk = await api("/api/import/inspect?path=" + encodeURIComponent(p));
    if (!chk.exists || !chk.summary || chk.error) {  // 0811: 잘못된 경로 → 확인 결과 표시
      await inspectImport(); return;
    }
    if (chk.already && !await ui.confirm(`이미 실행 #${chk.already} 로 가져온 폴더입니다.\n한 번 더 가져올까요?`)) return;
    const r = await api("/api/import", { method: "POST", body: JSON.stringify({ path: p }) });
    ui.notice(`가져오기 완료 — 영상 ${r.count}개 (실행 #${r.run_id})`);
    openRun(r.run_id);
  } catch (e) { ui.error(e.message); }
};

/* ---------- 결과 검수 ---------- */
let RV = { runId: null, status: "pending", species: "", maxConf: 0, list: [], idx: -1,
           species_master: [], sort: "conf", modelId: null,
           hideTop: false, hideSide: false };

async function viewReview() {
  const [runs, deps] = await Promise.all([api("/api/runs?limit=30"), api("/api/deps")]);
  if (!runs.length) {
    $("#view").innerHTML = '<div class="placeholder">먼저 [작업 선택]에서 영상을 처리하세요.</div>';
    return;
  }
  RV.isMock = deps.mock_config || !deps.can_real;
  RV.runId = RV.runId || runs[0].id;
  const curRun = runs.find((r) => r.id === RV.runId) || {};
  RV.curImported = !!curRun.import_path;
  RV.modelId = curRun.model_id || RV.modelId;
  const [sum, sp] = await Promise.all([
    api(`/api/runs/${RV.runId}/summary`), api("/api/master/species")]);
  RV.species_master = sp.items.filter((x) => x.is_active && x.field !== "제외");

  let url = `/api/runs/${RV.runId}/videos?status=${RV.status === "all" ? "" : RV.status}`;
  if (RV.species) url += `&species=${encodeURIComponent(RV.species)}`;
  if (RV.maxConf) url += `&max_confidence=${RV.maxConf}`;
  let full = await api(url);
  if (RV.sort === "count")
    full.sort((a, b) => (b.max_count || 0) - (a.max_count || 0) || a.confidence - b.confidence);
  else if (RV.sort === "anomaly")
    full.sort((a, b) => (b.n_anomalies || 0) - (a.n_anomalies || 0) || a.confidence - b.confidence);
  RV.list = full;

  const srcPill = RV.curImported
    ? `<span class="pill ok" title="${curRun.import_path || ""}">실제(가져옴)</span>`
    : (RV.isMock ? '<span class="pill no" title="결과는 임의값입니다">모의 모드</span>' : "");

  $("#view").innerHTML = `
    <div class="rv ${RV.hideTop ? "no-top" : ""} ${RV.hideSide ? "no-side" : ""}" id="rv">
      <div class="rv-handles">
        <button class="rvh" id="rvh-top" onclick="rvToggle('top')" title="위 필터 접기/펴기">${RV.hideTop ? "▼" : "▲"}</button>
        <button class="rvh" onclick="rvToggle('side')" title="왼쪽 목록 접기/펴기">◧</button>
      </div>

      <div class="rv-top">
        <div class="rv-row">
          <select onchange="RV.runId=+this.value; RV.idx=-1; viewReview()">
            ${runs.map((r) => `<option value="${r.id}" ${r.id === RV.runId ? "selected" : ""}>
              #${r.id} · ${r.folder_name || ""} · ${r.done}/${r.total}${r.import_path ? " · 실제(가져옴)" : ""}</option>`).join("")}
          </select>
          ${srcPill}
          <div class="progress-wrap">
            <div class="bar"><div style="width:${sum.progress}%"></div></div>
            <span class="muted small">확인 ${sum.confirmed} / ${sum.total} (${sum.progress}%)
              · 보류 ${sum.hold} · 미확인 ${sum.pending}</span>
          </div>
          <div class="spacer"></div>
          <label>신뢰도</label>
          <select onchange="RV.maxConf=+this.value;RV.idx=-1;viewReview()">
            ${[[0,"전체"],[0.5,"0.5 이하"],[0.7,"0.7 이하"],[0.9,"0.9 이하"]]
              .map(([v,l]) => `<option value="${v}" ${RV.maxConf===v?"selected":""}>${l}</option>`).join("")}
          </select>
          <label>정렬</label>
          <select onchange="RV.sort=this.value;RV.idx=-1;viewReview()">
            ${[["conf","신뢰도 낮은 순"],["count","개체수 많은 순"],["anomaly","이상종 우선"]]
              .map(([v,l]) => `<option value="${v}" ${RV.sort===v?"selected":""}>${l}</option>`).join("")}
          </select>
          <button class="ghost" onclick="openBulk()">자동 처리</button>
        </div>
        <!-- 상태와 종은 성격이 다른 필터라 화면이 넓어도 항상 줄을 나눈다 -->
        <div class="rv-row">
          <div class="tabs" style="margin:0">
            ${[["all","전체",sum.total],["pending","미확인",sum.pending],
               ["hold","보류",sum.hold],["confirmed","확인",sum.confirmed]]
              .map(([k,l,n]) => `<span class="tab ${RV.status===k?"on":""}"
                onclick="RV.status='${k}';RV.idx=-1;viewReview()">${l} ${n}</span>`).join("")}
          </div>
        </div>
        <div class="rv-row">
          <div class="chips" style="max-width:none">
            <span class="chip ${!RV.species?"on":""}"
              onclick="RV.species='';RV.idx=-1;viewReview()">전체 ${sum.total}</span>
            ${sum.species.map((x) => `<span class="chip ${RV.species===x.species?"on":""}"
              onclick="RV.species='${x.species}';RV.idx=-1;viewReview()">${x.species} ${x.count}</span>`).join("")}
          </div>
        </div>
        <div id="bulk-box"></div>
      </div>

      <div class="rv-body">
        <div class="rv-side" id="vlist">
          ${RV.list.map((v, i) => vItem(v, i)).join("") ||
            '<div class="muted" style="padding:14px">해당 조건의 영상이 없습니다.</div>'}
        </div>
        <div class="rv-mid" id="vdetail">
          <div class="placeholder">왼쪽 목록에서 영상을 선택하세요.</div>
        </div>
      </div>
    </div>`;
  if (RV.idx >= 0 && RV.list[RV.idx]) openVideo(RV.list[RV.idx].id, RV.idx);
  else if (RV.list.length) openVideo(RV.list[0].id, 0);
}

window.rvToggle = (which) => {
  if (which === "top") RV.hideTop = !RV.hideTop; else RV.hideSide = !RV.hideSide;
  const rv = document.getElementById("rv"); if (!rv) return;
  rv.classList.toggle("no-top", RV.hideTop);
  rv.classList.toggle("no-side", RV.hideSide);
  const h = document.getElementById("rvh-top");
  if (h) h.textContent = RV.hideTop ? "▼" : "▲";
};

function vItem(v, i) {
  const st = { confirmed: ["ok","확인"], hold: ["","보류"], pending: ["","미확인"] }[v.status] || ["","미확인"];
  return `<div class="vitem ${RV.idx===i?"on":""}" id="vi-${i}" onclick="openVideo(${v.id},${i})">
    <div class="vrow"><b>${v.filename}</b>
      ${v.n_anomalies ? `<span class="pill warn2">⚠ ${(v.anomaly_species||[]).join(" ")}</span>` : ""}
      <span class="pill ${st[0]}">${st[1]}</span></div>
    <small>${v.species_final} ${v.count_final ?? ""}마리${v.max_count > 1 ? ` · 최대 ${v.max_count}마리` : ""}${RV.curImported ? "" : ` · 신뢰도 ${v.confidence}`}
      ${v.reviewer ? " · " + v.reviewer : ""}</small></div>`;
}

/* --- 일괄 확인 --- */
window.openBulk = () => {
  const sps = [...new Set(RV.list.map((v) => v.species_final))];
  $("#bulk-box").innerHTML = `
    <div class="card">
      <div class="form-row">
        <label style="width:90px">신뢰도</label>
        <input type="number" id="bk-conf" value="0.8" step="0.05" min="0" max="1" style="width:90px"> 이상
        <label style="margin-left:16px">종</label>
        <select id="bk-sp"><option value="">전체</option>
          ${sps.map((s) => `<option>${s}</option>`).join("")}</select>
        <button onclick="runBulk()">자동 처리</button>
        <button class="ghost" onclick="document.getElementById('bulk-box').innerHTML=''">닫기</button>
      </div>
      <div class="muted small">미확인 상태인 항목만 확인 처리됩니다.</div>
    </div>`;
};

window.runBulk = async () => {
  const body = { run_id: RV.runId, min_confidence: +$("#bk-conf").value,
                 species: $("#bk-sp").value || null, only_pending: true };
  const r = await api("/api/review/bulk-confirm", { method: "POST", body: JSON.stringify(body) });
  $("#bulk-box").innerHTML = "";
  ui.notice(`${r.confirmed}건을 확인 처리했습니다.`);
  viewReview();
};

/* --- 영상 상세 --- */
window.openVideo = async (id, i) => {
  if (i != null) {
    RV.idx = i;
    document.querySelectorAll(".vitem").forEach((e, k) => e.classList.toggle("on", k === i));
    const el = document.getElementById(`vi-${i}`);
    if (el) el.scrollIntoView({ block: "nearest" });
  }
  const v = await api(`/api/videos/${id}`);
  const li = RV.list.find((x) => x.id === id) || {};
  window._video = v; window._li = li; window._jumpIdx = {};

  const cur = li.species_final || v.dominant_ko;
  const cnt = li.count_final ?? v.name_count ?? Object.values(v.counts)[0] ?? 1;
  const st = li.status || "pending";
  const countsTxt = Object.entries(v.counts).map(([k, n]) => `${k} ${n}`).join(", ") || "-";
  const hasFrames = (v.frames || []).length > 0;
  // 박스 좌표가 있으면(직접 실행 또는 v2 형식 가져오기) 박스 클릭·점프를 켠다
  const clickable = (v.frames || []).some((f) => (f.boxes || []).length);
  window._clickable = clickable;

  $("#vdetail").innerHTML = `
    <div class="rv-head">
      <b class="rv-name">${v.filename}</b>
      ${st === "confirmed" ? '<span class="pill ok">확인</span>' : st === "hold" ? '<span class="pill">보류</span>' : ""}
      ${v.imported ? '<span class="pill ok">실제</span>' : (RV.isMock ? '<span class="pill no">모의</span>' : "")}
      <span class="chip2">AI 판정 <b class="accent">${countsTxt !== "-" ? countsTxt : v.dominant_ko}</b></span>
      ${(!v.imported || clickable) ? `<span class="chip2">신뢰도 <b>${v.confidence}</b></span>` : ""}
      ${v.name_count != null ? `<span class="chip2">파일명(검수) <b>${v.name_count}마리</b></span>` : ""}
      <span class="spacer"></span>
      ${st !== "pending" ? `<button class="ghost" onclick="setStatus('pending')">되돌리기</button>` : ""}
      <button class="ghost" onclick="setStatus('hold')">보류</button>
      <button onclick="setStatus('confirmed')">확인</button>
      <button class="ghost" onclick="prevVideo()">이전</button>
      <button class="ghost" onclick="nextVideo()">다음</button>
    </div>
    <div class="rv-fix">
      <span class="lbl2">종</span>
      <div class="chips" id="sp-chips">
        ${RV.species_master.map((s) => `<span class="chip ${s.name_ko === cur ? "on" : ""}"
           onclick="pickSpecies('${s.name_ko}')">${s.name_ko}</span>`).join("")}
        <span class="chip none ${isEmptySp(cur) ? "on" : ""}" onclick="pickSpecies(EMPTY_SP)">빈영상</span>
        <span class="chip add" onclick="addSpeciesQuick()">+ 종 추가</span>
      </div>
      <span class="lbl2">개체수</span>
      <div class="cnt">
        <button class="ghost tiny" onclick="bumpCount(-1)">−</button>
        <input id="fx-cnt" type="number" value="${cnt}" min="0" style="width:56px;text-align:center">
        <button class="ghost tiny" onclick="bumpCount(1)">+</button>
      </div>
      <button class="ghost tiny" id="draw-btn" onclick="toggleDraw()"
        title="AI 가 놓친 개체를 직접 끌어서 표시합니다">박스 그리기</button>
      <span id="fx-msg" class="muted small">${clickable ?
        "박스 클릭 = 벡터 DB 후보 제출" : ""}</span>
    </div>
    ${hasFrames ? `
    <div class="rv-panes one">
      <div class="pane pick">
        <span class="cap">박스 ${clickable ? "<em>클릭 = 벡터 후보 제출</em>" : ""}
          <em id="draw-cap"></em></span>
        <div class="stage"><div class="imgwrap" id="rv-wrap"><img id="rv-imgR" alt=""
          onload="placeBoxes(this, window._fidx)"></div></div>
      </div>
    </div>
    <div class="rv-foot">
      <div class="tl" id="tl"></div>
      <div class="ctrls">
        <button class="ghost tiny" id="rv-prevf" onclick="stepFrame(-1)">이전</button>
        <span class="pos">프레임 <b id="rv-pos">0</b> / ${v.n_frames - 1}</span>
        <button class="ghost tiny" id="rv-nextf" onclick="stepFrame(1)">다음</button>
        <span class="sep"></span>
        ${v.peak_boxes ? `<button class="tiny go" onclick="goFrame(${v.peak_frame},'all')"
          title="박스가 가장 많이 잡힌 프레임으로 이동해 모든 박스를 강조합니다">최다 박스 f${v.peak_frame} · ${v.peak_boxes}개</button>` : ""}
        <span id="jumpBtns" class="jumpbtns"></span>
        <span class="spacer"></span>
        <span class="muted small">막대 = 프레임별 박스 수 · 주황 점 = AI 판정 외 다른 종</span>
      </div>
    </div>` : '<div class="placeholder">프레임 이미지가 없습니다.</div>'}`;
  window._pick = cur;
  if (hasFrames) {
    renderTimeline(); renderJumps(); selFrame(v.frames[0].idx);
    // 이미지 표시 크기가 바뀔 때마다(첫 레이아웃 확정·접기·창 크기) 박스 재배치
    if (window._ro) window._ro.disconnect();
    const imgR = document.getElementById("rv-imgR");
    if (imgR && window.ResizeObserver) {
      window._ro = new ResizeObserver(() => {
        if (imgR.complete && imgR.clientWidth) placeBoxes(imgR, window._fidx);
      });
      window._ro.observe(imgR);
    }
    setupDraw();
  }
};

/* --- 프레임 뷰어: 박스 화면 한 장 (_revised0807 에서 좌측 분류 화면 제거) --- */
window.selFrame = (fidx, box) => {
  const v = window._video; if (!v) return;
  const fr = (v.frames || []).find((f) => f.idx === fidx); if (!fr) return;
  window._fidx = fidx;
  window._pendingBox = (window._clickable && box != null) ? box : null;
  if (box == null) window._flashBox = null;
  const R = document.getElementById("rv-imgR");
  if (!R) return;
  R.parentElement.querySelectorAll(".ov, .ovm").forEach((e) => e.remove());
  R.src = `/frames/${v.sub}/${fr.R || fr.L}`;
  loadManual(fidx);
  const pos = document.getElementById("rv-pos");
  if (pos) pos.textContent = fidx;
  const idxs = (v.frames || []).map((f) => f.idx);
  const p = idxs.indexOf(fidx);
  const bp = document.getElementById("rv-prevf"), bn = document.getElementById("rv-nextf");
  if (bp) bp.disabled = p <= 0;
  if (bn) bn.disabled = p >= idxs.length - 1;
  document.querySelectorAll(".tbar").forEach((b) =>
    b.classList.toggle("on", b.id === `tb-${fidx}`));
  const tb = document.getElementById(`tb-${fidx}`);
  if (tb) tb.scrollIntoView({ block: "nearest", inline: "nearest" });
};

/* 아래 타임라인: 막대 높이 = 그 프레임의 박스 수 */
function renderTimeline() {
  const v = window._video, tl = document.getElementById("tl");
  if (!v || !tl) return;
  const counts = v.frame_counts || [];
  const mx = Math.max(1, ...counts);
  const other = {};
  (v.jumps || []).forEach((j) => (j.hits || []).forEach((h) => {
    if (h.frame != null) other[h.frame] = true;
  }));
  const showN = counts.length <= 60;
  tl.innerHTML = counts.map((c, i) => `
    <button class="tbar${(v.peak_boxes && i === v.peak_frame) ? " peak" : ""}" id="tb-${i}"
      style="height:${10 + (c / mx) * 86}%" title="프레임 ${i} · 박스 ${c}개"
      onclick="selFrame(${i})">${c && showN ? `<span class="n">${c}</span>` : ""}${other[i] ? '<span class="tick"></span>' : ""}</button>`).join("");
}

/* 우세종이 아닌 종으로 이동하는 버튼 (누를 때마다 확신도 높은 순으로 순환) */
function renderJumps() {
  const v = window._video, box = document.getElementById("jumpBtns");
  if (!v || !box) return;
  box.innerHTML = "";
  const js = (v.jumps || []).filter((j) => (j.hits || []).length);
  if (!js.length) {
    box.innerHTML = '<span class="muted small">다른 종 없음</span>';
    return;
  }
  js.forEach((j) => {
    const b = document.createElement("button");
    b.className = "tiny go";
    b.textContent = `${j.species_ko} ${j.n_frames || j.hits.length}곳`;
    b.title = "누를 때마다 확신도 높은 순으로 순환 이동합니다";
    b.onclick = () => {
      const k = window._jumpIdx[j.species_ko] =
        ((window._jumpIdx[j.species_ko] ?? -1) + 1) % j.hits.length;
      const h = j.hits[k];
      selFrame(h.frame, h.box);
      const m = $("#fx-msg");
      if (m) m.textContent = `${j.species_ko} ${k + 1}/${j.hits.length} — 프레임 ${h.frame}` +
        (h.conf != null ? ` · 확률 ${Math.round(h.conf * 100)}%` : "");
    };
    box.appendChild(b);
  });
}

window.stepFrame = (d) => {
  const v = window._video; if (!v) return;
  const idxs = (v.frames || []).map((f) => f.idx);
  const i = idxs.indexOf(window._fidx);
  const n = Math.min(idxs.length - 1, Math.max(0, i + d));
  if (n !== i) selFrame(idxs[n]);
};

window.pickSpecies = (name) => {
  window._pick = name;
  document.querySelectorAll("#sp-chips .chip").forEach((c) =>
    c.classList.toggle("on", c.textContent.trim() === name ||
      (isEmptySp(name) && c.classList.contains("none"))));
};

window.bumpCount = (d) => {
  const el = $("#fx-cnt");
  el.value = Math.max(0, (+el.value || 0) + d);
};

window.addSpeciesQuick = async () => {
  const name = await ui.prompt("추가할 종명 (한국어)");
  if (!name) return;
  const sci = await ui.prompt(`${name} 의 학명 (모르면 비워두세요)`) || "";
  await api("/api/master/species", { method: "POST",
    body: JSON.stringify({ name_ko: name, sci_name: sci, grade: "해당없음", field: "포유류" }) });
  const sp = await api("/api/master/species");
  RV.species_master = sp.items.filter((x) => x.is_active && x.field !== "제외");
  openVideo(window._video ? window._li.id : RV.list[RV.idx].id, RV.idx);
  setTimeout(() => pickSpecies(name), 100);
};

window.setStatus = async (status) => {
  const li = window._li; if (!li) return;
  const body = { status, species: window._pick, count: +$("#fx-cnt").value };
  await api(`/api/videos/${li.id}/review`, { method: "PATCH", body: JSON.stringify(body) });
  li.status = status; li.species_final = body.species; li.count_final = body.count;
  const el = document.getElementById(`vi-${RV.idx}`);
  if (el) el.outerHTML = vItem(li, RV.idx);
  $("#fx-msg").innerHTML = `<span class="pill ok">저장됨</span> ${body.species} ${body.count}마리`;
  if (status === "confirmed" && RV.idx < RV.list.length - 1) setTimeout(nextVideo, 250);
};

window.nextVideo = () => {
  if (RV.idx < RV.list.length - 1) openVideo(RV.list[RV.idx + 1].id, RV.idx + 1);
};
window.prevVideo = () => {
  if (RV.idx > 0) openVideo(RV.list[RV.idx - 1].id, RV.idx - 1);
};

/* 이미지 요소 안에서 '그림이 실제로 그려진 영역'과 배율.
   object-fit:contain 이라 여백(레터박스)이 생기므로 박스를 얹거나
   마우스 좌표를 원본 픽셀로 되돌릴 때 모두 이 값을 쓴다. */
window.imgGeom = (img, fr) => {
  if (!img || !img.clientWidth || !fr || !fr.W || !fr.H) return null;
  const iw = img.naturalWidth || fr.W, ih = img.naturalHeight || fr.H;
  const s = Math.min(img.clientWidth / iw, img.clientHeight / ih);
  const dw = iw * s, dh = ih * s;
  return { ox: img.offsetLeft + (img.clientWidth - dw) / 2,
           oy: img.offsetTop + (img.clientHeight - dh) / 2,
           sx: dw / fr.W, sy: dh / fr.H, dw, dh };
};

window.placeBoxes = (img, fidx) => {
  const v = window._video; if (!v) return;
  const fr = (v.frames || []).find((f) => f.idx === fidx); if (!fr) return;
  const wrap = img.parentElement;
  wrap.querySelectorAll(".ov").forEach((e) => e.remove());
  const g = imgGeom(img, fr);
  if (!g) return;                                   // 레이아웃 확정 전이면 다음 기회에
  const { ox, oy, sx, sy } = g;
  drawManual();
  (fr.boxes || []).forEach((b, bi) => {
    const o = document.createElement("div");
    o.className = "ov" + (b.is_anomaly ? " anomaly" : "");
    o.id = `ov-${fidx}-${bi}`;
    o.style.cssText = `left:${ox + b.x*sx}px;top:${oy + b.y*sy}px;width:${b.w*sx}px;height:${b.h*sy}px`;
    o.title = `${b.cls_ko}${b.cls_conf != null ? " " + Math.round(b.cls_conf*100) + "%" : ""} — 클릭하면 벡터 후보로 제출`;
    o.onclick = () => openStage(fidx, bi);
    wrap.appendChild(o);
  });
  // 점프 버튼으로 온 경우: 박스가 그려진 뒤 대상 박스를 강조.
  // 재배치(크기 변화)가 일어나도 3초 동안은 강조를 유지한다.
  //  'all' -> 프레임의 모든 박스 (최다 박스 점프) / 숫자 -> 해당 박스
  const pb = window._pendingBox;
  if (pb != null && fidx === window._fidx) {
    window._pendingBox = null;
    window._flashBox = pb;
    window._flashUntil = Date.now() + 3000;
  }
  if (window._flashBox != null && Date.now() < (window._flashUntil || 0)
      && fidx === window._fidx) {
    const fb = window._flashBox;
    let targets;
    if (fb === "all") targets = [...wrap.querySelectorAll(".ov")];
    else {
      const o = document.getElementById(`ov-${fidx}-${fb}`);
      targets = o ? [o] : [...wrap.querySelectorAll(".ov.anomaly")];
    }
    targets.forEach((o) => o.classList.add("flash"));
    setTimeout(() => targets.forEach((o) => o.classList.remove("flash")),
               Math.max(0, window._flashUntil - Date.now()));
  }
};

/* ---------- 직접 박스 그리기 (_revised0807) ----------
   AI 가 아예 못 잡은 개체를 사람이 끌어서 표시하고 종을 지정한다.
   화면 좌표 -> 원본 프레임 픽셀로 되돌려 서버에 보낸다. */
window._draw = { on: false, drag: null };

window.toggleDraw = () => {
  window._draw.on = !window._draw.on;
  const b = document.getElementById("draw-btn");
  const cap = document.getElementById("draw-cap");
  const wrap = document.getElementById("rv-wrap");
  if (b) b.classList.toggle("on", window._draw.on);
  if (wrap) wrap.classList.toggle("drawing", window._draw.on);
  if (cap) cap.textContent = window._draw.on ? " · 끌어서 박스를 그리세요" : "";
  const m = $("#fx-msg");
  if (m) m.textContent = window._draw.on
    ? "그리기 모드 — 개체를 대각선으로 끌면 종 선택 창이 열립니다 (Esc 로 끔)"
    : "박스 클릭 = 벡터 DB 후보 제출";
};

function setupDraw() {
  const wrap = document.getElementById("rv-wrap");
  const img = document.getElementById("rv-imgR");
  if (!wrap || !img || wrap._drawBound) return;
  wrap._drawBound = true;

  const toFrame = (ev) => {
    const v = window._video;
    const fr = (v.frames || []).find((f) => f.idx === window._fidx);
    const g = imgGeom(img, fr);
    if (!g) return null;
    const r = wrap.getBoundingClientRect();
    return { fr,
             x: (ev.clientX - r.left - g.ox) / g.sx,
             y: (ev.clientY - r.top - g.oy) / g.sy, g };
  };

  wrap.addEventListener("mousedown", (ev) => {
    if (!window._draw.on || ev.button !== 0) return;
    const p = toFrame(ev); if (!p) return;
    ev.preventDefault();
    const el = document.createElement("div");
    el.className = "ovdraw";
    wrap.appendChild(el);
    window._draw.drag = { x0: p.x, y0: p.y, el, g: p.g };
  });

  wrap.addEventListener("mousemove", (ev) => {
    const d = window._draw.drag; if (!d) return;
    const p = toFrame(ev); if (!p) return;
    const x = Math.min(d.x0, p.x), y = Math.min(d.y0, p.y);
    const w = Math.abs(p.x - d.x0), h = Math.abs(p.y - d.y0);
    d.cur = { x, y, w, h };
    d.el.style.cssText =
      `left:${d.g.ox + x*d.g.sx}px;top:${d.g.oy + y*d.g.sy}px;` +
      `width:${w*d.g.sx}px;height:${h*d.g.sy}px`;
  });

  const finish = () => {
    const d = window._draw.drag; if (!d) return;
    window._draw.drag = null;
    d.el.remove();
    const c = d.cur;
    if (!c || c.w < 8 || c.h < 8) return;      // 그냥 클릭한 것은 무시
    openManualStage(c);
  };
  wrap.addEventListener("mouseup", finish);
  wrap.addEventListener("mouseleave", finish);
  addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && window._draw.on) toggleDraw();
  });
}

/* 그 프레임에 이미 제출된 '직접 그린 박스' 를 불러와 다시 그린다 */
window.loadManual = async (fidx) => {
  const v = window._video; if (!v) return;
  try {
    window._manual = await api(`/api/videos/${v.id}/manual-boxes?frame_idx=${fidx}`);
  } catch (e) { window._manual = []; }
  drawManual();
};

function drawManual() {
  const v = window._video, img = document.getElementById("rv-imgR");
  if (!v || !img) return;
  const wrap = img.parentElement;
  wrap.querySelectorAll(".ovm").forEach((e) => e.remove());
  const fr = (v.frames || []).find((f) => f.idx === window._fidx);
  const g = imgGeom(img, fr);
  if (!g) return;
  (window._manual || []).forEach((b) => {
    const o = document.createElement("div");
    o.className = "ovm" + (b.status === "pending" ? "" : " done");
    o.style.cssText =
      `left:${g.ox + b.x*g.sx}px;top:${g.oy + b.y*g.sy}px;` +
      `width:${b.w*g.sx}px;height:${b.h*g.sy}px`;
    o.innerHTML = `<span class="tag">${b.species_ko}</span>`;
    o.title = `직접 그림 · ${b.species_ko} · ` +
      ({ pending: "승인 대기", approved: "승인됨", merged: "모델 반영됨" }[b.status] || b.status) +
      (b.status === "pending" ? " — 클릭하면 취소" : "");
    if (b.status === "pending") o.onclick = () => cancelManual(b.staged_id);
    wrap.appendChild(o);
  });
}

window.cancelManual = async (sid) => {
  if (!await ui.confirm("직접 그린 이 박스의 제출을 취소할까요?")) return;
  try {
    await api(`/api/staged/${sid}`, { method: "DELETE" });
    loadManual(window._fidx);
    $("#fx-msg").innerHTML = '<span class="pill">제출 취소됨</span>';
  } catch (e) { ui.error(e.message); }
};

window.openManualStage = async (c) => {
  const v = window._video; if (!v) return;
  try { await loadSpOptions(); } catch (e) { ui.error(e.message); return; }
  const fr = (v.frames || []).find((f) => f.idx === window._fidx);
  const url = `/frames/${v.sub}/${fr.C || fr.R || fr.L}`;
  const bb = { x: Math.round(c.x), y: Math.round(c.y),
               w: Math.round(c.w), h: Math.round(c.h), W: fr.W, H: fr.H };
  let box = document.getElementById("sgbox");
  if (!box) { box = document.createElement("div"); box.id = "sgbox"; box.className = "modal"; document.body.appendChild(box); }
  box.style.display = "flex";
  box.innerHTML = `
    <div class="modal-box" style="width:470px">
      <div class="modal-head"><b>직접 그린 박스 — 벡터 DB 후보로 제출</b><div class="spacer"></div>
        <button class="ghost" onclick="document.getElementById('sgbox').remove()">닫기</button></div>
      <div style="padding:14px">
        <div style="display:flex;gap:14px;align-items:flex-start">
          <div class="crop-prev" style="${cropStyle(bb, url)}"></div>
          <div class="muted small" style="line-height:1.7">${v.filename}<br>
            프레임 ${window._fidx} · 직접 그림<br>
            좌표 ${bb.x},${bb.y} · ${bb.w}×${bb.h}px</div>
        </div>
        <div class="form-row" style="margin-top:12px">
          <label style="width:64px">종</label>
          <select id="sg-sp" style="flex:1">${spOptionsHtml("")}</select>
        </div>
        <div class="form-row">
          <label style="width:64px">메모</label>
          <input id="sg-note" style="flex:1" placeholder="선택 사항 (예: AI 가 놓친 개체)">
        </div>
        <div class="muted small">AI 가 못 잡은 개체를 사람이 직접 표시한 것입니다.
          [벡터 승인]에서 승인하면 모델 새 버전에 반영됩니다.</div>
      </div>
      <div class="modal-foot"><div class="spacer"></div>
        <button onclick="submitManual(${v.id},${bb.x},${bb.y},${bb.w},${bb.h})">제출</button></div>
    </div>`;
};

window.submitManual = async (vid, x, y, w, h) => {
  try {
    const r = await api(`/api/videos/${vid}/stage-manual`, { method: "POST",
      body: JSON.stringify({ frame_idx: window._fidx, x, y, w, h,
        species: $("#sg-sp").value, note: $("#sg-note").value.trim() }) });
    document.getElementById("sgbox").remove();
    await loadManual(window._fidx);
    $("#fx-msg").innerHTML =
      `<span class="pill ok">직접 그린 박스 제출됨</span> ${r.species_ko} — [벡터 승인] 에서 확인`;
  } catch (e) { ui.error(e.message); }
};

window.goFrame = (fidx, box) => selFrame(fidx, box);   // 최다개체/다른 종 버튼용

/* 창 크기가 바뀌면 박스 위치를 다시 계산 */
addEventListener("resize", () => {
  const img = document.getElementById("rv-imgR");
  if (img && img.complete && window._video && window._clickable)
    placeBoxes(img, window._fidx);
});

/* 단축키는 두지 않습니다 (요청으로 전부 제거) */

/* ---------- 벡터 후보 (능동학습) ---------- */
let SG = { tab: "all", species: "", modelId: null };   // 0811: 전체 탭 기본 · 종별 필터
let SGOPT = null;   // 종 선택 목록 캐시

function cropStyle(b, url) {
  /* 프레임 이미지에서 박스 영역만 CSS 로 잘라 보여준다 (크롭 파일 없이) */
  const s = Math.min(240 / (b.w || 1), 170 / (b.h || 1), 2.5);
  const r = (v) => Math.round(v * s);
  return `width:${r(b.w)}px;height:${r(b.h)}px;background-image:url('${url}');` +
         `background-size:${r(b.W || b.w)}px ${r(b.H || b.h)}px;` +
         `background-position:-${r(b.x)}px -${r(b.y)}px;`;
}

async function loadSpOptions() {
  if (!SGOPT) {
    const mid = SG.modelId || RV.modelId;
    SGOPT = await api("/api/staged/species-options" + (mid ? "?model_id=" + mid : ""));
  }
  return SGOPT;
}

function spOptionsHtml(sel) {
  const op = (o) => `<option value="${o.code}" ${o.code === sel ? "selected" : ""}>${o.ko}</option>`;
  const neg = SGOPT.filter((o) => o.negative);
  const sp = SGOPT.filter((o) => !o.negative);
  const inM = sp.filter((o) => o.in_model), rest = sp.filter((o) => !o.in_model);
  /* 오탐 교정(배경)은 종이 아니라서 맨 끝에 따로 묶는다 */
  const negHtml = neg.length
    ? `<optgroup label="동물이 아님 (오탐 교정)">${neg.map(op).join("")}</optgroup>` : "";
  if (!inM.length) return rest.map(op).join("") + negHtml;
  return `<optgroup label="모델에 있는 종">${inM.map(op).join("")}</optgroup>` +
         `<optgroup label="그 외 (신규 클래스로 추가됨)">${rest.map(op).join("")}</optgroup>` +
         negHtml;
}

window.openStage = async (fidx, bi) => {
  const v = window._video; if (!v) return;
  const fr = (v.frames || []).find((f) => f.idx === fidx); if (!fr) return;
  const b = (fr.boxes || [])[bi]; if (!b) return;
  try { await loadSpOptions(); } catch (e) { ui.error(e.message); return; }
  const url = `/frames/${v.sub}/${fr.R || fr.L}`;
  const bb = { x: b.x, y: b.y, w: b.w, h: b.h, W: fr.W, H: fr.H };
  let box = document.getElementById("sgbox");
  if (!box) { box = document.createElement("div"); box.id = "sgbox"; box.className = "modal"; document.body.appendChild(box); }
  box.style.display = "flex";
  box.innerHTML = `
    <div class="modal-box" style="width:470px">
      <div class="modal-head"><b>벡터 DB 후보로 제출</b><div class="spacer"></div>
        <button class="ghost" onclick="document.getElementById('sgbox').remove()">닫기</button></div>
      <div style="padding:14px">
        <div style="display:flex;gap:14px;align-items:flex-start">
          <div class="crop-prev" style="${cropStyle(bb, url)}"></div>
          <div class="muted small" style="line-height:1.7">${v.filename}<br>
            프레임 ${fidx} · 박스 ${bi + 1}<br>
            AI 판정: <b>${b.cls_ko || "-"}</b> ${Math.round((b.cls_conf || 0) * 100)}%</div>
        </div>
        <div class="form-row" style="margin-top:12px">
          <label style="width:64px">종</label>
          <select id="sg-sp" style="flex:1">${spOptionsHtml(b.cls)}</select>
        </div>
        <div class="form-row">
          <label style="width:64px">메모</label>
          <input id="sg-note" style="flex:1" placeholder="선택 사항 (예: 정면이 잘 나옴)">
        </div>
        <div class="muted small">제출하면 [벡터 승인]에서 승인 담당이 확인한 뒤
          모델(벡터 DB) 새 버전에 반영됩니다.<br>
          나뭇가지·물결·야간 얼룩을 동물로 잘못 잡은 박스는
          목록 맨 아래 <b>배경(동물 아님)</b> 으로 제출하세요. 오탐이 줄어듭니다.</div>
      </div>
      <div class="modal-foot"><div class="spacer"></div>
        <button onclick="submitStage(${v.id},${fidx},${bi})">제출</button></div>
    </div>`;
};

window.submitStage = async (vid, fidx, bi) => {
  try {
    const r = await api(`/api/videos/${vid}/stage`, { method: "POST",
      body: JSON.stringify({ frame_idx: fidx, box: bi,
        species: $("#sg-sp").value, note: $("#sg-note").value.trim() }) });
    document.getElementById("sgbox").remove();
    const o = document.getElementById(`ov-${fidx}-${bi}`);
    if (o) o.classList.add("staged");
    const m = $("#fx-msg");
    if (m) m.innerHTML = `<span class="pill ok">벡터 후보 제출됨</span> ${r.species_ko} — [벡터 승인] 메뉴에서 진행 확인`;
  } catch (e) { ui.error(e.message); }
};

/* --- 벡터 승인 화면 --- */
async function viewVector() {
  const [sum, models, spm] = await Promise.all([
    api("/api/staged/summary"), api("/api/models"), api("/api/master/species")]);
  let items = await api("/api/staged" + (SG.tab === "all" ? "" : "?status=" + SG.tab));
  // 0811: 종별 필터 — 기준정보의 종 목록으로 거른다 (검수 화면 왼쪽 필터처럼)
  if (SG.species) items = items.filter((it) => it.species_ko === SG.species);
  const spNames = spm.items.filter((x) => x.is_active && x.field !== "제외").map((x) => x.name_ko);
  const okModels = models.filter((m) => m.ok);
  if (!SG.modelId && okModels.length) SG.modelId = okModels[0].id;
  try { await loadSpOptions(); } catch (e) { SGOPT = []; }
  const canApprove = LEVEL[ME.role] >= LEVEL.approver;
  const totalN = sum.pending + sum.approved + sum.rejected + sum.merged;

  $("#view").innerHTML = `
    <h2 class="section">벡터 승인</h2>
    ${canApprove ? '<div class="card" id="mg-card" style="margin-bottom:12px">불러오는 중...</div>' : ""}
    <div class="filters" style="flex-wrap:nowrap;align-items:center"><div class="tabs" style="margin:0;flex-wrap:nowrap">
      ${[["all","전체",totalN],["pending","대기",sum.pending],
         ["approved","승인",sum.approved],["rejected","반려",sum.rejected]]
        .map(([k,l,n]) => `<span class="tab ${SG.tab===k?"on":""}"
          onclick="SG.tab='${k}';viewVector()">${l} ${n}</span>`).join("")}
    </div>
      <select onchange="SG.species=this.value;viewVector()"
        style="padding:4px 12px;font-size:13px;border-radius:15px">
        <option value="">전체</option>
        ${spNames.map((n) => `<option ${SG.species === n ? "selected" : ""}>${n}</option>`).join("")}
      </select>
    </div>
    <div class="sg-grid">
      ${items.map(sgCard).join("") ||
        `<div class="muted" style="padding:14px">항목이 없습니다.
         [② 검수] 화면에서 프레임의 박스를 클릭해 제출하세요.</div>`}
    </div>`;
  if (canApprove) renderMergePanel(okModels);
}

function sgCard(it) {
  const st = { pending: ["", "대기"], approved: ["ok", "승인"],
               rejected: ["no", "반려"], merged: ["ok", "반영됨"] }[it.status] || ["", it.status];
  const canApprove = LEVEL[ME.role] >= LEVEL.approver;
  const mine = it.submitted_by === ME.id;
  const prev = it.img_url && it.bbox && it.bbox.w
    ? `<div class="crop-prev" style="${cropStyle(it.bbox, it.img_url)}"></div>`
    : '<div class="crop-prev empty">이미지 없음</div>';
  const acts = [];
  if (canApprove && it.status === "pending")
    acts.push(`<select id="sg-sp-${it.id}" style="flex:1">${spOptionsHtml(it.proposed_species)}</select>`,
              `<button onclick="decideStage(${it.id},'approve')">승인</button>`,
              `<button class="ghost" onclick="decideStage(${it.id},'reject')">반려</button>`);
  else if (canApprove && (it.status === "approved" || it.status === "rejected"))
    acts.push(`<button class="ghost" onclick="decideStage(${it.id},'reset')">대기로 되돌리기</button>`);
  if (mine && it.status === "pending")
    acts.push(`<button class="ghost" onclick="delStage(${it.id})">제출 취소</button>`);
  return `<div class="card sg-card">
    <div style="display:flex;gap:12px">
      ${prev}
      <div class="small" style="flex:1;line-height:1.7">
        <div><b>${it.species_ko}</b> <span class="pill ${st[0]}">${st[1]}</span></div>
        <div class="muted">${it.video_name || "-"} · 프레임 ${it.frame_idx}</div>
        <div class="muted">AI 판정: ${it.ai_ko || "-"}${it.bbox && it.bbox.cls_conf
          ? " " + Math.round(it.bbox.cls_conf * 100) + "%" : ""}</div>
        <div class="muted">제출: ${it.submitter || "-"} ${(it.submitted_at || "").slice(5, 16).replace("T", " ")}</div>
        ${it.note ? `<div class="muted">메모: ${it.note}</div>` : ""}
        ${it.review_note ? `<div class="muted">검수: ${it.review_note}</div>` : ""}
      </div>
    </div>
    ${acts.length ? `<div class="form-row" style="margin:8px 0 0">${acts.join("")}</div>` : ""}
  </div>`;
}

async function renderMergePanel(okModels) {
  const el = $("#mg-card"); if (!el) return;
  if (!okModels.length) {
    el.innerHTML = '<div class="muted">반영할 수 있는 정상 모델이 없습니다. [모델 관리]를 확인하세요.</div>';
    return;
  }
  let pv;
  try { pv = await api("/api/staged/merge-preview?model_id=" + SG.modelId); }
  catch (e) { el.innerHTML = `<div class="muted">${e.message}</div>`; return; }
  const chips = pv.per_species.map((p) =>
    `<span class="chip" style="cursor:default">${p.species_ko} ${p.count}${p.is_new ? " · 신규" : ""}</span>`).join(" ");
  const cand = pv.per_species.filter((p) => p.new_candidate);
  el.innerHTML = `
    <h3 style="margin-top:0">모델 반영 — 승인된 후보로 새 버전 만들기</h3>
    <div class="form-row">
      <label style="width:80px">기준 모델</label>
      <select onchange="SG.modelId=+this.value;SGOPT=null;viewVector()">
        ${okModels.map((m) => `<option value="${m.id}" ${m.id === SG.modelId ? "selected" : ""}>
          ${m.name} ${m.version} (벡터 ${(m.n_vectors || 0).toLocaleString()})</option>`).join("")}
      </select>
      <label>새 버전</label>
      <input id="mg-ver" value="${pv.suggest_version}" style="width:100px">
      <button onclick="runMerge()" ${pv.approved ? "" : "disabled"}>반영 실행</button>
    </div>
    <div class="muted small" style="margin:6px 0">승인된 후보 <b>${pv.approved}</b>개
      · 기존 버전은 그대로 남고 새 버전 폴더가 만들어집니다
      ${pv.replace_new_per_old ? ` · 교체 정책: 신규 ${pv.replace_new_per_old}개당 과거 벡터 1개 제거` : ""}</div>
    <div class="chips">${chips || '<span class="muted small">승인된 후보가 없습니다</span>'}</div>
    ${cand.length ? `<div class="warnbar" style="margin:8px 0 0">신규 클래스 후보 도달:
      ${cand.map((c) => `${c.species_ko} ${c.count}개`).join(", ")} (기준 ${pv.new_class_threshold}개)</div>` : ""}
    ${!pv.can_real ? `<div class="warnbar" style="margin:8px 0 0">${pv.mock_allowed
      ? "모의 모드 — 가짜 벡터로 절차만 테스트됩니다. 실제 반영은 GPU 실서버에서 하세요."
      : "실서버(GPU)에서만 반영할 수 있습니다 — " + pv.reason}</div>` : ""}`;
}

window.decideStage = async (id, action) => {
  let note = "";
  if (action === "reject") note = await ui.prompt("반려 사유 (비워도 됩니다)") || "";
  const sp = document.getElementById(`sg-sp-${id}`);
  try {
    await api(`/api/staged/${id}/decide`, { method: "POST",
      body: JSON.stringify({ action, species: sp ? sp.value : null, note }) });
    viewVector();
  } catch (e) { ui.error(e.message); }
};

window.delStage = async (id) => {
  if (!await ui.confirm("제출을 취소할까요?")) return;
  try { await api(`/api/staged/${id}`, { method: "DELETE" }); viewVector(); }
  catch (e) { ui.error(e.message); }
};

window.runMerge = async () => {
  const ver = $("#mg-ver").value.trim();
  if (!ver) { ui.notice("새 버전 이름을 입력하세요"); return; }
  if (!await ui.confirm(`승인된 후보를 반영해 새 버전 [${ver}] 을 만듭니다.\n기존 버전은 그대로 보존됩니다. 진행할까요?`)) return;
  try {
    const r = await api(`/api/models/${SG.modelId}/merge-staged`,
      { method: "POST", body: JSON.stringify({ version: ver }) });
    ui.notice(`반영 완료 — ${r.name} ${r.version}\n벡터 ${r.added}개 추가`
      + (r.removed ? `, 과거 ${r.removed}개 교체` : "")
      + (r.new_classes.length ? `\n신규 클래스: ${r.new_classes.join(", ")}` : "")
      + (r.skipped ? `\n이미지 없어 건너뜀: ${r.skipped}개` : "")
      + (r.mock ? "\n※ 모의 벡터 (테스트용)" : ""));
    SG.tab = "all"; SGOPT = null; viewVector();
  } catch (e) { ui.error(e.message); }
};

/* ---------- 내보내기 (0811: 결과 / 영상 파일 정리 탭 분리) ---------- */
let EX = { tab: "report" };
async function viewExport() {
  const runs = await api("/api/runs?limit=30");
  if (!runs.length) { $("#view").innerHTML = '<div class="placeholder">먼저 실행하세요.</div>'; return; }
  const rid = RV.runId || runs[0].id; RV.runId = rid;
  const sum = await api(`/api/runs/${rid}/summary`);
  const ready = sum.confirmed > 0;

  $("#view").innerHTML = `
    <h2 class="section">내보내기</h2>
    <div class="tabs" style="margin-bottom:16px;gap:18px">
      <span class="tab ${EX.tab === "report" ? "on" : ""}" style="padding:10px 30px;font-size:15.5px"
        onclick="EX.tab='report';viewExport()">결과</span>
      <span class="tab ${EX.tab === "files" ? "on" : ""}" style="padding:10px 30px;font-size:15.5px"
        onclick="EX.tab='files';viewExport()">파일 정리</span>
    </div>
    ${!ready ? '<div class="warnbar">확인 완료된 영상이 없습니다. [검수]에서 먼저 확인하세요.</div>' : ""}
    ${EX.tab === "report" ? `
    <div class="card" style="width:100%;max-width:none">
      <h3 style="margin-top:0">조사결과 엑셀</h3>
      <div class="muted small" style="margin-bottom:10px">기관 제출 양식으로 저장합니다. (Ctrl+S = 엑셀 저장)</div>
      <div class="form-row">
        <input id="rp-path" style="flex:1;cursor:pointer" readonly
          placeholder="클릭해서 저장 폴더 선택 (조사결과.xlsx 로 저장)" onclick="pickFolder('rp-path', true)">
      </div>
      <div class="form-row" style="margin-top:16px">
        <button class="ghost" onclick="previewReport()">미리보기</button>
        <button onclick="saveReport()" ${ready ? "" : "disabled"}>엑셀 저장</button>
      </div>
    </div>` : `
    <div class="card" style="width:100%;max-width:none">
      <h3 style="margin-top:0">파일 정리</h3>
      <div class="muted small" style="margin-bottom:10px">확인된 영상을 종별 폴더에 종별 이름으로 복사합니다.</div>
      <div class="form-row">
        <input id="ex-dir" style="flex:1;cursor:pointer" readonly
          placeholder="클릭해서 저장 폴더 선택" onclick="pickFolder('ex-dir')">
      </div>
      <div class="form-row">
        <button class="ghost" onclick="previewExport2()">미리보기</button>
        <button onclick="runExport2()" ${ready ? "" : "disabled"}>파일 정리</button>
      </div>
    </div>`}
    <div id="ex-res" style="margin-top:14px"></div>`;
}

window.previewReport = async () => {
  const p = await api(`/api/runs/${RV.runId}/report/preview`);
  $("#ex-res").innerHTML = `
    ${p.warnings.length ? `<div class="warnbar"><b>확인 필요</b><div class="muted small">
       ${p.warnings.join("<br>")}</div></div>` : ""}
    <div style="overflow:auto"><table class="xls">
      <tr>${p.headers.map((h) => `<th>${h}</th>`).join("")}</tr>
      ${p.rows.map((r) => `<tr>${p.headers.map((h) =>
        `<td>${r[h] ?? ""}</td>`).join("")}</tr>`).join("")}
    </table></div>`;
};

window.saveReport = async () => {
  let path = $("#rp-path").value.trim();
  if (!path) { ui.notice("저장 경로를 지정하세요"); return; }
  if (!/\.(xlsx|csv)$/i.test(path)) path = path.replace(/[\\/]+$/, "") + "/조사결과.xlsx";
  try {
    const r = await api("/api/report", { method: "POST",
      body: JSON.stringify({ run_id: RV.runId, out_path: path }) });
    $("#ex-res").innerHTML = `<div class="card"><span class="pill ok">저장 완료</span>
      ${r.count}건 → ${r.path}
      ${r.warnings.length ? `<div class="muted small" style="margin-top:6px">${r.warnings.join("<br>")}</div>` : ""}</div>`;
  } catch (e) { ui.error(e.message); }
};

function ex2Body() {
  // 0811: 이름 형식·종별 폴더·복사 옵션은 화면에서 빼고 기본값으로 고정
  return { run_id: RV.runId, out_dir: ($("#ex-dir").value || "").trim(),
    pattern: "{종}_{번호}", start_index: 0, pad: 0,
    group_by_species: true, include_background: false,
    mode: "copy", only_confirmed: true };
}

window.previewExport2 = async () => {
  const r = await api("/api/export/preview", { method: "POST", body: JSON.stringify(ex2Body()) });
  $("#ex-res").innerHTML = `
    <table>
      <tr><th>원본</th><th></th><th>저장 위치</th></tr>
      ${r.items.filter((p) => !p.skip).slice(0, 80).map((p) => {
        const parts = p.new.split(/[\\/]/);
        const file = parts.pop(); const folder = parts.join(" › ");
        return `<tr><td class="muted small">${p.original}</td><td class="muted">→</td>
          <td>${folder ? `<span class="pill">${folder}</span> ` : ""}<b>${file}</b></td></tr>`;
      }).join("")}
    </table>`;
};

window.runExport2 = async () => {
  const b = ex2Body();
  if (!b.out_dir) { ui.notice("저장 폴더를 지정하세요"); return; }
  if (b.mode === "move" && !await ui.confirm("원본을 '이동'합니다. 계속할까요?")) return;
  const r = await api("/api/export", { method: "POST", body: JSON.stringify(b) });
  $("#ex-res").innerHTML = `<div class="card"><span class="pill ok">완료</span>
    성공 ${r.ok} · 제외 ${r.skipped} · 실패 ${r.failed}<br>
    <span class="muted small">${r.out_dir}</span></div>`;
};

/* ---------- 폴더 선택기 ---------- */
window.pickFolder = async (targetId, isFile) => {
  window._pickTarget = targetId; window._pickFile = isFile;
  const cur = ($("#" + targetId).value || "").replace(/[^\\/]*$/, "");
  // 0826: 윈도우 기본 폴더 선택창(서버가 같은 PC 에서 띄움) → 안 되면 앱 내 탐색기
  try {
    const r = await api("/api/dialog/folder?start=" + encodeURIComponent(cur));
    if (r && r.supported) {
      if (r.busy) return;                                   // 이미 창이 떠 있음
      if (r.path) {
        const t = $("#" + targetId);
        t.value = r.path + (isFile ? "\\조사결과.xlsx" : "");
        t.dispatchEvent(new Event("change"));
        if (targetId === "rn-in") scanIn();
      }
      return;                                               // 취소 → 아무것도 안 함
    }
  } catch (e) { /* 구버전 서버·비윈도우 → 아래 탐색기 */ }
  showPicker(cur);
};

async function showPicker(path) {
  const d = await api("/api/browse?path=" + encodeURIComponent(path || ""));
  let box = document.getElementById("picker");
  if (!box) {
    box = document.createElement("div"); box.id = "picker"; box.className = "modal";
    document.body.appendChild(box);
  }
  box.innerHTML = `
    <div class="modal-box">
      <div class="modal-head">
        <b>폴더 선택</b>
        <div class="spacer"></div>
        <button class="ghost tiny" onclick="closePicker()">닫기</button>
      </div>
      <div class="crumbs">
        <button class="ghost tiny" onclick="showPicker('')">내 컴퓨터</button>
        ${d.parent ? `<button class="ghost tiny" onclick="showPicker('${esc(d.parent)}')">상위 폴더</button>` : ""}
        <span class="muted small">${d.path || ""}</span>
      </div>
      ${d.error ? `<div class="warnbar">${d.error}</div>` : ""}
      <div class="fold-list">
        ${d.folders.map((f) => `<div class="fold" ondblclick="showPicker('${esc(f.path)}')"
            onclick="markFold(this,'${esc(f.path)}')">
          <span>📁 ${f.name}</span>
          ${f.videos ? `<span class="pill ok">영상 ${f.videos}</span>` : ""}
        </div>`).join("") || '<div class="muted" style="padding:12px">하위 폴더 없음</div>'}
      </div>
      <div class="modal-foot">
        <span class="muted small">${d.videos_here ? `이 폴더에 영상 ${d.videos_here}개` : ""}</span>
        <div class="spacer"></div>
        <span class="muted small" id="pk-sel">${d.path || ""}</span>
        <button onclick="usePicker()">이 폴더 사용</button>
      </div>
    </div>`;
  window._pkPath = d.path || "";
  box.style.display = "flex";
}
function esc(s) { return String(s).replace(/\\/g, "\\\\").replace(/'/g, "\\'"); }
window.markFold = (el, p) => {
  document.querySelectorAll(".fold").forEach((e) => e.classList.remove("on"));
  el.classList.add("on"); window._pkPath = p; $("#pk-sel").textContent = p;
};
window.closePicker = () => { const b = document.getElementById("picker"); if (b) b.style.display = "none"; };
window.usePicker = () => {
  const t = $("#" + window._pickTarget);
  t.value = window._pkPath + (window._pickFile ? "/조사결과.xlsx" : "");
  closePicker();
  if (window._pickTarget === "rn-in") scanIn();
};

/* ---------- 관리자 (기록 · 사용자 · 운영 통합, 0811) ---------- */
let ADM = { tab: "audit" };
async function viewAdmin() {
  // 역할에 맞는 탭만 보여준다 (기록: 승인 이상 · 사용자/운영: 관리자)
  const tabs = [["audit", "기록", "approver"], ["users", "사용자", "admin"],
                ["maint", "운영", "admin"]]
    .filter(([k, l, r]) => LEVEL[ME.role] >= LEVEL[r]);
  if (!tabs.some(([k]) => k === ADM.tab)) ADM.tab = tabs.length ? tabs[0][0] : "audit";
  const sub = { audit: viewAudit, users: viewUsers, maint: viewMaint }[ADM.tab] || viewAudit;
  await sub();
  $("#view").insertAdjacentHTML("afterbegin", `
    <div class="tabs" style="margin-bottom:16px">
      ${tabs.map(([k, l]) => `<span class="tab ${ADM.tab === k ? "on" : ""}"
        onclick="ADM.tab='${k}';viewAdmin()">${l}</span>`).join("")}
    </div>`);
}

/* 0926: 세부 종 목록 창 · 보정 목록 · 새 판 불러오기 */
window.kslSubList = async (sp) => {
  const d = await api("/api/ksl/sub?species=" + encodeURIComponent(sp));
  const tr = d.rows.map((r) => `<tr class="${r.protected ? "prot" : ""}"><td>${ui.esc(r.fam_ko)}</td>
      <td>${r.is_ssp && r.parent_name ? `<span class="muted">└ </span>` : ""}<b>${ui.esc(r.name_ko)}</b>${r.is_ssp ? `<span class="sspt">${r.parent_name ? ui.esc(r.parent_name) + "의 " : ""}아종</span>` : ""}</td>
      <td><i>${ui.esc(r.sci_name)}</i></td><td class="m small">${ui.esc(r.ktsn)}</td><td>${r.grade !== "해당없음" ? ui.esc(r.grade) + "급" : ""}</td><td>${r.natmon ? "천연기념물" : ""}</td>
      <td class="small" style="color:var(--warn)">${r.fixed ? "법정 목록으로 보정" : ""}</td></tr>`).join("");
  await ui.dialog({ icon: "i", title: `${d.species} — 세부 종 ${d.count}종 (보호종 ${d.protected})`, w: 900,
    html: `<p class="sub">${ui.esc(d.note)} · 국가생물종목록</p><div style="max-height:60vh;overflow:auto"><table><tr><th>과</th><th>국명</th><th>학명</th><th>KTSN</th><th>멸종위기</th><th>천연기념물</th><th></th></tr>${tr}</table></div>`,
    buttons: [{ label: "닫기", primary: true, value: true }] });
};
window.kslFixes = async () => {
  const k = await api("/api/ksl/meta");
  await ui.dialog({ icon: "i", title: `수정 내역 ${(k.fixes || []).length}건`, w: 560,          // 0928 #4 · #5
    html: '<p class="sub">국가생물종 API 값이 법정 목록(환경부 멸종위기 야생생물 · 국가유산청 천연기념물)과 다른 종입니다.</p><table>' +
      (k.fixes || []).map((f) => `<tr><td class="m small">${ui.esc(f.ktsn)}</td><td>${ui.esc(f.why)}</td></tr>`).join("") + "</table>",
    buttons: [{ label: "닫기", primary: true, value: true }] });
};
window.kslImport = async () => {
  if (LEVEL[ME.role] < LEVEL.approver) { await masterGuard("species"); return; }
  const inp = document.createElement("input"); inp.type = "file"; inp.accept = ".xlsx";
  inp.onchange = async () => {
    const f = inp.files[0]; if (!f) return;
    const send = async (dry) => { const fd = new FormData(); fd.append("file", f); fd.append("dry_run", dry ? "true" : "false");
      const r = await fetch("/api/ksl/import", { method: "POST", body: fd, credentials: "same-origin" });
      const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.detail || "불러오지 못했습니다"); return j; };
    try {
      const s = await send(true);
      const li = (k, l) => s[k] ? `<div class="dlg-kv one"><span>${l}</span><b>${s[k]}건</b></div>${(s.sample[k] || []).length ? `<p class="sub small">${ui.esc(s.sample[k].join(" · "))}</p>` : ""}` : "";
      const ok = await ui.confirm({ title: `${s.ver} — ${s.total}행`, ok: "적용",
        html: li("added", "새 종") + li("removed", "빠진 종") + li("renamed", "국명 바뀜") + li("sci", "학명 바뀜") +
          '<p class="sub">보호 등급은 같은 KTSN 의 지금 값을 이어받습니다. 이미 확정된 조사기록은 확정 당시 값 그대로입니다.</p>' });
      if (!ok) return;
      await send(false);
      ui.toast({ title: "표준 목록을 새 버전으로 바꿨습니다", sub: s.ver });
      mtSpecies();
    } catch (e) { ui.error(e.message); }
  };
  inp.click();
};

/* S5a · N-13: 종 목록 · 조사지점 · 선택 항목 · 기관 정보 변경 — 설정은 모든 계정이 보지만 바꾸는 것은 작업자 (승인)만.
   바꾸기 전에 「모든 계정에 반영 · 확정된 기록은 그대로 · 변경 내역 기록」을 알리고 묻는다(C-4 · C-5 · C-7 · C-9) */
const MASTER_WHAT = { species: ["종 목록", "을", "은"], sites: ["조사지점", "을", "은"],
                      options: ["선택 항목", "을", "은"], org: ["기관 정보", "를", "는"] };
/* need = 바꿀 수 있는 가장 낮은 권한(기본 작업자 (승인)). 조사지점 추가 · 고치기 · 숨기기 · 삭제 = 모든 계정(0928 #3 · 03:09) */
async function masterGuard(kind, change, need) {
  const [what, eul, eun] = MASTER_WHAT[kind] || ["기준정보", "를", "는"];
  need = need || "approver";
  if (LEVEL[ME.role] < LEVEL[need]) {
    await ui.message({ tone: "warn", title: need === "admin" ? `${what}${eun} 관리자 계정만 고치거나 숨길 수 있습니다`
        : `${what}${eun} 작업자 (승인) 계정만 바꿀 수 있습니다`,
      text: kind === "sites" ? "조사지점은 모든 계정이 바꿀 수 있습니다." : "설정은 모든 계정이 볼 수 있습니다. 바꿔야 하면 승인 권한이 있는 계정에 요청하세요." });
    return false;
  }
  return ui.confirm({ tone: "warn", title: `${what}${eul} 변경할까요?`, ok: "변경",
    html: `<p>${what}${eun} <b>모든 계정</b>의 검수 · 조사기록 · 통계에 함께 쓰입니다.</p>` +
      (change ? `<div class="dlg-kv one"><span>변경</span><b>${ui.esc(change)}</b></div>` : "") +
      '<p class="sub">이미 확정된 조사기록은 바뀌지 않습니다. 누가 언제 무엇을 바꿨는지 기록에 남습니다.</p>' });
}
const SP_LABEL = { name_ko: "종명", sci_name: "학명", grade: "멸종위기등급", natmon: "천연기념물", field: "분야명", is_active: "사용" };
const SITE_LABEL = { folder_name: "폴더명", site_code: "대상지코드", site_type: "대상지구분", pos_x: "위치_X", pos_y: "위치_Y", note: "비고", is_active: "사용" };
const onOff = (k, v) => (k === "is_active" ? (v ? "사용" : "사용 안 함") : k === "natmon" ? (v ? "예" : "아니요") : v);
window.editSp = async (id, k, v) => {
  const row = (window._spRows || []).find((x) => x.id === id) || {};
  if (!await masterGuard("species", `${row.name_ko || ""} ${SP_LABEL[k] || k} ${row[k] ?? ""} → ${onOff(k, v)}`)) { mtSpecies(); return; }
  try {
    await api(`/api/master/species/${id}`, { method: "PATCH", body: JSON.stringify({ [k]: v }) });
    ui.toast({ title: "종 목록을 변경했습니다", sub: `${row.name_ko || ""} ${SP_LABEL[k] || k} → ${onOff(k, v)}` });
  } catch (e) { ui.error(e.message); }
  mtSpecies();
};
window.delSp = async (id, name) => {
  if (!await masterGuard("species", `${name} 삭제 (사용 중이면 비활성 처리)`)) return;
  const r = await api(`/api/master/species/${id}`, { method: "DELETE" });
  if (r.reason) ui.notice(`비활성 처리했습니다: ${r.reason}`);
  mtSpecies();
};
window.addSpeciesRow = async () => {
  if (LEVEL[ME.role] < LEVEL.approver) { await masterGuard("species"); return; }
  const r = await KSL.find("종 추가 — 국가생물종목록에서 찾기"); if (!r) return;      // 0926: 학명 · 등급 · 천연기념물 자동
  const name = r.free || r.name_ko;
  if (!await masterGuard("species", `종 추가 ${name}${r.sci_name ? " (" + r.sci_name + ")" : ""}`)) return;
  await api("/api/master/species", { method: "POST", body: JSON.stringify(r.free ? { name_ko: name } :
    { name_ko: name, sci_name: r.sci_name, grade: r.grade, natmon: r.natmon, field: r.cls, ksl_code: r.ktsn }) });
  mtSpecies();
};

/* 0927b(사용자 17:54 #11): 조사기록에만 있는 이름(검수 때 「기타 (직접 입력)」) → 종 목록에 추가(승인자) */
window.addFreeSp = async (i) => {
  const f = (window._spFree || [])[i]; if (!f) return;
  if (!await masterGuard("species", `종 추가 ${f.name_ko}${f.sci_name ? " (" + f.sci_name + ")" : ""}`)) return;
  try {
    await api("/api/master/species", { method: "POST", body: JSON.stringify({ name_ko: f.name_ko, sci_name: f.sci_name || null,
      grade: f.grade || "해당없음", natmon: f.natmon ? 1 : 0, field: f.field || "포유류" }) });
    ui.toast({ title: "종 목록에 추가했습니다", sub: f.name_ko });
  } catch (e) { ui.error(e.message); }
  mtSpecies();
};

window.editSite = async (id, k, v) => {
  const row = (window._siteRows || []).find((x) => x.id === id) || {};
  if (!await masterGuard("sites", `${row.folder_name || ""} ${SITE_LABEL[k] || k} ${row[k] ?? ""} → ${onOff(k, v)}`, "worker")) { mtSites(); return; }   // 0928(03:09): 모든 계정
  try {
    await api(`/api/master/sites/${id}`, { method: "PATCH", body: JSON.stringify({ [k]: v }) });
    ui.toast({ title: "조사지점을 변경했습니다", sub: `${row.folder_name || ""} ${SITE_LABEL[k] || k} → ${onOff(k, v)}` });
  } catch (e) { ui.error(e.message); }
  mtSites();
};
window.addSiteRow = async () => {                         // 0927: 모든 계정
  const f = await ui.prompt("카메라 폴더명"); if (!f) return;
  const c = await ui.prompt("대상지코드", f); if (!c) return;
  if (!await masterGuard("sites", `지점 추가 ${f} (${c})`, "worker")) return;
  try {
    await api("/api/master/sites", { method: "POST", body: JSON.stringify({ folder_name: f, site_code: c }) });
    ui.toast({ title: `조사지점 「${f}」을 추가했습니다` });
  } catch (e) { ui.error(e.message); }
  mtSites();
};
/* 0927(사용자 17:54): 조사지점 삭제(0928 #3: 모든 계정) — 그 지점으로 남은 조사기록 · 검수 안 한 영상이 있으면 지우지 않고 알린 뒤
   [조사기록에서 바꾸기](그 카메라만 거른 조사기록 — 대상지를 다른 지점으로 바꾼 뒤 돌아와 다시 삭제) */
window.delSite = async (id, name) => {
  if (!await masterGuard("sites", `${name} 지점 삭제`, "worker")) return;
  try {
    await api(`/api/master/sites/${id}`, { method: "DELETE" });
    ui.toast({ title: `조사지점 「${name}」을 삭제했습니다` });
  } catch (e) {
    if (e.status !== 409 || !e.detail || typeof e.detail !== "object") { ui.error(e.message); return mtSites(); }
    const d = e.detail;
    const v = await ui.dialog({ tone: "warn", icon: "!", title: "이 조사지점은 아직 삭제할 수 없습니다", w: 480, cancelValue: null,
      html: `<p>${ui.esc(d.message)}.</p><div class="dlg-kv">${d.observations ? `<span>조사기록</span><b>${Number(d.observations).toLocaleString()}건</b>` : ""}` +
        `${d.videos ? `<span>검수하지 않은 영상</span><b>${Number(d.videos).toLocaleString()}편</b>` : ""}</div>` +
        `<p>조사기록에서 이 기록들의 <b>대상지</b>를 다른 조사지점으로 모두 바꾼 뒤, 다시 돌아와 [삭제]를 누르세요.` +
        `${d.videos ? " 검수하지 않은 영상은 검수(확정)하면 조사기록에서 바꿀 수 있습니다." : ""}</p>`,
      buttons: [{ label: "닫기", value: null }].concat(d.videos ? [{ label: "검수로 가기", value: "review" }] : [])
        .concat(d.observations ? [{ label: "조사기록에서 바꾸기 →", primary: true, value: "record" }] : []) });
    if (v === "record") return navigate("record", { camera: String(id), all: 1 });
    if (v === "review") return navigate("review", { camera: String(id), status: "pending" });
  }
  mtSites();
};
window.scanSites = async () => {
  const sys = await api("/api/system");
  const root = (sys.checks.find((c) => c.key === "video_root") || {}).path;
  const subs = await api("/api/browse/sites?root=" + encodeURIComponent(root));
  const exist = (await api("/api/master/sites")).map((s) => s.folder_name);
  const news = subs.filter((s) => !exist.includes(s.name));
  $("#site-scan").innerHTML = news.length ? `
    <div class="card"><b>${root}</b> 아래에서 찾은 새 폴더 ${news.length}개
      <div class="muted small" style="margin:6px 0">등록하면 대상지코드는 폴더명으로 채워집니다. 좌표는 직접 입력하세요.</div>
      ${news.map((s) => `<label style="margin-right:14px">
        <input type="checkbox" class="ns" value="${s.name}" checked> ${s.name} (영상 ${s.videos})</label>`).join("")}
      <div style="margin-top:10px"><button onclick="addScanned()">선택 등록</button></div>
    </div>` : `<div class="card muted">새로 등록할 폴더가 없습니다. (${root})</div>`;
};
window.addScanned = async () => {
  const names = [...document.querySelectorAll(".ns:checked")].map((e) => e.value);
  if (!names.length || !await masterGuard("sites", `지점 추가 ${names.join(", ")}`)) return;
  for (const n of names)
    await api("/api/master/sites", { method: "POST", body: JSON.stringify({ folder_name: n, site_code: n }) });
  mtSites();
};

window.addOpt = async (kind) => {
  const v = $("#op-" + kind).value.trim();
  if (!v) return;
  if (!await masterGuard("options", `항목 추가 ${v}`)) return;
  try { await api("/api/master/options", { method: "POST",
    body: JSON.stringify({ kind, value: v }) }); mtOptions(); }
  catch (e) { ui.error(e.message); }
};
window.editOpt = async (id, k, v) => {
  if (!await masterGuard("options", `${k === "value" ? "이름" : k === "sort_order" ? "순서" : "사용"} → ${onOff(k, v)}`)) { mtOptions(); return; }
  try { await api(`/api/master/options/${id}`, { method: "PATCH", body: JSON.stringify({ [k]: v }) }); }
  catch (e) { ui.error(e.message); mtOptions(); }
};
window.delOpt = async (id, v) => {
  if (!await masterGuard("options", `${v} 삭제 (사용 중이면 비활성 처리)`)) return;
  const r = await api(`/api/master/options/${id}`, { method: "DELETE" });
  if (r.mode === "disabled") ui.notice(`사용 중(${r.used}건)이라 비활성 처리했습니다.`);
  mtOptions();
};

window.saveOrg = async () => {
  const body = {};
  ["과제명","사무소명","대상지구분"].forEach((k) => body[k] = $("#og-" + k).value);
  if (!await masterGuard("org", Object.entries(body).map(([k, v]) => `${k} ${v}`).join(" · "))) return;
  try { await api("/api/master/org", { method: "PUT", body: JSON.stringify(body) }); }
  catch (e) { ui.error(e.message); return; }
  $("#og-msg").innerHTML = '<span class="pill ok">저장됨</span>';
};

/* ---------- 모델 관리 ---------- */
async function viewModels() {
  const isAdmin = ME.role === "admin";
  const list = await api("/api/models" + (isAdmin ? "?include_hidden=true" : ""));

  const rows = list.map((m) => {
    const top = (m.classes_kor || []).filter((c) => c.n)
      .sort((a, b) => b.n - a.n).slice(0, 5)
      .map((c) => `${c.ko} ${c.n.toLocaleString()}`).join(" · ");
    return `
    <tr>
      <td><b>${m.name}</b> <span class="pill">${m.version}</span>
          ${m.is_active ? "" : '<span class="pill no">숨김</span>'}</td>
      <td>${m.ok ? '<span class="pill ok">정상</span>' : '<span class="pill no">확인필요</span>'}
          <div class="muted">${m.status_text || ""}</div></td>
      <td class="muted small">${m.path}</td>
      <td class="muted small">${top || (m.classes.length ? m.classes.length + "개 클래스" : "-")}</td>
      <td>${m.note || ""}</td>
      <td class="muted small">${m.creator || "-"}<br>${(m.created_at || "").replace("T", " ")}</td>
      <td class="nowrap">
        <button class="ghost" onclick="showClasses(${m.id})">클래스</button>
        ${isAdmin ? (m.is_active
          ? `<button class="ghost" onclick="editNote(${m.id})">수정</button>
             <button class="ghost" onclick="hideModel(${m.id})">숨김</button>`
          : `<button class="ghost" onclick="restoreModel(${m.id})">복구</button>`) : ""}
      </td>
    </tr>`;
  }).join("");

  $("#view").innerHTML = `
    <h2 class="section">모델(벡터 DB) 관리</h2>
    <div class="toolbar">
      <span class="muted">실행 시 사용할 임베딩 DB입니다. 폴더에
        <code>dino_emb.npy · dino_label.npy · dino_meta.json</code> 이 있어야 합니다.</span>
      <div class="spacer"></div>
      ${isAdmin ? '<button onclick="addModelForm()">모델 추가</button>' : ""}
    </div>
    <div id="add-box"></div>
    <table>
      <tr><th>모델</th><th>상태</th><th>경로</th><th>구성</th><th>메모</th><th>등록</th><th></th></tr>
      ${rows || '<tr><td colspan="7" class="muted">등록된 모델이 없습니다.</td></tr>'}
    </table>
    <div id="cls-box"></div>`;
  window._models = list;
}

window.showClasses = (id) => {
  const m = window._models.find((x) => x.id === id);
  const list = (m.classes_kor || []).slice()
    .sort((a, b) => (b.n || 0) - (a.n || 0));
  const rows = list.map((c) => `<tr>
      <td><b>${c.ko}</b></td>
      <td class="muted small">${c.en}</td>
      <td class="muted small">${c.group}</td>
      <td>${c.n != null ? c.n.toLocaleString() : "-"}</td>
    </tr>`).join("");
  $("#cls-box").innerHTML = `
    <h3 class="section" style="margin-top:22px">${m.name} ${m.version} — 클래스 ${list.length}개
      ${m.dim ? `<span class="muted">(벡터 차원 ${m.dim})</span>` : ""}</h3>
    <table style="max-width:520px">
      <tr><th>종</th><th>영문</th><th>분류</th><th>벡터 수</th></tr>${rows}</table>`;
  $("#cls-box").scrollIntoView({ behavior: "smooth" });
};

window.addModelForm = () => {
  $("#add-box").innerHTML = `
    <div class="card">
      <div class="form-row">
        <input id="nm-name" placeholder="모델 이름" value="wildlife-dinov3" style="width:180px">
        <input id="nm-ver"  placeholder="버전 (예: v6)" style="width:110px">
        <input id="nm-path" placeholder="벡터 DB 폴더 경로" style="flex:1">
        <button class="ghost" onclick="checkPath()">폴더 검사</button>
      </div>
      <div class="form-row">
        <input id="nm-note" placeholder="메모 (선택)" style="flex:1">
        <button id="nm-save" onclick="saveModel()" disabled>등록</button>
        <button class="ghost" onclick="document.getElementById('add-box').innerHTML=''">취소</button>
      </div>
      <div id="nm-res" class="muted"></div>
    </div>`;
};

window.checkPath = async () => {
  const path = $("#nm-path").value.trim();
  if (!path) return;
  try {
    const r = await api("/api/models/inspect", { method: "POST", body: JSON.stringify({ path }) });
    const cls = r.classes.length ? `클래스 ${r.classes.length}개` : "";
    const vec = r.n_vectors ? ` / 벡터 ${r.n_vectors.toLocaleString()}개` : "";
    $("#nm-res").innerHTML = r.ok
      ? `<span class="pill ok">사용 가능</span> ${cls}${vec}`
      : `<span class="pill no">사용 불가</span> ${r.summary}`;
    $("#nm-save").disabled = !r.ok;
  } catch (e) { $("#nm-res").textContent = e.message; }
};

window.saveModel = async () => {
  try {
    await api("/api/models", { method: "POST", body: JSON.stringify({
      name: $("#nm-name").value.trim(), version: $("#nm-ver").value.trim(),
      path: $("#nm-path").value.trim(), note: $("#nm-note").value.trim() || null }) });
    reloadAI();
  } catch (e) { $("#nm-res").innerHTML = `<span class="pill no">${e.message}</span>`; }
};

window.editNote = async (id) => {
  const note = await ui.prompt("메모 수정");
  if (note === null) return;
  await api(`/api/models/${id}`, { method: "PATCH", body: JSON.stringify({ note }) });
  reloadAI();
};

window.hideModel = async (id) => {
  if (!await ui.confirm("이 모델을 숨김 처리할까요?\n(파일은 삭제되지 않으며 복구할 수 있습니다)")) return;
  const r = await api(`/api/models/${id}`, { method: "DELETE" });
  ui.notice(`숨김 처리했습니다.\n이 모델로 실행된 기록: ${r.runs_using}건`);
  reloadAI();
};

window.restoreModel = async (id) => {
  await api(`/api/models/${id}/restore`, { method: "POST" });
  reloadAI();
};

/* ---------- 시스템 ---------- */
async function viewSystem() {
  const s = await api("/api/system");
  const edit = s.can_edit;

  const rows = s.checks.map((c) => {
    const state = c.exists
      ? '<span class="pill ok">있음</span>'
      : (c.required ? '<span class="pill no">없음(필수)</span>' : '<span class="pill no">없음</span>');
    const pathCell = (edit && c.editable)
      ? `<input class="path-in" data-key="${c.key}" value="${c.path}">
         ${c.overridden ? `<button class="ghost tiny" onclick="resetPath('${c.key}')">초기값</button>` : ""}`
      : `<span class="muted small">${c.path}</span>`;
    return `<tr>
      <td class="nowrap">${c.label}${c.overridden ? ' <span class="pill">변경됨</span>' : ""}</td>
      <td>${pathCell}</td>
      <td class="nowrap">${state}</td>
    </tr>`;
  }).join("");

  $("#view").innerHTML = `
    <h2 class="section">시스템 설정</h2>
    <div class="card">
      <div>환경: <b>${s.env_name}</b>
        ${s.mock ? '<span class="pill">파이프라인 모의모드</span>'
                 : '<span class="pill ok">실제 파이프라인</span>'}</div>
      <div class="muted small" style="margin-top:6px">기준 폴더: ${s.base_dir}</div>
      <div class="muted small">설정 파일: ${s.config_file}</div>
    </div>

    <table style="margin-top:16px">
      <tr><th style="width:130px">항목</th><th>경로</th><th style="width:110px">상태</th></tr>
      ${rows}
    </table>

    ${edit ? `
    <div class="toolbar" style="margin-top:14px">
      <button onclick="savePaths()">경로 저장</button>
      <button class="ghost" onclick="reloadAI()">되돌리기</button>
      <span class="muted small">저장하면 즉시 적용됩니다(재시작 불필요).
        비우고 저장하면 config.yaml 초기값으로 돌아갑니다.</span>
    </div>
    <div id="path-msg" class="muted" style="margin-top:8px"></div>`
    : `<div class="muted" style="margin-top:12px">경로 수정은 관리자만 가능합니다.</div>`}`;
}

window.savePaths = async () => {
  const body = {};
  document.querySelectorAll(".path-in").forEach((el) => { body[el.dataset.key] = el.value; });
  try {
    const r = await api("/api/system/paths", { method: "PUT", body: JSON.stringify(body) });
    const bad = r.checks.filter((c) => c.editable && !c.exists).map((c) => c.label);
    $("#path-msg").innerHTML = bad.length
      ? `<span class="pill ok">저장됨</span> 다만 다음 경로는 아직 없습니다: <b>${bad.join(", ")}</b>`
      : '<span class="pill ok">저장됨</span> 모든 경로 확인';
    setTimeout(viewSystem, 1200);
  } catch (e) { $("#path-msg").innerHTML = `<span class="pill no">${e.message}</span>`; }
};

window.resetPath = async (key) => {
  await api("/api/system/paths", { method: "PUT", body: JSON.stringify({ [key]: "" }) });
  reloadAI();
};

/* ---------- 비밀번호 ---------- */
window.openPwChange = (forced) => {
  let box = document.getElementById("pwbox");
  if (!box) { box = document.createElement("div"); box.id = "pwbox"; box.className = "modal"; document.body.appendChild(box); }
  box.innerHTML = `
    <div class="modal-box" style="width:400px">
      <div class="modal-head"><b>비밀번호 변경</b><div class="spacer"></div>
        ${forced ? "" : '<button class="ghost tiny" onclick="closePw()">닫기</button>'}</div>
      <div style="padding:16px">
        ${forced ? '<div class="warnbar">처음 로그인했습니다. 비밀번호를 변경해주세요.</div>' : ""}
        <div class="form-row"><label style="width:100px">현재 비밀번호</label>
          <input id="pw-old" type="password" style="flex:1"></div>
        <div class="form-row"><label style="width:100px">새 비밀번호</label>
          <input id="pw-new" type="password" style="flex:1"></div>
        <div class="form-row"><label style="width:100px">새 비밀번호 확인</label>
          <input id="pw-new2" type="password" style="flex:1"></div>
        <div class="muted small">6자 이상, 숫자만은 불가</div>
        <div class="form-row" style="margin-top:10px">
          <button onclick="savePw()">변경</button>
          <span id="pw-msg" class="err"></span></div>
      </div>
    </div>`;
  box.style.display = "flex";
};
window.closePw = () => { const b = document.getElementById("pwbox"); if (b) b.style.display = "none"; };
window.savePw = async () => {
  const n = $("#pw-new").value;
  if (n !== $("#pw-new2").value) { $("#pw-msg").textContent = "새 비밀번호가 일치하지 않습니다"; return; }
  try {
    await api("/api/me/password", { method: "POST",
      body: JSON.stringify({ old_password: $("#pw-old").value, new_password: n }) });
    ui.notice("변경되었습니다. 다시 로그인해주세요.");
    location.reload();
  } catch (e) { $("#pw-msg").textContent = e.message; }
};

/* ---------- 사용자 ---------- */
async function viewUsers() {
  const list = await api("/api/users");
  /* 0811: 이름 변경 요청 대기 목록 (구버전 서버에는 API 가 없어 빈 목록 처리) */
  let reqs = [];
  try { reqs = await api("/api/name-requests"); } catch (e) {}
  const ROLE = { worker: "작업자", approver: "작업자 (승인)", admin: "관리자" };
  $("#view").innerHTML = `
    <h2 class="section">사용자</h2>
    <div class="toolbar">
      <span class="muted">작업자: 업로드 · 검수 · 내보내기 / 작업자 (승인): + 종 목록 · 조사지점 변경 · 남의 변경 되돌리기 / 관리자(개발자): + AI 관리 · 계정 · 백업</span>
      <div class="spacer"></div>
      <button onclick="addUserForm()">계정 추가</button>
    </div>
    <div id="u-add"></div>
    <table>
      <tr><th>아이디</th><th>이름</th><th>권한</th><th>상태</th><th>마지막 로그인</th><th></th></tr>
      ${list.map((u) => `<tr class="${u.is_active?"":"off"}">
        <td>${u.username} ${u.must_change_pw ? '<span class="pill">비번변경필요</span>' : ""}</td>
        <td>${u.display_name}</td><!-- 0811: 이름은 요청·승인 절차로만 변경 -->
        <td><select onchange="editUser(${u.id},'role',this.value)">
          ${Object.entries(ROLE).map(([k,v]) =>
            `<option value="${k}" ${u.role===k?"selected":""}>${v}</option>`).join("")}</select></td>
        <td><label><input type="checkbox" ${u.is_active?"checked":""}
             onchange="editUser(${u.id},'is_active',this.checked?1:0)"> 사용</label></td>
        <td class="muted small">${(u.last_login||"-").replace("T"," ")}</td>
        <td class="nowrap">
          <button class="ghost tiny" onclick="resetPw(${u.id},'${u.username}')">비번 초기화</button>
          <button class="ghost tiny" onclick="delUser(${u.id},'${u.username}')">삭제</button></td>
      </tr>`).join("")}
    </table>

    <h3 class="section" style="margin-top:24px">이름 변경 요청 대기
      <span class="muted small">사용자가 요청한 이름 — 승인하면 즉시 반영됩니다</span></h3>
    <table>
      <tr><th>아이디</th><th>현재 이름</th><th>요청 이름</th><th>요청 시각</th><th></th></tr>
      ${reqs.map((r) => `<tr>
        <td>${r.username}</td>
        <td>${r.display_name}</td>
        <td><b>${r.new_name}</b></td>
        <td class="muted small">${String(r.created_at || "").replace("T", " ")}</td>
        <td class="nowrap">
          <button class="tiny" onclick="decideNameReq(${r.id},'approve')">승인</button>
          <button class="ghost tiny" onclick="decideNameReq(${r.id},'reject')">거절</button></td>
      </tr>`).join("") || '<tr><td colspan="5" class="muted">대기 중인 요청이 없습니다.</td></tr>'}
    </table>`;
}
window.addUserForm = () => {
  $("#u-add").innerHTML = `<div class="card"><div class="form-row">
      <input id="nu-id" placeholder="아이디" style="width:130px">
      <input id="nu-nm" placeholder="이름" style="width:130px">
      <input id="nu-pw" type="password" placeholder="초기 비밀번호" style="width:160px">
      <select id="nu-rl"><option value="worker">작업자</option>
        <option value="approver">작업자 (승인)</option><option value="admin">관리자</option></select>
      <button onclick="saveUser()">추가</button>
      <button class="ghost" onclick="document.getElementById('u-add').innerHTML=''">취소</button>
    </div><div id="nu-msg" class="err"></div></div>`;
};
window.saveUser = async () => {
  try {
    await api("/api/users", { method: "POST", body: JSON.stringify({
      username: $("#nu-id").value.trim(), display_name: $("#nu-nm").value.trim(),
      password: $("#nu-pw").value, role: $("#nu-rl").value }) });
    viewAdmin();
  } catch (e) { $("#nu-msg").textContent = e.message; }
};
window.editUser = async (id, k, v) => {
  try { await api(`/api/users/${id}`, { method: "PATCH", body: JSON.stringify({ [k]: v }) }); }
  catch (e) { ui.error(e.message); viewAdmin(); }
};
window.resetPw = async (id, name) => {
  if (!await ui.confirm(`정말 ${name} 의 비밀번호를 초기화하시겠습니까?`)) return;   // 0811: 재확인
  const pw = await ui.prompt(`${name} 의 새 비밀번호 (6자 이상)`);
  if (!pw) return;
  try {
    await api(`/api/users/${id}`, { method: "PATCH", body: JSON.stringify({ new_password: pw }) });
    ui.notice("비밀번호를 변경했습니다. 새 비밀번호로 바로 사용 가능합니다.");
  } catch (e) { ui.error(e.message); }
};
window.delUser = async (id, name) => {
  if (!await ui.confirm(`정말 ${name} 계정을 삭제하시겠습니까?\n검수 기록이 있으면 비활성 처리됩니다.`)) return;   // 0811: 재확인
  try {
    const r = await api(`/api/users/${id}`, { method: "DELETE" });
    if (r.reason) ui.notice(r.reason);
    viewAdmin();
  } catch (e) { ui.error(e.message); }
};

/* ---------- 운영 ---------- */
async function viewMaint() {
  const [d, bks] = await Promise.all([api("/api/maint/disk"), api("/api/maint/backups")]);
  $("#view").innerHTML = `
    <h2 class="section">운영 관리</h2>
    <div class="cards2">
      <div class="card">
        <h3 style="margin-top:0">저장 공간</h3>
        <div>프레임 이미지 <b>${d.total}</b> · DB ${d.db_size}</div>
        <div class="muted small">디스크 여유 ${d.disk_free} / ${d.disk_total} (${d.disk_free_pct}%)</div>
        <div class="bar" style="margin-top:8px"><div style="width:${100-d.disk_free_pct}%"></div></div>
        <div class="form-row" style="margin-top:12px">
          <label>정리</label>
          <select id="cl-days"><option value="7">7일</option><option value="30" selected>30일</option>
            <option value="90">90일</option></select>
          <span class="muted small">지난 실행의 이미지 삭제</span>
          <button class="ghost" onclick="doCleanup()">정리</button>
        </div>
      </div>
      <div class="card">
        <h3 style="margin-top:0">백업</h3>
        <div class="muted small">검수 결과·기준정보가 든 DB를 복사해 둡니다.</div>
        <div class="form-row" style="margin-top:8px"><button onclick="doBackup()">지금 백업</button></div>
        <table style="margin-top:8px">
          ${bks.map((b) => `<tr><td class="small">${b.name}</td><td class="muted small">${b.size}</td>
            <td><button class="ghost tiny" onclick="delBackup('${b.name}')">삭제</button></td></tr>`).join("")
            || '<tr><td class="muted small">백업 없음</td></tr>'}
        </table>
      </div>
    </div>

    <h3 class="section" style="margin-top:22px">실행 기록</h3>
    <table>
      <tr><th>번호</th><th>폴더</th><th>영상</th><th>확인</th><th>이미지</th><th>상태</th><th>일시</th><th></th></tr>
      ${d.runs.map((r) => `<tr>
        <td>#${r.run_id}</td><td class="muted small">${r.folder}</td>
        <td>${r.videos}</td><td>${r.confirmed}</td>
        <td>${r.size}${r.has_frames?"":' <span class="muted small">(정리됨)</span>'}</td>
        <td>${statusPill(r.status)}</td>
        <td class="muted small">${(r.started_at||"").replace("T"," ")}</td>
        <td><button class="ghost tiny" onclick="delRun(${r.run_id},${r.confirmed})">삭제</button></td>
      </tr>`).join("") || '<tr><td colspan="8" class="muted">기록 없음</td></tr>'}
    </table>`;
}
window.doCleanup = async () => {
  const days = $("#cl-days").value;
  if (!await ui.confirm(`${days}일 지난 실행의 프레임 이미지를 삭제합니다.\n검수 결과(DB)는 유지됩니다. 계속할까요?`)) return;
  const r = await api("/api/maint/cleanup", { method: "POST",
    body: JSON.stringify({ days: +days, only_frames: true }) });
  ui.notice(`${r.runs}건 정리, ${r.freed} 확보`);
  viewAdmin();
};
window.doBackup = async () => {
  const r = await api("/api/maint/backup", { method: "POST" });
  ui.notice(`백업 완료\n${r.path}\n${r.size}`);
  viewAdmin();
};
window.delBackup = async (name) => {
  if (!await ui.confirm(`${name} 을 삭제할까요?`)) return;
  await api(`/api/maint/backups/${encodeURIComponent(name)}`, { method: "DELETE" });
  viewAdmin();
};
window.delRun = async (id, confirmed) => {
  let msg = `실행 #${id} 을 삭제합니다.\n영상 결과와 프레임 이미지가 모두 지워집니다.`;
  if (confirmed) msg += `\n\n확인 완료된 영상이 ${confirmed}건 있습니다. 정말 삭제할까요?`;
  if (!await ui.confirm(msg)) return;
  if (confirmed && await ui.prompt('삭제하려면 "삭제" 를 입력하세요') !== "삭제") return;
  const r = await api(`/api/runs/${id}`, { method: "DELETE" });
  ui.notice(`삭제 완료 · ${r.freed} 확보`);
  viewAdmin();
};

/* ---------- 보류 (0811 신설) ----------
   보류 처리한 영상은 검수(진행)로는 완료로 치고,
   여기서 모아 보며 최종 확인(→ 확인) 또는 다시 검수(→ 미검수)로 처리한다. */
/* 보류함 — S5c(09 · 10 화면) 전까지: 모든 실행의 열린 보류(GET /api/holds, 사이드바 배지와 같은 수) */
/* 09 보류함 · 10 영상 상세 = hold.js(S5c) */

/* ---------- 사용자 정보 (0811 신설) ---------- */
/* 사용자 탭 > 이름 변경 요청 승인/거절 (0811, 관리자) */
window.decideNameReq = async (id, action) => {
  try {
    await api(`/api/name-requests/${id}/decide`, { method: "POST",
      body: JSON.stringify({ action }) });
    viewAdmin();
  } catch (e) { ui.error(e.message); }
};

/* ---------- 기록 ---------- */
async function viewAudit() {
  const list = await api("/api/audit?limit=200");
  /* 검수 기록 (홈에서 이동해 옴): 최근 실행에서 확인·보류된 영상, 최근 확정 순 */
  let recent = [];
  try {
    const runs = await api("/api/runs?limit=1");
    if (runs.length) {
      const vids = await api(`/api/runs/${runs[0].id}/videos`);
      recent = vids.filter((v) => v.reviewed_at)
        .sort((a, b) => String(b.reviewed_at).localeCompare(String(a.reviewed_at)))
        .slice(0, 30);
    }
  } catch (e) {}
  $("#view").innerHTML = `
    <h2 class="section">검수 기록 <span class="muted small">최근 실행 · 최근 확정 순</span></h2>
    <table style="margin-bottom:24px">
      <tr><th>영상</th><th>종</th><th>수</th><th>상태</th><th>검수자</th><th>시각</th></tr>
      ${recent.map((v) => `<tr>
        <td class="nowrap">${v.filename}</td>
        <td>${v.species_final || v.dominant_ko || "-"}</td>
        <td>${v.count_final ?? "-"}</td>
        <td><span class="pill ${v.status === "confirmed" ? "ok" : "warn2"}">
          ${v.status === "confirmed" ? "확인" : "보류"}</span></td>
        <td class="muted">${v.reviewer || "-"}</td>
        <td class="muted">${String(v.reviewed_at || "").replace("T", " ")}</td>
      </tr>`).join("") || '<tr><td colspan="6" class="muted">아직 검수(확인·보류)한 영상이 없습니다.</td></tr>'}
    </table>
    <h2 class="section">작업 기록 <span class="muted small">감사 로그</span></h2>
    <table>
      <tr><th>시각</th><th>사용자</th><th>동작</th><th>대상</th><th>내용</th></tr>
      ${list.map((a) => `<tr>
        <td class="muted">${(a.created_at || "").replace("T", " ")}</td>
        <td>${a.display_name || "-"}</td><td>${a.action}</td>
        <td class="muted">${a.target_type || ""} ${a.target_id || ""}</td>
        <td class="muted">${a.detail || ""}</td>
      </tr>`).join("") || '<tr><td colspan="5" class="muted">기록 없음</td></tr>'}
    </table>`;
}

/* ---------- 시작 ---------- */
(async () => {
  try {
    const env = await api("/api/env");
    window.ENV = env;
    /* 0928(사용자 15:39): 프로그램 · 서버 화면이 같게 — 아래 줄은 설정 이름(env_name, 프로그램은 「agent」) 대신 늘 「CamTrap Review」 */
    $("#env-label").textContent = "CamTrap Review" + (env.mock ? " · 파이프라인 모의모드" : "");
    $("#statusbar").textContent = "CamTrap Review" + (env.mock ? "  |  파이프라인 모의모드(GPU 미사용)" : "");
    // C1: 서버(여러 사람이 함께 씀)에서는 [프로그램 종료]가 없다 — 브라우저 탭을 닫으면 된다
    if (env.mode === "server") { const q = $("#sb-quit"); if (q) q.remove(); }
    if (env.mode === "agent") watchClose();
  } catch (e) {}
  try { ME = await api("/api/me"); enterApp(); } catch (e) { showLogin(); }
})();
