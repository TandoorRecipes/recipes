import json
from datetime import timedelta

import pytest
from django.contrib import auth
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone
from django_scopes import scopes_disabled

from cookbook.models import ShoppingListEntry, Household, UserSpace, ShoppingList, ShoppingListRecipe
from cookbook.tests.factories import ShoppingListEntryFactory, MealPlanFactory, RecipeFactory, FoodFactory

LIST_URL = 'api:shoppinglistentry-list'
DETAIL_URL = 'api:shoppinglistentry-detail'


@pytest.fixture
def sle(space_1, u1_s1):
    user = auth.get_user(u1_s1)
    return ShoppingListEntryFactory.create_batch(10,
                                                 space=space_1,
                                                 created_by=user)


@pytest.fixture
def sle_2(request):
    try:
        params = request.param  # request.param is a magic variable
    except AttributeError:
        params = {}
    u = request.getfixturevalue(params.get('user', 'u1_s1'))
    user = auth.get_user(u)
    count = params.get('count', 10)
    return ShoppingListEntryFactory.create_batch(
        count,
        space=user.userspace_set.filter(active=1).first().space,
        created_by=user)


@pytest.mark.parametrize("arg", [
    ['a_u', 403],
    ['g1_s1', 200],
    ['u1_s1', 200],
    ['a1_s1', 200],
])
def test_list_permission(arg, request):
    c = request.getfixturevalue(arg[0])
    assert c.get(reverse(LIST_URL)).status_code == arg[1]


def test_list_space(sle, u1_s1, u1_s2, space_2):
    assert json.loads(u1_s1.get(reverse(LIST_URL)).content)['count'] == 10
    assert json.loads(u1_s2.get(reverse(LIST_URL)).content)['count'] == 0

    with scopes_disabled():
        e = ShoppingListEntry.objects.first()
        e.space = space_2
        e.save()

    assert json.loads(u1_s1.get(reverse(LIST_URL)).content)['count'] == 9
    assert json.loads(u1_s2.get(reverse(LIST_URL)).content)['count'] == 0


def test_get_detail(u1_s1, sle):
    r = u1_s1.get(reverse(DETAIL_URL, args={sle[0].id}))
    assert json.loads(r.content)['id'] == sle[0].id


@pytest.mark.parametrize("arg", [
    ['a_u', 403],
    ['g1_s1', 404],
    ['u1_s1', 200],
    ['a1_s1', 404],
    ['g1_s2', 404],
    ['u1_s2', 404],
    ['a1_s2', 404],
])
def test_update(arg, request, sle):
    c = request.getfixturevalue(arg[0])
    new_val = float(sle[0].amount + 1)
    r = c.patch(reverse(DETAIL_URL, args={sle[0].id}), {'amount': new_val},
                content_type='application/json')
    assert r.status_code == arg[1]
    if r.status_code == 200:
        response = json.loads(r.content)
        assert response['amount'] == new_val


@pytest.mark.parametrize("arg", [
    ['a_u', 403],
    ['g1_s1', 201],
    ['u1_s1', 201],
    ['a1_s1', 201],
])
def test_add(arg, request, sle):
    c = request.getfixturevalue(arg[0])
    r = c.post(reverse(LIST_URL), {
        'food': {
            'id': sle[0].food.__dict__['id'],
            'name': sle[0].food.__dict__['name'],
        },
        'amount': 1
    },
               content_type='application/json')
    response = json.loads(r.content)
    print(r.content)
    assert r.status_code == arg[1]
    if r.status_code == 201:
        assert response['food']['id'] == sle[0].food.pk


def test_delete(u1_s1, u1_s2, sle):
    r = u1_s2.delete(reverse(DETAIL_URL, args={sle[0].id}))
    assert r.status_code == 404

    r = u1_s1.delete(reverse(DETAIL_URL, args={sle[0].id}))

    assert r.status_code == 204


@pytest.mark.parametrize("shared, count, sle_2", [
    ('g1_s1', 20, {
        'user': 'g1_s1'
    }),
    ('g1_s2', 10, {
        'user': 'g1_s2'
    }),
    ('u2_s1', 20, {
        'user': 'u2_s1'
    }),
    ('u1_s2', 10, {
        'user': 'u1_s2'
    }),
    ('a1_s1', 20, {
        'user': 'a1_s1'
    }),
    ('a1_s2', 10, {
        'user': 'a1_s2'
    }),
],
                         indirect=['sle_2'])
