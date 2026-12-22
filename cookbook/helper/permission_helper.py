import inspect
import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import OperationalError, connection, transaction
from django.http import Http404, HttpResponseRedirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.translation import gettext as _
from django_scopes import scopes_disabled
from oauth2_provider.contrib.rest_framework import TokenHasReadWriteScope, TokenHasScope
from oauth2_provider.models import AccessToken
from oauth2_provider.settings import oauth2_settings
from rest_framework import permissions
from rest_framework.permissions import SAFE_METHODS
import random
from cookbook.models import Recipe, ShareLink, UserSpace, Space, InviteLink, Step


def get_allowed_groups(groups_required):
    """
    Builds a list of all groups equal or higher to the provided groups
    This means checking for guest will also allow admins to access
    :param groups_required: list or tuple of groups
    :return: tuple of groups
    """
    groups_allowed = tuple(groups_required)
    if 'guest' in groups_required:
        groups_allowed = groups_allowed + ('user', 'admin')
    if 'user' in groups_required:
        groups_allowed = groups_allowed + ('admin',)
    return groups_allowed


def has_group_permission(request, groups, no_cache=False):
    """
    Tests if a given user is member of a certain group (or any higher group)
    Superusers always bypass permission checks.
    Unauthenticated users can't be member of any group thus always return false.
    :param no_cache: (optional) do not return cached results, always check against DB
    :param request: the django request checking permission for
    :param groups: list or tuple of groups the user should be checked for
    :return: True if user is in allowed groups, false otherwise
    """
    if not request.user.is_authenticated or getattr(request, 'space', None) is None:
        return False

    groups_allowed = get_allowed_groups(groups)

    CACHE_KEY = f'GROUP_CACHE_{request.user.pk}_{request.space.pk}'
    user_groups = cache.get(CACHE_KEY, default=None)

    if no_cache or user_groups is None:
        # always reset to invalidate should a cache exist
        user_groups = []
        if user_space := request.user.userspace_set.filter(active=True):
            if len(user_space) == 1:  # more than one active space is not supported and should error
                user_groups = user_space.first().groups.values_list('name', flat=True)

    cache.set(CACHE_KEY, user_groups, timeout=30)

    for group in user_groups:
        if group in groups_allowed:
            return True

    return False


def is_object_owner(user, obj):
    """
    Tests if a given user is the owner of a given object
    test performed by checking user against the objects user
    and create_by field (if exists)
    :param user django auth user object
    :param obj any object that should be tested
    :return: true if user is owner of object, false otherwise
    """
    if not user.is_authenticated:
        return False
    try:
        return obj.get_owner() == 'orphan' or obj.get_owner() == user
    except Exception:
        return False


def is_space_owner(user, obj):
    """
    Tests if a given user is the owner the space of a given object
    :param user django auth user object
    :param obj any object that should be tested
    :return: true if user is owner of the objects space, false otherwise
    """
    if not user.is_authenticated:
        return False
    try:
        return obj.get_space().get_owner() == user
    except Exception:
        return False


def is_object_shared(user, obj):
    """
    Tests if a given user is shared for a given object
    test performed by checking user against the objects shared table
    :param user django auth user object
    :param obj any object that should be tested
    :return: true if user is shared for object, false otherwise
    """
    # TODO this could be improved/cleaned up by adding
    #      share checks for relevant objects
    if not user.is_authenticated:
        return False
    return user in obj.get_shared()


def is_object_household(user, obj):
    """
    Tests if a given user is in the same household as the owener of the given object
    :param user django auth user object
    :param obj any object that should be tested
    :return: true if user is in the same household for object, false otherwise
    """
    # TODO this could be improved/cleaned up by adding
    #      share checks for relevant objects
    if not user.is_authenticated:
        return False
    return UserSpace.objects.filter(user=user, space=obj.space, household__in=obj.get_owner().userspace_set.values_list('household_id', flat=True)).exists()


