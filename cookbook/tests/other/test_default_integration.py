import json
from decimal import Decimal

import pytest
from django.contrib import auth
from django.test import RequestFactory
from django_scopes import scope

from cookbook.integration.default import Default
from cookbook.models import Property, PropertyType, Recipe


@pytest.fixture
def default_integration(u1_s1):
    request = RequestFactory().get('/')
    request.user = auth.get_user(u1_s1)
    request.space = request.user.userspace_set.first().space
    with scope(space=request.space):
        yield Default(request, 'DEFAULT')


def create_recipe(request):
    return Recipe.objects.create(name='Tart', servings=2, working_time=0, waiting_time=0, internal=True, created_by=request.user, space=request.space)


def test_recipe_properties_survive_export_and_import(default_integration):
    space = default_integration.request.space
    recipe = create_recipe(default_integration.request)
    energy = PropertyType.objects.create(name='Energy', unit='kcal', space=space)
    fiber = PropertyType.objects.create(name='Fiber', unit='g', space=space)
    recipe.properties.add(
        Property.objects.create(property_type=energy, property_amount=Decimal('480.5'), space=space),
        Property.objects.create(property_type=fiber, property_amount=None, space=space),
    )

    _, exported = default_integration.get_file_from_recipe(recipe)
    imported = default_integration.decode_recipe(exported)

    assert imported.pk != recipe.pk
    assert set(imported.properties.values_list('property_type', 'property_amount')) == {(energy.pk, Decimal('480.5')), (fiber.pk, None)}
    # the import gets its own properties, editing it must not change the original recipe
    assert not set(imported.properties.values_list('pk', flat=True)) & set(recipe.properties.values_list('pk', flat=True))


def test_import_creates_missing_property_type(default_integration):
    recipe = create_recipe(default_integration.request)
    data = json.loads(default_integration.get_file_from_recipe(recipe)[1])
    data['properties'] = [{'property_amount': 12, 'property_type': {'name': 'Protein', 'unit': 'g'}}]

    imported = default_integration.decode_recipe(json.dumps(data))

    prop = imported.properties.get()
    assert (prop.property_type.name, prop.property_type.unit, prop.property_amount) == ('Protein', 'g', 12)
    assert prop.property_type.space == default_integration.request.space


def test_import_export_without_properties(default_integration):
    recipe = create_recipe(default_integration.request)
    data = json.loads(default_integration.get_file_from_recipe(recipe)[1])
    data.pop('properties', None)

    imported = default_integration.decode_recipe(json.dumps(data))

    assert imported.name == 'Tart'
    assert imported.properties.count() == 0
