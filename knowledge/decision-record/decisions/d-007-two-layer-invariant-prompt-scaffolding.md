---
type: Decision
title: "D-007 — Two-Layer Invariant Prompt Scaffolding"
description: "Decision D-007: Two-Layer Invariant Prompt Scaffolding"
resource: /references/decisions-adr.md
tags: [decision, d-007, two-layer-invariant-prompt-scaffolding]
generated: { by: "tool:adr-cli onboarding", at: "2026-11-07T00:00:00Z" }
sources:
  - id: decisions-adr
    resource: /references/decisions-adr.md
    title: Decision records (docs/adr/)
x-magitech-decision-id: "D-007"
x-magitech-decision-status: "accepted"
x-magitech-date: "2026-11-07"
x-magitech-revisit-when: "Not recorded in the original decision."
verified: []
---

Date: 2026-11-07
Status: accepted

## Context

In complex agent environments, prompt templates often conflate static behavioral personas with dynamic runtime facts (such as active tools, host environment metadata, shell syntax rules, and project context). Hardcoding dynamic tool definitions or environment parameters into static markdown files leads to prompt drift, tool hallucinations when capabilities change, and friction during autonomous agent adaptation.

## Decision

We establish the **Two-Layer Invariant Scaffolding Pattern** anchored by `SystemPromptService` (`ctx.system_prompt`):

These are prompt-scaffolding layers, distinct from the four-tier config-layer resolution (ADR 0010) and the composition overlay chain; they share only the word "layer".
1. **Layer 1 (Persona & Static Guidelines)**: Defined in plain markdown files (e.g. `SYSTEM.md`, `GUIDELINES.md`) or caller configuration. Layer 1 focuses strictly on domain persona, conversational style, and role invariants, remaining completely free of hardcoded tool catalogs or runtime environment details.
2. **Layer 2 (Dynamic Invariant Scaffolding)**: Rendered dynamically at prompt compile time by `ctx.system_prompt.build()`:
   - `Active Tools`: Rendered automatically from the currently registered tools in `ctx.tools.list_tools()`.
   - `Environment`: Platform OS, machine architecture, working directory, and current UTC timestamp.
   - `Project Context`: Dynamically discovered and injected from project and workspace `AGENTS.md` steering files.
   - `Skills & Guidelines`: Summaries of discoverable skills and operational rules.
3. Components and services contribute sections to Layer 2 dynamically using `ctx.system_prompt.add_section(title, content) -> Disposer`.

## Consequences

- Persona files remain clean, portable, and decoupled from runtime toolsets or host platforms.
- Tool registrations, skill discoveries, and environment changes automatically reflect in prompt compilation with zero manual prompt synchronization.
- System prompt assembly remains modular and observable.

[^decisions-adr]: Decision record (docs/adr/0007-two-layer-invariant-prompt-scaffolding.md), D-007
