import json
from io import BytesIO

import pytest
from django.contrib import auth
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
from django.urls import reverse
from django_scopes import scopes_disabled
from PIL import Image

from cookbook.models import Food, Recipe, ShareLink, Unit, Keyword
from cookbook.tests.conftest import get_random_json_recipe, validate_recipe

LIST_URL = 'api:recipe-list'
DETAIL_URL = 'api:recipe-detail'


def create_test_image(file_format):
    image = Image.new('RGB', (1, 1), color='red')
    image_file = BytesIO()
    image.save(image_file, format=file_format)
    return image_file.getvalue()


def upload_recipe_image(client, recipe, filename, content, content_type):
    return client.put(
        reverse('api:recipe-image', args=[recipe.pk]),
        encode_multipart(BOUNDARY, {'image': SimpleUploadedFile(filename, content, content_type=content_type)}),
        content_type=MULTIPART_CONTENT,
    )


# TODO need to add extensive tests against recipe search to go through all of the combinations of parameters
# probably needs to include a far more extensive set of initial recipes to effectively test results
# and to ensure that all parts of the code are exercised.
# TODO should probably consider adding code coverage plugin to the test suite
@pytest.mark.parametrize("arg", [
    ['a_u', 403],
    ['g1_s1', 200],
    ['u1_s1', 200],
    ['a1_s1', 200],
])
def test_list_permission(arg, request):
    c = request.getfixturevalue(arg[0])
    assert c.get(reverse(LIST_URL)).status_code == arg[1]


def test_list_space(recipe_1_s1, u1_s1, u1_s2, space_2):
    assert len(json.loads(u1_s1.get(reverse(LIST_URL)).content)['results']) == 1
    assert len(json.loads(u1_s2.get(reverse(LIST_URL)).content)['results']) == 0

    # test for space filter
    with scopes_disabled():
        recipe_1_s1.space = space_2
        recipe_1_s1.save()

    assert len(json.loads(u1_s1.get(reverse(LIST_URL)).content)['results']) == 0
    assert len(json.loads(u1_s2.get(reverse(LIST_URL)).content)['results']) == 1

    # test for private recipe filter
    with scopes_disabled():
        recipe_1_s1.created_by = auth.get_user(u1_s1)
        recipe_1_s1.private = True
        recipe_1_s1.save()

    assert len(json.loads(u1_s1.get(reverse(LIST_URL)).content)['results']) == 0
    assert len(json.loads(u1_s2.get(reverse(LIST_URL)).content)['results']) == 0

    with scopes_disabled():
        recipe_1_s1.created_by = auth.get_user(u1_s2)
        recipe_1_s1.save()

    assert len(json.loads(u1_s2.get(reverse(LIST_URL)).content)['results']) == 1


