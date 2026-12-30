import traceback
import uuid
from datetime import timedelta
from decimal import Decimal
from gettext import gettext as _
from html import escape
from smtplib import SMTPException
from drf_spectacular.utils import extend_schema_field

from django.forms.models import model_to_dict
from django.contrib.auth.models import AnonymousUser, Group, User
from django.core.cache import caches, cache
from django.core.mail import send_mail
from django.db.models import Q, QuerySet, Sum
from django.http import BadHeaderError, Http404
from django.urls import reverse
from django.utils import timezone
from django_scopes import scopes_disabled
from drf_writable_nested import UniqueFieldsMixin
from drf_writable_nested import WritableNestedModelSerializer as WNMS
from oauth2_provider.models import AccessToken
from PIL import Image
from rest_framework import serializers
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.fields import IntegerField
from rest_framework.status import HTTP_403_FORBIDDEN

from cookbook.helper.CustomStorageClass import CachedS3Boto3Storage
from cookbook.helper.HelperFunctions import str2bool, is_safe_url
from cookbook.helper.ai_helper import get_monthly_token_usage
from cookbook.helper.image_processing import is_file_type_allowed
from cookbook.helper.permission_helper import above_space_limit, create_space_for_user, get_household_user_ids, CustomRecipePermission, has_meal_plan_permission, \
    has_recipe_permission, has_group_permission
from cookbook.helper.property_helper import FoodPropertyHelper
from cookbook.helper.shopping_helper import RecipeShoppingEditor
from cookbook.helper.unit_conversion_helper import UnitConversionHelper
from cookbook.helper.webhook_helper import TIMER_EVENTS, TIMER_STATES
from cookbook.models import (Automation, BookmarkletImport, Comment, CookLog, CustomFilter,
                             ExportLog, Food, FoodInheritField, ImportLog, Ingredient, InviteLink,
                             Keyword, MealPlan, MealType, NutritionInformation, Property,
                             PropertyType, Recipe, RecipeBook, RecipeBookEntry, RecipeImport,
                             ShareLink, ShoppingListEntry, ShoppingListRecipe, Space,
                             Step, Storage, Supermarket, SupermarketCategory,
                             SupermarketCategoryRelation, Sync, SyncLog, Unit, UnitConversion,
                             UserFile, UserPreference, UserSpace, ViewLog, ConnectorConfig, SearchPreference, SearchFields, AiLog, AiProvider, ShoppingList,
                             InventoryLocation, InventoryEntry, InventoryLog, Household)
from cookbook.templatetags.custom_tags import markdown
from recipes.settings import AWS_ENABLED, MEDIA_URL, EMAIL_HOST


class ScopedPrimaryKeyRelatedField(serializers.PrimaryKeyRelatedField):
    def __init__(self, model=None, **kwargs):
        self.model = model
        kwargs.pop('queryset', None)
        super().__init__(**kwargs)

    def get_queryset(self):
        if self.model:
            request = self.context.get('request', None)
            space = getattr(request, 'space', None) if request else None
            if not space and request and request.user and request.user.is_authenticated:
                try:
                    space = request.user.get_active_space()
                except Exception:
                    space = None
            if space:
                return self.model.objects.filter(space=space)
            return self.model.objects.all()
        return super().get_queryset()


class WritableNestedModelSerializer(WNMS):

    # overload to_internal_value to allow using PK only on nested object
    def to_internal_value(self, data):
        """
        override default to_internal_value to facilitate two things
        - check that spaced models do not escape scope trough writable nested serializer
        - allow writing IDs into nested serializers without having the object
        :param data: dict that was passed to the serializer
        :return: object from dict (trough super call)
        """
        # iterate through every field on the posted object
        for f in list(data):
            if f not in self.fields:
                continue
            elif issubclass(self.fields[f].__class__, serializers.Serializer):
                required_fields = ['id'] + [field_name for field_name, field in self.fields[f].__class__().fields.items() if field.required]
                # if the field is a serializer and an integer, assume its an ID of an existing object
                if isinstance(data[f], int):
                    # retrieve from DB based on ID
                    if hasattr(self.fields[f].Meta.model, 'scoped_model'):
                        instance = self.fields[f].Meta.model.objects.filter(id=data[f], space=self.context['request'].space).first()
                    else:
                        instance = self.fields[f].Meta.model.objects.filter(id=data[f]).first()

                    # if instance exists (on space) return back to dict and keep data, else discard
                    if instance:
                        data[f] = model_to_dict(instance, fields=required_fields)
                    else:
                        del data[f]
                elif data[f]:
                    # writable nested accepts both PK and the name of the pk attribute. to make permission checks easier this only accepts IDs
                    if 'pk' in data[f]:
                        del data[f]
                    if hasattr(self.fields[f].Meta.model, 'scoped_model') and 'id' in data[f]:
                        # if its a scoped model but the given ID does not exist in the space, remove from request as if it was never passed
                        if not self.fields[f].Meta.model.objects.filter(id=data[f]['id'], space=self.context['request'].space).exists():
                            del data[f]
                    elif self.fields[f].Meta.model.__name__ == 'User':
                        if not UserSpace.objects.filter(user_id=data[f]['id'], space=self.context['request'].space).exists():
                            del data[f]
            elif issubclass(self.fields[f].__class__, serializers.ListSerializer):
                # if the field is a ListSerializer get dict values of PKs provided
                if any(isinstance(x, int) for x in data[f]):
                    # only retrieve serializer required fields
                    required_fields = ['id'] + [field_name for field_name, field in self.fields[f].child.__class__().fields.items() if field.required]
                    # filter values to integer values
                    pk_data = [x for x in data[f] if isinstance(x, int)]
                    # merge non-pk values with retrieved values
                    if hasattr(self.fields[f].child.Meta.model, 'scoped_model'):
                        data[f] = [x for x in data[f] if not isinstance(x, int)] \
                                  + list(self.fields[f].child.Meta.model.objects.filter(id__in=pk_data, space=self.context['request'].space).values(*required_fields))
                    else:
                        data[f] = [x for x in data[f] if not isinstance(x, int)] \
                                  + list(self.fields[f].child.Meta.model.objects.filter(id__in=pk_data).values(*required_fields))
                elif data[f]:
                    if hasattr(self.fields[f].child.Meta.model, 'scoped_model'):
                        # find set of allowed IDs from given ID's
                        allowed_set = set(self.fields[f].child.Meta.model.objects.filter(id__in=[x['id'] for x in data[f] if 'id' in x]).values_list('id', flat=True))

                        # Retain only valid entries while safely handling missing 'id' keys
                        data[f] = [x for x in data[f] if ('id' not in x or x.get('id') in allowed_set) and 'pk' not in x]
                    elif self.fields[f].child.Meta.model.__name__ == 'User':
                        # get list of allowed users from space members
                        allowed_set = set(UserSpace.objects.filter(space=self.context['request'].space).values_list('user_id', flat=True))

                        # Retain only valid entries while safely handling missing 'id' keys
                        data[f] = [x for x in data[f] if ('id' not in x or x.get('id') in allowed_set) and 'pk' not in x]
        return super().to_internal_value(data)

class ValidateRecipeMixin:
    # set to True when the object only references the recipe (e.g. logs), so read access is sufficient
    recipe_read_access = False

    def validate_recipe(self, recipe):
        if recipe is not None:
            if isinstance(recipe, dict):
                recipe_id = recipe.get('id')
                if recipe_id:
                    recipe_obj = Recipe.objects.filter(id=recipe_id, space=self.context['request'].space).first()
                    if recipe_obj and not has_recipe_permission(self.context['request'], recipe_obj, read_only=self.recipe_read_access):
                        raise ValidationError('Permission Denied')
            else:
                if not has_recipe_permission(self.context['request'], recipe, read_only=self.recipe_read_access):
                    raise ValidationError('Permission Denied')
        return recipe


class ExtendedRecipeMixin(serializers.ModelSerializer):
    # adds image and recipe count to serializer when query param extended=1
    # ORM path to this object from Recipe
    recipe_filter = None
    # list of ORM paths to any image
    images = None

    image = serializers.SerializerMethodField('get_image')
    numrecipe = serializers.IntegerField(source='recipe_count', read_only=True)

    def get_fields(self, *args, **kwargs):
        fields = super().get_fields(*args, **kwargs)
        try:
            api_serializer = self.context['view'].serializer_class
        except KeyError:
            api_serializer = None
        # extended values are computationally expensive and not needed in normal circumstances
        try:
            if str2bool(self.context['request'].query_params.get('extended', False)) and self.__class__ == api_serializer:
                return fields
        except (AttributeError, KeyError):
            pass
        try:
            del fields['image']
            del fields['numrecipe']
        except KeyError:
            pass
        return fields

    def get_image(self, obj):
        if obj.recipe_image:
            if AWS_ENABLED:
                storage = CachedS3Boto3Storage()
                path = storage.url(obj.recipe_image)
            else:
                path = MEDIA_URL + obj.recipe_image
            return path


class OpenDataModelMixin(serializers.ModelSerializer):

    def create(self, validated_data):
        if 'open_data_slug' in validated_data and validated_data['open_data_slug'] is not None and validated_data['open_data_slug'].strip() == '':
            validated_data['open_data_slug'] = None
        return super().create(validated_data)

    def update(self, instance, validated_data):
        if 'open_data_slug' in validated_data and validated_data['open_data_slug'] is not None and validated_data['open_data_slug'].strip() == '':
            validated_data['open_data_slug'] = None
        return super().update(instance, validated_data)


@extend_schema_field(float)
class CustomDecimalField(serializers.Field):
    """
    Custom decimal field to normalize useless decimal places
    and allow commas as decimal separators
    """

    def to_representation(self, value):
        if not isinstance(value, Decimal):
            value = Decimal(value)
        return round(value, 4).normalize()

    def to_internal_value(self, data):
        if isinstance(data, int) or isinstance(data, float):
            return data
        elif isinstance(data, str):
            if data == '':
                return 0
            try:
                return float(data.replace(',', '.'))
            except ValueError:
                raise ValidationError('A valid number is required')


@extend_schema_field(bool)
class CustomOnHandField(serializers.Field):
    def get_attribute(self, instance):
        return instance

    def to_representation(self, obj):
        try:
            if not self.context["request"].user.is_authenticated:
                return []
            try:
                shared_users = get_household_user_ids(self.context["request"].user_space)
            except AttributeError:  # Anonymous users (using share links) don't have shared users
                shared_users = []
            return obj.onhand_users.filter(id__in=shared_users).exists()
        except AttributeError:
            return []

    def to_internal_value(self, data):
        return data


class SpaceFilterSerializer(serializers.ListSerializer):
    def to_representation(self, data):
        if self.context.get('request', None) is None:
            return

        if (isinstance(data, QuerySet) and data.query.is_sliced):
            # if query is sliced it came from api request not nested serializer
            return super().to_representation(data)

        if self.child.Meta.model == User:
            # Don't return User details to anonymous users
            if isinstance(self.context['request'].user, AnonymousUser):
                data = []
            else:
                iterable = data.all() if hasattr(data, 'all') else data
                if isinstance(iterable, list) or (isinstance(iterable, QuerySet) and getattr(iterable, '_result_cache', None) is not None):
                    try:
                        new_data = []
                        for u in iterable:
                            for us in u.userspace_set.all():
                                if us.space.id == self.context['request'].space.id:
                                    new_data.append(u)
                        data = new_data
                    except Exception:
                        traceback.print_exc()
                        data = data.filter(userspace__space=self.context['request'].user.get_active_space()).all()
                else:
                    if hasattr(self.context['request'], 'space'):
                        data = data.filter(userspace__space=self.context['request'].space).all()
                    else:
                        # not sure why but this branch can be hit (just normal page load, need to see why)
                        data = data.filter(userspace__space=self.context['request'].user.get_active_space()).all()
        elif isinstance(data, list):
            data = [d for d in data if getattr(d, self.child.Meta.model.get_space_key()[0]) == self.context['request'].space]
        else:
            iterable = data.all() if hasattr(data, 'all') else data
            if isinstance(iterable, list) or (isinstance(iterable, QuerySet) and getattr(iterable, '_result_cache', None) is not None):
                keys = self.child.Meta.model.get_space_key()
                if keys == ('space',):
                    data = [d for d in iterable if getattr(d, 'space_id') == self.context['request'].space.id]
                else:
                    # use cached results here too, just dont have time to test this now, probably obj.get_space()
                    data = data.filter(**{'__'.join(self.child.Meta.model.get_space_key()): self.context['request'].space})
            else:
                data = data.filter(**{'__'.join(self.child.Meta.model.get_space_key()): self.context['request'].space})
        return super().to_representation(data)


