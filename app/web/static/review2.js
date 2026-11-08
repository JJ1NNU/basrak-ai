/* ============================================================================
   검수 화면 v2 — 팀 목업(CNNimals v2.0.0)을 실제 데이터에 이식한 것.

   목업은 합성 데이터 위에서 돌았고 DataSource 라는 교체 지점을 두었다.
   여기서는 그 자리에 실제 API 를 꽂았다.

     목업                        여기
     listVideos()          →     GET /api/runs/{id}/videos
     loadTracks(video)     →     GET /api/videos/{id}/tracks   (서버가 IoU 로 트랙 생성)
     frameCount(video)     →     트랙 응답의 n_frames
     scene() SVG 합성      →     실제 프레임 JPG (<image>) + 박스 오버레이

   목업과 달라진 점 (실데이터에 없는 것을 지어내지 않기 위해)
     - 좌표 마스킹 / 사람 자동 블러 : 요청에 따라 삭제. 모델에 human 클래스도 없다.
     - 상위 3순위 예측 : 파이프라인이 2·3순위 점수를 남기지 않는다.
                        대신 '트랙 안에서 프레임마다 무엇으로 분류됐는지' 분포를 보여준다.
     - 주야(NIGHT)   : DB 에 컬럼이 없어 프레임 픽셀의 채도로 판정한다.
     - 지점(site)    : DB 에 없어 원본 폴더명을 대신 쓴다.
   ========================================================================== */

const R2 = {
  runId: null, runs: [], videos: [], cur: -1,
  tracks: [], frames: [], frameCounts: [], nf: 0, sub: "",
  frame: 0, playing: false, timer: null, loop: false,
  selId: null, edits: {}, flags: [], rowFlagCache: {},
  view: { z: 1, x: 0, y: 0 }, mode: null, drag: null,
  night: { on: false, b: 1, c: 1, auto: null },
  scanned: false, filter: "all", sortKey: "prio", sortDir: -1, sevFilter: "",
  species: [], summary: null, undo: [], keyBound: false,
  /* 0812: 좌측 레일 단순화 — 미처리만/저신뢰만 토글, 폴더 트리 접힘 상태 */
  fPending: false, fLow: false, treeOpen: {},
};

/* 0811: 버튼에 표시할 단축키 힌트 (설정 > 단축키의 사용자 지정 값을 따른다) */
function keyHint(id, def) {
  try {
    const k = keyOf(id);
    return k === "Space" ? "Space" : (k && k.length === 1 ? k.toUpperCase() : k);
  } catch (e) { return def; }
}

/* 0826: 저신뢰 기준 — 홈 히어로(AUTO_TH)와 같은 0.7 */
const LOW_TH = 0.7;

/* ---------------------------------------------------------------- 플래그 정의 */
const F2 = {
  PROTECTED : { label: "법정보호·희귀종", sev: 3, desc: "보전 대상 종. 신뢰도와 무관하게 전수 육안 검수." },
  LOW_CONF  : { label: "저신뢰",         sev: 3, desc: `분류 확률이 ${LOW_TH.toFixed(2)} 미만 — 종 확정이 어렵다.` },
  EMPTY_RISK: { label: "빈영상 오검 위험", sev: 3, desc: "AI는 빈영상 판정이나 원본이 동물 폴더 — 미검출 의심." },
  SP_FLICKER: { label: "종 깜빡임",      sev: 3, desc: "일부 프레임에서만 다른 종으로 분류 — 오분류 의심." },
  COUNT_JUMP: { label: "개체수 급변",     sev: 2, desc: "프레임 간 박스 수가 크게 요동친다 — 분리 실패 의심." },
  MARGIN    : { label: "종 혼동",        sev: 2, desc: "1·2위 종의 비중 차가 작아 혼동 가능." },
  BLINK     : { label: "순간 검출",      sev: 2, desc: "단 한 프레임에만 나타남 — 오탐 또는 놓침." },
  EDGE      : { label: "가장자리 잘림",   sev: 2, desc: "박스가 화면 경계에 걸쳐 개체 일부만 보임." },
  FRAGMENT  : { label: "트랙 끊김",      sev: 2, desc: "같은 개체가 끊겼다 다시 나타남 — 추적 실패." },
  LOW_BOX   : { label: "탐지 점수 낮음",  sev: 2, desc: "SAM3 박스 신뢰도가 낮다 — 물결·얼룩 오탐 주의." },
  ANOMALY   : { label: "이상종 표시",     sev: 2, desc: "파이프라인이 그 지역에서 드문 종으로 표시했다." },
  NIGHT     : { label: "야간 IR",        sev: 2, desc: "저조도 영상 — 신뢰도 저하 구간. 밝기 보정 권장." },
  TINY      : { label: "초소형 객체",     sev: 1, desc: "박스가 매우 작다 — 원거리 개체 또는 오탐." },
  HUGE      : { label: "과대 박스",       sev: 1, desc: "박스가 화면 대부분을 차지 — 배경 오탐 의심." },
  DENSE     : { label: "대규모 군집",     sev: 1, desc: "한 프레임 10개체 이상 — 개체수 검수 부담." },
  MULTI_SP  : { label: "다종 공존",       sev: 2, desc: "같은 프레임에 서로 다른 종이 같이 잡혔다 — 오분류 또는 실제 혼재." },
  FALSE_POS : { label: "오탐 의심",       sev: 3, desc: "원본이 '빈영상' 폴더인데 AI 가 동물을 잡았다 — 물결·나뭇가지 오인 가능." },
};
/* 원본이 들어있던 폴더 = 사람이 미리 나눠 둔 정답 카테고리 */
const EMPTY_FOLDER = /빈영상|배경|None|none/;

/* 실제로 쓸 사유만 켠다. 나머지 규칙은 코드에 그대로 두었으므로
   여기 코드만 추가하면 다시 살아난다. */
const FLAG_ON = new Set(["LOW_CONF", "MULTI_SP"]);
const onlyOn = (F) => F.filter((f) => FLAG_ON.has(f.code));
/* 보호종 — 설정 화면의 종 등급(species_master.grade)이 단일 출처다.
   0921: 여기 PROT · home.js KO_RARE · api.py RARE_KO 세 벌이 서로 달랐고
   어느 것도 설정값을 보지 않았다. 이제 /api/master/species 의 protected 로 채운다.
   등급이 「해당없음」이 아닌 활성 종이 전부 들어온다(관찰종 포함). */
const PROT = {};
window.setProtected = (m) => {
  Object.keys(PROT).forEach((k) => delete PROT[k]);
  Object.assign(PROT, m || {});
};
/* 등급 값을 화면 문구로. I·II 만 「멸종위기 N급」, 나머지는 값 그대로(관찰종·천연기념물) */
window.gradeLabel = (g) => (g === "I" || g === "II") ? `멸종위기 ${g}급` : (g || "");

/* ------------------------------------------------------------ 목록 단계 플래그
   목록 API 만으로 알 수 있는 것. 트랙을 다 불러오면 느려서 두 단계로 나눴다. */
function rowFlags(v) {
  if (R2.rowFlagCache[v.id]) return R2.rowFlagCache[v.id];
  const F = [];
  const push = (c, extra) => F.push(Object.assign({ code: c }, F2[c], extra || {}));
  const sp = v.species_final || v.dominant_ko;
  const gtEmpty = v.folder ? EMPTY_FOLDER.test(v.folder) : null;
  if (!v.dominant) {
    if (gtEmpty === false) push("EMPTY_RISK", { detail: "원본 폴더 " + v.folder });
  } else {
    if (gtEmpty === true) push("FALSE_POS", { detail: "원본 폴더 " + v.folder + " · AI " + sp });
    if (PROT[sp]) push("PROTECTED", { detail: gradeLabel(PROT[sp]) + " · " + sp });
    if ((v.confidence || 0) < LOW_TH) push("LOW_CONF");
    if ((v.max_count || 0) >= 10) push("DENSE");
    if ((v.n_anomalies || 0) > 0) push("ANOMALY");
    if ((v.multi_frames || 0) > 0)
      push("MULTI_SP", { frame: v.multi_first, detail: v.multi_frames + "개 프레임" });
  }
  const out = onlyOn(F).sort((a, b) => b.sev - a.sev);
  R2.rowFlagCache[v.id] = out;
  return out;
}
const prioOf = (v) => v.status === "confirmed" ? -1
  : rowFlags(v).reduce((s, f) => s + f.sev * f.sev, 0);

/* --------------------------------------------------- 열린 영상의 전체 플래그 */
function computeFlags() {
  const F = [], v = R2.videos[R2.cur] || {};
  const push = (c, extra) => F.push(Object.assign({ code: c }, F2[c], extra || {}));
  if (R2.night.auto) push("NIGHT", { frame: 0 });

  if (!R2.tracks.length) {
    if (v.folder && !EMPTY_FOLDER.test(v.folder))
      push("EMPTY_RISK", { frame: 0, detail: "원본 폴더 " + v.folder });
    return onlyOn(F).sort((a, b) => b.sev - a.sev);
  }
  if (v.folder && EMPTY_FOLDER.test(v.folder))
    push("FALSE_POS", { frame: 0, detail: "원본 폴더 " + v.folder });
  // 영상 어딘가에 두 종이 아니라, 같은 프레임에 두 종이 잡힌 것만 센다
  const multi = [];
  for (let f = 0; f < R2.nf; f++) {
    const sp = new Set(R2.tracks.map((t) => r2sampleAt(t, f)).filter(Boolean).map((x) => x.sp));
    if (sp.size >= 2) multi.push(f);
  }
  if (multi.length) push("MULTI_SP", { frame: multi[0],
    detail: multi.length + "개 프레임 · " + [...new Set(R2.tracks.map((t) => t.sp_ko))].join(" + ") });

  const cs = R2.frameCounts;
  let jump = 0, jf = 0;
  for (let i = 1; i < cs.length; i++) {
    const d = Math.abs(cs[i] - cs[i - 1]);
    if (d > jump) { jump = d; jf = i; }
  }
  if (jump >= 6) push("COUNT_JUMP", { frame: jf, detail: "최대 ±" + jump + "개체" });
  const cmax = Math.max.apply(null, cs.concat([0]));
  if (cmax >= 10) push("DENSE", { frame: cs.indexOf(cmax), detail: cmax + "개체" });

  R2.tracks.forEach((t) => {
    const s = t.samples, f0 = s[0].f;
    const name = (R2.edits[t.id] || {}).sp || t.sp_ko;
    if (PROT[name]) push("PROTECTED", { trackId: t.id, frame: f0, detail: gradeLabel(PROT[name]) + " · " + name });
    if (t.conf < 0.5) push("LOW_CONF", { trackId: t.id, frame: s[Math.floor(s.length / 2)].f });
    if (t.box_conf && t.box_conf < 0.5) push("LOW_BOX", { trackId: t.id, frame: f0,
      detail: "박스 " + t.box_conf.toFixed(2) });
    if (t.anomaly) push("ANOMALY", { trackId: t.id, frame: f0 });
    if (t.top.length >= 2 && (t.top[0][1] - t.top[1][1]) < 0.15)
      push("MARGIN", { trackId: t.id, frame: f0, detail: t.top.slice(0, 2).map((x) => x[0]).join(" / ") });
    // 종 깜빡임: 2프레임 이하로만 등장한 다른 종
    const cnt = {};
    s.forEach((x) => { if (x.sp) cnt[x.sp] = (cnt[x.sp] || 0) + 1; });
    if (Object.keys(cnt).length > 1) {
      const minor = s.find((x) => x.sp !== t.sp && cnt[x.sp] <= 2);
      if (minor) push("SP_FLICKER", { trackId: t.id, frame: minor.f,
        detail: Object.keys(cnt).map((k) => korOf(k)).join(" / ") });
    }
    if (s.length === 1) push("BLINK", { trackId: t.id, frame: f0 });
    if (t.gaps && t.gaps.length) push("FRAGMENT", { trackId: t.id, frame: t.gaps[0][0],
      detail: "프레임 " + (t.gaps[0][0] + 1) + "~" + (t.gaps[0][1] + 1) });
    const edge = s.some((x) => x.box[0] <= 0.012 || x.box[1] <= 0.012 ||
      x.box[0] + x.box[2] >= 0.988 || x.box[1] + x.box[3] >= 0.988);
    if (edge) push("EDGE", { trackId: t.id, frame: f0 });
    const areas = s.map((x) => x.box[2] * x.box[3]);
    if (Math.min.apply(null, areas) < 0.006) push("TINY", { trackId: t.id, frame: f0 });
    if (Math.max.apply(null, areas) > 0.5) push("HUGE", { trackId: t.id, frame: f0 });
  });

  const seen = {}, out = [];
  onlyOn(F).forEach((f) => {
    const k = f.code + "|" + (f.trackId || "v");
    if (!seen[k]) { seen[k] = 1; out.push(f); }
  });
  return out.sort((a, b) => b.sev - a.sev);
}
function korOf(code) {
  const t = R2.tracks.find((x) => x.samples.some((s) => s.sp === code));
  const s = t && t.samples.find((x) => x.sp === code);
  return s ? s.sp_ko : code;
}

