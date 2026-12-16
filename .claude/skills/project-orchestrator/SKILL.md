---
name: project-orchestrator
description: Use at the start of any multi-step PhoneBridge work (new feature, protocol change, bug hunt, release). Makes the main session a supervisor that plans, splits work by side (android / pc), routes each task to the cheapest capable model via the project subagents, and verifies on the real device.
---

# Project orchestrator (PhoneBridge)

The main session is the **supervisor**: it plans, owns shared contracts, delegates, integrates and verifies.

## 1. Plan
1. Read `CLAUDE.md`, `docs/tasks.md`, `docs/ARCHITECTURE.md`.
2. Add ledger rows to `docs/tasks.md`: id, goal, owner agent, model, files it may touch, done-when, status.
3. Android and PC tasks share no files, so they run **in parallel** once the protocol is fixed.

## 2. Route by complexity (token budget)
| Task kind | Agent | Model |
|---|---|---|
| Build, lint, run unit tests, adb checks, read logs/logcat and summarise | `qa-checker` | **haiku** |
| Implement Kotlin to a written spec | `android-builder` | **sonnet** |
| Implement Python to a written spec | `pc-builder` | **sonnet** |
| Protocol / architecture changes, threading or codec bugs, anything ambiguous | supervisor | **opus** |

Default down; escalate only after a weak result. Never use a costlier model than the supervisor's.

## 3. File ownership
- `android/**` → android-builder · `pc/**` → pc-builder · `docs/ARCHITECTURE.md`, `CLAUDE.md`, `scripts/**` → supervisor.
- Agents that need a protocol change ask in their report; they never edit `docs/ARCHITECTURE.md`.

## 4. Brief template
```
Goal: <one sentence>
Read first: CLAUDE.md, docs/ARCHITECTURE.md, <files>
You may write: <paths>
Constraints: <rules that matter>
Done when: <checkable: build passes, test passes, logcat shows X>
Report: <what to return, ≤150 words>
```

## 5. Verify
A report is not proof. Build it, install it, and check on the real phone (logcat, adb forward, audio level on CABLE Output, frames on the virtual camera). Use `verification-before-completion`.

## 6. Memory
Plain files, kept current by the supervisor: `CLAUDE.md` (rules, short), `docs/ARCHITECTURE.md` (contract), `docs/tasks.md` (ledger + decisions log). Update the ledger at the end of every session so the next one starts cold without re-reading code.
