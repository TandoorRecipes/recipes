"""Tests for the Meilisearch search method, with the Meilisearch client mocked."""
from unittest import mock

import pytest
from django.contrib import auth
from django.urls import reverse
from django_scopes import scopes_disabled
from meilisearch.errors import MeilisearchCommunicationError
from rest_framework.exceptions import ValidationError

from cookbook.helper import meilisearch_helper
from cookbook.models import SearchFields, SearchPreference
from cookbook.serializer import SearchPreferenceSerializer
from cookbook.tests.factories import FoodFactory, IngredientFactory, KeywordFactory, RecipeFactory, StepFactory
from cookbook.tests.other.conftest import do_search

MEILI_URL = 'http://meilisearch:7700'


@pytest.fixture(autouse=True)
def clear_pending():
    # on_commit callbacks never run inside test transactions, so queued ids would leak between tests
    meilisearch_helper._pending.ids = set()


@pytest.fixture
def meili_enabled(settings):
    settings.MEILISEARCH_URL = MEILI_URL
    settings.MEILISEARCH_INDEX = 'recipes'


@pytest.fixture
def meili_index():
    with mock.patch.object(meilisearch_helper, '_index') as index:
        yield index.return_value


@pytest.fixture
def meili_user(u1_s1):
    user = auth.get_user(u1_s1)
    pref = user.searchpreference
    pref.search = SearchPreference.MEILISEARCH
    pref.meilisearch.set(SearchFields.objects.filter(name__in=['Name', 'Ingredients']))
    pref.icontains.set(SearchFields.objects.filter(name='Name'))
    pref.save()
    return user


class TestMeilisearchSearch:

    def test_results_follow_meili_hits_and_score(self, meili_enabled, meili_index, meili_user, u1_s1, space_1, make_search_request):
        r1, r2, r3 = RecipeFactory.create_batch(3, space=space_1, steps__count=0, keywords__count=0)
        meili_index.search.return_value = {'hits': [{'id': r2.id, '_rankingScore': 0.9}, {'id': r1.id, '_rankingScore': 0.4}]}

        results = list(do_search(make_search_request(u1_s1), space_1, query='anything').values_list('id', flat=True))

        assert results == [r2.id, r1.id]
        query, params = meili_index.search.call_args.args
        assert query == 'anything'
        assert params['filter'] == f'space = {space_1.id}'
        assert sorted(params['attributesToSearchOn']) == ['ingredients', 'name']

    def test_no_hits_returns_nothing(self, meili_enabled, meili_index, meili_user, u1_s1, space_1, make_search_request):
        RecipeFactory.create(space=space_1, name='pancakes', steps__count=0, keywords__count=0)
        meili_index.search.return_value = {'hits': []}

        assert do_search(make_search_request(u1_s1), space_1, query='pancakes').count() == 0

    def test_hits_outside_queryset_are_dropped(self, meili_enabled, meili_index, meili_user, u1_s1, space_1, space_2, make_search_request):
        own = RecipeFactory.create(space=space_1, steps__count=0, keywords__count=0)
        other = RecipeFactory.create(space=space_2, steps__count=0, keywords__count=0)
        meili_index.search.return_value = {'hits': [{'id': other.id, '_rankingScore': 1.0}, {'id': own.id, '_rankingScore': 0.5}]}

        results = set(do_search(make_search_request(u1_s1), space_1, query='x').values_list('id', flat=True))

        assert results == {own.id}

    def test_falls_back_to_database_search_when_meili_fails(self, meili_enabled, meili_index, meili_user, u1_s1, space_1, make_search_request):
        r1 = RecipeFactory.create(space=space_1, name='pancakes', steps__count=0, keywords__count=0)
        RecipeFactory.create(space=space_1, name='waffles', steps__count=0, keywords__count=0)
        meili_index.search.side_effect = MeilisearchCommunicationError('down')

        results = set(do_search(make_search_request(u1_s1), space_1, query='pancake').values_list('id', flat=True))

        assert results == {r1.id}

    def test_falls_back_when_not_configured(self, settings, meili_index, meili_user, u1_s1, space_1, make_search_request):
        settings.MEILISEARCH_URL = ''
        r1 = RecipeFactory.create(space=space_1, name='pancakes', steps__count=0, keywords__count=0)

        results = set(do_search(make_search_request(u1_s1), space_1, query='pancake').values_list('id', flat=True))

        assert results == {r1.id}
        meili_index.search.assert_not_called()