/* ============================================================ 화면 뼈대 */
async function viewReview2() {
  $("#view").innerHTML = '<div class="placeholder">불러오는 중…</div>';
  const runs = await api("/api/runs");
  R2.runs = runs.items || runs;
  if (!R2.runs.length) {
    $("#view").innerHTML = '<div class="placeholder">실행 기록이 없습니다.</div>'; return;
  }
  /* 명시 선택이 없으면 영상이 가장 많은 실행(시연: 평두메 973건)을 기본으로 연다 */
  if (!R2.runId || !R2.runs.some((r) => r.id === R2.runId))
    R2.runId = R2.runs.slice().sort((a, b) => (b.total || 0) - (a.total || 0))[0].id;
  try {
    const sp = await api("/api/master/species");
    R2.species = sp.items.filter((x) => x.is_active && x.field !== "제외").map((x) => x.name_ko);
    R2.spField = Object.fromEntries(sp.items.map((x) => [x.name_ko, x.field]));   // 0826: 조류/포유류 구분용
    setProtected(sp.protected);            // 0921: 보호종 목록 단일 출처
  } catch (e) { R2.species = []; R2.spField = {}; }
  $("#view").innerHTML = shellHtml();
  const P2 = PREFS.get("review2");                       // S5e: 계정에 저장(브라우저 저장소 안 씀)
  if (P2.theater) {
    document.getElementById("rv2").classList.add("theater");
  }
  /* 0812: 우측 상단 스위치(야간·박스·라벨)는 저장된 값으로 복원 — 영상·세션이 바뀌어도 유지 */
  try {
    document.getElementById("r2box").checked = !!P2.boxsw;
    document.getElementById("r2label").checked = !!P2.labelsw;
    if (P2.night) {
      document.getElementById("r2night").checked = true;
      R2.night.on = true; R2.night.b = 1.6; R2.night.c = 1.2;
    }
  } catch (e) {}
  bindKeys();
  bindStage();
  await reloadList(true);
}

function shellHtml() {
  return `<div class="rv2" id="rv2">
    <div class="rv2-toolbar">
      <button class="tool" onclick="r2prev()">이전</button>
      <button class="tool" onclick="r2next()">다음</button>
      <button class="tool" onclick="r2nextFlagged()" title="검수 필요 순으로 이동 (F)">▲ 다음 검수대상</button>
      <div class="tool-sep"></div>
      <button class="tool" onclick="r2openBatch()">자동 처리</button>
      <!-- 0811: 확인·보류 버튼을 툴바로 이동 (색 유지) -->
      <button class="btn dark" id="r2confirm" onclick="r2confirm()">확인 (${keyHint("confirm", "Enter")})</button>
      <button class="btn hold" onclick="r2hold()">보류 (${keyHint("hold", "H")})</button>
      <div class="tool-right">
        <label class="switch" title="야간 IR 영상의 밝기·대비 자동 보정">
          <input type="checkbox" id="r2night" onchange="r2toggleNight(this.checked)"><span class="track"></span> 야간 보정</label>
        <label class="switch" title="검출 박스 표시 끄기 — 원본 프레임 확인">
          <input type="checkbox" id="r2box" checked onchange="r2saveSwitches();r2render()"><span class="track"></span> 박스</label>
        <label class="switch" title="박스 위의 종·확률 글자 끄기 (B) — 옆 박스를 가릴 때">
          <input type="checkbox" id="r2label" checked onchange="r2saveSwitches();r2render()"><span class="track"></span> 라벨</label>
      </div>
    </div>

    <!-- 0811: 레일을 접었을 때 왼쪽 가장자리에 나타나는 복원 바 -->
    <div class="rail-restore" onclick="r2toggleRail()" title="영상 목록 다시 열기">→</div>

    <div class="rv2-work">
      <!-- 좌측 레일: 영상 사이를 빠르게 오가는 곳 -->
      <aside class="panel rv2-rail">
        <!-- 0812: 필터 단순화 — 검색·종·미처리·저신뢰 4가지만 남긴다 -->
        <div class="rail-filters">
          <input class="q" id="r2q" type="search" placeholder="파일명 검색…" oninput="r2renderList()">
          <div class="rail-selects">
            <!-- 0826: 빈영상 / 조류 / 포유류 로 먼저 나누고, 그 안에서 종을 고른다 -->
            <select id="r2fGrp" onchange="r2fillGroupSpecies();r2renderList()" title="빈영상 · 조류 · 포유류 구분">
              <option value="">구분 전체</option><option value="empty">빈영상</option>
              <option value="bird">조류</option><option value="mammal">포유류</option>
            </select>
            <select id="r2fSp" onchange="r2renderList()"><option value="">종 전체</option></select>
          </div>
          <div class="rail-chips">
            <button class="chip" id="r2cPending" aria-pressed="false"
              onclick="r2toggleChip('pending')" title="확인·보류 처리 전 영상만 보기">미처리만</button>
            <button class="chip" id="r2cLow" aria-pressed="false"
              onclick="r2toggleChip('low')" title="분류 확률 0.70 미만인 동물 영상만 보기 (빈영상 제외)">신뢰도 낮음</button>
            <button class="chip" id="r2cSev" aria-pressed="true" style="display:none"
              onclick="R2.sevFilter='';r2renderList()" title="홈에서 걸어 둔 우선순위 필터 — 클릭해 해제"></button>
          </div>
        </div>
        <div class="rail-list" id="r2rows"></div>
      </aside>

      <section class="panel">
        <div class="phead">
          <h2 id="r2title" class="m">—</h2>
          <span class="sub" id="r2sub"></span>
          <div class="right"><span class="sub m" id="r2pos">—</span></div>
        </div>
        <div class="stage" id="r2stage">
          <svg id="r2svg" role="img" xmlns:xlink="http://www.w3.org/1999/xlink" aria-label="검출 결과가 표시된 프레임"></svg>
          <div class="stagehud" id="r2hud"></div>
        </div>
        <div class="transport">
          <div class="tline">
            <button class="tbtn" onclick="r2step(-1)" title="이전 프레임 (←)">이전</button>
            <button class="tbtn play" id="r2play" onclick="r2togglePlay()" title="재생·정지 (Space)">재생</button>
            <button class="tbtn" onclick="r2step(1)" title="다음 프레임 (→)">다음</button>
            <button class="tbtn" id="r2loop" onclick="r2toggleLoop()" title="선택 검출 구간만 반복 (L)">반복</button>
            <div class="strip" id="r2strip"><div class="strip-ticks" id="r2ticks"></div>
              <div class="playhead" id="r2head" style="left:0"></div></div>
            <span style="display:inline-flex;gap:4px">
              <button class="tbtn" onclick="r2zoom(1.25)" title="확대 (+)">＋</button>
              <button class="tbtn" onclick="r2zoom(0.8)" title="축소 (-)">－</button>
              <button class="tbtn" onclick="r2toggleRail()" title="영상 목록 접기/펴기">⤢</button>
            </span>
            <select id="r2speed" onchange="if(R2.playing)r2play()"
              style="border:1px solid var(--silver);border-radius:3px;padding:4px 6px">
              <option value="900">0.5×</option><option value="450" selected>1×</option><option value="220">2×</option>
            </select>
          </div>
          <div class="strip-legend">
            <span class="lg">막대 높이 = 그 프레임의 검출 수</span>
            <span class="lg"><i class="f2"></i> 검수 필요 프레임</span>
            <span class="lg" style="margin-left:10px"><i style="background:#3fbf6a"></i> 분류확률 .51+</span>
            <span class="lg"><i style="background:#e8b52a"></i> .31–.50</span>
            <span class="lg"><i style="background:#e05252"></i> .30 이하</span>
            <span style="color:var(--sub)">윗쪽 막대 = 개체수</span>
            <span style="margin-left:auto">검출 <b class="m" id="r2nsp">0</b>종 ·
              프레임 <b class="m" id="r2nf">0</b>장</span>
          </div>
        </div>
      </section>

      <aside class="panel">
        <div class="phead"><h2>검출 결과 검수</h2>
          <span class="sub" id="r2revsub"></span>
          <div class="right"><span class="badge" id="r2state">검수 중</span></div>
        </div>
        <div class="review-body">
          <div class="sect flagsect"><h3>⚑ 검수 필요 사유 <span class="cnt m" id="r2flagn">0</span></h3>
            <div class="flaglist" id="r2flags"></div></div>
          <div class="sect" id="r2protsect" hidden><div class="protbanner"><span>▲</span>
            <span><b id="r2protname"></b> — 신뢰도와 무관하게 <b>전수 육안 검수</b> 대상입니다 (자동 처리 제외).</span></div></div>

          <div class="sect" id="r2listsect"><h3>이 프레임의 검출 <span class="cnt m" id="r2detn">0건</span></h3>
            <div class="detlist" id="r2dets"></div>
            <p class="hint">같은 개체를 프레임끼리 이어 붙인 '트랙' 단위입니다.
              프레임을 넘기면 목록도 그 프레임의 것으로 바뀝니다.</p></div>

          <div class="sect" id="r2tcsect"><h3>선택 검출의 시간 일관성 <span class="m" style="color:var(--ink)" id="r2tcno"></span></h3>
            <div class="tcwrap">
              <div class="tcrow"><span class="lab">종</span><div class="tccells" id="r2tcsp"></div></div>
              <div class="tcrow"><span class="lab">분류확률</span><div class="spark" id="r2tcconf"></div></div>
              <div class="tcrow"><span class="lab">박스신뢰</span><div class="spark" id="r2tcbox"></div></div>
              <p class="tchint" id="r2tchint"></p></div></div>

          <div class="sect" id="r2emptysect" hidden><h3>검출 결과</h3>
            <div class="guardline" id="r2guard"><span class="chk" id="r2chk"></span>
              <span id="r2scantext">전 구간을 확인해야 <b>빈 영상 확인</b>이 활성화됩니다.
                <button class="qbtn" onclick="r2quickScan()">빠른 훑기 재생</button></span></div>
            <div class="emptybox">
              <b>AI 판정 : 빈영상</b>
              <p id="r2emptymsg"></p>
              <button class="btn" onclick="r2setMode('draw')" style="width:100%">＋ 동물 직접 추가 (화면에 영역 그리기)</button>
              <div class="facts">
                <div class="fm"><span>AI 판정</span><b class="m">빈 영상</b></div>
                <div class="fm"><span>원본 폴더</span><b class="m" id="r2emptyfolder">—</b></div>
              </div></div></div>

          <div class="sect" id="r2editsect"><h3>선택한 검출 수정 <span class="m" style="color:var(--ink)" id="r2editno"></span></h3>
            <div class="field"><label for="r2sp">종</label>
              <select id="r2sp" onchange="r2onEdit()"></select></div>
            <div class="field"><label for="r2cnt">개체 수</label>
              <input id="r2cnt" type="number" min="0" value="1" class="m" onchange="r2onEdit()"></div>
            <div class="qbtns">
              <button class="qbtn" onclick="r2countFromBoxes()"
                title="현재 프레임의 검출 수를 그대로 넣습니다">박스 수 = <span id="r2boxn">0</span></button>
            </div>
            <div class="field req" id="r2notefield" style="margin-top:6px"><label for="r2note">비고</label>
              <textarea id="r2note" placeholder="판단 근거 — 결과와 함께 저장됩니다." oninput="r2onEdit()"></textarea></div>
            <p class="hint" id="r2edithint"></p>
            <div class="modebar" id="r2modebar" hidden></div>
            <div class="editbtns">
              <button class="smallbtn" id="r2movebtn" onclick="r2setMode('move')">✥ 박스 이동/크기</button>
              <button class="smallbtn" id="r2drawbtn" onclick="r2setMode('draw')">⊹ 영역 그리기</button>
              <button class="smallbtn" onclick="r2stageBox()">벡터 후보 제출</button>
            </div>
            <h3 style="margin-top:10px">프레임별 분류 분포
              <span class="hint" style="text-transform:none;letter-spacing:0">클릭해 선택</span></h3>
            <div class="rank" id="r2rank"></div>
            <p class="hint">모델의 2·3순위 점수가 아니라, 이 트랙이 <b>프레임마다 무엇으로 분류됐는지</b>의 비율입니다.</p></div>

          <div class="sect"><h3>영상 요약</h3>
            <div class="fm"><span>검출 트랙</span><b class="m" id="r2sumtr">0</b></div>
            <div class="fm"><span>최고 분류확률</span><b class="m" id="r2sumconf">—</b></div>
            <div class="fm"><span>검수 필요 항목</span><b class="m" id="r2sumflag">0</b></div>
            <div class="fm"><span>원본 폴더(정답)</span><b class="m" id="r2sumfolder">—</b></div></div>
        </div>
<!-- 0811: 확인·보류 버튼은 상단 툴바로 이동 -->
      </aside>
    </div>

    <div class="rv2-dock">
      <div class="kpis">
        <div class="kpi"><div class="k">전체 영상</div><div class="v m" id="k_total">—</div></div>
        <div class="kpi accent"><div class="k">확인</div><div class="v m" id="k_ok">—</div></div>
        <div class="kpi"><div class="k">보류</div><div class="v m" id="k_hold">—</div></div>
        <div class="kpi"><div class="k">대기</div><div class="v m" id="k_wait">—</div></div>
        <div class="kpi"><div class="k">검수대상</div><div class="v m" id="k_flag">—</div></div>
        <div class="kpi prog"><div class="k">전체 진행률 <span id="k_pct" style="color:var(--ink);font-weight:700">—</span></div>
          <div class="progbar"><i class="pok" id="k_pok" style="width:0"></i><i class="phold" id="k_phold" style="width:0"></i></div>
          <div class="proglab"><span>확인+보류</span><span class="m" id="k_remain">—</span></div></div>
      </div>
      <div class="dockgrid">
        <div class="card">
          <div class="chead"><h3>AI 검출 요약</h3><div class="right"><span class="eyebrow" id="r2sumn"></span></div></div>
          <div class="cbody"><div class="filemeta" style="gap:4px" id="r2aisum"></div>
            <div class="distro" id="r2distro"></div>
            <p class="hint" style="padding:0 10px 9px">빗금은 법정보호·희귀종입니다. 신뢰도와 무관하게 전수 검수 대상입니다.</p></div>
        </div>
        <div class="card">
          <div class="chead"><h3>검수 기록</h3><div class="right"><span class="eyebrow"><span class="livedot"></span> 실시간 저장</span></div></div>
          <div class="cbody"><div class="filemeta" id="r2meta"></div>
            <div style="padding:6px 10px 0"><span class="eyebrow">최근 확정</span></div>
            <table style="margin-top:4px"><thead><tr><th>영상</th><th>종</th><th>수</th><th>상태</th></tr></thead>
              <tbody id="r2recent"></tbody></table></div>
        </div>
      </div>
    </div>

    <footer class="rv2-status">
      <span id="r2env">검수 화면 v2</span><span class="sep"></span>
      <span id="r2dbmsg">—</span>
      <div class="right">
        <span><kbd>←</kbd><kbd>→</kbd> 프레임</span><span><kbd>Space</kbd> 재생</span>
        <span><kbd>Enter</kbd> 확인</span><span><kbd>H</kbd> 보류</span>
        <span><kbd>F</kbd> 다음검수</span><span><kbd>Ctrl+Z</kbd> 취소</span>
      </div>
    </footer>
  </div>
  <div class="rv2-modalwrap" id="r2batchmodal"><div class="rv2-modal">
    <div class="mh"><h2>자동 처리 (방어적)</h2><button onclick="r2closeModal('r2batchmodal')">×</button></div>
    <div class="mb"><p class="hint" style="margin:0 0 10px"><b>저신뢰·법정보호종</b> 영상만 빼고, 기준 신뢰도를 넘는 대기 영상을 확인 처리합니다.
      빈영상은 확신 수치가 없어 기준 신뢰도와 무관하게 포함됩니다.
      한 프레임에 두 종이 같이 있어도(오리류+왜가리/백로류 등) 넘어갑니다 — 종 구성은 비고에 적힙니다.
      저신뢰·보호종 영상은 반드시 개별 검수로 남습니다.</p>
      <div style="display:grid;grid-template-columns:140px 1fr;gap:7px;align-items:center">
        <label for="r2bconf">최소 신뢰도</label>
        <input id="r2bconf" type="range" min="0.5" max="0.99" step="0.01" value="0.85" oninput="r2updateBatch()"></div>
      <div class="fm" style="margin-top:8px"><span>기준 신뢰도</span><b class="m" id="r2bconfv">0.85</b></div>
      <div class="fm"><span>자동 처리 대상</span><b class="m" id="r2bn">0건</b></div>
      <p class="hint" id="r2blist" style="margin-top:8px"></p>
      <p class="m" id="r2bprog" style="margin:6px 0 0;font-weight:700"></p></div>
    <div class="mf"><button class="btn" onclick="r2closeModal('r2batchmodal')">취소</button>
      <button class="btn dark" id="r2brun" onclick="r2runBatch()">자동 처리 실행</button></div></div></div>`;
}

