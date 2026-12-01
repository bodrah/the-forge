-- Prompt Factory schema v1
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

-- ── Model / LoRA / embedding registry ──────────────────────────────────────
CREATE TABLE IF NOT EXISTS assets (
  id              INTEGER PRIMARY KEY,
  kind            TEXT NOT NULL CHECK (kind IN ('lora', 'embedding', 'checkpoint')),
  name            TEXT NOT NULL,
  root_path       TEXT NOT NULL DEFAULT '',  -- e.g. F:\models
  rel_path        TEXT NOT NULL,             -- e.g. loras\illustrious\foo.safetensors
  abs_path        TEXT NOT NULL UNIQUE,      -- unique across F/D/G roots
  comfy_ref       TEXT,                      -- path under loras/ or embeddings/ for tokens
  base_model      TEXT,                    -- illustrious | sdxl | anima | unknown
  file_size       INTEGER NOT NULL DEFAULT 0,
  mtime_ns        INTEGER NOT NULL DEFAULT 0,
  sha256          TEXT,
  default_weight  REAL DEFAULT 0.7,
  nsfw            INTEGER NOT NULL DEFAULT 0,  -- 0=sfw 1=suggestive 2=explicit
  triggers        TEXT DEFAULT '',         -- comma / space tags that activate it
  example_prompt  TEXT DEFAULT '',         -- example positive snippet from metadata/user
  notes           TEXT DEFAULT '',
  active          INTEGER NOT NULL DEFAULT 1,
  user_locked     INTEGER NOT NULL DEFAULT 0,  -- 1 = preserve user metadata on rescan
  is_base_stack   INTEGER NOT NULL DEFAULT 0,  -- 1 = character enhancer; not AI quota
  first_seen      TEXT NOT NULL,
  last_seen       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_assets_kind ON assets(kind);
CREATE INDEX IF NOT EXISTS idx_assets_base ON assets(base_model);
CREATE INDEX IF NOT EXISTS idx_assets_active ON assets(active);

-- Many-to-many: one LoRA can be clothing + style + nsfw, etc.
CREATE TABLE IF NOT EXISTS categories (
  id    INTEGER PRIMARY KEY,
  name  TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS asset_categories (
  asset_id     INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  category_id  INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
  PRIMARY KEY (asset_id, category_id)
);

CREATE INDEX IF NOT EXISTS idx_ac_cat ON asset_categories(category_id);

-- FTS over asset text fields
CREATE VIRTUAL TABLE IF NOT EXISTS assets_fts USING fts5(
  name,
  triggers,
  example_prompt,
  notes,
  base_model,
  content='assets',
  content_rowid='id'
);

-- Keep FTS in sync
CREATE TRIGGER IF NOT EXISTS assets_ai AFTER INSERT ON assets BEGIN
  INSERT INTO assets_fts(rowid, name, triggers, example_prompt, notes, base_model)
  VALUES (new.id, new.name, new.triggers, new.example_prompt, new.notes, new.base_model);
END;
CREATE TRIGGER IF NOT EXISTS assets_ad AFTER DELETE ON assets BEGIN
  INSERT INTO assets_fts(assets_fts, rowid, name, triggers, example_prompt, notes, base_model)
  VALUES ('delete', old.id, old.name, old.triggers, old.example_prompt, old.notes, old.base_model);
END;
CREATE TRIGGER IF NOT EXISTS assets_au AFTER UPDATE ON assets BEGIN
  INSERT INTO assets_fts(assets_fts, rowid, name, triggers, example_prompt, notes, base_model)
  VALUES ('delete', old.id, old.name, old.triggers, old.example_prompt, old.notes, old.base_model);
  INSERT INTO assets_fts(rowid, name, triggers, example_prompt, notes, base_model)
  VALUES (new.id, new.name, new.triggers, new.example_prompt, new.notes, new.base_model);
END;

CREATE TABLE IF NOT EXISTS usage_stats (
  asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  context  TEXT NOT NULL DEFAULT '',
  uses     INTEGER NOT NULL DEFAULT 0,
  wins     INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (asset_id, context)
);

-- ── Danbooru / e621 tags ───────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS tags (
  id          INTEGER PRIMARY KEY,
  tag         TEXT NOT NULL,
  source      TEXT NOT NULL,           -- danbooru | e621
  category    INTEGER DEFAULT 0,
  post_count  INTEGER DEFAULT 0,
  UNIQUE(tag, source)
);

CREATE INDEX IF NOT EXISTS idx_tags_tag ON tags(tag);
CREATE INDEX IF NOT EXISTS idx_tags_count ON tags(post_count DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS tags_fts USING fts5(
  tag,
  source,
  content='tags',
  content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS tags_ai AFTER INSERT ON tags BEGIN
  INSERT INTO tags_fts(rowid, tag, source) VALUES (new.id, new.tag, new.source);
END;
CREATE TRIGGER IF NOT EXISTS tags_ad AFTER DELETE ON tags BEGIN
  INSERT INTO tags_fts(tags_fts, rowid, tag, source)
  VALUES ('delete', old.id, old.tag, old.source);
END;

CREATE TABLE IF NOT EXISTS tag_aliases (
  alias          TEXT NOT NULL,
  canonical_tag  TEXT NOT NULL,
  source         TEXT NOT NULL,
  PRIMARY KEY (alias, source)
);

CREATE TABLE IF NOT EXISTS tag_list_meta (
  source       TEXT PRIMARY KEY,
  file_name    TEXT,
  imported_at  TEXT,
  row_count    INTEGER DEFAULT 0
);

-- ── Runs / lineage ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS runs (
  id            TEXT PRIMARY KEY,
  created_at    TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'open',
  config_json   TEXT
);

CREATE TABLE IF NOT EXISTS character_revisions (
  id            INTEGER PRIMARY KEY,
  run_id        TEXT REFERENCES runs(id),
  revision      INTEGER NOT NULL,
  locked_at     TEXT,
  pack_json     TEXT NOT NULL,
  UNIQUE(run_id, revision)
);

CREATE TABLE IF NOT EXISTS round_jobs (
  id            INTEGER PRIMARY KEY,
  run_id        TEXT NOT NULL REFERENCES runs(id),
  round_num     INTEGER NOT NULL,
  job_id        TEXT NOT NULL,
  seed_base     INTEGER,
  mutable_json  TEXT,
  positive      TEXT,
  negative      TEXT,
  character_revision INTEGER,
  status        TEXT DEFAULT 'pending',
  UNIQUE(run_id, round_num, job_id)
);

CREATE TABLE IF NOT EXISTS images (
  id            INTEGER PRIMARY KEY,
  run_id        TEXT NOT NULL,
  round_num     INTEGER NOT NULL,
  job_id        TEXT NOT NULL,
  seed_index    INTEGER NOT NULL,
  seed          INTEGER,
  path          TEXT NOT NULL,
  format        TEXT DEFAULT 'webp',
  meta_json     TEXT,
  created_at    TEXT NOT NULL,
  UNIQUE(run_id, round_num, job_id, seed_index)
);

CREATE TABLE IF NOT EXISTS app_meta (
  key   TEXT PRIMARY KEY,
  value TEXT
);

INSERT OR IGNORE INTO app_meta(key, value) VALUES ('schema_version', '1');
