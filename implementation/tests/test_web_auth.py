"""Demo app sign-in (T2; eng R2, R9; design D8, D9, D15) against a local OIDC provider."""

import tempfile
from datetime import timedelta
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import httpx
import pytest
from oidc_provider_mock import run_server_in_thread

from nlip_baseline.web.app import create_app
from nlip_baseline.web.auth import AuthSettings
from nlip_baseline.web.runs import RunManager

BASE = "http://localhost:8000"


def settings(issuer, **overrides):
    values = {
        "provider": "dev",
        "issuer": issuer,
        "client_id": "sift-demo",
        "client_secret": "dev-secret",
        "session_secret": "test-session-secret-0123456789abcdef",
        "base_url": BASE,
    }
    return AuthSettings(**(values | overrides))


@pytest.fixture
def expired_idp():
    with run_server_in_thread(access_token_max_age=timedelta(minutes=-10)) as server:
        yield f"http://localhost:{server.server_port}"


def app_client(auth_settings):
    runs = RunManager(tempfile.mkdtemp(), mode="fake")
    transport = httpx.ASGITransport(app=create_app(auth_settings, runs))
    return httpx.AsyncClient(transport=transport, base_url=auth_settings.base_url)


def replace_query(url, **changes):
    parts = urlsplit(url)
    query = {k: v[0] for k, v in parse_qs(parts.query).items()} | changes
    return urlunsplit(parts._replace(query=urlencode(query)))


async def sign_in(client, *, deny=False, tamper_authorize=None, tamper_callback=None):
    """Drive the browser's part of the authorization code flow; return the callback response."""
    start = await client.get("/login")
    assert start.status_code in (302, 303, 307), start.text
    authorize = start.headers["location"]
    if tamper_authorize:
        authorize = tamper_authorize(authorize)
    form = {"action": "deny"} if deny else {"sub": "alice@example.com"}
    async with httpx.AsyncClient() as browser:
        decided = await browser.post(authorize, data=form)
    callback = decided.headers["location"]
    if tamper_callback:
        callback = tamper_callback(callback)
    parts = urlsplit(callback)
    return start, await client.get(f"{parts.path}?{parts.query}")


async def signed_in(client):
    home = await client.get("/")
    return home.status_code == 200


@pytest.mark.asyncio
async def test_signed_out_request_redirects_to_the_signin_page(idp):
    async with app_client(settings(idp)) as client:
        home = await client.get("/")

    assert home.status_code == 303
    assert home.headers["location"] == "/signin"


@pytest.mark.asyncio
async def test_dev_signin_page_cannot_pass_as_google(idp):
    async with app_client(settings(idp)) as client:
        page = (await client.get("/signin")).text

    assert "SIFT Demo" in page
    assert "Sign in (dev)" in page
    assert "DEV LOGIN: not Google" in page
    assert "Sign in with Google" not in page


@pytest.mark.asyncio
async def test_dev_sign_in_uses_pkce_s256_and_nonce_and_lands_in_chat(idp):
    async with app_client(settings(idp)) as client:
        start, callback = await sign_in(client)
        home = await client.get("/")

    query = parse_qs(urlsplit(start.headers["location"]).query)
    assert query["code_challenge_method"] == ["S256"]
    assert len(query["code_challenge"][0]) == 43  # base64url SHA-256, RFC 7636
    assert query["nonce"][0] and query["state"][0]
    assert callback.status_code == 303 and callback.headers["location"] == "/"
    assert home.status_code == 200
    assert "alice@example.com" in home.text
    assert "DEV LOGIN: not Google" in home.text


@pytest.mark.asyncio
async def test_cancelled_sign_in_returns_to_signin_with_a_plain_line(idp):
    async with app_client(settings(idp)) as client:
        _, callback = await sign_in(client, deny=True)
        page = await client.get(callback.headers["location"])
        still_out = not await signed_in(client)

    assert callback.headers["location"] == "/signin?error=cancelled"
    assert "Sign-in was cancelled" in page.text
    assert still_out


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tamper",
    [
        {"tamper_callback": lambda url: replace_query(url, state="forged-state")},
        {"tamper_authorize": lambda url: replace_query(url, nonce="forged-nonce")},
        {
            "tamper_authorize": lambda url: replace_query(
                url, client_id="another-client"
            )
        },
    ],
    ids=["state-mismatch", "nonce-mismatch", "token-for-another-client"],
)
async def test_forged_or_mismatched_responses_are_rejected(idp, tamper):
    async with app_client(settings(idp)) as client:
        _, callback = await sign_in(client, **tamper)
        still_out = not await signed_in(client)

    assert callback.headers["location"] == "/signin?error=failed"
    assert still_out