/* ============================================================ 목록·요약 */
async function reloadList(openFirst) {
  const list = await api(`/api/runs/${R2.runId}/videos`);
  R2.videos = (Array.isArray(list) ? list : list.items).map((v) => {
    v.folder = v.folder || null; return v;
  });
  // 원본 폴더(정답 카테고리)는 목록 API 에 없어 트랙 API 에서 채운다.
  // 목록 필터용으로는 category 를 대신 쓴다.
  R2.videos.forEach((v) => { if (!v.folder) v.folder = v.category || null; });   // 예전 실행 대비
  // 실제 운영에서는 영상이 종별로 나뉘어 있지 않다. 원본 폴더(조류/중형동물…)는
  // 우리가 실험용으로 나눠 둔 것일 뿐이라, 고를 때는 분류기 클래스를 기준으로 삼는다.
  // 한 영상에 두 종이 있으면 두 곳 모두에 나온다.
  R2.videos.forEach((v) => {
    v.speciesList = Object.keys(v.counts || {});
    if (!v.speciesList.length && v.dominant) v.speciesList = [v.dominant_ko];
    // 0812: 폴더 트리용 상대 경로 — 예전 실행(rel_dir 없음)은 원본 폴더명으로 대신
    if (v.rel_dir == null) v.rel_dir = v.folder || "";
  });
  R2.rowFlagCache = {};
  R2.summary = await api(`/api/runs/${R2.runId}/summary`);
  // 종 선택지: 실제로 검출된 클래스를 많은 순으로
  const cnt = {};
  R2.videos.forEach((v) => v.speciesList.forEach((x) => cnt[x] = (cnt[x] || 0) + 1));
  R2._spCnt = cnt; r2fillGroupSpecies();                                  // 0826: 구분에 맞춰 종 목록 채움
  // 0812: 폴더 트리 초기 상태 — 접힘 기록을 실행이 바뀔 때 초기화
  R2.treeOpen = {};
  r2renderKpis(); r2renderList(); r2renderSummaryCard(); r2renderRecent();
  if (openFirst) {
    let i = -1;
    if (R2._openId != null) {                      // 0811: 보류 탭 등에서 지정한 영상 바로 열기
      i = R2.videos.findIndex((v) => v.id === R2._openId);
      R2._openId = null;
    }
    if (i < 0) {
      // 0812: 홈에서 걸어 둔 필터(우선순위 등)가 있으면 그 목록의 첫 미처리 영상을 연다
      const list = r2filteredRows();
      const p = list.find((r) => (r.v.status || "pending") === "pending") || list[0];
      if (p) i = p.i;
    }
    if (i < 0) i = R2.videos.findIndex((v) => (v.status || "pending") === "pending");
    await r2open(i < 0 ? 0 : i);
  }
}

function r2renderKpis() {
  const s = R2.summary, tot = s.total || 1;
  const flagN = R2.videos.filter((v) => (v.status || "pending") !== "confirmed" && rowFlags(v).length).length;
  const set = (id, val) => { const e = document.getElementById(id); if (e) e.textContent = val; };
  set("k_total", s.total.toLocaleString()); set("k_ok", s.confirmed.toLocaleString());
  set("k_hold", s.hold.toLocaleString()); set("k_wait", s.pending.toLocaleString());
  set("k_flag", flagN.toLocaleString()); set("k_pct", s.progress + "%");
  set("k_remain", s.pending.toLocaleString() + "건 남음");
  document.getElementById("k_pok").style.width = (s.confirmed / tot * 100) + "%";
  document.getElementById("k_phold").style.width = (s.hold / tot * 100) + "%";
}

/* 0826: 종 구분 — species_master 의 분류(조류/포유류)로 묶는다. 마스터에 없는 종은 '구분 전체'에서만 보인다 */
const r2groupOf = (name) => {
  const f = (R2.spField || {})[name];
  return f === "조류" ? "bird" : f === "포유류" ? "mammal" : "";
};
window.r2fillGroupSpecies = () => {
  const grpEl = document.getElementById("r2fGrp");
  const grp = (grpEl && grpEl.value) || "";
  const spSel = document.getElementById("r2fSp");
  if (!spSel) return;
  const keep = spSel.value, cnt = R2._spCnt || {};
  const names = Object.keys(cnt)
    .filter((k) => !grp || (grp !== "empty" && r2groupOf(k) === grp))
    .sort((a, b) => cnt[b] - cnt[a]);
  spSel.innerHTML = '<option value="">종 전체</option>' +
    names.map((k) => `<option value="${k}">${k}</option>`).join("");
  spSel.value = names.includes(keep) ? keep : "";
  spSel.disabled = grp === "empty";
};

/* 0812: 목록 필터를 한 곳에서 계산한다.
   화면 목록과 [이전/다음/Enter] 이동이 같은 목록을 쓰게 하기 위해서다. */
/* 0921(B4): 빈영상은 제외한다. 빈영상의 confidence 는 「배경일 확률」이고
   rowFlags() 도 빈영상에는 LOW_CONF 를 달지 않는다. 여기서만 confidence 를 직접 봐서
   빈영상이 이 목록에는 들어오면서 플래그 점은 안전(✓)으로 찍히는 어긋남이 있었다.
   기획안 최종본: 「AI 확신 70% 미만인 동물 영상. 빈영상은 확신 수치가 없어 제외된다」 */
const r2isLow = (r) => (r.v.dominant && r.v.confidence != null && r.v.confidence < LOW_TH)
  || r.fl.some((f) => f.code === "LOW_CONF");
/* 표시 순서: 폴더 경로 → 파일명 (좌측 트리에 보이는 순서 그대로) */
function r2cmpRow(a, b) {
  const d = String(a.v.rel_dir || "").localeCompare(String(b.v.rel_dir || ""), "ko");
  return d !== 0 ? d : String(a.v.filename).localeCompare(String(b.v.filename), "ko");
}
function r2filteredRows() {
  const qEl = document.getElementById("r2q");
  const q = ((qEl && qEl.value) || "").toLowerCase();
  const spEl = document.getElementById("r2fSp");
  const fsp = (spEl && spEl.value) || "";
  const grpEl = document.getElementById("r2fGrp");
  const grp = (grpEl && grpEl.value) || "";                          // 0826: 빈영상/조류/포유류
  let rows = R2.videos.map((v, i) => ({ v, i, fl: rowFlags(v), prio: prioOf(v) }));
  rows = rows.filter((r) => {
    const st = r.v.status || "pending";
    if (R2.filter === "flag" && (!r.fl.length || st === "confirmed")) return false;
    if (R2.filter !== "all" && R2.filter !== "flag" && st !== R2.filter) return false;
    if (R2.fPending && st !== "pending") return false;
    if (R2.fLow && !r2isLow(r)) return false;
    if (q && !r.v.filename.toLowerCase().includes(q)) return false;
    if (grp === "empty" && r.v.dominant) return false;
    if ((grp === "bird" || grp === "mammal") && !r.v.speciesList.some((s) => r2groupOf(s) === grp)) return false;
    if (fsp && !r.v.speciesList.includes(fsp)) return false;
    if (R2.sevFilter !== "") {
      // 홈의 [검수 우선순위] 와 같은 기준: 최대 플래그 심각도로 위험/주의/안전을 나눈다
      const mx = r.fl.length ? r.fl[0].sev : 0;
      if (R2.sevFilter === "3" && mx < 3) return false;
      if (R2.sevFilter === "2" && mx !== 2) return false;
      if (R2.sevFilter === "0" && mx !== 0) return false;
    }
    return true;
  });
  return rows.sort(r2cmpRow);
}
window.r2toggleChip = (k) => {
  if (k === "pending") R2.fPending = !R2.fPending;
  if (k === "low") R2.fLow = !R2.fLow;
  r2renderList();
};
/* 폴더가 접혀 있는지 — 명시적으로 누른 적이 없으면 '지금 보는 영상이 든 폴더만 연다' */
function r2dirOpen(dir) {
  if (R2.treeOpen[dir] != null) return R2.treeOpen[dir];
  const cur = R2.videos[R2.cur];
  return !cur || (cur.rel_dir || "") === dir;
}
window.r2toggleDir = (dir) => {
  R2.treeOpen[dir] = !r2dirOpen(dir);
  r2renderList();
};

