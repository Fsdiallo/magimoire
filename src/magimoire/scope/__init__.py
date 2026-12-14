"""Scoped-context primitive for identity-tagged registrations and event routing."""

from magimoire.scope._core import (
    CreateScopeOptions,
    Scope,
    Scoped,
    ScopeKey,
    ScopeParentBinding,
    bind_scope_parent,
    carrier_key_of,
    create_scope,
    emit_scoped,
    is_scope_carrier,
    scope_chain_of,
    scope_of,
    scope_parent_of,
    scope_target,
    waterfall_scoped,
)
from magimoire.scope.store import (
    AnonymousEntries,
    NamedEntries,
    ScopedLayers,
    ScopeLayer,
)

__all__ = [
    "AnonymousEntries",
    "CreateScopeOptions",
    "NamedEntries",
    "Scope",
    "ScopeKey",
    "ScopeLayer",
    "ScopeParentBinding",
    "Scoped",
    "ScopedLayers",
    "bind_scope_parent",
    "carrier_key_of",
    "create_scope",
    "emit_scoped",
    "is_scope_carrier",
    "scope_chain_of",
    "scope_of",
    "scope_parent_of",
    "scope_target",
    "waterfall_scoped",
]
