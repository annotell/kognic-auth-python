"""Base API client V2 using requests/OAuth2 session."""

from __future__ import annotations

import logging
import os
import threading
import time
from threading import Lock
from typing import TYPE_CHECKING, Any, Callable, List, Optional, Union
from weakref import WeakValueDictionary

if TYPE_CHECKING:
    from typing import Self

import requests
from requests import Session
from requests.adapters import HTTPAdapter, Retry
from requests.exceptions import UnrewindableBodyError
from requests.utils import rewind_body

from kognic.auth import (
    DEFAULT_HOST,
    DEFAULT_TOKEN_ENDPOINT_RELPATH,
    MAX_RETRIES,
    RETRY_BACKOFF_FACTOR,
    RETRY_STATUS_CODES,
    RETRYABLE_METHODS,
)
from kognic.auth._sunset import SunsetHandler, default_sunset_handler, handle_sunset
from kognic.auth._user_agent import get_user_agent
from kognic.auth.credentials_parser import ANY_AUTH_TYPE, _resolve_credentials
from kognic.auth.env_config import DEFAULT_ENV_CONFIG_FILE_PATH, load_kognic_env_config
from kognic.auth.internal.token_cache import TokenCache
from kognic.auth.requests.auth_session import RequestsAuthSession
from kognic.auth.requests.bearer_auth import KognicBearerAuth
from kognic.auth.serde import serialize_body

logger = logging.getLogger(__name__)


DEFAULT_RETRY = Retry(
    total=MAX_RETRIES,
    connect=MAX_RETRIES,
    read=MAX_RETRIES,
    backoff_factor=RETRY_BACKOFF_FACTOR,
    status_forcelist=RETRY_STATUS_CODES,
    allowed_methods=RETRYABLE_METHODS,
)

_DEFAULT_SUNSET_HANDLER: SunsetHandler = default_sunset_handler()

# Set on a cut-off error that a patched send already retried or chose not to retry.
_CUT_OFF_HANDLED = "_kognic_cut_off_handled"


def _check_response(resp: requests.Response, sunset_handler: Optional[SunsetHandler] = _DEFAULT_SUNSET_HANDLER):
    """Handle sunset headers and raise for status with enhanced error messages.

    The sunset handler sees every redirect response that led to ``resp``, then ``resp`` itself.
    Only ``resp`` is raised for, since a redirect response is not an error.
    """
    for redirect in resp.history:
        if redirect.is_redirect:
            handle_sunset(redirect, sunset_handler)
    handle_sunset(resp, sunset_handler)
    try:
        resp.raise_for_status()
    except requests.HTTPError as e:
        try:
            js = resp.json()
            err_message = js.get("message", js)
        except ValueError:
            err_message = resp.text
        raise requests.HTTPError(
            f"Got HttpError with status={resp.status_code} in call to {resp.url}.\n"
            f"Got error in response: '{err_message}'",
            response=resp,
            request=resp.request,
        ) from e


def _set_session_user_agent(session: Session, client_name: Optional[str] = None):
    """Set the User-Agent header for the session, including the client name if provided."""
    session.headers["User-Agent"] = get_user_agent(f"requests/{requests.__version__}", client_name)


def _rewind_for_retry(req: requests.PreparedRequest) -> bool:
    """Make the body of a sent request ready to be sent again, and report whether that worked.

    A stream body is rewound to where requests recorded it started. A body that cannot be
    sent again in full, such as a generator, is never retried.
    """
    if req.body is None or isinstance(req.body, (bytes, str)):
        return True
    try:
        rewind_body(req)
    except (UnrewindableBodyError, ValueError):
        return False
    return True


