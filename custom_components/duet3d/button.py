"""Buttons to drive a print on the Duet3D board."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import DuetDataUpdateCoordinator
from .const import CONF_NAME, DOMAIN

# name, G-code, icon, states where the button is usable (None = always),
# enabled by default
BUTTONS = (
    ("Pause", "M25", "mdi:pause", {"processing", "simulating"}, True),
    ("Resume", "M24", "mdi:play", {"paused"}, True),
    # RRF only cancels a paused print: pause first, then cancel
    ("Cancel", "M0", "mdi:stop", {"paused"}, True),
    ("Emergency Stop", "M112", "mdi:alert-octagon", None, False),
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
):
    coordinator: DuetDataUpdateCoordinator = hass.data[DOMAIN][config_entry.entry_id][
        "coordinator"
    ]
    async_add_entities(
        DuetButton(coordinator, config_entry.entry_id, *button) for button in BUTTONS
    )


class DuetButton(CoordinatorEntity[DuetDataUpdateCoordinator], ButtonEntity):
    """Send one G-code when pressed."""

    def __init__(
        self,
        coordinator: DuetDataUpdateCoordinator,
        device_id: str,
        name: str,
        gcode: str,
        icon: str,
        states: set[str] | None,
        enabled: bool,
    ) -> None:
        super().__init__(coordinator)
        self._attr_name = f"{coordinator.config_entry.data[CONF_NAME]} {name}"
        self._attr_unique_id = f"button-{name}-{device_id}"
        self._attr_icon = icon
        self._attr_entity_registry_enabled_default = enabled
        self._gcode = gcode
        self._states = states

    @property
    def device_info(self):
        return self.coordinator.device_info

    @property
    def available(self) -> bool:
        if self._states is None:
            # emergency stop: usable whenever the board answers
            return self.coordinator.last_update_success
        if not self.coordinator.last_update_success:
            return False
        return self.coordinator.value("Current State") in self._states

    async def async_press(self) -> None:
        await self.coordinator.async_send_gcode(self._gcode)
        await self.coordinator.async_request_refresh()
