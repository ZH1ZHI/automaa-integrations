"""A response-only action. Report details never enter HA entities or monitor storage."""

from dataclasses import asdict
from datetime import datetime, timezone
from functools import partial

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, CONF_ACCESS_TOKEN
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_register_admin_service

from .automaa_status import Snapshot
from .automaa_status.remote import RemoteError
from .automaa_status.report import ReportError, ReportView, offline_report
from .coordinator import DEMO, DOMAIN, FILE, REMOTE, AutoMAACoordinator

_PUBLIC_PROBLEMS = {
    "cannot_connect",
    "clock",
    "control_granted",
    "forbidden",
    "incomplete_history",
    "invalid_auth",
    "invalid_report",
    "invalid_response",
    "invalid_tls",
    "no_history",
    "plan_changed",
    "rate_limited",
    "service_error",
    "source_changed",
    "stale",
    "unknown_plan",
}


def _response(mode: str, view: ReportView) -> dict:
    # Encode only public fields. The input type intentionally carries no IDs, logs or labels.
    data = asdict(view)
    data["updated_at"] = view.updated_at.isoformat()
    if data["detail"]:
        for account in data["detail"]["accounts"]:
            if sanity := account["sanity"]:
                sanity["full_at"] = sanity["full_at"].isoformat()
    return {"source": mode, **data}


async def _admin(call: ServiceCall):
    if not (user_id := call.context.user_id):
        raise Unauthorized(context=call.context)
    user = await call.hass.auth.async_get_user(user_id)
    if not user or not user.is_admin or not user.is_active:
        raise Unauthorized(context=call.context)


def _target(call: ServiceCall):
    entity_id = call.data[ATTR_ENTITY_ID]
    row = er.async_get(call.hass).async_get(entity_id)
    invalid = "Choose an available AutoMAA state or plan number sensor."
    if (
        not row
        or row.platform != DOMAIN
        or row.domain != "sensor"
        or not row.config_entry_id
        or row.disabled
        or not (state := call.hass.states.get(entity_id))
        or state.state in {"unavailable", "unknown"}
    ):
        raise ServiceValidationError(invalid)
    entry = call.hass.config_entries.async_get_entry(row.config_entry_id)
    if (
        not entry
        or entry.domain != DOMAIN
        or entry.state != ConfigEntryState.LOADED
        or not isinstance(entry.runtime_data, AutoMAACoordinator)
    ):
        raise ServiceValidationError(invalid)
    coord = entry.runtime_data
    parts = row.unique_id.split(":")
    if len(parts) != 3 or parts[0] != coord.mode or coord.mode not in (REMOTE, DEMO, FILE):
        raise ServiceValidationError(invalid)
    _, key, kind = parts
    if key == "hub" and kind == "state":
        return entry, coord, None, None
    if (
        kind == "number"
        and coord.data
        and (plan := coord.data.plans.get(key))
        and str(plan.number) == state.state
    ):
        return entry, coord, key, plan.number
    raise ServiceValidationError(invalid)


def _plan_numbers(snapshot: Snapshot) -> dict[str, int]:
    return {key: plan.number for key, plan in snapshot.plans.items()}


async def _get_report(call: ServiceCall) -> dict:
    await _admin(call)
    entry, coord, key, number = _target(call)
    original = entry.data
    original_plans = _plan_numbers(coord.data) if key is None else None

    async def validate(status: Snapshot):
        await _admin(call)
        if entry.data is not original or _target(call) != (entry, coord, key, number):
            raise ReportError("source_changed")
        if coord.mode != DEMO:
            age = (datetime.now(timezone.utc) - status.generated).total_seconds()
            if age > 300:
                raise ReportError("stale")
            if age < -60 or (
                coord.report_watermark is not None and status.generated < coord.report_watermark
            ):
                raise ReportError("clock")
        if key is None and (
            _plan_numbers(status) != original_plans or _plan_numbers(coord.data) != original_plans
        ):
            raise ReportError("plan_changed")
        if key and (not (plan := status.plans.get(key)) or plan.number != number):
            raise ReportError("plan_changed")
        if coord.mode != DEMO:
            coord.report_watermark = status.generated

    try:
        if coord.remote:
            view = await coord.remote.latest_report(
                original[CONF_ACCESS_TOKEN], plan_number=number, validate=validate
            )
        else:
            status = coord.data
            await validate(status)
            view = await call.hass.async_add_executor_job(
                partial(offline_report, status, number, demo=coord.mode == DEMO)
            )
            await validate(status)
    except (RemoteError, ReportError) as exc:
        # No arbitrary server response or other details on authentication errors.
        code = str(exc)
        problem = code if code in _PUBLIC_PROBLEMS else "unavailable"
        return {"source": coord.mode, "problem": problem, "detail": None}
    return _response(coord.mode, view)


@callback
def register_report(hass: HomeAssistant):
    async_register_admin_service(
        hass,
        DOMAIN,
        "get_report",
        _get_report,
        schema=vol.Schema({vol.Required(ATTR_ENTITY_ID): cv.entity_id}),
        supports_response=SupportsResponse.ONLY,
    )