@pytest.mark.asyncio
async def test_expired_id_token_is_rejected(expired_idp):
    async with app_client(settings(expired_idp)) as client:
        _, callback = await sign_in(client)
        page = await client.get(callback.headers["location"])
        still_out = not await signed_in(client)

    assert callback.headers["location"] == "/signin?error=failed"
    assert "sign-in failed, try again" in page.text
    assert still_out


@pytest.mark.asyncio
async def test_session_cookie_is_httponly_lax_and_secure_off_localhost(idp):
    async with app_client(settings(idp)) as client:
        _, callback = await sign_in(client)
    local_cookie = callback.headers["set-cookie"].lower()

    secure_app = create_app(
        settings(idp, base_url="https://sift.example"),
        RunManager(tempfile.mkdtemp(), mode="fake"),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=secure_app), base_url="https://sift.example"
    ) as client:
        start = await client.get("/login")
    remote_cookie = start.headers["set-cookie"].lower()

    assert "httponly" in local_cookie and "samesite=lax" in local_cookie
    assert "secure" not in local_cookie
    assert "httponly" in remote_cookie and "samesite=lax" in remote_cookie
    assert "secure" in remote_cookie


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", ["https://evil.example", None])
async def test_state_changing_request_needs_a_same_origin_header(idp, origin):
    async with app_client(settings(idp)) as client:
        await sign_in(client)
        headers = {"origin": origin} if origin else {}
        refused = await client.post("/signout", headers=headers)
        still_in = await signed_in(client)
        accepted = await client.post("/signout", headers={"origin": BASE})
        now_out = not await signed_in(client)

    assert refused.status_code == 403
    assert still_in
    assert accepted.status_code == 303 and accepted.headers["location"] == "/signin"
    assert now_out


def test_google_provider_must_use_googles_issuer(idp):
    with pytest.raises(ValueError, match="google"):
        settings(idp, provider="google")
    google = settings("https://accounts.google.com", provider="google")
    assert google.provider_label == "Google"


def test_settings_come_from_the_environment(monkeypatch, idp):
    from nlip_baseline.web.auth import settings_from_env

    for name, value in {
        "SIFT_OIDC_PROVIDER": "dev",
        "SIFT_OIDC_ISSUER": idp,
        "SIFT_OIDC_CLIENT_ID": "sift-demo",
        "SIFT_OIDC_CLIENT_SECRET": "dev-secret",
        "SIFT_SESSION_SECRET": "x" * 32,
        "SIFT_BASE_URL": BASE,
    }.items():
        monkeypatch.setenv(name, value)
    assert settings_from_env().client_id == "sift-demo"

    monkeypatch.delenv("SIFT_SESSION_SECRET")
    with pytest.raises(ValueError, match="SIFT_SESSION_SECRET"):
        settings_from_env()


def test_dev_launcher_settings_are_dev_only_and_local():
    from nlip_baseline.web.__main__ import dev_settings

    dev = dev_settings("http://localhost:9400", port=8000)

    assert dev.provider == "dev" and dev.provider_label == "dev"
    assert dev.base_url == "http://localhost:8000"
    assert len(dev.session_secret) >= 32
    assert (
        dev_settings("http://localhost:9400", port=8000).session_secret
        != dev.session_secret
    )


def test_launcher_serves_only_on_loopback():
    from nlip_baseline.web.__main__ import bind_address

    assert bind_address("http://localhost:8000") == ("127.0.0.1", 8000)
    with pytest.raises(ValueError, match="localhost"):
        bind_address("https://sift.example")


def test_launcher_requires_an_explicit_model_mode():
    from nlip_baseline.web.__main__ import parse_args

    with pytest.raises(SystemExit):
        parse_args(["--dev"])  # no silent fake (or real) default
    args = parse_args(["--dev", "--model", "fake"])
    assert (args.model, str(args.data_dir)) == ("fake", "app-data")
