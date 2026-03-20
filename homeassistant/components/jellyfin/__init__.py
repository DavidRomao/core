"""The Jellyfin integration."""

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.typing import ConfigType

from .client_wrapper import CannotConnect, InvalidAuth, create_client, validate_input
from .const import CONF_CLIENT_DEVICE_ID, DEFAULT_NAME, DOMAIN, PLATFORMS
from .coordinator import JellyfinConfigEntry, JellyfinDataUpdateCoordinator
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the Jellyfin component."""
    await async_setup_services(hass)
    return True

_LOGGER = logging.getLogger(__name__)

# WebSocket session update subscription (initial delay 0 ms, interval 1500 ms)
SESSIONS_START_DATA = "0,1500"


def _make_websocket_callback(hass: HomeAssistant, coordinator: JellyfinDataUpdateCoordinator):
    """Build a callback for the Jellyfin client WebSocket (runs in WS thread)."""

    def _on_message(message_type: str, data: Any) -> None:
        if message_type == "WebSocketConnect":
            try:
                coordinator.api_client.wsc.send("SessionsStart", SESSIONS_START_DATA)
            except (ValueError, AttributeError) as err:
                _LOGGER.warning("Could not send SessionsStart: %s", err)
            return
        if message_type in ("WebSocketDisconnect", "WebSocketError"):
            _LOGGER.debug("Jellyfin WebSocket: %s", message_type)
            return
        if message_type == "Sessions":
            hass.loop.call_soon_threadsafe(
                lambda: hass.async_create_task(
                    coordinator.async_handle_ws_message(message_type, data)
                )
            )

    return _on_message


async def async_setup_entry(hass: HomeAssistant, entry: JellyfinConfigEntry) -> bool:
    """Set up Jellyfin from a config entry."""
    if CONF_CLIENT_DEVICE_ID not in entry.data:
        entry_data = entry.data.copy()
        entry_data[CONF_CLIENT_DEVICE_ID] = entry.entry_id
        hass.config_entries.async_update_entry(entry, data=entry_data)

    device_id = entry.data[CONF_CLIENT_DEVICE_ID]
    device_name = ascii(hass.config.location_name)

    client = create_client(device_id=device_id, device_name=device_name)

    try:
        user_id, connect_result = await validate_input(hass, dict(entry.data), client)
    except CannotConnect as ex:
        raise ConfigEntryNotReady("Cannot connect to Jellyfin server") from ex
    except InvalidAuth as ex:
        raise ConfigEntryAuthFailed(ex) from ex

    server_info: dict[str, Any] = connect_result["Servers"][0]

    coordinator = JellyfinDataUpdateCoordinator(
        hass, entry, client, server_info, user_id
    )
    await coordinator.async_config_entry_first_refresh()

    device_registry = dr.async_get(hass)
    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        entry_type=dr.DeviceEntryType.SERVICE,
        identifiers={(DOMAIN, coordinator.server_id)},
        manufacturer=DEFAULT_NAME,
        name=coordinator.server_name,
        sw_version=coordinator.server_version,
    )

    entry.runtime_data = coordinator
    entry.async_on_unload(client.stop)

    # Start WebSocket for real-time session updates (library callback runs in WS thread)
    client.logged_in = True
    client.callback = _make_websocket_callback(hass, coordinator)
    await hass.async_add_executor_job(client.start, True, True)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: JellyfinConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_config_entry_device(
    hass: HomeAssistant, config_entry: JellyfinConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Remove device from a config entry."""
    coordinator = config_entry.runtime_data

    return not device_entry.identifiers.intersection(
        (
            (DOMAIN, coordinator.server_id),
            *((DOMAIN, device_id) for device_id in coordinator.device_ids),
        )
    )
