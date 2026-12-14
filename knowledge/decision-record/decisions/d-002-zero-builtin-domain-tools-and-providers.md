---
type: Decision
title: "D-002 — Zero Built-in Domain Tools and Providers in Core Runtime"
description: "Decision D-002: Zero Built-in Domain Tools and Providers in Core Runtime"
resource: /references/decisions-adr.md
tags: [decision, d-002, zero-builtin-domain-tools-and-providers]
generated: { by: "tool:adr-cli onboarding", at: "2026-11-07T00:00:00Z" }
sources:
  - id: decisions-adr
    resource: /references/decisions-adr.md
    title: Decision records (docs/adr/)
x-magitech-decision-id: "D-002"
x-magitech-decision-status: "**superseded** by [ADR 0022](0022-supersede-zero-builtin-domain-tools-base-bundle-in-harness.md)"
x-magitech-date: "2026-11-07"
x-magitech-revisit-when: "Not recorded in the original decision."
verified: []
---

Date: 2026-11-07
Status: **superseded** by [ADR 0022](0022-supersede-zero-builtin-domain-tools-base-bundle-in-harness.md)
(2026-11-25). This body is preserved as history; ADR 0012 amended it earlier and is
itself broadened by ADR 0022.

## Context

Many agent harnesses bundle built-in domain tools (e.g. filesystem manipulators, bash execution) and concrete LLM client SDKs directly into the core engine. This introduces unwanted dependencies, complicates hermetic testing, causes tight coupling to specific APIs, and prevents replacing or customizing foundational capabilities.

## Decision

We enforce the principle "Everything is a Component":
1. `magitech-harness` contains zero built-in domain tools and zero built-in model providers.
2. Services such as `LocalShellService` (`ctx.shell`) act strictly as internal execution infrastructure for components, and never register themselves as tools onto `ctx.tools`.
3. All domain tools (`fs-tool`, `bash-tool`), guardrails (`truncation-guard`, `compaction-guard`), and model providers (`openrouter-provider`, `pollinations-provider`) reside exclusively in the `mth-components` marketplace repository.

**Current guard ownership (see the [guard-ownership table](../architecture.md#guard-ownership)):** the approval, repeat-reminder, and timeout guards are native rows in `profiles/base.yaml`; `truncation-guard`, `compaction-guard`, and `workspace-trust-gate` remain marketplace components.
4. The core harness defines only the service protocols (`LLMProvider`, `ToolDefinition`, `ToolService`, `LLMService`).

## Consequences

- The core runtime engine is lightweight, decoupled, and has minimal external dependencies.
- Tools and model providers can be versioned, tested, and upgraded independently in the marketplace without modifying the engine.
- Out of the box, the engine requires at least one model provider component to execute turns.

[^decisions-adr]: Decision record (docs/adr/0002-zero-builtin-domain-tools-and-providers.md), D-002
