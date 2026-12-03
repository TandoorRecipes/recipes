import json
from datetime import datetime
from unittest.mock import patch

import pytest
from django.contrib import auth
from django.urls import reverse
from django_scopes import scopes_disabled

from cookbook.connectors.connector import EventDTO
from cookbook.models import ConnectorConfig

URL = 'api_timer_event'
TEST_URL = 'api:connectorconfig-test'


def steps_of(recipe):
    with scopes_disabled():
        return list(recipe.steps.order_by('order', 'pk'))


def timer_body(step, event='timer.started', recipe=None, **timer):
    body = {
        'event': event,
        'timer': {'id': 'a3e9b7c0', 'remaining_seconds': 600, 'total_seconds': 600, 'step_seconds': 600, **timer},
        'step_id': step.id,
    }
    if recipe is not None:
        body['recipe_id'] = recipe.id
    return body


@pytest.fixture()
def webhook_s1(space_1, u1_s1):
    return ConnectorConfig.objects.create(
        name='Webhook 1', type=ConnectorConfig.WEBHOOK, url='http://127.0.0.1:9/hook', webhook_events=['timer.*'], enabled=True,
        created_by=auth.get_user(u1_s1), space=space_1)


@pytest.mark.parametrize("arg", [
    ['a_u', 403],
    ['g1_s1', 202],
    ['u1_s1', 202],
    ['a1_s1', 202],
    ['u1_s2', 404],
])
def test_permission(arg, request, recipe_1_s1):
    c = request.getfixturevalue(arg[0])
    r = c.post(reverse(URL), timer_body(steps_of(recipe_1_s1)[0]), content_type='application/json')
    assert r.status_code == arg[1]


def test_not_queued_without_webhook(recipe_1_s1, u1_s1):
    with patch('cookbook.views.api.ConnectorManager.add_event', return_value=True) as add_event:
        r = u1_s1.post(reverse(URL), timer_body(steps_of(recipe_1_s1)[0]), content_type='application/json')
    assert r.status_code == 202
    assert json.loads(r.content) == {'id': None, 'queued': False}
    add_event.assert_not_called()


def test_not_queued_for_other_events(recipe_1_s1, u1_s1, webhook_s1):
    with scopes_disabled():
        webhook_s1.webhook_events = ['timer.finished']
        webhook_s1.save()
    with patch('cookbook.views.api.ConnectorManager.add_event', return_value=True) as add_event:
        r = u1_s1.post(reverse(URL), timer_body(steps_of(recipe_1_s1)[0]), content_type='application/json')
    assert json.loads(r.content)['queued'] is False
    add_event.assert_not_called()


def test_not_queued_when_connectors_disabled(recipe_1_s1, u1_s1, webhook_s1):
    with patch('cookbook.views.api.ConnectorManager.add_event', return_value=False):
        r = u1_s1.post(reverse(URL), timer_body(steps_of(recipe_1_s1)[0]), content_type='application/json')
    assert json.loads(r.content) == {'id': None, 'queued': False}


def test_invalid_event(recipe_1_s1, u1_s1, webhook_s1):
    r = u1_s1.post(reverse(URL), timer_body(steps_of(recipe_1_s1)[0], event='timer.exploded'), content_type='application/json')
    assert r.status_code == 400


def test_private_recipe_of_other_user(recipe_1_s1, u2_s1, webhook_s1):
    with scopes_disabled():
        recipe_1_s1.private = True
        recipe_1_s1.save()
    r = u2_s1.post(reverse(URL), timer_body(steps_of(recipe_1_s1)[0], recipe=recipe_1_s1), content_type='application/json')
    assert r.status_code == 404


