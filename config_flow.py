"""Config flow for FBH Smart Balance: one step, everything pre-filled."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow
from homeassistant.helpers import selector

from .const import CONF_HEATING, CONF_OUTDOOR, CONF_VL, DEFAULT_HEATING, DEFAULT_OUTDOOR, DEFAULT_VL, DOMAIN

_SENSOR = selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor"))


class FbhSmartBalanceConfigFlow(ConfigFlow, domain=DOMAIN):
    """Single confirmation step with the house defaults."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if user_input is not None:
            return self.async_create_entry(title="FBH Smart Balance", data=user_input)
        schema = vol.Schema(
            {
                vol.Required(CONF_VL, default=DEFAULT_VL): _SENSOR,
                vol.Required(CONF_OUTDOOR, default=DEFAULT_OUTDOOR): _SENSOR,
                vol.Optional(CONF_HEATING, default=DEFAULT_HEATING): _SENSOR,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)
