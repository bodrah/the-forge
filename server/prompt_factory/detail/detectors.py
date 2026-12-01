"""List and run bbox/segm ultralytics models (max 2)."""
from __future__ import annotations

from pathlib import Path
from typing import Any


def model_roots(cfg: dict) -> list[Path]:
    roots = []
    for r in (cfg.get("paths") or {}).get("model_roots") or []:
        p = Path(r)
        if p.is_dir():
            roots.append(p)
    single = (cfg.get("paths") or {}).get("comfy_models")
    if single:
        p = Path(single)
        if p.is_dir() and p not in roots:
            roots.append(p)
    return roots


def list_detectors(cfg: dict) -> dict[str, list[dict[str, str]]]:
    """Return {bbox: [...], segm: [...]} with name + abs path."""
    detail = cfg.get("detail") or {}
    kinds = detail.get("kinds") or {}
    out: dict[str, list[dict[str, str]]] = {"bbox": [], "segm": []}
    for kind in ("bbox", "segm"):
        folder_rel = (kinds.get(kind) or {}).get("folder") or f"ultralytics/{kind}"
        seen: set[str] = set()
        for root in model_roots(cfg):
            folder = root / folder_rel.replace("/", "\\")
            if not folder.is_dir():
                folder = root / "ultralytics" / kind
            if not folder.is_dir():
                continue
            for pt in sorted(folder.glob("*.pt")):
                if pt.name in seen:
                    continue
                seen.add(pt.name)
                out[kind].append(
                    {
                        "name": pt.name,
                        "kind": kind,
                        "path": str(pt.resolve()),
                    }
                )
        # also scan ultralytics root for loose pt files as bbox
        if kind == "bbox":
            for root in model_roots(cfg):
                u = root / "ultralytics"
                if u.is_dir():
                    for pt in u.glob("*.pt"):
                        if pt.name not in seen:
                            seen.add(pt.name)
                            out["bbox"].append(
                                {"name": pt.name, "kind": "bbox", "path": str(pt.resolve())}
                            )
    return out


def resolve_detailers(
    cfg: dict,
    selected: list[dict[str, str]],
) -> list[dict[str, str]]:
    """
    selected: [{kind, name}, ...] max 2.
    Returns resolved list with paths.
    """
    max_d = int((cfg.get("detail") or {}).get("max_detailers", 2))
    if len(selected) > max_d:
        raise ValueError(f"Max {max_d} detailers at a time (got {len(selected)})")
    catalog = list_detectors(cfg)
    by_key = {}
    for kind, items in catalog.items():
        for it in items:
            by_key[(kind, it["name"])] = it
            by_key[it["name"]] = it
    resolved = []
    for s in selected:
        kind = s.get("kind") or "bbox"
        name = s.get("name") or ""
        it = by_key.get((kind, name)) or by_key.get(name)
        if not it:
            raise ValueError(f"Unknown detailer: {kind}/{name}")
        resolved.append(it)
    return resolved


def detect_boxes(
    image_path: str | Path,
    detailers: list[dict[str, str]],
    *,
    conf: float = 0.35,
    iou: float = 0.45,
    max_det: int = 8,
) -> list[dict[str, Any]]:
    """
    Run up to 2 ultralytics models; return unified box list.
    Each: {x1,y1,x2,y2,conf,label,detailer}
    """
    try:
        from ultralytics import YOLO
    except ImportError as e:
        raise RuntimeError(
            "ultralytics not installed. pip install ultralytics"
        ) from e

    from PIL import Image

    img = Image.open(image_path)
    w, h = img.size
    results: list[dict[str, Any]] = []
    for d in detailers[:2]:
        model = YOLO(d["path"])
        pred = model.predict(
            source=str(image_path),
            conf=conf,
            iou=iou,
            verbose=False,
            max_det=max_det,
        )
        if not pred:
            continue
        r0 = pred[0]
        boxes = getattr(r0, "boxes", None)
        if boxes is None:
            continue
        xyxy = boxes.xyxy.cpu().tolist() if boxes.xyxy is not None else []
        confs = boxes.conf.cpu().tolist() if boxes.conf is not None else []
        for i, box in enumerate(xyxy):
            x1, y1, x2, y2 = box
            results.append(
                {
                    "x1": float(x1),
                    "y1": float(y1),
                    "x2": float(x2),
                    "y2": float(y2),
                    "conf": float(confs[i]) if i < len(confs) else 0.0,
                    "label": d["name"],
                    "detailer": d["name"],
                    "kind": d.get("kind", "bbox"),
                    "image_size": [w, h],
                }
            )
    return results


def boxes_to_mask(image_path: str | Path, boxes: list[dict[str, Any]], inflate: float = 0.08):
    """White regions on black mask for detected boxes (for Comfy inpaint)."""
    from PIL import Image, ImageDraw

    img = Image.open(image_path)
    w, h = img.size
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    for b in boxes:
        x1, y1, x2, y2 = b["x1"], b["y1"], b["x2"], b["y2"]
        bw, bh = x2 - x1, y2 - y1
        x1 = max(0, x1 - bw * inflate)
        y1 = max(0, y1 - bh * inflate)
        x2 = min(w, x2 + bw * inflate)
        y2 = min(h, y2 + bh * inflate)
        draw.rectangle([x1, y1, x2, y2], fill=255)
    return mask