def get_household_user_ids(user_space):
    """
    Return user IDs sharing the same household, or just the user's own ID if no household.
    Results are cached for 5 minutes per space/household (or space/user if no household).
    :param user_space: UserSpace instance (e.g. request.user_space)
    :return: list of user IDs
    """
    if user_space is None:
        return []

    if user_space.household_id:
        cache_key = f'household_user_ids_{user_space.space_id}_{user_space.household_id}'
    else:
        cache_key = f'household_user_ids_{user_space.space_id}_user_{user_space.user_id}'

    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    if user_space.household_id:
        result = set(UserSpace.objects.filter(space=user_space.space, household=user_space.household).values_list('user_id', flat=True))
    else:
        result = {user_space.user_id}

    result = list(result)
    cache.set(cache_key, result, timeout=5 * 60)
    return result


def invalidate_household_cache(user_space):
    """Delete the cached household_user_ids for a UserSpace's household."""
    if user_space.household_id:
        cache.delete(f'household_user_ids_{user_space.space_id}_{user_space.household_id}')


def share_link_valid(recipe, share):
    """
    Verifies the validity of a share uuid
    :param recipe: recipe object
    :param share: share uuid
    :return: true if a share link with the given recipe and uuid exists
    """
    try:
        CACHE_KEY = f'recipe_share_{recipe.pk}_{share}'
        if c := cache.get(CACHE_KEY, False):
            return c

        # validate if the share exists directly for the given recipe
        if link := ShareLink.objects.filter(recipe=recipe, uuid=share, abuse_blocked=False).first():
            if 0 < settings.SHARING_LIMIT < link.request_count and not link.space.no_sharing_limit:
                return False
            link.request_count += 1
            link.save()
            cache.set(CACHE_KEY, True, timeout=3)
            return True

        # validate if the share exists for a parent recipe
        for step in Step.objects.filter(step_recipe=recipe):
            for parent_recipe in step.recipe_set.all():
                if link := ShareLink.objects.filter(recipe=parent_recipe, uuid=share, abuse_blocked=False).first():
                    if 0 < settings.SHARING_LIMIT < link.request_count and not link.space.no_sharing_limit:
                        return False
                    link.request_count += 1
                    link.save()
                    return True

        return False
    except ValidationError:
        return False


# Django Views


class GroupRequiredMixin(object):
    """
        groups_required - list of strings, required param
    """

    groups_required = None

    def dispatch(self, request, *args, **kwargs):
        if not has_group_permission(request, self.groups_required):
            if not request.user.is_authenticated:
                messages.add_message(request, messages.ERROR, _('You are not logged in and therefore cannot view this page!'))
                return HttpResponseRedirect(reverse_lazy('account_login') + '?next=' + request.path)
            else:
                messages.add_message(request, messages.ERROR, _('You do not have the required permissions to view this page!'))
                return HttpResponseRedirect(reverse_lazy('index'))
        try:
            obj = self.get_object()
            if obj.get_space() != request.space:
                messages.add_message(request, messages.ERROR, _('You do not have the required permissions to view this page!'))
                return HttpResponseRedirect(reverse_lazy('index'))
        except AttributeError:
            pass

        return super(GroupRequiredMixin, self).dispatch(request, *args, **kwargs)


class OwnerRequiredMixin(object):

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            messages.add_message(request, messages.ERROR,
                                 _('You are not logged in and therefore cannot view this page!'))
            return HttpResponseRedirect(reverse_lazy('account_login') + '?next=' + request.path)
        else:
            if not is_object_owner(request.user, self.get_object()):
                messages.add_message(request, messages.ERROR,
                                     _('You cannot interact with this object as it is not owned by you!'))
                return HttpResponseRedirect(reverse('index'))

        try:
            obj = self.get_object()
            if not request.user.userspace.filter(space=obj.get_space()).exists():
                messages.add_message(request, messages.ERROR,
                                     _('You do not have the required permissions to view this page!'))
                return HttpResponseRedirect(reverse_lazy('index'))
        except AttributeError:
            pass

        return super(OwnerRequiredMixin, self).dispatch(request, *args, **kwargs)


# Django Rest Framework Permission classes

