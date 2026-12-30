import logging
import threading

import meilisearch
from django.conf import settings
from django.db import transaction
from django_scopes import scopes_disabled
from meilisearch.errors import MeilisearchError

logger = logging.getLogger(__name__)

FIELD_MAP = {
    'name': 'name',
    'description': 'description',
    'steps__instruction': 'instructions',
    'steps__ingredients__food__name': 'ingredients',
    'steps__ingredients__unit__name': 'units',
    'keywords__name': 'keywords',
}
# order defines attribute ranking priority
SEARCHABLE_ATTRIBUTES = ['name', 'keywords', 'ingredients', 'description', 'instructions', 'units']
MAX_HITS = 1000

_pending = threading.local()


def enabled():
    return bool(settings.MEILISEARCH_URL)


def _client():
    return meilisearch.Client(settings.MEILISEARCH_URL, settings.MEILI_MASTER_KEY or None, timeout=5)


def _index():
    return _client().index(settings.MEILISEARCH_INDEX)


def recipe_document(recipe):
    steps = list(recipe.steps.all())
    ingredients = [i for s in steps for i in s.ingredients.all()]
    return {
        'id': recipe.id,
        'space': recipe.space_id,
        'name': recipe.name,
        'description': recipe.description or '',
        'instructions': [s.instruction for s in steps if s.instruction],
        'ingredients': sorted({i.food.name for i in ingredients if i.food}),
        'units': sorted({i.unit.name for i in ingredients if i.unit}),
        'keywords': [k.name for k in recipe.keywords.all()],
    }


def configure_index():
    """Create the index if needed and apply its settings. Returns the last task so callers can wait for it."""
    client = _client()
    client.wait_for_task(client.create_index(settings.MEILISEARCH_INDEX, {'primaryKey': 'id'}).task_uid)
    index = client.index(settings.MEILISEARCH_INDEX)
    index.update_filterable_attributes(['space'])
    return index.update_searchable_attributes(SEARCHABLE_ATTRIBUTES)


def sync_recipes(ids):
    """Upsert the given recipes into the index and remove those that no longer exist. Returns the last task or None."""
    from cookbook.models import Recipe

    with scopes_disabled():
        recipes = Recipe.objects.filter(id__in=ids).prefetch_related('keywords', 'steps__ingredients__food', 'steps__ingredients__unit')
        documents = [recipe_document(r) for r in recipes]
    index = _index()
    task = None
    if documents:
        task = index.add_documents(documents, primary_key='id')
    if missing := set(ids) - {d['id'] for d in documents}:
        task = index.delete_documents(list(missing))
    return task


def queue_recipes(ids):
    """Sync the given recipe ids once the current transaction commits."""
    ids = set(ids)
    if not ids:
        return
    if not hasattr(_pending, 'ids'):
        _pending.ids = set()
    _pending.ids |= ids
    transaction.on_commit(_flush)


def _flush():
    ids, _pending.ids = getattr(_pending, 'ids', set()), set()
    if not ids:
        return
    try:
        sync_recipes(ids)
    except MeilisearchError as e:
        logger.warning('Meilisearch index update failed, run "manage.py meilisearch_reindex" to resync: %s', e)


def search(string, space_id, attributes):
    """Return [(recipe_id, ranking_score)] best match first, or None if Meilisearch is unavailable."""
    params = {
        'filter': f'space = {int(space_id)}',
        'showRankingScore': True,
        'limit': MAX_HITS,
        'attributesToRetrieve': ['id'],
    }
    if attributes:
        params['attributesToSearchOn'] = attributes
    try:
        result = _index().search(string, params)
    except MeilisearchError as e:
        logger.warning('Meilisearch search failed, falling back to database search: %s', e)
        return None
    return [(hit['id'], hit['_rankingScore']) for hit in result['hits']]
