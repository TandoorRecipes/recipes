import socket
import requests
import struct
from ipaddress import ip_address
from urllib.parse import urlparse, quote, urlunparse

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db.models import Func
from thefuzz import fuzz
from thefuzz import process as fuzz_process
from requests.adapters import HTTPAdapter
from requests_hardened import Config, HTTPSession
from requests_hardened.ip_filter_adapter import IPFilterAdapter


class Round(Func):
    function = 'ROUND'
    template = '%(function)s(%(expressions)s, 0)'


def str2bool(v):
    if isinstance(v, bool) or v is None:
        return v
    else:
        return v.lower() in ("yes", "true", "1")


def is_safe_url(url):
    """
    check if a given url is an absolute http(s) url (e.g. to prevent javascript: links being rendered as href)
    """
    if not url or not isinstance(url, str):
        return False
    try:
        URLValidator(schemes=['http', 'https'])(url.strip())
        return True
    except ValidationError:
        return False


DEFAULT_PORTS = {'http': 80, 'https': 443}


def is_allowed_local_network_host(scheme, hostname, port):
    """
    check if a host (and port, if one is configured) is listed in DANGEROUS_ALLOWED_LOCAL_NETWORK_HOSTS
    expects scheme, hostname and port as requests parses them for the connection, see AllowListIPFilterAdapter
    """
    allowed_hosts = settings.DANGEROUS_ALLOWED_LOCAL_NETWORK_HOSTS
    return (hostname, None) in allowed_hosts or (hostname, port or DEFAULT_PORTS.get(scheme)) in allowed_hosts


class AllowListIPFilterAdapter(IPFilterAdapter):
    """
    requests-hardened IP filter that is skipped for hosts listed in DANGEROUS_ALLOWED_LOCAL_NETWORK_HOSTS
    the allow list is checked against the host and port requests is about to connect to (the same values the IP filter
    checks), so it cannot disagree with how requests parses the url, and it is checked again on every redirect
    """

    def build_connection_pool_key_attributes(self, request, verify, cert=None):
        host_params, pool_kwargs = HTTPAdapter.build_connection_pool_key_attributes(self, request, verify, cert)
        if is_allowed_local_network_host(host_params['scheme'], host_params['host'], host_params['port']):
            return host_params, pool_kwargs
        return super().build_connection_pool_key_attributes(request, verify, cert)


def safe_request(method, url, **kwargs):
    """
    use requests-hardened to make external requests SSRF safe
    hosts listed in DANGEROUS_ALLOWED_LOCAL_NETWORK_HOSTS bypass the IP filter
    """
    config = Config(
        default_timeout=(2, 10),
        never_redirect=False,
        ip_filter_enable=True,
        ip_filter_allow_loopback_ips=False,
    )
    with HTTPSession(config) as session:
        session.mount('http://', AllowListIPFilterAdapter(is_https_proto=False))
        session.mount('https://', AllowListIPFilterAdapter(is_https_proto=True))
        return session.request(method, url, **kwargs)


def match_or_fuzzymatch(check_string: str, key_dict: dict) -> tuple[str, int]:
    """
    takes a string and sees if it matches exactly any of the Dictionary keys
    or any of the alternative strings listed in the value of each key.
    If there are no matches return the key of the string that returns the best fuzzy match against your check_string.

    :param check_string: A string that you want to attempt to match
    :param key_dict: key: exact terms you are searching for, value:a list of strings that are alternative terms to check.
    :return:
    """
    score = (None, 0)
    for key in key_dict:
        key_dict[key].append(key)
        if check_string.lower() in [match.lower() for match in key_dict[key]]:
            return (key, 100)
    for key in key_dict:
        key_score = fuzz_process.extract(check_string, key_dict[key], limit=1, scorer=fuzz.partial_token_sort_ratio)[0]
        if key_score[1] > score[1]:
            score = (key, key_score[1])
    return score
