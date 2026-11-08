"""벡터 DB(모델) 폴더를 읽고 검증하는 모듈.

폴더에 아래 3개 파일이 있어야 유효한 모델로 봅니다.
    dino_emb.npy    (N x D 임베딩)
    dino_label.npy  (N개 정수 라벨)
    dino_meta.json  ({"classes": [...]})
numpy가 없어도(노트북 개발 환경) 파일 존재/메타는 읽을 수 있게 했습니다.
"""
import json
from pathlib import Path

REQUIRED = ["dino_emb.npy", "dino_label.npy", "dino_meta.json"]


def inspect(folder) -> dict:
    """모델 폴더를 검사해 상태를 돌려준다."""
    p = Path(folder)
    res = {
        "path": str(p),
        "exists": p.exists(),
        "files": {},
        "missing": [],
        "classes": [],
        "n_vectors": 0,
        "dim": None,
        "class_counts": {},
        "ok": False,
        "error": None,
    }
    if not p.exists():
        res["error"] = "폴더가 없습니다"
        res["missing"] = REQUIRED[:]
        return res

    for f in REQUIRED:
        fp = p / f
        res["files"][f] = fp.exists()
        if not fp.exists():
            res["missing"].append(f)

    # 메타(클래스 목록)
    meta_fp = p / "dino_meta.json"
    if meta_fp.exists():
        try:
            meta = json.load(open(meta_fp, encoding="utf-8"))
            res["classes"] = list(meta.get("classes", []))
        except Exception as e:
            res["error"] = f"dino_meta.json 읽기 실패: {e}"

    # 벡터 개수/차원 (numpy 있을 때만)
    emb_fp = p / "dino_emb.npy"
    lab_fp = p / "dino_label.npy"
    if emb_fp.exists():
        try:
            import numpy as np
            emb = np.load(emb_fp, mmap_mode="r")
            res["n_vectors"] = int(emb.shape[0])
            res["dim"] = int(emb.shape[1]) if emb.ndim > 1 else None
            if lab_fp.exists() and res["classes"]:
                lab = np.load(lab_fp)
                from collections import Counter
                cnt = Counter(int(i) for i in lab)
                res["class_counts"] = {
                    res["classes"][i]: n for i, n in sorted(cnt.items())
                    if 0 <= i < len(res["classes"])
                }
                if len(lab) != res["n_vectors"]:
                    res["error"] = (f"벡터 {res['n_vectors']}개 / 라벨 {len(lab)}개 "
                                    f"- 개수가 다릅니다")
        except ImportError:
            pass  # numpy 없음: 파일 존재만 확인
        except Exception as e:
            res["error"] = f"npy 읽기 실패: {e}"

    res["ok"] = (not res["missing"]) and res["error"] is None
    return res


def summary_line(info: dict) -> str:
    if not info["exists"]:
        return "폴더 없음"
    if info["missing"]:
        return "누락: " + ", ".join(info["missing"])
    if info["error"]:
        return info["error"]
    n = info["n_vectors"]
    return f"클래스 {len(info['classes'])}개" + (f" / 벡터 {n:,}개" if n else "")