class CustomIsOwner(permissions.BasePermission):
    """
    Custom permission class for django rest framework views
    verifies user has ownership over object
    (either user or created_by or user is request user)
    """
    message = _('You cannot interact with this object as it is not owned by you!')

    def has_permission(self, request, view):
        return request.user.is_authenticated

    def has_object_permission(self, request, view, obj):
        return is_object_owner(request.user, obj)


class CustomIsOwnerReadOnly(CustomIsOwner):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and request.method in SAFE_METHODS

    def has_object_permission(self, request, view, obj):
        return super().has_object_permission(request, view, obj) and request.method in SAFE_METHODS


class CustomIsOwnerDestroyOnly(CustomIsOwner):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and request.method == 'DELETE'

    def has_object_permission(self, request, view, obj):
        return super().has_object_permission(request, view, obj) and request.method == 'DELETE'


class CustomIsSpaceOwner(permissions.BasePermission):
    """
    Custom permission class for django rest framework views
    verifies if the user is the owner of the space the object belongs to
    """
    message = _('You cannot interact with this object as it is not owned by you!')

    def has_permission(self, request, view):
        return request.user.is_authenticated and request.space.created_by == request.user

    def has_object_permission(self, request, view, obj):
        return is_space_owner(request.user, obj)


# TODO function duplicate/too similar name
class CustomIsShared(permissions.BasePermission):
    """
    Custom permission class for django rest framework views
    verifies user is shared for the object he is trying to access
    """
    message = _('You cannot interact with this object as it is not owned by you!')

    def has_permission(self, request, view):
        return request.user.is_authenticated

    def has_object_permission(self, request, view, obj):
        return is_object_shared(request.user, obj)


class CustomIsHousehold(permissions.BasePermission):
    """
    Custom permission class for django rest framework views
    verifies user is in the same household as the object he is trying to access
    """
    message = _('You cannot interact with this object because you are not in the same household as the user who created it!')

    def has_permission(self, request, view):
        return request.user.is_authenticated

    def has_object_permission(self, request, view, obj):
        return is_object_household(request.user, obj)


class CustomIsGuest(permissions.BasePermission):
    """
    Custom permission class for django rest framework views
    verifies the user is member of at least the group: guest
    """
    message = _('You do not have the required permissions to view this page!')

    def has_permission(self, request, view):
        return has_group_permission(request, ['guest'])

    def has_object_permission(self, request, view, obj):
        return has_group_permission(request, ['guest'])


class CustomIsUser(permissions.BasePermission):
    """
    Custom permission class for django rest framework views
    verifies the user is member of at least the group: user
    """
    message = _('You do not have the required permissions to view this page!')

    def has_permission(self, request, view):
        return has_group_permission(request, ['user'])


class CustomIsAdmin(permissions.BasePermission):
    """
    Custom permission class for django rest framework views
    verifies the user is member of at least the group: admin
    """
    message = _('You do not have the required permissions to view this page!')

    def has_permission(self, request, view):
        return has_group_permission(request, ['admin'])


class CustomIsShare(permissions.BasePermission):
    """
    Custom permission class for django rest framework views
    verifies the requesting user provided a valid share link
    """
    message = _('You do not have the required permissions to view this page!')

    def has_permission(self, request, view):
        return request.method in SAFE_METHODS and 'pk' in view.kwargs

    def has_object_permission(self, request, view, obj):
        share = request.query_params.get('share', None)
        if share:
            return share_link_valid(obj, share)
        return False


def has_recipe_permission(request, recipe, allow_shared=True):
    """
    Custom permission class for recipe api endpoint
    :param request request that holds context data (especially space and share parameter)
    :param recipe to check permission for
    :param allow_shared if True, share links are allowed, default True
    """
    share = request.query_params.get('share', None)
    if share and request.method in SAFE_METHODS and allow_shared:
        if share_link_valid(recipe, share):
            return True
        # Invalid share link - check if user has normal access
        # If not, raise 404 to avoid leaking recipe existence
        if recipe.space != request.space:
            raise Http404()
        # User is in same space, fall through to normal permission check
    if recipe.private:
        return ((recipe.created_by == request.user) or (request.user in recipe.shared.all())) and recipe.space == request.space
    else:
        return ((has_group_permission(request, ['guest']) and request.method in SAFE_METHODS)
                or has_group_permission(request, ['user'])) and recipe.space == request.space


