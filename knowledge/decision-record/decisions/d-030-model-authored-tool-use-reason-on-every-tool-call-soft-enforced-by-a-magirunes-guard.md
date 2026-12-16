---
type: Decision
title: "D-030 — Model-authored tool_use_reason on every tool call, soft-enforced by a magirunes guard"
description: "Decision D-030: Model-authored tool_use_reason on every tool call, soft-enforced by a magirunes guard"
resource: /references/decisions-adr.md
tags: [decision, d-030, model-authored-tool-use-reason-on-every-tool-call-soft-enforced-by-a-magirunes-guard]
generated: { by: "tool:adr-cli", at: "2026-12-16T00:00:00Z" }
sources:
  - id: decisions-adr
    resource: /references/decisions-adr.md
    title: Decision records (docs/adr/)
x-magitech-decision-id: "D-030"
x-magitech-decision-status: "Accepted (2026-12-16); supersedes D-026 points 1, 3 and 5"
x-magitech-date: "2026-12-16"
x-magitech-revisit-when: "Logged toolUseReason compliance shows soft nudges are insufficient (revisit hard rejection with data); the component migration to magirunes completes and the native executor moves (revisit where the schema-injection seam lives); or the session format is revised (v2 dispositions)."
verified: []
---

D-026 (2026-11-28) decided every tool call carries a model-authored required `reason`, hard-rejected when missing, effective only after the ADR 0025 parity gate passes. The user requested the feature live now. Custom and third-party tools must not need to change: their authors never declared a reason field, and strict providers forbid undeclared fields in tool arguments. The user also plans to move core components to magirunes, leaving base.yaml with only kernel must-haves, and wants the behaviour default-on but componentized and toggleable rather than guaranteed inside magimoire core.

## Decision

The reserved field is named `tool_use_reason`, not `reason`; `job_kill`'s own parameter is renamed `job_kill_reason` so the two never collide. Enforcement is soft: a missing or blank reason never blocks the call — it is logged as null and the caller receives a one-line nudge that a one-sentence tool_use_reason explaining why it is reaching for the tool is required on every tool call. The behaviour is implemented as a magirunes guard component (tools/pre-execute capture/strip, tools/post-execute nudge, schema injection via definition replacement), mounted by default at the shipped composition root and toggleable via component enablement; workflow single-call dispatch is included. Magimoire core keeps only the durable seams: the optional toolUseReason field on the tool/call session event, its settlement logging, and the job_kill_reason rename. The ADR 0025 parity-gate deferral is lifted for this feature only; the gate otherwise remains open.

## Why

Hard reject was rejected: the required schema field already enforces compliance with strict providers, and soft enforcement avoids retry loops, never breaks workflow scripts or programmatic callers, and still yields a measurable compliance signal (nulls in the log). Core always-on implementation was rejected: prototypes measured 9 of 48 targeted magimoire tests needing fixture updates and a six-file core diff, it cannot be toggled off, and it would be rewritten when components migrate to magirunes. A pure component with no core change was rejected because structured top-level logging on tool/call (a user requirement) cannot be added by a component to core's append-only event log.

## Consequences

While the guard is enabled, tool definitions visible via SDK/ACP/session-query carry the injected tool_use_reason property (restored exactly when the component is disabled). Names: definitions are replaced, never mutated in place, because define_tool validation closes over the original compiled parameters object. Workflow nested calls are captured/stripped/nudged but have no structured per-call log field in v1 (direct calls do). Compositions that mount neither magiplace defaults nor the component (standalone magimoire) have no enforcement.

## Revisit when

Logged toolUseReason compliance shows soft nudges are insufficient (revisit hard rejection with data); the component migration to magirunes completes and the native executor moves (revisit where the schema-injection seam lives); or the session format is revised (v2 dispositions).

[^decisions-adr]: Decision record (docs/adr/0030-model-authored-tool-use-reason-on-every-tool-call-soft-enforced-by-a-magirunes-guard.md), D-030
