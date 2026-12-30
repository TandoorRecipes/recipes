import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from requests_hardened.ip_filter import InvalidIPAddress

from cookbook.helper.HelperFunctions import safe_request
from recipes.settings import parse_host_port_list


class LocalServerHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'local')

    def log_message(self, *args):
        pass


@pytest.fixture
def local_server_port():
    server = HTTPServer(('127.0.0.1', 0), LocalServerHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize('allowed_host', ['127.0.0.1', '127.0.0.1:{port}'])
def test_safe_request_allows_listed_local_hosts(settings, local_server_port, allowed_host):
    settings.DANGEROUS_ALLOWED_LOCAL_NETWORK_HOSTS = parse_host_port_list([allowed_host.format(port=local_server_port)])

    assert safe_request('GET', f'http://127.0.0.1:{local_server_port}/').text == 'local'


@pytest.mark.parametrize('allowed_hosts', [[], ['127.0.0.1:{other_port}']])
def test_safe_request_blocks_unlisted_local_hosts(settings, local_server_port, allowed_hosts):
    settings.DANGEROUS_ALLOWED_LOCAL_NETWORK_HOSTS = parse_host_port_list([host.format(other_port=local_server_port + 1) for host in allowed_hosts])

    with pytest.raises(InvalidIPAddress):
        safe_request('GET', f'http://127.0.0.1:{local_server_port}/')
