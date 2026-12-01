# Tests

Run them from the project root:

```bat
python -m pytest
```

A green run takes well under a second. Run it before restarting Forge after a
change, and before cutting a release.

If pytest is missing:

```bat
python -m pip install pytest
```

## What is covered

- **`test_layout.py`** — where a render lands on disk. Character folder names,
  the case-insensitive match that stops `Tom` and `toM` becoming two folders,
  and telling a day folder apart from a legacy per-run folder.
- **`test_gallery_move.py`** — filing pictures under a character from the
  gallery. The important rule is that a picture moves to the folder for the day
  it was **made**, not the day it was moved; there is a test for each source of
  that date, and one for a batch that splits across three days.

## What is deliberately NOT covered

There are no tests that call the running API. Quick Conjure and the queue
endpoints enqueue real work and write into `data/`, so a careless test could
put jobs on a real GPU or damage a working install. Testing those safely needs
the queue and the render worker to be injectable, which they are not yet.

Until then, treat anything touching `/api/quickgen`, `/api/video/queue` or the
runner as manually tested — and be more careful when changing it.

## Rules for new tests

- Never read or write the real `outputs/`, `config.yaml`, or `data/`. Use the
  `outputs`, `cfg` and `make_image` fixtures from `conftest.py`; they build a
  throwaway tree per test.
- Test the rule, not the implementation. `test_sidecar_created_at_wins` should
  survive a rewrite of how the date is looked up.
- Name the test after the behaviour that would break, so a failure reads as a
  sentence.
