"""Config flow for Juniper Mist: pick the cloud endpoint, paste a token."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.const import CONF_API_TOKEN, CONF_HOST
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import MistAuthError, MistClient, MistConnectionError, MistError, MistForbiddenError
from .const import CONF_ORG_ID, DEFAULT_INTERVALS, DOMAIN, MIN_INTERVAL, REGIONS
from .models import OrgAccess, parse_org_access

_LOGGER = logging.getLogger(__name__)

TOKEN_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
HOST_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=[
            SelectOptionDict(value=host, label=f"{label} ({host})")
            for label, host in REGIONS.items()
        ],
        mode=SelectSelectorMode.DROPDOWN,
    )
)


class JuniperMistConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Juniper Mist."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> JuniperMistOptionsFlow:
        return JuniperMistOptionsFlow()

    def __init__(self) -> None:
        self._host: str | None = None
        self._token: str | None = None
        self._orgs: list[OrgAccess] = []

    async def _fetch_orgs(self, host: str, token: str) -> tuple[list[OrgAccess], str | None]:
        """Validate a token; return its readable orgs or an error key."""
        client = MistClient(async_get_clientsession(self.hass), host, token)
        try:
            self_json = await client.get_self()
        except (MistAuthError, MistForbiddenError):
            return [], "invalid_auth"
        except (MistConnectionError, MistError):
            return [], "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected error validating the Mist token")
            return [], "unknown"
        orgs = parse_org_access(self_json)
        if not orgs:
            return [], "no_org_access"
        return orgs, None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the endpoint and the API token."""
        errors: dict[str, str] = {}
        if user_input is not None:
            orgs, error = await self._fetch_orgs(user_input[CONF_HOST], user_input[CONF_API_TOKEN])
            if error:
                errors["base"] = error
            else:
                self._host = user_input[CONF_HOST]
                self._token = user_input[CONF_API_TOKEN]
                self._orgs = orgs
                if len(orgs) == 1:
                    return await self._create(orgs[0])
                return await self.async_step_org()

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_HOST): HOST_SELECTOR,
                        vol.Required(CONF_API_TOKEN): TOKEN_SELECTOR,
                    }
                ),
                user_input,
            ),
            errors=errors,
        )

    async def async_step_org(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user pick one org when the token can read several."""
        if user_input is not None:
            chosen = next(o for o in self._orgs if o.org_id == user_input[CONF_ORG_ID])
            return await self._create(chosen)

        return self.async_show_form(
            step_id="org",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ORG_ID): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(value=o.org_id, label=o.name)
                                for o in self._orgs
                            ],
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
        )

    async def _create(self, org: OrgAccess) -> ConfigFlowResult:
        await self.async_set_unique_id(org.org_id)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=org.name,
            data={CONF_HOST: self._host, CONF_API_TOKEN: self._token, CONF_ORG_ID: org.org_id},
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauth when Mist rejects the stored token."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new token for the same org."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            orgs, error = await self._fetch_orgs(entry.data[CONF_HOST], user_input[CONF_API_TOKEN])
            if error:
                errors["base"] = error
            elif not any(o.org_id == entry.data[CONF_ORG_ID] for o in orgs):
                errors["base"] = "wrong_org"
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_API_TOKEN: user_input[CONF_API_TOKEN]}
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_API_TOKEN): TOKEN_SELECTOR}),
            description_placeholders={"org": entry.title},
            errors=errors,
        )


INTERVAL_SELECTOR = NumberSelector(
    NumberSelectorConfig(
        min=MIN_INTERVAL.total_seconds(),
        max=86400,
        step=1,
        unit_of_measurement="s",
        mode=NumberSelectorMode.BOX,
    )
)


class JuniperMistOptionsFlow(OptionsFlowWithReload):
    """Per-data-set poll intervals, in seconds."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data={k: int(v) for k, v in user_input.items()})

        schema = vol.Schema(
            {
                vol.Required(
                    f"interval_{key}",
                    default=int(
                        self.config_entry.options.get(
                            f"interval_{key}", default.total_seconds()
                        )
                    ),
                ): INTERVAL_SELECTOR
                for key, default in DEFAULT_INTERVALS.items()
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
