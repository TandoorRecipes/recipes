from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils.translation import gettext_lazy as _
from django_scopes import scopes_disabled
from meilisearch.errors import MeilisearchApiError

from cookbook.helper import meilisearch_helper
from cookbook.models import Recipe

BATCH_SIZE = 500


# can be executed at the command line with 'python manage.py meilisearch_reindex'
class Command(BaseCommand):
    help = _('Rebuilds the Meilisearch recipe index')

    def add_arguments(self, parser):
        parser.add_argument('--if-missing', action='store_true', help=_('Only rebuild when the index does not exist or is not configured'))

    def handle(self, *args, **options):
        if not meilisearch_helper.enabled():
            raise CommandError(_('MEILISEARCH_URL is not set.'))

        client = meilisearch_helper._client()
        if options['if_missing']:
            try:
                # an index created implicitly by a recipe save lacks the space filter that search needs
                configured = 'space' in client.index(settings.MEILISEARCH_INDEX).get_filterable_attributes()
            except MeilisearchApiError as e:
                if e.code != 'index_not_found':
                    raise
                configured = False
            if configured:
                self.stdout.write(_('Meilisearch index already exists, skipping.'))
                return

        tasks = [meilisearch_helper.configure_index(), client.index(settings.MEILISEARCH_INDEX).delete_all_documents()]

        with scopes_disabled():
            ids = list(Recipe.objects.order_by('id').values_list('id', flat=True))
        for start in range(0, len(ids), BATCH_SIZE):
            tasks.append(meilisearch_helper.sync_recipes(ids[start:start + BATCH_SIZE]))

        for task in tasks:
            result = client.wait_for_task(task.task_uid, timeout_in_ms=600000)
            if result.status != 'succeeded':
                raise CommandError(_('Meilisearch indexing failed: ') + str(result.error))
        self.stdout.write(self.style.SUCCESS(_('Indexed %(count)s recipes.') % {'count': len(ids)}))