def test_sharing(request, shared, count, sle_2, sle, u1_s1, space_1):
    user = auth.get_user(u1_s1)
    shared_client = request.getfixturevalue(shared)
    shared_user = auth.get_user(shared_client)

    # confirm shared user can't access shopping list items created by u1_s1
    assert json.loads(u1_s1.get(reverse(LIST_URL)).content)['count'] == 10
    assert json.loads(shared_client.get(
        reverse(LIST_URL)).content)['count'] == 10

    with scopes_disabled():
        household = Household.objects.create(name='test', space=space_1)
        UserSpace.objects.filter(user=user).update(household=household)
        UserSpace.objects.filter(user=shared_user).update(household=household)

    # confirm sharing user only sees their shopping list
    assert json.loads(u1_s1.get(reverse(LIST_URL)).content)['count'] == count
    r = shared_client.get(reverse(LIST_URL))
    # confirm shared user sees their list and the list that's shared with them
    assert json.loads(r.content)['count'] == count

    # test shared user can mark complete
    x = shared_client.patch(reverse(DETAIL_URL, args={sle[0].id}),
                            {'checked': True},
                            content_type='application/json')
    r = json.loads(shared_client.get(reverse(LIST_URL)).content)
    assert r['count'] == count
    # count unchecked entries
    if not x.status_code == 404:
        count = count - 1
    assert [x['checked'] for x in r['results']].count(False) == count
    # test shared user can delete
    x = shared_client.delete(reverse(DETAIL_URL, args={sle[1].id}))
    r = json.loads(shared_client.get(reverse(LIST_URL)).content)
    assert r['count'] == count
    # count unchecked entries
    if not x.status_code == 404:
        count = count - 1
    assert [x['checked'] for x in r['results']].count(False) == count


def test_recent(sle, u1_s1):
    user = auth.get_user(u1_s1)
    user.userpreference.shopping_recent_days = 7  # hardcoded API limit 14 days
    user.userpreference.save()

    today_start = timezone.now().replace(hour=0, minute=0, second=0)

    # past_date within recent_days threshold
    past_date = today_start - timedelta(
        days=user.userpreference.shopping_recent_days - 1)
    sle[0].checked = True
    sle[0].completed_at = past_date
    sle[0].save()

    r = json.loads(u1_s1.get(f'{reverse(LIST_URL)}?recent=1').content)
    assert r['count'] == 10
    assert [x['checked'] for x in r['results']].count(False) == 9

    # past_date outside recent_days threshold
    past_date = today_start - timedelta(
        days=user.userpreference.shopping_recent_days + 2)
    sle[0].completed_at = past_date
    sle[0].save()

    r = json.loads(u1_s1.get(f'{reverse(LIST_URL)}?recent=1').content)
    assert r['count'] == 9
    assert [x['checked'] for x in r['results']].count(False) == 9

    # user preference moved to include entry again
    user.userpreference.shopping_recent_days = user.userpreference.shopping_recent_days + 4
    user.userpreference.save()

    r = json.loads(u1_s1.get(f'{reverse(LIST_URL)}?recent=1').content)
    assert r['count'] == 10
    assert [x['checked'] for x in r['results']].count(False) == 9

# TODO test auto onhand


def test_bulk_shopping_lists(u1_s1, space_1, space_2, sle):
    with scopes_disabled():
        list1 = ShoppingList.objects.create(name='List 1', space=space_1)
        list_foreign = ShoppingList.objects.create(name='Foreign List', space=space_2)

    entry_ids = [sle[0].id, sle[1].id]

    # Add shopping lists (foreign list should be ignored)
    r = u1_s1.post(
        reverse('api:shoppinglistentry-bulk'),
        {'ids': entry_ids, 'shopping_lists_add': [list1.id, list_foreign.id]},
        content_type='application/json',
    )
    assert r.status_code == 200

    with scopes_disabled():
        assert sle[0].shopping_lists.filter(id=list1.id).exists()
        assert not sle[0].shopping_lists.filter(id=list_foreign.id).exists()
        assert sle[1].shopping_lists.filter(id=list1.id).exists()

    # Set shopping lists
    r = u1_s1.post(
        reverse('api:shoppinglistentry-bulk'),
        {'ids': [sle[0].id], 'shopping_lists_set': [list1.id, list_foreign.id]},
        content_type='application/json',
    )
    assert r.status_code == 200

    with scopes_disabled():
        assert sle[0].shopping_lists.filter(id=list1.id).exists()
        assert not sle[0].shopping_lists.filter(id=list_foreign.id).exists()

    # Remove shopping lists
    r = u1_s1.post(
        reverse('api:shoppinglistentry-bulk'),
        {'ids': [sle[0].id], 'shopping_lists_remove': [list1.id]},
        content_type='application/json',
    )
    assert r.status_code == 200

    with scopes_disabled():
        assert not sle[0].shopping_lists.filter(id=list1.id).exists()

    # Remove all shopping lists
    sle[0].shopping_lists.add(list1)
    r = u1_s1.post(
        reverse('api:shoppinglistentry-bulk'),
        {'ids': [sle[0].id, sle[1].id], 'shopping_lists_remove_all': True},
        content_type='application/json',
    )
    assert r.status_code == 200

    with scopes_disabled():
        assert sle[0].shopping_lists.count() == 0
        assert sle[1].shopping_lists.count() == 0


