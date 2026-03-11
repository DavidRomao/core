"""Data update coordinator for the Jellyfin integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from jellyfin_apiclient_python import JellyfinClient

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import CONF_CLIENT_DEVICE_ID, DOMAIN, LOGGER, USER_APP_NAME

type JellyfinConfigEntry = ConfigEntry[JellyfinDataUpdateCoordinator]


class JellyfinDataUpdateCoordinator(DataUpdateCoordinator[dict[str, dict[str, Any]]]):
    """Data update coordinator for the Jellyfin integration."""

    config_entry: JellyfinConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: JellyfinConfigEntry,
        api_client: JellyfinClient,
        system_info: dict[str, Any],
        user_id: str,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass=hass,
            logger=LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=10),
        )
        self.api_client = api_client
        self.server_id: str = system_info["Id"]
        self.server_name: str = system_info["Name"]
        self.server_version: str | None = system_info.get("Version")
        self.client_device_id: str = config_entry.data[CONF_CLIENT_DEVICE_ID]
        self.user_id: str = user_id

        self.session_ids: set[str] = set()
        self.remote_session_ids: set[str] = set()
        self.device_ids: set[str] = set()

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        """Get the latest data from Jellyfin."""
        sessions = await self.hass.async_add_executor_job(
            self.api_client.jellyfin.sessions
        )

        if sessions is None:
            return {}

        sessions_by_id: dict[str, dict[str, Any]] = {
            session["Id"]: session
            for session in sessions
            if session["DeviceId"] != self.client_device_id
            and session["Client"] != USER_APP_NAME
        }

        self.device_ids = {session["DeviceId"] for session in sessions_by_id.values()}

        return sessions_by_id

    def _sessions_from_ws_data(self, data: Any) -> dict[str, dict[str, Any]]:
        """Build sessions_by_id from WebSocket message data (same filtering as _async_update_data)."""
        if not data:
            return {}
        # Server may send list of sessions or a dict with a list (e.g. under "Sessions")
        raw: list[dict[str, Any]]
        if isinstance(data, list):
            raw = data
        elif isinstance(data, dict) and "Sessions" in data:
            raw = data["Sessions"]
        else:
            raw = data.get("value", []) if isinstance(data, dict) else []
        if not isinstance(raw, list):
            return {}
        sessions_by_id: dict[str, dict[str, Any]] = {
            session["Id"]: session
            for session in raw
            if isinstance(session, dict)
            and session.get("DeviceId") != self.client_device_id
            and session.get("Client") != USER_APP_NAME
        }
        self.device_ids = {s["DeviceId"] for s in sessions_by_id.values()}
        return sessions_by_id

    async def async_handle_ws_message(self, message_type: str, data: Any) -> None:
        """Handle a WebSocket message from the Jellyfin server (run on HA loop)."""
        if message_type == "Sessions":
            sessions_by_id = self._sessions_from_ws_data(data)
            self.async_set_updated_data(sessions_by_id)