class UserSerializer(WritableNestedModelSerializer):
    display_name = serializers.SerializerMethodField('get_user_label')

    def to_representation(self, instance):
        # only return display name if user is anonymous
        if isinstance(self.context['request'].user, AnonymousUser):
            return {"display_name": instance.get_user_display_name()}
        else:
            return super().to_representation(instance)

    def create(self, validated_data):
        raise ValidationError('Cannot create using this endpoint')

    def update(self, instance, validated_data):
        # Prevent updates if this is not called by the endpoint itself
        if self.context['view'].basename != 'user':
            return instance
        return super().update(instance, validated_data)

    @extend_schema_field(str)
    def get_user_label(self, obj):
        return obj.get_user_display_name()

    class Meta:
        list_serializer_class = SpaceFilterSerializer
        model = User
        fields = ('id', 'username', 'first_name', 'last_name', 'display_name', 'is_staff', 'is_superuser', 'is_active')
        read_only_fields = ('id', 'username', 'display_name', 'is_staff', 'is_superuser', 'is_active')


class GroupSerializer(UniqueFieldsMixin, WritableNestedModelSerializer):
    def create(self, validated_data):
        raise ValidationError('Cannot create using this endpoint')

    def update(self, instance, validated_data):
        return instance  # cannot update group

    class Meta:
        model = Group
        fields = ('id', 'name')
        read_only_fields = ('id', 'name')


class FoodInheritFieldSerializer(UniqueFieldsMixin, WritableNestedModelSerializer):
    name = serializers.CharField(allow_null=True, allow_blank=True, required=False)
    field = serializers.CharField(allow_null=True, allow_blank=True, required=False)

    def create(self, validated_data):
        raise ValidationError('Cannot create using this endpoint')

    def update(self, instance, validated_data):
        return instance

    class Meta:
        model = FoodInheritField
        fields = ('id', 'name', 'field',)
        read_only_fields = ['id']


class UserFileSerializer(serializers.ModelSerializer):
    created_by = UserSerializer(read_only=True)
    file = serializers.FileField(write_only=True, required=False)
    file_download = serializers.SerializerMethodField('get_download_link')
    preview = serializers.SerializerMethodField('get_preview_link')

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_download_link(self, obj):
        return self.context['request'].build_absolute_uri(reverse('api_download_file', args={obj.pk}))

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_preview_link(self, obj):
        try:
            Image.open(obj.file.file.file)
            return self.context['request'].build_absolute_uri(obj.file.url)
        except Exception:
            # traceback.print_exc()
            return ""

    def check_file_limit(self, validated_data):
        if 'file' in validated_data:
            if self.context['request'].space.max_file_storage_mb == -1:
                raise ValidationError(_('File uploads are not enabled for this Space.'))

            try:
                current_file_size_mb = \
                    UserFile.objects.filter(space=self.context['request'].space).aggregate(Sum('file_size_kb'))[
                        'file_size_kb__sum'] / 1000
            except TypeError:
                current_file_size_mb = 0

            if ((validated_data['file'].size / 1000 / 1000 + current_file_size_mb - 5)
                    > self.context['request'].space.max_file_storage_mb != 0):
                raise ValidationError(_('You have reached your file upload limit.'))

    def check_file_type(self, validated_data):
        print('checking file type')
        if 'file' in validated_data:
            print('filke present in data')
            if not is_file_type_allowed(validated_data['file'].name, image_only=False):
                print('is not allowed')
                raise ValidationError(_('The given file type is not allowed.'))

    def create(self, validated_data):
        self.check_file_limit(validated_data)
        self.check_file_type(validated_data)
        validated_data['created_by'] = self.context['request'].user
        validated_data['space'] = self.context['request'].space
        return super().create(validated_data)

    def update(self, instance, validated_data):
        self.check_file_limit(validated_data)
        self.check_file_type(validated_data)
        return super().update(instance, validated_data)

    class Meta:
        model = UserFile
        fields = ('id', 'name', 'file', 'file_download', 'preview', 'file_size_kb', 'created_by', 'created_at')
        read_only_fields = ('id', 'file_download', 'preview', 'file_size_kb', 'created_by', 'created_at')
        extra_kwargs = {"file": {"required": False, }}


class UserFileViewSerializer(serializers.ModelSerializer):
    created_by = UserSerializer(read_only=True)
    file_download = serializers.SerializerMethodField('get_download_link')
    preview = serializers.SerializerMethodField('get_preview_link')

    @extend_schema_field(str)
    def get_download_link(self, obj):
        return self.context['request'].build_absolute_uri(reverse('api_download_file', args={obj.pk}))

    @extend_schema_field(str)
    def get_preview_link(self, obj):
        try:
            Image.open(obj.file.file.file)
            return self.context['request'].build_absolute_uri(obj.file.url)
        except Exception:
            # traceback.print_exc()
            return ""

    def create(self, validated_data):
        raise ValidationError('Cannot create File over this view')

    def update(self, instance, validated_data):
        return instance

    class Meta:
        model = UserFile
        fields = ('id', 'name', 'file_download', 'preview', 'file_size_kb', 'created_by', 'created_at')
        read_only_fields = ('id', 'file', 'file_download', 'file_size_kb', 'preview', 'created_by', 'created_at')


class AiProviderSerializer(serializers.ModelSerializer):
    api_key = serializers.CharField(required=False, write_only=True)

    def create(self, validated_data):
        validated_data = self.handle_global_space_logic(validated_data)

        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data = self.handle_global_space_logic(validated_data, instance=instance)

        # invalidate API key when URL is changed ro prevent credential extraction
        if 'url' in validated_data and validated_data['url'] != instance.url:
            instance.api_key = ""

        return super().update(instance, validated_data)

    def handle_global_space_logic(self, validated_data, instance=None):
        """
        allow superusers to create AI providers without a space but make sure everyone else only uses their own space
        """
        if self.context['request'].user.is_superuser:
            if ('space' not in validated_data or not validated_data['space']):
                validated_data['space'] = None
            else:
                validated_data['space'] = self.context['request'].space
        else:
            if instance:
                validated_data['space'] = instance.space
            else:
                validated_data['space'] = self.context['request'].space

        if 'log_credit_cost' in validated_data and not self.context['request'].user.is_superuser:
            del validated_data['log_credit_cost']

        return validated_data

    class Meta:
        model = AiProvider
        fields = ('id', 'name', 'description', 'api_key', 'model_name', 'url', 'log_credit_cost', 'space', 'created_at', 'updated_at')
        read_only_fields = ('created_at', 'updated_at',)


class AiLogSerializer(serializers.ModelSerializer):
    ai_provider = AiProviderSerializer(read_only=True)

    class Meta:
        model = AiLog
        fields = ('id', 'ai_provider', 'function', 'credit_cost', 'credits_from_balance', 'input_tokens', 'output_tokens', 'start_time', 'end_time', 'created_by', 'created_at',
                  'updated_at')
        read_only_fields = ('__all__',)


class SpaceSerializer(WritableNestedModelSerializer):
    created_by = UserSerializer(read_only=True)
    user_count = serializers.SerializerMethodField('get_user_count', read_only=True)
    recipe_count = serializers.SerializerMethodField('get_recipe_count', read_only=True)
    file_size_mb = serializers.SerializerMethodField('get_file_size_mb', read_only=True)
    ai_monthly_credits_used = serializers.SerializerMethodField('get_ai_monthly_credits_used', read_only=True)
    ai_default_provider = AiProviderSerializer(read_only=True)
    ai_default_provider_id = serializers.PrimaryKeyRelatedField(
        queryset=AiProvider.objects.all(),
        source='ai_default_provider',
        required=False,
        allow_null=True
    )
    food_inherit = FoodInheritFieldSerializer(many=True, required=False)
    image = UserFileViewSerializer(required=False, many=False, allow_null=True)
    nav_logo = UserFileViewSerializer(required=False, many=False, allow_null=True)
    custom_space_theme = UserFileViewSerializer(required=False, many=False, allow_null=True)
    logo_color_32 = UserFileViewSerializer(required=False, many=False, allow_null=True)
    logo_color_128 = UserFileViewSerializer(required=False, many=False, allow_null=True)
    logo_color_144 = UserFileViewSerializer(required=False, many=False, allow_null=True)
    logo_color_180 = UserFileViewSerializer(required=False, many=False, allow_null=True)
    logo_color_192 = UserFileViewSerializer(required=False, many=False, allow_null=True)
    logo_color_512 = UserFileViewSerializer(required=False, many=False, allow_null=True)
    logo_color_svg = UserFileViewSerializer(required=False, many=False, allow_null=True)

    @extend_schema_field(int)
    def get_user_count(self, obj):
        return UserSpace.objects.filter(space=obj).count()

    @extend_schema_field(int)
    def get_recipe_count(self, obj):
        return Recipe.objects.filter(space=obj).count()

    @extend_schema_field(int)
    def get_ai_monthly_credits_used(self, obj):
        return get_monthly_token_usage(obj)

    @extend_schema_field(float)
    def get_file_size_mb(self, obj):
        try:
            return UserFile.objects.filter(space=obj).aggregate(Sum('file_size_kb'))['file_size_kb__sum'] / 1000
        except TypeError:
            return 0

    def create(self, validated_data):
        if Space.objects.filter(created_by=self.context['request'].user).count() >= self.context['request'].user.userpreference.max_owned_spaces:
            raise serializers.ValidationError(
                _('You have the reached the maximum amount of spaces that can be owned by you.') + f' ({self.context['request'].user.userpreference.max_owned_spaces})')

        name = None
        if 'name' in validated_data:
            name = validated_data['name']
        user_space = create_space_for_user(self.context['request'].user, name)
        return user_space.space

    def update(self, instance, validated_data):
        validated_data = self.filter_superuser_parameters(validated_data)

        if 'name' in validated_data:
            if Space.objects.filter(Q(name=validated_data['name']), ~Q(pk=instance.pk)).exists():
                raise ValidationError(_('Space Name must be unique.'))

        return super().update(instance, validated_data)

    def filter_superuser_parameters(self, validated_data):
        if 'ai_enabled' in validated_data and not self.context['request'].user.is_superuser:
            del validated_data['ai_enabled']

        if 'ai_credits_monthly' in validated_data and not self.context['request'].user.is_superuser:
            del validated_data['ai_credits_monthly']

        if 'ai_credits_balance' in validated_data and not self.context['request'].user.is_superuser:
            del validated_data['ai_credits_balance']

        return validated_data

    def validate_ai_default_provider_id(self, value):
        if value is not None:
            request = self.context.get('request', None)
            target_space = request.space
            if value.space is not None and (target_space is None or value.space != target_space):
                if not (request and request.user and request.user.is_superuser):
                    raise serializers.ValidationError(_('Permission Denied'))
        return value

    class Meta:
        model = Space
        fields = (
            'id', 'name', 'created_by', 'created_at', 'message', 'max_recipes', 'max_file_storage_mb', 'max_users',
            'allow_sharing', 'demo', 'food_inherit', 'user_count', 'recipe_count', 'file_size_mb',
            'image', 'nav_logo', 'space_theme', 'custom_space_theme', 'nav_bg_color', 'nav_text_color',
            'logo_color_32', 'logo_color_128', 'logo_color_144', 'logo_color_180', 'logo_color_192', 'logo_color_512', 'logo_color_svg', 'ai_credits_monthly',
            'ai_credits_balance', 'ai_monthly_credits_used', 'ai_enabled', 'ai_default_provider', 'ai_default_provider_id', 'space_setup_completed', 'household_setup_completed')
        read_only_fields = (
            'id', 'created_by', 'created_at', 'max_recipes', 'max_file_storage_mb', 'max_users', 'allow_sharing',
            'demo', 'ai_monthly_credits_used')


class HouseholdSerializer(WritableNestedModelSerializer):

    def create(self, validated_data):
        validated_data['space'] = self.context['request'].space
        return super().create(validated_data)

    class Meta:
        model = Household
        fields = ('id', 'name', 'created_at', 'updated_at')
        read_only_fields = ('id', 'created_at', 'updated_at',)


class UserSpaceSerializer(WritableNestedModelSerializer):
    user = UserSerializer(read_only=True)
    groups = GroupSerializer(many=True)
    household = HouseholdSerializer(allow_null=True, required=False)

    def validate(self, data):
        if 'groups' in data and len(data['groups']) == 0:
            raise ValidationError(_('You must select at least one group.'))
        return super().validate(data)

    def create(self, validated_data):
        raise ValidationError('Cannot create using this endpoint')
    
    def update(self, instance, validated_data):

        CACHE_KEY = f'GROUP_CACHE_{instance.user.pk}_{instance.space.pk}'
        cache.delete(CACHE_KEY)

        return super().update(instance, validated_data)

    class Meta:
        model = UserSpace
        fields = ('id', 'user', 'space', 'groups', 'household', 'active', 'internal_note', 'invite_link', 'created_at', 'updated_at',)
        read_only_fields = ('id', 'invite_link', 'created_at', 'updated_at', 'space')


