"""GPU 서버 자가 시험 — 설치 스크립트가 부른다.

python -m gpu_server.selftest <주소> <client 키> [사진 · 폴더 …]
- /v1/health 가 ok 가 될 때까지 기다림(모델 불러오기 수 분)
- 사진들을 판독 작업으로 보내 걸린 시간 · 박스 수 · 종을 보여 주고, 영상 한 편(프레임 15장) 기준 처리량을 어림
- 유사 비교(/v1/neighbors) 한 번
결과 요약을 JSON 한 줄(SELFTEST {...})로 마지막에 찍는다.
"""
import base64, json, sys, time, urllib.request
from collections import Counter
from pathlib import Path


def call(base, key, m, path, body=None, timeout=120):
    r = urllib.request.Request(base + path, method=m, data=json.dumps(body).encode() if body is not None else None,
                               headers={"X-API-Key": key, "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=timeout) as f:
        return json.loads(f.read().decode())


def main():
    base, key = sys.argv[1].rstrip("/"), sys.argv[2]
    imgs = []
    for a in sys.argv[3:]:
        p = Path(a)
        imgs += sorted(p.glob("*.jpg")) if p.is_dir() else [p]
    out = {"ok": False}
    t0 = time.time()
    while True:
        try:
            h = call(base, key, "GET", "/v1/health", timeout=10)
            if h.get("ok"):
                break
            if h.get("error"):
                print("모델을 불러오지 못했습니다:", h["error"]); out["error"] = h["error"]; break
            print(f"  모델 불러오는 중… {int(time.time() - t0)}초", flush=True)
        except Exception as e:
            print(f"  서버 기다리는 중… {int(time.time() - t0)}초 ({type(e).__name__})", flush=True)
        if time.time() - t0 > 900:
            out["error"] = "15분 안에 서버가 준비되지 않음"; break
        time.sleep(5)
    else:
        pass
    if out.get("error"):
        print("SELFTEST " + json.dumps(out, ensure_ascii=False)); return 1
    print(f"서버 준비: GPU {h['gpu']} · 모델 {h['version']} · 준비까지 {int(time.time() - t0)}초")
    m = call(base, key, "GET", "/v1/model")
    out.update(gpu=h["gpu"], version=h["version"], classes=len(m["classes"]), refs=m.get("n_total"))
    if imgs:
        frames = [base64.b64encode(p.read_bytes()).decode() for p in imgs[:16]]
        # 첫 요청은 GPU 예열 — 시간 재기에서 뺀다
        for rnd in range(2):
            t1 = time.time()
            j = call(base, key, "POST", "/v1/jobs", {"frames": frames})
            while True:
                s = call(base, key, "GET", f"/v1/jobs/{j['job_id']}")
                if s["status"] in ("done", "error", "canceled"):
                    break
                time.sleep(.3)
            dt = time.time() - t1
            if s["status"] != "done":
                out["error"] = s.get("error"); print("판독 실패:", s.get("error")); break
        if s["status"] == "done":
            res = s["result"]; cls = res["classes"]
            nb = sum(len(fr) for fr in res["frames"])
            top = Counter()
            for fr in res["frames"]:
                for d in fr:
                    v = max(d["votes"], key=lambda x: x[1])[0] if d["votes"] else None
                    if v is not None:
                        top[cls[v]] += 1
            per = dt / len(frames)
            out.update(ok=True, frames=len(frames), sec_per_frame=round(per, 3), boxes=nb,
                       top=dict(top.most_common(5)),
                       videos_per_hour_15f=int(3600 / (per * 15)) if per else None)
            print(f"판독 {len(frames)}장 {dt:.1f}초 → 장당 {per:.2f}초 · 박스 {nb}개 · 종 {dict(top.most_common(5))}")
            print(f"어림: 영상 한 편 15장이면 시간당 약 {out['videos_per_hour_15f']}편")
            n = call(base, key, "POST", "/v1/neighbors", {"crops": frames[:1], "k": 3})
            out["neighbors"] = n["items"][0]["max_sim"]
    else:
        out["ok"] = True
    print("SELFTEST " + json.dumps(out, ensure_ascii=False))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