def test_started_payload(recipe_1_s1, u1_s1, webhook_s1, space_1):
    steps = steps_of(recipe_1_s1)
    with patch('cookbook.views.api.ConnectorManager.add_event', return_value=True) as add_event:
        r = u1_s1.post(reverse(URL), timer_body(steps[1], recipe=recipe_1_s1, remaining_seconds=300, total_seconds=360), content_type='application/json')
    assert r.status_code == 202
    response = json.loads(r.content)
    assert response['queued'] is True

    event: EventDTO = add_event.call_args.args[0]
    assert event.name == 'timer.started'
    assert event.space == space_1
    payload = event.payload
    assert payload['id'] == response['id']
    assert payload['event'] == 'timer.started'
    assert payload['space'] == {'id': space_1.id, 'name': space_1.name}
    assert payload['user']['username'] == auth.get_user(u1_s1).username

    timer = payload['data']['timer']
    assert timer['state'] == 'running'
    assert timer['name'] == steps[1].name
    assert timer['remaining_seconds'] == 300
    assert timer['total_seconds'] == 360
    started_at = datetime.fromisoformat(timer['started_at'])
    ends_at = datetime.fromisoformat(timer['ends_at'])
    occurred_at = datetime.fromisoformat(payload['occurred_at'])
    assert (occurred_at - started_at).total_seconds() == 60
    assert (ends_at - occurred_at).total_seconds() == 300

    assert payload['data']['recipe']['id'] == recipe_1_s1.id
    assert payload['data']['recipe']['url'].endswith(f'/recipe/{recipe_1_s1.id}')
    assert payload['data']['step'] == {'id': steps[1].id, 'name': steps[1].name, 'number': 2, 'total_steps': 2}

    assert event.minimal_data == {'timer': timer, 'recipe': {'id': recipe_1_s1.id}, 'step': {'id': steps[1].id}}


def test_paused_has_no_end(recipe_1_s1, u1_s1, webhook_s1):
    with patch('cookbook.views.api.ConnectorManager.add_event', return_value=True) as add_event:
        u1_s1.post(reverse(URL), timer_body(steps_of(recipe_1_s1)[0], event='timer.paused'), content_type='application/json')
    timer = add_event.call_args.args[0].payload['data']['timer']
    assert timer['state'] == 'paused'
    assert timer['ends_at'] is None


def test_step_without_name(recipe_1_s1, u1_s1, webhook_s1):
    step = steps_of(recipe_1_s1)[0]
    with scopes_disabled():
        step.name = ''
        step.save()
    with patch('cookbook.views.api.ConnectorManager.add_event', return_value=True) as add_event:
        u1_s1.post(reverse(URL), timer_body(step), content_type='application/json')
    assert add_event.call_args.args[0].payload['data']['timer']['name'] == 'Step 1'


@pytest.mark.parametrize("arg", [
    ['u1_s1', 403],
    ['a1_s1', 200],
    ['a1_s2', 404],
])
def test_send_test_event(arg, request, webhook_s1):
    c = request.getfixturevalue(arg[0])

    async def deliver(self, event, retry=None):
        assert event.name == 'webhook.test'
        assert retry is False
        return 204, None

    with patch('cookbook.connectors.webhook.Webhook.deliver', deliver):
        r = c.post(reverse(TEST_URL, args=[webhook_s1.id]))
    assert r.status_code == arg[1]
    if r.status_code == 200:
        assert json.loads(r.content) == {'ok': True, 'status': 204, 'error': None}


def test_send_test_event_home_assistant(a1_s1, u1_s1, space_1):
    config = ConnectorConfig.objects.create(name='HA', url='http://ha/', token='t', todo_entity='todo.x', created_by=auth.get_user(u1_s1), space=space_1)
    r = a1_s1.post(reverse(TEST_URL, args=[config.id]))
    assert r.status_code == 400


def test_secret_and_headers_write_only(a1_s1, webhook_s1):
    r = a1_s1.patch(reverse('api:connectorconfig-detail', args=[webhook_s1.id]),
                    {'webhook_secret': 's3cret', 'webhook_headers': {'Authorization': 'Bearer x'}, 'webhook_events': ['timer.*', 'timer.started']},
                    content_type='application/json')
    assert r.status_code == 200
    response = json.loads(r.content)
    assert 'webhook_secret' not in response
    assert 'webhook_headers' not in response
    assert response['webhook_events'] == ['timer.*', 'timer.started']
    with scopes_disabled():
        webhook_s1.refresh_from_db()
    assert webhook_s1.webhook_secret == 's3cret'
    assert webhook_s1.webhook_headers == {'Authorization': 'Bearer x'}


def test_invalid_url(a1_s1, webhook_s1):
    r = a1_s1.patch(reverse('api:connectorconfig-detail', args=[webhook_s1.id]), {'url': 'ftp://example.com'}, content_type='application/json')
    assert r.status_code == 400
