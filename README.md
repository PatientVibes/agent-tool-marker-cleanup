# agent-tool-marker-cleanup

Three deterministic CLIs for cleaning Marker OCR output before LLM proofreading. They run as a strip pipeline: `strip-marker-artifacts` → `strip-back-matter` → `clean-markdown`.

## Install

```bash
uv tool install --editable D:/agent-tool-marker-cleanup
```

## Usage

```bash
strip-marker-artifacts <input.md> <output.md>
strip-back-matter <input.md> <output.md>
clean-markdown <input.md> <output.md>
```

## Origin

Migrated from `C:/Users/chris/OneDrive/Documents/Reading/tools/{clean_markdown,strip_back_matter,strip_marker_artifacts}.py` (deleted post-migration). See [the migration spec](https://github.com/PatientVibes/ai-agents/blob/master/docs/superpowers/specs/2026-05-09-kindle-pipeline-tool-migration-design.md) for the migration record.
