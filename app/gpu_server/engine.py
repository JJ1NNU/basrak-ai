"""GPU 작업 본체 — 검출 · 특징값 · kNN(실제는 app.pipeline.RealPipeline 을 그대로 쓴다) + 참조 DB 버전 보관.

참조 DB 버전 = data/versions/<이름>/ 에 dino_emb.npy · dino_label.npy · dino_meta.json · info.json.
「학습」 = 선정한 크롭의 특징값을 기반 버전에 더하고(같은 종 신규 N장당 가장 오래된 1장 제거)
새 이름(v1.0 → v1.1)으로 저장. 적용 = active.txt 가 가리키는 버전을 바꾸고 메모리의 DB 를 교체.
"""
import hashlib, json, re, shutil, threading, time
from collections import Counter
from pathlib import Path

import numpy as np


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


# ------------------------------------------------------------------
# 참조 DB 버전
# ------------------------------------------------------------------
class VersionStore:
    FILES = ("dino_emb.npy", "dino_label.npy", "dino_meta.json")

    def __init__(self, data_dir):
        self.root = Path(data_dir) / "versions"
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()

    def names(self):
        out = [p.name for p in self.root.iterdir() if (p / "info.json").exists()]
        return sorted(out, key=self._key)

    @staticmethod
    def _key(name):
        m = re.match(r"v(\d+)\.(\d+)$", name)
        return (int(m.group(1)), int(m.group(2))) if m else (9999, 0)

    def dir(self, name):
        d = self.root / name
        if not (d / "info.json").exists():
            raise KeyError(name)
        return d

    def info(self, name):
        return json.loads((self.dir(name) / "info.json").read_text(encoding="utf-8"))

    def save_info(self, name, info):
        (self.root / name / "info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1),
                                                     encoding="utf-8")

    def active(self):
        f = self.root / "active.txt"
        if f.exists():
            n = f.read_text(encoding="utf-8").strip()
            if (self.root / n / "info.json").exists():
                return n
        ns = [n for n in self.names() if self.info(n).get("status") != "candidate"]
        return ns[-1] if ns else None

    def set_active(self, name):
        self.dir(name)
        with self.lock:
            prev = self.active()
            (self.root / "active.txt").write_text(name, encoding="utf-8")
            for n in self.names():
                i = self.info(n)
                if n == name:
                    i["status"] = "active"; i["activated_at"] = _now()
                elif i.get("status") == "active":
                    i["status"] = "old"
                self.save_info(n, i)
        return prev

    def load(self, name):
        d = self.dir(name)
        emb = np.load(d / "dino_emb.npy").astype("float32")
        lab = np.load(d / "dino_label.npy")
        meta = json.loads((d / "dino_meta.json").read_text(encoding="utf-8"))
        return emb, lab, meta

    @staticmethod
    def counts(lab, classes):
        c = Counter(int(x) for x in lab.tolist())
        return {classes[i]: c.get(i, 0) for i in range(len(classes))}

    @staticmethod
    def digest(d):
        h = hashlib.sha1()
        for f in VersionStore.FILES:
            with open(Path(d) / f, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
        return h.hexdigest()[:12]

    def ensure_initial(self, src, name):
        """처음 한 번 — 기존 벡터 DB 폴더를 첫 버전(v1.0)으로 복사"""
        if self.names():
            return None
        src = Path(src)
        for f in self.FILES:
            if not (src / f).exists():
                raise FileNotFoundError(f"초기 벡터 DB 파일이 없습니다: {src / f}")
        d = self.root / name
        d.mkdir(parents=True, exist_ok=True)
        for f in self.FILES:
            shutil.copy2(src / f, d / f)
        emb, lab, meta = self.load_raw(d)
        info = {"name": name, "created_at": _now(), "base": None, "source": str(src),
                "added": 0, "removed": 0, "n_total": int(len(lab)),
                "classes": meta["classes"], "per_class": self.counts(lab, meta["classes"]),
                "status": "active", "note": "최초 배포", "eval": None, "digest": self.digest(d)}
        (d / "info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
        (self.root / "active.txt").write_text(name, encoding="utf-8")
        return name

    @staticmethod
    def load_raw(d):
        return (np.load(Path(d) / "dino_emb.npy"), np.load(Path(d) / "dino_label.npy"),
                json.loads((Path(d) / "dino_meta.json").read_text(encoding="utf-8")))

    def next_name(self):
        ks = [self._key(n) for n in self.names() if self._key(n)[0] != 9999]
        if not ks:
            return "v1.0"
        a, b = max(ks)
        return f"v{a}.{b + 1}"

    def create(self, base, add_emb, add_labels, per_old=2, note="", crops=None):
        """기반 버전 + 추가 특징값 → 후보 버전. 반환 (이름, info)"""
        emb, lab, meta = self.load(base)
        classes = list(meta["classes"])
        lab_dtype = lab.dtype
        lab = lab.astype("int64")
        new_classes = []
        for c in add_labels:
            if c not in classes:
                classes.append(c); new_classes.append(c)
        idx = np.array([classes.index(c) for c in add_labels], dtype="int64")
        # 교체 규칙: 같은 종 신규 per_old 장당 가장 오래된(앞 번호) 1장 제거 — 신규 종은 제거 없음
        drop = []
        added_by = Counter(add_labels)
        removed_by = {}
        for c, n in added_by.items():
            if c in new_classes or per_old <= 0:
                continue
            k = n // per_old
            if k <= 0:
                continue
            ci = classes.index(c)
            pos = np.where(lab == ci)[0]
            if len(pos) - k < 1:
                k = max(0, len(pos) - 1)
            drop.extend(pos[:k].tolist()); removed_by[c] = k
        keep = np.ones(len(lab), dtype=bool)
        keep[drop] = False
        emb2 = np.concatenate([emb[keep], add_emb.astype(emb.dtype)], 0)
        lab2 = np.concatenate([lab[keep], idx], 0)
        name = self.next_name()
        d = self.root / name
        d.mkdir(parents=True, exist_ok=True)
        np.save(d / "dino_emb.npy", emb2)
        np.save(d / "dino_label.npy", lab2.astype(lab_dtype if lab_dtype.kind in "iu" and np.iinfo(lab_dtype).max >= len(classes)
                                                  else "int64"))
        meta2 = dict(meta); meta2["classes"] = classes
        meta2["version"] = name; meta2["base"] = base
        (d / "dino_meta.json").write_text(json.dumps(meta2, ensure_ascii=False), encoding="utf-8")
        rd = d / "added"; rd.mkdir(exist_ok=True)
        bd = self.dir(base) / "added"            # 기반 버전에서 학습으로 넣은 장면 그림도 새 번호로 옮긴다
        if bd.exists():
            newpos = np.cumsum(keep) - 1
            for f in bd.glob("*.jpg"):
                try:
                    i = int(f.stem)
                except ValueError:
                    continue
                if i < len(keep) and keep[i]:
                    shutil.copy2(f, rd / f"{int(newpos[i])}.jpg")
        if crops:
            off = int(keep.sum())
            for i, jpg in enumerate(crops):
                if jpg:
                    (rd / f"{off + i}.jpg").write_bytes(jpg)
        before = self.counts(lab, meta["classes"])
        info = {"name": name, "created_at": _now(), "base": base, "note": note,
                "added": int(len(add_labels)), "removed": int(len(drop)),
                "n_total": int(len(lab2)), "classes": classes,
                "per_class": self.counts(lab2, classes),
                "changes": [{"cls": c, "before": before.get(c, 0), "added": added_by.get(c, 0),
                             "removed": removed_by.get(c, 0)} for c in classes
                            if added_by.get(c) or removed_by.get(c)],
                "new_classes": new_classes, "status": "candidate", "eval": None,
                "digest": self.digest(d)}
        self.save_info(name, info)
        return name, info

    def delete(self, name):
        i = self.info(name)
        if i.get("status") == "active":
            raise ValueError("사용 중인 버전은 지울 수 없습니다")
        shutil.rmtree(self.root / name)


# ------------------------------------------------------------------
# 엔진
# ------------------------------------------------------------------
class RealEngine:
    """app.pipeline.RealPipeline 을 그대로 써서 PC 판독과 같은 계산을 한다"""
    name = "real"

    def __init__(self, conf, db_dir):
        from app.pipeline import RealPipeline
        m = conf["models"]
        self.rp = RealPipeline(db_dir, dict(conf["pipeline"]))
        self.device = self.rp.load(m["dino_model_dir"], m["sam_checkpoint"])
        self.tmp = Path(conf["data_dir"]) / "tmp"
        self.tmp.mkdir(parents=True, exist_ok=True)

    def gpu(self):
        try:
            import torch
            if torch.cuda.is_available():
                p = torch.cuda.get_device_properties(0)
                return {"name": p.name, "mem_gb": round(p.total_memory / 2**30, 1),
                        "used_gb": round(torch.cuda.memory_allocated(0) / 2**30, 2)}
        except Exception:
            pass
        return {"name": "CPU", "mem_gb": None}

    def set_db(self, d):
        self.rp.set_db(d)

    @property
    def classes(self):
        return list(self.rp.classes)

    def stage1(self, frames, W, H):
        fd = self.rp._stage1(frames, W, H, self.tmp / f"_t{threading.get_ident()}.jpg")
        return [[{"bx": [int(v) for v in bx], "sc": float(sc),
                  "votes": [[int(k), int(n)] for k, n in vt.items()]} for (bx, sc, vt) in row]
                for row in fd]

    def embed(self, crops):
        e = self.rp._embed(crops)
        return e.cpu().numpy().astype("float32") if e is not None else np.zeros((0, 1), "float32")

    def search(self, emb, k):
        """특징값(n×d) → 참조 DB 에서 가까운 k개 (번호, 유사도)"""
        import torch
        t = torch.from_numpy(emb).to(self.rp.emb_t.device)
        sims = t @ self.rp.emb_t.T
        v, i = torch.topk(sims, min(k, sims.shape[1]), dim=1)
        return i.cpu().numpy(), v.cpu().numpy()

    @property
    def labels(self):
        return self.rp.labels


class MockEngine:
    """시험용 — GPU 없이 같은 모양의 결과. 박스는 화면 가운데 근처, 특징값은 크롭 평균색"""
    name = "mock"

    def __init__(self, conf, db_dir):
        self.set_db(db_dir)
        self.device = "mock"

    def gpu(self):
        return {"name": "MOCK", "mem_gb": None}

    def set_db(self, d):
        emb, lab, meta = VersionStore.load_raw(d)
        self.emb = emb.astype("float32"); self.labels = lab; self._classes = meta["classes"]

    @property
    def classes(self):
        return list(self._classes)

    def _vec(self, img):
        a = np.asarray(img, dtype="float32")
        v = np.array([a[..., c].mean() for c in range(3)] + [a.std(), a.shape[0], a.shape[1]], "float32")
        v = np.resize(v, self.emb.shape[1]) + 1e-3
        return v / np.linalg.norm(v)

    def stage1(self, frames, W, H):
        from PIL import Image
        out = []
        for fi, f in enumerate(frames):
            x1, y1 = int(W * .3), int(H * .35); x2, y2 = int(W * .55), int(H * .7)
            crop = Image.fromarray(f[y1:y2, x1:x2, ::-1])
            idx, _ = self.search(self._vec(crop)[None], 10)
            vt = Counter(int(self.labels[j]) for j in idx[0])
            out.append([{"bx": [x1, y1, x2, y2], "sc": 0.9, "votes": [[k, n] for k, n in vt.items()]}])
        return out

    def embed(self, crops):
        return np.stack([self._vec(c) for c in crops]) if crops else np.zeros((0, self.emb.shape[1]), "float32")

    def search(self, emb, k):
        sims = emb @ self.emb.T
        k = min(k, sims.shape[1])
        i = np.argsort(-sims, axis=1)[:, :k]
        return i, np.take_along_axis(sims, i, 1)


def make_engine(conf, db_dir):
    return MockEngine(conf, db_dir) if conf.get("engine") == "mock" else RealEngine(conf, db_dir)
