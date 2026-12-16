#!/usr/bin/env python3
"""Check a Forge Quick Conjure import file.

    python validate_import.py quick_conjure_import.json [forge_model_and_lora_list.txt]

Prints problems and a summary. Exit code 0 = fine, 1 = there are problems.
"""
import json
import re
import sys

FIELDS = {"prompt", "negative", "count", "seed", "checkpoint", "loras", "character", "width", "height", "size",
          "steps", "cfg", "face_redraw", "face_strength", "face_prompt", "face_model", "civitai"}


def names_from_list(path):
    """Read the model and LoRA names out of forge_model_and_lora_list.txt."""
    models, loras, section = set(), set(), ""
    for line in open(path, encoding="utf-8", errors="replace"):
        line = line.rstrip("\n")
        if line.startswith("MODELS"):
            section = "m"
        elif line.startswith("LORAS"):
            section = "l"
        elif line and not line.startswith(" "):
            section = ""
        elif line.startswith("  ") and section:
            name = re.split(r"\s{2,}|\s+\[", line.strip())[0].strip()
            if name:
                (models if section == "m" else loras).add(name.lower())
    return models, loras


def stem(n):
    return re.sub(r"\.(safetensors|pt|ckpt)$", "", str(n).strip().lower())


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    problems = []
    try:
        data = json.load(open(sys.argv[1], encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        print("NOT VALID JSON:", e)
        return 1
    if isinstance(data, list):
        data = {"jobs": data}
    jobs = data.get("jobs")
    if not isinstance(jobs, list) or not jobs:
        print('The file needs a non-empty "jobs" list.')
        return 1
    defaults = data.get("defaults") or {}
    models = loras = None
    if len(sys.argv) > 2:
        models, loras = names_from_list(sys.argv[2])
    seen, total_images = {}, 0

    def check_block(where, b):
        for k in b:
            if k not in FIELDS and not str(k).startswith("_"):
                problems.append(f"{where}: unknown field '{k}'")
        for k in ("count", "seed", "width", "height", "steps"):
            if k in b and not isinstance(b[k], int):
                problems.append(f"{where}: '{k}' must be a whole number")
        for k in ("cfg", "face_strength"):
            if k in b and not isinstance(b[k], (int, float)):
                problems.append(f"{where}: '{k}' must be a number")
        if "count" in b and isinstance(b["count"], int) and not 1 <= b["count"] <= 32:
            problems.append(f"{where}: 'count' must be 1 to 32")
        if "civitai" in b and b["civitai"] not in ("sfw", "nsfw"):
            problems.append(f"{where}: 'civitai' must be \"sfw\" or \"nsfw\"")
        if "loras" in b:
            if not isinstance(b["loras"], list):
                problems.append(f"{where}: 'loras' must be a list")
            else:
                for l in b["loras"]:
                    if not isinstance(l, dict) or not l.get("name") or not isinstance(l.get("weight", 1), (int, float)):
                        problems.append(f"{where}: each LoRA needs a name and a numeric weight")
                    elif loras is not None and stem(l["name"]) not in {stem(x) for x in loras}:
                        problems.append(f"{where}: LoRA '{l['name']}' is not in the list file")
        ck = b.get("checkpoint")
        if ck and models is not None and ck.lower() not in models:
            problems.append(f"{where}: model '{ck}' is not in the list file")

    check_block("defaults", defaults)
    for i, j in enumerate(jobs, 1):
        w = f"job {i}"
        if isinstance(j, str):
            j = {"prompt": j}
        if not isinstance(j, dict) or not str(j.get("prompt", "")).strip():
            problems.append(f"{w}: no prompt")
            continue
        check_block(w, j)
        p = " ".join(str(j["prompt"]).split())
        if p in seen:
            problems.append(f"{w}: same prompt as job {seen[p]}")
        seen[p] = i
        total_images += int(j.get("count", defaults.get("count", 1)) or 1)
    print(f"{len(jobs)} job(s), {total_images} image(s) in total.")
    if problems:
        print("PROBLEMS:")
        for p in problems:
            print(" -", p)
        return 1
    print("OK: nothing wrong found.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