def has_meal_plan_permission(request, mealplan):
    household_ids = get_household_user_ids(request.user_space)

    if request.user == mealplan.created_by or mealplan.created_by_id in household_ids:
        if mealplan.recipe:
            return has_recipe_permission(request, mealplan.recipe)
        else:
            return True
    return False


class CustomRecipePermission(permissions.BasePermission):
    """
    Custom permission class for recipe api endpoint
    """
    message = _('You do not have the required permissions to view this page!')

    def has_permission(self, request, view):  # user is either at least a guest or a share link is given and the request is safe
        share = request.query_params.get('share', None)
        return ((has_group_permission(request, ['guest']) and request.method in SAFE_METHODS) or has_group_permission(
            request, ['user'])) or (share and request.method in SAFE_METHODS and 'pk' in view.kwargs)

    def has_object_permission(self, request, view, obj):
        return has_recipe_permission(request, obj)


class CustomAiProviderPermission(permissions.BasePermission):
    """
    Custom permission class for the AiProvider api endpoint
    users: can read all
    admins: can read and write
    superusers: can read and write + write providers without a space
    """
    message = _('You do not have the required permissions to view this page!')

    def has_permission(self, request, view):  # user is either at least a user and the request is safe
        return (has_group_permission(request, ['user']) and request.method in SAFE_METHODS) or (has_group_permission(request, ['admin']) or request.user.is_superuser)

    # editing of global providers allowed for superusers, space providers by admins and users can read only access
    def has_object_permission(self, request, view, obj):
        return ((obj.space is None and request.user.is_superuser)
                or (obj.space == request.space and has_group_permission(request, ['admin']))
                or (obj.space == request.space and has_group_permission(request, ['user']) and request.method in SAFE_METHODS))


class CustomUserPermission(permissions.BasePermission):
    """
    Custom permission class for user api endpoint
    """
    message = _('You do not have the required permissions to view this page!')

    def has_permission(self, request, view):  # a space filtered user list is visible for everyone
        return has_group_permission(request, ['guest'])

    def has_object_permission(self, request, view, obj):  # object write permissions are only available for user
        if request.method in SAFE_METHODS and 'pk' in view.kwargs and has_group_permission(request, ['guest']) and request.space in obj.userspace_set.all():
            return True
        elif request.user == obj:
            return True
        else:
            return False


class CustomTokenHasScope(TokenHasScope):
    """
    Custom implementation of Django OAuth Toolkit TokenHasScope class
    Only difference: if any other authentication method except OAuth2Authentication is used the scope check is ignored
    IMPORTANT: do not use this class without any other permission class as it will not check anything besides token scopes
    """

    def has_permission(self, request, view):
        if isinstance(request.auth, AccessToken):
            return super().has_permission(request, view)
        else:
            return request.user.is_authenticated


class CustomTokenHasReadWriteScope(TokenHasReadWriteScope):
    """
    Custom implementation of Django OAuth Toolkit TokenHasReadWriteScope class
    Only difference: if any other authentication method except OAuth2Authentication is used the scope check is ignored
    IMPORTANT: do not use this class without any other permission class as it will not check anything besides token scopes
    """

    def get_scopes(self, request, view):
        if request.method.upper() in SAFE_METHODS:
            read_write_scope = oauth2_settings.READ_SCOPE
        else:
            read_write_scope = oauth2_settings.WRITE_SCOPE

        return [read_write_scope]

    def has_permission(self, request, view):
        if isinstance(request.auth, AccessToken):
            return super().has_permission(request, view)
        else:
            return True


def above_space_limit(space):  # TODO add file storage limit
    """
    Test if the space has reached any limit (e.g. max recipes, users, ..)
    :param space: Space to test for limits
    :return: Tuple (True if above or equal any limit else false, message)
    """
    r_limit, r_msg = above_space_recipe_limit(space)
    u_limit, u_msg = above_space_user_limit(space)
    return r_limit or u_limit, (r_msg + ' ' + u_msg).strip()