def test_share_permission(recipe_1_s1, ext_recipe_1_s1, u1_s1, u1_s2, u2_s1, a_u, space_1):
    # Same space user can access
    assert u1_s1.get(reverse(DETAIL_URL, args=[recipe_1_s1.pk])).status_code == 200
    # Different space user cannot access without share link
    assert u1_s2.get(reverse(DETAIL_URL, args=[recipe_1_s1.pk])).status_code == 404

    with scopes_disabled():
        # Create share link via API
        r = u1_s1.get(reverse('api_share_link', args=[recipe_1_s1.pk]))
        assert r.status_code == 200
        share = ShareLink.objects.filter(recipe=recipe_1_s1).first()

    # Anonymous can access with share link
    assert a_u.get(reverse(DETAIL_URL, args=[recipe_1_s1.pk]) + f'?share={share.uuid}').status_code == 200
    # Same space can access with share link
    assert u1_s1.get(reverse(DETAIL_URL, args=[recipe_1_s1.pk]) + f'?share={share.uuid}').status_code == 200
    # CORE FIX: Different space can access with share link (issue #1238)
    assert u1_s2.get(reverse(DETAIL_URL, args=[recipe_1_s1.pk]) + f'?share={share.uuid}').status_code == 200

    # Test private recipe scenarios
    with scopes_disabled():
        recipe_1_s1.created_by = auth.get_user(u1_s1)
        recipe_1_s1.private = True
        recipe_1_s1.save()

        ext_recipe_1_s1.created_by = auth.get_user(u1_s1)
        ext_recipe_1_s1.private = True
        ext_recipe_1_s1.save()

    # Private recipe still accessible with share link
    assert a_u.get(reverse(DETAIL_URL, args=[recipe_1_s1.pk]) + f'?share={share.uuid}').status_code == 200
    assert u1_s1.get(reverse(DETAIL_URL, args=[recipe_1_s1.pk]) + f'?share={share.uuid}').status_code == 200
    assert u2_s1.get(reverse(DETAIL_URL, args=[recipe_1_s1.pk]) + f'?share={share.uuid}').status_code == 200
    # Private recipe NOT accessible without share link (non-owner)
    assert u2_s1.get(reverse(DETAIL_URL, args=[recipe_1_s1.pk])).status_code == 403

    # Private recipe NOT accessible through utility endpoints (non-owner)
    assert u2_s1.get(reverse('api_get_recipe_file', args=[recipe_1_s1.pk])).status_code == 403
    assert u2_s1.get(reverse('api_get_external_file_link', args=[ext_recipe_1_s1.pk])).status_code == 403
    assert u2_s1.get(reverse('api_share_link', args=[recipe_1_s1.pk])).status_code == 403

    # Private recipe shared with user IS accessible
    with scopes_disabled():
        recipe_1_s1.shared.add(auth.get_user(u2_s1))
        recipe_1_s1.save()

        ext_recipe_1_s1.shared.add(auth.get_user(u2_s1))
        ext_recipe_1_s1.save()

    assert u2_s1.get(reverse(DETAIL_URL, args=[recipe_1_s1.pk])).status_code == 200
    assert u2_s1.get(reverse('api_get_recipe_file', args=[recipe_1_s1.pk])).status_code == 200
    assert u2_s1.get(reverse('api_get_external_file_link', args=[ext_recipe_1_s1.pk])).status_code == 200
    assert u2_s1.get(reverse('api_share_link', args=[recipe_1_s1.pk])).status_code == 200


def test_recipe_image_content_type_cannot_set_html_extension(recipe_1_s1, u1_s1):
    image = create_test_image('GIF') + b'<html><script>window.pwned = true</script></html>'
    response = upload_recipe_image(u1_s1, recipe_1_s1, 'image.gif', image, 'text/html')

    assert response.status_code == 200
    with scopes_disabled():
        recipe_1_s1.refresh_from_db()
        assert recipe_1_s1.image.name.endswith('.gif')
        with recipe_1_s1.image.open('rb') as stored_image:
            assert b'<html>' not in stored_image.read()


def test_recipe_image_rejects_non_image(recipe_1_s1, u1_s1):
    response = upload_recipe_image(u1_s1, recipe_1_s1, 'image.gif', b'<html><script>alert(1)</script></html>', 'text/html')

    assert response.status_code == 400
    with scopes_disabled():
        recipe_1_s1.refresh_from_db()
        assert not recipe_1_s1.image


def test_recipe_image_extension_comes_from_image_content(recipe_1_s1, u1_s1):
    response = upload_recipe_image(u1_s1, recipe_1_s1, 'image.jpg', create_test_image('PNG'), 'image/jpeg')

    assert response.status_code == 200
    with scopes_disabled():
        recipe_1_s1.refresh_from_db()
        assert recipe_1_s1.image.name.endswith('.png')


