---
type: Decision
title: "D-029 — Replace RemoteControllers with RemoteDispatch domain modules"
description: "Decision D-029: Replace RemoteControllers with RemoteDispatch domain modules"
resource: /references/decisions-adr.md
tags: [decision, d-029, replace-remote-controllers-with-remote-dispatch]
generated: { by: "tool:adr-cli", at: "2026-12-14T00:00:00Z" }
sources:
  - id: decisions-adr
    resource: /references/decisions-adr.md
    title: Decision records (docs/adr/)
x-magitech-decision-id: "D-029"
x-magitech-decision-status: "Accepted (2026-12-14)"
x-magitech-date: "2026-12-14"
x-magitech-revisit-when: "A host needs direct typed handler calls instead of dispatch.call, or a dep must legitimately appear after dispatch construction (then construction order in hosts must change deliberately, not via lazy lookups)."
verified: []
---

RemoteControllers (src/magimoire/remote/controllers.py, 3127 lines, 163 methods, a 115-entry handlers dict) was a shallow-per-method god module: every handler reached harness services through 73 lazy ctx.get(string) lookups, shared state (live agent handles, per-session locks, workspace change feeds, llm config revision) was implicit, and InteractionBridge reached into the controllers' private _agents and ctx. Tests had to boot the full bundle to exercise one handler. Cross-repo, magiplace's InProcessTransport depended on the public handlers dict and controllers.ctx attributes.

## Decision

Delete RemoteControllers. RemoteDispatch (magimoire.remote.dispatch) is the only host-facing surface: async call(method, params) with underscore-to-slash normalization inside dispatch. Six domain modules (session, llm, plugins, schedule, jobs, host) own the 115 handlers behind typed construction-time dependencies snapshot from the context; shared live state (agent handles, session locks, change feeds, llm config revision) lives in one RemoteState passed to the domains that need it. InteractionBridge moves to magimoire.remote.interactions with explicit (on, user_questions, agents) construction. Wire keys and dict param shapes are frozen; the Python interface breaks freely (pre-1.0). magiplace migrates in the same stack: InProcessTransport passes through to dispatch.call and receives the context explicitly; the desktop profile flag is set by mutating the provided profile-context dict in place before dispatch construction.

## Why

Keeping a RemoteControllers facade with 115 bound methods was rejected: the facade would recreate the wide shallow interface being deleted. Snapshotting typed deps at construction was chosen over lazy ctx.get resolution: lazy lookup was the seam leak itself (string keys, silent absence); fail-closed missing-service errors are preserved per-handler via dep checks. Typed wire objects were rejected: hosts already speak dict params over the frozen wire (ADR 0025/0027 parity); typing the wire would force magiplace/SDK/ACP client rewrites for no internal gain. Freezing the Python interface was rejected by the user: multi-repo breaks are cheaper sooner than later, pre-1.0.

## Consequences

Python callers of RemoteControllers (magiplace, tests) must migrate to RemoteDispatch.call; dispatch.handlers is private. Services provided after dispatch construction are invisible to handlers until a new dispatch is constructed over the same context. SDK and ACP servers never used RemoteControllers and are untouched.

## Revisit when

A host needs direct typed handler calls instead of dispatch.call, or a dep must legitimately appear after dispatch construction (then construction order in hosts must change deliberately, not via lazy lookups).

[^decisions-adr]: Decision record (docs/adr/0029-replace-remote-controllers-with-remote-dispatch.md), D-029
