"""MDV6-rtdetr-c 파인튜닝. **Colab 세션이 끊기는 것을 전제로** 설계했다.

동작
  · 학습은 로컬 스크래치(/content/work)에서 수행 — Drive FUSE는 소파일 I/O가 느리다
  · 백그라운드 스레드가 주기적으로 체크포인트를 Drive에 복사
  · 재시작 시 Drive의 last.pt 를 로컬로 되가져와 자동 이어받기(resume: auto)
  · ultralytics 버전 차이로 없는 인자는 자동 제거하고 재시도(규칙 8)

사용:
    python -m camtrap.train.train --config <cfg> --set run.fold=fold_A
    python -m camtrap.train.train --config <cfg> --set train.amp=false train.batch=2
"""
from __future__ import annotations

import argparse
import shutil
import threading
import time
from pathlib import Path

from camtrap.models.weights import resolve_weights
from camtrap.utils.common import (dataset_hash, load_config, resolve, set_seed,
                                  write_run_meta)


def _copy_targets(src: Path, dst: Path, targets: list[str]) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for pat in targets:
        for f in src.glob(pat):
            if f.is_file():
                out = dst / f.relative_to(src)
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, out)


def _sync_loop(src: Path, dst: Path, targets: list[str],
               stop: threading.Event, every: int) -> None:
    while not stop.wait(every):
        try:
            _copy_targets(src, dst, targets)
        except Exception as e:      # 동기화 실패로 학습을 죽이지 않는다
            print(f"[sync] 경고: {e}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--force-resume", action="store_true",
                    help="체크포인트 정체성 경고를 무시하고 강행 (권장하지 않음)")
    args = ap.parse_args()

    cfg = load_config(args.config, args.set)
    R, P, T, A, M, C = (cfg["run"], cfg["paths"], cfg["train"],
                        cfg["augment"], cfg["model"], cfg["colab"])
    fold = R["fold"]
    set_seed(R["seed"], R["deterministic"])

    ds = Path(P["scratch"]) / "dataset" / f"{R['name']}_{fold}"
    data_yaml = ds / "data.yaml"
    if not data_yaml.exists():
        raise SystemExit(f"{data_yaml} 없음 → camtrap.data.prepare 를 먼저 실행하세요.")

    local_run = Path(P["scratch"]) / "runs" / R["name"] / fold
    drive_run = resolve(P["output_root"], f"runs/{R['name']}/{fold}")
    local_run.mkdir(parents=True, exist_ok=True)

    # --- 세션 재시작: Drive의 last.pt 복원 ------------------------------------
    # ── 체크포인트 정체성 검증 ────────────────────────────────────────────
    # 2026-08-07 사고: run.name 이 exp-001 과 같아서 그 산출물(nc=1)을 자기 체크포인트로
    # 오인해 이어받았다. 결과적으로 사전학습 MDv6(nc=3)가 아니라 **오리 편향된 nc=1
    # 가중치**에서 학습이 시작됐고, nc=1→3 변환에서 헤드가 또 재초기화됐다
    # (로그: "Overriding model.yaml nc=1 with nc=3", "Transferred 926/941").
    # → 이어받기 전에 클래스 수와 실험 식별자를 반드시 대조한다.
    n_cls = len(cfg["data"]["classes"])

    def ckpt_info(fp: Path) -> dict:
        """체크포인트에서 nc / 실험명 / epoch 을 읽는다(실패해도 학습은 진행)."""
        try:
            import torch
            ck = torch.load(fp, map_location="cpu", weights_only=False)
        except Exception as e:
            return {"error": str(e)}
        out = {"epoch": ck.get("epoch", -1),
               "has_optimizer": ck.get("optimizer") is not None,
               "train_args": (ck.get("train_args") or {})}
        m = ck.get("model")
        for attr in ("nc",):
            if hasattr(m, attr):
                out["nc"] = getattr(m, attr)
        if "nc" not in out:
            ya = getattr(m, "yaml", None) or {}
            out["nc"] = ya.get("nc")
        out["run_name"] = out["train_args"].get("name")
        out["project"] = out["train_args"].get("project")
        return out

    last_drive = drive_run / "weights" / "last.pt"
    last_local = local_run / "weights" / "last.pt"
    resume_mode = T.get("resume")
    resume = False

    if resume_mode:
        cand = last_local if last_local.exists() else (last_drive if last_drive.exists() else None)
        if cand is not None:
            info = ckpt_info(cand)
            nc_ck = info.get("nc")
            bad = []
            if nc_ck is not None and int(nc_ck) != n_cls:
                bad.append(f"클래스 수 불일치: 체크포인트 nc={nc_ck} vs config {n_cls}")
            if not info.get("has_optimizer"):
                bad.append("optimizer state 없음 → ultralytics 가 이어받지 못하고 "
                           "'새 학습'으로 전환된다(이 가중치에서 출발하게 됨)")
            # ★ 설정 일치 검증 (2026-08-07 사고 2)
            #   ultralytics 는 resume 시 체크포인트의 train_args 를 통째로 복원하고
            #   새로 넘긴 인자를 **전부 무시**한다. 그래서 config 를 고쳐도 반영되지 않는다.
            #   실제 사고: warmup_bias_lr 을 0.1 → 0.0001 로 고쳤는데 resume 이 0.1 을 되살렸다.
            ta = info.get("train_args") or {}
            watch = {"lr0": T.get("lr0"), "lrf": T.get("lrf"),
                     "warmup_epochs": T.get("warmup_epochs"),
                     "warmup_bias_lr": T.get("warmup_bias_lr", 0.0001),
                     "warmup_momentum": T.get("warmup_momentum", 0.9),
                     "epochs": T.get("epochs"), "imgsz": T.get("imgsz"),
                     "batch": T.get("batch"), "freeze": M.get("freeze"),
                     "optimizer": T.get("optimizer"), "mosaic": A.get("mosaic"),
                     "scale": A.get("scale"), "mixup": A.get("mixup")}
            diff = {k: (ta.get(k), v) for k, v in watch.items()
                    if k in ta and v is not None and ta.get(k) != v}
            if diff:
                bad.append("체크포인트가 **다른 설정**으로 만들어졌다 "
                           "(ultralytics 는 resume 시 체크포인트 설정을 우선한다):")
                for k, (old_v, new_v) in diff.items():
                    bad.append(f"    {k}: 체크포인트 {old_v} → config {new_v}  (config 무시됨)")

            if bad and not args.force_resume:
                print("\n" + "!" * 72)
                print("[resume] ⚠️ 이어받기를 중단합니다. 아래 문제가 있습니다:")
                for b in bad:
                    print(f"    · {b}")
                print(f"    · 체크포인트: {cand}")
                print(f"    · 기록된 run.name={info.get('run_name')} / epoch={info.get('epoch')}")
                print("\n  → 해결책:")
                print(f"     ① 이 실험을 처음부터 다시: 아래 두 폴더를 지우고 재실행")
                print(f"         {local_run.parent}")
                print(f"         {drive_run.parent}")
                print(f"     ② 또는 run.name 을 새 이름으로 변경")
                print("     그래도 강행하려면 --force-resume")
                print("!" * 72 + "\n")
                raise SystemExit(1)
            if bad:
                print(f"[resume] ⚠️ --force-resume: 경고를 무시하고 진행합니다: {bad}")
            if not last_local.exists():
                last_local.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(last_drive, last_local)
                print(f"[resume] Drive 체크포인트 복원: {last_drive} "
                      f"(nc={nc_ck}, epoch={info.get('epoch')})")
            resume = True

    weights = last_local if resume else resolve_weights(
        M["name"], resolve(P["data_root"], P["weights_cache"]), M.get("weights"))
    if not resume:
        print(f"[init] 사전학습 가중치에서 시작: {weights}")

    from ultralytics import RTDETR, YOLO
    model = (RTDETR if M["family"].lower() == "rtdetr" else YOLO)(str(weights))

    # 초기 가중치의 클래스 수를 한 번 더 확인한다 (헤드 재초기화 조기 경보)
    try:
        nc0 = getattr(model.model, "nc", None) or (getattr(model.model, "yaml", {}) or {}).get("nc")
        if nc0 is not None and int(nc0) != n_cls:
            print(f"\n⚠️⚠️ 초기 가중치 nc={nc0} 인데 config 는 {n_cls} 클래스입니다.")
            print("   ultralytics 가 **검출 헤드를 재초기화**합니다. 크기 사전확률이 무너집니다.")
            print("   (exp-001 실패의 원인 1. STATUS §11 참조)")
            if not args.force_resume:
                raise SystemExit("   중단합니다. model.name/weights 를 확인하세요. 강행하려면 --force-resume")
    except SystemExit:
        raise
    except Exception:
        pass

    kwargs = dict(
        data=str(data_yaml), project=str(local_run.parent), name=fold, exist_ok=True,
        epochs=T["epochs"], imgsz=T["imgsz"], batch=T["batch"], patience=T["patience"],
        optimizer=T["optimizer"], lr0=T["lr0"], lrf=T["lrf"], cos_lr=T["cos_lr"],
        warmup_epochs=T["warmup_epochs"], weight_decay=T["weight_decay"],
        warmup_bias_lr=T.get("warmup_bias_lr", 0.0001),
        warmup_momentum=T.get("warmup_momentum", 0.9),
        amp=T["amp"], rect=T["rect"], multi_scale=T["multi_scale"],
        cache=T["cache"], workers=T["workers"], save_period=T["save_period"],
        close_mosaic=T["close_mosaic"], seed=R["seed"], deterministic=R["deterministic"],
        single_cls=cfg["data"]["single_cls"], freeze=M["freeze"], resume=resume,
        box=T["box"], cls=T["cls"], dfl=T["dfl"], val=True, plots=cfg["val"]["plots"],
        hsv_h=A["hsv_h"], hsv_s=A["hsv_s"], hsv_v=A["hsv_v"], degrees=A["degrees"],
        translate=A["translate"], scale=A["scale"], shear=A["shear"],
        perspective=A["perspective"], fliplr=A["fliplr"], flipud=A["flipud"],
        mosaic=A["mosaic"], mixup=A["mixup"], copy_paste=A["copy_paste"],
        erasing=A["erasing"],
    )
    if T.get("accumulate"):
        # ultralytics는 accumulate를 직접 받지 않는다. nbs(nominal batch size)로 준다.
        kwargs["nbs"] = T["batch"] * T["accumulate"]

    meta = write_run_meta(cfg, local_run, extra={
        "fold": fold, "weights_init": str(weights), "resume": resume,
        "dataset_hash": dataset_hash(cfg, [resolve(P["data_root"], P["coco_json"])]),
        "split_manifest": str(ds / "split_manifest.json"),
        "train_kwargs": {k: v for k, v in kwargs.items()},
    })
    print(f"[repro] {meta}")

    stop = threading.Event()
    threading.Thread(target=_sync_loop, args=(
        local_run, drive_run, C["sync_targets"], stop,
        C.get("sync_outputs_every_sec", 120)), daemon=True).start()

    t0 = time.time()
    try:
        while True:
            try:
                model.train(**kwargs)
                break
            except TypeError as e:
                bad = str(e).split("'")[-2] if "'" in str(e) else None
                if bad and bad in kwargs:
                    print(f"[compat] 이 ultralytics 버전은 '{bad}' 인자를 받지 않음 → 제거 후 재시도")
                    kwargs.pop(bad)
                    continue
                raise
    finally:
        stop.set()
        time.sleep(1)
        _copy_targets(local_run, drive_run,
                      C["sync_targets"] + ["run_meta.json", "args.yaml", "results.png"])
        if (ds / "split_manifest.json").exists():
            shutil.copy2(ds / "split_manifest.json", drive_run / "split_manifest.json")
        print(f"[done] {(time.time() - t0) / 60:.1f}분 / 산출물 → {drive_run}")


if __name__ == "__main__":
    main()