class TestMeilisearchIndexSync:

    def test_recipe_save_syncs_on_commit(self, meili_enabled, meili_index, space_1, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=True):
            recipe = RecipeFactory.create(space=space_1, name='pancakes', steps__count=0, keywords__count=0)

        documents = [d for c in meili_index.add_documents.call_args_list for d in c.args[0]]
        assert recipe.id in {d['id'] for d in documents}

    def test_recipe_delete_removes_document(self, meili_enabled, meili_index, space_1, django_capture_on_commit_callbacks):
        recipe = RecipeFactory.create(space=space_1, steps__count=0, keywords__count=0)
        recipe_id = recipe.id
        with django_capture_on_commit_callbacks(execute=True):
            with scopes_disabled():
                recipe.delete()

        meili_index.delete_documents.assert_called_with([recipe_id])

    def test_ingredient_added_to_step_reindexes_recipe(self, meili_enabled, meili_index, space_1, django_capture_on_commit_callbacks):
        with scopes_disabled():
            recipe = RecipeFactory.create(space=space_1, steps__count=0, keywords__count=0)
            step = StepFactory.create(space=space_1, ingredients__count=0)
            recipe.steps.add(step)
            food = FoodFactory.create(name='flour', space=space_1)
            with django_capture_on_commit_callbacks(execute=True):
                step.ingredients.add(IngredientFactory.create(food=food, space=space_1))

        document = meili_index.add_documents.call_args.args[0][0]
        assert document['id'] == recipe.id
        assert document['ingredients'] == ['flour']

    def test_batch_update_reindexes_recipes(self, meili_enabled, meili_index, u1_s1, space_1, recipe_1_s1, django_capture_on_commit_callbacks):
        with scopes_disabled():
            keyword = KeywordFactory.create(name='brunch', space=space_1)
        with django_capture_on_commit_callbacks(execute=True):
            r = u1_s1.put(reverse('api:recipe-batch-update'), {'recipes': [recipe_1_s1.id], 'keywords_add': [keyword.id], 'clear_description': True},
                          content_type='application/json')
        assert r.status_code == 200

        document = next(d for d in meili_index.add_documents.call_args.args[0] if d['id'] == recipe_1_s1.id)
        assert 'brunch' in document['keywords']
        assert document['description'] == ''

    def test_nothing_queued_when_disabled(self, settings, meili_index, space_1, django_capture_on_commit_callbacks):
        settings.MEILISEARCH_URL = ''
        with django_capture_on_commit_callbacks(execute=True) as callbacks:
            RecipeFactory.create(space=space_1, steps__count=0, keywords__count=0)

        assert meilisearch_helper._flush not in callbacks
        meili_index.add_documents.assert_not_called()

    def test_document_contents(self, space_1):
        with scopes_disabled():
            recipe = RecipeFactory.create(space=space_1, name='Pancakes', description='fluffy', steps__count=0, keywords__count=0)
            step = StepFactory.create(space=space_1, instruction='mix well', ingredients__count=0)
            step.ingredients.add(IngredientFactory.create(food=FoodFactory.create(name='egg', space=space_1), space=space_1))
            recipe.steps.add(step)
            recipe.keywords.add(KeywordFactory.create(name='breakfast', space=space_1))
            document = meilisearch_helper.recipe_document(recipe)

        assert document['id'] == recipe.id
        assert document['space'] == space_1.id
        assert document['name'] == 'Pancakes'
        assert document['description'] == 'fluffy'
        assert document['instructions'] == ['mix well']
        assert document['ingredients'] == ['egg']
        assert document['keywords'] == ['breakfast']


class TestMeilisearchPreference:

    def test_rejected_when_not_configured(self, settings):
        settings.MEILISEARCH_URL = ''
        with pytest.raises(ValidationError):
            SearchPreferenceSerializer().validate_search(SearchPreference.MEILISEARCH)

    def test_accepted_when_configured(self, meili_enabled):
        assert SearchPreferenceSerializer().validate_search(SearchPreference.MEILISEARCH) == SearchPreference.MEILISEARCH