function r2renderList() {
  // 칩 표시 상태 동기화
  const cp = document.getElementById("r2cPending");
  if (cp) cp.setAttribute("aria-pressed", R2.fPending ? "true" : "false");
  const cl = document.getElementById("r2cLow");
  if (cl) cl.setAttribute("aria-pressed", R2.fLow ? "true" : "false");
  const cs = document.getElementById("r2cSev");
  if (cs) {
    cs.style.display = R2.sevFilter === "" ? "none" : "";
    cs.textContent = ({ "3": "위험만", "2": "주의만", "0": "안전만" }[R2.sevFilter] || "") + " ×";
  }

  const rows = r2filteredRows();
  const LBL = { confirmed: "확인", hold: "보류", pending: "대기" };
  const itemHtml = (r) => {
    const v = r.v, st = v.status || "pending", on = r.i === R2.cur;
    const dots = r.fl.slice(0, 4).map((f) => `<span class="rf s${f.sev}" title="${f.label}"></span>`).join("");
    const det = v.dominant ? `${v.species_final || v.dominant_ko}${v.max_count > 1 ? " " + v.max_count : ""}` : "빈영상";
    return `<button class="rail-item in-tree ${on ? "on" : ""} st-${st}" onclick="r2open(${r.i})"
        title="${v.filename} · 원본폴더 ${v.folder || "—"}">
      <span class="ri-top"><span class="ri-name m">${v.filename.replace(/\.[^.]+$/, "")}</span>
        <span class="rowflags">${dots || '<span class="ri-ok">✓</span>'}</span></span>
      <span class="ri-bot"><span class="ri-sp">${det}</span>
        <span class="ri-conf m">${v.dominant && v.confidence != null ? v.confidence.toFixed(2) : "—"}</span>
        <span class="st ${on ? "now" : st}">${on ? "검수 중" : LBL[st]}</span></span>
    </button>`;
  };

  /* 0812: 파일을 폴더(등록 폴더 기준) 트리로 묶어 보여준다 */
  const groups = new Map();
  rows.forEach((r) => {
    const d = r.v.rel_dir || "";
    if (!groups.has(d)) groups.set(d, []);
    groups.get(d).push(r);
  });
  // 폴더 완료 표시는 필터와 무관하게 '그 폴더의 전체 영상' 기준으로 센다
  const allByDir = {};
  R2.videos.forEach((v) => {
    const d = v.rel_dir || "";
    const e = allByDir[d] || (allByDir[d] = { total: 0, done: 0 });
    e.total++;
    if ((v.status || "pending") !== "pending") e.done++;
  });
  const run = R2.runs.find((r) => r.id === R2.runId);
  const rootName = run
    ? (run.folder_name || "등록 폴더") : "등록 폴더";
  const dirs = [...groups.keys()].sort((a, b) => a.localeCompare(b, "ko"));

  document.getElementById("r2rows").innerHTML = dirs.map((d) => {
    const items = groups.get(d);
    const st = allByDir[d] || { total: items.length, done: 0 };
    const open = r2dirOpen(d);
    const complete = st.total > 0 && st.done >= st.total;
    const depth = d === "" ? 0 : d.split("/").length;
    const label = d === "" ? rootName : d.split("/").pop();
    const crumbs = d.includes("/") ? `<span class="tf-crumb">${d.split("/").slice(0, -1).join(" / ")} /</span>` : "";
    return `<div class="tree-folder ${complete ? "done" : ""}" style="--depth:${depth}"
        onclick="r2toggleDir('${d.replace(/'/g, "\\'")}')"
        title="${d === "" ? rootName : d} · ${st.done}/${st.total}건 완료">
      <span class="tf-arrow">${open ? "▾" : "▸"}</span>
      <span class="tf-ico">${open ? "📂" : "📁"}</span>
      ${crumbs}<span class="tf-name">${label}</span>
      <span class="tf-cnt m">${st.done}/${st.total}</span>
      ${complete ? '<span class="tf-check" title="이 폴더의 모든 영상 검수 완료">✓</span>' : ""}
    </div>` + (open ? `<div class="tree-items">${items.map(itemHtml).join("")}</div>` : "");
  }).join("") || '<div class="hint" style="padding:10px">조건에 맞는 영상이 없습니다.</div>';
  const cur = document.querySelector(".rail-item.on");
  if (cur) cur.scrollIntoView({ block: "nearest" });
}
window.r2setFilter = (f, btn) => {
  R2.filter = f;
  document.querySelectorAll(".rv2 .chip").forEach((c) => c.setAttribute("aria-pressed", "false"));
  btn.setAttribute("aria-pressed", "true"); r2renderList();
};
window.r2sort = (k) => {
  R2.sortKey = k;
  // 우선순위·신뢰도는 "위험한 것부터", 이름은 오름차순이 자연스럽다
  R2.sortDir = (k === "prio") ? -1 : (k === "confidence") ? 1 : 1;
  r2renderList();
};

function r2renderSummaryCard() {
  const s = R2.summary;
  const empty = s.species.filter((x) => isEmptySp(x.species)).reduce((a, x) => a + (x.count || 0), 0);
  const animal = s.total - empty;
  const flagN = R2.videos.filter((v) => rowFlags(v).length).length;
  document.getElementById("r2sumn").innerHTML = `전체 <span class="m">${s.total.toLocaleString()}</span>건`;
  document.getElementById("r2aisum").innerHTML = `
    <div class="fm"><span>빈 영상</span><b class="m">${empty.toLocaleString()}건 · ${(empty / s.total * 100).toFixed(1)}%</b></div>
    <div class="fm"><span>동물 검출</span><b class="m">${animal.toLocaleString()}건 · ${(animal / s.total * 100).toFixed(1)}%</b></div>
    <div class="fm"><span>검수 필요(자동 플래그)</span><b class="m" style="color:var(--warn)">${flagN.toLocaleString()}건</b></div>`;
  const sp = s.species.filter((x) => !isEmptySp(x.species));
  const mx = Math.max.apply(null, sp.map((x) => x.count).concat([1]));
  document.getElementById("r2distro").innerHTML = sp.map((x) => {
    const rare = !!PROT[x.species];
    return `<div class="drow ${rare ? "rare" : ""}"><span>${x.species}${rare ? " ※" : ""}</span>
      <span class="track2"><i style="width:${Math.max(Math.log10(x.count + 1) / Math.log10(mx + 1) * 100, 4)}%"></i></span>
      <span class="num m">${x.count}</span></div>`;
  }).join("");
}
function r2renderRecent() {
  const done = R2.videos.filter((v) => v.status === "confirmed" || v.status === "hold").slice(-6).reverse();
  document.getElementById("r2recent").innerHTML = done.map((v) =>
    `<tr onclick="r2open(${R2.videos.indexOf(v)})"><td class="m" style="font-size:10px">${v.filename.slice(0, 14)}</td>
      <td>${v.species_final || v.dominant_ko || "빈영상"}</td><td class="m">${v.count_final ?? "—"}</td>
      <td><span class="st ${v.status}">${v.status === "confirmed" ? "확인" : "보류"}</span></td></tr>`).join("")
    || '<tr><td colspan="4" style="color:var(--sub)">아직 확정한 영상이 없습니다.</td></tr>';
  const s = R2.summary;
  document.getElementById("r2meta").innerHTML = `
    <div class="fm"><span>실행</span><b class="m">#${R2.runId}</b></div>
    <div class="fm"><span>확인</span><b class="m">${s.confirmed.toLocaleString()}건</b></div>
    <div class="fm"><span>보류</span><b class="m">${s.hold.toLocaleString()}건</b></div>
    <div class="fm"><span>대기</span><b class="m">${s.pending.toLocaleString()}건</b></div>
    <div class="fm"><span>진행률</span><b class="m">${s.progress}%</b></div>`;
}

/* ============================================================ 영상 열기 */
window.r2open = async (i) => {
  if (i < 0 || i >= R2.videos.length) return;
  r2pause(); r2closeBoxEditor();
  R2.cur = i;
  const v = R2.videos[i];
  // 0812: 새 영상을 불러오는 동안 살짝 어둡게 — 첫 프레임이 뜨면 원래대로 (부드러운 전환)
  { const st = document.getElementById("r2stage"); if (st) st.classList.add("switching"); }
  const d = await api(`/api/videos/${v.id}/tracks`);
  R2.tracks = d.tracks; R2.frames = d.frames; R2.frameCounts = d.frame_counts;
  R2.nf = d.n_frames; R2.sub = d.sub;
  v.folder = (d.video.folder && d.video.folder[0]) || v.folder;
  R2.edits = {}; R2.frame = 0; R2.scanned = false;
  R2.view = { z: 1, x: 0, y: 0 }; R2.mode = null; R2.night.auto = null;
  /* 0812: 야간 보정은 사용자가 정한 값을 영상이 바뀌어도 유지한다.
     한 번도 손대지 않았다면(저장값 없음) 기존처럼 영상마다 자동 감지. */
  const nightPref = PREFS.get("review2").night ? "1" : null;
  if (nightPref === "1") { R2.night.on = true; if (R2.night.b === 1) { R2.night.b = 1.6; R2.night.c = 1.2; } }
  else if (nightPref === "0") { R2.night.on = false; }
  else { R2.night.on = false; R2.night.b = 1; R2.night.c = 1; }
  { const t = document.getElementById("r2night"); if (t) t.checked = R2.night.on; }
  /* 0812: 프레임 이미지를 미리 받아 둔다 — 재생 중 깜빡임 방지 */
  R2._preload = (R2.frames || []).map((f) => {
    const im = new Image(); im.src = "/frames/" + f.img; return im;
  });
  R2.selId = R2.tracks.length ? R2.tracks[0].id : null;
  document.getElementById("r2title").textContent = v.filename;
  /* 헤더 요약: 바로 위 폴더명 · 이 영상의 전체 추론 결과 · 신뢰도 */
  const parentDir = String(v.rel_dir || v.folder || "")
    .split(/[\\/]/).filter(Boolean).pop() || "—";
  const cn = v.counts || {};
  const cnNames = Object.keys(cn);
  const aiResult = cnNames.length
    ? cnNames.map((k) => `${k} ${cn[k]}마리`).join(" ")
    : v.dominant
      ? `${v.species_final || v.dominant_ko}${(v.max_count || 1) > 1 ? " " + v.max_count + "마리" : ""}`
      : "빈영상";
  document.getElementById("r2sub").textContent =
    `${parentDir} · AI 판정 ${aiResult}` +
    (v.dominant && v.confidence != null ? ` · 신뢰도 ${v.confidence.toFixed(2)}` : "");
  document.getElementById("r2state").textContent =
    { confirmed: "확인됨", hold: "보류", pending: "검수 중" }[v.status || "pending"];
  document.getElementById("r2nf").textContent = R2.nf;
  document.getElementById("r2nsp").textContent = new Set(R2.tracks.map((t) => t.sp)).size;
  if (!R2.frames.length || !R2.frames[0].clean)
    document.getElementById("r2dbmsg").textContent =
      "주의: 이 실행에는 박스 없는 원본 프레임(_C)이 없어 박스가 겹쳐 보일 수 있습니다";
  else document.getElementById("r2dbmsg").textContent = `실행 #${R2.runId} · 원본 프레임 사용`;
  r2fillSpecies();
  R2.flags = computeFlags();
  r2renderTicks(); r2render(); r2renderList();
  // 프레임이 하나도 없는 영상이면 전환 페이드를 바로 푼다
  if (!R2.frames.length) {
    const st = document.getElementById("r2stage");
    if (st) st.classList.remove("switching");
  }
};
/* 0812: 이전/다음(Enter 포함)은 좌측 목록에 지금 걸린 필터·순서를 그대로 따른다.
   종=고라니로 걸어 두면 다음도 고라니, 저신뢰만 켜 두면 다음도 저신뢰다. */
function r2posInList(list) {
  let pos = list.findIndex((r) => r.i === R2.cur);
  if (pos < 0 && R2.cur >= 0 && R2.videos[R2.cur]) {
    // 현재 영상이 필터에서 빠졌으면(방금 확인 처리 등) 표시 순서상 자리만 찾는다
    const curRow = { v: R2.videos[R2.cur], i: R2.cur };
    pos = -1;
    for (let k = 0; k < list.length; k++) {
      if (r2cmpRow(list[k], curRow) <= 0) pos = k; else break;
    }
  }
  return pos;
}
window.r2prev = () => {
  const list = r2filteredRows();
  const pos = r2posInList(list);
  if (pos > 0) r2open(list[pos - 1].i);
};
window.r2next = () => {
  const list = r2filteredRows();
  if (!list.length) { r2toast("목록 없음", "현재 필터에 맞는 영상이 없습니다"); return; }
  const pos = r2posInList(list);
  // 뒤쪽의 첫 미처리 → 없으면 그냥 다음 항목 → 그것도 없으면 앞쪽에 남은 미처리
  for (let k = pos + 1; k < list.length; k++)
    if ((list[k].v.status || "pending") === "pending") return r2open(list[k].i);
  if (pos + 1 < list.length) return r2open(list[pos + 1].i);
  const first = list.find((r) => (r.v.status || "pending") === "pending" && r.i !== R2.cur);
  if (first) return r2open(first.i);
  r2toast("목록 끝", "현재 필터에서 더 볼 영상이 없습니다");
};
window.r2nextFlagged = () => {
  const list = R2.videos.map((v, i) => ({ v, i, p: (v.status || "pending") === "pending" ? prioOf(v) : -1 }))
    .filter((x) => x.p > 0).sort((a, b) => b.p - a.p);
  if (!list.length) { r2toast("검수 대상 없음", "대기 중 플래그 영상이 없습니다"); return; }
  r2open(list[0].i); r2toast("최우선 검수대상", list[0].v.filename);
};

/* ============================================================ 뷰어 렌더 */
const r2frameAt = (f) => R2.frames.find((x) => x.idx === f) || R2.frames[0];
const r2inFrame = (t, f) => t.samples.some((s) => s.f === f);
const r2sampleAt = (t, f) => t.samples.find((s) => s.f === f);
const r2visible = (f) => R2.tracks.filter((t) => r2inFrame(t, f));