class SpacedModelSerializer(serializers.ModelSerializer):
    def create(self, validated_data):
        validated_data['space'] = self.context['request'].space
        return super().create(validated_data)


class ShoppingListSerializer(SpacedModelSerializer, WritableNestedModelSerializer):

    def create(self, validated_data):
        validated_data['name'] = validated_data['name'].strip()
        space = validated_data.pop('space', self.context['request'].space)
        obj = ShoppingList.objects.filter(name__iexact=validated_data['name'], space=space).first()
        if obj:
            return obj
        if not has_group_permission(self.context['request'], ['user']):
            raise ValidationError(_('You do not have the required permissions to create shopping lists.'))
        obj, created = ShoppingList.objects.get_or_create(name__iexact=validated_data['name'], space=space, defaults=validated_data)
        return obj

    def update(self, instance, validated_data):
        name = validated_data.get('name', '').strip()
        if name and name.lower() != instance.name.lower():
            if not has_group_permission(self.context['request'], ['user']):
                raise ValidationError(_('You do not have the required permissions to update shopping lists.'))
        if not has_group_permission(self.context['request'], ['user']):
            return instance
        return super().update(instance, validated_data)

    class Meta:
        model = ShoppingList
        fields = ('id', 'name', 'description', 'color',)
        read_only_fields = ('id',)


class MealTypeSerializer(SpacedModelSerializer, WritableNestedModelSerializer):

    def create(self, validated_data):
        validated_data['name'] = validated_data['name'].strip()
        space = validated_data.pop('space', self.context['request'].space)
        obj = MealType.objects.filter(name__iexact=validated_data['name'], space=space).first()
        if obj:
            return obj
        if not has_group_permission(self.context['request'], ['user']):
            raise ValidationError(_('You do not have the required permissions to create meal types.'))
        validated_data['created_by'] = self.context['request'].user
        obj, created = MealType.objects.get_or_create(name__iexact=validated_data['name'], space=space, created_by=self.context['request'].user, defaults=validated_data)
        return obj

    def update(self, instance, validated_data):
        name = validated_data.get('name', '').strip()
        if name and name.lower() != instance.name.lower():
            if not has_group_permission(self.context['request'], ['user']):
                raise ValidationError(_('You do not have the required permissions to update meal types.'))
        if not has_group_permission(self.context['request'], ['user']):
            return instance
        return super().update(instance, validated_data)

    class Meta:
        list_serializer_class = SpaceFilterSerializer
        model = MealType
        fields = ('id', 'name', 'order', 'time', 'color', 'created_by')
        read_only_fields = ('created_by',)


class UserPreferenceSerializer(WritableNestedModelSerializer):
    user = UserSerializer(read_only=True)
    food_inherit_default = serializers.SerializerMethodField('get_food_inherit_defaults')
    default_meal_type = MealTypeSerializer(read_only=True)
    default_meal_type_id = ScopedPrimaryKeyRelatedField(
        model=MealType,
        source='default_meal_type',
        required=False,
        allow_null=True
    )
    food_children_exist = serializers.SerializerMethodField('get_food_children_exist')
    image = UserFileViewSerializer(required=False, allow_null=True, many=False)

    @extend_schema_field(FoodInheritFieldSerializer)
    def get_food_inherit_defaults(self, obj):
        return FoodInheritFieldSerializer(obj.user.get_active_space().food_inherit.all(), many=True).data

    @extend_schema_field(bool)
    def get_food_children_exist(self, obj):
        space = getattr(self.context.get('request', None), 'space', None)
        return Food.objects.filter(depth__gt=0, space=space).exists()

    def validate_default_meal_type_id(self, value):
        if value is not None:
            request = self.context.get('request', None)
            target_space = getattr(request, 'space', None)
            if not target_space and request and request.user and request.user.is_authenticated:
                try:
                    target_space = request.user.get_active_space()
                except Exception:
                    target_space = None
            if target_space and value.space != target_space:
                raise serializers.ValidationError(_('Permission Denied'))
        return value

    def to_internal_value(self, data):
        if isinstance(data, dict) and 'default_meal_type' in data and 'default_meal_type_id' not in data:
            if isinstance(data['default_meal_type'], int):
                data = data.copy()
                data['default_meal_type_id'] = data['default_meal_type']
            elif isinstance(data['default_meal_type'], dict) and 'id' in data['default_meal_type']:
                data = data.copy()
                data['default_meal_type_id'] = data['default_meal_type']['id']
            elif data['default_meal_type'] is None:
                data = data.copy()
                data['default_meal_type_id'] = None
        return super().to_internal_value(data)

    def update(self, instance, validated_data):
        return super().update(instance, validated_data)

    def create(self, validated_data):
        raise ValidationError('Cannot create using this endpoint')

    class Meta:
        model = UserPreference
        fields = (
            'user', 'image', 'theme', 'nav_bg_color', 'nav_text_color', 'nav_show_logo', 'default_unit', 'default_page',
            'use_fractions', 'use_kj',
            'nav_sticky',
            'ingredient_decimals', 'comments', 'shopping_auto_sync', 'mealplan_autoadd_shopping',
            'food_inherit_default', 'default_delay',
            'mealplan_autoinclude_related', 'mealplan_autoexclude_onhand', 'shopping_recent_days',
            'csv_delim', 'csv_prefix', 'shopping_update_food_lists', 'default_meal_type', 'default_meal_type_id',
            'filter_to_supermarket', 'shopping_add_onhand', 'left_handed', 'show_step_ingredients',
            'tour_create_recipe', 'tour_import_recipe', 'tour_invite_user', 'food_children_exist'
        )
        read_only_fields = ('user',)


class SearchFieldsSerializer(UniqueFieldsMixin, WritableNestedModelSerializer):
    name = serializers.CharField(allow_null=True, allow_blank=True, required=False)
    field = serializers.CharField(allow_null=True, allow_blank=True, required=False)

    def create(self, validated_data):
        raise ValidationError('Cannot create using this endpoint')

    def update(self, instance, validated_data):
        return instance

    class Meta:
        model = SearchFields
        fields = ('id', 'name', 'field',)
        read_only_fields = ('id',)


class SearchPreferenceSerializer(WritableNestedModelSerializer):
    user = UserSerializer(read_only=True)

    unaccent = SearchFieldsSerializer(many=True, allow_null=True, required=False)
    icontains = SearchFieldsSerializer(many=True, allow_null=True, required=False)
    istartswith = SearchFieldsSerializer(many=True, allow_null=True, required=False)
    trigram = SearchFieldsSerializer(many=True, allow_null=True, required=False)
    fulltext = SearchFieldsSerializer(many=True, allow_null=True, required=False)

    def create(self, validated_data):
        raise ValidationError('Cannot create using this endpoint')

    class Meta:
        model = SearchPreference
        fields = ('user', 'search', 'lookup', 'unaccent', 'icontains', 'istartswith', 'trigram', 'fulltext', 'trigram_threshold')
        read_only_fields = ('user',)


class ConnectorConfigSerializer(SpacedModelSerializer):

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        return super().create(validated_data)

    def update(self, instance, validated_data):
        # invalidate key when URL is changed to prevent credential extraction
        if 'url' in validated_data and validated_data['url'] != instance.url:
            instance.token = ""

        return super().update(instance, validated_data)

    class Meta:
        model = ConnectorConfig
        fields = (
            'id', 'name', 'type', 'url', 'token', 'todo_entity', 'enabled',
            'on_shopping_list_entry_created_enabled', 'on_shopping_list_entry_updated_enabled',
            'on_shopping_list_entry_deleted_enabled', 'supports_description_field',
            'webhook_events', 'webhook_payload', 'webhook_secret', 'webhook_headers', 'created_by'
        )

        read_only_fields = ('created_by',)

        extra_kwargs = {
            'token': {'write_only': True},
            'webhook_secret': {'write_only': True},
            'webhook_headers': {'write_only': True},
        }

    webhook_events = serializers.ListField(child=serializers.CharField(max_length=64), required=False)
    webhook_headers = serializers.DictField(child=serializers.CharField(max_length=1024), required=False, write_only=True)

    def validate_url(self, value):
        if value and not value.lower().startswith(('http://', 'https://')):
            raise serializers.ValidationError('URL must start with http:// or https://')
        return value


class TimerEventTimerSerializer(serializers.Serializer):
    id = serializers.CharField(max_length=64)
    name = serializers.CharField(max_length=128, required=False, allow_blank=True)
    state = serializers.ChoiceField(choices=TIMER_STATES, required=False)
    remaining_seconds = serializers.IntegerField(min_value=0)
    total_seconds = serializers.IntegerField(min_value=0)
    step_seconds = serializers.IntegerField(min_value=0)


class TimerEventSerializer(serializers.Serializer):
    event = serializers.ChoiceField(choices=TIMER_EVENTS)
    timer = TimerEventTimerSerializer()
    step_id = serializers.IntegerField()
    recipe_id = serializers.IntegerField(required=False, allow_null=True)
    step_number = serializers.IntegerField(min_value=1, required=False, allow_null=True)


class TimerEventResponseSerializer(serializers.Serializer):
    id = serializers.CharField(allow_null=True)
    queued = serializers.BooleanField()


class WebhookTestResponseSerializer(serializers.Serializer):
    ok = serializers.BooleanField()
    status = serializers.IntegerField(allow_null=True)
    error = serializers.CharField(allow_null=True)


class StorageSerializer(WritableNestedModelSerializer, SpacedModelSerializer):

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        return super().create(validated_data)

    def update(self, instance, validated_data):

        # invalidate key when URL is changed to prevent credential extraction
        if 'url' in validated_data and validated_data['url'] != instance.url:
            instance.token = ""

        return super().update(instance, validated_data)

    class Meta:
        model = Storage
        fields = (
            'id', 'name', 'method', 'username', 'password',
            'token', 'url', 'path', 'created_by'
        )

        read_only_fields = ('id', 'created_by',)

        extra_kwargs = {
            'password': {'write_only': True},
            'token': {'write_only': True},
        }


class RecipeImportSerializer(WritableNestedModelSerializer, SpacedModelSerializer):
    storage = StorageSerializer()

    class Meta:
        model = RecipeImport
        fields = ('id', 'storage', 'name', 'file_uid', 'file_path', 'created_at')
        read_only_fields = ('id', 'created_at', 'file_uid', 'file_path', 'created_at', 'storage')


class SyncSerializer(WritableNestedModelSerializer, SpacedModelSerializer):
    storage = StorageSerializer()

    class Meta:
        model = Sync
        fields = (
            'id', 'storage', 'path', 'active', 'last_checked',
            'created_at', 'updated_at'
        )


class SyncLogSerializer(SpacedModelSerializer):
    sync = SyncSerializer(read_only=True)

    class Meta:
        model = SyncLog
        fields = ('id', 'sync', 'status', 'msg', 'created_at')


class KeywordLabelSerializer(serializers.ModelSerializer):
    label = serializers.SerializerMethodField('get_label')

    @extend_schema_field(str)
    def get_label(self, obj):
        return obj.name

    class Meta:
        list_serializer_class = SpaceFilterSerializer
        model = Keyword
        fields = ('id', 'label')
        read_only_fields = ('id', 'label')


class KeywordSerializer(UniqueFieldsMixin, ExtendedRecipeMixin):
    label = serializers.SerializerMethodField('get_label', allow_null=False)
    parent = IntegerField(read_only=True)

    recipe_filter = 'keywords'

    @extend_schema_field(str)
    def get_label(self, obj):
        return obj.name

    def create(self, validated_data):
        # since multi select tags dont have id's
        # duplicate names might be routed to create
        name = validated_data.pop('name').strip()
        space = validated_data.pop('space', self.context['request'].space)
        obj, created = Keyword.objects.get_or_create(name=name, space=space, defaults=validated_data)
        return obj

    class Meta:
        model = Keyword
        fields = (
            'id', 'name', 'label', 'description', 'image', 'parent', 'numchild', 'numrecipe', 'created_at',
            'updated_at', 'full_name')
        read_only_fields = ('id', 'label', 'numchild', 'numrecipe', 'parent', 'image')


class UnitSerializer(UniqueFieldsMixin, ExtendedRecipeMixin, OpenDataModelMixin):
    recipe_filter = 'steps__ingredients__unit'

    def create(self, validated_data):
        #  get_or_create drops any field that contains '__' when creating so values must be included in validated data
        space = validated_data.pop('space', self.context['request'].space)
        if x := validated_data.get('name', None):
            validated_data['name'] = x.strip()
        if x := validated_data.get('name', None):
            validated_data['plural_name'] = x.strip()

        if unit := Unit.objects.filter(
                Q(name__iexact=validated_data['name']) | Q(plural_name__iexact=validated_data['name']),
                space=space).first():
            return unit

        obj, created = Unit.objects.get_or_create(name__iexact=validated_data['name'], space=space,
                                                  defaults=validated_data)
        return obj

    def update(self, instance, validated_data):
        validated_data['name'] = validated_data['name'].strip()
        if plural_name := validated_data.get('plural_name', None):
            validated_data['plural_name'] = plural_name.strip()
        return super(UnitSerializer, self).update(instance, validated_data)

    class Meta:
        model = Unit
        fields = ('id', 'name', 'plural_name', 'description', 'base_unit', 'numrecipe', 'image', 'open_data_slug')
        read_only_fields = ('id', 'numrecipe', 'image')