def _monkey_patch_send(
    session: Session,
    json_serializer: Callable[[Any], Any],
    sunset_handler: Optional[SunsetHandler] = _DEFAULT_SUNSET_HANDLER,
):
    """
    Monkey patch to serialize JSON and validate paths
    :param session:
    :param json_serializer:
    :return:
    """
    vanilla_prep = session.prepare_request

    def prepare_request(req, *args, **kwargs):
        if req.url.startswith("/"):
            raise ValueError(f"Path must not start with /, got {req.url}")

        # Accept anything jsonable as json, serialize it
        if req.json is not None:
            req.json = json_serializer(req.json)

        return vanilla_prep(req, *args, **kwargs)

    session.prepare_request = prepare_request

    # Monkey patch to always raise for status and handle errors
    vanilla_send = session.send
    vanilla_resolve_redirects = session.resolve_redirects
    # requests follows a redirect by calling session.send again from resolve_redirects. That redirect
    # hop passes straight through, since the caller's send retries and checks the whole chain. Every
    # other send, including one a response hook makes on this session, retries and checks its own
    # responses. A per-thread token, set just before each hop and taken by the next send that does not
    # follow redirects, as the hop never does, marks it.
    in_call = threading.local()

    def resolve_redirects(*args, **kwargs):
        redirects = vanilla_resolve_redirects(*args, **kwargs)
        while True:
            in_call.redirect_hop = True
            try:
                item = next(redirects)
            except StopIteration:
                return
            finally:
                in_call.redirect_hop = False
            yield item

    def send_with_cut_off_retry(req, *args, **kwargs):
        retries = MAX_RETRIES if req.method.upper() in RETRYABLE_METHODS else 0
        for attempt in range(retries):
            try:
                return vanilla_send(req, *args, **kwargs)
            except requests.exceptions.ChunkedEncodingError as e:
                if getattr(e, _CUT_OFF_HANDLED, False) or not _rewind_for_retry(req):
                    raise
                logger.warning("Cut-off response in call to %s %s, retrying: %s", req.method, req.url, e)
                time.sleep(RETRY_BACKOFF_FACTOR * 2**attempt)
        return vanilla_send(req, *args, **kwargs)

    def send_request(req, *args, **kwargs):
        if getattr(in_call, "redirect_hop", False) and kwargs.get("allow_redirects") is False:
            in_call.redirect_hop = False
            return vanilla_send(req, *args, **kwargs)
        try:
            resp = send_with_cut_off_retry(req, *args, **kwargs)
        except requests.exceptions.ChunkedEncodingError as e:
            # A response hook can make this call inside another one. Mark the error so the enclosing
            # call raises it instead of replaying its own request for a cut-off that is not its own.
            setattr(e, _CUT_OFF_HANDLED, True)
            raise
        _check_response(resp, sunset_handler)
        return resp

    session.send = send_request
    session.resolve_redirects = resolve_redirects


def create_session(
    *,
    auth: ANY_AUTH_TYPE = None,
    auth_host: str = DEFAULT_HOST,
    auth_token_endpoint: str = DEFAULT_TOKEN_ENDPOINT_RELPATH,
    client_name: Optional[str] = None,
    json_serializer: Callable[[Any], Any] = serialize_body,
    initial_token: Optional[dict] = None,
    on_token_updated: Optional[Callable[[dict], None]] = None,
    token_provider: Optional[RequestsAuthSession] = None,
    sunset_handler: Optional[SunsetHandler] = _DEFAULT_SUNSET_HANDLER,
    scopes: Optional[List[str]] = None,
) -> Session:
    """Create a requests session with enhancements.

    - OAuth2 authentication with automatic token refresh
    - Automatic JSON serialization for jsonable objects
    - Default retry logic for transient errors, on idempotent methods only
    - Cut-off retry: a cut-off response to an idempotent method is retried. See BaseApiClient.
    - Sunset header handling, for every response of a call including redirects
    - Always call raise_for_status with enhanced error messages

    Args:
        auth: Authentication credentials - path to credentials file or (client_id, client_secret) tuple
        auth_host: Authentication server base URL
        auth_token_endpoint: Relative path to token endpoint
        client_name: Name added to User-Agent header
        json_serializer: Callable to serialize request bodies. Defaults to serialize_body.
        initial_token: Pre-fetched token dict to inject, skipping the initial network fetch if valid.
        on_token_updated: Callback invoked with the new token dict whenever a fresh token is fetched.
        token_provider: Explicit token provider to use. When given, auth/initial_token/on_token_updated
            are ignored. Multiple sessions sharing one provider share the same token lifecycle.
        sunset_handler: Callable invoked with ``(sunset_date, method, url)`` when a sunset header is
            detected. Defaults to logging a warning or error. Pass ``None`` to disable.
        scopes: OAuth2 scopes to request, e.g. ["api:read", "api:write"].

    Returns:
        Configured requests Session
    """
    if token_provider is None:
        token_provider = RequestsAuthSession(
            auth=auth,
            host=auth_host,
            token_endpoint=auth_token_endpoint,
            initial_token=initial_token,
            on_token_updated=on_token_updated,
            scopes=scopes,
        )

    session = requests.Session()
    session.auth = KognicBearerAuth(token_provider)
    _set_session_user_agent(session, client_name)
    _monkey_patch_send(session, json_serializer, sunset_handler)
    session.mount("http://", HTTPAdapter(max_retries=DEFAULT_RETRY))
    session.mount("https://", HTTPAdapter(max_retries=DEFAULT_RETRY))
    return session


