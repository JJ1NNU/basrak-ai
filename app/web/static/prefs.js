/* S5e: 개인화 설정 — 계정마다 서버에 저장(결정 49). 브라우저 저장소는 쓰지 않는다.
   GET /api/me/prefs(로그인 직후 한 번) · PUT /api/me/prefs/{key} · DELETE /api/me/prefs/{key}
   PREFS.get(k) · PREFS.save(k, 바꿀 칸) · PREFS.reset(k) · PREFS.on(f) · PREFS.color(종) · PREFS.keyIs(e, id) · PREFS.keyLabel(id)
   display(19-1): 글자 크기 = html.big(115%) · 박스 굵기 = --bw · 확신 낮음 붉게 · 고른 박스 강조 · 종별 박스 색 · 야간 보정 */
(function () {
  const DEF = {
    display: { night: true, nightLv: 1, box: true, label: 0, font: 0, thick: 1, pickHi: true, lowRed: true, colors: {} },
    keys: { confirm: "Z", hold: "H", next: "F", draw: "B", edit: "E", fprev: "A", fnext: "D", vprev: "W", vnext: "S" },   // 0927b 기본(사용자 17:54)
    review: { sort: "species" },
    record: { cols: null, sort: "shot" },
    review2: { theater: false, boxsw: true, labelsw: true, night: false },
    home: { ref: false },
    organize: { fmt: "{지역}_{카메라}_{분류}_{종}_{날짜}_{시각}", folder: "{종}", region: "무등" },   // 0927 #21 원본 영상 정리
  };
  const clone = (o) => JSON.parse(JSON.stringify(o));
  const P = (window.PREFS = { v: clone(DEF), DEF });
  const subs = [];
  P.on = (f) => subs.push(f);
  const fire = (k) => subs.forEach((f) => { try { f(k, P.v[k]); } catch (e) { console.error(e); } });

  P.load = async () => {
    const sp = api("/api/master/species").then((d) => P.setOrder((d.items || []).filter((x) => x.is_active).map((x) => x.name_ko))).catch(() => {});
    try { P.v = await api("/api/me/prefs"); } catch (e) { P.v = clone(DEF); }
    await sp;
    P.apply();
    Object.keys(DEF).forEach(fire);
    return P.v;
  };
  P.get = (k) => (P.v && P.v[k]) || DEF[k];
  P.save = async (k, patch) => {
    const r = await api(`/api/me/prefs/${k}`, { method: "PUT", body: JSON.stringify(patch) });
    P.v[k] = r.value; P.apply(); fire(k);
    return r.value;
  };
  /* 화면 상태 기억(정렬 · 보기) — 실패해도 화면은 그대로 쓴다 */
  P.remember = (k, patch) => { P.v[k] = { ...P.get(k), ...patch }; P.save(k, patch).catch(() => {}); };
  P.reset = async (k) => {
    const r = await api(`/api/me/prefs/${k}`, { method: "DELETE" });
    P.v[k] = r.value; P.apply(); fire(k);
    return r.value;
  };

  /* 화면 전체에 바로 적용 — 글자 크기 · 박스 굵기 · 강조 · 확신 낮음 */
  P.apply = () => {
    const d = P.get("display"), h = document.documentElement;
    h.classList.toggle("big", !!d.font);
    h.style.setProperty("--bw", [1, 2, 3][d.thick] + "px");
    h.classList.toggle("no-lowred", !d.lowRed);
    h.classList.toggle("no-pickhi", !d.pickHi);
    h.classList.toggle("lab-sp", d.label === 1);
    h.classList.toggle("lab-off", d.label === 2);
  };

  /* 종별 박스 색 — 밝은 색만(붉은 계열 = 확신 낮음 전용).
     0928(사용자 #8): 기본 색이 겹치지 않게 — 전에는 12색 중 종 이름으로 골라 19종이면 같은 색이 여럿 나왔다.
     이제 종 목록 순서대로 서로 다른 색(24색)을 차례로 준다(종 목록에 없는 이름만 이름으로 고름) */
  P.PAL = ["#FACC15", "#38BDF8", "#4ADE80", "#C084FC", "#FB923C", "#22D3EE", "#A3E635", "#818CF8", "#F0ABFC", "#14B8A6",
           "#FEF08A", "#60A5FA", "#86EFAC", "#E879F9", "#FDBA74", "#67E8F9", "#D9F99D", "#A78BFA", "#F5F5F4", "#0EA5E9",
           "#EAB308", "#10B981", "#BAE6FD", "#DDD6FE"];
  let ORDER = new Map();
  let EXTRA = new Map();                                                  // 목록에 없는 이름 — 처음 나온 차례대로 남은 색
  P.setOrder = (names) => { ORDER = new Map(); EXTRA = new Map(); (names || []).forEach((n) => { if (n && !ORDER.has(n)) ORDER.set(n, ORDER.size); }); };
  P.defColor = (sp) => {
    let i = ORDER.get(sp);
    if (i == null) {
      if (!sp) return P.PAL[0];
      if (!EXTRA.has(sp)) EXTRA.set(sp, ORDER.size + EXTRA.size);
      i = EXTRA.get(sp);
    }
    return colorAt(i);
  };
  /* 팔레트(24색)를 다 쓰면 겹치지 않게 만든 색 — 황금각으로 색상을 돌리고 붉은 쪽(확신 낮음 표시)은 피한다 */
  function colorAt(i) {
    if (i < P.PAL.length) return P.PAL[i];
    const k = i - P.PAL.length;
    const h = 30 + ((0.37 + k * 0.6180339887) % 1) * 300;              // 30°~330° (붉은 계열 빼고) · 되풀이되지 않는 황금비 간격
    const l = [62, 48, 74][k % 3];
    const hsl = (h, s, l) => { s /= 100; l /= 100; const a = s * Math.min(l, 1 - l);
      const f = (n) => { const q = (n + h / 30) % 12; return Math.round(255 * (l - a * Math.max(-1, Math.min(q - 3, 9 - q, 1)))).toString(16).padStart(2, "0"); };
      return `#${f(0)}${f(8)}${f(4)}`.toUpperCase(); };
    return hsl(h, 70, l);
  }
  P.color = (sp) => (P.get("display").colors || {})[sp] || P.defColor(sp);
  P.nightClass = (isNight) => { const d = P.get("display"); return d.night && isNight ? ` nboost nb${d.nightLv}` : ""; };

  /* 단축키 — 한글 자판에서도 되게 e.code(KeyH · Digit1)로 본다 */
  P.KEY_LABEL = { fprev: "이전 프레임", fnext: "다음 프레임", vprev: "이전 영상", vnext: "다음 영상", confirm: "확인 후 다음", hold: "보류",
                  next: "다음 검수대상", draw: "박스 그리기", edit: "썸네일에서 수정 (결과 일람)" };
  P.keyLabel = (id) => P.get("keys")[id] || DEF.keys[id];
  P.keyIs = (e, id) => {
    const k = P.keyLabel(id);
    if (!k) return false;
    if (k === "Enter") return e.key === "Enter";
    return e.code === "Key" + k || e.code === "Digit" + k || (e.key || "").toUpperCase() === k;
  };
})();