class SupermarketCategorySerializer(UniqueFieldsMixin, WritableNestedModelSerializer, OpenDataModelMixin):

    def create(self, validated_data):
        validated_data['name'] = validated_data['name'].strip()
        space = validated_data.pop('space', self.context['request'].space)
        obj, created = SupermarketCategory.objects.get_or_create(name__iexact=validated_data['name'], space=space,
                                                                 defaults=validated_data)
        return obj

    def update(self, instance, validated_data):
        return super(SupermarketCategorySerializer, self).update(instance, validated_data)

    class Meta:
        model = SupermarketCategory
        fields = ('id', 'name', 'description', 'open_data_slug')


class SupermarketCategoryRelationSerializer(WritableNestedModelSerializer):
    category = SupermarketCategorySerializer()

    class Meta:
        model = SupermarketCategoryRelation
        fields = ('id', 'category', 'supermarket', 'order')


class SupermarketSerializer(UniqueFieldsMixin, SpacedModelSerializer, WritableNestedModelSerializer, OpenDataModelMixin):
    category_to_supermarket = SupermarketCategoryRelationSerializer(many=True, read_only=True)
    shopping_lists = ShoppingListSerializer(many=True, required=False)

    def create(self, validated_data):
        validated_data['name'] = validated_data['name'].strip()
        space = validated_data.pop('space', self.context['request'].space)
        obj, created = Supermarket.objects.get_or_create(name__iexact=validated_data['name'], space=space,
                                                         defaults=validated_data)
        return obj

    class Meta:
        model = Supermarket
        fields = ('id', 'name', 'description', 'shopping_lists', 'category_to_supermarket', 'open_data_slug')


class PropertyTypeSerializer(OpenDataModelMixin, WritableNestedModelSerializer, UniqueFieldsMixin):
    id = serializers.IntegerField(required=False)
    order = IntegerField(default=0, required=False)

    def create(self, validated_data):
        validated_data['name'] = validated_data['name'].strip()
        space = validated_data.pop('space', self.context['request'].space)
        obj, created = PropertyType.objects.get_or_create(name__iexact=validated_data['name'], space=space,
                                                          defaults=validated_data)
        return obj

    class Meta:
        model = PropertyType
        fields = ('id', 'name', 'unit', 'description', 'order', 'open_data_slug', 'fdc_id',)


class PropertySerializer(UniqueFieldsMixin, WritableNestedModelSerializer):
    property_type = PropertyTypeSerializer()
    property_amount = CustomDecimalField(allow_null=True)

    def create(self, validated_data):
        validated_data['space'] = self.context['request'].space
        return super().create(validated_data)

    class Meta:
        model = Property
        fields = ('id', 'property_amount', 'property_type')


class RecipeSimpleSerializer(WritableNestedModelSerializer):
    url = serializers.SerializerMethodField('get_url')

    @extend_schema_field(str)
    def get_url(self, obj):
        return f'recipe/{obj.pk}'

    def create(self, validated_data):
        # don't allow writing to Recipe via this API
        return Recipe.objects.get(**validated_data)

    def update(self, instance, validated_data):
        # don't allow writing to Recipe via this API
        return instance

    class Meta:
        model = Recipe
        fields = ('id', 'name', 'url')


class RecipeFlatSerializer(WritableNestedModelSerializer):

    def create(self, validated_data):
        # don't allow writing to Recipe via this API
        return Recipe.objects.get(**validated_data)

    def update(self, instance, validated_data):
        # don't allow writing to Recipe via this API
        return Recipe.objects.get(**validated_data)

    class Meta:
        model = Recipe
        fields = ('id', 'name', 'image')
        read_only_fields = ('id', 'name', 'image')


class FoodSimpleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Food
        fields = ('id', 'name', 'plural_name')


class FoodSerializer(UniqueFieldsMixin, WritableNestedModelSerializer, ExtendedRecipeMixin, OpenDataModelMixin, ValidateRecipeMixin):
    supermarket_category = SupermarketCategorySerializer(allow_null=True, required=False)
    recipe = RecipeSimpleSerializer(allow_null=True, required=False)
    shopping = serializers.CharField(source='shopping_status', read_only=True)
    inherit_fields = FoodInheritFieldSerializer(many=True, allow_null=True, required=False)
    child_inherit_fields = FoodInheritFieldSerializer(many=True, allow_null=True, required=False)
    food_onhand = CustomOnHandField(required=False, allow_null=True)
    substitute_onhand = serializers.SerializerMethodField('get_substitute_onhand')
    substitute = FoodSimpleSerializer(many=True, allow_null=True, required=False)
    parent = IntegerField(read_only=True)
    shopping_lists = ShoppingListSerializer(many=True, required=False)
    properties = PropertySerializer(many=True, allow_null=True, required=False)
    properties_food_unit = UnitSerializer(allow_null=True, required=False)
    properties_food_amount = CustomDecimalField(required=False)

    recipe_filter = 'steps__ingredients__food'
    images = ['recipe__image']

    @extend_schema_field(bool)
    def get_substitute_onhand(self, obj):
        try:
            if not self.context["request"].user.is_authenticated:
                return []
            try:
                shared_users = get_household_user_ids(self.context["request"].user_space)
            except AttributeError:  # Anonymous users (using share links) don't have shared users
                shared_users = []
            filter = Q(id__in=obj.substitute.all())
            if obj.substitute_siblings:
                filter |= Q(path__startswith=obj.path[:Food.steplen * (obj.depth - 1)], depth=obj.depth)
            if obj.substitute_children:
                filter |= Q(path__startswith=obj.path, depth__gt=obj.depth)
            return Food.objects.filter(filter).filter(onhand_users__id__in=shared_users).exists()
        except AttributeError:
            return []

    def create(self, validated_data):
        name = validated_data['name'].strip()

        if plural_name := validated_data.pop('plural_name', None):
            plural_name = plural_name.strip()

        if food := Food.objects.filter(Q(name__iexact=name) | Q(plural_name__iexact=name)).first():
            return food

        if not has_group_permission(self.context['request'], ['user']):
            raise ValidationError(_('You do not have the required permissions to create food.'))

        space = validated_data.pop('space', self.context['request'].space)
        # supermarket category needs to be handled manually as food.get or create does not create nested serializers unlike a super.create of serializer
        if 'supermarket_category' in validated_data and validated_data['supermarket_category']:
            sm_category = validated_data['supermarket_category']
            sc_name = sm_category.pop('name', None)
            validated_data['supermarket_category'], sc_created = SupermarketCategory.objects.get_or_create(
                name=sc_name,
                space=space, defaults=sm_category)
        onhand = validated_data.pop('food_onhand', None)
        if recipe := validated_data.get('recipe', None):
            validated_data['recipe'] = Recipe.objects.get(**recipe)

        # assuming if on hand for user also onhand for household members
        if onhand is not None:
            shared_users = list(User.objects.filter(id__in=get_household_user_ids(self.context['request'].user_space)))
            if self.instance:
                onhand_users = self.instance.onhand_users.all()
            else:
                onhand_users = []
            if onhand:
                validated_data['onhand_users'] = list(onhand_users) + shared_users
            else:
                validated_data['onhand_users'] = list(set(onhand_users) - set(shared_users))

        if properties_food_unit := validated_data.pop('properties_food_unit', None):
            properties_food_unit = Unit.objects.filter(name=properties_food_unit['name']).first()

        properties = validated_data.pop('properties', None)

        obj, created = Food.objects.get_or_create(name=name, plural_name=plural_name, space=space,
                                                  properties_food_unit=properties_food_unit,
                                                  defaults=validated_data)

        if properties and len(properties) > 0:
            for p in properties:
                obj.properties.add(Property.objects.create(property_type_id=p['property_type']['id'],
                                                           property_amount=p['property_amount'], space=space))

        return obj

    def update(self, instance, validated_data):
        if name := validated_data.get('name', None):
            name = name.strip()
            if name and name.lower() != instance.name.lower():
                if not has_group_permission(self.context['request'], ['user']):
                    raise ValidationError(_('You do not have the required permissions to update food.'))
            validated_data['name'] = name
        if plural_name := validated_data.get('plural_name', None):
            validated_data['plural_name'] = plural_name.strip()
        if not has_group_permission(self.context['request'], ['user']):
            return instance
        # assuming if on hand for user also onhand for household members
        onhand = validated_data.get('food_onhand', None)
        reset_inherit = self.initial_data.get('reset_inherit', False)
        if onhand is not None:
            shared_user_ids = get_household_user_ids(self.context["request"].user_space)
            shared_users = list(User.objects.filter(id__in=shared_user_ids))

            if onhand:
                validated_data['onhand_users'] = list(self.instance.onhand_users.all()) + shared_users
            else:
                validated_data['onhand_users'] = list(set(self.instance.onhand_users.all()) - set(shared_users))

        # update before resetting inheritance
        saved_instance = super(FoodSerializer, self).update(instance, validated_data)
        if reset_inherit and (r := self.context.get('request', None)):
            Food.reset_inheritance(food=saved_instance, space=r.space)
        return saved_instance

    class Meta:
        model = Food
        fields = (
            'id', 'name', 'plural_name', 'description', 'shopping', 'recipe', 'url', 'properties', 'properties_food_amount', 'properties_food_unit', 'fdc_id',
            'food_onhand', 'supermarket_category', 'image', 'parent', 'numchild', 'numrecipe', 'inherit_fields', 'full_name', 'ignore_shopping',
            'substitute', 'substitute_siblings', 'substitute_children', 'substitute_onhand', 'child_inherit_fields', 'open_data_slug', 'shopping_lists',
        )
        read_only_fields = ('id', 'numchild', 'parent', 'image', 'numrecipe')


class IngredientSimpleSerializer(WritableNestedModelSerializer):
    food = FoodSimpleSerializer(allow_null=True)
    unit = UnitSerializer(allow_null=True)
    amount = CustomDecimalField()
    checked = serializers.BooleanField(read_only=True, default=False, help_text='Just laziness to have a checked field on the frontend API client')

    def create(self, validated_data):
        validated_data['space'] = self.context['request'].space
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data.pop('original_text', None)
        return super().update(instance, validated_data)

    class Meta:
        model = Ingredient
        fields = (
            'id', 'food', 'unit', 'amount', 'note', 'order',
            'is_header', 'no_amount', 'original_text', 'checked',
        )


class IngredientSerializer(IngredientSimpleSerializer):
    food = FoodSerializer(allow_null=True)
    used_in_recipes = serializers.SerializerMethodField('get_used_in_recipes')
    conversions = serializers.SerializerMethodField('get_conversions')

    @extend_schema_field(list)
    def get_used_in_recipes(self, obj):
        used_in = []
        for s in obj.step_set.all():
            for r in s.recipe_set.all():
                used_in.append({'id': r.id, 'name': r.name})
        return used_in

    @extend_schema_field(list)
    def get_conversions(self, obj):
        if obj.unit and obj.food:
            uch = UnitConversionHelper(self.context['request'].space)
            conversions = []
            for c in uch.get_conversions(obj):
                conversions.append(
                    {'food': c.food.name, 'unit': c.unit.name, 'amount': c.amount})  # TODO do formatting in helper
            return conversions
        else:
            return []

    class Meta:
        model = Ingredient
        fields = (
            'id', 'food', 'unit', 'amount', 'conversions', 'note', 'order',
            'is_header', 'no_amount', 'original_text', 'used_in_recipes', 'checked',
        )
        read_only_fields = ['conversions', ]