def make_token_provider(
    *,
    auth: ANY_AUTH_TYPE = None,
    auth_host: str = DEFAULT_HOST,
    auth_token_endpoint: str = DEFAULT_TOKEN_ENDPOINT_RELPATH,
    token_cache: Optional[TokenCache] = None,
    scopes: Optional[List[str]] = None,
) -> RequestsAuthSession:
    """Create a RequestsAuthSession wired to an optional token cache.

    Args:
        auth: Authentication credentials - path to credentials file or (client_id, client_secret) tuple
        auth_host: Authentication server base URL
        auth_token_endpoint: Relative path to token endpoint
        token_cache: Token cache for cross-process persistence. When given, a valid cached token is
            injected on startup and new tokens are saved automatically.
        scopes: OAuth2 scopes to request, e.g. ["api:read", "api:write"].

    Returns:
        Configured RequestsAuthSession
    """
    credentials = _resolve_credentials(auth)
    client_id = credentials.client_id if credentials else None
    scope_str = " ".join(scopes) if scopes else None
    return RequestsAuthSession(
        auth=credentials,
        host=auth_host,
        token_endpoint=auth_token_endpoint,
        initial_token=(token_cache.load(auth_host, client_id, scope_str) if (token_cache and client_id) else None),
        on_token_updated=(
            (lambda t: token_cache.save(auth_host, client_id, t, scope_str)) if (token_cache and client_id) else None
        ),
        scopes=scopes,
    )


_provider_pool: WeakValueDictionary[tuple, RequestsAuthSession] = WeakValueDictionary()
_provider_pool_lock = threading.Lock()


def _get_shared_provider(
    auth: ANY_AUTH_TYPE,
    auth_host: str,
    auth_token_endpoint: str,
    token_cache: Optional[TokenCache] = None,
    scopes: Optional[List[str]] = None,
) -> RequestsAuthSession:
    """Return a shared RequestsAuthSession for the given credentials, creating one if needed.

    Providers are keyed by (client_id, auth_host, auth_token_endpoint, cache_type, scopes) and held
    weakly, so they are GC'd once no BaseApiClient instances reference them.
    """
    credentials = _resolve_credentials(auth)
    client_id = credentials.client_id if credentials else None
    client_secret = credentials.client_secret if credentials else None

    if not client_id or not client_secret:
        return RequestsAuthSession(auth=auth, host=auth_host, token_endpoint=auth_token_endpoint, scopes=scopes)

    key = (client_id, auth_host, auth_token_endpoint, type(token_cache), tuple(scopes) if scopes else None)
    with _provider_pool_lock:
        provider = _provider_pool.get(key)
        if provider is None:
            scope_str = " ".join(scopes) if scopes else None
            provider = RequestsAuthSession(
                auth=(client_id, client_secret),
                host=auth_host,
                token_endpoint=auth_token_endpoint,
                initial_token=token_cache.load(auth_host, client_id, scope_str) if token_cache else None,
                on_token_updated=(
                    (lambda t: token_cache.save(auth_host, client_id, t, scope_str)) if token_cache else None
                ),
                scopes=scopes,
            )
            _provider_pool[key] = provider
    return provider


