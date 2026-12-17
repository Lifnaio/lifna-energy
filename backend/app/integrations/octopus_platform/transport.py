"""No secrets or provider error bodies escape this transport. No redirects."""
import base64
import json
import threading
import time
from decimal import Decimal
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
from .queries import TOKEN

BASE = 'https://api.octopus.energy/v1/'

class ProviderError(Exception):
    def __init__(self, code='unavailable', retry_after=60):
        self.code, self.retry_after = code, retry_after
        super().__init__(code)

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ProviderError('unsafe_redirect')

# Octopus product metadata now advertises tariff links on its Kraken host. The
# same /v1/ paths are served by api.octopus.energy, so canonicalise rather than
# widen where requests (and the API key) can go.
ALIASES = {'api.octopus.energy', 'api.oegb-kraken.energy'}

def trusted_url(url):
    parts = urlsplit(url)
    if parts.scheme != 'https' or parts.netloc not in ALIASES or not parts.path.startswith('/v1/') or parts.fragment or parts.username or parts.password or parts.port:
        raise ProviderError('unsafe_url')
    return urlunsplit(('https', 'api.octopus.energy', parts.path, parts.query, ''))

class Transport:
    def __init__(self, key):
        self.key = key
        self.opener = build_opener(NoRedirect())

    def request(self, url, headers=None, body=None):
        request = Request(trusted_url(url), data=json.dumps(body).encode() if body else None,
                          headers={'Accept': 'application/json', 'Content-Type': 'application/json', **(headers or {})})
        try:
            with self.opener.open(request, timeout=15) as response:
                return json.loads(response.read(), parse_float=Decimal)
        except HTTPError as error:
            delay = error.headers.get('Retry-After', '60')
            raise ProviderError('credentials_rejected' if error.code in (401,403) else 'rate_limited' if error.code == 429 else 'unavailable', min(86400, int(delay)) if delay.isdigit() else 60) from None
        except (URLError, OSError, ValueError):
            raise ProviderError() from None

    def get(self, path, query=None, private=True):
        url = path if path.startswith('https://') else BASE + path.lstrip('/')
        if query:
            url += '?' + urlencode(query)
        auth = base64.b64encode((self.key + ':').encode()).decode()
        return self.request(url, {'Authorization': 'Basic '+auth} if private else {})

    def pages(self, path, query=None, private=True):
        seen = set()
        for _ in range(300):
            if path in seen:
                raise ProviderError('pagination_loop')
            seen.add(path)
            page = self.get(path, query, private)
            yield page.get('results') or []
            path, query = page.get('next'), None
            if not path:
                return
            path = trusted_url(path)
        raise ProviderError('pagination_limit')

class GraphQL:
    """One instance per household/credential generation; serialised token renewal."""
    def __init__(self, transport):
        self.transport = transport
        self.lock = threading.Lock()
        self.token = self.refresh = None
        self.expires = self.refresh_expires = self.retry_at = 0

    def _token(self):
        with self.lock:
            now = time.time()
            if self.token and now < self.expires - 60:
                return self.token
            if now < self.retry_at:
                raise ProviderError('authentication_backoff')
            try:
                value = {'refreshToken': self.refresh} if self.refresh and now < self.refresh_expires else {'APIKey': self.transport.key}
                response = self.transport.request(BASE+'graphql/', body={'query':TOKEN,'variables':{'input':value}})
                data = (response.get('data') or {}).get('obtainKrakenToken') or {}
                if not data.get('token'):
                    # A rejected refresh is replaced by API-key authentication once.
                    if 'refreshToken' in value:
                        self.refresh = None
                        response = self.transport.request(BASE+'graphql/', body={'query':TOKEN,'variables':{'input':{'APIKey':self.transport.key}}})
                        data = (response.get('data') or {}).get('obtainKrakenToken') or {}
                    if not data.get('token'):
                        raise ProviderError('graphql_authentication')
                self.token = data['token']
                payload = json.loads(base64.urlsafe_b64decode(self.token.split('.')[1]+'==='))
                self.expires = float(payload['exp'])
                self.refresh = data.get('refreshToken')
                self.refresh_expires = float(data.get('refreshExpiresIn') or 0)
                return self.token
            except (ProviderError, ValueError, KeyError, IndexError):
                self.retry_at = now + 120
                raise ProviderError('graphql_authentication') from None

    def query(self, document, variables):
        token = self._token()
        result = self.transport.request(BASE+'graphql/', {'Authorization':token}, {'query':document,'variables':variables})
        errors = result.get('errors') or []
        codes = [str((error.get('extensions') or {}).get('errorCode','unknown')) for error in errors]
        # Do not blindly retry optional-field/auth errors. Next scheduled run renews.
        if any((error.get('extensions') or {}).get('errorType') == 'AUTHORIZATION' for error in errors):
            with self.lock:
                if self.token == token:
                    self.expires = 0
                    self.retry_at = time.time()+120
        return result.get('data') or {}, codes
