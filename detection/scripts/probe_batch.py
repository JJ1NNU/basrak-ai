"""T4에서 실제로 도는 batch/imgsz 조합을 찾는다. 1분 투자로 OOM 재시작을 아낀다.

    python scripts/probe_batch.py --config configs/exp/mdv6_rtdetr_c_gold_v1.yaml
    python scripts/probe_batch.py --config <cfg> --imgsz 640 960 --batches 1 2 4 8

⚠️ 여기 나오는 peak 메모리는 forward+backward만 잰 값이다. 실제 학습은
   데이터로더·EMA·검증 때문에 더 쓴다. **총 VRAM의 75%를 넘지 않는 조합**을 고른다.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import torch

from camtrap.models.weights import resolve_weights
from camtrap.utils.common import load_config, resolve

ap = argparse.ArgumentParser()
ap.add_argument("--config", required=True)
ap.add_argument("--imgsz", type=int, nargs="*", default=[640, 800, 960, 1280])
ap.add_argument("--batches", type=int, nargs="*", default=[1, 2, 4, 6, 8, 12, 16])
a = ap.parse_args()

cfg = load_config(a.config)
w = resolve_weights(cfg["model"]["name"],
                    resolve(cfg["paths"]["data_root"], cfg["paths"]["weights_cache"]),
                    cfg["model"].get("weights"))

from ultralytics import RTDETR

total = torch.cuda.get_device_properties(0).total_memory / 1e9
print(f"GPU: {torch.cuda.get_device_name(0)} ({total:.1f} GB)")
net = RTDETR(str(w)).model.cuda().train()
scaler = torch.cuda.amp.GradScaler()
opt = torch.optim.AdamW(net.parameters(), lr=1e-4)

print(f"\n{'imgsz':>6}{'batch':>7}{'peakGB':>9}{'여유':>8}  결과")
for s in a.imgsz:
    for b in a.batches:
        torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats()
        try:
            x = torch.randn(b, 3, s, s, device="cuda")
            with torch.cuda.amp.autocast():
                y = net(x)
                loss = sum(t.float().pow(2).mean() for t in
                           (y if isinstance(y, (list, tuple)) else [y]) if torch.is_tensor(t))
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
            peak = torch.cuda.max_memory_allocated() / 1e9
            ok = "OK" if peak < total * 0.75 else "OK(빠듯)"
            print(f"{s:>6}{b:>7}{peak:>9.2f}{100*peak/total:>7.0f}%  {ok}")
        except RuntimeError as e:
            msg = "OOM" if "out of memory" in str(e).lower() else str(e)[:50]
            print(f"{s:>6}{b:>7}{'-':>9}{'-':>8}  {msg}")
            break
        finally:
            opt.zero_grad(set_to_none=True)

print("\n권장: 'OK'(빠듯 아님) 중 imgsz가 가장 큰 조합. "
      "batch가 작으면 config의 train.accumulate 를 올려 effective batch 16을 맞춘다.")