class BaseApiClient:
    """Base API client with OAuth2 authentication using requests.

    Provides a requests Session with:
    - OAuth2 authentication with automatic token refresh
    - Automatic JSON serialization
    - Retry logic for transient errors (502, 503, 504) on idempotent methods only; POST and
      PATCH surface the first failure so the caller decides whether repeating is safe
    - Cut-off retry: a response whose connection closes before the body is complete
      (``ChunkedEncodingError``) is retried for idempotent methods, for up to 4 attempts.
      The whole request is replayed from the original URL, following any redirect again.
      Only a replayable body is sent again: none, bytes, str, or a stream that can be rewound.
      Otherwise the original error is raised. ``stream=True`` responses are not covered, since
      their body is read after the call returns.
    - Sunset header handling, for every response of a call including redirects
    - Enhanced error messages

    Clients with the same credentials and auth host automatically share a token provider,
    so only one token fetch occurs across all instances with those credentials.

    The interface is consistent with requests - use session.get(), session.post(), etc.
    Calls return the response object. Use response.json() to get the data.

    Example:
        client = BaseApiClient()
        response = client.session.get("https://api.app.kognic.com/v1/resources")
        data = response.json()
    """

    def __init__(
        self,
        *,
        auth: ANY_AUTH_TYPE = None,
        auth_host: str = DEFAULT_HOST,
        auth_token_endpoint: str = DEFAULT_TOKEN_ENDPOINT_RELPATH,
        client_name: Optional[str] = "auto",
        json_serializer: Callable[[Any], Any] = serialize_body,
        token_provider: Optional[RequestsAuthSession] = None,
        token_cache: Optional[TokenCache] = None,
        sunset_handler: Optional[SunsetHandler] = _DEFAULT_SUNSET_HANDLER,
        scopes: Optional[List[str]] = None,
    ):
        """Initialize the API client.

        Args:
            auth: Authentication credentials - path to credentials file or (client_id, client_secret) tuple
            auth_host: Authentication server base URL
            auth_token_endpoint: Relative path to token endpoint
            client_name: Name added to User-Agent. Use "auto" for class name, None for no name.
            json_serializer: Callable to serialize request bodies. Defaults to serialize_body.
            token_provider: Explicit token provider to share across clients. When omitted, a shared
                provider is looked up (or created) by credentials + auth_host.
            token_cache: Token cache for cross-process token persistence. When given, a valid cached
                token is injected on startup and new tokens are saved automatically.
            sunset_handler: Callable invoked with ``(sunset_date, method, url)`` when a sunset header
                is detected. Defaults to logging a warning or error. Pass ``None`` to disable.
            scopes: OAuth2 scopes to request, e.g. ["api:read", "api:write"].
        """
        self._session: Optional[Session] = None
        self._auth = auth
        self._auth_host = auth_host
        self._auth_token_endpoint = auth_token_endpoint
        self._json_serializer = json_serializer
        self._token_provider = token_provider
        self._token_cache = token_cache
        self._sunset_handler = sunset_handler
        self._scopes = scopes
        self._lock = Lock()

        if client_name == "auto":
            client_name = self.__class__.__name__
        self._client_name = client_name

    @property
    def session(self) -> Session:
        """Get the authenticated requests Session.

        Session is lazily initialized on first access.
        """
        if self._session is None:
            with self._lock:
                if self._session is None:
                    provider = self._token_provider or _get_shared_provider(
                        self._auth, self._auth_host, self._auth_token_endpoint, self._token_cache, self._scopes
                    )
                    self._session = create_session(
                        token_provider=provider,
                        client_name=self._client_name,
                        json_serializer=self._json_serializer,
                        sunset_handler=self._sunset_handler,
                    )
        return self._session

    @classmethod
    def from_env(
        cls,
        env: str,
        *,
        env_config_path: Union[str, os.PathLike] = "",
        **kwargs,
    ) -> Self:
        """Create a client from a named environment in the config file.

        Args:
            env: Environment name to look up in the config file.
            env_config_path: Path to config file. Defaults to ~/.config/kognic/environments.json.
            **kwargs: Additional arguments passed to the constructor (e.g. client_name, json_serializer).

        Returns:
            Configured BaseApiClient instance.
        """

        config_file_path = env_config_path or DEFAULT_ENV_CONFIG_FILE_PATH
        cfg = load_kognic_env_config(config_file_path)
        if env not in cfg.environments:
            raise ValueError(f"Unknown environment: {env} not found in config at {config_file_path}")
        resolved = cfg.environments[env]
        kwargs.setdefault("auth", resolved.credentials)
        kwargs["auth_host"] = resolved.auth_server
        if resolved.scopes and "scopes" not in kwargs:
            kwargs["scopes"] = resolved.scopes
        return cls(**kwargs)
