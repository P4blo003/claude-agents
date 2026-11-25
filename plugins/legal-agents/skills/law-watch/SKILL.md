---
name: law-watch
description: Check every authority registered in the legal/ workspace against its official source — new versions in force, pending reforms (vacatio legis), derogations, annulments, outdated consolidations, corrected texts, new amending norms — recompute open deadlines with the current rules, and report which memos, drafts and deadlines depend on what changed. Proposes 'change' decisions; never rewrites past work. Use periodically (for example with /loop or /schedule) or before relying on older work.
argument-hint: "[slug del asunto | all]"
disable-model-invocation: true
allowed-tools: Bash(legal-sources:*), Bash(legal-deadline:*), Bash(legal-matter:*)
---

# Law watch — are the matters still standing on current law?

You run this check for the client, who decides what to do with its results. You do not rewrite memos, drafts or deadlines: you find what changed, explain it, and propose decisions.

If the client named a matter, check only that one; otherwise check all matters in `legal/`.

## 1. Re-verify the authorities

Run `legal-sources verify --all-matters --record --json` (or `--matter <slug> --record --json`). Exit code 1 means at least one authority changed; 4 means a source was unreachable. For each entry, the `state` tells what happened:

| State | Meaning | What it implies |
|---|---|---|
| `newer_version` | A later wording is in force since after the entry's `as_of` | The old version may still be the applicable one (the `as_of` decides), but ongoing situations, new acts and deadlines may be governed by the new one |
| `pending_vigencia` | A later wording is published but not yet in force | Plan for it: it may apply before the matter ends |
| `new_posterior_ref` | A new norm modifies, derogates or otherwise affects this one | Read what it does |
| `derogated` / `annulled` | No longer in force, or annulled | Memos and drafts that rely on it must be reviewed |
| `text_corrected` | The official text or the version selected for the `as_of` changed | Quotes may no longer match |
| `consolidation_outdated` | The BOE consolidation is not up to date | Check the amending norms and the official bulletin |
| `unreachable` | The source did not answer | Retry later; nothing is known |

## 2. Recompute the deadlines

Run `legal-deadline recheck --all-matters --json` (or `--matter <slug>`). Any `CHANGED` or `ERROR` is urgent: a deadline that moved, or one that can no longer be computed because a rule or a calendar changed. Also run `legal-deadline upcoming`.

## 3. Find what depends on each change

For every changed authority `A-NNN` of a matter, search with Grep, inside that matter:
- the current memos and drafts that cite it (in `analysis/` and `drafts/`; ignore files listed on another file's `Replaces:` line),
- the deadlines that use it (`deadlines/P-*.json`, field `sources`),
- the regimes and calendars that quote it (`deadlines/regimes/`, `deadlines/calendars/`).

## 4. Understand the change

For changes that need reading (`newer_version`, `pending_vigencia`, `new_posterior_ref`, `derogated`, `annulled`), delegate to **legal-agents:legal-researcher**, one brief per matter: which entries changed, what the check reported, and the task — read the new wording or the amending norm, register it with `--as-of` = the date from which it matters, say whether it affects the matter's questions, and write a note. A newer version does **not** make the old entry wrong: never ask to supersede an entry whose `as_of` still decides the applicable version.

## 5. Report and propose

Write `legal/WATCH-<AAAA-MM-DD>.md` (add `-b` if it exists):

```markdown
# Vigilancia normativa — <fecha>
## Resumen                 (qué ha cambiado y qué asuntos afecta, lo urgente primero)
## Plazos                  (recheck: cambiados, con error, próximos)
## Cambios por asunto      (A- · estado · detalle · memos, borradores y plazos que dependen de él)
## Sin cambios             (asuntos y número de autoridades comprobadas)
## Fuentes no disponibles
```

Then, for each affected matter, add a `change` entry to its `DECISIONS.md` with `Status: PROPOSED` (context, what changed, the options — for example: update the memo, recompute and confirm the deadline again, no action because the `as_of` still governs — and your recommendation), and ask the client. Deadline changes go first.

Never edit an approved memo, draft or deadline, the registry or `DEADLINES.md`; never send anything outside the project.