@pytest.fixture
def foreign_list_recipe(space_1, u1_s1):
    cache.clear()
    user = auth.get_user(u1_s1)
    with scopes_disabled():
        recipe = RecipeFactory(space=space_1, created_by=user, private=True)
        mealplan = MealPlanFactory(space=space_1, created_by=user, recipe=recipe)
        slr = ShoppingListRecipe.objects.create(space=space_1, created_by=user, mealplan=mealplan, recipe=recipe)
        food = FoodFactory(space=space_1)
    return slr, mealplan, food


@pytest.mark.parametrize('arg', ['u2_s1', 'g1_s1'])
def test_add_foreign_list_recipe(request, arg, foreign_list_recipe):
    c = request.getfixturevalue(arg)
    slr, mealplan, food = foreign_list_recipe
    r = c.post(reverse(LIST_URL), {'food': {'id': food.id, 'name': food.name}, 'amount': 1, 'list_recipe': slr.id}, content_type='application/json')
    assert r.status_code == 400
    with scopes_disabled():
        assert not ShoppingListEntry.objects.filter(list_recipe=slr).exists()


def test_add_foreign_mealplan_id(u2_s1, foreign_list_recipe):
    slr, mealplan, food = foreign_list_recipe
    r = u2_s1.post(reverse(LIST_URL), {'food': {'id': food.id, 'name': food.name}, 'amount': 1, 'mealplan_id': mealplan.id}, content_type='application/json')
    assert r.status_code == 201
    response = json.loads(r.content)
    assert response['list_recipe'] is None
    assert response['list_recipe_data'] is None
    with scopes_disabled():
        assert ShoppingListRecipe.objects.filter(mealplan=mealplan).count() == 1
        assert not ShoppingListEntry.objects.filter(list_recipe=slr).exists()


def test_update_foreign_list_recipe(u2_s1, space_1, foreign_list_recipe):
    slr, mealplan, food = foreign_list_recipe
    with scopes_disabled():
        entry = ShoppingListEntryFactory(space=space_1, created_by=auth.get_user(u2_s1))
    r = u2_s1.patch(reverse(DETAIL_URL, args={entry.id}), {'list_recipe': slr.id}, content_type='application/json')
    assert r.status_code == 400
    with scopes_disabled():
        entry.refresh_from_db()
        assert entry.list_recipe is None


def test_add_household_mealplan(u1_s1, u2_s1, space_1):
    cache.clear()
    user = auth.get_user(u1_s1)
    member = auth.get_user(u2_s1)
    with scopes_disabled():
        household = Household.objects.create(name='test', space=space_1)
        UserSpace.objects.filter(user__in=[user, member], space=space_1).update(household=household)
        recipe = RecipeFactory(space=space_1, created_by=user, private=False)
        mealplan = MealPlanFactory(space=space_1, created_by=user, recipe=recipe)
        slr = ShoppingListRecipe.objects.create(space=space_1, created_by=user, mealplan=mealplan, recipe=recipe)
        food = FoodFactory(space=space_1)

    r = u2_s1.post(reverse(LIST_URL), {'food': {'id': food.id, 'name': food.name}, 'amount': 1, 'mealplan_id': mealplan.id}, content_type='application/json')
    assert r.status_code == 201
    response = json.loads(r.content)
    assert response['list_recipe'] == slr.id
    assert response['list_recipe_data']['meal_plan_data']['id'] == mealplan.id

    r = u2_s1.post(reverse(LIST_URL), {'food': {'id': food.id, 'name': food.name}, 'amount': 1, 'list_recipe': slr.id}, content_type='application/json')
    assert r.status_code == 201
    assert json.loads(r.content)['list_recipe'] == slr.id
