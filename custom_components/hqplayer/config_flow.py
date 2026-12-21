"""Config flow for HQPlayer integration (HQPTuner REST API + TCP 4322 meter)."""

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

from .api import (
    HQPTunerAuthError,
    HQPTunerClient,
    HQPTunerError,
    build_hqptuner_base_url,
    extract_hostname,
)
from .const import (
    CONF_ALLOWED_FILTERS,
    CONF_ALLOWED_SHAPERS,
    CONF_HQPTUNER_PASSWORD,
    CONF_HQPTUNER_PORT,
    CONF_HQPTUNER_URL,
    CONF_HQPTUNER_USERNAME,
    CONF_METER_HOST,
    CONF_METER_PORT,
    CONF_WEB_PASSWORD,
    CONF_WEB_USERNAME,
    DEFAULT_HQPTUNER_PORT,
    DEFAULT_METER_PORT,
    DEFAULT_METER_PORT_OFFSET,
    DEFAULT_PORT,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HQPTUNER_URL): str,
        vol.Required(CONF_HQPTUNER_PORT, default=DEFAULT_HQPTUNER_PORT): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=65535)
        ),
        vol.Optional(CONF_HQPTUNER_USERNAME, default=""): str,
        vol.Optional(CONF_HQPTUNER_PASSWORD, default=""): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
        vol.Optional(CONF_METER_HOST, default=""): str,
        vol.Optional(CONF_METER_PORT, default=DEFAULT_METER_PORT): vol.All(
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
            raw_url = str(user_input[CONF_HQPTUNER_URL]).strip()
            tuner_port = int(user_input[CONF_HQPTUNER_PORT])
            tuner_user = str(user_input.get(CONF_HQPTUNER_USERNAME, "")).strip()
            tuner_pass = str(user_input.get(CONF_HQPTUNER_PASSWORD, ""))
            meter_host = str(user_input.get(CONF_METER_HOST, "")).strip()
            meter_port = int(user_input.get(CONF_METER_PORT, DEFAULT_METER_PORT))

            try:
                base_url = build_hqptuner_base_url(raw_url, tuner_port)
            except ValueError:
                errors["base"] = "invalid_url"
            else:
                await self.async_set_unique_id(base_url)
                self._abort_if_unique_id_configured()

                client = HQPTunerClient(
                    url=raw_url,
                    port=tuner_port,
                    username=tuner_user,
                    password=tuner_pass,
                    session=async_get_clientsession(self.hass),
                )
                try:
                    await client.get_health()
                    await client.fetch_state()
                except HQPTunerAuthError:
                    errors["base"] = "auth_failed"
                except HQPTunerError:
                    errors["base"] = "cannot_connect"
                except Exception:
                    _LOGGER.exception("Unexpected exception during HQPlayer config flow")
                    errors["base"] = "unknown"

                if not errors:
                    resolved_meter_host = meter_host or extract_hostname(base_url)
                    return self.async_create_entry(
                        title=f"HQPlayer ({resolved_meter_host})",
                        data={
                            CONF_HQPTUNER_URL: raw_url,
                            CONF_HQPTUNER_PORT: tuner_port,
                            CONF_HQPTUNER_USERNAME: tuner_user,
                            CONF_HQPTUNER_PASSWORD: tuner_pass,
                            CONF_METER_HOST: resolved_meter_host,
                            CONF_METER_PORT: meter_port,
                        },
                    )

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
        )


