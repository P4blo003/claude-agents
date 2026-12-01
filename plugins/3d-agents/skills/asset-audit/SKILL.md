---
name: asset-audit
description: Re-audit 3d-agents assets against the current art/pipeline.json — one asset or all of them — headless on each asset's newest work file, and report which ones fail, which audits were stale (pipeline changed, newer version not audited) and whether imported originals are intact. Read-only for the assets. Use after changing the pipeline, before a milestone, or periodically with /loop or /schedule.
argument-hint: "[AST-NNN | all]"
disable-model-invocation: true
---

# Asset audit

Re-audit assets of the `art/` workspace against the **current** pipeline. You change nothing in the assets: you measure and report. Fixes go through `/3d-agents:art-director`.

## Steps

1. `art-asset --version` and `art-asset status --json`. If there is no `art/workspace.json`, stop: there is nothing to audit.
2. `art-asset verify` — list any original in `art/source/` that is `modified` or `missing` (exit code 1). That is a finding of its own: the user must decide whether to restore it.
3. Choose the assets: the one given as argument, or every asset whose stage is past `brief` when the argument is `all` or empty.
4. For each asset with at least one work file, run `art-audit run --asset AST-NNN` (headless on the newest version, judged at its stage). Run them one after another: each run starts its own Blender. An asset with no work file is reported as "sin fichero de trabajo". If Blender cannot be found, stop and say how to configure it (`blender_bin` in `art/workspace.json` or `$BLENDER_BIN`).
5. For assets at stage `export` or `done`, also check the delivered export: `art-export show --asset AST-NNN` fails if the exported files changed after the export; compare the manifest's `work_file` with the newest work version (a newer version means the export is stale).

## Report

Write in the user's language. Lead with what needs action:

- **Fallan** — asset · stage · errors (rule ids and counts) · who owns the fix (mesh → modeller/topology-engineer, UVs/textures → surfacing-artist, rig → rigger, clips → animator, export → technical-artist)
- **Exportaciones desactualizadas** — assets whose delivered export is older than the newest version
- **Originales alterados** — from `art-asset verify`
- **Avisos nuevos** — warnings that are not justified in the asset's `BRIEF.md`
- **Correctos** — one line with the ids

If everything passes, say so in one line. Never mark an asset as fixed and never change its stage: that is the art director's job, with the user.