class StepSerializer(WritableNestedModelSerializer, ExtendedRecipeMixin):
    ingredients = IngredientSerializer(many=True)
    instructions_markdown = serializers.SerializerMethodField('get_instructions_markdown')
    file = UserFileViewSerializer(allow_null=True, required=False)
    step_recipe_data = serializers.SerializerMethodField('get_step_recipe_data')
    recipe_filter = 'steps'

    def create(self, validated_data):
        validated_data['space'] = self.context['request'].space
        return super().create(validated_data)

    def validate_ingredients(self, ingredients):
        """
        extra validator for ingredients to not only check for space (which is done by generic writable nested serializer)
        but also check that the object does not belong to a private recipe that the user does not have access to
        """
        if hasattr(self, 'initial_data') and 'ingredients' in self.initial_data:
            ingredients = self.initial_data.get('ingredients')
            ids = [s['id'] for s in ingredients if 'id' in s]

            allowed_ids = Ingredient.objects.filter(space=self.context['request'].space, id__in=ids).filter(
                Q(step__recipe__private=False) | Q(step__recipe__isnull=True) | Q(step__recipe__created_by=self.context['request'].user) | Q(
                    step__recipe__shared=self.context['request'].user)).values_list(
                'id', flat=True)

            if len(set(ids) - set(allowed_ids)) > 0:
                raise serializers.ValidationError("Forbidden")

    # check the permission for sub recipes as well
    def validate_step_recipe(self, step_recipe):
        if step_recipe and not has_recipe_permission(self.context['request'], step_recipe):
            raise Http404()
        return step_recipe

    @extend_schema_field(str)
    def get_instructions_markdown(self, obj):
        return obj.get_instruction_render()

    @extend_schema_field(serializers.ListField)
    def get_step_recipes(self, obj):
        return list(obj.recipe_set.values_list('id', flat=True).all())

    # couldn't set proper serializer StepRecipeSerializer because of circular reference
    @extend_schema_field(serializers.JSONField)
    def get_step_recipe_data(self, obj):
        # check if root type is recipe to prevent infinite recursion
        # can be improved later to allow multi level embedding
        if obj.step_recipe and isinstance(self.parent.root, RecipeSerializer) and has_recipe_permission(self.context['request'], obj.step_recipe):
            return StepRecipeSerializer(obj.step_recipe, context={'request': self.context['request']}).data

    class Meta:
        model = Step
        fields = (
            'id', 'name', 'instruction', 'ingredients', 'instructions_markdown', 'time', 'order', 'show_as_header', 'file', 'step_recipe',
            'step_recipe_data', 'numrecipe', 'show_ingredients_table'
        )


class StepRecipeSerializer(WritableNestedModelSerializer):
    steps = StepSerializer(many=True)

    class Meta:
        model = Recipe
        fields = ('id', 'name', 'steps')


class UnitConversionSerializer(WritableNestedModelSerializer, OpenDataModelMixin):
    name = serializers.SerializerMethodField('get_conversion_name')
    base_unit = UnitSerializer()
    converted_unit = UnitSerializer()
    food = FoodSerializer(allow_null=True, required=False)
    base_amount = CustomDecimalField()
    converted_amount = CustomDecimalField()

    @extend_schema_field(str)
    def get_conversion_name(self, obj):
        text = f'{round(obj.base_amount)} {obj.base_unit} '
        if obj.food:
            text += f' {obj.food}'
        return text + f' = {round(obj.converted_amount)} {obj.converted_unit}'

    def create(self, validated_data):
        validated_data['space'] = validated_data.pop('space', self.context['request'].space)
        try:
            return UnitConversion.objects.get(
                food__name__iexact=validated_data.get('food', {}).get('name', None),
                base_unit__name__iexact=validated_data.get('base_unit', {}).get('name', None),
                converted_unit__name__iexact=validated_data.get('converted_unit', {}).get('name', None),
                space=validated_data['space']
            )
        except UnitConversion.DoesNotExist:
            validated_data['created_by'] = self.context['request'].user
            return super().create(validated_data)

    class Meta:
        model = UnitConversion
        fields = ('id', 'name', 'base_amount', 'base_unit', 'converted_amount', 'converted_unit', 'food', 'open_data_slug')


class NutritionInformationSerializer(serializers.ModelSerializer):
    carbohydrates = CustomDecimalField()
    fats = CustomDecimalField()
    proteins = CustomDecimalField()
    calories = CustomDecimalField()

    def create(self, validated_data):
        validated_data['space'] = self.context['request'].space
        return super().create(validated_data)

    class Meta:
        model = NutritionInformation
        fields = ('id', 'carbohydrates', 'fats', 'proteins', 'calories', 'source')


class RecipeBaseSerializer(WritableNestedModelSerializer):
    # TODO make days of new recipe a setting
    @extend_schema_field(bool)
    def is_recipe_new(self, obj):
        if getattr(obj, 'new_recipe', None) or obj.created_at > (timezone.now() - timedelta(days=7)):
            return True
        else:
            return False


class CommentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Comment
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'created_by', 'updated_at', ]


class RecipeOverviewSerializer(RecipeBaseSerializer):
    keywords = KeywordLabelSerializer(many=True, read_only=True)
    new = serializers.SerializerMethodField('is_recipe_new', read_only=True)
    recent = serializers.CharField(read_only=True)
    rating = CustomDecimalField(required=False, allow_null=True, read_only=True)
    last_cooked = serializers.DateTimeField(required=False, allow_null=True, read_only=True)
    created_by = UserSerializer(read_only=True)

    def create(self, validated_data):
        pass

    def update(self, instance, validated_data):
        return instance

    class Meta:
        model = Recipe
        fields = (
            'id', 'name', 'description', 'image', 'keywords', 'working_time',
            'waiting_time', 'created_by', 'created_at', 'updated_at',
            'internal', 'private', 'servings', 'servings_text', 'rating', 'last_cooked', 'new', 'recent'
        )
        # TODO having these readonly fields makes "RecipeOverview.ts" (API Client) not generate the RecipeOverviewToJSON second else block which leads to errors when using the api
        # TODO find a solution (custom schema?) to have these fields readonly (to save performance) and generate a proper client (two serializers would probably do the trick)
        # read_only_fields = ['id', 'name', 'description', 'image', 'keywords', 'working_time',
        #                     'waiting_time', 'created_by', 'created_at', 'updated_at',
        #                     'internal', 'servings', 'servings_text', 'rating', 'last_cooked', 'new', 'recent']
        read_only_fields = ['image', 'keywords', 'working_time',
                            'waiting_time', 'created_by', 'created_at', 'updated_at',
                            'internal', 'servings', 'servings_text', 'diameter', 'diameter_text', 'rating', 'last_cooked', 'new', 'recent']


