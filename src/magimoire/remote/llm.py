"""Remote llm controllers: typed handlers over harness services."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from magimoire.credentials.engine import CredentialRef
from magimoire.llm.api_key import normalize_api_key
from magimoire.llm.conduit.config import resolve_profiles
from magimoire.llm.conduit.provider_data import SUPPORTED_APIS
from magimoire.llm.error import RemoteError
from magimoire.llm.types import LlmModelDiscoveryRequest
from magimoire.profiles.launcher import upsert_profile_row
from magimoire.remote.shared import (
    RemoteState,
    profile_context,
    require_owner,
    require_string,
)

_CREDENTIAL_REF_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_PRESERVED_PROFILE_FIELDS = (
    "headers",
    "compat",
    "modelOverrides",
    "defaultInput",
    "defaultContextWindow",
    "defaultMaxTokens",
    "streamIdleTimeoutMs",
    "timeoutMs",
    "maxRequestImageBytes",
    "maxRequestImages",
    "imageOffloadCountQuantum",
    "requestImagePixelBudget",
    "requestImageMaxBytes",
)

_CONFLICT_MESSAGE = (
    "Someone else changed these settings while this card was open. "
    "Close it and reopen to edit the current values."
)


class LlmControllers:
    def __init__(
        self,
        *,
        state: RemoteState,
        llm: Any,
        loader: Any,
        credentials: Any,
        profile_context_value: Any,
        flush: Any,
    ) -> None:
        self._state = state
        self._llm = llm
        self._loader_svc = loader
        self._credentials = credentials
        self._profile_context_value = profile_context_value
        self._flush = flush

    @property
    def handlers(self) -> dict[str, Any]:
        return {
            "llm/providers/list": self.llm_providers_list,
            "llm/models/list": self.llm_models_list,
            "llm/discover-models": self.llm_discover_models,
            "llm/configurable-providers/list": self.llm_configurable_providers_list,
            "llm/providers/configure": self.llm_providers_configure,
            "llm/providers/remove": self.llm_providers_remove,
            "credentials/describe": self.credentials_describe,
            "credentials/set": self.credentials_set,
            "credentials/unset": self.credentials_unset,
        }

    async def llm_providers_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"providers": self._llm_service().list_providers()}

    async def llm_models_list(self, params: dict[str, Any]) -> dict[str, Any]:
        provider = require_string(params, "provider")
        return {"models": await self._llm_service().list_models(provider)}

    async def llm_discover_models(self, params: dict[str, Any]) -> dict[str, Any]:
        """Discover candidate models for a catalog or draft provider endpoint."""
        require_owner(params)
        raw_ns = params.get("settingsNs", "llm-conduit")
        if not isinstance(raw_ns, str) or not raw_ns.strip():
            raise ValueError("settingsNs must be a non-empty string")
        settings_ns = raw_ns.strip()
        request: LlmModelDiscoveryRequest = {}
        for key in ("provider", "baseURL", "api", "apiKey"):
            val = params.get(key)
            if val is None:
                continue
            if not isinstance(val, str):
                raise TypeError(f"{key} must be a string")
            if key == "apiKey":
                if val != "":
                    request["apiKey"] = val
            else:
                trimmed = val.strip()
                if trimmed:
                    request[key] = trimmed  # type: ignore[literal-required]
        models = await self._llm_service().remote_discover_models(settings_ns, request)
        return {"models": models}

    async def llm_configurable_providers_list(
        self, _params: dict[str, Any]
    ) -> dict[str, Any]:
        llm = self._llm_service()
        creds = self._credentials
        configured: dict[str, dict[str, Any]] = {}
        for route, cfg in self._conduit_providers().items():
            item = dict(cfg)
            ref = item.get("apiKeyEnv")
            if isinstance(ref, str) and ref and creds is not None:
                item["credentialStatus"] = creds.describe(CredentialRef(ref))
            configured[route] = item
        return {
            "providers": llm.list_configurable_providers(),
            "configured": configured,
            "revision": self._state.llm_config_revision,
            "protocols": sorted(SUPPORTED_APIS),
            "writable": self._loader_svc is not None,
        }

    async def llm_providers_configure(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        async with self._state.llm_config_lock:
            self._check_llm_revision(params)
            provider = require_string(params, "provider").strip()
            updated = self._conduit_providers()
            if params.get("createOnly") is True and provider in updated:
                raise RemoteError(
                    "settings/conflict",
                    f'provider "{provider}" already exists',
                    {"provider": provider},
                )
            existing = updated.get(provider, {})
            profile: dict[str, Any] = {
                field: existing[field]
                for field in _PRESERVED_PROFILE_FIELDS
                if field in existing
            }
            if "reasoning" not in params and "reasoning" in existing:
                profile["reasoning"] = existing["reasoning"]
            for key in ("displayName", "api", "baseURL", "apiKeyEnv", "reasoning"):
                value = params.get(key)
                if value is not None and value != "":
                    profile[key] = value
            raw_models = params.get("models")
            if isinstance(raw_models, list) and len(raw_models) > 0:
                profile["models"] = raw_models
            existing_policy = existing.get("retryPolicy")
            base_policy = (
                dict(existing_policy) if isinstance(existing_policy, Mapping) else {}
            )
            raw_policy = params.get("retryPolicy")
            if isinstance(raw_policy, Mapping) and len(raw_policy) > 0:
                base_policy.update(raw_policy)
                profile["retryPolicy"] = base_policy
            else:
                siblings = {k: v for k, v in base_policy.items() if k != "mode"}
                if siblings:
                    profile["retryPolicy"] = {"mode": "normal", **siblings}
            api_key = params.get("apiKey")
            cred_write: tuple[Any, str, str] | None = None
            if isinstance(api_key, str) and api_key.strip():
                creds = self._require_credentials_service()
                normalized_key = self._normalize_api_key_or_raise(api_key)
                env_ref = str(
                    profile.get("apiKeyEnv")
                    or f"{provider.upper().replace('-', '_')}_API_KEY"
                )
                profile["apiKeyEnv"] = env_ref
                cred_write = (creds, env_ref, normalized_key)

            updated[provider] = profile
            resolve_profiles({"providers": updated})

            loader = self._loader()
            await loader.update("llm-conduit", {"config": {"providers": updated}})
            await self._flush()
            if cred_write is not None:
                cred_write[0].set(CredentialRef(cred_write[1]), cred_write[2])
            profile_file = profile_context(self._profile_context_value).get(
                "profileFile"
            )
            if profile_file:
                upsert_profile_row(
                    str(profile_file),
                    "llm-conduit",
                    name="magimoire.llm.conduit.component:apply",
                    config={"providers": updated},
                )
            self._state.llm_config_revision += 1
            return {
                "provider": provider,
                "configured": True,
                "revision": self._state.llm_config_revision,
                "providers": self._llm_service().list_providers(),
            }

    async def llm_providers_remove(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        async with self._state.llm_config_lock:
            self._check_llm_revision(params)
            provider = require_string(params, "provider").strip()
            updated = self._conduit_providers()
            removed = updated.pop(provider, None) is not None
            if not removed:
                return {
                    "provider": provider,
                    "removed": False,
                    "revision": self._state.llm_config_revision,
                    "providers": self._llm_service().list_providers(),
                }
            loader = self._loader()
            await loader.update("llm-conduit", {"config": {"providers": updated}})
            await self._flush()
            profile_file = profile_context(self._profile_context_value).get(
                "profileFile"
            )
            if profile_file:
                upsert_profile_row(
                    str(profile_file),
                    "llm-conduit",
                    name="magimoire.llm.conduit.component:apply",
                    config={"providers": updated},
                )
            self._state.llm_config_revision += 1
            return {
                "provider": provider,
                "removed": True,
                "revision": self._state.llm_config_revision,
                "providers": self._llm_service().list_providers(),
            }

    async def credentials_describe(self, params: dict[str, Any]) -> dict[str, Any]:
        """Describe one or more credential references without disclosing values."""
        require_owner(params)
        raw_refs = params.get("refs")
        if not isinstance(raw_refs, list) or not raw_refs or len(raw_refs) > 64:
            raise ValueError("refs must be a list of 1 to 64 credential references")
        creds = self._require_credentials_service()
        described = {
            ref: creds.describe(CredentialRef(ref))
            for ref in (
                self._require_credential_ref(item, "refs[]") for item in raw_refs
            )
        }
        return {"credentials": described}

    async def credentials_set(self, params: dict[str, Any]) -> dict[str, Any]:
        """Store a normalized API key through the credential service."""
        require_owner(params)
        ref = self._require_credential_ref(params.get("ref"))
        raw_value = params.get("value")
        if not isinstance(raw_value, str):
            raise TypeError("value must be a string")
        normalized_key = self._normalize_api_key_or_raise(raw_value)
        creds = self._require_credentials_service()
        creds.set(CredentialRef(ref), normalized_key)
        return {"ref": ref, "credential": creds.describe(CredentialRef(ref))}

    async def credentials_unset(self, params: dict[str, Any]) -> dict[str, Any]:
        """Remove a stored credential reference."""
        require_owner(params)
        ref = self._require_credential_ref(params.get("ref"))
        creds = self._require_credentials_service()
        creds.unset(CredentialRef(ref))
        return {"ref": ref, "credential": creds.describe(CredentialRef(ref))}

    def _llm_service(self) -> Any:
        service = self._llm
        if service is None:
            raise ValueError("llm service is unavailable")
        return service

    def _loader(self) -> Any:
        loader = self._loader_svc
        if loader is None:
            raise ValueError("loader service is unavailable")
        return loader

    def _conduit_providers(self) -> dict[str, dict[str, Any]]:
        loader = self._loader_svc
        if loader is None:
            return {}
        for entry in loader.entries():
            if getattr(entry, "id", None) == "llm-conduit":
                options = getattr(entry, "options", None)
                raw = options.get("config") if isinstance(options, Mapping) else None
                providers = raw.get("providers") if isinstance(raw, Mapping) else None
                if isinstance(providers, Mapping):
                    return {
                        str(k): dict(v)
                        for k, v in providers.items()
                        if isinstance(v, Mapping)
                    }
        return {}

    def _require_credentials_service(self) -> Any:
        creds = self._credentials
        if creds is None:
            raise RuntimeError("credentials service is unavailable")
        return creds

    @staticmethod
    def _require_credential_ref(raw: Any, label: str = "ref") -> str:
        if not isinstance(raw, str) or not _CREDENTIAL_REF_RE.fullmatch(raw):
            raise ValueError(f"{label} must be a valid credential reference")
        return raw

    @staticmethod
    def _normalize_api_key_or_raise(raw: str) -> str:
        checked = normalize_api_key(raw)
        if checked["ok"]:
            return checked["value"]
        msg = (
            "API key must not be blank"
            if checked["reason"] == "empty"
            else "API key contains characters no HTTP header can carry"
        )
        raise ValueError(msg)

    def _check_llm_revision(self, params: Mapping[str, Any]) -> None:
        expected = params.get("expectedRevision")
        if expected is None:
            return
        if isinstance(expected, bool) or not isinstance(expected, int):
            raise TypeError("expectedRevision must be an integer")
        if expected != self._state.llm_config_revision:
            raise RemoteError(
                "settings/conflict",
                _CONFLICT_MESSAGE,
                {
                    "expectedRevision": expected,
                    "actualRevision": self._state.llm_config_revision,
                },
            )
