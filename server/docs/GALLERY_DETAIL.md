# Gallery + Detail (Ultralytics)

## Tabs

| Tab | Role |
|-----|------|
| **Gallery** | Browse generates + `detailed/` library; **multi-select**; actions below |
| **Detail** | Separate op: ≤2 detectors (bbox/segm), run into **temp**, Accept / Reject / Re-run |

Generate does **not** auto-detail.

---

## Gallery naming scheme

Final display / library filenames (and preferred export names):

```text
{CharacterName}_{Category}_{Setting}.webp
```

| Segment | Source | Example |
|---------|--------|---------|
| **CharacterName** | Character pack display name / slug (editable with character) | `ShySubordinate` |
| **Category** | SFW or NSFW (from job `nsfw_level` / policy) | `SFW` or `NSFW` |
| **Setting** | Mutable setting, sanitized for filesystem | `DimLuxuryOfficeAtNight` |

**Examples**

```text
ShySubordinate_SFW_DimLuxuryOfficeAtNight.webp
ShySubordinate_NSFW_HotelSuite.webp
```

### Sanitization rules

- Spaces → remove or PascalCase / underscores (pick one; default **PascalCase** for Setting)
- Strip characters: `<>:"/\|?*` and control chars
- Collapse repeats; max length cap (e.g. 80 chars per segment)
- If collision in same folder: append `_2`, `_3`, … or seed suffix `_s1000`

### Where the name applies

| Location | Naming |
|----------|--------|
| Round working files (internal) | May keep `r00/j01/00.webp` for resume stability |
| **Gallery display label** | Always show `Character_Category_Setting` |
| **`detailed/` library on Accept** | Save as `CharacterName_Category_Setting.webp` |
| Optional “export / promote to library” from generate | Rename copy to scheme when leaving round folder |

Internal job/seed keys stay in sidecar JSON (`job_id`, `seed`, `library_key`) so Detail/resume do not depend on pretty names alone.

### Sidecar JSON (same stem)

```text
ShySubordinate_SFW_DimLuxuryOfficeAtNight.webp
ShySubordinate_SFW_DimLuxuryOfficeAtNight.json
```

---

## Gallery multi-select & actions

**Multi-select:** yes — click, Ctrl/Cmd-click, Shift-range, Select all in view / clear.

With **one or more** images selected, toolbar actions:

| Action | Behavior |
|--------|----------|
| **Send to Detailer** | Pass selection into Detail tab as sources; open Detail |
| **Delete** | Confirm, then delete selected **gallery files** (webp + matching json). Does **not** cascade-delete unrelated temps unless those temps belong only to that item. |

### Delete rules

| Selection source | Delete removes |
|------------------|----------------|
| Generated (`rXX/jYY/…`) | Those generate webp/json (and any **orphan temp** for that key) |
| Detailed library (`detailed/…`) | Those library webp/json only |
| Temp preview in Detail | Prefer Reject (temp only); Gallery Delete does not target other images’ sources |

Never auto-delete a **source** because a **temp** was rejected (temp cleanup is Reject/Re-run only).

---

## Detectors

- **bbox** — `ultralytics/bbox`
- **segm** — `ultralytics/segm`
- Any mix, **max 2 detailers at a time** (`detail.max_detailers`)

---

## File lifecycle (authoritative)

```text
SOURCE (never deleted by Detail)
  ├─ original:  outputs/<run>/rXX/jYY/ii.webp
  └─ or library: outputs/<run>/detailed/{key}.webp   (after a prior Accept)

        │  Run detail
        ▼
TEMP only (working copy)
  outputs/<run>/detailed_tmp/{key}__{pass}.webp
  (+ optional .json sidecar)

        ├─ Accept  → write/replace detailed/{key}.webp  then DELETE temp
        ├─ Reject  → DELETE temp only  (source untouched)
        └─ Re-run  → DELETE temp only  then new Run detail → new temp
```

### Directories

```text
outputs/<run_id>/
  r00/j01/00.webp              # generate (internal id; Gallery shows pretty name)
  detailed/                    # ACCEPTED library (pretty names)
    ShySubordinate_SFW_DimLuxuryOfficeAtNight.webp
    ShySubordinate_SFW_DimLuxuryOfficeAtNight.json
  detailed_tmp/                # TEMP until Accept / Reject / Re-run
    ShySubordinate_SFW_DimLuxuryOfficeAtNight__p01.webp
```

If `use_system_temp: true`, temp files go under the OS temp dir with a run-scoped prefix; cleanup rules are the same.

### Rules

| Action | Temp | `detailed/` library | Source (generate or prior detailed) |
|--------|------|---------------------|-------------------------------------|
| **Run** | create new temp result | unchanged | unchanged |
| **Accept** | **deleted** after promote | create or **replace** `{key}.webp` | unchanged |
| **Reject** | **deleted** | unchanged | **never deleted** |
| **Re-run** | **deleted**, then new temp written | unchanged until a later Accept | **never deleted** |

- Nothing is written into `detailed/` until **Accept**.
- Reject / re-run must **not** delete or modify the source image.
- Further detailing uses the current **`detailed/{key}.webp`** as source when refining an already-accepted image; originals under `rXX/` remain available as an alternate source if the user re-selects them from Gallery.

### Accept / replace

```text
pretty = f"{CharacterName}_{Category}_{Setting}"   # sanitized
# internal id retained in JSON: job_id, seed_index, run_id, round

temp    = detailed_tmp/{pretty}__p{pass}.webp
library = detailed/{pretty}.webp

on Accept:
  copy temp → library  (replace if exists and replace_on_accept)
  update detailed/{pretty}.json history
  delete temp (+ temp sidecar)

on Reject or before Re-run:
  delete temp (+ temp sidecar)
  do not touch library or source
```

### History (`detailed/{pretty}.json`)

```json
{
  "display_name": "ShySubordinate_SFW_DimLuxuryOfficeAtNight",
  "character_name": "ShySubordinate",
  "category": "SFW",
  "setting": "DimLuxuryOfficeAtNight",
  "job_id": "j01",
  "seed_index": 0,
  "source_original": "r00/j01/00.webp",
  "passes": [
    {
      "pass": 1,
      "detectors": ["segm:face_yolov8m.pt", "segm:Eyes.pt"],
      "denoise": 0.35,
      "accepted_at": "...",
      "parent": "r00/j01/00.webp"
    },
    {
      "pass": 2,
      "detectors": ["segm:Eyes.pt"],
      "denoise": 0.25,
      "accepted_at": "...",
      "parent": "detailed/ShySubordinate_SFW_DimLuxuryOfficeAtNight.webp"
    }
  ]
}
```

---

## UI (Detail tab)

1. Selection thumbnails + which **source** path is active  
2. Up to **2** detailer slots (bbox | segm + model)  
3. Detect preview (optional)  
4. **Run** → result appears from **temp** (compare vs source)  
5. **Accept** → library; **Reject** → drop temp; **Re-run** → drop temp and run again  

---

## Non-goals (v1)

- Auto-detail after generate  
- More than 2 detailers  
- Writing to `detailed/` without Accept  
- Deleting generate sources or library files on Reject/Re-run  