class RecipeSerializer(RecipeBaseSerializer):
    nutrition = NutritionInformationSerializer(allow_null=True, required=False)
    properties = PropertySerializer(many=True, required=False)
    steps = StepSerializer(many=True)
    keywords = KeywordSerializer(many=True, required=False)
    shared = UserSerializer(many=True, required=False)
    rating = CustomDecimalField(required=False, allow_null=True, read_only=True)
    last_cooked = serializers.DateTimeField(required=False, allow_null=True, read_only=True)
    food_properties = serializers.SerializerMethodField('get_food_properties')
    created_by = UserSerializer(read_only=True)

    @extend_schema_field(serializers.JSONField)
    def get_food_properties(self, obj):
        # Skip expensive computation on CREATE - UI doesn't display it after create
        # User navigates to view page which triggers GET with full data
        # Fixes issue #4356 - N+1 queries causing gunicorn worker timeout
        view = self.context.get('view')
        if view and getattr(view, 'action', None) == 'create':
            return {}

        fph = FoodPropertyHelper(obj.space)  # initialize with object space since recipes might be viewed anonymously
        return fph.calculate_recipe_properties(obj)

    def validate_steps(self, steps):
        """
        extra validator for ingredients to not only check for space (which is done by generic writable nested serializer)
         but also check that the object does not belong to a private recipe that the user does not have access to
         """
        if hasattr(self, 'initial_data') and 'steps' in self.initial_data:
            steps = self.initial_data.get('steps')
            step_ids = [s['id'] for s in steps if 'id' in s]

            allowed_ids = Step.objects.filter(space=self.context['request'].space, id__in=step_ids).filter(
                Q(recipe__private=False) | Q(recipe__isnull=True) | Q(recipe__created_by=self.context['request'].user) | Q(
                    recipe__shared=self.context['request'].user)).values_list(
                'id', flat=True)

            if len(set(step_ids) - set(allowed_ids)) > 0:
                raise serializers.ValidationError("Forbidden")

    def validate(self, data):
        above_limit, msg = above_space_limit(self.context['request'].space)
        if above_limit:
            raise serializers.ValidationError(msg)
        return super().validate(data)

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        validated_data['space'] = self.context['request'].space
        return super().create(validated_data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # never return non http(s) urls (e.g. javascript:) as they are rendered as links in the frontend
        if 'source_url' in data and not is_safe_url(data['source_url']):
            data['source_url'] = None
        return data

    class Meta:
        model = Recipe
        fields = (
            'id', 'name', 'description', 'image', 'keywords', 'steps', 'working_time', 'waiting_time', 'created_by', 'created_at', 'updated_at', 'source_url',
            'internal', 'show_ingredient_overview', 'nutrition', 'properties', 'food_properties', 'servings', 'file_path', 'servings_text', 'diameter', 'diameter_text', 'rating',
            'last_cooked', 'private', 'shared'
        )
        read_only_fields = ['image', 'created_by', 'created_at', 'food_properties', 'file_path', ]


class RecipeImageSerializer(WritableNestedModelSerializer):
    image = serializers.ImageField(required=False, allow_null=True)
    image_url = serializers.CharField(max_length=4096, required=False, allow_null=True)

    def validate_image(self, value):
        if value and not is_file_type_allowed(value.name, image_only=True):
            raise serializers.ValidationError(_('Unsupported image type.'))
        return value

    def create(self, validated_data):
        if 'image' in validated_data and not is_file_type_allowed(validated_data['image'].name, image_only=True):
            return None
        return super().create(validated_data)

    def update(self, instance, validated_data):
        if 'image' in validated_data and not is_file_type_allowed(validated_data['image'].name, image_only=True):
            return None
        return super().update(instance, validated_data)

    class Meta:
        model = Recipe
        fields = ['image', 'image_url', ]


class RecipeBatchUpdateSerializer(serializers.Serializer):
    recipes = serializers.ListField(child=serializers.IntegerField())
    keywords_add = serializers.ListField(child=serializers.IntegerField())
    keywords_remove = serializers.ListField(child=serializers.IntegerField())
    keywords_set = serializers.ListField(child=serializers.IntegerField())
    keywords_remove_all = serializers.BooleanField(default=False)

    working_time = serializers.IntegerField(required=False, allow_null=True)
    waiting_time = serializers.IntegerField(required=False, allow_null=True)
    servings = serializers.IntegerField(required=False, allow_null=True)
    servings_text = serializers.CharField(required=False, allow_null=True, allow_blank=True)

    private = serializers.BooleanField(required=False, allow_null=True)
    shared_add = serializers.ListField(child=serializers.IntegerField())
    shared_remove = serializers.ListField(child=serializers.IntegerField())
    shared_set = serializers.ListField(child=serializers.IntegerField())
    shared_remove_all = serializers.BooleanField(default=False)

    show_ingredient_overview = serializers.BooleanField(required=False, allow_null=True)
    clear_description = serializers.BooleanField(required=False, allow_null=True)


class FoodBatchUpdateSerializer(serializers.Serializer):
    foods = serializers.ListField(child=serializers.IntegerField())

    category = serializers.IntegerField(required=False, allow_null=True)

    substitute_add = serializers.ListField(child=serializers.IntegerField())
    substitute_remove = serializers.ListField(child=serializers.IntegerField())
    substitute_set = serializers.ListField(child=serializers.IntegerField())
    substitute_remove_all = serializers.BooleanField(default=False)

    inherit_fields_add = serializers.ListField(child=serializers.IntegerField())
    inherit_fields_remove = serializers.ListField(child=serializers.IntegerField())
    inherit_fields_set = serializers.ListField(child=serializers.IntegerField())
    inherit_fields_remove_all = serializers.BooleanField(default=False)

    child_inherit_fields_add = serializers.ListField(child=serializers.IntegerField())
    child_inherit_fields_remove = serializers.ListField(child=serializers.IntegerField())
    child_inherit_fields_set = serializers.ListField(child=serializers.IntegerField())
    child_inherit_fields_remove_all = serializers.BooleanField(default=False)

    shopping_lists_add = serializers.ListField(child=serializers.IntegerField(), required=False)
    shopping_lists_remove = serializers.ListField(child=serializers.IntegerField(), required=False)
    shopping_lists_set = serializers.ListField(child=serializers.IntegerField(), required=False)
    shopping_lists_remove_all = serializers.BooleanField(default=False)

    substitute_children = serializers.BooleanField(required=False, allow_null=True)
    substitute_siblings = serializers.BooleanField(required=False, allow_null=True)
    ignore_shopping = serializers.BooleanField(required=False, allow_null=True)
    on_hand = serializers.BooleanField(required=False, allow_null=True)

    parent_remove = serializers.BooleanField(required=False, allow_null=True)
    parent_set = serializers.IntegerField(required=False, allow_null=True)


class UserSpaceBatchUpdateSerializer(serializers.Serializer):
    user_spaces = serializers.ListField(child=serializers.IntegerField())

    household = serializers.IntegerField(required=False, allow_null=True)
    group_set = serializers.ListField(child=serializers.IntegerField())


class CustomFilterSerializer(SpacedModelSerializer, WritableNestedModelSerializer):
    shared = UserSerializer(many=True, required=False)

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        return super().create(validated_data)

    def update(self, instance, validated_data):
        request = self.context.get('request', None)
        if request and request.user:
            if instance.created_by != request.user and not request.user.is_superuser:
                raise ValidationError(_('Permission Denied'))
        return super().update(instance, validated_data)

    class Meta:
        model = CustomFilter
        fields = ('id', 'name', 'search', 'shared', 'created_by')
        read_only_fields = ('created_by',)


class RecipeBookSerializer(SpacedModelSerializer, WritableNestedModelSerializer):
    created_by = UserSerializer(read_only=True)
    shared = UserSerializer(many=True)
    filter = CustomFilterSerializer(read_only=True, allow_null=True, required=False)
    filter_id = ScopedPrimaryKeyRelatedField(
        model=CustomFilter,
        source='filter',
        required=False,
        allow_null=True
    )

    def validate_filter_id(self, value):
        if value is not None:
            request = self.context.get('request', None)
            if request and request.user:
                space = getattr(request, 'space', None)
                if not space and request.user.is_authenticated:
                    try:
                        space = request.user.get_active_space()
                    except Exception:
                        space = None
                if (space and value.space != space) or not (value.created_by == request.user or request.user in value.shared.all() or request.user.is_superuser):
                    raise serializers.ValidationError(_('Permission Denied'))
        return value

    def to_internal_value(self, data):
        if isinstance(data, dict) and 'filter' in data and 'filter_id' not in data:
            if isinstance(data['filter'], int):
                data = data.copy()
                data['filter_id'] = data['filter']
            elif isinstance(data['filter'], dict) and 'id' in data['filter']:
                data = data.copy()
                data['filter_id'] = data['filter']['id']
            elif data['filter'] is None:
                data = data.copy()
                data['filter_id'] = None
        return super().to_internal_value(data)

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        return super().create(validated_data)

    class Meta:
        model = RecipeBook
        fields = ('id', 'name', 'description', 'shared', 'created_by', 'filter', 'filter_id', 'order')
        read_only_fields = ('created_by',)


class RecipeBookEntrySerializer(serializers.ModelSerializer):
    book_content = serializers.SerializerMethodField(method_name='get_book_content', read_only=True)
    recipe_content = serializers.SerializerMethodField(method_name='get_recipe_content', read_only=True)

    @extend_schema_field(RecipeBookSerializer)
    def get_book_content(self, obj):
        return RecipeBookSerializer(context={'request': self.context['request']}).to_representation(obj.book)

    @extend_schema_field(RecipeOverviewSerializer)
    def get_recipe_content(self, obj):
        crp = CustomRecipePermission()
        if crp.has_object_permission(self.context['request'], None, obj.recipe):
            return RecipeOverviewSerializer(context={'request': self.context['request']}).to_representation(obj.recipe)
        else:
            raise NotFound(detail=None, code=None)

    def create(self, validated_data):
        book = validated_data['book']
        recipe = validated_data['recipe']
        if not book.get_owner() == self.context['request'].user:
            raise NotFound(detail=None, code=None)

        crp = CustomRecipePermission()
        if not crp.has_object_permission(self.context['request'], None, recipe):
            raise NotFound(detail=None, code=None)

        obj, created = RecipeBookEntry.objects.get_or_create(book=book, recipe=recipe)
        return obj

    def update(self, instance, validated_data):
        # partial updates may only contain one of the fields, check against the resulting values
        book = validated_data.get('book', instance.book)
        recipe = validated_data.get('recipe', instance.recipe)
        if not book.get_owner() == self.context['request'].user:
            raise NotFound(detail=None, code=None)

        crp = CustomRecipePermission()
        if not crp.has_object_permission(self.context['request'], None, recipe):
            raise NotFound(detail=None, code=None)

        return super().update(instance, validated_data)

    class Meta:
        model = RecipeBookEntry
        fields = ('id', 'book', 'book_content', 'recipe', 'recipe_content',)


class MealPlanSerializer(SpacedModelSerializer, WritableNestedModelSerializer, ValidateRecipeMixin):
    recipe = RecipeOverviewSerializer(required=False, allow_null=True)
    recipe_name = serializers.CharField(source='recipe.name', read_only=True)
    meal_type = MealTypeSerializer()
    meal_type_name = serializers.CharField(source='meal_type.name', read_only=True)  # TODO deprecate once old meal plan was removed
    note_markdown = serializers.SerializerMethodField('get_note_markdown')
    servings = CustomDecimalField()
    shopping = serializers.SerializerMethodField('in_shopping')
    addshopping = serializers.BooleanField(write_only=True, required=False)

    to_date = serializers.DateTimeField(required=False)

    @extend_schema_field(str)
    def get_note_markdown(self, obj):
        return markdown(obj.note)

    @extend_schema_field(bool)
    def in_shopping(self, obj):
        return obj.shoppinglistrecipe_set.count() > 0

    @staticmethod
    def _apply_default_time(dt, meal_type_obj):
        """Apply default time to a datetime that has no explicit time (midnight local).

        Priority: explicit time > meal_type.time > noon fallback.
        Returns the datetime unchanged if it already has a non-midnight local time.
        """
        local_dt = timezone.localtime(dt)
        if local_dt.hour != 0 or local_dt.minute != 0 or local_dt.second != 0:
            return local_dt

        if meal_type_obj and meal_type_obj.time:
            return local_dt.replace(hour=meal_type_obj.time.hour, minute=meal_type_obj.time.minute, second=0)
        return local_dt.replace(hour=12, minute=0, second=0)

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user

        meal_type_obj = None
        meal_type_data = self.context['request'].data.get('meal_type')
        if isinstance(meal_type_data, dict):
            meal_type_id = meal_type_data.get('id')
        else:
            meal_type_id = meal_type_data
        if meal_type_id:
            meal_type_obj = MealType.objects.filter(pk=meal_type_id, space=self.context['request'].space).first()

        validated_data['from_date'] = self._apply_default_time(validated_data['from_date'], meal_type_obj)

        if 'to_date' not in validated_data or validated_data['to_date'] is None:
            validated_data['to_date'] = validated_data['from_date']
        else:
            validated_data['to_date'] = self._apply_default_time(validated_data['to_date'], meal_type_obj)

        add_to_shopping = False
        try:
            add_to_shopping = validated_data.pop('addshopping', False)
        except KeyError:
            pass

        mealplan = super().create(validated_data)
        if add_to_shopping and self.context['request'].data.get('recipe', None):
            SLR = RecipeShoppingEditor(self.context['request'], user=validated_data['created_by'], space=validated_data['space'])
            SLR.create(mealplan=mealplan, servings=validated_data['servings'])
        return mealplan

    def update(self, obj, validated_data):
        if sr := ShoppingListRecipe.objects.filter(mealplan=obj.id).first():
            SLR = RecipeShoppingEditor(self.context['request'], user=obj.created_by, space=obj.space, id=sr.id)
            SLR.edit(mealplan=obj, servings=validated_data['servings'])

        return super().update(obj, validated_data)

    class Meta:
        model = MealPlan
        fields = (
            'id', 'title', 'recipe', 'servings', 'note', 'note_markdown',
            'from_date', 'to_date', 'meal_type', 'created_by', 'recipe_name',
            'meal_type_name', 'shopping', 'addshopping'
        )
        read_only_fields = ('created_by',)


class AutoMealPlanSerializer(serializers.Serializer):
    start_date = serializers.DateTimeField()
    end_date = serializers.DateTimeField()
    meal_type_id = serializers.IntegerField()
    keywords = serializers.ListField(child=serializers.IntegerField(), required=False, default=[])
    keyword_mode = serializers.ChoiceField(choices=['or', 'and'], default='and')
    servings = CustomDecimalField()
    shared = UserSerializer(many=True, required=False, allow_null=True)
    addshopping = serializers.BooleanField()


class ShoppingListRecipeSerializer(serializers.ModelSerializer, ValidateRecipeMixin):
    recipe_data = RecipeOverviewSerializer(source='recipe', read_only=True, required=False)
    meal_plan_data = MealPlanSerializer(source='mealplan', read_only=True, required=False)
    servings = CustomDecimalField()
    created_by = UserSerializer(read_only=True)

    def validate_mealplan(self, mealplan):
        if not has_meal_plan_permission(self.context['request'], mealplan):
            raise ValidationError('Permission Denied')
        return mealplan

    def create(self, validated_data):
        validated_data['space'] = self.context['request'].space
        validated_data['created_by'] = self.context['request'].user
        return super().create(validated_data)

    def update(self, instance, validated_data):
        if 'servings' in validated_data and self.context.get('view', None).__class__.__name__ != 'ShoppingListViewSet':
            SLR = RecipeShoppingEditor(self.context['request'], user=self.context['request'].user, space=self.context['request'].space)
            SLR.edit_servings(servings=validated_data['servings'], id=instance.id)
        return super().update(instance, validated_data)

    class Meta:
        model = ShoppingListRecipe
        fields = ('id', 'name', 'recipe', 'recipe_data', 'meal_plan_data', 'mealplan', 'servings', 'created_by',)
        read_only_fields = ('id', 'created_by',)


class FoodShoppingSerializer(serializers.ModelSerializer):
    supermarket_category = SupermarketCategorySerializer(read_only=True)
    shopping_lists = ShoppingListSerializer(read_only=True, many=True)

    # TODO duplicate code with FoodSerializer, merge into one or use proper function
    def create(self, validated_data):
        name = validated_data['name'].strip()

        if plural_name := validated_data.pop('plural_name', None):
            plural_name = plural_name.strip()

        if food := Food.objects.filter(Q(name__iexact=name) | Q(plural_name__iexact=name)).first():
            return food

        if not has_group_permission(self.context['request'], ['user']):
            raise ValidationError(_('You do not have the required permissions to create food.'))

        space = validated_data.pop('space', self.context['request'].space)
        # supermarket category needs to be handled manually as food.get or create does not create nested serializers unlike a super.create of serializer
        if 'supermarket_category' in validated_data and validated_data['supermarket_category']:
            sm_category = validated_data['supermarket_category']
            sc_name = sm_category.pop('name', None)
            validated_data['supermarket_category'], sc_created = SupermarketCategory.objects.get_or_create(
                name=sc_name,
                space=space, defaults=sm_category)

        if properties_food_unit := validated_data.pop('properties_food_unit', None):
            properties_food_unit = Unit.objects.filter(name=properties_food_unit['name']).first()

        obj, created = Food.objects.get_or_create(name=name, plural_name=plural_name, space=space,
                                                  properties_food_unit=properties_food_unit,
                                                  defaults=validated_data)

        return obj

    def update(self, instance, validated_data):
        name = validated_data.get('name', '').strip()
        if name and name.lower() != instance.name.lower():
            if not has_group_permission(self.context['request'], ['user']):
                raise ValidationError(_('You do not have the required permissions to update food.'))
        if not has_group_permission(self.context['request'], ['user']):
            return instance
        return super().update(instance, validated_data)

    class Meta:
        model = Food
        fields = ('id', 'name', 'plural_name', 'supermarket_category', 'shopping_lists')


class ShoppingListEntrySerializer(WritableNestedModelSerializer):
    food = FoodShoppingSerializer(allow_null=True)
    unit = UnitSerializer(allow_null=True, required=False)
    shopping_lists = ShoppingListSerializer(many=True, required=False)
    list_recipe_data = serializers.SerializerMethodField(method_name='get_list_recipe_data', read_only=True)
    amount = CustomDecimalField()
    created_by = UserSerializer(read_only=True)
    completed_at = serializers.DateTimeField(allow_null=True, required=False)
    mealplan_id = serializers.IntegerField(required=False, write_only=True,
                                           help_text='If a mealplan id is given try to find existing or create new ShoppingListRecipe with that meal plan and link entry to it')

    def get_fields(self, *args, **kwargs):
        fields = super().get_fields(*args, **kwargs)

        # autosync values are only needed for frequent 'checked' value updating
        if self.context['request'] and bool(int(self.context['request'].query_params.get('autosync', False))):
            for f in list(set(fields) - set(['id', 'checked', 'updated_at', ])):
                del fields[f]
        return fields

    def run_validation(self, data):
        if self.root.instance.__class__.__name__ == 'ShoppingListEntry':
            if (
                    data.get('checked', False)
                    and self.root.instance
                    and not self.root.instance.checked
            ):
                # if checked flips from false to true set completed datetime
                data['completed_at'] = timezone.now()

            elif not data.get('checked', False):
                # if not checked set completed to None
                data['completed_at'] = None
            else:
                # otherwise don't write anything
                if 'completed_at' in data:
                    del data['completed_at']

        return super().run_validation(data)

    @extend_schema_field(ShoppingListRecipeSerializer)
    def get_list_recipe_data(self, obj):
        if not obj.list_recipe:
            return None

        if obj.list_recipe.recipe and not CustomRecipePermission().has_object_permission(
                self.context['request'], None, obj.list_recipe.recipe):
            return None

        return ShoppingListRecipeSerializer(context=self.context).to_representation(obj.list_recipe)

    def validate_list_recipe(self, list_recipe):
        request = self.context['request']
        if list_recipe is None:
            return list_recipe
        if (list_recipe.created_by_id not in get_household_user_ids(request.user_space)
                or (list_recipe.mealplan and not has_meal_plan_permission(request, list_recipe.mealplan))
                or (list_recipe.recipe and not has_recipe_permission(request, list_recipe.recipe))):
            raise ValidationError('Permission Denied')
        return list_recipe

    def create(self, validated_data):
        validated_data['space'] = self.context['request'].space
        validated_data['created_by'] = self.context['request'].user

        if mealplan_id := validated_data.pop('mealplan_id', None):
            request = self.context['request']
            mealplan = MealPlan.objects.filter(id=mealplan_id, space=request.space).first()
            if mealplan and has_meal_plan_permission(request, mealplan):
                household_ids = get_household_user_ids(request.user_space)
                if existing_slr := ShoppingListRecipe.objects.filter(mealplan=mealplan, space=request.space, created_by__in=household_ids).first():
                    validated_data['list_recipe'] = existing_slr
                else:
                    validated_data['list_recipe'] = ShoppingListRecipe.objects.create(mealplan=mealplan, space=request.space, created_by=request.user)

        obj = super().create(validated_data)

        if self.context['request'].user.userpreference.shopping_update_food_lists and obj.shopping_lists.count() == 0:
            obj.shopping_lists.clear()
            obj.shopping_lists.set(obj.food.shopping_lists.all())

        return obj

    def update(self, instance, validated_data):
        user = self.context['request'].user

        if 'mealplan_id' in validated_data:
            del validated_data['mealplan_id']

        # update the onhand for food if shopping_add_onhand is True
        if user.userpreference.shopping_add_onhand:
            if checked := validated_data.get('checked', None):
                validated_data['completed_at'] = timezone.now()
                instance.food.onhand_users.add(*User.objects.filter(id__in=get_household_user_ids(self.context['request'].user_space)))
            elif not checked:
                instance.food.onhand_users.remove(*User.objects.filter(id__in=get_household_user_ids(self.context['request'].user_space)))
        return super().update(instance, validated_data)

    class Meta:
        model = ShoppingListEntry
        fields = (
            'id', 'list_recipe', 'shopping_lists', 'food', 'unit', 'amount', 'order', 'checked', 'ingredient',
            'list_recipe_data', 'created_by', 'created_at', 'updated_at', 'completed_at', 'delay_until', 'mealplan_id'
        )
        read_only_fields = ('id', 'created_by', 'created_at')


class ShoppingListEntrySimpleCreateSerializer(serializers.Serializer):
    amount = CustomDecimalField()
    unit_id = serializers.IntegerField(allow_null=True)
    food_id = serializers.IntegerField(allow_null=True)
    ingredient_id = serializers.IntegerField(allow_null=True)


class ShoppingListEntryBulkCreateSerializer(serializers.Serializer):
    entries = serializers.ListField(child=ShoppingListEntrySimpleCreateSerializer())
    shopping_lists_ids = serializers.ListField(child=serializers.IntegerField(), required=False)


class ShoppingListEntryBulkSerializer(serializers.Serializer):
    ids = serializers.ListField()
    checked = serializers.BooleanField(required=False, allow_null=True)
    timestamp = serializers.DateTimeField(read_only=True, required=False)

    shopping_lists_add = serializers.ListField(child=serializers.IntegerField(), required=False)
    shopping_lists_remove = serializers.ListField(child=serializers.IntegerField(), required=False)
    shopping_lists_set = serializers.ListField(child=serializers.IntegerField(), required=False)
    shopping_lists_remove_all = serializers.BooleanField(default=False)


# TODO deprecate
class ShoppingListEntryCheckedSerializer(serializers.ModelSerializer):
    class Meta:
        model = ShoppingListEntry
        fields = ('id', 'checked')


class ShareLinkSerializer(SpacedModelSerializer):
    class Meta:
        model = ShareLink
        fields = '__all__'


class CookLogSerializer(serializers.ModelSerializer, ValidateRecipeMixin):
    recipe_read_access = True
    created_by = UserSerializer(read_only=True)

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        validated_data['space'] = self.context['request'].space
        return super().create(validated_data)

    class Meta:
        model = CookLog
        fields = ('id', 'recipe', 'servings', 'rating', 'comment', 'created_by', 'created_at', 'updated_at')
        read_only_fields = ('id', 'created_by')


class ViewLogSerializer(serializers.ModelSerializer, ValidateRecipeMixin):
    recipe_read_access = True

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        validated_data['space'] = self.context['request'].space

        view_log = ViewLog.objects.filter(recipe=validated_data['recipe'], created_by=self.context['request'].user, created_at__gt=(timezone.now() - timezone.timedelta(minutes=5)),
                                          space=self.context['request'].space).first()
        if not view_log:
            view_log = ViewLog.objects.create(recipe=validated_data['recipe'], created_by=self.context['request'].user, space=self.context['request'].space)

        return view_log

    class Meta:
        model = ViewLog
        fields = ('id', 'recipe', 'created_by', 'created_at')
        read_only_fields = ('created_by',)


class ImportLogSerializer(serializers.ModelSerializer):
    keyword = KeywordSerializer(read_only=True)

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        validated_data['space'] = self.context['request'].space
        return super().create(validated_data)

    class Meta:
        model = ImportLog
        fields = (
            'id', 'type', 'msg', 'running', 'keyword', 'total_recipes', 'imported_recipes', 'created_by', 'created_at')
        read_only_fields = ('created_by',)


class ExportLogSerializer(serializers.ModelSerializer):

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        validated_data['space'] = self.context['request'].space
        return super().create(validated_data)

    class Meta:
        model = ExportLog
        fields = (
            'id', 'type', 'msg', 'running', 'total_recipes', 'exported_recipes', 'cache_duration',
            'possibly_not_expired',
            'created_by', 'created_at')
        read_only_fields = ('created_by',)


class AutomationSerializer(serializers.ModelSerializer):

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        validated_data['space'] = self.context['request'].space
        return super().create(validated_data)

    class Meta:
        model = Automation
        fields = (
            'id', 'type', 'name', 'description', 'param_1', 'param_2', 'param_3', 'order', 'disabled', 'created_by',)
        read_only_fields = ('created_by',)


class InventoryLocationSerializer(UniqueFieldsMixin, SpacedModelSerializer, WritableNestedModelSerializer):
    household = HouseholdSerializer(read_only=True)
    household_id = ScopedPrimaryKeyRelatedField(
        model=Household,
        source='household',
        required=False,
    )

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        validated_data['space'] = self.context['request'].space
        return super().create(validated_data)

    class Meta:
        model = InventoryLocation
        fields = ('id', 'name', 'is_freezer', 'household', 'household_id')


class InventoryEntrySerializer(SpacedModelSerializer, WritableNestedModelSerializer):
    inventory_location = InventoryLocationSerializer()
    food = FoodSerializer()
    unit = UnitSerializer()
    label = serializers.SerializerMethodField('get_label')

    def get_label(self, obj):
        text = f'#{obj.code} - {round(obj.amount, 2)}'
        if obj.unit:
            text += f' ({obj.unit})'
        text += f' {obj.food.name}'
        return text

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        validated_data['space'] = self.context['request'].space

        instance = super().create(validated_data)

        if not instance.code:
            instance.code = hex(instance.id)[2:].upper()
            instance.save()

        InventoryLog.objects.create(
            space=instance.space,
            entry=instance,
            booking_type=InventoryLog.B_ADD,
            old_amount=0,
            new_amount=instance.amount,
            old_inventory_location=instance.inventory_location,
            new_inventory_location=instance.inventory_location,
        )

        return instance

    def update(self, instance, validated_data):
        old_amount = instance.amount
        old_inventory_location = instance.inventory_location

        instance = super().update(instance, validated_data)

        if old_amount != instance.amount or old_inventory_location != instance.inventory_location:
            booking_type = InventoryLog.B_MOVE if old_inventory_location != instance.inventory_location else InventoryLog.B_REMOVE
            InventoryLog.objects.create(
                space=instance.space,
                entry=instance,
                booking_type=booking_type,
                old_amount=old_amount,
                new_amount=instance.amount,
                old_inventory_location=old_inventory_location,
                new_inventory_location=instance.inventory_location,
            )

        return instance

    class Meta:
        model = InventoryEntry
        fields = (
            'id', 'inventory_location', 'sub_location', 'code',
            'food', 'unit', 'amount', 'expires', 'note', 'label', 'created_at', 'created_by'
        )
        read_only_fields = ('id', 'created_at', 'created_by')


class InventoryLogSerializer(SpacedModelSerializer):
    old_inventory_location = InventoryLocationSerializer()
    new_inventory_location = InventoryLocationSerializer()
    entry = InventoryEntrySerializer()

    def create(self, validated_data):
        raise ValidationError('Cannot create using this endpoint')

    def update(self, instance, validated_data):
        raise ValidationError('Cannot update using this endpoint')

    class Meta:
        model = InventoryLog
        fields = ('id', 'entry', 'booking_type', 'old_amount', 'new_amount', 'old_inventory_location', 'new_inventory_location', 'note', 'created_at')


class InviteLinkSerializer(WritableNestedModelSerializer):
    group = GroupSerializer()
    household = HouseholdSerializer(required=False, allow_null=True)
    email_sent = serializers.SerializerMethodField()

    @extend_schema_field(bool)
    def get_email_sent(self, obj):
        """Return whether the invite email was successfully sent."""
        return getattr(obj, '_email_sent', False)

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        validated_data['space'] = self.context['request'].space
        obj = super().create(validated_data)

        # Track email status - default to False
        obj._email_sent = False

        if obj.email and EMAIL_HOST != '':
            try:
                if InviteLink.objects.filter(space=self.context['request'].space,
                                             created_at__gte=timezone.now() - timedelta(hours=4)).count() < 20:
                    message = _('Hello') + '!\n\n' + _('You have been invited by ') + escape(
                        self.context['request'].user.get_user_display_name())
                    message += _(' to join their Tandoor Recipes space ') + escape(
                        self.context['request'].space.name) + '.\n\n'
                    message += _('Click the following link to activate your account: ') + self.context[
                        'request'].build_absolute_uri(reverse('view_invite', args=[str(obj.uuid)])) + '\n\n'
                    message += _('If the link does not work use the following code to manually join the space: ') + str(
                        obj.uuid) + '\n\n'
                    message += _('The invitation is valid until ') + str(obj.valid_until) + '\n\n'
                    message += _(
                        'Tandoor Recipes is an Open Source recipe manager. Check it out on GitHub ') + 'https://github.com/vabene1111/recipes/'

                    send_mail(
                        _('Tandoor Recipes Invite'),
                        message,
                        None,
                        [obj.email],
                        fail_silently=False,
                    )
                    obj._email_sent = True
            except (SMTPException, BadHeaderError, TimeoutError, OSError) as e:
                print(f"Failed to send invite email to {obj.email}: {type(e).__name__}: {e}")
                obj._email_sent = False

        return obj

    class Meta:
        model = InviteLink
        fields = (
            'id', 'uuid', 'email', 'group', 'household', 'valid_until', 'used_by', 'reusable', 'internal_note', 'created_by',
            'created_at', 'email_sent',)
        read_only_fields = ('id', 'uuid', 'used_by', 'created_by', 'created_at', 'email_sent',)


# CORS, REST and Scopes aren't currently working
# Scopes are evaluating before REST has authenticated the user assigning a None space
# I've made the change below to fix the bookmarklet, other serializers likely need a similar/better fix
class BookmarkletImportListSerializer(serializers.ModelSerializer):
    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        validated_data['space'] = self.context['request'].space
        return super().create(validated_data)

    class Meta:
        model = BookmarkletImport
        fields = ('id', 'url', 'created_by', 'created_at')
        read_only_fields = ('created_by', 'space')


class BookmarkletImportSerializer(BookmarkletImportListSerializer):
    class Meta:
        model = BookmarkletImport
        fields = ('id', 'url', 'html', 'created_by', 'created_at')
        read_only_fields = ('created_by', 'space')


# OAuth / Auth Token related Serializers

class AccessTokenSerializer(serializers.ModelSerializer):
    token = serializers.SerializerMethodField('get_token')

    def create(self, validated_data):
        validated_data['token'] = f'tda_{str(uuid.uuid4()).replace("-", "_")}'
        validated_data['user'] = self.context['request'].user
        return super().create(validated_data)

    @extend_schema_field(str)
    def get_token(self, obj):
        if (timezone.now() - obj.created).total_seconds() < 15:
            return obj.token
        if obj.scope == 'bookmarklet' or obj.scope == 'mealplan':
            # bookmarklet and mealplan only tokens are always returned because they have very limited access and are needed for the bookmarklet function to work
            return obj.token
        return f'tda_************_******_***********{obj.token[len(obj.token) - 4:]}'

    class Meta:
        model = AccessToken
        fields = ('id', 'token', 'expires', 'scope', 'created', 'updated')
        read_only_fields = ('id', 'token',)


class LocalizationSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=8, read_only=True)
    language = serializers.CharField(read_only=True)

    class Meta:
        fields = '__ALL__'


