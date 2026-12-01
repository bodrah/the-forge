"""Inspect a ComfyUI UI-format workflow for loaders / LoRAs / models."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path


def dump_node(n: dict, indent: int = 0) -> None:
    t = n.get("type")
    pre = "  " * indent
    title = n.get("title")
    nid = n.get("id")
    print(f"{pre}id={nid} type={t} title={title!r}")
    wv = n.get("widgets_values")
    if wv is not None:
        s = json.dumps(wv, ensure_ascii=False)
        if len(s) > 1200:
            s = s[:1200] + "..."
        print(f"{pre}  widgets: {s}")
    props = n.get("properties") or {}
    for k, v in props.items():
        kl = k.lower()
        if (
            k == "Node name for S&R"
            or "model" in kl
            or "lora" in kl
            or "path" in kl
            or "ue_" in kl
        ):
            vs = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
            if len(vs) > 400:
                vs = vs[:400] + "..."
            print(f"{pre}  prop {k}: {vs}")
    for cn in n.get("nodes") or []:
        dump_node(cn, indent + 1)


def interesting(t: str) -> bool:
    return bool(
        re.search(
            r"lora|Lora|GGUF|CLIP|VAE|Unet|Loader|LTX|Text|Dual|Gemma|Qwen|Model",
            t or "",
            re.I,
        )
    )


def main() -> int:
    path = Path(sys.argv[1])
    data = json.loads(path.read_text(encoding="utf-8"))
    print("file", path)
    print("nodes", len(data.get("nodes") or []))
    print("\n=== TOP-LEVEL NODES ===")
    for n in data.get("nodes") or []:
        dump_node(n)

    defs = data.get("definitions") or {}
    print("\n=== DEFINITIONS ===")
    if isinstance(defs, dict):
        for k, v in defs.items():
            print("DEF", k, type(v).__name__)
            if isinstance(v, dict) and "nodes" in v:
                print("  nested", len(v["nodes"]))
                for n in v["nodes"]:
                    if interesting(n.get("type") or ""):
                        dump_node(n, 2)
            elif isinstance(v, list):
                for item in v:
                    if isinstance(item, dict) and interesting(item.get("type") or ""):
                        dump_node(item, 1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
