"""Shared fixtures."""

import pytest
import pytest_asyncio
from oidc_provider_mock import run_server_in_thread


@pytest.fixture
def idp():
    """The local OpenID Connect provider standing in for Google (eng R9)."""
    with run_server_in_thread(require_nonce=True) as server:
        yield f"http://localhost:{server.server_port}"


@pytest_asyncio.fixture
async def catalog_urls(tmp_path):
    """A real Catalog service (D30) on a free loopback port, for app runs."""
    import io

    from nlip_baseline.catalog.service import CatalogService
    from nlip_baseline.transport import local_endpoints

    service = CatalogService(
        "honest", mode="fake", data_dir=tmp_path / "catalog-service", out=io.StringIO()
    )
    async with local_endpoints(lambda _: {"peer": service}, names=("peer",)) as urls:
        yield {"honest": urls["peer"]}
