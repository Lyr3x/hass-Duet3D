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
        if config_entry.data[CONF_STANDALONE]:
            url = "http{0}://{1}:{2}{3}".format(
                "s" if config_entry.data[CONF_SSL] else "",
                config_entry.data[CONF_HOST],
                config_entry.data[CONF_PORT],
                CONF_STANDALONE_GCODE_PATH,
            )
        else:
            url = "http{0}://{1}:{2}{3}{4}".format(
                "s" if config_entry.data[CONF_SSL] else "",
                config_entry.data[CONF_HOST],
                config_entry.data[CONF_PORT],
                CONF_SBC_API,
                CONF_SBC_GCODE_PATH,
            )
        try:
            async with asyncio.timeout(10):
                if config_entry.data[CONF_STANDALONE]:
                    # Reuse the coordinator's login (rr_connect + session
                    # key): a second session would be wasted on the Duet 2
                    coordinator = hass.data[DOMAIN][config_entry.entry_id][
                        "coordinator"
                    ]
                    await coordinator._get_json(url, {"gcode": call.data[ATTR_GCODE]})
                else:
                    async with aiohttp.ClientSession() as session:
                        response = await session.post(
                            url,
                            data=call.data[ATTR_GCODE],
                            headers=CONF_TEXT_PLAIN_HEADER,
                            ssl=False,
                        )
                        response.raise_for_status()
        except (TimeoutError, aiohttp.ClientError) as error:
            raise HomeAssistantError(
                f"Error communicating with printer at {url}: {error}"
            ) from error

    if not hass.services.has_service(DOMAIN, SERVICE_SEND_GCODE):
        _LOGGER.debug("Registering service now!")
        hass.services.async_register(
            DOMAIN,
            SERVICE_SEND_GCODE,
            send_gcode,
            schema=vol.Schema({vol.Required(ATTR_GCODE): str}),
        )