class HQPlayerOptionsFlow(OptionsFlow):
    """Handle HQPlayer options (filters, shapers, HQPTuner, and TCP 4322 meter)."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        errors: dict[str, str] = {}
        flat_data: dict[str, Any] | None = None

        legacy_host = str(self.config_entry.data.get(CONF_HOST, "")).strip()
        legacy_port = self.config_entry.data.get(CONF_PORT)

        if user_input is not None:
            tuner_sec = user_input.get("hqptuner_section", {})
            tuner_url = str(tuner_sec.get(CONF_HQPTUNER_URL, "")).strip()
            tuner_port = int(tuner_sec.get(CONF_HQPTUNER_PORT, DEFAULT_HQPTUNER_PORT))
            tuner_user = str(tuner_sec.get(CONF_HQPTUNER_USERNAME, "")).strip()
            tuner_pass = str(tuner_sec.get(CONF_HQPTUNER_PASSWORD, ""))

            meter_sec = user_input.get("meter_section", {})
            meter_host = str(meter_sec.get(CONF_METER_HOST, "")).strip()
            meter_port = int(meter_sec.get(CONF_METER_PORT, DEFAULT_METER_PORT))

            try:
                base_url = build_hqptuner_base_url(tuner_url, tuner_port)
            except ValueError:
                errors["base"] = "hqptuner_invalid_url"
            else:
                client = HQPTunerClient(
                    url=tuner_url,
                    port=tuner_port,
                    username=tuner_user,
                    password=tuner_pass,
                    session=async_get_clientsession(self.hass),
                )
                try:
                    await client.get_health()
                    await client.fetch_state()
                except HQPTunerAuthError:
                    errors["base"] = "hqptuner_auth_failed"
                except HQPTunerError:
                    errors["base"] = "hqptuner_cannot_connect"

                if not meter_host:
                    meter_host = extract_hostname(base_url)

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
                CONF_METER_HOST: meter_host,
                CONF_METER_PORT: meter_port,
            }
            if not errors:
                return self.async_create_entry(title="", data=flat_data)

        coordinator = getattr(self.config_entry, "runtime_data", None)
        data = coordinator.data if coordinator is not None else None

        all_filters: list[str] = list(data.filters_1x) if data is not None else []
        all_shapers: list[str] = list(data.shapers) if data is not None else []

        opt = self.config_entry.options
        cfg = self.config_entry.data
        source = flat_data if flat_data is not None else opt

        current_filters: list[str] = list(source.get(CONF_ALLOWED_FILTERS, []))
        current_shapers: list[str] = list(source.get(CONF_ALLOWED_SHAPERS, []))

        current_tuner_url = str(
            source.get(CONF_HQPTUNER_URL, cfg.get(CONF_HQPTUNER_URL, legacy_host))
        )
        current_tuner_port = int(
            source.get(
                CONF_HQPTUNER_PORT,
                cfg.get(CONF_HQPTUNER_PORT, DEFAULT_HQPTUNER_PORT),
            )
        )
        current_tuner_user = str(
            source.get(
                CONF_HQPTUNER_USERNAME,
                cfg.get(CONF_HQPTUNER_USERNAME, opt.get(CONF_WEB_USERNAME, "")),
            )
        )
        current_tuner_pass = str(
            source.get(
                CONF_HQPTUNER_PASSWORD,
                cfg.get(CONF_HQPTUNER_PASSWORD, opt.get(CONF_WEB_PASSWORD, "")),
            )
        )

        default_meter_host = (
            extract_hostname(current_tuner_url) if current_tuner_url else legacy_host
        )
        current_meter_host = str(
            source.get(CONF_METER_HOST, cfg.get(CONF_METER_HOST, default_meter_host))
        )
        default_meter_port = (
            int(legacy_port) + DEFAULT_METER_PORT_OFFSET
            if legacy_port is not None and legacy_port != DEFAULT_PORT
            else DEFAULT_METER_PORT
        )
        current_meter_port = int(
            source.get(CONF_METER_PORT, cfg.get(CONF_METER_PORT, default_meter_port))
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
                            vol.Required(
                                CONF_HQPTUNER_URL,
                                default=current_tuner_url,
                            ): str,
                            vol.Required(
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
                vol.Required("meter_section"): section(
                    vol.Schema(
                        {
                            vol.Optional(
                                CONF_METER_HOST,
                                default=current_meter_host,
                            ): str,
                            vol.Optional(
                                CONF_METER_PORT,
                                default=current_meter_port,
                            ): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
                        }
                    ),
                    {"collapsed": True},
                ),
            }
        )
        return self.async_show_form(
            step_id="init", data_schema=schema, errors=errors
        )
