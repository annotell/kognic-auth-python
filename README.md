# Kognic Authentication

Python 3 library providing foundations for Kognic Authentication
on top of the `requests` or `httpx` libraries.

Install with `pip install kognic-auth[requests]` or `pip install kognic-auth[httpx]`

Builds on the standard OAuth 2.0 Client Credentials flow. There are a few ways to provide auth credentials to our api
 clients. Kognic Python clients such as in `kognic-io` accept an `auth` parameter that
  can be set explicitly or you can omit it and use environment variables.

There are a few ways to set your credentials in `auth`.
1. Set the environment variable `KOGNIC_CREDENTIALS` to point to your Api Credentials file.
The credentials will contain the Client Id and Client Secret.
2. Set to the credentials file path like `auth="~/.config/kognic/credentials.json"`
3. Set environment variables `KOGNIC_CLIENT_ID` and `KOGNIC_CLIENT_SECRET`
4. Set to credentials tuple `auth=(client_id, client_secret)`
5. Store credentials in the system keyring (see [Storing credentials in the keyring](#storing-credentials-in-the-keyring))

OAuth2 scopes can be configured to restrict the permissions of tokens. Scopes are resolved
in this order (first match wins):
1. Explicit `scopes` parameter passed to client constructors or `--scopes` on the CLI
2. `scopes` field in the environment configuration (`environments.json`)
3. `scopes` field in the credentials file

The credentials file supports an optional `scopes` field — an array of OAuth2 scopes
to request when fetching tokens:

```json
{
  "clientId": "...",
  "clientSecret": "...",
  "email": "...",
  "userId": 123,
  "issuer": "...",
  "scopes": ["api:read", "api:write"]
}
```

API clients such as the `InputApiClient` accept this `auth` parameter.

Under the hood, they commonly use the AuthSession class which is implements a `requests` session with automatic token
 refresh. An `httpx` implementation is also available.
```python
from kognic.auth.requests.auth_session import RequestsAuthSession

sess = RequestsAuthSession()

# make call to some Kognic service with your token. Use default requests
sess.get("https://api.app.kognic.com")
```

## Runtime requirements: post-quantum TLS

Kognic API endpoints support the hybrid post-quantum key exchange `X25519MLKEM768`, which protects recorded traffic
against later decryption by a quantum computer. `kognic-auth` does not configure TLS itself: a connection uses the
hybrid key exchange when the Python interpreter links OpenSSL 3.5 or later. Older interpreters fall back to classical
`X25519` and keep working without that protection.

Post-quantum by default:

- Python from python.org installers 3.13.16, 3.14.6, 3.15.0 or later
- Homebrew `python@3.x`
- Debian 13 (trixie) and Ubuntu 26.04 system Python
- Official `python` Docker images on the default (trixie), `-slim` and `-alpine` tags

Classical only:

- Official `python` Docker images on `-bookworm` and `-slim-bookworm` tags
- Debian 12 (bookworm), Ubuntu 24.04 and 22.04 system Python
- macOS system Python (`/usr/bin/python3`)
- Connections through a TLS-inspecting proxy, which terminates TLS with its own stack

Check the interpreter that runs your integration. `kex=X25519MLKEM768` means the connection is post-quantum;
`kex=X25519` means it is not.

```bash
python -c "import ssl,urllib.request as u; print(ssl.OPENSSL_VERSION); print([l for l in u.urlopen('https://api.app.kognic.com/cdn-cgi/trace').read().decode().splitlines() if l.startswith('kex=')][0])"
```

## CLI (Experimental)

The package provides a command-line interface for generating access tokens and making authenticated API calls.
This is great for LLM use cases, the `kog get` is a lightweight curl, that hides any complexity of authentication and context management,
so you can just focus on the API call you want to make. This also avoids tokens being leaked to the shell history,
as you can use named environments and config files to manage your credentials.

The interface is currently marked experimental, and breaking changes may be made without a major version bump. Feedback is welcome to help stabilize the design.

### Configuration file

The CLI can be configured with a JSON file at `~/.config/kognic/environments.json`. This lets you define named environments, each with its own host, auth server, and credentials.

```json
{
  "default_environment": "production",
  "environments": {
    "production": {
      "host": "app.kognic.com",
      "auth_server": "https://auth.app.kognic.com",
      "credentials": "~/.config/kognic/credentials-prod.json"
    },
    "example": {
      "host": "example.kognic.com",
      "auth_server": "https://auth.example.kognic.com",
      "credentials": "~/.config/kognic/credentials-example.json",
      "scopes": ["api:read", "api:write"]
    }
  }
}
```

Each environment has the following fields:
- `host` - The API hostname, used by `kog` to automatically match an environment based on the request URL.
- `auth_server` - The OAuth server URL used to fetch tokens.
- `scopes` *(optional)* - OAuth2 scopes to request when fetching tokens. Overrides scopes from the credentials file.
- `credentials` *(optional)* - Where to load credentials from. Three formats are supported:
  - A file path: `"~/.config/kognic/credentials-prod.json"` (tilde `~` is expanded)
  - A keyring reference: `"keyring://production"` (loads from the system keyring under the named profile)
  - Omit entirely: credentials are read from environment variables or the keyring `default` profile

`default_environment` specifies which environment to use as a fallback when no `--env` flag is given and no URL match is found.

### kognic-auth get-access-token

Generate an access token for Kognic API authentication.

```bash
kognic-auth get-access-token [--server SERVER] [--credentials FILE] [--env NAME] [--env-config-file-path FILE] [--scopes SCOPE ...]
```

**Options:**
- `--server` - Authentication server URL (default: `https://auth.app.kognic.com`)
- `--credentials` - Path to JSON credentials file. If not provided, credentials are read from environment variables.
- `--env` - Use a named environment from the config file.
- `--env-config-file-path` - Environment config file path (default: `~/.config/kognic/environments.json`)
- `--scopes` - OAuth2 scopes to request (e.g. `--scopes api:read api:write`). Overrides scopes from environment config and credentials file.

When `--env` is provided, the auth server and credentials are resolved from the config file. Explicit `--server` or `--credentials` flags override the environment values.

**Examples:**
```bash
# Using environment variables (KOGNIC_CREDENTIALS or KOGNIC_CLIENT_ID/KOGNIC_CLIENT_SECRET)
kognic-auth get-access-token

# Using a credentials file
kognic-auth get-access-token --credentials ~/.config/kognic/credentials.json

# Using a named environment
kognic-auth get-access-token --env example

# Using an environment but overriding the server
kognic-auth get-access-token --env example --server https://custom.server

# Request specific scopes
kognic-auth get-access-token --scopes api:read api:write
```

### kognic-auth credentials

Manage credentials stored in the system keyring (macOS Keychain, GNOME Keyring, Windows Credential Manager, etc.).
This is the recommended way to store credentials on a developer machine — more secure than a credentials file and no environment variables in shell profiles.
Credentials files downloaded from the Kognic Platform UI can be put into the keyring.

```bash
kognic-auth credentials put FILE [--env ENV]
kognic-auth credentials get [--env ENV]
kognic-auth credentials delete [--env ENV]
```

**`put`** — reads a Kognic credentials JSON file and stores it in the system keyring.

- `FILE` - Path to a Kognic credentials JSON file (the same format accepted by `--credentials`)
- `--env` - Profile name to store under (default: `default`). Use the environment name from `environments.json` to link the credentials to that environment.

**`get`** — prints credentials stored in the keyring as JSON.

- `--env` - Profile name to read (default: `default`).

**`delete`** — removes credentials from the keyring for the given profile.

**Single-environment setup** — store once, works everywhere:
```bash
kognic-auth credentials put ~/Downloads/credentials.json
# All CLI commands and the SDK will now find credentials automatically
```

**Multi-environment setup** — store per-environment credentials and reference them in `environments.json` using `keyring://` URIs:
```bash
kognic-auth credentials put ~/Downloads/prod-creds.json --env production
kognic-auth credentials put ~/Downloads/example-creds.json --env example
```

```json
{
  "default_environment": "production",
  "environments": {
    "production": {
      "host": "app.kognic.com",
      "auth_server": "https://auth.app.kognic.com",
      "credentials": "keyring://production"
    },
    "example": {
      "host": "example.kognic.com",
      "auth_server": "https://auth.example.kognic.com",
      "credentials": "keyring://example"
    }
  }
}
```

Now `kog get https://app.kognic.com/v1/projects` automatically picks up the `production` keyring credentials, and `kog get https://example.kognic.com/v1/projects` picks up `example`. The `keyring://` URI also works in the `auth` parameter of API clients:

```python
client = BaseApiClient(auth="keyring://production")
```

**Other examples:**
```bash
# Read stored credentials
kognic-auth credentials get
kognic-auth credentials get --env production

# Remove credentials
kognic-auth credentials delete --env example
```

**Credential resolution order** — when no explicit `auth` is provided, the SDK tries sources in this order:
1. `KOGNIC_CREDENTIALS` environment variable (path to credentials JSON file)
2. `KOGNIC_CLIENT_ID` + `KOGNIC_CLIENT_SECRET` environment variables
3. System keyring, `default` profile

### kog

Make an authenticated HTTP request to a Kognic API. Think of `kog` as a lightweight `curl` that automatically handles authentication and environment resolution.

```bash
kog <METHOD> URL [-d DATA] [-H HEADER] [--format FORMAT] [--env NAME] [--env-config-file-path FILE] [--scope SCOPE]
```

**Options:**
- `METHOD` - Method, get, post, put, delete, patch, etc
- `URL` - Full URL to call
- `-d`, `--data` - Request body (JSON string)
- `-H`, `--header` - Header in `Key: Value` format (repeatable)
- `--format` - Output format (default: `json`). See [Output formats](#output-formats) below.
- `--env` - Force a specific environment (skip URL-based matching)
- `--env-config-file-path` - Environment config file path (default: `~/.config/kognic/environments.json`)
- `--scope` - OAuth2 scope to request (repeatable, e.g. `--scope api:read --scope api:write`). See [Per-invocation scopes](#per-invocation-scopes) below.

When `--env` is not provided, the environment is automatically resolved by matching the request URL's hostname against the `host` field of each environment in the config file.

**Examples:**
```bash
# GET request (default method), environment auto-resolved from URL hostname
kog get https://app.kognic.com/v1/projects

# Explicit environment
kog get https://example.kognic.com/v1/projects --env example

# POST with JSON body
kog post https://app.kognic.com/v1/projects -d '{"name": "test"}'

# Custom headers
kog get https://app.kognic.com/v1/projects -H "Accept: application/json"
```

#### Per-invocation scopes

An environment can be locked down by configuring `scopes` (e.g. `["api:read"]`) in `environments.json`. For a one-off operation that needs more, pass `--scope` instead of widening the environment config. The flag replaces the environment's configured scopes entirely for that invocation: the token is requested with exactly the scopes given. Scope values are passed to the auth server without client-side validation. Tokens are cached per scope set, so an elevated token is never returned for a request with different scopes.

```bash
# One-off write from a read-locked environment
kog post --scope api:read --scope api:write "https://customer-import.app.kognic.com/v1/customer-imports/<uuid>/retrigger"
```

When running under Kognic's Claude Code tooling, minting a write-capable token is gated by a hook and requires an explicit per-call acknowledgment on the same command line:

```bash
KOG_SCOPE_ACK=1 kog post --scope api:read --scope api:write "https://customer-import.app.kognic.com/v1/customer-imports/<uuid>/retrigger"
```

`kog` itself does not read `KOG_SCOPE_ACK`; the gate is enforced by the tooling's hooks.

#### Output formats

The `--format` option controls how JSON responses are printed. For `jsonl`, `csv`, `tsv`, and `table`, the command automatically extracts the list from responses that are either a top-level JSON array or a JSON object with a single key holding an array (e.g. `{"data": [...]}`). If the response doesn't match this shape, it falls back to pretty-printed JSON.

| Format  | Description |
|---------|-------------|
| `json`  | Pretty-printed JSON (default) |
| `jsonl` | One JSON object per line ([JSON Lines](https://jsonlines.org/)) |
| `csv`   | Comma-separated values with a header row |
| `tsv`   | Tab-separated values with a header row |
| `table` | Markdown table with aligned columns |

Nested values (dicts and lists) are JSON-serialized in `csv`, `tsv`, and `table` output.

```bash
# One JSON object per line, useful for piping to jq or grep
kog get https://app.kognic.com/v1/projects --format=jsonl

# CSV output
kog get https://app.kognic.com/v1/projects --format=csv

# TSV output, easy to paste into spreadsheets
kog get https://app.kognic.com/v1/projects --format=tsv

# Markdown table
kog get https://app.kognic.com/v1/projects --format=table
```

**Exit codes:**
- `0` - Success (HTTP 2xx)
- `1` - Error (HTTP error, missing credentials, invalid input, etc.)

## Base API Clients

For building API clients that need authenticated HTTP requests, use the base clients.
These provide a `requests`/`httpx`-compatible interface with enhancements:

- OAuth2 authentication with automatic token refresh
- Automatic JSON serialization for jsonable objects
- Retry logic for transient errors (502, 503, 504) on idempotent methods only. `POST` and
  `PATCH` are never retried, since the request may have taken effect server-side even when
  the response never arrived — the caller decides whether repeating it is safe.
- Sunset header handling (logs warnings for deprecated endpoints)
- Enhanced error messages with response body details

### Retries

Both clients retry 502, 503 and 504 responses for `HEAD`, `GET`, `PUT`, `DELETE`, `OPTIONS`
and `TRACE`, for up to 4 attempts per call.

Both clients also have a **cut-off retry**. A cut-off response is one whose connection closes or
resets after the headers arrived and before the body was complete. For the same methods, each
client retries it for up to 4 attempts. Retries wait 0s, 1s and 2s before the second, third and
fourth attempt, except that the sync client waits as long as a `Retry-After` header on a 503
response asks.

A `PUT` or `DELETE` that is retried may already have taken effect. A retried `DELETE` that gets a
404 raises the 404; handle it if your first attempt may have deleted the resource.

In the **sync client** (`requests.exceptions.ChunkedEncodingError`):

- The whole request is replayed from the original URL, so a redirect is followed again and a
  signed URL is fetched fresh on each attempt. The method you called decides whether it is
  retried: a `POST` redirected to a `GET` is not.
- Only a replayable body is sent again: no body, `bytes`, `str`, or a file-like stream that can
  be rewound to where it started. With any other body, such as a generator, the original error
  is raised.
- With `stream=True` the body is read after the call returns, so a cut-off response is not
  retried. The error is raised when you read the body.
- A read timeout before the response headers arrive is retried by urllib3, with the 5xx retry, for
  up to 4 attempts. A slow call can take about 4 times its timeout, and a `PUT` that timed out is
  sent again. A read timeout while the body is read is not retried.
- **Worst case:** the cut-off retry and the 5xx retry count their attempts separately. When 5xx
  responses and cut-off responses alternate, one call to one URL can make up to 16 attempts, with
  about 15s of backoff (more if the server sends `Retry-After`) on top of each attempt's own
  timeout.

In the **async client** (`httpx.RemoteProtocolError` or `httpx.ReadError`):

- The cut-off retry and the 5xx retry share one count, so your request is attempted at most 4
  times per call. Once attempts run out, the last error is raised unchanged.
- Only a replayable body is sent again: `json`, `content` that is `bytes` or `str`, `data` that is
  a mapping, and no `files`. With any other body, such as an async generator, there is no retry
  of any kind: a cut-off response raises the original error and a 5xx response is raised after 1
  attempt.
- The token request is retried too, on a cut-off response or a 502, 503 or 504. When a token expires during a
  call that is retried, the token refresh shares that call's 4 attempts: your call is replayed
  whole, token refresh included. When your call is not retried (`POST`, `PATCH`, or a body that
  can't be replayed), the token request retries itself for up to 4 attempts, and your request is
  still sent once.
- Read timeouts are not retried.
- A server that closes the connection without answering is retried as well, as in the sync client.
- Requests made with `session.stream()` are not retried.

On a 401, the **sync client** invalidates its cached token and sends the request once more with a
fresh token. Two cases raise the 401 instead:

- A redirect went to a different origin (scheme, host or port). requests removes the token on such
  a redirect, and the client does not add it back. Call the target URL directly instead.
- The body is not replayable, such as a generator. The token is still invalidated, so your next
  call gets a fresh one.

### Sync Client (requests)

```python
from kognic.auth.requests import BaseApiClient


class MyApiClient(BaseApiClient):
    def get_resource(self, resource_id: str):
        response = self.session.get(f"https://api.app.kognic.com/v1/resources/{resource_id}")
        return response.json()


# Usage with environment variables
client = MyApiClient()

# Or with explicit credentials
client = MyApiClient(auth=("my-client-id", "my-client-secret"))

# Or with credentials file
client = MyApiClient(auth="~/.config/kognic/credentials.json")

# With explicit scopes
client = MyApiClient(auth=("my-client-id", "my-client-secret"), scopes=["api:read", "api:write"])
```

### Async Client (httpx)

```python
from kognic.auth.httpx import BaseAsyncApiClient


class MyAsyncApiClient(BaseAsyncApiClient):
    async def get_resource(self, resource_id: str):
        session = await self.session
        response = await session.get(f"https://api.app.kognic.com/v1/resources/{resource_id}")
        return response.json()


# Usage as async context manager
async with MyAsyncApiClient() as client:
    resource = await client.get_resource("123")

# With explicit scopes
async with MyAsyncApiClient(scopes=["api:read"]) as client:
    resource = await client.get_resource("123")
```

## Serialization & Deserialization

The `kognic.auth.serde` module provides utilities for serializing request bodies and deserializing responses.

### Serialization

`serialize_body()` converts dicts, lists, and primitives to JSON-compatible format.

```python
from kognic.auth.serde import serialize_body

serialize_body({"name": "test", "value": 42})  # {"name": "test", "value": 42}
serialize_body([1, 2, 3])  # [1, 2, 3]

# For Pydantic models, convert to dict first
from pydantic import BaseModel


class CreateRequest(BaseModel):
    name: str
    value: int


request = CreateRequest(name="test", value=42)
serialize_body(request.model_dump())  # {"name": "test", "value": 42}
```

### Deserialization

`deserialize()` extracts raw data from API responses with automatic envelope extraction (default key: `"data"`). Object conversion is done outside of the call.

```python
from kognic.auth.serde import deserialize

# Returns raw dict
response = client.session.get("https://api.app.kognic.com/v1/resource/123")
data = deserialize(response)

# For Pydantic models, convert after
resource = ResourceModel.model_validate(data)

# For classes with from_dict()
resource = ResourceModel.from_dict(data)

# Custom envelope key
data = deserialize(response, enveloped_key="result")

# No envelope
data = deserialize(response, enveloped_key=None)
```

## Changelog
See Github releases from v3.1.0, historic changelog is available in CHANGELOG.md
