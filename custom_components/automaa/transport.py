"""HA-managed HTTPS transport with no ambient cookies, redirects, or persisted headers."""

from functools import partial

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .automaa_status.remote import MAX_BYTES, Client, RemoteError, Response


def client(hass: HomeAssistant, origin: str, *, monitor: bool = False) -> Client:
    if not monitor:
        return Client(origin, partial(exchange, hass))

    async def monitored_exchange(method, url, headers, body):
        # The shared v1 client normally groups 5xx with connection failures.
        # A response is stronger evidence than a possibly stale HA host hint.
        response = await exchange(hass, method, url, headers, body)
        if response.status >= 500:
            raise RemoteError("service_error")
        return response

    return Client(origin, monitored_exchange)


async def exchange(
    hass: HomeAssistant, method: str, url: str, headers: dict[str, str], body: dict[str, str] | None
) -> Response:
    session = async_create_clientsession(
        hass, cookie_jar=aiohttp.DummyCookieJar(), auto_cleanup=False, trust_env=False
    )
    try:
        async with session.request(
            method,
            url,
            headers=headers,
            json=body,
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=10),
        ) as response:
            if response.status != 200:
                return Response(response.status, b"")
            payload = bytearray()
            async for chunk in response.content.iter_chunked(65_536):
                if len(payload) + len(chunk) > MAX_BYTES:
                    raise RemoteError("invalid_response")
                payload.extend(chunk)
            return Response(
                response.status, bytes(payload), tuple(response.headers.getall("Set-Cookie", ()))
            )
    except aiohttp.ClientSSLError:
        raise RemoteError("invalid_tls") from None
    except (aiohttp.ClientError, TimeoutError):
        raise RemoteError("cannot_connect") from None
    finally:
        # HA shares the connector. Only detach this request's isolated session.
        session.detach()
