"""The role permissions, the account manager's rules and the models' display helpers."""

import pytest
from django.contrib.auth.models import AnonymousUser
from rest_framework.test import APIRequestFactory

from accounts.models import Address, SellerProfile, User
from accounts.permissions import IsAdmin, IsSeller

from .conftest import PASSWORD

ROLES = [User.Role.CUSTOMER, User.Role.SELLER, User.Role.ADMIN]


def request_by(user):
    request = APIRequestFactory().get("/")
    request.user = user
    return request


class TestRolePermissions:
    @pytest.mark.parametrize("role", ROLES)
    def test_only_sellers_pass_is_seller(self, role):
        assert IsSeller().has_permission(request_by(User(role=role)), view=None) is (role == User.Role.SELLER)

    @pytest.mark.parametrize("role", ROLES)
    def test_only_admins_pass_is_admin(self, role):
        assert IsAdmin().has_permission(request_by(User(role=role)), view=None) is (role == User.Role.ADMIN)

    def test_signed_out_visitors_pass_neither(self):
        anonymous = request_by(AnonymousUser())
        assert not IsSeller().has_permission(anonymous, view=None)
        assert not IsAdmin().has_permission(anonymous, view=None)

    def test_refusals_explain_themselves(self):
        assert IsSeller.message == "Only sellers can manage a shop."
        assert IsAdmin.message == "Only admins can do that."


class TestDisplay:
    def test_full_name_drops_a_missing_last_name(self):
        assert User(first_name="Alice", last_name="Smith").full_name == "Alice Smith"
        assert User(first_name="Alice").full_name == "Alice"

    def test_users_addresses_and_shops_read_naturally(self):
        user = User(email="alice@example.com")
        assert str(user) == "alice@example.com"
        address = Address(user=user, full_name="Alice Smith", line1="1 High Street", postcode="E16 1AA")
        assert str(address) == "Alice Smith, 1 High Street, E16 1AA"
        assert str(SellerProfile(user=user, shop_name="Alice's Books")) == "Alice's Books (pending)"


@pytest.mark.django_db
class TestUserManager:
    def test_an_email_address_is_required(self):
        with pytest.raises(ValueError, match="An email address is required"):
            User.objects.create_user(email="", password=PASSWORD, first_name="Alice")

    def test_the_whole_email_is_stored_in_lower_case(self):
        user = User.objects.create_user(email="Alice.Smith@Example.COM", password=PASSWORD, first_name="Alice")
        assert user.email == "alice.smith@example.com"

    def test_new_users_are_customers_without_admin_access(self):
        user = User.objects.create_user(email="new@example.com", password=PASSWORD, first_name="New")
        assert user.role == User.Role.CUSTOMER
        assert not (user.is_staff or user.is_superuser)
        assert user.is_active and user.check_password(PASSWORD)

    def test_an_account_created_without_a_password_cannot_log_in(self):
        user = User.objects.create_user(email="nopass@example.com", first_name="No")
        assert not user.has_usable_password()

    def test_a_superuser_is_an_admin_with_full_access(self):
        user = User.objects.create_superuser(email="root@example.com", password=PASSWORD, first_name="Root")
        assert user.role == User.Role.ADMIN
        assert user.is_staff and user.is_superuser

    @pytest.mark.parametrize("flag", ["is_staff", "is_superuser"])
    def test_a_superuser_cannot_be_created_without_admin_flags(self, flag):
        with pytest.raises(ValueError, match="must have is_staff=True and is_superuser=True"):
            User.objects.create_superuser(
                email="root@example.com", password=PASSWORD, first_name="Root", **{flag: False}
            )
        assert not User.objects.filter(email="root@example.com").exists()

    def test_an_email_edited_later_is_trimmed_and_lower_cased_on_save(self, user):
        user.email = "  Alice.New@Example.COM "
        user.save()
        user.refresh_from_db()
        assert user.email == "alice.new@example.com"
