import uuid
from datetime import timedelta
from typing import Any, Dict, Optional

from django.db.models import Q
from django.utils import timezone

from cookbook.connectors.connector import EventDTO
from cookbook.connectors.webhook import event_matches
from cookbook.models import ConnectorConfig, Recipe, Space, Step, User

TIMER_EVENTS = ('timer.started', 'timer.paused', 'timer.resumed', 'timer.adjusted', 'timer.stopped', 'timer.finished')
TIMER_STATES = ('running', 'paused', 'stopped', 'finished')
TEST_EVENT = 'webhook.test'

DEFAULT_TIMER_STATE = {
    'timer.started': 'running',
    'timer.paused': 'paused',
    'timer.resumed': 'running',
    'timer.adjusted': 'running',
    'timer.stopped': 'stopped',
    'timer.finished': 'finished',
}


def has_webhook_for_event(space: Space, event: str) -> bool:
    """
    check if any enabled webhook of the space is subscribed to the event, so payloads are only built when needed
    """
    for events in ConnectorConfig.objects.filter(space=space, type=ConnectorConfig.WEBHOOK, enabled=True).values_list('webhook_events', flat=True):
        if event_matches(event, events):
            return True
    return False


def build_envelope(event: str, space: Space, user: User, data: Dict[str, Any], occurred_at=None) -> Dict[str, Any]:
    occurred_at = occurred_at or timezone.localtime(timezone.now())
    return {
        'id': str(uuid.uuid4()),
        'event': event,
        'occurred_at': occurred_at.isoformat(timespec='seconds'),
        'space': {'id': space.id, 'name': space.name},
        'user': {'id': user.id, 'username': user.username, 'display_name': user.get_user_display_name().strip()},
        'data': data,
    }


def get_visible_recipe_for_step(user: User, space: Space, step: Step, recipe_id: Optional[int]) -> Optional[Recipe]:
    """
    the recipe the timer belongs to: the given recipe if it contains the step (directly or as a sub recipe step), otherwise the recipe of the step.
    Only recipes the user is allowed to see are returned.
    """
    recipes = Recipe.objects.filter(space=space).filter(Q(private=False) | (Q(private=True) & (Q(created_by=user) | Q(shared=user)))).distinct()
    if recipe_id is not None:
        recipe = recipes.filter(pk=recipe_id).first()
        if recipe is not None:
            return recipe
    return recipes.filter(steps=step).first()


def build_timer_event(request, event: str, timer: Dict[str, Any], step: Step, recipe: Optional[Recipe], step_number: Optional[int] = None) -> EventDTO:
    """
    build a timer event; times are computed with the server clock so a wrong client clock does not matter
    """
    now = timezone.localtime(timezone.now())
    remaining = timer['remaining_seconds']
    total = timer['total_seconds']
    state = timer.get('state') or DEFAULT_TIMER_STATE[event]

    recipe_steps = list(recipe.steps.order_by('order', 'pk').values_list('pk', flat=True)) if recipe else []
    if step_number is None and step.pk in recipe_steps:
        step_number = recipe_steps.index(step.pk) + 1

    name = timer.get('name') or step.name or (f'Step {step_number}' if step_number else 'Step')

    timer_data = {
        'id': timer['id'],
        'name': name,
        'state': state,
        # effective start: now minus the time that has run so far (pauses are not counted)
        'started_at': (now - timedelta(seconds=max(0, total - remaining))).isoformat(timespec='seconds'),
        'ends_at': (now + timedelta(seconds=remaining)).isoformat(timespec='seconds') if state == 'running' else None,
        'remaining_seconds': remaining,
        'total_seconds': total,
        'step_seconds': timer['step_seconds'],
    }

    recipe_data = None
    if recipe:
        recipe_data = {
            'id': recipe.id,
            'name': recipe.name,
            'url': request.build_absolute_uri(f'/recipe/{recipe.id}'),
            'image_url': request.build_absolute_uri(recipe.image.url) if recipe.image else None,
        }

    step_data = {'id': step.id, 'name': step.name, 'number': step_number, 'total_steps': len(recipe_steps) or None}

    data = {'timer': timer_data, 'recipe': recipe_data, 'step': step_data}
    # timers are not stored on the server, so the minimal payload still contains the timer
    minimal_data = {'timer': timer_data, 'recipe': {'id': recipe.id} if recipe else None, 'step': {'id': step.id}}

    return EventDTO(space=request.space, name=event, payload=build_envelope(event, request.space, request.user, data, occurred_at=now), minimal_data=minimal_data)


def build_test_event(request) -> EventDTO:
    data = {'message': 'This is a test event sent from Tandoor.'}
    return EventDTO(space=request.space, name=TEST_EVENT, payload=build_envelope(TEST_EVENT, request.space, request.user, data), minimal_data=data)