def test_share_link_is_read_only(u1_s1, u2_s1, recipe_1_s1):
    # A share link grants read access. It must not authorize writes for a user
    # who has no other rights to a private recipe (GHSA-284w-8f8v-4fvv).
    with scopes_disabled():
        recipe_1_s1.created_by = auth.get_user(u1_s1)
        recipe_1_s1.private = True
        recipe_1_s1.save()
        r = u1_s1.get(reverse('api_share_link', args=[recipe_1_s1.pk]))
        assert r.status_code == 200
        share = ShareLink.objects.filter(recipe=recipe_1_s1).first()

    url = reverse(DETAIL_URL, args=[recipe_1_s1.pk]) + f'?share={share.uuid}'
    body = json.dumps({'name': 'renamed-via-share'})

    # Read access through the link still works for a non-owner
    assert u2_s1.get(url).status_code == 200

    # Writes through the link are refused for a non-owner
    assert u2_s1.patch(url, body, content_type='application/json').status_code == 403
    assert u2_s1.put(url, body, content_type='application/json').status_code == 403
    assert u2_s1.delete(url).status_code == 403
    with scopes_disabled():
        assert Recipe.objects.get(pk=recipe_1_s1.pk).name != 'renamed-via-share'

    # The owner can still write through the link
    assert u1_s1.patch(url, body, content_type='application/json').status_code == 200


def test_share_permission_invalid(recipe_1_s1, u1_s2):
    """Test that invalid share links are properly rejected with 404 to avoid leaking existence."""
    import uuid
    # Invalid UUID format - cross-space user should get 404 (not 403, to avoid leaking existence)
    r = u1_s2.get(reverse(DETAIL_URL, args=[recipe_1_s1.pk]) + '?share=invalid-uuid')
    assert r.status_code == 404

    # Valid UUID but non-existent share link - also 404
    r = u1_s2.get(reverse(DETAIL_URL, args=[recipe_1_s1.pk]) + f'?share={uuid.uuid4()}')
    assert r.status_code == 404


@pytest.mark.parametrize("arg", [
    ['a_u', 403],
    ['g1_s1', 403],
    ['u1_s1', 200],
    ['a1_s1', 200],
    ['g1_s2', 403],
    ['u1_s2', 404],
    ['a1_s2', 404],
])
def test_update(arg, request, recipe_1_s1):
    with scopes_disabled():
        c = request.getfixturevalue(arg[0])
        j = get_random_json_recipe()
        r = c.patch(
            reverse(
                DETAIL_URL,
                args={recipe_1_s1.id}
            ),
            j,
            content_type='application/json'
        )
        assert r.status_code == arg[1]
        if r.status_code == 200:
            validate_recipe(j, json.loads(r.content))


def test_update_share(u1_s1, u2_s1, u1_s2, recipe_1_s1):
    # with scopes_disabled():
    r = u1_s1.patch(
        reverse(
            DETAIL_URL,
            args={recipe_1_s1.id}
        ),
        {'shared': [{'id': auth.get_user(u1_s2).pk, 'username': auth.get_user(u1_s2).username}, {'id': auth.get_user(u2_s1).pk, 'username': auth.get_user(u2_s1).username}]},
        content_type='application/json'
    )
    response = json.loads(r.content)
    assert r.status_code == 200
    assert len(response['shared']) == 1
    assert response['shared'][0]['id'] == auth.get_user(u2_s1).pk


def test_update_private_recipe(u1_s1, u2_s1, recipe_1_s1):
    r = u1_s1.patch(reverse(DETAIL_URL, args={recipe_1_s1.id}), {'name': 'test1'}, content_type='application/json')
    assert r.status_code == 200

    with scopes_disabled():
        recipe_1_s1.private = True
        recipe_1_s1.created_by = auth.get_user(u1_s1)
        recipe_1_s1.save()

    r = u1_s1.patch(reverse(DETAIL_URL, args={recipe_1_s1.id}), {'name': 'test2'}, content_type='application/json')
    assert r.status_code == 200

    r = u2_s1.patch(reverse(DETAIL_URL, args={recipe_1_s1.id}), {'name': 'test3'}, content_type='application/json')
    assert r.status_code == 403