class ServerSettingsSerializer(serializers.Serializer):
    # TODO add all other relevant settings including path/url related ones?
    shopping_min_autosync_interval = serializers.CharField()
    # enable_pdf_export = serializers.BooleanField()  # Removed: pyppeteer dependency removed
    disable_external_connectors = serializers.BooleanField()
    terms_url = serializers.CharField()
    privacy_url = serializers.CharField()
    imprint_url = serializers.CharField()
    hosted = serializers.BooleanField()
    debug = serializers.BooleanField()
    version = serializers.CharField()
    email = serializers.BooleanField()

    unauthenticated_theme_from_space = serializers.IntegerField()
    force_theme_from_space = serializers.IntegerField()
    enable_signup = serializers.BooleanField()
    socialaccount_only = serializers.BooleanField()

    logo_color_32 = serializers.ImageField(default=None)
    logo_color_128 = serializers.CharField(default=None)
    logo_color_144 = serializers.CharField(default=None)
    logo_color_180 = serializers.CharField(default=None)
    logo_color_192 = serializers.CharField(default=None)
    logo_color_512 = serializers.CharField(default=None)
    logo_color_svg = serializers.CharField(default=None)
    custom_space_theme = serializers.CharField(default=None)
    nav_logo = serializers.CharField(default=None)
    nav_bg_color = serializers.CharField(default=None)

    class Meta:
        fields = '__ALL__'
        read_only_fields = '__ALL__'