window.r2render = () => {
  const fr = r2frameAt(R2.frame);
  const svg = document.getElementById("r2svg");
  if (!fr || !svg) return;
  const W = fr.W || 1920, H = fr.H || 1080;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const showBox = document.getElementById("r2box").checked;
  const v = R2.videos[R2.cur] || {};
  /* 0812: 재생 깜빡임 수정 — 프레임마다 SVG 전체를 다시 만들지 않는다.
     <image> 요소는 한 번만 만들어 두고 href 만 바꾼다. 매번 새로 만들면
     디코드가 끝날 때까지 빈 화면이 비쳐 깜빡인다. 박스만 따로 다시 그린다. */
  let cam = document.getElementById("r2cam");
  if (!cam || svg._vid !== v.id) {
    svg._vid = v.id;
    // frames[].img 에는 서버가 이미 sub(run2/…)를 붙여 준다. 여기서 또 붙이면 404.
    svg.innerHTML = `<g id="r2cam"><image id="r2frameimg" x="0" y="0"
      preserveAspectRatio="none"/><g id="r2boxlayer"></g></g>`;
    cam = document.getElementById("r2cam");
    const im0 = document.getElementById("r2frameimg");
    const unfade = () => {
      const st = document.getElementById("r2stage");
      if (st) st.classList.remove("switching");
    };
    im0.addEventListener("load", () => { unfade(); r2detectNight(im0); });
    im0.addEventListener("error", unfade);   // 프레임이 없어도 어두운 채로 남지 않게
  }
  cam.setAttribute("transform", `translate(${R2.view.x},${R2.view.y}) scale(${R2.view.z})`);
  const im = document.getElementById("r2frameimg");
  im.setAttribute("width", W); im.setAttribute("height", H);
  const href = `/frames/${fr.img}`;
  if (im.getAttribute("href") !== href) {
    im.setAttribute("href", href);
    // xlink:href 는 SVG1.1 만 아는 옛 브라우저 대비 (신형은 href 를 쓴다)
    im.setAttributeNS("http://www.w3.org/1999/xlink", "xlink:href", href);
  }
  document.getElementById("r2boxlayer").innerHTML = showBox ? r2boxSvg(fr, W, H) : "";
  // 영역 그리기 미리보기가 끝났으면 지운다 (예전에는 전체 재생성이 지워 줬다)
  if (!R2.drag || R2.drag.type !== "draw") {
    const pv = document.getElementById("r2drawprev"); if (pv) pv.remove();
  }
  svg.style.filter = R2.night.on ? `brightness(${R2.night.b}) contrast(${R2.night.c})` : "";

  document.getElementById("r2pos").innerHTML =
    `프레임 <b>${String(R2.frame + 1).padStart(2, "0")}</b>/${R2.nf}`;
  document.getElementById("r2head").style.left = ((R2.frame + 0.5) / R2.nf * 100) + "%";
  r2markTick();
  if (!R2.tracks.length && R2.frame >= R2.nf - 1) r2markScanned();
  r2renderHud(); r2renderDets();
};

/* 분류 확률을 색으로 — 숫자를 읽지 않아도 어느 박스를 봐야 하는지 바로 보인다.
   0.51~1.00 초록 · 0.31~0.50 노랑 · 0.30 이하 빨강 */
function confColor(c) {
  const v = c == null ? 0 : c;
  return v >= 0.51 ? "#3fbf6a" : v >= 0.31 ? "#e8b52a" : "#e05252";
}

