"""노트북 출력 제거 — .ipynb 비대화로 Colab 이 안 열릴 때 쓴다.

증상: 노트북을 열면 `Failed to fetch (TypeError)` 가 뜨고 로딩되지 않는다.
원인: base64 이미지가 박힌 HTML 리포트를 display 하면 그 수~수십 MB 가
      **노트북 출력에 그대로 저장**된다. 몇 번 반복하면 .ipynb 가 수십 MB 가 된다.

    python scripts/strip_outputs.py colab_runner.ipynb            # 덮어쓰기(백업 생성)
    python scripts/strip_outputs.py in.ipynb -o out.ipynb         # 다른 파일로
    python scripts/strip_outputs.py in.ipynb --only-large 200000  # 큰 출력만 제거
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path


def out_size(c: dict) -> int:
    return len(json.dumps(c.get("outputs", []), ensure_ascii=False))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("-o", "--out", default=None)
    ap.add_argument("--only-large", type=int, default=0,
                    help="이 바이트 수를 넘는 출력만 제거 (0=전부 제거)")
    a = ap.parse_args()

    p = Path(a.path)
    before = p.stat().st_size
    nb = json.loads(p.read_text(encoding="utf-8"))

    removed = 0
    for c in nb["cells"]:
        if c.get("cell_type") != "code":
            continue
        sz = out_size(c)
        if a.only_large and sz <= a.only_large:
            continue
        if c.get("outputs"):
            removed += sz
        c["outputs"] = []
        c["execution_count"] = None

    dst = Path(a.out) if a.out else p
    if dst == p:
        bak = p.with_suffix(".ipynb.bak")
        shutil.copy2(p, bak)
        print(f"백업: {bak}")
    dst.write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")
    after = dst.stat().st_size
    print(f"{before/1e6:.1f} MB → {after/1e6:.1f} MB  (출력 {removed/1e6:.1f} MB 제거)")
    print(f"→ {dst}")


if __name__ == "__main__":
    main()
