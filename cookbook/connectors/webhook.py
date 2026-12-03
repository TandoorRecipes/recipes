import asyncio
import hashlib
import hmac
import json
import logging
import time
from logging import Logger
from typing import Dict, Optional, Tuple

from aiohttp import ClientSession, ClientTimeout, ClientError

from cookbook.connectors.connector import Connector, ShoppingListEntryDTO, EventDTO
from cookbook.models import ConnectorConfig

TIMEOUT_SECONDS = 10
# delays before the retries of non-timer events; timer events are never retried because a late "started" does more harm than good
RETRY_DELAYS_SECONDS = (2, 8)


def event_matches(event: str, patterns) -> bool:
    """
    check if an event name (e.g. "timer.started") matches one of the configured patterns ("timer.started", "timer.*" or "*")
    """
    for pattern in patterns or []:
        if pattern == '*' or pattern == event:
            return True
        if pattern.endswith('.*') and event.startswith(pattern[:-1]):
            return True
    return False


def sign_body(secret: str, timestamp: int, body: bytes) -> str:
    """
    signature of a request body: hex HMAC-SHA256 of "<timestamp>.<body>" with the webhook secret
    """
    return hmac.new(secret.encode(), f'{timestamp}.'.encode() + body, hashlib.sha256).hexdigest()


class Webhook(Connector):
    """
    Sends events as JSON POST requests to a URL configured by a space admin.
    """
    _config: ConnectorConfig
    _logger: Logger

    def __init__(self, config: ConnectorConfig):
        if not config.url:
            raise ValueError("config for Webhook connector is incomplete")
        self._config = config
        self._logger = logging.getLogger(f"recipes.connector.webhook.{config.name}")

    def build_body(self, event: EventDTO) -> bytes:
        payload = dict(event.payload)
        if self._config.webhook_payload == ConnectorConfig.PAYLOAD_MINIMAL:
            payload['data'] = event.minimal_data
        return json.dumps(payload, ensure_ascii=False).encode()

    def build_headers(self, event: EventDTO, body: bytes) -> Dict[str, str]:
        headers = {}
        if isinstance(self._config.webhook_headers, dict):
            headers.update({str(k): str(v) for k, v in self._config.webhook_headers.items()})
        headers.update({
            'Content-Type': 'application/json',
            'User-Agent': 'Tandoor-Webhook',
            'X-Tandoor-Event': event.name,
            'X-Tandoor-Delivery': str(event.payload.get('id', '')),
        })
        if self._config.webhook_secret:
            timestamp = int(time.time())
            headers['X-Tandoor-Signature'] = f't={timestamp},v1={sign_body(self._config.webhook_secret, timestamp, body)}'
        return headers

    async def deliver(self, event: EventDTO, retry: Optional[bool] = None) -> Tuple[Optional[int], Optional[str]]:
        """
        send an event to the configured URL
        :param event: event to send
        :param retry: retry failed deliveries, defaults to True for all events except timer events
        :return: (HTTP status or None, error message or None) of the last attempt
        """
        if retry is None:
            retry = not event.name.startswith('timer.')
        delays = RETRY_DELAYS_SECONDS if retry else ()

        body = self.build_body(event)
        status, error = None, None
        for attempt in range(len(delays) + 1):
            if attempt > 0:
                await asyncio.sleep(delays[attempt - 1])
            headers = self.build_headers(event, body)  # new signature timestamp per attempt
            try:
                async with ClientSession(timeout=ClientTimeout(total=TIMEOUT_SECONDS)) as session:
                    async with session.post(self._config.url, data=body, headers=headers) as response:
                        status, error = response.status, None
                        if response.status < 400:
                            self._logger.debug(f"delivered {event.name} ({event.payload.get('id')}) with status {status}")
                            return status, None
                        error = f'HTTP {response.status}'
                        if response.status < 500 and response.status != 429:
                            break  # client errors other than rate limiting won't succeed on retry
            except (ClientError, asyncio.TimeoutError) as e:
                status, error = None, f'{type(e).__name__}: {e}'
        self._logger.warning(f"failed to deliver {event.name} ({event.payload.get('id')}) to {self._config.name}: {error}")
        return status, error

    async def on_event(self, event: EventDTO) -> None:
        if not event_matches(event.name, self._config.webhook_events):
            return
        await self.deliver(event)

    # shopping list events are not sent as webhooks yet (planned with the common events)
    async def on_shopping_list_entry_created(self, instance: ShoppingListEntryDTO) -> None:
        pass

    async def on_shopping_list_entry_updated(self, instance: ShoppingListEntryDTO) -> None:
        pass

    async def on_shopping_list_entry_deleted(self, instance: ShoppingListEntryDTO) -> None:
        pass

    async def close(self) -> None:
        pass
