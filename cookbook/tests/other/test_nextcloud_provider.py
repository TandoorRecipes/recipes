from types import SimpleNamespace
from unittest.mock import Mock, patch

from cookbook.provider.nextcloud import Nextcloud


def test_get_client_preserves_storage_url():
    storage = SimpleNamespace(
        url='https://cloud.example.com',
        username='user',
        password='password',
        path='',
    )
    client = Mock()

    with patch('cookbook.provider.nextcloud.safe_request') as safe_request, \
            patch('cookbook.provider.nextcloud.wc.Client', return_value=client) as client_class, \
            patch('socket.gethostbyname', side_effect=AssertionError('get_client must not resolve the storage URL')):
        assert Nextcloud.get_client(storage) is client

    safe_request.assert_called_once_with('GET', 'https://cloud.example.com')
    client_class.assert_called_once_with({
        'webdav_hostname': 'https://cloud.example.com',
        'webdav_login': 'user',
        'webdav_password': 'password',
        'webdav_root': '/remote.php/dav/files/user',
    })