def above_space_recipe_limit(space):
    """
    Test if a space has reached its recipe limit
    :param space: Space to test for limits
    :return: Tuple (True if above or equal limit else false, message)
    """
    limit = space.max_recipes != 0 and Recipe.objects.filter(space=space).count() >= space.max_recipes
    if limit:
        return True, _('You have reached the maximum number of recipes for your space.')
    return False, ''


def above_space_user_limit(space):
    """
    Test if a space has reached its user limit
    :param space: Space to test for limits
    :return: Tuple (True if above or equal limit else false, message)
    """
    limit = space.max_users != 0 and UserSpace.objects.filter(space=space).count() > space.max_users
    if limit:
        return True, _('You have more users than allowed in your space.')
    return False, ''


def switch_user_active_space(user, space):
    """
    Switch the currently active space of a user by setting all spaces to inactive and activating the one passed
    :param user: user to change active space for
    :param space: space to activate user for
    :return user space object or none if not found/no permission
    """
    try:
        us = UserSpace.objects.get(space=space, user=user)
        if not us.active:
            UserSpace.objects.filter(user=user).update(active=False)
            us.active = True
            us.save()
            return us
        else:
            return us
    except ObjectDoesNotExist:
        return None


class IsReadOnlyDRF(permissions.BasePermission):
    message = 'You cannot interact with this object as it is not owned by you!'

    def has_permission(self, request, view):
        return request.method in SAFE_METHODS


class IsCreateDRF(permissions.BasePermission):
    message = 'You cannot interact with this object, you can only create'

    def has_permission(self, request, view):
        return request.method == 'POST'


def create_space_for_user(user, name=None):
    with scopes_disabled():
        if not name:
            name = f"{user.username}'s Space"

        if Space.objects.filter(name=name).exists():
            name = f'{name} #{random.randrange(1, 10 ** 5)}'

        created_space = Space(name=name,
                              created_by=user,
                              max_file_storage_mb=settings.SPACE_DEFAULT_MAX_FILES,
                              max_recipes=settings.SPACE_DEFAULT_MAX_RECIPES,
                              max_users=settings.SPACE_DEFAULT_MAX_USERS,
                              allow_sharing=settings.SPACE_DEFAULT_ALLOW_SHARING,
                              ai_enabled=settings.SPACE_AI_ENABLED,
                              ai_credits_monthly=settings.SPACE_AI_CREDITS_MONTHLY,
                              space_setup_completed=False, )
        created_space.save()

        new_space_active = False
        if UserSpace.objects.filter(user=user).count() == 0:
            new_space_active = True

        user_space = UserSpace.objects.create(space=created_space, user=user, active=new_space_active)
        user_space.groups.add(Group.objects.filter(name='admin').get())

        return user_space


def process_invite_token(user, token):
    """
    Process an invite link and create the appropriate user space.

    A non-reusable invite link can only be claimed by one user.
    The claim and membership creation are performed atomically.
    """
    if not user.is_authenticated:
        return False

    today = timezone.now().date()

    for attempt in range(5):
        try:
            link = InviteLink.objects.filter(
                valid_until__gte=today,
                used_by__isnull=True,
                uuid=token,
            ).first()

            if not link:
                return False

            if user.userspace_set.filter(space=link.space).exists():
                return False

            with transaction.atomic():
                if not link.reusable:
                    claimed = InviteLink.objects.filter(
                        pk=link.pk,
                        uuid=token,
                        valid_until__gte=today,
                        used_by__isnull=True,
                    ).update(used_by=user)

                    if claimed != 1:
                        return False

                UserSpace.objects.filter(user=user).update(active=False)

                user_space = UserSpace.objects.create(
                    user=user,
                    space=link.space,
                    internal_note=link.internal_note,
                    invite_link=link,
                    household=link.household,
                    active=True,
                )

                user_space.groups.add(link.group)

            return True
        except OperationalError as error:
            if connection.vendor != "sqlite" or "locked" not in str(error).lower() or attempt == 4:
                raise
            time.sleep(0.01 * (2 ** attempt))
