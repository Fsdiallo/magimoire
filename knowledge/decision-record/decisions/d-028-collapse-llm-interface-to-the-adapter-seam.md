---
type: Decision
title: "D-028 — Collapse the LLM interface to the adapter seam"
description: "Decision D-028: Collapse the LLM interface to the adapter seam"
resource: /references/decisions-adr.md
tags: [decision, d-028, collapse-llm-interface-to-the-adapter-seam]
generated: { by: "tool:adr-cli", at: "2026-12-14T00:00:00Z" }
sources:
  - id: decisions-adr
    resource: /references/decisions-adr.md
    title: Decision records (docs/adr/)
x-magitech-decision-id: "D-028"
x-magitech-decision-status: "Accepted (2026-12-14); follows ADR 0024"
x-magitech-date: "2026-12-14"
x-magitech-revisit-when: "A second adapter shape genuinely varies across the seam, or a downstream host needs a non-streaming call that the shared title execution cannot serve."
verified: []
---

LLMService carried two model interfaces at once: the adapter registry (LlmAdapter, prepare_call, stream(GenerateOptions)) used by the turn loop, and a legacy provider layer (LLMProvider, MockLLMProvider, register_provider, call, legacy stream overloads) retained until downstream loops migrate. The turn loop had already migrated (ReactLoopAgent uses prepare_call/stream), leaving the legacy layer with five live call sites: the two session-title providers (llm.call), the CLI mock fallback (three registration sites), and test helpers. The interface also exposed camelCase Python aliases (92 assignments repo-wide) and retry policy travelled as an untyped dict resolved in three places. The reference (dsh pin 4b399c39) has no legacy layer and no llm.call: auxiliary one-shot calls (session-title-llm executeSessionTitleLlm) use ctx.llm.prepareCall and assemble call.stream(options) with a block assembler in one shared execution module used by both title providers.

## Decision

Delete the legacy provider layer: LLMProvider, MockLLMProvider, legacy NoProviderError, register_provider/get_provider/set_active_provider/active_provider/providers, LLMService.call, the llm/call waterfall, legacy stream overloads, and camelCase adapter-hook fallbacks. LLMService.stream takes GenerateOptions only. MockLlmAdapter becomes the single mock, gaining the deterministic queue (queue_response, call_history). Session-title providers stop calling llm.call; a shared title-execution module (magimoire.session.title_llm) mirrors dsh session-title-llm: prepare_call plus stream assembly via BlockAssembler, one place owning route/deadline/assembly for both providers. Delete all camelCase Python attribute aliases repo-wide; camelCase wire dict keys unchanged (ADR 0025 parity surface). Retry policy becomes one typed RetryPolicy from the single resolver in llm/retry_policy; the flattened wire dict shape is preserved via to_wire() at serialization edges. Model-listing consolidation across conduit modules is deferred to a follow-up.

## Why

Keeping both interfaces was rejected: the turn loop already migrated, so the legacy layer is pure interface width with five callers. Adding LLMService.complete() over the legacy layer was rejected: the reference has no call/complete; shared title execution over prepare_call+stream mirrors dsh exactly and keeps adapters single-method. Keeping camelCase aliases was rejected: zero src callers and ADR 0024 precedent (pre-1.0, no compatibility fallbacks). Keeping the dict retry policy was rejected: three resolvers and untyped travel into llm/retry leaked keys to every caller; typed RetryPolicy with to_wire() confines the dict to edges.

## Consequences

Intentional pre-1.0 API break: Python callers of deleted names migrate to the adapter interface. llm/call waterfall listeners lose their seam; llm/stream is the only model-call seam. Title request logging (session/title-llm-request events) is unchanged in shape.

## Revisit when

A second adapter shape genuinely varies across the seam, or a downstream host needs a non-streaming call that the shared title execution cannot serve.

[^decisions-adr]: Decision record (docs/adr/0028-collapse-llm-interface-to-the-adapter-seam.md), D-028
