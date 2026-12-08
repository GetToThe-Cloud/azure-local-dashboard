from __future__ import annotations

from types import SimpleNamespace

from azure.mgmt.resourcegraph.models import QueryRequest

from app.collector import discover_clusters


def test_cluster_discovery_uses_supported_request_and_paginates() -> None:
    class FakeResourceGraphClient:
        def __init__(self) -> None:
            self.requests = []

        def resources(self, request: QueryRequest) -> SimpleNamespace:
            self.requests.append(request)
            if len(self.requests) == 1:
                return SimpleNamespace(
                    data=[{"id": "/clusters/one"}],
                    skip_token="next-page",
                )
            return SimpleNamespace(data=[{"id": "/clusters/two"}], skip_token=None)

    client = FakeResourceGraphClient()
    clusters = discover_clusters(client, ("subscription-id",))  # type: ignore[arg-type]

    assert clusters == [{"id": "/clusters/one"}, {"id": "/clusters/two"}]
    assert len(client.requests) == 2
    assert client.requests[0].subscriptions == ["subscription-id"]
    assert client.requests[0].options.top == 1000
    assert client.requests[1].options.skip_token == "next-page"
