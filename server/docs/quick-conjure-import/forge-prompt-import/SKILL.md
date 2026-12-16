---
name: forge-prompt-import
description: Convert a filled-in prompt-batch template, or any messy list of image prompts, into the strict JSON import file for The Forge Quick Conjure tab. Use whenever the user wants to turn many prompts into a Forge import file, mentions the Quick Conjure import, a "prompt batch", "prompt template", "import file", or hands over a template.txt / template.json plus prompts to convert. Each prompt becomes its own job with its own model, LoRAs, character folder, size, steps, CFG and seed.
---

# Forge Prompt Import

You turn the user's prompts into ONE import file that The Forge reads on the **Quick Conjure** tab
("📥 Import prompts from a file"). The Forge queues **every prompt as its own job**. Never merge prompts into one.

## What you receive

1. The prompts. Either the user's filled-in `template.txt` / `template.json`, or a plain list (pasted text, a doc,
   a spreadsheet, a CSV). They may be in any order and format.
2. Optionally `forge_model_and_lora_list.txt`: the exact model names, LoRA names, character folders, resolution
   presets and the page's current settings, downloaded from the Forge. **When it is present, every name you write
   must be copied from it exactly.**
3. Optionally the user's instructions for shared settings ("use the goth LoRA at 0.8 for all of them").

## What you produce

One JSON file, `quick_conjure_import.json`, and nothing else inside it (no comments, no markdown fences).
Show the file in a single code block, or write it as a file if you can. Then give the short report described below.

```json
{
  "defaults": { ...values shared by (nearly) every prompt... },
  "jobs": [
    { "prompt": "the full prompt text" },
    { "prompt": "another prompt", "count": 3, "seed": 12345, "loras": [ { "name": "x", "weight": 0.7 } ] }
  ]
}
```

`defaults` is optional. A job only lists a field when it **differs** from `defaults`. A field missing from both
uses whatever is set on the Forge page, so leave out anything the user did not tell you.

## Fields (all optional except `prompt`)

| Field | Meaning | Rules |
|---|---|---|
| `prompt` | The positive prompt. **Required** in every job. | Copy it **verbatim**. Never rewrite, shorten, fix, "improve" or translate it. Join soft line breaks into one line. |
| `negative` | Negative prompt. | Text. Put it in `defaults` when shared. |
| `count` | Images made from this prompt. | Whole number 1 to 32. |
| `seed` | Fixed seed. | Whole number. Leave out for random. |
| `checkpoint` | Model file name. | Exact file name incl. `.safetensors` from the model list. |
| `loras` | LoRAs for this prompt. | List of `{ "name": "...", "weight": 0.8 }`. Name exactly as in the LoRA list (with or without `.safetensors`). Weight is a number, usually 0.5 to 1.0; use `1` when the user gave none. `[]` means **no LoRA**, even when `defaults` has some. |
| `character` | Character folder the pictures are saved in. | Text. `""` means today's date folder. |
| `width`, `height` | Pixels. | Multiples of 64. Or use `size` instead. |
| `size` | `"832x1216"` style. | Same as width/height. |
| `steps` | Sampler steps. | Whole number. |
| `cfg` | CFG scale. | Number. Krea 2 models usually want `1`; most others `4`. |
| `face_redraw` | Repaint faces afterwards. | `true` / `false`. |
| `face_strength` | How hard the repaint pushes. | 0.05 to 1. |
| `face_prompt` | Prompt for the face repaint. | Text. |
| `face_model` | Different model for the face repaint. | Exact file name. |
| `civitai` | How this job is paid when the CivitAI box makes it. | `"sfw"` = blue and green Buzz. CivitAI hides a picture that it rates as adult. `"nsfw"` = yellow Buzz, nothing is hidden. Write it only when the user says SFW, NSFW, blue or yellow Buzz (for some prompts or for all). Left out: the CivitAI SFW / NSFW choice on the Quick Conjure page. The other boxes ignore it, and it never goes into the prompt. |

## How to convert (do these in order)

1. **Count the prompts** in the source before you start. You will check this number at the end.
2. **Find the shared values.** If most prompts share a model, LoRA, character, size, negative or count, put them
   in `defaults`. Do not repeat shared values on every job.
3. **Write one job per prompt**, in the source order. One prompt is one job, even when the user wants several
   images of it: use `count`, never duplicate the job.
4. **Names.** Match every checkpoint, LoRA and character name to the list file. If a name is close but not exact
   (case, spaces, a missing version), use the exact spelling from the list. If nothing in the list matches, **do not
   invent one**: keep the user's spelling, and flag it in the report.
5. **Keep it honest.** Do not add LoRAs, models or settings the user did not ask for. Do not change prompt text.
6. **Validate** (see below), then report.

## Validate before you answer

If you can run code, run `validate_import.py` (in this folder) on the file:
`python validate_import.py quick_conjure_import.json forge_model_and_lora_list.txt`
Otherwise check by hand:

- The file is valid JSON, with `jobs` as a list.
- Every job has a non-empty `prompt`.
- The number of jobs equals the prompt count from step 1.
- `count` is 1 to 32; `weight`, `cfg`, `steps`, `seed`, `width`, `height` are numbers.
- `civitai` is `"sfw"` or `"nsfw"`, or it is not there.
- Every checkpoint and LoRA name is in the list file (when you have it).
- No two jobs have the same `prompt` unless the user asked for repeats.

## The report (keep it short)

After the file, write four lines:

- `Jobs: N` (and total images = the sum of each job's `count`, using the default count for the rest).
- `Shared (defaults): ...` in plain words.
- `Per-prompt differences: ...` or "none".
- `Check these: ...` any name that was not in the list, any prompt you could not read, anything you had to guess.
  If there is nothing, write `Check these: nothing`.

## If the source is unclear

Ask **one** short question only when a missing answer would change many jobs (for example: which LoRA for all of
them). Otherwise make the safest choice (leave the field out), and say so in `Check these`.

## Files in this folder

- `template.json`: the full import file with every field, to copy from.
- `template.txt`: the same, as a plain text file the user can fill in by hand. The Forge reads this format too.
- `validate_import.py`: the checker.