@pytest.mark.parametrize("arg", [
    ['a_u', 403],
    ['g1_s1', 403],
    ['u1_s1', 201],
    ['a1_s1', 201],
])
def test_add(arg, request, u1_s2):
    x = 0
    while x < 2:
        c = request.getfixturevalue(arg[0])
        j = get_random_json_recipe()
        r = c.post(
            reverse(LIST_URL), j, content_type='application/json'
        )
        response = json.loads(r.content)
        print(r.content)
        assert r.status_code == arg[1]
        if r.status_code == 201:
            # id can change when running multiple tests, changed to validate name
            validate_recipe(j, json.loads(r.content))
            r = c.get(reverse(DETAIL_URL, args={response['id']}))
            assert r.status_code == 200
            r = u1_s2.get(reverse(DETAIL_URL, args={response['id']}))
            assert r.status_code == 404
        x += 1


def test_delete(u1_s1, u1_s2, u2_s1, recipe_1_s1, recipe_2_s1):
    with scopes_disabled():
        r = u1_s2.delete(reverse(DETAIL_URL, args={recipe_1_s1.id}))
        assert r.status_code == 404

        r = u1_s1.delete(reverse(DETAIL_URL, args={recipe_1_s1.id}))

        assert r.status_code == 204
        assert not Recipe.objects.filter(pk=recipe_1_s1.id).exists()

        recipe_2_s1.created_by = auth.get_user(u1_s1)
        recipe_2_s1.private = True
        recipe_2_s1.save()

        r = u2_s1.delete(reverse(DETAIL_URL, args={recipe_2_s1.id}))
        assert r.status_code == 403

        r = u1_s1.delete(reverse(DETAIL_URL, args={recipe_2_s1.id}))
        assert r.status_code == 204


def test_food_properties_skipped_on_create(u1_s1, space_1):
    """
    Issue #4356: food_properties skipped on CREATE, returned on GET.

    CREATE skips expensive food_properties computation (returns {}) to avoid
    N+1 query timeouts. GET returns full computed values.
    """
    from cookbook.models import PropertyType, Property

    with scopes_disabled():
        unit = Unit.objects.create(name='gram', base_unit='g', space=space_1)
        prop_type = PropertyType.objects.create(name='Calories', unit='kcal', space=space_1)
        food = Food.objects.create(name='Test Food', space=space_1, properties_food_amount=100, properties_food_unit=unit)
        Property.objects.create(food=food, property_type=prop_type, property_amount=50, space=space_1)

    recipe_data = {
        "name": "Test Recipe",
        "steps": [{"instruction": "Mix", "ingredients": [{"food": {"name": "Test Food"}, "unit": {"name": "gram"}, "amount": 100}]}]
    }

    # CREATE returns empty food_properties
    r = u1_s1.post(reverse(LIST_URL), recipe_data, content_type='application/json')
    assert r.status_code == 201
    response = json.loads(r.content)
    assert response['food_properties'] == {}

    # GET returns computed food_properties
    r = u1_s1.get(reverse(DETAIL_URL, args=[response['id']]))
    assert r.status_code == 200
    get_response = json.loads(r.content)
    assert len(get_response['food_properties']) > 0


def test_batch_update_keywords(u1_s1, space_1, space_2, recipe_1_s1):
    with scopes_disabled():
        kw1 = Keyword.objects.create(name='Keyword 1', space=space_1)
        kw2 = Keyword.objects.create(name='Keyword 2', space=space_1)
        kw_foreign = Keyword.objects.create(name='Foreign Keyword', space=space_2)

    # Add keywords (foreign keyword must be ignored)
    r = u1_s1.put(
        reverse('api:recipe-batch-update'),
        {'recipes': [recipe_1_s1.id], 'keywords_add': [kw1.id, kw_foreign.id]},
        content_type='application/json',
    )
    assert r.status_code == 200

    with scopes_disabled():
        assert recipe_1_s1.keywords.filter(id=kw1.id).exists()
        assert not recipe_1_s1.keywords.filter(id=kw_foreign.id).exists()

    # Set keywords
    r = u1_s1.put(
        reverse('api:recipe-batch-update'),
        {'recipes': [recipe_1_s1.id], 'keywords_set': [kw2.id, kw_foreign.id]},
        content_type='application/json',
    )
    assert r.status_code == 200

    with scopes_disabled():
        assert recipe_1_s1.keywords.filter(id=kw2.id).exists()
        assert not recipe_1_s1.keywords.filter(id=kw1.id).exists()
        assert not recipe_1_s1.keywords.filter(id=kw_foreign.id).exists()

    # Remove keyword
    r = u1_s1.put(
        reverse('api:recipe-batch-update'),
        {'recipes': [recipe_1_s1.id], 'keywords_remove': [kw2.id]},
        content_type='application/json',
    )
    assert r.status_code == 200

    with scopes_disabled():
        assert not recipe_1_s1.keywords.filter(id=kw2.id).exists()

    # Remove all keywords
    recipe_1_s1.keywords.add(kw1)
    r = u1_s1.put(
        reverse('api:recipe-batch-update'),
        {'recipes': [recipe_1_s1.id], 'keywords_remove_all': True},
        content_type='application/json',
    )
    assert r.status_code == 200

    with scopes_disabled():
        assert recipe_1_s1.keywords.count() == 0


