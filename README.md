<p align="center">
  <img src="assets/banner.svg" alt="Claude Agents" width="100%">
</p>

A Claude Code plugin marketplace bundling specialized subagents for coding, research and legal advice. Install only what each project needs.

---

## Installation

```
/plugin marketplace add P4blo003/claude-agents
/plugin install research-agents@p4blo003-claude-agents
/plugin install legal-agents@p4blo003-claude-agents
```

## Plugins

| Plugin | Status | Contents |
|---|---|---|
| `research-agents` | Available | A coordinator skill and seven research subagents |
| `legal-agents` | Available | A legal advisory team for Spanish law: two skills, six subagents, safety hooks and command-line tools |
| `dev-agents` | In progress — not yet listed in the marketplace | A software development team |

## research-agents

Start or resume a research project with:

```
/research-agents:research-lead [research question]
```

To review an existing project without changing it:

```
/research-agents:research-lead review
```

The session becomes the research coordinator. It sets up a `research/` workspace (brief, decision log, literature, protocols, runs, analyses, manuscript, reviews), delegates the work to the subagents and stops at every decision gate. You are the Principal Investigator: agents propose, only you approve.

| Agent | Role | Model |
|---|---|---|
| `literature-scout` | Searches, verifies and synthesizes literature; keeps a verified BibTeX file | sonnet |
| `methodologist` | Designs the study protocol: hypotheses, data, comparisons, measures, analysis plan | opus |
| `research-software-engineer` | Writes and tests the code: pipelines, baselines, metrics, benchmarks, plotting | sonnet |
| `experiment-engineer` | Checks the code against the protocol, runs it and logs every run | sonnet |
| `data-analyst` | Analyzes results following the approved plan, including null and negative results | sonnet |
| `scientific-writer` | Drafts the manuscript from approved claims, traceable results and verified references | opus |
| `reviewer-2` | Independent, read-only peer review before gates G2–G5 and in review mode | opus |

Decision gates: **G1** brief → **G2** literature → **G3** protocol → **G4** supported claims → **G5** manuscript.

## legal-agents

A legal advisory team for Spanish law — state, regional and EU. It analyzes, reviews contracts, computes deadlines and drafts documents; it never sends, files, signs or contacts anyone. You are the client: agents propose, only you decide and only you act.

> It is not a licensed lawyer and its work is not legal advice. When a matter calls for one (criminal exposure, mandatory representation, high stakes, an imminent deadline, a represented counterparty), the coordinator says so and prepares a dossier for the lawyer.

Open or resume a matter, ask a quick question, or have a document reviewed (for example a contract before signing):

```
/legal-agents:lead-counsel [consulta]
/legal-agents:lead-counsel review <documento>
```

Check whether the law behind your matters has changed (it can be run periodically with `/loop` or `/schedule`):

```
/legal-agents:law-watch [asunto | all]
```

The session becomes the lead counsel. It sets up a `legal/` workspace with one folder per matter (brief, decision log, client documents, facts, authorities, deadlines, analyses, drafts, reviews), delegates the work to the subagents and stops at every decision gate. Agents and work product are written in Spanish.

| Agent | Role | Model |
|---|---|---|
| `case-paralegal` | Facts and evidence from the client's documents, each traced to a document and page; chronology; missing evidence | sonnet |
| `legal-researcher` | Legislation, case law, doctrine and holiday calendars from official sources, in the version in force on each relevant date; detects changes | sonnet |
| `deadline-clerk` | Deadlines computed by the sourced calculator, with a day-by-day trace | sonnet |
| `legal-analyst` | Opinion memos, contract review, options and risks — only from registered facts and authorities | opus |
| `legal-drafter` | Letters, claims, appeals and contracts for the client to send or file | opus |
| `opposing-counsel` | Independent adversarial review before gates G2–G4, as the other side would do it | opus |

Decision gates: **G1** brief → **G2** facts and deadlines → **G3** strategy → **G4** final document. Plus **GR** (review of a document the client brings), **escalation** and **change** (the law or the facts changed).

### Real information, not memory

What the team says about the law must come from an authority registered from an official source. Three components enforce it:

- **`legal-sources`** retrieves the law and builds each registry entry (`authorities/A-NNN.json`) from the official response: title, the version in force on the matter's date, later and pending versions, derogation and annulment, consolidation status, URL, and a hashed text snapshot. Agents only give the identifier and the date.

  | Source | Access |
  |---|---|
  | BOE consolidated legislation (state and regional laws) and the daily BOE | Open-data API |
  | EU law and CJEU case law | CELLAR, the repository behind EUR-Lex (SPARQL for versions and in-force status) |
  | Tribunal Constitucional | HJ case-law system |
  | Regional and provincial bulletins, AEPD, Congreso… | Official pages on an allowlist of hosts |
  | Supreme Court judgments (CENDOJ), DGT binding rulings | Files the client downloads; registered as user-supplied |

- **`legal-deadline`** computes deadlines from regimes where every rule (length, start, non-business days, last-day rule, grace periods) is `{value, src, quote}`: the quote is checked word for word against the authority's snapshot. No legal rule is written in the code. Holidays come from registered calendars by scope (national, regional, local), and nothing is computed for a year or place no calendar covers. When a rule admits two readings, both are computed and the earliest date binds.
- **The citation checker** runs every time a memo or draft is saved: unknown or superseded authorities, quotes that are not in the source, and facts that do not exist are errors.

### Safety hooks

The plugin's hooks act in any project that has `legal/workspace.json`, and always for the legal-agents subagents.

| Hook | What it does |
|---|---|
| Privacy | Stops web searches and fetches that contain ID numbers (DNI, NIE), IBANs, emails, phone numbers or the matter's confidential terms |
| Outbound actions | Sending, publishing or changing anything outside the project (MCP tools such as email, `git push`, uploads…) needs your confirmation; subagents are denied |
| Write scopes | Each agent writes only in its folders; the client's originals and the files the tools generate cannot be edited; subagents may only run their allowed commands |
| Citations | Checks memos and drafts when they are saved |
| Session start | Reminds you of deadlines that are overdue or close, and of authorities that changed or need re-checking |

The pre-tool hook fails closed: if it breaks, the tool call is blocked. The privacy check is a safety net — it catches identifiers and listed terms, not paraphrases. `legal/` comes with a `.gitignore` so that client documents stay out of version control.

### Requirements

- The Claude Code CLI or IDE extension. The plugin ships command-line tools in `bin/`, and claude.ai and Cowork do not install such plugins.
- `python3` 3.9 or newer (the macOS system Python works). Standard library only: nothing to install.
- Optional: `pdftotext` (poppler) to extract text from PDF judgments and bulletins. Without it, PDFs are registered but their quotes cannot be checked automatically.

To avoid a permission prompt for every tool call, you can allow the plugin's commands in `.claude/settings.json`:

```json
{
  "permissions": {
    "allow": ["Bash(legal-sources:*)", "Bash(legal-deadline:*)", "Bash(legal-matter:*)"]
  }
}
```

### Tests

```
python3 -I -m unittest discover -s plugins/legal-agents/tests -t plugins/legal-agents/tests
LEGAL_AGENTS_LIVE=1 python3 -I -m unittest discover -s plugins/legal-agents/tests -t plugins/legal-agents/tests -p 'test_live.py'
```

The first command runs offline against recorded official responses; the second checks the live sources.
