"""Button entities: one-shot actions."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SmartHeatControlCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: SmartHeatControlCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([BoostShowerButton(coordinator, entry), CancelBoostButton(coordinator, entry)])


class BoostShowerButton(CoordinatorEntity[SmartHeatControlCoordinator], ButtonEntity):
    """Heat the tank for one more shower now, on the compressor.

    Unlike the pump's Extra hot water (which heats to its maximum with the
    elpatron), the planner heats to the temperature that holds one shower
    more than the tank has, lowers the space heating meanwhile, and pauses
    instead of carrying on when the elpatron comes on (hw_planner.py).
    """

    _attr_has_entity_name = True
    _attr_name = "Boost One Shower"
    _attr_icon = "mdi:shower-head"

    def __init__(self, coordinator: SmartHeatControlCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_hw_boost_shower"

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self.coordinator.entry.entry_id)},
            name="Smart Heat Control",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_press(self) -> None:
        await self.coordinator.async_boost_shower()


class CancelBoostButton(CoordinatorEntity[SmartHeatControlCoordinator], ButtonEntity):
    """Undo Boost One Shower: the running boost ends and the planner decides
    afresh, as if the button had never been pressed."""

    _attr_has_entity_name = True
    _attr_name = "Cancel Boost"
    _attr_icon = "mdi:cancel"

    def __init__(self, coordinator: SmartHeatControlCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_hw_cancel_boost"

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self.coordinator.entry.entry_id)},
            name="Smart Heat Control",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_press(self) -> None:
        await self.coordinator.async_cancel_boost()
