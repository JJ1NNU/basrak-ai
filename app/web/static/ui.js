/* ============================================================
   S5a 공통 컴포넌트 — 0924 목업 「21 공통 — 알림 · 확인 창」
   ------------------------------------------------------------
   · 확인 창  ui.confirm   되돌리기 어렵거나 여러 편에 한꺼번에 영향 — 누르기 전에 묻기
   · 선택 창  ui.choose    사유 등 입력이 더 필요할 때 (N-5 보류 사유 4종 + 메모)
              ui.prompt    글 한 줄 입력(0831 prompt() 대체)
   · 알림 띠  ui.toast     바로 실행 · 오른쪽 아래 · 5초 · [되돌리기](응답의 undo_id)
   · 시스템 알림(판독 완료 N-11)은 notify.js
   · 되돌리기 ui.undo · Ctrl+Z(내 이번 로그인의 최근 동작) · 409 = 「나중 변경부터 되돌리세요」
   프레임워크 없이 DOM 만 쓴다. 모든 함수는 window.ui 아래.
   ============================================================ */
(function () {
  "use strict";
  const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;")
    .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const nl2br = (s) => esc(s).replace(/\n/g, "<br>");
  const typing = (t) => t && (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable);

  function root(id, cls) {
    let el = document.getElementById(id);
    if (!el) { el = document.createElement("div"); el.id = id; if (cls) el.className = cls; document.body.appendChild(el); }
    return el;
  }

  /* 문자열 하나로 부르면 첫 줄 = 제목, 나머지 = 본문 (0831 confirm("…\n…") 호환) */
  function norm(o) {
    if (typeof o !== "string") return o || {};
    const [title, ...rest] = String(o).split("\n");
    return { title, text: rest.join("\n").trim() };
  }

  /* ---------------------------------------------------------------- 확인 창 · 선택 창 */
  const STACK = [];
  function dialog(o) {
    return new Promise((resolve) => {
      const wrap = document.createElement("div");
      wrap.className = "ui-dlgwrap";
      const buttons = o.buttons || [];
      const foot = (o.left ? `<span class="linkb ui-left" data-i="left">${esc(o.left.label)}</span>` : "") +
        buttons.map((b, i) => `<button type="button" class="btn${b.primary ? " primary" : ""}${b.danger ? " dangerb" : ""}" data-i="${i}">${esc(b.label)}</button>`).join("");
      wrap.innerHTML = `<div class="dlg ${o.tone || ""}" role="dialog" aria-modal="true" style="width:${o.w || 440}px">
        <div class="dlg-h"><b>${esc(o.title || "")}</b></div>
        <div class="dlg-b">${o.html || (o.text ? `<p>${nl2br(o.text)}</p>` : "")}</div>
        <div class="dlg-f">${foot}</div></div>`;
      document.body.appendChild(wrap);
      const box = wrap.firstElementChild;
      const me = { wrap, o, close, at: performance.now() };      // at: 창을 연 키 누름이 곧바로 창 단추를 누르지 않게(primaryKey)
      STACK.push(me);
      function close(val) {
        const k = STACK.indexOf(me); if (k >= 0) STACK.splice(k, 1);
        wrap.remove(); resolve(val);
      }
      me.primary = () => {
        const i = buttons.findIndex((b) => b.primary);
        if (i >= 0) click(i);
      };
      function click(i) {
        const b = buttons[i];
        if (!b) return;
        const btn = box.querySelector(`button[data-i="${i}"]`);
        if (btn && btn.disabled) return;
        const v = b.value !== undefined ? (typeof b.value === "function" ? b.value(box) : b.value) : i;
        if (b.check && b.check(box) === false) return;
        close(v);
      }
      box.querySelectorAll("button[data-i]").forEach((el) => { el.onclick = () => click(+el.dataset.i); });
      const left = box.querySelector(".ui-left");
      if (left) left.onclick = () => close(o.left.value !== undefined ? o.left.value : "left");
      wrap.addEventListener("mousedown", (e) => { if (e.target === wrap && !o.modal) close(o.cancelValue); });
      if (o.onOpen) o.onOpen(box, me);
      const f = box.querySelector("[autofocus], input, textarea") || box.querySelector("button.primary");
      if (f) setTimeout(() => f.focus(), 0);
    });
  }

  /* 확인 창 — true/false. 예: await ui.confirm({title, text|html, ok:"390편 확정", tone:"danger"}) */
  function confirm(o) {
    o = norm(o);
    const danger = o.tone === "danger";
    return dialog({ ...o, icon: o.icon || (danger || o.tone === "warn" ? "!" : "?"), cancelValue: false,
      buttons: [{ label: o.cancel || "취소", value: false },
                { label: o.ok || "확인", value: true, primary: !danger, danger }] });
  }

  /* 알림만(버튼 하나) */
  function message(o) {
    o = norm(o);
    return dialog({ ...o, icon: o.icon || "!", buttons: [{ label: o.ok || "닫기", value: true, primary: true }] });
  }

  /* 글 한 줄 — 취소하면 null (0831 prompt() 호환: ui.prompt(물음, 기본값)) */
  function prompt(q, def, o) {
    o = Object.assign(norm(q), o || {});
    return dialog({ ...o, icon: o.icon || "✎", cancelValue: null,
      html: (o.text ? `<p>${nl2br(o.text)}</p>` : "") +
        `<input class="dlg-inp" type="${o.password ? "password" : "text"}" value="${esc(def || "")}" autofocus>`,
      onOpen: (box, me) => {
        const inp = box.querySelector("input");
        inp.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); me.primary(); } });
        setTimeout(() => inp.select(), 0);
      },
      buttons: [{ label: "취소", value: null },
                { label: o.ok || "확인", primary: true, value: (box) => box.querySelector("input").value }] });
  }

  /* 선택 창 — 칩 하나 고르기(+ 메모). 고르기 전에는 확인 버튼이 눌리지 않는다.
     돌려주는 값 { value, memo } 또는 null. N-5: ui.choose({title:"보류 사유를 골라 주세요", options:[{value,label}], memo:true}) */
  function choose(o) {
    let picked = o.value != null ? o.value : null;
    return dialog({ ...o, icon: o.icon || "?", cancelValue: null, w: o.w || 470,
      html: (o.text ? `<p>${nl2br(o.text)}</p>` : "") +
        `<div class="dlg-ch">${o.options.map((x) => `<span data-v="${esc(x.value)}" class="${x.value === picked ? "on" : ""}">${esc(x.label)}</span>`).join("")}</div>` +
        (o.memo ? `<textarea class="dlg-inp" rows="2" placeholder="${esc(o.memoLabel || "메모")}">${esc(o.memoValue || "")}</textarea>` : ""),
      onOpen: (box) => {
        const ok = () => box.querySelector("button.primary");
        const sync = () => { if (ok()) ok().disabled = picked == null; };
        box.querySelectorAll(".dlg-ch span").forEach((s) => {
          s.onclick = () => {
            picked = s.dataset.v;
            box.querySelectorAll(".dlg-ch span").forEach((x) => x.classList.toggle("on", x === s));
            sync();
          };
        });
        sync();
      },
      buttons: [{ label: o.cancel || "취소", value: null },
                { label: o.ok || "확인", primary: true,
                  value: (box) => ({ value: picked, memo: o.memo ? box.querySelector("textarea").value.trim() : "" }) }] });
  }

  /* ---------------------------------------------------------------- 알림 띠 */
  let TSEQ = 1;
  const TOASTS = [];
  /* 0928(03:07): api() 가 받은 되돌리기(undo_id · undo_label) — 곧 뜨는 성공 알림에 붙이고, 0.5초 안에 알림이 없으면 그 글로 띄운다 */
  let PEND = null;
  function pendUndo(id, label) {
    const p = PEND = { id, label, t: Date.now() };
    setTimeout(() => { if (PEND === p) { PEND = null; toast({ title: label, undo: id, ms: 8000 }); } }, 500);
  }
  function toast(o) {
    o = typeof o === "string" ? { title: o } : { ...o };
    if (PEND && !o.undo && !o.batch && (!o.tone || o.tone === "ok" || o.tone === "info") && Date.now() - PEND.t < 3000) {
      o.undo = PEND.id; o.ms = Math.max(o.ms || 5000, 8000); PEND = null;
    }
    o.id = TSEQ++;
    o.ms = o.ms || 5000;
    const box = root("toasts", "ui-toasts");
    const el = document.createElement("div");
    const tone = o.tone || "ok";
    el.className = "tst " + tone;
    const acts = (o.undo ? '<span class="linkb" data-a="undo">되돌리기</span>' : "") +
      (o.acts || []).map((a, i) => `<span class="linkb" data-a="${i}">${esc(a.label)}</span>`).join("");
    el.innerHTML = `<div class="tst-t"><b>${esc(o.title)}</b>${o.sub ? `<span>${nl2br(o.sub)}</span>` : ""}</div>` +
      `<div class="tst-a">${acts}</div><span class="tst-x" title="닫기">×</span>` +
      `<i class="tst-bar" style="animation-duration:${o.ms / 1000}s"></i>`;
    box.appendChild(el);
    o.el = el;
    TOASTS.push(o);
    while (TOASTS.length > 4) drop(TOASTS[0]);
    let left = o.ms, t0 = Date.now();
    const arm = () => { o.timer = setTimeout(() => drop(o), left); t0 = Date.now(); };
    el.addEventListener("mouseenter", () => { clearTimeout(o.timer); left -= Date.now() - t0; el.classList.add("hold"); });
    el.addEventListener("mouseleave", () => { el.classList.remove("hold"); arm(); });
    arm();
    el.querySelector(".tst-x").onclick = () => drop(o);
    el.querySelectorAll("[data-a]").forEach((a) => {
      a.onclick = () => {
        drop(o);
        if (a.dataset.a === "undo") undo(o.undo);
        else o.acts[+a.dataset.a].fn();
      };
    });
    return o;
  }
  function drop(o) {
    clearTimeout(o.timer);
    const k = TOASTS.indexOf(o); if (k >= 0) TOASTS.splice(k, 1);
    if (o.el) o.el.remove();
  }
  const error = (msg, sub) => toast({ tone: "warn", title: String(msg || "오류"), sub, ms: 7000 });
  /* 0831 alert() 대체 — 첫 줄 제목 · 나머지 한 줄 설명 */
  const notice = (msg) => { const n = norm(String(msg)); return toast({ title: n.title, sub: n.text }); };

  /* ---------------------------------------------------------------- 되돌리기 */
  /* spec: undo_id(숫자) · { id } · { batch: "auto-…" }. 끝나면 ui.onUndo 구독자에게 알린다(화면 다시 그리기) */
  const UNDO_SUBS = [];
  async function undo(spec) {
    if (spec == null) return;
    const s = typeof spec === "object" ? spec : { id: spec };
    try {
      const r = s.batch
        ? await api(`/api/batches/${encodeURIComponent(s.batch)}/undo`, { method: "POST" })
        : await api(`${s.local && window.ENV && ENV.mode === "agent" ? "/api/local" : "/api"}/changes/${s.id}/undo`, { method: "POST" });   // 0927: 이 PC 작업(04 날짜 보정)은 이 PC 에서
      const skipped = (r && r.skipped) || [];
      toast({ tone: "info", icon: "↺", title: "되돌렸습니다",
        sub: (s.label ? s.label : "") + (skipped.length ? `${s.label ? " · " : ""}뒤에 따로 고치거나 확인한 ${skipped.length}편은 건너뜀` : "") });
      if (skipped.length) {
        toast({ tone: "warn", title: `${skipped.length}편은 되돌리지 않았습니다`,
          sub: skipped.slice(0, 3).map((x) => x.filename || ("영상 #" + x.video_id)).join(" · ") +
            (skipped.length > 3 ? ` 외 ${skipped.length - 3}편` : "") + " — 그 뒤 따로 고치거나 확인한 영상", ms: 8000 });
      }
      UNDO_SUBS.forEach((f) => { try { f(r, s); } catch (e) {} });
      if (window.refreshShell) window.refreshShell();
      return r;
    } catch (e) {
      await undoFailed(e);
      return null;
    }
  }

  /* 409 — 뒤에 같은 영상이 다시 바뀜: 막고 그 변경을 보여 준다. 403 — 남의 변경 */
  async function undoFailed(e) {
    if (e.status === 409 && e.detail && e.detail.later && e.detail.later.length) {
      const later = e.detail.later;
      const vids = [...new Set(later.map((x) => x.video_id).filter(Boolean))].slice(0, 3);
      const text = {};
      for (const v of vids) {
        try {
          const h = await api(`/api/changes?video_id=${v}&limit=100`);
          h.items.forEach((x) => { text[x.id] = x; });
        } catch (er) {}
      }
      /* 동작 하나에 여러 행(영상 · 조사기록 …)이 있으므로 이력 목록에 보이는 대표 줄만 보여 준다 */
      const shown = later.filter((x) => text[x.id]);
      const rows = shown.slice(0, 6).map((x) => {
        const t = text[x.id];
        return `<li><b>${esc(t.filename || ("영상 #" + x.video_id))}</b> ${esc(t.text)}` +
          ` <span class="sub">${esc(t.actor || "")} · ${esc((t.at || "").slice(5, 16).replace("T", " "))}</span></li>`;
      }).join("") || `<li>같은 영상의 나중 변경 ${later.length}건</li>`;
      await dialog({ tone: "warn", icon: "!", title: "나중 변경부터 되돌리세요",
        html: `<p>이 동작 뒤에 같은 영상이 다시 바뀌었습니다.</p><ul class="dlg-l">${rows}</ul>` +
          (shown.length > 6 ? `<p class="sub">외 ${shown.length - 6}건</p>` : "") +
          '<p class="sub">변경 이력에서 나중 변경을 먼저 되돌린 뒤 다시 시도하세요.</p>',
        buttons: [{ label: "닫기", primary: true, value: true }] });
      return;
    }
    if (e.status === 403) {
      await message({ tone: "warn", title: "되돌릴 수 없습니다", text: e.message || "다른 사람의 변경은 승인 권한이 있는 계정만 되돌릴 수 있습니다" });
      return;
    }
    error(e.message || "되돌리지 못했습니다");
  }

  /* Ctrl+Z — 내 이번 로그인의 가장 최근 동작 하나(자동 처리면 그 묶음 전체) */
  let busy = false;
  async function undoLast() {
    if (busy) return;
    busy = true;
    try {
      const Q = "/changes?mine=1&since_login=1&undoable=1&limit=1";
      const agent = window.ENV && ENV.mode === "agent";            // 0928(03:07): 프로그램은 이 PC 동작(업로드 날짜 보정)도 — 더 나중 것부터
      const [r, l] = await Promise.all([api("/api" + Q), agent ? api("/api/local" + Q).catch(() => null) : null]);
      let c = r.items && r.items[0], local = false;
      const lc = l && l.items && l.items[0];
      if (lc && (!c || String(lc.at) > String(c.at))) { c = lc; local = true; }
      if (!c) { toast({ tone: "info", icon: "i", title: "되돌릴 동작이 없습니다", sub: "이번 로그인에서 한 동작만 Ctrl+Z로 되돌립니다" }); return; }
      await undo(c.batch_id && !local ? { batch: c.batch_id, label: "자동 처리 묶음" } : { id: c.id, local, label: [c.filename, c.text].filter(Boolean).join(" · ") });
    } catch (e) { error(e.message); }
    finally { busy = false; }
  }

  document.addEventListener("keydown", (e) => {
    if (STACK.length) {
      const top = STACK[STACK.length - 1];
      // 0927: 창 위에 연 종 창 · 세부 종 창(창보다 뒤에 붙은 것)이 있으면 그 창이 키를 받는다(Esc = 그 창만 닫기)
      const pop = [...document.querySelectorAll(".sp-pop, .ksl-pop:not(.inl)")].pop();
      if (pop && top.wrap.compareDocumentPosition(pop) & Node.DOCUMENT_POSITION_FOLLOWING) return;
      if (e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); if (!top.o.modal) top.close(top.o.cancelValue); return; }
      if (e.key === "Enter" && !e.isComposing && !(e.target && e.target.tagName === "TEXTAREA")) {
        e.preventDefault(); e.stopImmediatePropagation(); top.primary(); return;
      }
      if (top.o.primaryKey && window.PREFS && !e.repeat && e.timeStamp > top.at && !e.ctrlKey && !e.metaKey && !e.altKey && !typing(e.target)
          && PREFS.keyIs(e, top.o.primaryKey)) {   // 0929(사용자 01:18): 창의 기본 단추를 화면 단축키로(세부 종 경고 — 확인 후 다음 키)
        e.preventDefault(); e.stopImmediatePropagation(); top.primary(); return;
      }
      e.stopImmediatePropagation();          // 창이 떠 있는 동안 화면 단축키는 쉰다
      return;
    }
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && (e.key === "z" || e.key === "Z") && !typing(e.target)) {
      if (typeof ME === "undefined" || !ME) return;
      e.preventDefault(); e.stopImmediatePropagation();
      undoLast();
    }
  }, true);

  /* 0928(사용자 #22): 촬영 일시 칸(datetime-local) — 키보드로 칠 때는 한 칸씩 바뀔 때마다 저장하지 않는다
     (2022 를 치면 0002 → 0020 → 0202 → 2022 로 네 번 저장되던 것). 키보드로 고치면 Enter · 칸을 떠날 때 한 번,
     달력에서 고르면 곧바로. save(칸) 은 값이 그대로면 부르지 않는다 */
  function shotInput(inp, save) {
    if (!inp || inp._shot) return;
    inp._shot = true;
    const dt = inp.type === "datetime-local";                  // 연도 칸이 네 자리에서 다음 칸(월)으로 넘어가게(없으면 여섯 자리까지 받음)
    if (!inp.min) inp.min = dt ? "2000-01-01T00:00" : "2000-01-01";
    if (!inp.max) inp.max = dt ? "2099-12-31T23:59" : "2099-12-31";
    let typed = 0, last = inp.value;
    const go = () => { typed = 0; if (inp.value && inp.value !== last) { last = inp.value; save(inp); } };
    inp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); go(); return; }
      if (e.key === "Escape") { typed = 0; inp.value = last; return; }
      if (e.key.length === 1 || e.key === "Backspace" || e.key === "Delete" || e.key === "ArrowUp" || e.key === "ArrowDown") typed = Date.now();
    });
    inp.addEventListener("change", () => { if (Date.now() - typed > 400) go(); });   // 키보드가 아니면(달력) 곧바로
    inp.addEventListener("blur", () => { if (typed) go(); });
    inp.resetShot = (v) => { last = v; inp.value = v; };
  }

  window.ui = { dialog, confirm, message, prompt, choose, toast, error, notice, undo, undoLast, shotInput, pendUndo,
                onUndo: (f) => UNDO_SUBS.push(f), esc, open: () => STACK.length > 0 };
})();
