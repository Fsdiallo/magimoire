---
type: Decision
title: "D-006 — Asynchronous Generator Model Streaming Protocol"
description: "Decision D-006: Asynchronous Generator Model Streaming Protocol"
resource: /references/decisions-adr.md
tags: [decision, d-006, asynchronous-generator-model-streaming-protocol]
generated: { by: "tool:adr-cli onboarding", at: "2026-11-07T00:00:00Z" }
sources:
  - id: decisions-adr
    resource: /references/decisions-adr.md
    title: Decision records (docs/adr/)
x-magitech-decision-id: "D-006"
x-magitech-decision-status: "accepted"
x-magitech-date: "2026-11-07"
x-magitech-revisit-when: "Not recorded in the original decision."
verified: []
---

Date: 2026-11-07
Status: accepted

## Context

Streaming token deltas from language models can be implemented via observer callbacks, asynchronous queues, or asynchronous generators. Observers often invert control flow and complicate error propagation, while queue-based approaches introduce synchronization overhead and lifecycle management burdens.

## Decision

We define the model streaming protocol using native Python asynchronous generators:
1. In the `LLMProvider` protocol, streaming is declared as `def stream(self, request: ModelRequest, ...) -> AsyncIterator[ModelChunk]` (returning an asynchronous iterator rather than an awaitable coroutine returning an iterator).
2. The core `LLMService` wraps streaming through the Animas waterfall event `llm/stream`, allowing guardrails to inspect or modify chunk streams on the fly.
3. `AgentLoopService.stream_turn(...)` consumes the generator via `async for chunk in ...`, yielding incremental token deltas, reasoning chunks, and tool lifecycle events directly to the caller.

## Consequences

- Callers consume streams with standard, idiomatic Python `async for` loops.
- Static type checkers (`mypy`) cleanly recognize the protocol method as returning an `AsyncIterator` without ambiguous coroutine wrapping errors.
- Cancellation and backpressure are naturally handled when the consumer breaks or exits the async loop.

[^decisions-adr]: Decision record (docs/adr/0006-asynchronous-generator-model-streaming-protocol.md), D-006
