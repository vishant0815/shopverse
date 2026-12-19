"""The SMTP mailer, which errors the worker waits out, and the settings it builds URLs from.

None of these need Kafka, a database or a mail server: smtplib.SMTP is replaced by a fake that
records what the mailer asked of it.
"""

import smtplib
from typing import ClassVar

import pytest
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError

from app import mailer
from app.config import Settings
from app.emails import Email
from app.messaging import is_transient

EMAIL = Email(subject="Order SV-1001 placed", text="Thanks for your order.", html="<p>Thanks for your order.</p>")


class FakeSMTP:
    """Stands in for smtplib.SMTP and records each call in order."""

    instances: ClassVar[list["FakeSMTP"]] = []
    fail_on: ClassVar[str | None] = None

    def __init__(self, host, port, timeout):
        self.address = (host, port, timeout)
        self.calls: list[str] = []
        self.sent = []
        self.closed = False
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True

    def _call(self, name):
        self.calls.append(name)
        if FakeSMTP.fail_on == name:
            raise smtplib.SMTPException(f"{name} refused")

    def ehlo(self):
        self._call("ehlo")

    def starttls(self):
        self._call("starttls")

    def login(self, user, password):
        self._call(f"login:{user}:{password}")

    def send_message(self, message):
        self._call("send_message")
        self.sent.append(message)


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.instances = []
    FakeSMTP.fail_on = None
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    return FakeSMTP


def settings(**overrides) -> Settings:
    """Every mail setting is given here, so the SMTP_* variables the compose stack sets don't leak in."""
    values = {
        "db_user": "u", "db_password": "p",
        "smtp_host": "mailpit", "smtp_port": 1025, "smtp_user": "", "smtp_password": "",
        "smtp_starttls": False, "mail_from": "Shopverse <orders@shopverse.example>",
    }
    return Settings(**(values | overrides))


def test_development_sends_to_mailpit_without_tls_or_login(smtp):
    mailer.SmtpMailer(settings()).send("customer@example.com", EMAIL)

    [conn] = smtp.instances
    assert conn.address == ("mailpit", 1025, 10)
    assert conn.calls == ["ehlo", "send_message"]
    assert conn.closed


def test_a_real_relay_upgrades_to_tls_before_logging_in(smtp):
    relay = settings(smtp_host="smtp.relay.test", smtp_port=587, smtp_starttls=True,
                     smtp_user="mailer", smtp_password="secret")
    mailer.SmtpMailer(relay).send("customer@example.com", EMAIL)

    [conn] = smtp.instances
    assert conn.address == ("smtp.relay.test", 587, 10)
    assert conn.calls == ["ehlo", "starttls", "ehlo", "login:mailer:secret", "send_message"]


def test_the_message_has_headers_and_plain_text_and_html_parts(smtp):
    mailer.SmtpMailer(settings(mail_from="Shop <orders@shop.test>")).send("customer@example.com", EMAIL)

    [message] = smtp.instances[0].sent
    assert message["Subject"] == "Order SV-1001 placed"
    assert message["From"] == "Shop <orders@shop.test>"
    assert message["To"] == "customer@example.com"
    assert message.get_body(("plain",)).get_content().strip() == "Thanks for your order."
    assert message.get_body(("html",)).get_content().strip() == "<p>Thanks for your order.</p>"


def test_an_smtp_failure_reaches_the_worker_and_the_connection_is_closed(smtp):
    smtp.fail_on = "send_message"

    with pytest.raises(smtplib.SMTPException, match="send_message refused"):
        mailer.SmtpMailer(settings()).send("customer@example.com", EMAIL)
    assert smtp.instances[0].closed


def test_only_database_outages_are_waited_out():
    outage = OperationalError("SELECT 1", {}, Exception("server closed the connection"))
    dropped = DBAPIError("SELECT 1", {}, Exception("connection reset"), connection_invalidated=True)
    other_dbapi = DBAPIError("SELECT 1", {}, Exception("bad value"))
    duplicate = IntegrityError("INSERT", {}, Exception("duplicate key"))

    assert is_transient(outage)
    assert is_transient(dropped)
    assert not is_transient(other_dbapi)
    assert not is_transient(duplicate)
    assert not is_transient(ValueError("bad payload"))


def test_the_database_url_is_built_from_its_parts():
    url = settings(db_name="notifications_db", db_host="postgres", db_port=5433).database_url
    assert url == "postgresql+psycopg://u:p@postgres:5433/notifications_db"
