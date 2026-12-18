from __future__ import annotations

import asyncio
import logging
import aiohttp
import homeassistant.util.dt as dt_util

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_HOST,
    CONF_PORT,
    CONF_SSL,
)
from .const import (
    ATTR_GCODE,
    SERVICE_SEND_GCODE,
    DOMAIN,
    CONF_SBC_GCODE_PATH,
    CONF_SBC_API,
    CONF_STANDALONE,
    CONF_STANDALONE_GCODE_PATH,
    CONF_TEXT_PLAIN_HEADER,
)

_LOGGER = logging.getLogger(__name__)


def async_register_services(hass: HomeAssistant, config_entry: ConfigEntry) -> None:
    async def send_gcode(call: ServiceCall):
        """Send G-code to the printer."""
        coordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
        await coordinator.async_send_gcode(call.data[ATTR_GCODE])

    if not hass.services.has_service(DOMAIN, SERVICE_SEND_GCODE):
        _LOGGER.debug("Registering service now!")
        hass.services.async_register(
            DOMAIN,
            SERVICE_SEND_GCODE,
            send_gcode,
            schema=vol.Schema({vol.Required(ATTR_GCODE): str}),
        )
