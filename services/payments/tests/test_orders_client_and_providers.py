"""The real orders client (the API tests replace it with a fake), the fake provider and provider choice."""

import logging
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from app import orders_client, providers
from app.providers.fake_provider import FakeProvider
from app.providers.stripe_provider import StripeProvider

ORDER = {"number": "SV-1001", "status": "pending_payment", "total": "59.98", "currency": "GBP"}


@pytest.fixture
def orders_service(monkeypatch):
    """Point the client at a fixed URL and record each request instead of sending it."""
    calls, replies = [], []
    monkeypatch.setattr(orders_client, "get_settings",
                        lambda: SimpleNamespace(orders_service_url="http://orders:8000/", orders_service_timeout=2.5))

    def fake_get(url, headers, timeout):
        calls.append((url, headers, timeout))
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(orders_client.httpx, "get", fake_get)
    return SimpleNamespace(calls=calls, replies=replies)


def reply(status, body=None):
    return httpx.Response(status, json=body if body is not None else {})


class TestOrdersClient:
    def test_the_order_is_fetched_as_the_customer(self, orders_service):
        orders_service.replies.append(reply(200, ORDER))

        order = orders_client.get_order("SV-1001", "customer-token")

        [(url, headers, timeout)] = orders_service.calls
        assert url == "http://orders:8000/api/v1/orders/SV-1001/"
        assert headers == {"Authorization": "Bearer customer-token"}
        assert timeout == 2.5
        assert order == orders_client.OrderInfo("SV-1001", "pending_payment", Decimal("59.98"), "GBP")

    def test_the_total_keeps_its_exact_pence(self, orders_service):
        orders_service.replies.append(reply(200, ORDER | {"total": "0.10"}))
        assert orders_client.get_order("SV-1001", "t").total == Decimal("0.10")

    def test_someone_elses_or_a_missing_order_is_not_found(self, orders_service):
        orders_service.replies.append(reply(404, {"detail": "Not found."}))
        with pytest.raises(orders_client.OrderNotFound):
            orders_client.get_order("SV-9999", "t")

    @pytest.mark.parametrize("status", [401, 500, 502, 503])
    def test_any_other_answer_means_the_service_is_unavailable(self, orders_service, status, caplog, monkeypatch):
        # The test database is built with the alembic migrations, whose fileConfig() call switches
        # off loggers that already exist, this one included. Switch it back on for this test.
        monkeypatch.setattr(orders_client.logger, "disabled", False)
        orders_service.replies.append(reply(status))
        with caplog.at_level(logging.WARNING), pytest.raises(orders_client.OrdersUnavailable):
            orders_client.get_order("SV-1001", "t")
        assert f"returned {status} for order SV-1001" in caplog.text

    @pytest.mark.parametrize("error", [httpx.ConnectError("refused"), httpx.ReadTimeout("slow")])
    def test_network_failures_mean_the_service_is_unavailable(self, orders_service, error):
        orders_service.replies.append(error)
        with pytest.raises(orders_client.OrdersUnavailable) as raised:
            orders_client.get_order("SV-1001", "t")
        assert raised.value.__cause__ is error


class TestFakeProvider:
    def test_each_payment_gets_its_own_id_and_matching_secret(self):
        provider = FakeProvider()
        first = provider.create_payment(amount_minor=5998, currency="GBP", order_number="SV-1001")
        second = provider.create_payment(amount_minor=5998, currency="GBP", order_number="SV-1001")

        assert first.provider_payment_id.startswith("fake_pi_")
        assert first.client_secret.startswith(f"{first.provider_payment_id}_secret_")
        assert first.provider_payment_id != second.provider_payment_id

    def test_a_repeated_refund_returns_the_same_id(self):
        provider = FakeProvider()
        refund = provider.refund(provider_payment_id="fake_pi_1", amount_minor=100, idempotency_key="refund-7")
        assert refund == provider.refund(provider_payment_id="fake_pi_1", amount_minor=100, idempotency_key="refund-7")
        assert refund == "fake_re_refund-7"

    def test_webhooks_are_refused(self):
        with pytest.raises(ValueError, match="simulate endpoint"):
            FakeProvider().parse_webhook(b"{}", "sig")

    def test_only_a_simulated_failure_carries_a_decline_message(self):
        failed = FakeProvider.simulated_event("fake_pi_1", 5998, "GBP", "failed")
        succeeded = FakeProvider.simulated_event("fake_pi_1", 5998, "GBP", "succeeded")

        assert (failed.type, failed.amount_minor, failed.currency) == ("failed", 5998, "GBP")
        assert "declined" in failed.error_message
        assert succeeded.error_message == ""
        assert failed.event_id != succeeded.event_id


class TestProviderChoice:
    @pytest.fixture(autouse=True)
    def fresh_choice(self):
        providers.get_provider.cache_clear()
        yield
        providers.get_provider.cache_clear()

    def choose(self, monkeypatch, **settings):
        monkeypatch.setattr(providers, "get_settings", lambda: SimpleNamespace(**settings))
        return providers.get_provider()

    def test_the_fake_provider_is_the_default(self, monkeypatch):
        assert isinstance(self.choose(monkeypatch, payment_provider="fake"), FakeProvider)

    def test_stripe_is_used_with_its_keys_when_configured(self, monkeypatch):
        provider = self.choose(monkeypatch, payment_provider="stripe",
                               stripe_secret_key="sk_test_123", stripe_webhook_secret="whsec_456")
        assert isinstance(provider, StripeProvider)
        assert provider.webhook_secret == "whsec_456"

    def test_the_choice_is_made_once(self, monkeypatch):
        first = self.choose(monkeypatch, payment_provider="fake")
        assert providers.get_provider() is first
