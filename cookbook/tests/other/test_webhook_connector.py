import hashlib
import hmac
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import pytest_asyncio
from aiohttp import web

from cookbook.connectors.connector import EventDTO
from cookbook.connectors.webhook import Webhook, event_matches, sign_body
from cookbook.models import ConnectorConfig


@pytest.mark.parametrize("event,patterns,expected", [
    ('timer.started', ['timer.started'], True),
    ('timer.started', ['timer.*'], True),
    ('timer.started', ['*'], True),
    ('timer.started', ['timer.paused'], False),
    ('timer.started', ['recipe.*'], False),
    ('timerx.started', ['timer.*'], False),
    ('timer.started', [], False),
    ('timer.started', None, False),
])
def test_event_matches(event, patterns, expected):
    assert event_matches(event, patterns) is expected


def make_config(url, **kwargs):
    # plain object instead of a model, the connector only reads attributes
    defaults = {'name': 'test', 'url': url, 'webhook_events': ['*'], 'webhook_payload': ConnectorConfig.PAYLOAD_FULL, 'webhook_secret': None, 'webhook_headers': {}}
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def make_event(name='timer.started'):
    return EventDTO(space=None, name=name, payload={'id': 'evt-1', 'event': name, 'data': {'timer': {'id': 't'}, 'recipe': {'id': 1, 'name': 'Gravy'}}},
                    minimal_data={'timer': {'id': 't'}, 'recipe': {'id': 1}})


@pytest_asyncio.fixture
async def receiver():
    """
    local HTTP server that records requests and answers with the queued status codes (default 200)
    """
    received = []
    statuses = []

    async def handler(request):
        received.append({'headers': dict(request.headers), 'body': await request.read()})
        return web.Response(status=statuses.pop(0) if statuses else 200)

    app = web.Application()
    app.router.add_post('/hook', handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    yield SimpleNamespace(url=f'http://127.0.0.1:{port}/hook', received=received, statuses=statuses)
    await runner.cleanup()


@pytest.mark.asyncio
async def test_delivery_headers_and_signature(receiver):
    webhook = Webhook(make_config(receiver.url, webhook_secret='s3cret', webhook_headers={'Authorization': 'Bearer abc'}))
    status, error = await webhook.deliver(make_event())

    assert (status, error) == (200, None)
    request = receiver.received[0]
    assert request['headers']['Content-Type'] == 'application/json'
    assert request['headers']['X-Tandoor-Event'] == 'timer.started'
    assert request['headers']['X-Tandoor-Delivery'] == 'evt-1'
    assert request['headers']['Authorization'] == 'Bearer abc'

    signature = dict(p.split('=', 1) for p in request['headers']['X-Tandoor-Signature'].split(','))
    expected = hmac.new(b's3cret', f"{signature['t']}.".encode() + request['body'], hashlib.sha256).hexdigest()
    assert signature['v1'] == expected == sign_body('s3cret', int(signature['t']), request['body'])
    assert json.loads(request['body'])['data']['recipe']['name'] == 'Gravy'


@pytest.mark.asyncio
async def test_no_signature_without_secret(receiver):
    await Webhook(make_config(receiver.url)).deliver(make_event())
    assert 'X-Tandoor-Signature' not in receiver.received[0]['headers']


@pytest.mark.asyncio
async def test_minimal_payload(receiver):
    await Webhook(make_config(receiver.url, webhook_payload=ConnectorConfig.PAYLOAD_MINIMAL)).deliver(make_event())
    assert json.loads(receiver.received[0]['body'])['data'] == {'timer': {'id': 't'}, 'recipe': {'id': 1}}


@pytest.mark.asyncio
async def test_timer_events_are_not_retried(receiver):
    receiver.statuses.extend([500, 500, 500])
    with patch('cookbook.connectors.webhook.RETRY_DELAYS_SECONDS', (0, 0)):
        status, error = await Webhook(make_config(receiver.url)).deliver(make_event('timer.started'))
    assert (status, error) == (500, 'HTTP 500')
    assert len(receiver.received) == 1


@pytest.mark.asyncio
async def test_other_events_are_retried(receiver):
    receiver.statuses.extend([500, 503])
    with patch('cookbook.connectors.webhook.RETRY_DELAYS_SECONDS', (0, 0)):
        status, error = await Webhook(make_config(receiver.url)).deliver(make_event('webhook.test'))
    assert (status, error) == (200, None)
    assert len(receiver.received) == 3


@pytest.mark.asyncio
async def test_client_errors_are_not_retried(receiver):
    receiver.statuses.extend([404])
    with patch('cookbook.connectors.webhook.RETRY_DELAYS_SECONDS', (0, 0)):
        status, error = await Webhook(make_config(receiver.url)).deliver(make_event('webhook.test'))
    assert status == 404
    assert len(receiver.received) == 1


@pytest.mark.asyncio
async def test_unreachable_receiver():
    status, error = await Webhook(make_config('http://127.0.0.1:9/hook')).deliver(make_event())
    assert status is None
    assert error


@pytest.mark.asyncio
async def test_on_event_respects_subscriptions(receiver):
    webhook = Webhook(make_config(receiver.url, webhook_events=['timer.paused']))
    await webhook.on_event(make_event('timer.started'))
    await webhook.on_event(make_event('timer.paused'))
    assert [r['headers']['X-Tandoor-Event'] for r in receiver.received] == ['timer.paused']