def test_private_recipe_nested_permission(u1_s1, u2_s1, space_1, space_2, recipe_1_s1, recipe_2_s1, recipe_1_s2):
    private_step_id = 0
    private_recipe = recipe_2_s1
    with scopes_disabled():
        private_recipe.private = True
        private_recipe.created_by = auth.get_user(u2_s1)
        private_recipe.save()
        private_step_id = private_recipe.steps.first().id
        normal_step_id = recipe_1_s1.steps.first().id
        space2_step_id = recipe_1_s2.steps.first().id

        private_ingredient_id = private_recipe.steps.first().ingredients.first().id
        normal_ingredient_id = recipe_1_s1.steps.first().ingredients.first().id
        space2_ingredient_id = recipe_1_s2.steps.first().ingredients.first().id

    # steps from other spaces are silently dropped instead of rejected
    r = u1_s1.patch(reverse(DETAIL_URL, args={recipe_1_s1.id}), {'steps': [{'id': space2_step_id, 'name': 'space2_step_id', 'ingredients': []}, ]}, content_type='application/json')
    assert r.status_code == 200
    with scopes_disabled():
        assert not recipe_1_s1.steps.filter(id=space2_step_id).exists()
        assert recipe_1_s2.steps.get(id=space2_step_id).name != 'space2_step_id'

    r = u1_s1.patch(reverse(DETAIL_URL, args={recipe_1_s1.id}), {'steps': [{'id': private_step_id, 'name': 'private_step_id', 'ingredients': []}, ]},
                    content_type='application/json')
    assert r.status_code == 400

    r = u1_s1.patch(reverse(DETAIL_URL, args={recipe_1_s1.id}), {'steps': [{'id': normal_step_id, 'name': 'normal_step_id', 'ingredients': []}, ]}, content_type='application/json')
    assert r.status_code == 200

    r = u1_s1.patch(reverse(DETAIL_URL, args={recipe_1_s1.id}),
                    {'steps': [{'id': normal_step_id, 'name': 'normal_step_id', 'ingredients': [{'id': space2_ingredient_id, 'note': 'space2_ingredient_id'}]}, ]},
                    content_type='application/json')
    assert r.status_code == 200
    with scopes_disabled():
        assert not recipe_1_s1.steps.filter(ingredients__id=space2_ingredient_id).exists()
        assert recipe_1_s2.steps.get(id=space2_step_id).ingredients.get(id=space2_ingredient_id).note != 'space2_ingredient_id'

    r = u1_s1.patch(reverse(DETAIL_URL, args={recipe_1_s1.id}),
                    {'steps': [{'id': normal_step_id, 'name': 'normal_step_id', 'ingredients': [{'id': private_ingredient_id, 'note': 'private_ingredient_id'}]}, ]},
                    content_type='application/json')
    assert r.status_code == 400

    r = u1_s1.patch(reverse(DETAIL_URL, args={recipe_1_s1.id}),
                    {'steps': [{'id': normal_step_id, 'name': 'normal_step_id', 'ingredients': [{'id': normal_ingredient_id, 'note': 'normal_ingredient_id'}]}, ]},
                    content_type='application/json')
    assert r.status_code == 200
