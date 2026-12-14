"""Remote plugins controllers: typed handlers over harness services."""

from __future__ import annotations

from typing import Any, cast

from magimoire.remote.shared import (
    require_owner,
    require_string,
)


class PluginControllers:
    def __init__(
        self,
        *,
        plugin_manager_svc: Any,
        mcp_manager_svc: Any,
        liveshare_owner_svc: Any,
        loader: Any,
        components: Any,
    ) -> None:
        self._plugin_manager_svc = plugin_manager_svc
        self._mcp_manager_svc = mcp_manager_svc
        self._liveshare_owner_svc = liveshare_owner_svc
        self._loader = loader
        self._components = components

    @property
    def handlers(self) -> dict[str, Any]:
        return {
            "pluginInventory/list": self.plugin_inventory_list,
            "plugins/list": self.plugins_list,
            "plugins/enable": self.plugins_enable,
            "plugins/disable": self.plugins_disable,
            "plugins/install": self.plugins_install,
            "plugins/remove": self.plugins_remove,
            "plugins/detail": self.plugins_detail,
            "mcp/accounts/list": self.mcp_accounts_list,
            "mcp/accounts/action": self.mcp_account_action,
            "liveshare/shares/list": self.liveshare_shares_list,
            "liveshare/shares/create": self.liveshare_shares_create,
            "liveshare/shares/update": self.liveshare_shares_update,
            "liveshare/shares/remove": self.liveshare_shares_remove,
            "liveshare/shares/access": self.liveshare_shares_access,
        }

    async def plugin_inventory_list(self, params: dict[str, Any]) -> dict[str, Any]:
        """Read-only projection of live Loader rows and mounted components."""
        require_owner(params)
        loader = self._loader
        entries: list[dict[str, Any]] = []
        if loader is not None:
            for entry in loader.entries():
                fiber = getattr(entry, "fiber", None)
                raw_phase = fiber.state.value.lower() if fiber is not None else None
                phase = None if raw_phase == "disposed" else raw_phase
                err = getattr(fiber, "error", None) if fiber is not None else None
                entries.append(
                    {
                        "entryId": str(getattr(entry, "id", "")),
                        "moduleName": str(getattr(entry, "name", "")),
                        "enabled": not bool(getattr(entry, "disabled", False)),
                        "phase": phase,
                        "error": str(err) if err is not None else None,
                    }
                )
        components = self._components
        mounted = (
            list(components.list_components())
            if components is not None and hasattr(components, "list_components")
            else []
        )
        return {"entries": entries, "components": mounted}

    async def plugins_list(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        manager = self._plugin_manager()
        return {
            "bundles": await manager.list_bundles(),
            "plugins": await manager.list_plugins(),
        }

    async def plugins_enable(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        manager = self._plugin_manager()
        if "entryId" in params:
            entry_id = require_string(params, "entryId")
            return cast(
                dict[str, Any], await manager.set_plugin_enabled(entry_id, True)
            )
        bundle = require_string(params, "name")
        return cast(dict[str, Any], await manager.set_bundle_enabled(bundle, True))

    async def plugins_disable(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        manager = self._plugin_manager()
        if "entryId" in params:
            entry_id = require_string(params, "entryId")
            return cast(
                dict[str, Any], await manager.set_plugin_enabled(entry_id, False)
            )
        bundle = require_string(params, "name")
        return cast(dict[str, Any], await manager.set_bundle_enabled(bundle, False))

    async def plugins_install(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        manager = self._plugin_manager()
        spec = require_string(params, "spec")
        enabled = bool(params.get("enabled", True))
        return cast(dict[str, Any], await manager.install_bundle(spec, enabled=enabled))

    async def plugins_remove(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        manager = self._plugin_manager()
        name = require_string(params, "name")
        return cast(dict[str, Any], await manager.remove_bundle(name))

    async def plugins_detail(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        manager = self._plugin_manager()
        name = require_string(params, "name")
        return cast(dict[str, Any], await manager.read_bundle_detail(name))

    async def mcp_accounts_list(self, params: dict[str, Any]) -> dict[str, Any]:
        """List redacted OAuth statuses for managed MCP servers."""
        require_owner(params)
        manager = self._mcp_manager()
        return {
            "accounts": [
                manager.oauth.status(name, manager.registry.get(name))
                for name in manager.registry.names()
                if manager.registry.get(name).oauth is not None
            ]
        }

    async def mcp_account_action(self, params: dict[str, Any]) -> dict[str, Any]:
        """Run one managed MCP account lifecycle action."""
        require_owner(params)
        action, server = params.get("action"), params.get("server")
        if not isinstance(server, str) or not server:
            raise ValueError("server is required")
        manager = self._mcp_manager()
        entry = manager.registry.get(server)
        oauth = manager.oauth
        if action == "connect":
            view = await oauth.start(server, entry)
        elif action == "cancel":
            view = await oauth.cancel(server, entry)
        elif action == "sign-out":
            view = await oauth.sign_out(server, entry)
        elif action == "retry":
            view = await oauth.restart(server, entry)
        else:
            raise ValueError(f"unknown MCP account action: {action}")
        return {"account": view}

    async def liveshare_shares_list(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        operations = self._liveshare_owner()
        shares = operations.state.shares
        return {
            "shares": [
                {
                    "shareId": s["share_id"],
                    "sessionIds": list(s["session_ids"]),
                    "sessionTitle": s["session_title"],
                    "accessMode": s["access_mode"],
                    "sessionMode": s["session_mode"],
                    "allowsFork": s["allows_fork"],
                    "expiresAt": s["expires_at"],
                    "revision": s["revision"],
                    "online": s["online"],
                }
                for s in shares.values()
            ]
        }

    async def liveshare_shares_create(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        operations = self._liveshare_owner()
        body = {k: v for k, v in params.items() if k != "principal"}
        share = await operations.create(body)
        return {
            "shareId": share["share_id"],
            "gatewayToken": share["gateway_token"],
            "link": share["link"],
        }

    async def liveshare_shares_update(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        operations = self._liveshare_owner()
        share_id = params.get("shareId")
        if not isinstance(share_id, str) or not share_id:
            raise ValueError("shareId is required")
        body = {k: v for k, v in params.items() if k not in ("principal", "shareId")}
        share = await operations.update(share_id, body)
        return {
            "shareId": share["share_id"],
            "revision": share["revision"],
            "sessionMode": share["session_mode"],
            "allowsFork": share["allows_fork"],
        }

    async def liveshare_shares_remove(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        operations = self._liveshare_owner()
        share_id = params.get("shareId")
        if not isinstance(share_id, str) or not share_id:
            raise ValueError("shareId is required")
        removed = await operations.remove(share_id)
        return {"removed": removed}

    async def liveshare_shares_access(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        operations = self._liveshare_owner()
        share_id = params.get("shareId")
        if not isinstance(share_id, str) or not share_id:
            raise ValueError("shareId is required")
        state = await operations.read_access(share_id)
        return {"accessState": state}

    def _plugin_manager(self) -> Any:
        manager = self._plugin_manager_svc
        if manager is None:
            raise RuntimeError("plugin manager is unavailable")
        return manager

    def _mcp_manager(self) -> Any:
        manager = self._mcp_manager_svc
        if manager is None or getattr(manager, "oauth", None) is None:
            raise RuntimeError("managed MCP accounts are unavailable")
        return manager

    def _liveshare_owner(self) -> Any:
        owner = self._liveshare_owner_svc
        if owner is None or getattr(owner, "operations", None) is None:
            raise RuntimeError("Liveshare owner operations are unavailable")
        return owner.operations