class FdcQueryFoodsSerializer(serializers.Serializer):
    fdcId = serializers.IntegerField()
    description = serializers.CharField()
    dataType = serializers.CharField()


class FdcQuerySerializer(serializers.Serializer):
    totalHits = serializers.IntegerField()
    currentPage = serializers.IntegerField()
    totalPages = serializers.IntegerField()
    foods = FdcQueryFoodsSerializer(many=True)


class GenericModelReferenceSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    model = serializers.CharField()
    name = serializers.CharField()


# Export/Import Serializers

class KeywordExportSerializer(KeywordSerializer):
    class Meta:
        model = Keyword
        fields = ('name', 'description', 'created_at', 'updated_at')


class NutritionInformationExportSerializer(NutritionInformationSerializer):
    class Meta:
        model = NutritionInformation
        fields = ('carbohydrates', 'fats', 'proteins', 'calories', 'source')


class SupermarketCategoryExportSerializer(SupermarketCategorySerializer):
    class Meta:
        model = SupermarketCategory
        fields = ('name',)


class UnitExportSerializer(UnitSerializer):
    class Meta:
        model = Unit
        fields = ('name', 'plural_name', 'description')


class FoodExportSerializer(FoodSerializer):
    supermarket_category = SupermarketCategoryExportSerializer(allow_null=True, required=False)

    class Meta:
        model = Food
        fields = ('name', 'plural_name', 'ignore_shopping', 'supermarket_category',)


class IngredientExportSerializer(WritableNestedModelSerializer):
    food = FoodExportSerializer(allow_null=True)
    unit = UnitExportSerializer(allow_null=True)
    amount = CustomDecimalField()

    def create(self, validated_data):
        validated_data['space'] = self.context['request'].space
        return super().create(validated_data)

    class Meta:
        model = Ingredient
        fields = ('food', 'unit', 'amount', 'note', 'order', 'is_header', 'no_amount')


class StepExportSerializer(WritableNestedModelSerializer):
    ingredients = IngredientExportSerializer(many=True)

    def create(self, validated_data):
        validated_data['space'] = self.context['request'].space
        return super().create(validated_data)

    class Meta:
        model = Step
        fields = ('name', 'instruction', 'ingredients', 'time', 'order', 'show_as_header', 'show_ingredients_table')


class RecipeExportSerializer(WritableNestedModelSerializer):
    nutrition = NutritionInformationSerializer(allow_null=True, required=False)
    steps = StepExportSerializer(many=True)
    keywords = KeywordExportSerializer(many=True)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # never return non http(s) urls (e.g. javascript:) as they are rendered as links in the frontend
        if 'source_url' in data and not is_safe_url(data['source_url']):
            data['source_url'] = None
        return data

    class Meta:
        model = Recipe
        fields = (
            'name', 'description', 'keywords', 'steps', 'working_time',
            'waiting_time', 'internal', 'nutrition', 'servings', 'servings_text', 'source_url',
        )

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        validated_data['space'] = self.context['request'].space
        return super().create(validated_data)


class RecipeShoppingUpdateSerializer(serializers.ModelSerializer):
    list_recipe = serializers.IntegerField(write_only=True, allow_null=True, required=False,
                                           help_text=_("Existing shopping list to update"))
    ingredients = serializers.ListField(child=serializers.IntegerField(write_only=True, allow_null=True, required=False, help_text=_(
        "List of ingredient IDs from the recipe to add, if not provided all ingredients will be added.")))
    servings = serializers.IntegerField(default=1, write_only=True, allow_null=True, required=False, help_text=_(
        "Providing a list_recipe ID and servings of 0 will delete that shopping list."))

    class Meta:
        model = Recipe
        fields = ['id', 'list_recipe', 'ingredients', 'servings', ]


class FoodShoppingUpdateSerializer(serializers.ModelSerializer):
    amount = serializers.IntegerField(write_only=True, allow_null=True, required=False,
                                      help_text=_("Amount of food to add to the shopping list"))
    unit = serializers.IntegerField(write_only=True, allow_null=True, required=False,
                                    help_text=_("ID of unit to use for the shopping list"))
    delete = serializers.ChoiceField(choices=['true'], write_only=True, allow_null=True, allow_blank=True,
                                     help_text=_("When set to true will delete all food from active shopping lists."))

    class Meta:
        model = Recipe
        fields = ['id', 'amount', 'unit', 'delete', ]


# non model serializers

class RecipeFromSourceSerializer(serializers.Serializer):
    url = serializers.CharField(max_length=4096, required=False, allow_null=True, allow_blank=True)
    data = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    bookmarklet = serializers.IntegerField(required=False, allow_null=True, )


class SourceImportFoodSerializer(serializers.Serializer):
    name = serializers.CharField()


class SourceImportUnitSerializer(serializers.Serializer):
    name = serializers.CharField()


class SourceImportIngredientSerializer(serializers.Serializer):
    amount = serializers.FloatField()
    food = SourceImportFoodSerializer()
    unit = SourceImportUnitSerializer()
    note = serializers.CharField(required=False)
    order = serializers.IntegerField(required=False, allow_null=True)
    original_text = serializers.CharField()


class SourceImportStepSerializer(serializers.Serializer):
    instruction = serializers.CharField()
    ingredients = SourceImportIngredientSerializer(many=True)
    show_ingredients_table = serializers.BooleanField(default=True)


class SourceImportKeywordSerializer(serializers.Serializer):
    id = serializers.IntegerField(allow_null=True)
    label = serializers.CharField()
    name = serializers.CharField()
    import_keyword = serializers.BooleanField(default=True)


class SourceImportPropertyTypeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class SourceImportPropertySerializer(serializers.Serializer):
    property_type = SourceImportPropertyTypeSerializer(many=False)
    property_amount = serializers.FloatField()


class SourceImportRecipeSerializer(serializers.Serializer):
    steps = SourceImportStepSerializer(many=True)
    internal = serializers.BooleanField(default=True)
    source_url = serializers.URLField()
    name = serializers.CharField()
    description = serializers.CharField(default=None)
    servings = serializers.IntegerField(default=1)
    servings_text = serializers.CharField(default='')
    working_time = serializers.IntegerField(default=0)
    waiting_time = serializers.IntegerField(default=0)
    image_url = serializers.URLField(default=None)
    keywords = SourceImportKeywordSerializer(many=True, default=[])

    properties = serializers.ListField(child=SourceImportPropertySerializer(), default=[])


class SourceImportDuplicateSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class RecipeFromSourceResponseSerializer(serializers.Serializer):
    recipe = SourceImportRecipeSerializer(default=None)
    recipe_id = serializers.IntegerField(default=None)
    images = serializers.ListField(child=serializers.CharField(), default=[], allow_null=False)
    error = serializers.BooleanField(default=False)
    msg = serializers.CharField(max_length=1024, default='')
    duplicates = serializers.ListField(child=SourceImportDuplicateSerializer(), default=[], allow_null=False)


class AiImportSerializer(serializers.Serializer):
    ai_provider_id = serializers.IntegerField()
    file = serializers.FileField(allow_null=True)
    text = serializers.CharField(allow_null=True, allow_blank=True)
    recipe_id = serializers.CharField(allow_null=True, allow_blank=True)


class ExportRequestSerializer(serializers.Serializer):
    type = serializers.CharField()
    all = serializers.BooleanField(default=False)
    recipes = RecipeSimpleSerializer(many=True, default=[])
    custom_filter = CustomFilterSerializer(many=False, default=None, allow_null=True)


class ImportOpenDataSerializer(serializers.Serializer):
    selected_version = serializers.CharField()
    selected_datatypes = serializers.ListField(child=serializers.CharField())
    update_existing = serializers.BooleanField(default=True)
    use_metric = serializers.BooleanField(default=True)


class ImportOpenDataResponseDetailSerializer(serializers.Serializer):
    total_created = serializers.IntegerField(default=0)
    total_updated = serializers.IntegerField(default=0)
    total_untouched = serializers.IntegerField(default=0)
    total_errored = serializers.IntegerField(default=0)


class ImportOpenDataResponseSerializer(serializers.Serializer):
    food = ImportOpenDataResponseDetailSerializer(required=False)
    unit = ImportOpenDataResponseDetailSerializer(required=False)
    category = ImportOpenDataResponseDetailSerializer(required=False)
    property = ImportOpenDataResponseDetailSerializer(required=False)
    store = ImportOpenDataResponseDetailSerializer(required=False)
    conversion = ImportOpenDataResponseDetailSerializer(required=False)


class ImportOpenDataVersionMetaDataSerializer(serializers.Serializer):
    food = serializers.IntegerField()
    unit = serializers.IntegerField()
    category = serializers.IntegerField()
    property = serializers.IntegerField()
    store = serializers.IntegerField()
    conversion = serializers.IntegerField()


class ImportOpenDataMetaDataSerializer(serializers.Serializer):
    versions = serializers.ListField(child=serializers.CharField())
    datatypes = serializers.ListField(child=serializers.CharField())

    base = ImportOpenDataVersionMetaDataSerializer()
    cs = ImportOpenDataVersionMetaDataSerializer()
    da = ImportOpenDataVersionMetaDataSerializer()
    de = ImportOpenDataVersionMetaDataSerializer()
    el = ImportOpenDataVersionMetaDataSerializer()
    en = ImportOpenDataVersionMetaDataSerializer()
    es = ImportOpenDataVersionMetaDataSerializer()
    fr = ImportOpenDataVersionMetaDataSerializer()
    hu = ImportOpenDataVersionMetaDataSerializer()
    it = ImportOpenDataVersionMetaDataSerializer()
    nb_NO = ImportOpenDataVersionMetaDataSerializer()
    nl = ImportOpenDataVersionMetaDataSerializer()
    pl = ImportOpenDataVersionMetaDataSerializer()
    pt = ImportOpenDataVersionMetaDataSerializer()
    pt_BR = ImportOpenDataVersionMetaDataSerializer()
    sk = ImportOpenDataVersionMetaDataSerializer()
    sl = ImportOpenDataVersionMetaDataSerializer()
    zh_Hans = ImportOpenDataVersionMetaDataSerializer()


class IngredientParserRequestSerializer(serializers.Serializer):
    ingredient = serializers.CharField(required=False)
    ingredients = serializers.ListField(child=serializers.CharField(allow_blank=True), required=False)


class IngredientParserResponseSerializer(serializers.Serializer):
    ingredient = IngredientSimpleSerializer(many=False, allow_null=True)
    ingredients = IngredientSimpleSerializer(many=True)
