"""Config flow for HQPlayer integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import HQPlayerClient, HQPlayerConnectionError
from .const import (
    CONF_ALLOWED_FILTERS,
    CONF_ALLOWED_SHAPERS,
    CONF_HQPTUNER_PASSWORD,
    CONF_HQPTUNER_PORT,
    CONF_HQPTUNER_URL,
    CONF_HQPTUNER_USERNAME,
    CONF_WEB_PASSWORD,
    CONF_WEB_USERNAME,
    DEFAULT_HQPTUNER_PORT,
    DEFAULT_PORT,
    DOMAIN,
)
from .web_api import (
    HQPTunerAuthError,
    HQPTunerClient,
    HQPTunerError,
    build_hqptuner_base_url,
)

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_PORT, default=DEFAULT_PORT): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=65535)
        ),
    }
)


class HQPlayerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for HQPlayer."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return HQPlayerOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = user_input[CONF_PORT]

            await self.async_set_unique_id(f"{host}:{port}")
            self._abort_if_unique_id_configured()

            client = HQPlayerClient(host=host, port=port)
            try:
                await client.connect()
                await client.get_status()
            except HQPlayerConnectionError:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception during HQPlayer config flow")
                errors["base"] = "unknown"
            finally:
                await client.disconnect()

            if not errors:
                return self.async_create_entry(
                    title=f"HQPlayer ({host}:{port})",
                    data={
                        CONF_HOST: host,
                        CONF_PORT: port,
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
        )


class HQPlayerOptionsFlow(OptionsFlow):
    """Handle HQPlayer options (collapsible checkbox lists for filters & shapers)."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        errors: dict[str, str] = {}
        flat_data: dict[str, Any] | None = None

        if user_input is not None:
            tuner_sec = user_input.get("hqptuner_section", {})
            tuner_url = str(tuner_sec.get(CONF_HQPTUNER_URL, "")).strip()
            tuner_port = int(tuner_sec.get(CONF_HQPTUNER_PORT, DEFAULT_HQPTUNER_PORT))
            tuner_user = str(tuner_sec.get(CONF_HQPTUNER_USERNAME, "")).strip()
            tuner_pass = str(tuner_sec.get(CONF_HQPTUNER_PASSWORD, ""))

            if tuner_url:
                try:
                    build_hqptuner_base_url(tuner_url, tuner_port)
                except ValueError:
                    errors["base"] = "hqptuner_invalid_url"
                else:
                    tuner_client = HQPTunerClient(
                        url=tuner_url,
                        port=tuner_port,
                        username=tuner_user,
                        password=tuner_pass,
                        session=async_get_clientsession(self.hass),
                    )
                    try:
                        await tuner_client.get_profiles()
                    except HQPTunerAuthError:
                        errors["base"] = "hqptuner_auth_failed"
                    except HQPTunerError:
                        errors["base"] = "hqptuner_cannot_connect"

            flat_data = {
                CONF_ALLOWED_FILTERS: user_input.get("filters_section", {}).get(
                    CONF_ALLOWED_FILTERS, []
                ),
                CONF_ALLOWED_SHAPERS: user_input.get("shapers_section", {}).get(
                    CONF_ALLOWED_SHAPERS, []
                ),
                CONF_HQPTUNER_URL: tuner_url,
                CONF_HQPTUNER_PORT: tuner_port,
                CONF_HQPTUNER_USERNAME: tuner_user,
                CONF_HQPTUNER_PASSWORD: tuner_pass,
            }
            if not errors:
                return self.async_create_entry(title="", data=flat_data)

        coordinator = getattr(self.config_entry, "runtime_data", None)
        data = coordinator.data if coordinator is not None else None

        all_filters: list[str] = list(data.filters_1x) if data is not None else []
        all_shapers: list[str] = list(data.shapers) if data is not None else []

        source = flat_data if flat_data is not None else self.config_entry.options
        current_filters: list[str] = list(source.get(CONF_ALLOWED_FILTERS, []))
        current_shapers: list[str] = list(source.get(CONF_ALLOWED_SHAPERS, []))
        host = self.config_entry.data[CONF_HOST]
        if CONF_HQPTUNER_URL in source:
            current_tuner_url = str(source.get(CONF_HQPTUNER_URL, ""))
        elif source.get(CONF_WEB_USERNAME):
            current_tuner_url = f"http://{host}"
        else:
            current_tuner_url = ""
        current_tuner_port: int = int(
            source.get(CONF_HQPTUNER_PORT, DEFAULT_HQPTUNER_PORT)
        )
        current_tuner_user: str = str(
            source.get(CONF_HQPTUNER_USERNAME, source.get(CONF_WEB_USERNAME, ""))
        )
        current_tuner_pass: str = str(
            source.get(CONF_HQPTUNER_PASSWORD, source.get(CONF_WEB_PASSWORD, ""))
        )

        filter_options = list(dict.fromkeys([*all_filters, *current_filters]))
        shaper_options = list(dict.fromkeys([*all_shapers, *current_shapers]))

        schema = vol.Schema(
            {
                vol.Required("filters_section"): section(
                    vol.Schema(
                        {
                            vol.Optional(
                                CONF_ALLOWED_FILTERS,
                                default=current_filters,
                            ): SelectSelector(
                                SelectSelectorConfig(
                                    options=filter_options,
                                    multiple=True,
                                    mode=SelectSelectorMode.LIST,
                                )
                            )
                        }
                    ),
                    {"collapsed": True},
                ),
                vol.Required("shapers_section"): section(
                    vol.Schema(
                        {
                            vol.Optional(
                                CONF_ALLOWED_SHAPERS,
                                default=current_shapers,
                            ): SelectSelector(
                                SelectSelectorConfig(
                                    options=shaper_options,
                                    multiple=True,
                                    mode=SelectSelectorMode.LIST,
                                )
                            )
                        }
                    ),
                    {"collapsed": True},
                ),
                vol.Required("hqptuner_section"): section(
                    vol.Schema(
                        {
                            vol.Optional(
                                CONF_HQPTUNER_URL,
                                default=current_tuner_url,
                            ): str,
                            vol.Optional(
                                CONF_HQPTUNER_PORT,
                                default=current_tuner_port,
                            ): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
                            vol.Optional(
                                CONF_HQPTUNER_USERNAME,
                                default=current_tuner_user,
                            ): str,
                            vol.Optional(
                                CONF_HQPTUNER_PASSWORD,
                                default=current_tuner_pass,
                            ): TextSelector(
                                TextSelectorConfig(type=TextSelectorType.PASSWORD)
                            ),
                        }
                    ),
                    {"collapsed": not errors},
                ),
            }
        )
        return self.async_show_form(
            step_id="init", data_schema=schema, errors=errors
        )
