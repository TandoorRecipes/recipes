import json
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from cookbook.models import AiProvider


@pytest.fixture
def ai_provider(space_1):
    return AiProvider.objects.create(
        name='test_provider',
        space=space_1,
        api_key='test-key',
        model_name='gpt-4o',
    )


@pytest.fixture
def ai_space(space_1, ai_provider):
    space_1.ai_provider = ai_provider
    space_1.save()
    return space_1


@pytest.fixture
def ai_import_mocks():
    recipe = {
        'steps': [],
        'internal': True,
        'source_url': 'https://example.com/recipe',
        'name': 'Mock Recipe',
        'description': '',
        'servings': 1,
        'servings_text': '',
        'working_time': 0,
        'waiting_time': 0,
        'image_url': 'https://example.com/image.jpg',
        'keywords': [],
        'properties': [],
    }
    ai_response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"name": "Mock Recipe"}'))])

    with patch('cookbook.views.api.build_ai_request', return_value={}), \
            patch('cookbook.views.api.completion') as completion, \
            patch('cookbook.views.api.scrape_html', return_value=object()), \
            patch('cookbook.views.api.helper.get_from_scraper', return_value=recipe):
        completion.return_value = ai_response
        yield SimpleNamespace(completion=completion)


def create_test_image():
    img = Image.new('RGB', (1, 1), color='red')
    buf = BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)
    return SimpleUploadedFile('test.png', buf.read(), content_type='image/png')


@pytest.mark.django_db
class TestAiImportMissingFields:

    def test_missing_recipe_id(self, ai_import_mocks, ai_space, a1_s1):
        response = a1_s1.post(
            reverse('api_ai_import'),
            {
                'ai_provider_id': ai_space.ai_provider.pk,
                'file': create_test_image(),
            },
        )

        assert response.status_code == 200
        assert ai_import_mocks.completion.called

    def test_missing_file(self, ai_import_mocks, ai_space, a1_s1):
        response = a1_s1.post(
            reverse('api_ai_import'),
            {
                'ai_provider_id': ai_space.ai_provider.pk,
                'text': '1 cup flour\nMix ingredients',
            },
        )

        assert response.status_code == 200
        assert ai_import_mocks.completion.called

    def test_missing_file_and_text_returns_400_json(self, ai_import_mocks, ai_space, a1_s1):
        response = a1_s1.post(
            reverse('api_ai_import'),
            {'ai_provider_id': ai_space.ai_provider.pk},
        )

        assert response.status_code == 400
        assert response['Content-Type'].startswith('application/json')
        data = json.loads(response.content)
        assert data['error'] is True
        assert data['msg'] == 'You must provide either a file or text for the AI to import'
        assert not ai_import_mocks.completion.called