function r2boxSvg(fr, W, H) {
  // 선 두께는 화면에 찍히는 굵기가 일정하도록 원본 해상도에 비례시킨다
  const u = Math.max(1, W / 900);
  const lbEl = document.getElementById("r2label");
  const showLabel = !lbEl || lbEl.checked;
  return r2visible(R2.frame).map((t) => {
    const s = r2sampleAt(t, R2.frame); if (!s) return "";
    const e = R2.edits[t.id] || {};
    const b = e.box || s.box;
    const X = b[0] * W, Y = b[1] * H, BW = b[2] * W, BH = b[3] * H;
    const sel = t.id === R2.selId;
    const name = e.sp || s.sp_ko;
    const prot = PROT[name];
    const col = e.sp ? "#ff2d2d" : confColor(s.conf);      // 0811: 사람이 고친 것은 눈에 띄는 빨간색
    const lw = (sel ? 2.4 : 1.6) * u;
    const fs = 15 * u, pad = 5 * u;
    const label = `${name}${e.sp ? " 수정" : ""}`;   // 0811: 확률 숫자는 표시하지 않는다
    // 라벨은 박스 '안쪽 위'에 그린다. 바깥 위에 두면 바로 윗 박스를 가린다.
    // 박스가 라벨보다 낮으면 어쩔 수 없이 위로 뺀다.
    const inside = BH > fs * 2.2;
    const ly = inside ? Y : Y - fs - pad * 1.6;
    const handle = sel ? `<rect x="${X + BW - 5 * u}" y="${Y + BH - 5 * u}"
      width="${10 * u}" height="${10 * u}" fill="#fff" stroke="#000" stroke-width="${u * 0.8}"/>` : "";
    const hit = `<rect class="boxhit" x="${X}" y="${Y}" width="${BW}" height="${BH}"
      fill="transparent" onclick="r2boxClick(${t.id},event)"
      onpointerdown="r2boxDown(${t.id},event)">
      <title>${name} — 클릭: 종 수정 · 끌기: 박스 이동</title></rect>`;
    /* 0811: 검은 외곽선·라벨 배경 직사각형 제거 — 색 테두리와 글자만 남긴다 */
    return `<g opacity="${sel ? 1 : 0.85}">
      <rect x="${X}" y="${Y}" width="${BW}" height="${BH}" fill="none" stroke="${col}" stroke-width="${lw}"/>
      ${sel ? `<rect x="${X - 3 * u}" y="${Y - 3 * u}" width="${BW + 6 * u}" height="${BH + 6 * u}"
        fill="none" stroke="#fff" stroke-width="${u * 0.9}" stroke-dasharray="${4 * u} ${5 * u}" opacity=".85"/>` : ""}
      ${showLabel ? `<text x="${X + pad}" y="${ly + fs + pad * 0.25}" font-family="monospace" font-size="${fs}"
        fill="${prot ? "#B42318" : col}" font-weight="bold">${label}</text>` : ""}
      ${handle}${hit}</g>`;
  }).join("");
}

/* 프레임 픽셀의 채도로 야간(IR) 여부를 판정한다. DB 에 주야 컬럼이 없어서다. */
window.r2detectNight = (img) => {
  if (R2.night.auto !== null) return;
  try {
    const c = document.createElement("canvas");
    c.width = 48; c.height = 27;
    c.getContext("2d").drawImage(img, 0, 0, 48, 27);
    const d = c.getContext("2d").getImageData(0, 0, 48, 27).data;
    let sat = 0, n = 0;
    for (let i = 0; i < d.length; i += 4) {
      const mx = Math.max(d[i], d[i + 1], d[i + 2]), mn = Math.min(d[i], d[i + 1], d[i + 2]);
      if (mx > 12) { sat += (mx - mn) / mx; n++; }
    }
    R2.night.auto = n ? (sat / n) < 0.10 : false;
  } catch (e) { R2.night.auto = false; }   // 캔버스가 막히면 판정 포기
  // 0812: 사용자가 야간 보정을 직접 정해 둔 경우(저장값 있음) 자동 감지가 건드리지 않는다
  const pref = PREFS.get("review2").night ? "1" : null;
  if (R2.night.auto && !R2.night.on && pref == null) {
    R2.night = { on: true, b: 1.6, c: 1.2, auto: true };
    const t = document.getElementById("r2night"); if (t) t.checked = true;
    R2.flags = computeFlags(); r2renderHud(); r2render();
  } else if (R2.night.auto) {
    R2.flags = computeFlags(); r2renderHud();
  }
};
window.r2toggleNight = (on) => {
  R2.night.on = on; if (on && R2.night.b === 1) { R2.night.b = 1.6; R2.night.c = 1.2; }
  // 0812: 직접 켜고 끈 값은 저장 — 다른 영상으로 넘어가도, 다시 접속해도 유지
  PREFS.remember("review2", { night: !!on });
  r2render();
};

function r2renderHud() {
  document.getElementById("r2hud").innerHTML =
    R2.flags.slice(0, 5).map((f) => `<span class="fl s${f.sev}">⚑ ${f.label}</span>`).join("");
}
function r2renderTicks() {
  const cs = R2.frameCounts;
  const mx = Math.max.apply(null, cs.concat([1]));
  // 프레임이 적으면 숫자를 직접 찍고, 많으면 5칸마다 눈금만 둔다
  const showN = cs.length <= 24;
  document.getElementById("r2ticks").innerHTML = cs.map((c, i) => {
    const ff = R2.flags.filter((x) => x.frame === i);
    const hi = ff.some((x) => x.sev === 3), md = ff.some((x) => x.sev === 2);
    const h = c ? Math.max(12, Math.round(c / mx * 100)) : 0;
    return `<button class="tick ${c ? "has" : "none"} ${hi ? "f3" : md ? "f2" : ""}"
      title="프레임 ${i + 1} / ${cs.length} · 검출 ${c}개${ff.length ? " · ⚑ " + ff.map((x) => x.label).join(", ") : ""}">
      <span class="bar" style="height:${h}%"></span>
      <span class="lbl">${showN ? (c || "") : (i % 5 === 0 ? i + 1 : "")}</span>
      ${ff.length ? '<span class="fdot"></span>' : ""}</button>`;
  }).join("");
  [...document.querySelectorAll("#r2ticks .tick")].forEach((el, i) =>
    el.onclick = () => { r2pause(); r2closeBoxEditor(); R2.frame = i; r2render(); });
  r2markTick();
}
/* 현재 프레임 강조 — 매 프레임 전체를 다시 그리지 않기 위해 따로 둔다 */
function r2markTick() {
  [...document.querySelectorAll("#r2ticks .tick")].forEach((el, i) =>
    el.classList.toggle("cur", i === R2.frame));
}

/* ============================================================ 검수 패널 */
function r2renderFlags() {
  const box = document.getElementById("r2flags");
  document.getElementById("r2flagn").textContent = R2.flags.length;
  document.getElementById("r2sumflag").textContent = R2.flags.length;
  box.innerHTML = R2.flags.length ? R2.flags.map((f, i) => `
    <button class="flagrow s${f.sev}" onclick="r2gotoFlag(${i})">
      <span class="sevdot s${f.sev}"></span>
      <span><span class="fname">${f.label}</span>${f.detail ? ` <span class="m" style="color:var(--sub);font-size:10px">${f.detail}</span>` : ""}
        <br><span class="fdesc">${f.desc}</span></span>
      <span class="fgo">${f.trackId ? "#" + f.trackId + " " : ""}근거</span></button>`).join("")
    : '<div class="noflags">✓ 자동 점검 통과 — 특이사항 없음</div>';
}
window.r2gotoFlag = (i) => {
  const f = R2.flags[i]; r2pause();
  if (f.trackId) R2.selId = f.trackId;
  if (f.frame != null) R2.frame = Math.max(0, Math.min(R2.nf - 1, f.frame));
  r2render(); r2toast(f.label, f.desc);
};

function r2renderDets() {
  const has = R2.tracks.length > 0, v = R2.videos[R2.cur] || {};
  ["r2listsect", "r2editsect", "r2tcsect"].forEach((id) => document.getElementById(id).hidden = !has);
  document.getElementById("r2emptysect").hidden = has;
  r2renderFlags();
  const vis = r2visible(R2.frame);
  document.getElementById("r2revsub").textContent = has
    ? `트랙 ${R2.tracks.length}건 · 현재 프레임 ${vis.length}건` : "검출 없음";
  document.getElementById("r2sumfolder").textContent = v.folder || "—";
  document.getElementById("r2boxn").textContent = R2.frameCounts[R2.frame] || 0;

  if (!has) {
    document.getElementById("r2emptymsg").textContent =
      `${R2.nf}개 프레임 전체에서 동물이 확인되지 않았습니다.`;
    document.getElementById("r2emptyfolder").textContent = v.folder || "—";
    document.getElementById("r2protsect").hidden = true;
    document.getElementById("r2sumtr").textContent = 0;
    document.getElementById("r2sumconf").textContent = "—";
    r2syncConfirm(); return;
  }
  // 지금 보고 있는 프레임에 실제로 있는 것만 나열한다.
  // 영상 전체 트랙을 늘어놓으면 화면의 박스와 목록이 안 맞아 눈이 왔다 갔다 한다.
  const here = vis.slice().sort((a, b) => b.conf - a.conf);
  if (!here.some((t) => t.id === R2.selId) && here.length) R2.selId = here[0].id;
  if (!R2.tracks.some((t) => t.id === R2.selId)) R2.selId = R2.tracks[0].id;
  document.getElementById("r2detn").textContent =
    `${here.length}건 · 영상 전체 ${R2.tracks.length}`;
  // 오리 떼는 한 프레임에도 수십 개가 나온다. 확률 높은 순으로 잘라 보여준다.
  const LIMIT = 60;
  const shown = here.slice(0, LIMIT);
  document.getElementById("r2dets").innerHTML = shown.map((t) => {
    const on = true, e = R2.edits[t.id] || {};
    const name = e.sp || t.sp_ko;
    const tf = R2.flags.filter((x) => x.trackId === t.id);
    const badge = tf.length ? `<span class="minibadge ${tf.some((x) => x.sev === 3) ? "s3" : ""}">⚑${tf.length}</span>` : "";
    const prot = PROT[name] ? '<span class="minibadge s3">보호</span>' : "";
    return `<button class="det-item ${on ? "" : "off"}" aria-selected="${t.id === R2.selId}" onclick="r2selDet(${t.id})">
      <span class="det-no m">${t.id}</span>
      <span><span class="det-name">${name}${prot}${badge}${e.sp ? ' <span class="m" style="font-weight:400;color:var(--sub)">(수정)</span>' : ""}</span><br>
        <span class="det-meta m">${on ? '<span class="now-dot"></span>현재 프레임' : "구간 밖"} ·
          프레임 ${String(t.from + 1).padStart(2, "0")}–${String(t.to + 1).padStart(2, "0")} · ${t.n_samples}장</span></span>
      <span class="conf"><b class="m">${t.conf.toFixed(2)}</b><span class="bar"><i style="width:${t.conf * 100}%"></i></span></span>
    </button>`;
  }).join("") + (here.length > LIMIT
    ? `<div class="hint">이 프레임의 검출 ${here.length}개 중 확률 높은 ${LIMIT}개만 표시했습니다.
       개체수는 아래 '박스 수' 버튼으로 넣으세요.</div>` : "")
    || '<div class="hint">이 프레임에는 검출이 없습니다. 프레임을 넘겨 보세요.</div>';
  document.getElementById("r2sumtr").textContent = R2.tracks.length;
  document.getElementById("r2sumconf").textContent =
    Math.max.apply(null, R2.tracks.map((t) => t.conf)).toFixed(2);
  const selT = R2.tracks.find((t) => t.id === R2.selId);
  const selName = selT ? ((R2.edits[R2.selId] || {}).sp || selT.sp_ko) : "";
  document.getElementById("r2protsect").hidden = !PROT[selName];
  if (PROT[selName]) document.getElementById("r2protname").textContent = `${selName} (${gradeLabel(PROT[selName])})`;
  r2syncEditor(); r2syncTC(); r2syncConfirm();
}
/* 박스를 누르면 그 자리에서 종을 고친다.
   오른쪽 패널까지 갈 것 없이 화면 위에서 끝내는 게 검수 속도에 유리하다. */
window.r2boxClick = (id, ev) => {
  if (R2.mode) return;                       // 이동·그리기 중이면 관여하지 않음
  if (R2._boxMoved) { R2._boxMoved = false; return; }   // 0811: 드래그 직후엔 편집창을 열지 않음
  if (ev) ev.stopPropagation();
  R2.selId = id;
  r2render();
  r2openBoxEditor(id, ev);
};

/* 0811: 박스 안을 누른 채 끌면 바로 박스가 따라 움직인다 (짧은 클릭은 편집창) */
window.r2boxDown = (id, ev) => {
  if (R2.mode) return;
  const t = R2.tracks.find((x) => x.id === id); if (!t) return;
  const s = r2sampleAt(t, R2.frame); if (!s) return;
  const b = ((R2.edits[id] || {}).box || s.box).slice();
  const svg = document.getElementById("r2svg");
  const fr = r2frameAt(R2.frame);
  const norm = (m) => {
    const p0 = svg.createSVGPoint(); p0.x = m.clientX; p0.y = m.clientY;
    const q = p0.matrixTransform(svg.getScreenCTM().inverse());
    return { x: ((q.x - R2.view.x) / R2.view.z) / (fr.W || 1),
             y: ((q.y - R2.view.y) / R2.view.z) / (fr.H || 1) };
  };
  const p = norm(ev);
  const ox = p.x - b[0], oy = p.y - b[1];
  const sx = ev.clientX, sy = ev.clientY;
  let moved = false;
  const cl = (v) => Math.max(0, Math.min(0.99, v));
  const move = (m) => {
    if (!moved && Math.abs(m.clientX - sx) + Math.abs(m.clientY - sy) < 4) return;
    moved = true; R2._boxMoved = true; R2.selId = id;
    document.body.style.cursor = "move";   // 0811: 박스 이동 중엔 이동 커서
    const q = norm(m);
    R2.edits[id] = Object.assign(R2.edits[id] || {},
      { box: [cl(q.x - ox), cl(q.y - oy), b[2], b[3]] });
    r2render();
  };
  const up = () => {
    removeEventListener("pointermove", move); removeEventListener("pointerup", up);
    document.body.style.cursor = "";       // 커서 원복
    // 드래그가 아니었으면(짧은 클릭) 편집창 클릭 동작을 막지 않는다
    if (!moved) R2._boxMoved = false;
  };
  addEventListener("pointermove", move); addEventListener("pointerup", up);
  ev.stopPropagation(); ev.preventDefault();
};
window.r2openBoxEditor = (id, ev) => {
  const t = R2.tracks.find((x) => x.id === id); if (!t) return;
  const e = R2.edits[id] || {};
  const cur = e.sp || t.sp_ko;
  const list = R2.species.length ? R2.species : [...new Set(R2.tracks.map((x) => x.sp_ko))];
  const all = [...new Set(list.concat([cur, EMPTY_SP]))];
  let box = document.getElementById("r2boxed");
  if (!box) {
    box = document.createElement("div"); box.id = "r2boxed"; box.className = "boxeditor";
    document.getElementById("r2stage").appendChild(box);
    // 0811: 선택란·버튼을 제외한 곳을 끌면 창을 영상 안에서 자유롭게 이동
    box.addEventListener("pointerdown", (ev) => {
      ev.stopPropagation();                       // 영상 이동(팬)과 겹치지 않게
      if (/^(SELECT|BUTTON|OPTION|INPUT)$/.test(ev.target.tagName)) return;
      ev.preventDefault();
      const st = document.getElementById("r2stage").getBoundingClientRect();
      const r = box.getBoundingClientRect();
      const dx = ev.clientX - r.left, dy = ev.clientY - r.top;
      const move = (m) => {
        box.style.left = Math.min(Math.max(m.clientX - st.left - dx, 0), st.width - r.width) + "px";
        box.style.top  = Math.min(Math.max(m.clientY - st.top - dy, 0), st.height - r.height) + "px";
      };
      const up = () => {
        removeEventListener("pointermove", move); removeEventListener("pointerup", up);
        R2._bePos = { left: box.style.left, top: box.style.top };   // 옮긴 자리 기억
      };
      addEventListener("pointermove", move); addEventListener("pointerup", up);
    });
  }
  box.innerHTML = `
    <div class="be-head"><button class="be-x" onclick="r2closeBoxEditor()">×</button></div>
    <div class="be-body">
      <select id="be-sp">${all.map((x) => `<option${x === cur ? " selected" : ""}>${x}</option>`).join("")}</select>
      <div class="be-btns">
        <button class="smallbtn" onclick="r2applyBoxSp(document.getElementById('be-sp').value)">적용</button>
        <button class="smallbtn" onclick="r2stageBox()">벡터 후보</button>
      </div>
    </div>`;
  box.style.display = "block";
  // 0811: 창 위치는 박스 위치와 무관 — 기본 위치(오른쪽 위)에 고정하고,
  // 사용자가 끌어 옮긴 경우에는 그 자리를 기억해 유지한다
  if (R2._bePos) {
    box.style.left = R2._bePos.left; box.style.top = R2._bePos.top;
  } else {
    const st = document.getElementById("r2stage").getBoundingClientRect();
    box.style.left = Math.max(8, st.width - 258) + "px";
    box.style.top = "8px";
  }
};
window.r2closeBoxEditor = () => {
  const b = document.getElementById("r2boxed"); if (b) b.remove();
};
window.r2applyBoxSp = (sp) => {
  const t = R2.tracks.find((x) => x.id === R2.selId); if (!t) return;
  const prev = R2.edits[t.id] || {};
  R2.edits[t.id] = Object.assign(prev, { sp,
    cnt: prev.cnt != null ? prev.cnt : (R2.frameCounts[R2.frame] || 1),
    note: prev.note || "" });
  R2.flags = computeFlags();
  r2closeBoxEditor(); r2renderTicks(); r2render();
  r2toast("종 변경", `#${t.id} → ${sp}`);
};

window.r2selDet = (id) => {
  R2.selId = id;
  const t = R2.tracks.find((x) => x.id === id);
  if (t && !r2inFrame(t, R2.frame)) { r2pause(); R2.frame = t.from; }
  R2.mode = null; r2syncModes(); r2render();
};

function r2fillSpecies(val) {
  const list = R2.species.length ? R2.species : [...new Set(R2.tracks.map((t) => t.sp_ko))];
  const all = [...new Set(list.concat([EMPTY_SP]))];
  document.getElementById("r2sp").innerHTML =
    all.map((s) => `<option${s === val ? " selected" : ""}>${s}</option>`).join("");
}
function r2syncEditor() {
  const t = R2.tracks.find((x) => x.id === R2.selId); if (!t) return;
  const e = R2.edits[t.id] || {}, on = r2inFrame(t, R2.frame);
  document.getElementById("r2editno").textContent = "#" + t.id;
  r2fillSpecies(e.sp || t.sp_ko);
  document.getElementById("r2cnt").value = e.cnt != null ? e.cnt : (R2.frameCounts[R2.frame] || 1);
  document.getElementById("r2note").value = e.note || "";
  const name = e.sp || t.sp_ko;
  /* 보호종이어도 비고는 권장 사항 — 확인(Enter)을 막지 않는다 */
  document.getElementById("r2notefield").classList.remove("req");
  document.getElementById("r2note").classList.remove("invalid");
  document.getElementById("r2edithint").textContent = !on
    ? "이 검출은 다른 프레임 구간에 나타납니다. 목록에서 눌러 이동하세요."
    : PROT[name] ? "보호종입니다. 육안 확인 후 Enter로 확정하세요 (판정 근거 비고 권장)."
    : t.conf < 0.5 ? "분류 확률이 0.50 미만입니다. 구간을 넘겨보고 판단하세요."
    : t.conf < 0.8 ? "분류 확률이 낮은 편입니다. 자세를 확인하세요."
    : "모델 예측과 육안이 일치하면 그대로 확인하세요.";
  document.getElementById("r2rank").innerHTML = t.top.map((r, i) =>
    `<div class="rank-row ${i === 0 ? "top" : "dim"} pick" onclick="r2pickSp('${r[0]}')">
      <span>${r[0]}</span><span class="bar"><i style="width:${r[1] * 100}%"></i></span>
      <span class="m" style="text-align:right">${(r[1] * 100).toFixed(0)}%</span></div>`).join("");
}
window.r2pickSp = (sp) => { r2fillSpecies(sp); r2onEdit(); };
window.r2setCount = (n) => { document.getElementById("r2cnt").value = n; r2onEdit(); };
window.r2countFromBoxes = () => r2setCount(R2.frameCounts[R2.frame] || 1);
window.r2onEdit = () => {
  const t = R2.tracks.find((x) => x.id === R2.selId); if (!t) return;
  const prev = R2.edits[t.id] || {};
  R2.edits[t.id] = { sp: document.getElementById("r2sp").value,
    cnt: +document.getElementById("r2cnt").value,
    note: document.getElementById("r2note").value, box: prev.box };
  R2.flags = computeFlags();
  r2renderTicks(); r2render();
};

function r2syncTC() {
  const t = R2.tracks.find((x) => x.id === R2.selId); if (!t) return;
  document.getElementById("r2tcno").textContent = "#" + t.id;
  const cells = [], cf = [], bx = [];
  for (let f = 0; f < R2.nf; f++) {
    const s = r2sampleAt(t, f);
    if (!s) {
      cells.push('<div class="tccell" style="background:var(--mist)"></div>');
      cf.push('<div class="spb" style="height:2px;background:var(--line)"></div>');
      bx.push('<div class="spb" style="height:2px;background:var(--line)"></div>');
      continue;
    }
    cells.push(`<div class="tccell ${f === R2.frame ? "cur" : ""}" style="background:${r2spColor(s.sp)}"
      title="프레임 ${f + 1}: ${s.sp_ko} · 분류 ${(s.conf || 0).toFixed(2)} · 박스 ${(s.box_conf || 0).toFixed(2)}"
      onclick="r2pause();R2.frame=${f};r2render()">${(s.sp_ko || "?").slice(0, 2)}</div>`);
    cf.push(`<div class="spb" style="height:${Math.max((s.conf || 0) * 22, 2)}px;background:${(s.conf || 0) < 0.5 ? "var(--warn)" : "var(--body)"}"></div>`);
    bx.push(`<div class="spb" style="height:${Math.max((s.box_conf || 0) * 22, 2)}px;background:${(s.box_conf || 0) < 0.5 ? "var(--warn)" : "var(--body)"}"></div>`);
  }
  document.getElementById("r2tcsp").innerHTML = cells.join("");
  document.getElementById("r2tcconf").innerHTML = cf.join("");
  document.getElementById("r2tcbox").innerHTML = bx.join("");
  const sps = [...new Set(t.samples.map((s) => s.sp_ko))];
  const h = [];
  if (sps.length > 1) h.push(`종이 <b>${sps.join(" / ")}</b>로 흔들립니다 — 다수 프레임 기준으로 판단하세요.`);
  if (t.n_samples === 1) h.push("단 1프레임 검출 — 앞뒤 프레임을 넘겨 오탐 여부를 확인하세요.");
  if (t.gaps && t.gaps.length) h.push(`트랙이 프레임 ${t.gaps[0][0] + 1}–${t.gaps[0][1] + 1}에서 끊깁니다.`);
  if (t.conf < 0.5) h.push("분류 확률이 낮습니다.");
  document.getElementById("r2tchint").innerHTML = h.length ? h.join(" ") : "프레임 전반이 안정적입니다.";
}
const R2COL = {}; let r2ci = 0;
function r2spColor(sp) {
  if (!R2COL[sp]) {
    const p = ["#33383B", "#6B7276", "#B25E09", "#1B7A43", "#5B6467", "#8a5a2b"];
    R2COL[sp] = p[r2ci++ % p.length];
  }
  return R2COL[sp];
}

/* ============================================================ 확인·보류 */
function r2syncConfirm() {
  const btn = document.getElementById("r2confirm");
  let block = false, why = "";
  if (!R2.tracks.length) {
    if (!R2.scanned) { block = true; why = "전 구간 확인 필요"; }
    btn.innerHTML = (block ? "전 구간 확인 후 활성화" : "빈 영상으로 확인");
  } else {
    /* 보호종이 있어도 사람이 직접 확인(Enter)하는 것은 막지 않는다.
       자동 처리에서만 보호종을 제외한다 (r2batchTargets). */
    btn.innerHTML = "확인 (" + keyHint("confirm", "Enter") + ")";   // 0811: 단축키 표시
  }
  btn.disabled = block; btn.title = block ? why : "";
}
window.r2quickScan = () => {
  r2pause(); let i = 0;
  const iv = setInterval(() => {
    R2.frame = i; r2render(); i++;
    if (i >= R2.nf) { clearInterval(iv); r2markScanned(); }
  }, 80);
};
function r2markScanned() {
  if (R2.scanned) return;
  R2.scanned = true;
  const c = document.getElementById("r2chk"); if (c) c.classList.add("done");
  const s = document.getElementById("r2scantext");
  if (s) s.innerHTML = "전 구간 확인 완료 — <b>빈 영상 확인</b> 가능";
  r2syncConfirm();
}

window.r2confirm = async () => {
  const btn = document.getElementById("r2confirm");
  if (btn.disabled) { r2toast("확인 불가", btn.title); return; }
  const v = R2.videos[R2.cur];
  let species, count, note = "";
  if (!R2.tracks.length) { species = EMPTY_SP; count = 0; }
  else {
    // 대표 종 = 트랙 수가 가장 많은 종, 개체 수 = 최다 프레임의 박스 수
    const tally = {};
    R2.tracks.forEach((t) => {
      const n = (R2.edits[t.id] || {}).sp || t.sp_ko;
      tally[n] = (tally[n] || 0) + 1;
    });
    species = Object.keys(tally).sort((a, b) => tally[b] - tally[a])[0];
    count = Math.max.apply(null, R2.frameCounts.concat([1]));
    const ed = R2.edits[R2.selId] || {};
    if (ed.cnt != null) count = ed.cnt;
    note = Object.values(R2.edits).map((e) => (e.note || "").trim()).filter(Boolean).join(" / ");
  }
  let res;
  try {
    res = await api(`/api/videos/${v.id}/review`, { method: "PATCH",
      body: JSON.stringify({ status: "confirmed", species, count, note: note || null }) });
  } catch (e) { ui.error(e.message); return; }
  v.status = "confirmed"; v.species_final = species; v.count_final = count;
  // S5a · N-6: 바로 저장하고 알림 띠 + [되돌리기](응답의 undo_id — 서버 이력으로 되돌린다)
  r2toast(`${v.filename} 저장`, `${species} ${count}마리`, res && res.undo_id);
  // 0812: 저장되면 바로 다음 영상으로 — 통계 갱신을 기다리느라 머뭇거리지 않는다
  r2next();
  api(`/api/runs/${R2.runId}/summary`).then((s) => {
    R2.summary = s;
    r2renderKpis(); r2renderList(); r2renderRecent(); r2renderSummaryCard();
  }).catch(() => {});
};
/* S5a · N-5(R-31): 보류 사유 4종(화질 불량 · 일부만 촬영됨 · 개체수 판정 어려움 · 메모 없음) + 메모.
   사유를 고르기 전에는 [보류함으로 보내기]가 눌리지 않는다. 저장 = 사유 코드(hold_reason) + 메모(hold_memo) */
const HOLD_CODES = [["quality", "화질 불량"], ["partial", "일부만 촬영됨"], ["count", "개체수 판정 어려움"], ["other", "메모 없음"]];
window.r2hold = async () => {
  const v = R2.videos[R2.cur];
  if (!v) return;
  const c = await ui.choose({ tone: "warn", icon: "⏸", title: "보류 사유를 골라 주세요", ok: "보류함으로 보내기",
    options: HOLD_CODES.map(([value, label]) => ({ value, label })), memo: true });
  if (!c) return;
  const label = (HOLD_CODES.find((x) => x[0] === c.value) || [])[1] || "";
  let res;
  try {
    res = await api(`/api/videos/${v.id}/review`, { method: "PATCH",
      body: JSON.stringify({ status: "hold", hold_reason: c.value, hold_memo: c.memo || null,
                             note: label + (c.memo ? " · " + c.memo : "") }) });
  } catch (e) { ui.error(e.message); return; }
  v.status = "hold";
  r2toast(`${v.filename} 보류함으로 보냈습니다`, label + (c.memo ? " · " + c.memo : ""), res && res.undo_id);
  r2next();
  api(`/api/runs/${R2.runId}/summary`).then((s) => {
    R2.summary = s; r2renderKpis(); r2renderList(); r2renderRecent();
  }).catch(() => {});
  if (window.refreshShell) window.refreshShell();
};
/* S5a: Ctrl+Z · [실행 취소]는 서버 이력(change_log)으로 되돌린다 — 내 이번 로그인의 최근 동작부터(ui.undoLast) */
window.r2undoLast = () => ui.undoLast();

/* 자동 처리 — 플래그가 하나도 없는 고신뢰 대기 영상만 */
window.r2openBatch = () => { r2updateBatch(); r2openModal("r2batchmodal"); };
/* 자동 처리 대상.
   막는 것은 '저신뢰' 하나뿐이다. 오리와 왜가리가 같이 있다고 해서 못 넘길 이유는 없고,
   그런 영상까지 개별 검수로 남기면 정작 봐야 할 것이 묻힌다.
   대신 종 구성을 비고에 적어 두어 나중에 추적할 수 있게 한다. */
function r2batchTargets() {
  const th = +document.getElementById("r2bconf").value;
  // 보호종은 신뢰도가 높아도 자동 확인에서 제외 — 반드시 사람이 개별 검수한다
  const hasProt = (v) => !!PROT[v.species_final || v.dominant_ko]
    || (v.speciesList || []).some((sp) => PROT[sp]);
  // 0921(B1): 빈영상도 대상이다(빈영상이 전체의 약 절반이라 이걸 빼면 반이 남는다).
  //           빈영상의 AI 확신은 「배경일 확률」이라 종 확신과 견줄 수 없으므로
  //           최소 확신 문턱을 적용하지 않는다 — 기획안의 「빈영상 포함」 기본값과 같다.
  return R2.videos.filter((v) => (v.status || "pending") === "pending" &&
    (!v.dominant || (v.confidence || 0) >= th) && !hasProt(v) &&
    !rowFlags(v).some((f) => f.code === "LOW_CONF"));
}
window.r2updateBatch = () => {
  const th = +document.getElementById("r2bconf").value, t = r2batchTargets();
  document.getElementById("r2bconfv").textContent = th.toFixed(2);
  const nEmpty = t.filter((v) => !v.dominant).length;
  document.getElementById("r2bn").textContent =
    `${t.length}건 (동물 ${t.length - nEmpty} · 빈영상 ${nEmpty})`;
  document.getElementById("r2blist").textContent = t.length
    ? "대상: " + t.slice(0, 12).map((v) => v.filename).join(", ") + (t.length > 12 ? " 외 " + (t.length - 12) + "건" : "")
    : "조건을 만족하는 영상이 없습니다.";
};
window.r2runBatch = async () => {
  const t = r2batchTargets();
  if (!t.length) { r2toast("대상 없음", ""); return; }
  const nEmpty = t.filter((v) => !v.dominant).length;
  if (!await ui.confirm({ icon: "✓", title: `${t.length}편을 자동 확정할까요?`, ok: `${t.length}편 확정`,
    html: `<div class="dlg-kv"><span>동물</span><b>${t.length - nEmpty}</b><span>빈영상</span><b>${nEmpty}</b></div>` +
      "<p>확정 후 결과를 다시 볼 수 있고, <b>Ctrl+Z</b> 또는 알림 띠의 [되돌리기]로 이번 묶음 전체를 되돌릴 수 있습니다.</p>" })) return;

  const btn = document.getElementById("r2brun");
  const prog = document.getElementById("r2bprog");
  btn.disabled = true; btn.textContent = "처리 중…";
  let done = 0, fail = 0;
  const t0 = Date.now();
  // S2: 이번 자동 처리 묶음 — 서버가 조사기록에 「자동 처리로 확정」과 묶음 번호를 남긴다(N-2 묶음 되돌리기)
  const batchId = "b" + new Date(t0).toISOString().replace(/\D/g, "").slice(0, 14) + "-" + (ME && ME.id || 0);

  // 한 건씩 보내면 수백 건에서 몇 분씩 걸려 창이 멈춘 것처럼 보인다. 8건씩 동시에 보낸다.
  const CHUNK = 8;
  for (let i = 0; i < t.length; i += CHUNK) {
    await Promise.all(t.slice(i, i + CHUNK).map(async (v) => {
      const counts = v.counts || {};
      const names = Object.keys(counts);
      // 0921(B1): 빈영상은 개별 검수(r2confirm)와 같은 규칙으로 「빈영상 0마리」를 저장한다(S2: 배경→빈영상)
      const sp = v.dominant ? (v.species_final || v.dominant_ko) : EMPTY_SP;
      const cnt = !v.dominant ? 0
        : (counts[sp] != null ? counts[sp] : (v.max_count || 1));
      // 두 종 이상이면 구성을 비고에 남긴다 (예: "오리류 22, 왜가리/백로류 1")
      const note = names.length > 1 ? names.map((k) => `${k} ${counts[k]}`).join(", ") : null;
      try {
        await api(`/api/videos/${v.id}/review`, { method: "PATCH",
          body: JSON.stringify({ status: "confirmed", species: sp, count: cnt, note,
                                 source: "batch", batch_id: batchId }) });
        v.status = "confirmed"; v.species_final = sp; v.count_final = cnt;
      } catch (e) { fail++; }
      done++;
      if (prog) prog.textContent = `처리 중  ${done} / ${t.length}` + (fail ? `  ·  실패 ${fail}` : "");
    }));
  }

  const sec = ((Date.now() - t0) / 1000).toFixed(1);
  btn.disabled = false; btn.textContent = "자동 처리 실행";
  if (prog) prog.textContent = "";
  r2closeModal("r2batchmodal");
  R2.summary = await api(`/api/runs/${R2.runId}/summary`);
  R2.rowFlagCache = {};
  r2renderKpis(); r2renderList(); r2renderRecent(); r2renderSummaryCard();
  const ok = done - fail;
  // 0921(B2): 실행 뒤에는 알림 띠 하나로만 알린다. 창을 띄우지 않는다 —
  //           표본 10%를 뽑아 주는 기능이 없어 문구가 지킬 수 없는 약속이었다.
  r2toast(`${ok}편을 자동 확정했습니다`,
    `남은 미검수 ${(R2.summary.pending || 0).toLocaleString()}편 · ${sec}초`
    + (fail ? ` · 실패 ${fail}건` : ""), ok ? { batch: batchId, label: "자동 처리 묶음" } : null);
};

/* 벡터 후보 제출 — revised0807 의 기능을 그대로 재사용 */
window.r2stageBox = async () => {
  const t = R2.tracks.find((x) => x.id === R2.selId);
  const s = t && r2sampleAt(t, R2.frame);
  if (!s) { r2toast("제출 불가", "현재 프레임에 이 검출이 없습니다"); return; }
  const v = R2.videos[R2.cur], fr = r2frameAt(R2.frame);
  const b = (R2.edits[t.id] || {}).box || s.box;
  const sp = await ui.prompt("벡터 DB 후보로 제출할 종 (영문 코드)", s.sp || "");
  if (!sp) return;
  try {
    await api(`/api/videos/${v.id}/stage-manual`, { method: "POST",
      body: JSON.stringify({ frame_idx: R2.frame, x: b[0] * fr.W, y: b[1] * fr.H,
        w: b[2] * fr.W, h: b[3] * fr.H, species: sp, note: "검수 화면 v2" }) });
    r2toast("벡터 후보 제출됨", "[벡터 승인] 메뉴에서 확인");
  } catch (e) { ui.error(e.message); }
};

/* ============================================================ 상호작용 */
window.r2zoom = (k) => {
  R2.view.z = Math.min(6, Math.max(1, R2.view.z * k));
  if (R2.view.z === 1) { R2.view.x = 0; R2.view.y = 0; }
  r2render();
};
window.r2resetView = () => { R2.view = { z: 1, x: 0, y: 0 }; r2render(); };
/* 0811: 영상 목록(레일) 접기/펴기 — 하단 ⤢ 버튼, 왼쪽 가장자리 바로 복원 */
window.r2toggleRail = () => {
  const rv = document.getElementById("rv2"); if (rv) rv.classList.toggle("no-rail");
};
window.r2setMode = (m) => {
  R2.mode = (m === null || R2.mode === m) ? null : m; r2syncModes();
  document.getElementById("r2stage").style.cursor =
    R2.mode === "draw" ? "crosshair" : R2.mode === "move" ? "move" : "default";
};
function r2syncModes() {
  const mb = document.getElementById("r2movebtn"), db = document.getElementById("r2drawbtn");
  // 켜져 있을 때는 버튼 글자 자체를 '종료'로 바꾼다. 빠져나올 길이 안 보이면 갇힌 느낌이 든다.
  if (mb) { mb.classList.toggle("on", R2.mode === "move");
            mb.textContent = R2.mode === "move" ? "■ 이동 종료 (Esc)" : "✥ 박스 이동/크기"; }
  if (db) { db.classList.toggle("on", R2.mode === "draw");
            db.textContent = R2.mode === "draw" ? "■ 그리기 종료 (Esc)" : "⊹ 영역 그리기"; }
  const bar = document.getElementById("r2modebar");
  if (bar) {
    bar.hidden = !R2.mode;
    bar.innerHTML = R2.mode === "move"
      ? '박스 이동/크기 조절 중 — 오른쪽 아래 손잡이로 크기를 바꿉니다. '
        + '<button class="qbtn" onclick="r2setMode(null)">종료(Esc)</button> '
        + '<button class="qbtn" onclick="r2resetBox()">이 박스 원위치</button>'
      : R2.mode === "draw"
      ? '영역 그리기 중 — 개체를 대각선으로 끌어 주세요. '
        + '<button class="qbtn" onclick="r2setMode(null)">종료(Esc)</button>' : "";
  }
}
/* 옮기거나 크기를 바꾼 박스를 원래 자리로 되돌린다 */
window.r2resetBox = () => {
  const t = R2.tracks.find((x) => x.id === R2.selId); if (!t) return;
  const e = R2.edits[t.id];
  if (!e || !e.box) { r2toast("되돌릴 것 없음", "이 박스는 옮긴 적이 없습니다"); return; }
  delete e.box; r2render(); r2toast("박스 원위치", "#" + t.id);
};
function bindStage() {
  const stage = document.getElementById("r2stage");
  if (!stage || stage._bound) return;
  stage._bound = true;
  const pt = (ev) => {
    const svg = document.getElementById("r2svg");
    const p = svg.createSVGPoint(); p.x = ev.clientX; p.y = ev.clientY;
    const q = p.matrixTransform(svg.getScreenCTM().inverse());
    const fr = r2frameAt(R2.frame);
    return { x: ((q.x - R2.view.x) / R2.view.z) / (fr.W || 1),
             y: ((q.y - R2.view.y) / R2.view.z) / (fr.H || 1) };
  };
  stage.addEventListener("wheel", (e) => {
    e.preventDefault();
    // 0811: 마우스 휠 확대/축소는 영상 위 커서 위치를 중심으로
    const svg = document.getElementById("r2svg");
    const p = svg.createSVGPoint(); p.x = e.clientX; p.y = e.clientY;
    const q = p.matrixTransform(svg.getScreenCTM().inverse());
    const z0 = R2.view.z;
    const z1 = Math.min(6, Math.max(1, z0 * (e.deltaY < 0 ? 1.12 : 0.9)));
    if (z1 === z0) return;
    if (z1 === 1) { R2.view = { z: 1, x: 0, y: 0 }; }
    else {
      // 커서가 가리키던 지점이 그대로 있도록 이동량을 보정한다
      R2.view.x = q.x - (q.x - R2.view.x) * (z1 / z0);
      R2.view.y = q.y - (q.y - R2.view.y) * (z1 / z0);
      R2.view.z = z1;
    }
    r2render();
  }, { passive: false });
  stage.addEventListener("pointerdown", (e) => {
    const p = pt(e);
    if (R2.mode === "draw") { R2.drag = { type: "draw", x0: p.x, y0: p.y }; stage.setPointerCapture(e.pointerId); return; }
    const t = R2.tracks.find((x) => x.id === R2.selId), s = t && r2sampleAt(t, R2.frame);
    if (R2.mode === "move" && s) {
      const b = (R2.edits[t.id] || {}).box || s.box;
      if (Math.abs(p.x - (b[0] + b[2])) < 0.03 && Math.abs(p.y - (b[1] + b[3])) < 0.03)
        R2.drag = { type: "resize", b: b.slice() };
      else R2.drag = { type: "move", b: b.slice(), ox: p.x - b[0], oy: p.y - b[1] };
      stage.setPointerCapture(e.pointerId); return;
    }
    // 0811: 박스 안을 누른 채 끌면 곧바로 박스가 따라 움직인다 (그냥 클릭은 편집창)
    const hitT = r2visible(R2.frame)
      .map((tr) => { const sm = r2sampleAt(tr, R2.frame);
        const b = (R2.edits[tr.id] || {}).box || (sm && sm.box); return b ? { tr, b } : null; })
      .filter(Boolean)
      .filter((o) => p.x >= o.b[0] && p.x <= o.b[0] + o.b[2] &&
                     p.y >= o.b[1] && p.y <= o.b[1] + o.b[3])
      .sort((a, c) => (a.b[2] * a.b[3]) - (c.b[2] * c.b[3]))[0];
    if (hitT) {
      R2.drag = { type: "boxmaybe", id: hitT.tr.id, b: hitT.b.slice(),
        ox: p.x - hitT.b[0], oy: p.y - hitT.b[1],
        sx: e.clientX, sy: e.clientY, pid: e.pointerId };
      return;
    }
    if (R2.view.z > 1) { R2.drag = { type: "pan", sx: e.clientX, sy: e.clientY, vx: R2.view.x, vy: R2.view.y }; stage.setPointerCapture(e.pointerId); }
  });
  stage.addEventListener("pointermove", (e) => {
    if (!R2.drag) return;
    // 0811: 박스를 누른 채 일정 거리 이상 끌면 '박스 이동'으로 전환
    if (R2.drag.type === "boxmaybe") {
      if (Math.abs(e.clientX - R2.drag.sx) + Math.abs(e.clientY - R2.drag.sy) < 4) return;
      R2.selId = R2.drag.id; R2.drag.type = "move";
      try { stage.setPointerCapture(R2.drag.pid); } catch (err) {}
    }
    const p = pt(e), t = R2.tracks.find((x) => x.id === R2.selId);
    const cl = (v) => Math.max(0, Math.min(0.99, v));
    if (R2.drag.type === "pan") {
      R2.view.x = R2.drag.vx + (e.clientX - R2.drag.sx);
      R2.view.y = R2.drag.vy + (e.clientY - R2.drag.sy); r2render();
    } else if (R2.drag.type === "move" && t) {
      R2.edits[t.id] = Object.assign(R2.edits[t.id] || {},
        { box: [cl(p.x - R2.drag.ox), cl(p.y - R2.drag.oy), R2.drag.b[2], R2.drag.b[3]] }); r2render();
    } else if (R2.drag.type === "resize" && t) {
      const b = R2.drag.b;
      R2.edits[t.id] = Object.assign(R2.edits[t.id] || {},
        { box: [b[0], b[1], Math.max(0.01, p.x - b[0]), Math.max(0.01, p.y - b[1])] }); r2render();
    } else if (R2.drag.type === "draw") {
      R2.drag.x1 = p.x; R2.drag.y1 = p.y; r2previewDraw();
    }
  });
  stage.addEventListener("pointerup", () => {
    if (R2.drag && R2.drag.type === "draw" && R2.drag.x1 != null) r2addManual();
    R2.drag = null;
  });
}
function r2previewDraw() {
  const d = R2.drag, fr = r2frameAt(R2.frame);
  const cam = document.getElementById("r2cam"); if (!cam) return;
  let g = document.getElementById("r2drawprev");
  if (!g) {
    g = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    g.id = "r2drawprev"; g.setAttribute("class", "ovdraw"); cam.appendChild(g);
  }
  const x = Math.min(d.x0, d.x1) * fr.W, y = Math.min(d.y0, d.y1) * fr.H;
  g.setAttribute("x", x); g.setAttribute("y", y);
  g.setAttribute("width", Math.abs(d.x1 - d.x0) * fr.W);
  g.setAttribute("height", Math.abs(d.y1 - d.y0) * fr.H);
}
async function r2addManual() {
  const d = R2.drag, fr = r2frameAt(R2.frame), v = R2.videos[R2.cur];
  const x = Math.min(d.x0, d.x1), y = Math.min(d.y0, d.y1);
  const w = Math.abs(d.x1 - d.x0), h = Math.abs(d.y1 - d.y0);
  R2.mode = null; r2syncModes();
  if (w * fr.W < 8 || h * fr.H < 8) { r2render(); return; }
  const sp = await ui.prompt("이 영역의 종 (영문 코드, 예: gorani / duck / background)", "");
  if (!sp) { r2render(); return; }
  try {
    await api(`/api/videos/${v.id}/stage-manual`, { method: "POST",
      body: JSON.stringify({ frame_idx: R2.frame, x: x * fr.W, y: y * fr.H,
        w: w * fr.W, h: h * fr.H, species: sp, note: "검수 화면 v2 · 직접 그림" }) });
    r2toast("직접 그린 박스 제출됨", "[벡터 승인] 메뉴에서 확인");
  } catch (e) { ui.error(e.message); }
  r2render();
}

/* 재생 */
window.r2step = (n) => { r2pause(); r2closeBoxEditor(); R2.frame = (R2.frame + n + R2.nf) % R2.nf; r2render(); };
window.r2togglePlay = () => R2.playing ? r2pause() : r2play();
window.r2play = () => {
  R2.playing = true;
  document.getElementById("r2play").textContent = "정지";
  clearInterval(R2.timer);
  R2.timer = setInterval(() => {
    if (R2.loop) {
      const t = R2.tracks.find((x) => x.id === R2.selId);
      if (t) { R2.frame = R2.frame >= t.to ? t.from : R2.frame + 1; r2render(); return; }
    }
    R2.frame = (R2.frame + 1) % R2.nf; r2render();
  }, +document.getElementById("r2speed").value);
};
function r2pause() {
  R2.playing = false; clearInterval(R2.timer);
  const b = document.getElementById("r2play"); if (b) b.textContent = "재생";
}
/* 0812: 박스·라벨 스위치 값 저장 — 다른 영상·재접속에도 그대로 */
window.r2saveSwitches = () => {
  const b = document.getElementById("r2box"), l = document.getElementById("r2label");
  const patch = {};
  if (b) patch.boxsw = b.checked;
  if (l) patch.labelsw = l.checked;
  PREFS.remember("review2", patch);
};
window.r2toggleLabel = () => {
  const el = document.getElementById("r2label");
  el.checked = !el.checked; r2saveSwitches(); r2render();
  r2toast(el.checked ? "라벨 켜짐" : "라벨 꺼짐", "박스 위의 종·확률 글자 (B)");
};
window.r2toggleTheater = () => {
  const el = document.getElementById("rv2");
  const on = el.classList.toggle("theater");
  { const b = document.getElementById("r2theater"); if (b) b.classList.toggle("on", on); }
  PREFS.remember("review2", { theater: on });
  // 화면이 넓어졌으니 박스를 다시 얹는다
  setTimeout(r2render, 60);
};
window.r2toggleLoop = () => {
  R2.loop = !R2.loop;
  document.getElementById("r2loop").classList.toggle("on", R2.loop);
  r2toast(R2.loop ? "구간 반복 켜짐" : "구간 반복 꺼짐", R2.loop ? "선택 검출 구간만 반복" : "");
};

/* 토스트·모달·단축키 */
/* S5a: 검수 화면의 알림 띠도 공통 알림 띠(ui.toast). undo = undo_id 또는 { batch } — 있으면 [되돌리기] */
window.r2toast = (msg, sub, undo) => {
  ui.toast({ title: msg, sub: sub || "", undo: undo && undo !== true ? undo : null, ms: undo ? 5000 : 2500 });
};
window.r2openModal = (id) => document.getElementById(id).classList.add("on");
window.r2closeModal = (id) => document.getElementById(id).classList.remove("on");

function bindKeys() {
  if (R2.keyBound) return;
  R2.keyBound = true;
  document.addEventListener("keydown", (e) => {
    if (!document.getElementById("rv2")) return;            // 다른 화면이면 관여 안 함
    if (e.key === "Escape") {                               // 어디서 눌러도 모드에서 빠져나온다
      if (R2.mode) { e.preventDefault(); r2setMode(null); r2toast("모드 종료", ""); }
      r2closeBoxEditor();
      ["r2batchmodal"].forEach(r2closeModal);
      // 0811: 전체 화면(⤢) 상태면 Esc 로 기본 화면 복귀
      const rv = document.getElementById("rv2");
      if (rv && rv.classList.contains("no-rail")) rv.classList.remove("no-rail");
      return;
    }
    if ((e.ctrlKey || e.metaKey) && (e.key === "z" || e.key === "Z")) { return; }   // S5a: ui.js 가 처리
    const tag = e.target.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    /* 0811: 사용자 지정 단축키 (설정 > 단축키 — 이 PC 에만 저장) */
    const ACT = { prev: () => r2step(-1), next: () => r2step(1),
      play: () => r2togglePlay(), confirm: () => r2confirm(), hold: () => r2hold(),
      flag: () => r2nextFlagged(), loop: () => r2toggleLoop(),
      theater: () => r2toggleTheater(), label: () => r2toggleLabel(),
      zoomin: () => r2zoom(1.25), zoomout: () => r2zoom(0.8) };
    const pressed = (typeof keyNorm === "function")
      ? keyNorm(e.code === "Space" ? " " : e.key) : e.key;
    for (const id in ACT) {
      const want = (typeof keyOf === "function") ? keyNorm(keyOf(id)) : null;
      if (want && pressed === want) { e.preventDefault(); ACT[id](); return; }
    }
    if (e.key === "0") { e.preventDefault(); r2resetView(); }
  });
}
