import os
import subprocess
import sys

from django.conf import settings


def test_litellm_is_not_imported_at_startup():
    """
    litellm alone needs well over 100 MB of memory per worker process, so it must only be loaded once an AI feature is used.
    A fresh interpreter is required because other tests import litellm into this process.
    """
    code = (
        'import sys, django\n'
        'django.setup()\n'
        'from django.urls import get_resolver\n'
        'get_resolver().url_patterns\n'
        'print("litellm loaded:", "litellm" in sys.modules)\n'
    )
    env = {**os.environ, 'LITELLM_LOCAL_MODEL_COST_MAP': 'True'}

    result = subprocess.run([sys.executable, '-c', code], cwd=settings.BASE_DIR, env=env, capture_output=True, text=True, timeout=120)

    assert result.returncode == 0, result.stderr
    assert 'litellm loaded: False' in result.stdout
