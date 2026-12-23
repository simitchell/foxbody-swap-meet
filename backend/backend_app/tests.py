import os
import random
import tempfile
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models import ProtectedError
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from . import seed_data
from .management.commands.seed_dev_data import Command as SeedCommand
from .models import Brand, Cart, Category, Fits, Listing, Profile
from .views import MAX_PENDING_BRANDS_PER_USER

PASSWORD = "S3cure-testpass!"


def make_user(username, state="", **profile_fields):
    user = User.objects.create_user(username, f"{username}@example.com", PASSWORD)
    user.profile.state = state
    for field, value in profile_fields.items():
        setattr(user.profile, field, value)
    user.profile.save()
    return user


class RegistrationStateTests(APITestCase):
    url = "/register/"

    def setUp(self):
        # Registration is throttled per IP ("registration" scope, 5/hour).
        # The throttle's counters live in Django's cache, which persists for
        # the whole test run (not reset between tests by the test runner),
        # so without clearing it here, later test classes would start
        # failing once enough /register/ calls had accumulated across the
        # whole suite — not because of anything those tests do wrong.
        cache.clear()
        # These tests predate Turnstile and aren't about it; treat every
        # token as verified so they keep exercising state-handling only.
        patcher = mock.patch(
            "backend_app.views.verify_turnstile_token",
            return_value=True,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def register(self, **extra):
        data = {"username": "newbie", "email": "n@example.com", "password": PASSWORD}
        data.update(extra)
        return self.client.post(self.url, data)

    def test_state_is_saved_to_profile(self):
        response = self.register(state="TX")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(User.objects.get(username="newbie").profile.state, "TX")

    def test_state_is_optional(self):
        for extra in ({}, {"state": ""}):
            with self.subTest(extra=extra):
                User.objects.filter(username="newbie").delete()
                response = self.register(**extra)
                self.assertEqual(response.status_code, status.HTTP_201_CREATED)
                self.assertEqual(User.objects.get(username="newbie").profile.state, "")

    def test_invalid_state_is_rejected(self):
        response = self.register(state="ZZ")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("state", response.data)
        self.assertFalse(User.objects.filter(username="newbie").exists())

    def test_state_is_not_echoed_in_response(self):
        self.assertNotIn("state", self.register(state="TX").data)


class ProfileAddressTests(APITestCase):
    def setUp(self):
        self.user = make_user("alice")
        self.client.force_authenticate(self.user)
        self.url = f"/profile/{self.user.id}/"

    def test_update_all_address_fields(self):
        response = self.client.put(
            self.url,
            {
                "street": "1 Main St",
                "city": "Austin",
                "state": "TX",
                "zip_code": "78701",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.city, "Austin")
        self.assertEqual(self.user.profile.zip_code, "78701")

    def test_zip_accepts_zip_plus_four_and_keeps_leading_zero(self):
        for zip_code in ("02134", "02134-1234"):
            with self.subTest(zip_code=zip_code):
                response = self.client.put(self.url, {"zip_code": zip_code})
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertEqual(response.data["zip_code"], zip_code)

    def test_invalid_zip_is_rejected(self):
        for zip_code in ("1234", "abcde", "123456", "12345-12"):
            with self.subTest(zip_code=zip_code):
                response = self.client.put(self.url, {"zip_code": zip_code})
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("zip_code", response.data)

    def test_invalid_state_is_rejected(self):
        response = self.client.put(self.url, {"state": "Texas"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("state", response.data)

    def test_patch_changes_only_the_fields_sent(self):
        profile = self.user.profile
        profile.bio = "Fox body nut"
        profile.birthdate = "1990-05-17"
        profile.state = "TX"
        profile.save()

        response = self.client.patch(self.url, {"zip_code": "78701"})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        profile.refresh_from_db()
        self.assertEqual(profile.zip_code, "78701")
        self.assertEqual(profile.bio, "Fox body nut")
        self.assertEqual(str(profile.birthdate), "1990-05-17")
        self.assertEqual(profile.state, "TX")

    def test_patch_can_clear_a_field_explicitly(self):
        self.user.profile.bio = "Fox body nut"
        self.user.profile.save()
        self.client.patch(self.url, {"bio": ""})
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.bio, "")

    def test_blank_fields_are_allowed(self):
        response = self.client.put(
            self.url, {"street": "", "city": "", "state": "", "zip_code": ""}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)


class ProfileNameAndYearTests(APITestCase):
    def setUp(self):
        self.user = make_user("alice")
        self.client.force_authenticate(self.user)
        self.url = f"/profile/{self.user.id}/"

    def test_names_are_saved_on_the_user(self):
        response = self.client.patch(
            self.url, {"first_name": "Alice", "last_name": "Smith"}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Alice")
        self.assertEqual(self.user.last_name, "Smith")
        self.assertEqual(response.data["first_name"], "Alice")

    def test_names_and_profile_fields_save_together(self):
        response = self.client.patch(
            self.url, {"first_name": "Alice", "enthusiast_since": 1987}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Alice")
        self.assertEqual(self.user.profile.enthusiast_since, 1987)

    def test_member_since_is_the_join_year(self):
        response = self.client.get(self.url)
        self.assertEqual(response.data["member_since"], self.user.date_joined.year)

    def test_member_since_is_read_only(self):
        self.client.patch(self.url, {"member_since": 1985})
        response = self.client.get(self.url)
        self.assertEqual(response.data["member_since"], self.user.date_joined.year)

    def test_enthusiast_since_rejects_years_out_of_range(self):
        for year in (1978, date.today().year + 1):
            with self.subTest(year=year):
                response = self.client.patch(self.url, {"enthusiast_since": year})
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("enthusiast_since", response.data)

    def test_enthusiast_since_can_be_cleared(self):
        self.user.profile.enthusiast_since = 1990
        self.user.profile.save()
        response = self.client.patch(
            self.url, {"enthusiast_since": None}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.profile.refresh_from_db()
        self.assertIsNone(self.user.profile.enthusiast_since)


class SellerStateTests(APITestCase):
    """State is public on listings; street, city and ZIP must never leak."""

    def setUp(self):
        seller = make_user(
            "seller", state="OH", street="9 Secret Ln", city="Dayton", zip_code="45402"
        )
        self.listing = Listing.objects.create(
            user=seller, username="seller", title="GT40 intake", price=100
        )

    def test_state_visible_to_anonymous_users(self):
        for url in ("/listing/", f"/listing/{self.listing.id}/"):
            with self.subTest(url=url):
                response = self.client.get(url)
                body = response.data["results"][0] if url == "/listing/" else response.data
                self.assertEqual(body["seller_state"], "OH")

    def test_private_address_parts_are_not_exposed(self):
        body = self.client.get(f"/listing/{self.listing.id}/").content.decode()
        for secret in ("9 Secret Ln", "Dayton", "45402"):
            self.assertNotIn(secret, body)

    def test_blank_state_is_empty_string(self):
        other = make_user("nostate")
        listing = Listing.objects.create(
            user=other, username="nostate", title="Cam", price=50
        )
        response = self.client.get(f"/listing/{listing.id}/")
        self.assertEqual(response.data["seller_state"], "")

    def test_seller_state_is_read_only(self):
        self.client.force_authenticate(self.listing.user)
        response = self.client.put(
            f"/listing/{self.listing.id}/",
            {
                "title": "GT40 intake",
                "price": 100,
                "description": "Ported",
                "category": "engine",
                "fits": "all",
                "seller_state": "CA",
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.listing.user.profile.refresh_from_db()
        self.assertEqual(self.listing.user.profile.state, "OH")


class ListingFieldsTests(APITestCase):
    """Category and Fits are required to save, and dates are owner-only."""

    def setUp(self):
        self.seller = make_user("seller")
        self.other = make_user("other")
        # Created through the ORM, so blank here means "Not set", like a
        # listing from before these fields existed.
        self.not_set = Listing.objects.create(
            user=self.seller,
            username="seller",
            title="K-member",
            price=300,
            description="Used",
        )
        self.url = f"/listing/{self.not_set.id}/"

    def valid_data(self, **overrides):
        return {
            "title": "T-5",
            "price": 500,
            "description": "Rebuilt",
            "condition": "good",
            "category": "drivetrain",
            "fits": "all",
            **overrides,
        }

    def post(self, data):
        self.client.force_authenticate(self.seller)
        return self.client.post("/listing/", data, format="multipart")

    def patch(self, data, user=None):
        self.client.force_authenticate(user or self.seller)
        return self.client.patch(self.url, data, format="multipart")

    def test_create_requires_category_and_fits(self):
        data = self.valid_data()
        del data["category"], data["fits"]
        response = self.post(data)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["category"], ["Choose a category."])
        self.assertEqual(response.data["fits"], ["Choose which cars it fits."])

    def test_create_rejects_blank_values(self):
        response = self.post(self.valid_data(category="", fits=""))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(set(response.data), {"category", "fits"})

    def test_create_returns_values_and_labels(self):
        response = self.post(
            self.valid_data(category="suspension_brakes", fits="aero")
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["category"], "suspension_brakes")
        self.assertEqual(response.data["category_label"], "Suspension & Brakes")
        self.assertEqual(response.data["fits"], "aero")
        self.assertEqual(response.data["fits_label"], "Aero ('87–'93)")

    def test_invalid_choice_gets_a_readable_400(self):
        response = self.post(self.valid_data(category="tires", fits="mustang"))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["category"], ["Choose a valid category."])
        self.assertEqual(
            response.data["fits"], ["Choose a valid option for which cars it fits."]
        )

    def test_patching_only_price_on_not_set_listing_is_rejected(self):
        response = self.patch({"price": 250})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(set(response.data), {"category", "fits"})
        self.not_set.refresh_from_db()
        self.assertEqual(self.not_set.price, 300)

    def test_patching_one_of_two_on_not_set_listing_is_rejected(self):
        response = self.patch({"category": "engine"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(set(response.data), {"fits"})

    def test_patching_both_on_not_set_listing_succeeds(self):
        response = self.patch({"category": "suspension_brakes", "fits": "all"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.not_set.refresh_from_db()
        self.assertEqual(self.not_set.category, "suspension_brakes")
        self.assertEqual(self.not_set.fits, "all")

    def test_patching_only_price_succeeds_once_both_are_set(self):
        Listing.objects.filter(pk=self.not_set.pk).update(
            category="engine", fits="aero"
        )
        response = self.patch({"price": 250})
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_patch_cannot_blank_a_set_value(self):
        Listing.objects.filter(pk=self.not_set.pk).update(
            category="engine", fits="aero"
        )
        response = self.patch({"category": ""})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(set(response.data), {"category"})

    def test_create_requires_title_price_and_description(self):
        messages = {
            "title": "Add a title.",
            "price": "Enter a price of at least $1.",
            "description": "Add a description.",
        }
        for field, message in messages.items():
            with self.subTest(field=field):
                data = self.valid_data()
                del data[field]
                response = self.post(data)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertEqual(response.data, {field: [message]})
        self.assertFalse(Listing.objects.exclude(pk=self.not_set.pk).exists())

    def test_create_rejects_whitespace_title_and_description(self):
        response = self.post(self.valid_data(title="   ", description="\n "))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(set(response.data), {"title", "description"})

    def test_create_rejects_out_of_range_prices(self):
        cases = {
            0: "Enter a price of at least $1.",
            -50: "Enter a price of at least $1.",
            1_000_001: "Enter a price of $1,000,000 or less.",
            "12.50": "Enter a price in whole dollars, like 250.",
        }
        for price, message in cases.items():
            with self.subTest(price=price):
                response = self.post(self.valid_data(price=price))
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertEqual(response.data, {"price": [message]})

    def test_create_accepts_the_limits(self):
        response = self.post(
            self.valid_data(title="x" * 100, description="y" * 250, price=1_000_000)
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        response = self.post(self.valid_data(price=1))
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_create_rejects_long_title_and_description(self):
        response = self.post(self.valid_data(title="x" * 101, description="y" * 251))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.data,
            {
                "title": ["Keep the title under 100 characters."],
                "description": ["Keep the description under 250 characters."],
            },
        )

    def test_create_strips_surrounding_whitespace_from_title(self):
        response = self.post(self.valid_data(title="  T-5  "))
        self.assertEqual(response.data["title"], "T-5")

    def test_patching_only_condition_on_valid_listing_succeeds(self):
        Listing.objects.filter(pk=self.not_set.pk).update(
            category="engine", fits="aero"
        )
        response = self.patch({"condition": "fair"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.not_set.refresh_from_db()
        self.assertEqual(self.not_set.condition, "fair")

    def test_patch_cannot_blank_title_or_description(self):
        Listing.objects.filter(pk=self.not_set.pk).update(
            category="engine", fits="aero"
        )
        for field in ("title", "description"):
            with self.subTest(field=field):
                response = self.patch({field: "  "})
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertEqual(set(response.data), {field})
        self.not_set.refresh_from_db()
        self.assertEqual(self.not_set.title, "K-member")

    def test_patch_on_listing_with_saved_blank_asks_for_it(self):
        # The database allows an empty description (only NULL is ruled out), so
        # a row saved with one can't be edited until it has a real one, just
        # like an older row with no category.
        Listing.objects.filter(pk=self.not_set.pk).update(
            category="engine", fits="aero", description=""
        )
        response = self.patch({"price": 250})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data, {"description": ["Add a description."]})
        response = self.patch({"price": 250, "description": "Now described"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_not_set_listing_stays_public_with_blank_labels(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["category"], "")
        self.assertEqual(response.data["category_label"], "")
        self.assertEqual(response.data["fits_label"], "")

    def test_new_listing_starts_with_equal_dates(self):
        response = self.post(self.valid_data())
        listing = Listing.objects.get(pk=response.data["id"])
        self.assertIsNotNone(listing.created_at)
        self.assertEqual(listing.created_at, listing.bumped_at)

    def test_owner_sees_dates(self):
        self.client.force_authenticate(self.seller)
        for url in ("/listing/", self.url):
            with self.subTest(url=url):
                response = self.client.get(url)
                body = response.data["results"][0] if url == "/listing/" else response.data
                self.assertIn("created_at", body)
                self.assertIn("bumped_at", body)

    def test_other_users_and_anonymous_do_not_see_dates(self):
        for user in (self.other, None):
            self.client.force_authenticate(user)
            for url in ("/listing/", self.url):
                with self.subTest(user=user, url=url):
                    response = self.client.get(url)
                    body = response.data["results"][0] if url == "/listing/" else response.data
                    self.assertNotIn("created_at", body)
                    self.assertNotIn("bumped_at", body)

    def test_anonymous_does_not_see_dates_on_ownerless_listing(self):
        listing = Listing.objects.create(user=None, title="Orphan", price=1)
        response = self.client.get(f"/listing/{listing.id}/")
        self.assertNotIn("created_at", response.data)

    def test_sellers_cannot_write_dates(self):
        Listing.objects.filter(pk=self.not_set.pk).update(
            category="engine", fits="aero"
        )
        self.not_set.refresh_from_db()
        created_at, bumped_at = self.not_set.created_at, self.not_set.bumped_at
        response = self.patch(
            {
                "created_at": "2000-01-01T00:00:00Z",
                "bumped_at": "2099-01-01T00:00:00Z",
            }
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.not_set.refresh_from_db()
        self.assertEqual(self.not_set.created_at, created_at)
        self.assertEqual(self.not_set.bumped_at, bumped_at)


class WelcomeEmailTests(APITestCase):
    url = "/register/"

    def setUp(self):
        # See RegistrationStateTests.setUp for why this is needed.
        cache.clear()
        # These tests are about the welcome email, not Turnstile; treat
        # every token as verified so they aren't coupled to that check.
        patcher = mock.patch(
            "backend_app.views.verify_turnstile_token",
            return_value=True,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def register(self, **extra):
        data = {"username": "newbie", "email": "n@example.com", "password": PASSWORD}
        data.update(extra)
        # on_commit callbacks only run in tests when we ask for them.
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(self.url, data)

    def test_welcome_email_sent_to_new_user(self):
        response = self.register()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["n@example.com"])
        self.assertEqual(message.subject, "Welcome to Fox Body Swap Meet")
        self.assertIn("newbie", message.body)
        self.assertIn("/login", message.body)
        html, mimetype = message.alternatives[0]
        self.assertEqual(mimetype, "text/html")
        self.assertIn("newbie", html)

    def test_sender_is_the_noreply_address(self):
        self.register()
        self.assertIn("noreply@foxbodyswapmeet.com", mail.outbox[0].from_email)

    def test_no_email_sent_when_user_has_no_address(self):
        response = self.register(email="")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(mail.outbox, [])

    def test_no_email_sent_when_registration_is_invalid(self):
        response = self.register(password="123")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(mail.outbox, [])

    def test_send_failure_does_not_break_registration(self):
        with mock.patch(
            "django.core.mail.message.EmailMessage.send",
            side_effect=RuntimeError("resend is down"),
        ):
            with self.assertLogs("backend_app.emails", "ERROR"):
                response = self.register()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(User.objects.filter(username="newbie").exists())

    def test_email_is_not_sent_until_commit(self):
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            self.client.post(
                self.url,
                {"username": "newbie", "email": "n@example.com", "password": PASSWORD},
            )
        self.assertEqual(mail.outbox, [])
        self.assertEqual(len(callbacks), 1)


class RegistrationBotProtectionTests(APITestCase):
    url = "/register/"

    def setUp(self):
        # See RegistrationStateTests.setUp for why this is needed.
        cache.clear()

    def register(self, **extra):
        data = {"username": "newbie", "email": "n@example.com", "password": PASSWORD}
        data.update(extra)
        return self.client.post(self.url, data)

    def test_honeypot_filled_is_rejected(self):
        # Real users never see or fill the "website" field; only a bot that
        # blindly fills every input on the page would send a value here.
        response = self.register(website="http://spammy-example.com")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(User.objects.filter(username="newbie").exists())

    def test_honeypot_rejection_message_is_generic(self):
        # A bot shouldn't be able to tell "honeypot tripped" apart from any
        # other validation failure by reading the error message.
        response = self.register(website="http://spammy-example.com")
        messages = [str(m) for m in response.data.get("non_field_errors", [])]
        self.assertEqual(messages, ["Unable to complete registration."])

    def test_missing_turnstile_token_is_rejected(self):
        # No TURNSTILE_SECRET_KEY is configured in the test environment and
        # no token is sent, so this exercises the "fail closed" behavior:
        # verify_turnstile_token isn't mocked at all here.
        response = self.register()
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(User.objects.filter(username="newbie").exists())

    def test_invalid_turnstile_token_is_rejected(self):
        with mock.patch(
            "backend_app.views.verify_turnstile_token",
            return_value=False,
        ) as verify:
            response = self.register(**{"cf-turnstile-response": "bad-token"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(User.objects.filter(username="newbie").exists())
        verify.assert_called_once()

    def test_valid_turnstile_token_allows_registration(self):
        # Simulates Cloudflare's siteverify call succeeding, without making a
        # real network call in the test suite.
        with mock.patch(
            "backend_app.views.verify_turnstile_token",
            return_value=True,
        ):
            response = self.register(**{"cf-turnstile-response": "good-token"})
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(User.objects.filter(username="newbie").exists())


class SignupDigestTests(TestCase):
    def run_digest(self, *args):
        out = StringIO()
        call_command("send_signup_digest", *args, stdout=out)
        return out.getvalue()

    def unreported(self):
        return Profile.objects.filter(signup_digest_sent_at__isnull=True)

    def test_new_profiles_are_included_then_stamped(self):
        old = make_user("old_timer")
        Profile.objects.filter(user=old).update(signup_digest_sent_at=timezone.now())
        later = make_user("later")
        earlier = make_user("earlier")
        User.objects.filter(pk=earlier.pk).update(
            date_joined=timezone.now() - timedelta(days=2)
        )

        output = self.run_digest()

        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["sam@foxbodyswapmeet.com"])
        self.assertEqual(message.subject, "Fox Body Swap Meet: 2 new signups this week")
        self.assertNotIn("old_timer", message.body)
        # Oldest first.
        self.assertLess(message.body.index("earlier"), message.body.index("later"))
        self.assertIn("Site totals: 3 accounts, 0 listings", message.body)
        self.assertIn("Sent digest with 2 signups", output)
        self.assertFalse(self.unreported().exists())

        # Already stamped, so the next run reports nobody.
        self.run_digest()
        self.assertEqual(
            mail.outbox[1].subject, "Fox Body Swap Meet: No new signups this week"
        )

    def test_zero_signup_week_still_sends(self):
        output = self.run_digest()
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.subject, "Fox Body Swap Meet: No new signups this week")
        self.assertIn("No new signups since the last digest", message.body)
        self.assertIn("Site totals: 0 accounts, 0 listings", message.body)
        self.assertIn("Sent digest with 0 signups", output)

    def test_activity_counts_filled_fields_and_listings(self):
        busy = make_user("busy", state="TX", city="Austin", bio="Notchback guy")
        busy.first_name = "Bea"
        busy.save()
        for title in ("Hood", "Seats"):
            Listing.objects.create(user=busy, username="busy", title=title, price=100)
        make_user("quiet")

        self.run_digest()

        body = mail.outbox[0].body
        busy_block, quiet_block = body.split("\nbusy\n")[1], body.split("\nquiet\n")[1]
        self.assertIn("State:    TX", busy_block)
        self.assertIn("Profile:  3 of 7 filled (name, city, bio)", busy_block)
        self.assertIn("Listings: 2", busy_block)
        self.assertIn("/admin/auth/user/%d/change/" % busy.pk, busy_block)
        self.assertIn("State:    —", quiet_block)
        self.assertIn("Profile:  not filled in yet", quiet_block)
        self.assertIn("Listings: 0", quiet_block)

    def test_send_failure_stamps_nothing_and_raises(self):
        make_user("newbie")
        with mock.patch(
            "django.core.mail.message.EmailMessage.send",
            side_effect=RuntimeError("resend is down"),
        ):
            with self.assertRaisesMessage(CommandError, "resend is down"):
                self.run_digest()
        self.assertEqual(self.unreported().count(), 1)

    def test_dry_run_sends_and_stamps_nothing(self):
        newbie = make_user("newbie")
        output = self.run_digest("--dry-run")
        self.assertEqual(mail.outbox, [])
        self.assertEqual(self.unreported().count(), 1)
        self.assertIn("newbie", output)
        self.assertIn("would stamp profile ids [%d]" % newbie.profile.pk, output)

    def pending_brand(self, name, suggester=None, days_ago=0):
        brand = Brand.objects.create(
            name=name, is_approved=False, created_by=suggester
        )
        Brand.objects.filter(pk=brand.pk).update(
            created_at=timezone.now() - timedelta(days=days_ago)
        )
        return brand

    @override_settings(BACKEND_URL="https://api.example.com")
    def test_pending_brands_are_listed_oldest_first(self):
        seller = make_user("seller")
        Profile.objects.filter(user=seller).update(signup_digest_sent_at=timezone.now())
        Brand.objects.create(name="Approved Co", is_approved=True)
        newer = self.pending_brand("Newer Parts", seller, days_ago=1)
        older = self.pending_brand("Older Parts", seller, days_ago=9)
        Listing.objects.create(
            user=seller, username="seller", title="Cam", price=100, brand=older
        )

        self.run_digest()

        message = mail.outbox[0]
        self.assertEqual(
            message.subject,
            "Fox Body Swap Meet: No new signups this week, 2 brands to review",
        )
        body = message.body
        self.assertIn("Brands to review (2), oldest first:", body)
        self.assertNotIn("Approved Co", body)
        self.assertLess(body.index("Older Parts"), body.index("Newer Parts"))
        older_block = body.split("\nOlder Parts\n")[1].split("\nNewer Parts\n")[0]
        self.assertIn("Suggested by: seller, ", older_block)
        self.assertIn("Listings:     1", older_block)
        self.assertIn("/admin/backend_app/brand/%d/change/" % older.pk, older_block)
        self.assertIn(
            "/admin/backend_app/brand/%d/change/" % newer.pk,
            body.split("\nNewer Parts\n")[1],
        )
        self.assertIn(
            "Approve or merge them all: https://api.example.com"
            "/admin/backend_app/brand/?is_approved__exact=0",
            body,
        )

    def test_pending_brands_sit_above_signups_and_join_the_subject(self):
        make_user("newbie")
        self.pending_brand("Solo Brand")
        self.run_digest()
        message = mail.outbox[0]
        self.assertEqual(
            message.subject,
            "Fox Body Swap Meet: 1 new signup this week, 1 brand to review",
        )
        self.assertLess(
            message.body.index("Brands to review"), message.body.index("newbie")
        )

    def test_no_pending_brands_leaves_the_subject_alone(self):
        Brand.objects.create(name="Approved Co", is_approved=True)
        self.run_digest()
        message = mail.outbox[0]
        self.assertEqual(message.subject, "Fox Body Swap Meet: No new signups this week")
        self.assertIn("No brands waiting for review.", message.body)
        self.assertNotIn("Brands to review", message.body)

    def test_pending_brand_whose_suggester_is_gone(self):
        self.pending_brand("Orphan Brand", suggester=None)
        self.run_digest()
        self.assertIn("Suggested by: —, ", mail.outbox[0].body)

    def test_dry_run_shows_pending_brands_and_changes_nothing(self):
        brand = self.pending_brand("Dry Brand")
        output = self.run_digest("--dry-run")
        self.assertIn("Dry Brand", output)
        self.assertIn("1 brand to review", output)
        brand.refresh_from_db()
        self.assertFalse(brand.is_approved)

    def test_html_version_lists_pending_brands_escaped(self):
        # A brand name is typed by a seller, so it's untrusted like a username.
        brand = self.pending_brand("<i>Sketchy</i> Speed")
        self.run_digest()
        html = mail.outbox[0].alternatives[0][0]
        self.assertIn("1 brand to review", html)
        self.assertIn("&lt;i&gt;Sketchy&lt;/i&gt; Speed", html)
        self.assertNotIn("<i>Sketchy</i>", html)
        self.assertIn("/admin/backend_app/brand/%d/change/" % brand.pk, html)
        self.assertIn("/admin/backend_app/brand/?is_approved__exact=0", html)
        self.assertLess(
            html.index("brand to review</strong>"),
            html.index("No new signups since the last digest"),
        )

    def test_review_link_opens_the_admin_filtered_to_pending(self):
        # The admin quietly redirects an unknown filter to "?e=1" with every
        # brand shown, so check the link's filter really applies.
        self.pending_brand("Waiting Brand")
        Brand.objects.create(name="Approved Co", is_approved=True)
        self.run_digest()
        url = mail.outbox[0].body.split("Approve or merge them all: ")[1].split()[0]
        path = url[url.index("/admin/"):]
        self.client.force_login(
            User.objects.create_superuser("boss", "boss@example.com", "pw-12345!")
        )
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Waiting Brand")
        self.assertNotContains(response, "Approved Co")

    def test_html_version_says_when_no_brands_are_waiting(self):
        self.run_digest()
        html = mail.outbox[0].alternatives[0][0]
        self.assertIn("No brands waiting for review.", html)
        self.assertNotIn("to review</strong>", html)

    def test_html_in_username_is_escaped(self):
        make_user("<b>bold</b>")
        self.run_digest()
        message = mail.outbox[0]
        html = message.alternatives[0][0]
        self.assertIn("&lt;b&gt;bold&lt;/b&gt;", html)
        self.assertNotIn("<b>bold</b>", html)
        # Plain text isn't rendered as HTML, so it shows the name as typed.
        self.assertIn("<b>bold</b>", message.body)


class RegistrationLoginTests(APITestCase):
    """Registering logs the new user in: /register/ returns /token/'s tokens."""

    url = "/register/"

    def setUp(self):
        # See RegistrationStateTests.setUp for why both are needed.
        cache.clear()
        patcher = mock.patch(
            "backend_app.views.verify_turnstile_token",
            return_value=True,
        )
        self.verify = patcher.start()
        self.addCleanup(patcher.stop)

    def register(self, **extra):
        data = {"username": "newbie", "email": "n@example.com", "password": PASSWORD}
        data.update(extra)
        return self.client.post(self.url, data)

    def test_response_includes_tokens_and_user_info(self):
        response = self.register()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        user = User.objects.get(username="newbie")
        self.assertEqual(response.data["userId"], user.id)
        self.assertEqual(response.data["username"], "newbie")
        self.assertTrue(response.data["access"])
        self.assertTrue(response.data["refresh"])
        self.assertNotIn("password", response.data)

    def test_access_token_works_on_the_new_users_profile(self):
        data = self.register().data
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {data['access']}")
        response = self.client.get(f"/profile/{data['userId']}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_refresh_token_works(self):
        data = self.register().data
        response = self.client.post("/token/refresh/", {"refresh": data["refresh"]})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)

    def test_failed_registrations_return_no_tokens(self):
        make_user("taken")
        cases = {
            "username taken": ({"username": "taken"}, True),
            "honeypot filled": ({"website": "http://spammy-example.com"}, True),
            "turnstile failed": ({}, False),
        }
        for name, (extra, turnstile_ok) in cases.items():
            with self.subTest(name):
                self.verify.return_value = turnstile_ok
                response = self.register(**extra)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertNotIn("access", response.data)
                self.assertNotIn("refresh", response.data)


class SeedDevDataTests(TestCase):
    def setUp(self):
        # The test runner forces DEBUG off and renames the database, so make
        # the settings look local. The tests still use the test database.
        settings_patch = override_settings(DEBUG=True)
        settings_patch.enable()
        self.addCleanup(settings_patch.disable)
        db_patch = mock.patch.dict(
            connection.settings_dict, {"NAME": "foxbody_local", "HOST": "localhost"}
        )
        db_patch.start()
        self.addCleanup(db_patch.stop)
        # Images go to a throwaway folder, never the real mediafiles/.
        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        self.media_root = Path(media.name)
        media_patch = override_settings(MEDIA_ROOT=media.name)
        media_patch.enable()
        self.addCleanup(media_patch.disable)

    def run_seed(self, *args):
        out = StringIO()
        call_command("seed_dev_data", *args, stdout=out)
        return out.getvalue()

    def seeded(self):
        return User.objects.filter(email__endswith="@seed.example.com")

    def image_files(self):
        return [p for p in self.media_root.rglob("*") if p.is_file()]

    def assert_refused(self, message):
        with self.assertRaisesMessage(CommandError, message):
            self.run_seed("--users", "2")
        self.assertFalse(self.seeded().exists())

    def test_refuses_a_database_with_another_name(self):
        with mock.patch.dict(connection.settings_dict, {"NAME": "railway"}):
            self.assert_refused("Refusing to seed database 'railway'")

    def test_refuses_a_remote_host(self):
        with mock.patch.dict(connection.settings_dict, {"HOST": "db.example.net"}):
            self.assert_refused("on host 'db.example.net'")

    def test_refuses_with_debug_off(self):
        with override_settings(DEBUG=False):
            self.assert_refused("DEBUG off")

    def test_prints_the_database_first(self):
        first_line = self.run_seed("--users", "2").splitlines()[0]
        self.assertEqual(first_line, "Database: foxbody_local on host: localhost")

    def test_counts_match_the_arguments(self):
        self.run_seed("--users", "6")
        self.assertEqual(self.seeded().count(), 6)
        self.assertEqual(Profile.objects.filter(user__in=self.seeded()).count(), 6)
        listings = Listing.objects.filter(user__in=self.seeded())
        self.assertEqual(len(self.image_files()), listings.count())
        self.assertEqual(listings.filter(user__username="seed_demo").count(), 6)
        for listing in listings:
            self.assertEqual(listing.username, listing.user.username)

    def test_seeded_users_can_log_in(self):
        self.run_seed("--users", "2")
        self.assertTrue(
            self.client.login(username="seed_demo", password=seed_data.SEED_PASSWORD)
        )

    def test_same_seed_gives_the_same_users(self):
        self.run_seed("--users", "6", "--seed", "7")
        first = sorted(self.seeded().values_list("username", flat=True))
        self.run_seed("--users", "6", "--seed", "7", "--flush")
        self.assertEqual(first, sorted(self.seeded().values_list("username", flat=True)))

    def test_digest_stamp_is_set_unless_unstamped(self):
        self.run_seed("--users", "2")
        profiles = Profile.objects.filter(user__in=self.seeded())
        self.assertFalse(profiles.filter(signup_digest_sent_at__isnull=True).exists())
        self.run_seed("--users", "2", "--unstamped", "--flush")
        self.assertFalse(profiles.filter(signup_digest_sent_at__isnull=False).exists())

    def test_rerun_without_flush_is_blocked(self):
        self.run_seed("--users", "3")
        with self.assertRaisesMessage(CommandError, "--flush"):
            self.run_seed("--users", "3")
        self.assertEqual(self.seeded().count(), 3)

    def test_taken_username_is_reported(self):
        make_user("seed_demo")
        with self.assertRaisesMessage(CommandError, "already taken: seed_demo"):
            self.run_seed("--users", "2")

    def test_flush_only_removes_seeded_data_and_files(self):
        self.run_seed("--users", "3")
        self.run_seed("--flush-only")
        self.assertFalse(self.seeded().exists())
        self.assertFalse(Listing.objects.exists())
        self.assertFalse(Cart.objects.exists())
        self.assertEqual(self.image_files(), [])

    def test_flush_leaves_other_users_alone(self):
        # alice is @example.com, the closest thing to the seed's own domain.
        alice = make_user("alice")
        self.assertEqual(alice.email, "alice@example.com")
        listing = Listing.objects.create(user=alice, username="alice", title="Hood", price=1)
        cart = Cart.objects.create(user_id=alice, cart_item="Hood", price=1)
        self.run_seed("--users", "3")
        self.run_seed("--flush-only")
        self.assertTrue(User.objects.filter(pk=alice.pk).exists())
        self.assertTrue(Listing.objects.filter(pk=listing.pk).exists())
        self.assertTrue(Cart.objects.filter(pk=cart.pk).exists())

    def test_failure_partway_leaves_no_rows_or_files(self):
        original = SeedCommand.attach_image
        calls = []

        def fail_on_third(command, *args):
            calls.append(1)
            if len(calls) == 3:
                raise RuntimeError("boom")
            return original(command, *args)

        with mock.patch.object(SeedCommand, "attach_image", fail_on_third):
            with self.assertRaises(RuntimeError):
                self.run_seed("--users", "3")
        self.assertFalse(self.seeded().exists())
        self.assertEqual(self.image_files(), [])

    def test_failed_reseed_keeps_the_old_data_and_files(self):
        self.run_seed("--users", "3")
        before = sorted(self.image_files())
        with mock.patch.object(
            SeedCommand, "seed_carts", side_effect=RuntimeError("boom")
        ):
            with self.assertRaises(RuntimeError):
                self.run_seed("--users", "3", "--flush")
        self.assertEqual(self.seeded().count(), 3)
        self.assertEqual(sorted(self.image_files()), before)

    def test_cart_items_never_come_from_the_buyers_own_listings(self):
        buyer, seller = make_user("buyer"), make_user("seller")
        mine = Listing.objects.create(user=buyer, title="Mine", price=1)
        theirs = Listing.objects.create(user=seller, title="Theirs", price=1)
        SeedCommand().seed_carts(
            random.Random(1), [(buyer, "full"), (seller, "full")], [mine, theirs]
        )
        titles = Cart.objects.filter(user_id=buyer).values_list("cart_item", flat=True)
        self.assertEqual(list(titles), ["Theirs"])

    def test_catalog_fits_the_models(self):
        self.assertEqual(len(seed_data.LONGEST_BIO), 400)
        for bio in seed_data.BIOS:
            self.assertLessEqual(len(bio), 400)
        cart_title_limit = Cart._meta.get_field("cart_item").max_length
        for category, _label, title, price, description in seed_data.LISTINGS:
            self.assertIn(category, seed_data.CATEGORY_COLORS)
            self.assertLessEqual(len(title), cart_title_limit)
            self.assertLessEqual(len(description), 250)
            self.assertIsInstance(price, int)

    def test_catalog_details_match_the_catalog_and_models(self):
        labels = [part[1] for part in seed_data.LISTINGS]
        self.assertEqual(len(labels), len(set(labels)))
        self.assertEqual(set(labels), set(seed_data.LISTING_DETAILS))
        for category, fits in seed_data.LISTING_DETAILS.values():
            self.assertIn(category, Category.values)
            self.assertIn(fits, Fits.values)

    def test_brand_map_matches_the_catalog_and_starting_list(self):
        labels = {part[1] for part in seed_data.LISTINGS}
        self.assertLessEqual(set(seed_data.LISTING_BRANDS), labels)
        names = set(seed_data.LISTING_BRANDS.values())
        self.assertEqual(Brand.objects.filter(name__in=names).count(), len(names))

    def test_most_listings_get_a_brand_and_some_stay_unbranded(self):
        self.run_seed("--users", "25")
        listings = Listing.objects.filter(user__in=self.seeded())
        share = listings.filter(brand=None).count() / listings.count()
        self.assertGreater(share, 0.10)
        self.assertLess(share, 0.45)

    def test_pending_brands_are_seeded_and_replaced_by_flush(self):
        self.run_seed("--users", "25")
        def pending():
            return Brand.objects.filter(is_approved=False)

        self.assertCountEqual(
            pending().values_list("name", flat=True), seed_data.PENDING_BRANDS
        )
        for brand in pending():
            self.assertTrue(brand.listings.exists())
            self.assertIsNotNone(brand.created_by)
        self.assertTrue(
            Listing.objects.filter(
                username="seed_demo", brand__is_approved=False
            ).exists()
        )
        self.run_seed("--users", "25", "--flush")
        self.assertEqual(pending().count(), len(seed_data.PENDING_BRANDS))
        self.run_seed("--flush-only")
        self.assertFalse(pending().exists())
        self.assertTrue(Brand.objects.filter(name="Saleen").exists())

    def test_flush_keeps_a_pending_brand_a_real_listing_uses(self):
        self.run_seed("--users", "25")
        brand = Brand.objects.get(name=seed_data.PENDING_BRANDS[0])
        real = make_user("alice")
        Listing.objects.create(user=real, title="Mine", price=1, brand=brand)
        self.run_seed("--flush-only")
        self.assertTrue(Brand.objects.filter(pk=brand.pk).exists())

    def test_listing_values_are_valid_or_not_set(self):
        self.run_seed("--users", "25")
        listings = Listing.objects.filter(user__in=self.seeded())
        self.assertTrue(listings.exclude(category="").exists())
        self.assertTrue(listings.filter(category="", fits="").exists())
        self.assertFalse(listings.filter(category="").exclude(fits="").exists())
        for listing in listings.select_related("user"):
            listing.full_clean()

    def test_listing_dates_are_believable(self):
        self.run_seed("--users", "25")
        listings = Listing.objects.filter(user__in=self.seeded()).select_related("user")
        bumped = 0
        for listing in listings.exclude(created_at=None):
            self.assertGreaterEqual(listing.created_at, listing.user.date_joined)
            self.assertLessEqual(listing.created_at, listing.bumped_at)
            bumped += listing.bumped_at > listing.created_at
        self.assertEqual(bumped, seed_data.BUMPED_LISTINGS)
        self.assertTrue(listings.filter(created_at=None).exists())

    def test_demo_user_shows_every_listing_state(self):
        self.assertEqual(len(seed_data.DEMO_LISTING_AGES), seed_data.DEMO_LISTINGS)
        self.run_seed("--users", "25")
        listings = Listing.objects.filter(user__username="seed_demo")
        no_date = listings.get(created_at=None)
        self.assertEqual((no_date.category, no_date.fits), ("", ""))
        self.assertEqual(listings.filter(category="").count(), 1)
        stale_before = timezone.now() - timedelta(days=60)
        self.assertEqual(listings.filter(created_at__lte=stale_before).count(), 2)

    def test_long_prices_get_the_longest_condition(self):
        self.run_seed("--users", "25")
        long_prices = Listing.objects.filter(
            user__in=self.seeded(), price__gte=seed_data.LONG_PRICE_FROM
        )
        self.assertTrue(long_prices.exists())
        self.assertFalse(
            long_prices.exclude(condition=seed_data.LONG_PRICE_CONDITION).exists()
        )

    def test_ordinary_prices_stay_under_the_cap(self):
        self.run_seed("--users", "25")
        catalog_prices = {part[2]: part[3] for part in seed_data.LISTINGS}
        for listing in Listing.objects.filter(user__in=self.seeded()):
            cap = max(seed_data.MAX_LISTING_PRICE, catalog_prices[listing.title])
            self.assertLessEqual(listing.price, cap)


class ListingPaginationTests(APITestCase):
    def make_listings(self, count, seller=None):
        seller = seller or make_user("seller", state="SC")
        for number in range(count):
            Listing.objects.create(
                user=seller, username=seller.username, title=str(number), price=number
            )
        return seller

    def test_list_is_paginated_at_24_by_default(self):
        self.make_listings(25)
        response = self.client.get("/listing/")
        self.assertEqual(set(response.data), {"count", "next", "previous", "results"})
        self.assertEqual(response.data["count"], 25)
        self.assertEqual(len(response.data["results"]), 24)
        self.assertIsNotNone(response.data["next"])
        self.assertIsNone(response.data["previous"])

    def test_page_size_can_be_chosen_up_to_the_limit(self):
        self.make_listings(101)
        small = self.client.get("/listing/", {"page_size": 3})
        self.assertEqual(len(small.data["results"]), 3)
        huge = self.client.get("/listing/", {"page_size": 100000})
        self.assertEqual(len(huge.data["results"]), 100)

    def test_pages_cover_every_listing_once(self):
        self.make_listings(5)
        seen = []
        for page in (1, 2, 3):
            response = self.client.get("/listing/", {"page_size": 2, "page": page})
            seen += [listing["id"] for listing in response.data["results"]]
        self.assertEqual(len(seen), 5)
        self.assertEqual(len(set(seen)), 5)

    def test_listing_dates_tie_break_by_id(self):
        seller = self.make_listings(3)
        same_time = timezone.now()
        Listing.objects.filter(user=seller).update(bumped_at=same_time)
        ids = [listing["id"] for listing in self.client.get("/listing/").data["results"]]
        self.assertEqual(ids, sorted(ids, reverse=True))

    def test_detail_is_not_paginated(self):
        seller = self.make_listings(1)
        listing = Listing.objects.get(user=seller)
        response = self.client.get(f"/listing/{listing.id}/")
        self.assertEqual(response.data["id"], listing.id)
        self.assertNotIn("results", response.data)

    def test_other_endpoints_keep_their_shape(self):
        user = make_user("buyer")
        Cart.objects.create(user_id=user, cart_item="Hood", price=1)
        self.client.force_authenticate(user)
        response = self.client.get("/cart/")
        self.assertIsInstance(response.data, list)

    def test_query_count_does_not_grow_with_listings(self):
        # An N+1 would add queries for every listing on the page.
        self.make_listings(2)
        with CaptureQueriesContext(connection) as few:
            self.client.get("/listing/")
        other = make_user("other", state="GA")
        self.make_listings(20, seller=other)
        with CaptureQueriesContext(connection) as many:
            self.client.get("/listing/")
        self.assertEqual(len(few), len(many))

    def test_owner_dates_survive_pagination_for_their_listings_only(self):
        mine = make_user("mine")
        theirs = make_user("theirs")
        self.make_listings(1, seller=mine)
        self.make_listings(1, seller=theirs)
        self.client.force_authenticate(mine)
        results = self.client.get("/listing/").data["results"]
        by_owner = {listing["username"]: listing for listing in results}
        self.assertIn("created_at", by_owner["mine"])
        self.assertNotIn("created_at", by_owner["theirs"])


class ListingFilterTests(APITestCase):
    def setUp(self):
        self.sc_seller = make_user("sc_seller", state="SC")
        self.ga_seller = make_user("ga_seller", state="GA")
        self.hood = self.listing(
            "Cobra R hood", 400, category="exterior", fits="aero", condition="new",
            description="Fiberglass with pins",
        )
        self.bezels = self.listing(
            "Headlight bezels", 60, category="exterior", fits="four_eye",
            condition="fair", description="Faded paint",
        )
        self.t5 = self.listing(
            "T-5 transmission", 850, category="drivetrain", fits="all",
            condition="good", description="Shifts clean", seller=self.ga_seller,
        )
        self.not_set = self.listing(
            "Mystery part", 25, condition="great", description="No idea",
            seller=self.ga_seller,
        )

    def listing(self, title, price, seller=None, **fields):
        seller = seller or self.sc_seller
        return Listing.objects.create(
            user=seller, username=seller.username, title=title, price=price, **fields
        )

    def ids(self, query):
        response = self.client.get(f"/listing/?{query}")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        return [listing["id"] for listing in response.data["results"]]

    def assert_finds(self, query, *listings):
        self.assertCountEqual(self.ids(query), [listing.id for listing in listings])

    def test_keyword_matches_title_and_description_in_any_case(self):
        self.assert_finds("q=HOOD", self.hood)
        self.assert_finds("q=shifts", self.t5)

    def test_keyword_needs_every_word_in_any_order(self):
        self.assert_finds("q=pins+hood", self.hood)
        self.assert_finds("q=hood+shifts")

    def test_price_range_is_inclusive(self):
        self.assert_finds("min_price=400", self.hood, self.t5)
        self.assert_finds("max_price=60", self.bezels, self.not_set)
        self.assert_finds("min_price=60&max_price=400", self.hood, self.bezels)

    def test_condition_is_repeatable(self):
        self.assert_finds("condition=new", self.hood)
        self.assert_finds("condition=new&condition=fair", self.hood, self.bezels)

    def test_category_is_repeatable(self):
        self.assert_finds("category=drivetrain", self.t5)
        self.assert_finds(
            "category=exterior&category=drivetrain", self.hood, self.bezels, self.t5
        )

    def test_fits_includes_parts_that_fit_every_fox_body(self):
        self.assert_finds("fits=aero", self.hood, self.t5)
        self.assert_finds("fits=four_eye", self.bezels, self.t5)

    def test_fits_all_only_finds_all(self):
        self.assert_finds("fits=all", self.t5)

    def test_state_filters_by_the_sellers_profile(self):
        self.assert_finds("state=SC", self.hood, self.bezels)
        self.assert_finds("state=GA", self.t5, self.not_set)

    def test_user_returns_only_that_sellers_listings(self):
        self.assert_finds(f"user={self.ga_seller.id}", self.t5, self.not_set)

    def test_filters_combine(self):
        self.assert_finds("category=exterior&fits=aero&state=SC", self.hood)
        self.assert_finds("category=exterior&fits=aero&state=GA")
        self.assert_finds("q=t-5&fits=aero&max_price=900", self.t5)

    def test_default_order_follows_bumped_at_not_age(self):
        # An older listing with a later bumped_at comes first, which is what a
        # future paid bump will do.
        self.assertEqual(self.ids("")[0], self.not_set.id)
        Listing.objects.filter(pk=self.hood.pk).update(
            bumped_at=timezone.now() + timedelta(minutes=1)
        )
        self.assertEqual(self.ids("")[0], self.hood.id)
        self.assertEqual(self.ids("ordering=-listed")[0], self.hood.id)
        self.assertEqual(self.ids("ordering=listed")[-1], self.hood.id)

    def test_ordering_by_price_both_ways(self):
        by_price = [self.not_set.id, self.bezels.id, self.hood.id, self.t5.id]
        self.assertEqual(self.ids("ordering=price"), by_price)
        self.assertEqual(self.ids("ordering=-price"), by_price[::-1])

    def test_equal_prices_tie_break_by_newest_id(self):
        first = self.listing("Same A", 5)
        second = self.listing("Same B", 5)
        ids = self.ids("ordering=price")[:2]
        self.assertEqual(ids, [second.id, first.id])

    def test_private_and_internal_orderings_are_rejected(self):
        for field in ("created_at", "-created_at", "bumped_at", "username"):
            with self.subTest(field=field):
                response = self.client.get("/listing/", {"ordering": field})
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("ordering", response.data)

    def test_invalid_values_get_a_readable_400(self):
        cases = {
            "max_price": "abc",
            "min_price": "1.5",
            "category": "tires",
            "condition": "used",
            "fits": "mustang",
            "state": "ZZ",
            "user": "abc",
        }
        for param, value in cases.items():
            with self.subTest(param=param):
                response = self.client.get("/listing/", {param: value})
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn(param, response.data)

    def test_page_past_the_end_is_a_404(self):
        # PR 3's /browse page relies on this to fall back to page 1.
        response = self.client.get("/listing/", {"page": 99})
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class BrandAdminTests(TestCase):
    URL = "/admin/backend_app/brand/"

    def setUp(self):
        self.admin_user = User.objects.create_superuser(
            "boss", "boss@example.com", PASSWORD
        )
        self.client.force_login(self.admin_user)
        self.keep = Brand.objects.create(name="Test Maximum")
        self.dupe = Brand.objects.create(name="Test Max", is_approved=False)
        self.other_dupe = Brand.objects.create(name="Test MM", is_approved=False)
        seller = make_user("seller")
        self.listing = Listing.objects.create(
            user=seller, title="K-member", price=1, brand=self.dupe
        )

    def merge(self, selected, **extra):
        return self.client.post(
            self.URL,
            {
                "action": "merge_brands",
                "_selected_action": [brand.pk for brand in selected],
                **extra,
            },
            follow=True,
        )

    def test_list_page_shows_listing_counts(self):
        response = self.client.get(self.URL, {"q": "Test Max"})
        self.assertEqual(response.status_code, 200)
        counts = {b.name: b.listing_count for b in response.context["cl"].result_list}
        self.assertEqual(counts["Test Max"], 1)
        self.assertEqual(counts["Test Maximum"], 0)

    def test_approve_action(self):
        self.client.post(
            self.URL,
            {"action": "approve_brands", "_selected_action": [self.dupe.pk]},
        )
        self.dupe.refresh_from_db()
        self.other_dupe.refresh_from_db()
        self.assertTrue(self.dupe.is_approved)
        self.assertFalse(self.other_dupe.is_approved)

    def test_merge_first_shows_a_page_and_changes_nothing(self):
        response = self.merge([self.dupe, self.other_dupe])
        self.assertContains(response, "Brand to keep")
        self.assertTrue(Brand.objects.filter(pk=self.dupe.pk).exists())
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.brand, self.dupe)

    def test_merge_moves_listings_and_deletes_the_others(self):
        response = self.merge(
            [self.dupe, self.other_dupe], apply="1", keep=self.keep.pk
        )
        self.assertContains(response, "Merged 2 brand(s) into Test Maximum")
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.brand, self.keep)
        self.assertFalse(
            Brand.objects.filter(pk__in=[self.dupe.pk, self.other_dupe.pk]).exists()
        )

    def test_merge_can_keep_one_of_the_selected_brands(self):
        self.merge([self.keep, self.dupe], apply="1", keep=self.keep.pk)
        self.assertTrue(Brand.objects.filter(pk=self.keep.pk).exists())
        self.assertFalse(Brand.objects.filter(pk=self.dupe.pk).exists())

    def test_merge_with_only_the_kept_brand_does_nothing(self):
        response = self.merge([self.keep], apply="1", keep=self.keep.pk)
        self.assertContains(response, "Nothing to merge")
        self.assertTrue(Brand.objects.filter(pk=self.keep.pk).exists())

    def test_merge_without_choosing_a_brand_keeps_everything(self):
        response = self.merge([self.dupe], apply="1")
        self.assertContains(response, "Brand to keep")
        self.assertTrue(Brand.objects.filter(pk=self.dupe.pk).exists())

    def test_merging_into_a_pending_brand_warns(self):
        response = self.merge([self.dupe], apply="1", keep=self.other_dupe.pk)
        self.assertContains(response, "is still pending")

    def test_failed_merge_leaves_everything_alone(self):
        with mock.patch(
            "django.db.models.query.QuerySet.delete", side_effect=RuntimeError("boom")
        ):
            with self.assertRaises(RuntimeError):
                self.merge([self.dupe], apply="1", keep=self.keep.pk)
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.brand, self.dupe)

    def test_listing_admin_pages_load(self):
        for url in (
            "/admin/backend_app/listing/",
            f"/admin/backend_app/listing/{self.listing.pk}/change/",
            "/admin/backend_app/brand/add/",
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)


class BrandModelTests(TestCase):
    def test_names_are_unique_regardless_of_case(self):
        Brand.objects.create(name="Test Brand")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Brand.objects.create(name="TEST brand")

    def test_slugs_are_generated_and_kept_unique(self):
        self.assertEqual(Brand.objects.create(name="Test Brand").slug, "test-brand")
        self.assertEqual(Brand.objects.create(name="Test-Brand").slug, "test-brand-2")

    def test_a_brand_in_use_cannot_be_deleted(self):
        brand = Brand.objects.create(name="Test Brand")
        Listing.objects.create(title="Part", price=1, brand=brand)
        with self.assertRaises(ProtectedError):
            brand.delete()

    def test_starting_list_is_seeded_and_approved(self):
        for name in ("Trick Flow", "B&M", "Canton", "Pro-M"):
            self.assertTrue(Brand.objects.get(name=name).is_approved)


class BrandApiTests(APITestCase):
    def setUp(self):
        self.seller = make_user("seller", state="SC")
        self.approved = Brand.objects.create(name="Test Approved")
        self.pending = Brand.objects.create(name="Test Pending", is_approved=False)

    def listing(self, title="Part", **fields):
        fields.setdefault("user", self.seller)
        fields.setdefault("username", fields["user"].username)
        fields.setdefault("description", "Used")
        return Listing.objects.create(title=title, price=1, **fields)

    def suggest(self, name, user=None):
        self.client.force_authenticate(user or self.seller)
        return self.client.post("/brands/suggest/", {"name": name}, format="json")

    def test_list_is_public_sorted_and_approved_only(self):
        response = self.client.get("/brands/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, list)
        names = [brand["name"] for brand in response.data]
        in_order = ["Aeromotive", "Baer", "Motorcraft", "MSD", "Saleen", "Wilwood"]
        positions = [names.index(name) for name in in_order]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("Test Approved", names)
        self.assertNotIn("Test Pending", names)

    def test_list_counts_listings(self):
        self.listing(brand=self.approved)
        self.listing(brand=self.approved)
        rows = {brand["slug"]: brand for brand in self.client.get("/brands/").data}
        self.assertEqual(rows["test-approved"]["listing_count"], 2)
        self.assertEqual(rows["saleen"]["listing_count"], 0)

    def test_list_is_read_only(self):
        self.client.force_authenticate(self.seller)
        response = self.client.post("/brands/", {"name": "Nope"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

    def test_suggesting_needs_a_login(self):
        response = self.client.post("/brands/suggest/", {"name": "Nope"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_suggestion_creates_a_pending_brand(self):
        response = self.suggest("New Parts Co")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["slug"], "new-parts-co")
        self.assertFalse(response.data["is_approved"])
        brand = Brand.objects.get(slug="new-parts-co")
        self.assertEqual(brand.created_by, self.seller)
        names = [row["name"] for row in self.client.get("/brands/").data]
        self.assertNotIn("New Parts Co", names)

    def test_suggesting_an_existing_name_returns_it(self):
        before = Brand.objects.count()
        response = self.suggest("  saLEEn  ")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["name"], "Saleen")
        self.assertEqual(Brand.objects.count(), before)

    def test_suggestion_collapses_extra_spaces(self):
        before = Brand.objects.count()
        response = self.suggest("Trick    Flow")
        self.assertEqual(response.data["name"], "Trick Flow")
        self.assertEqual(Brand.objects.count(), before)

    def test_suggestion_rejects_blank_and_long_names(self):
        for name in ("   ", "x" * 61):
            with self.subTest(name=name):
                response = self.suggest(name)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("name", response.data)

    def test_pending_suggestions_are_capped_per_user(self):
        for number in range(MAX_PENDING_BRANDS_PER_USER):
            self.assertEqual(self.suggest(f"New Co {number}").status_code, 201)
        response = self.suggest("One Too Many")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("name", response.data)
        # Existing names and other people are unaffected.
        self.assertEqual(self.suggest("Saleen").status_code, 200)
        self.assertEqual(self.suggest("Other Co", make_user("other")).status_code, 201)

    def test_approving_frees_up_the_cap(self):
        for number in range(MAX_PENDING_BRANDS_PER_USER):
            self.suggest(f"New Co {number}")
        Brand.objects.filter(created_by=self.seller).update(is_approved=True)
        self.assertEqual(self.suggest("One More").status_code, 201)

    def valid_listing(self, **overrides):
        return {
            "title": "T-5", "price": 500, "description": "Good",
            "category": "drivetrain", "fits": "all", **overrides,
        }

    def test_listing_can_be_created_with_or_without_a_brand(self):
        self.client.force_authenticate(self.seller)
        branded = self.client.post(
            "/listing/", self.valid_listing(brand="test-approved"), format="multipart"
        )
        self.assertEqual(branded.status_code, status.HTTP_201_CREATED)
        self.assertEqual(branded.data["brand"], "test-approved")
        self.assertEqual(branded.data["brand_name"], "Test Approved")
        plain = self.client.post("/listing/", self.valid_listing(), format="multipart")
        self.assertEqual(plain.status_code, status.HTTP_201_CREATED)
        self.assertIsNone(plain.data["brand"])
        self.assertIsNone(plain.data["brand_name"])

    def test_listing_can_use_a_pending_brand_and_shows_it(self):
        self.client.force_authenticate(self.seller)
        response = self.client.post(
            "/listing/", self.valid_listing(brand="test-pending"), format="multipart"
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.client.force_authenticate(None)
        body = self.client.get(f"/listing/{response.data['id']}/").data
        self.assertEqual(body["brand_name"], "Test Pending")

    def test_unknown_brand_gets_a_readable_400(self):
        self.client.force_authenticate(self.seller)
        response = self.client.post(
            "/listing/", self.valid_listing(brand="nope"), format="multipart"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["brand"], ["Choose a brand from the list."])

    def test_blank_brand_clears_it(self):
        listing = self.listing(brand=self.approved, category="engine", fits="all")
        self.client.force_authenticate(self.seller)
        response = self.client.patch(
            f"/listing/{listing.id}/", {"brand": ""}, format="multipart"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        listing.refresh_from_db()
        self.assertIsNone(listing.brand)

    def test_brand_filter_is_repeatable(self):
        other = Brand.objects.create(name="Test Other")
        one = self.listing(brand=self.approved)
        two = self.listing(brand=other)
        self.listing()
        def ids(query):
            return {row["id"] for row in self.client.get(f"/listing/?{query}").data["results"]}
        self.assertEqual(ids("brand=test-approved"), {one.id})
        self.assertEqual(ids("brand=test-approved&brand=test-other"), {one.id, two.id})

    def test_brand_filter_combines_with_fits(self):
        aero = self.listing(brand=self.approved, fits="aero")
        fits_all = self.listing(brand=self.approved, fits="all")
        self.listing(brand=self.approved, fits="four_eye")
        self.listing(fits="aero")
        rows = self.client.get("/listing/?brand=test-approved&fits=aero").data["results"]
        self.assertEqual({row["id"] for row in rows}, {aero.id, fits_all.id})

    def test_brand_filter_rejects_pending_and_unknown_slugs(self):
        self.listing(brand=self.pending)
        for slug in ("test-pending", "nope"):
            with self.subTest(slug=slug):
                response = self.client.get("/listing/", {"brand": slug})
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("brand", response.data)

    def test_keyword_finds_brand_names(self):
        branded = self.listing(title="Rear wing", brand=self.approved)
        self.listing(title="Rear wing")
        rows = self.client.get("/listing/", {"q": "approved"}).data["results"]
        self.assertEqual([row["id"] for row in rows], [branded.id])
        # An unbranded listing still matches on its own text.
        rows = self.client.get("/listing/", {"q": "rear"}).data["results"]
        self.assertEqual(len(rows), 2)

    def test_brand_does_not_add_a_query_per_listing(self):
        self.listing(brand=self.approved)
        with CaptureQueriesContext(connection) as few:
            self.client.get("/listing/")
        for number in range(10):
            self.listing(brand=Brand.objects.create(name=f"Test Many {number}"))
        with CaptureQueriesContext(connection) as many:
            self.client.get("/listing/")
        self.assertEqual(len(few), len(many))


class ListingFieldsMigrationTests(TransactionTestCase):
    """Listings from before these fields existed, on their way through 0036."""

    BEFORE = [("backend_app", "0034_profile_signup_digest_sent_at")]
    AFTER = [("backend_app", "0036_listing_created_at_listing_bumped_at")]

    def migrate(self, target):
        MigrationExecutor(connection).migrate(target)
        return MigrationExecutor(connection).loader.project_state(target).apps

    def migrate_to_latest(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_existing_listings_stay_not_set_with_no_invented_date(self):
        # Leave the schema current for whatever test runs next.
        self.addCleanup(self.migrate_to_latest)
        old_apps = self.migrate(self.BEFORE)
        OldListing = old_apps.get_model("backend_app", "Listing")
        # A description too: 0039 makes it NOT NULL, and the cleanup migrates
        # these rows through it.
        ids = [
            OldListing.objects.create(title=str(n), price=n, description="Used").id
            for n in range(3)
        ]

        new_apps = self.migrate(self.AFTER)
        NewListing = new_apps.get_model("backend_app", "Listing")
        listings = list(NewListing.objects.filter(id__in=ids).order_by("id"))

        for listing in listings:
            self.assertEqual(listing.category, "")
            self.assertEqual(listing.fits, "")
            self.assertIsNone(listing.created_at)
        # Distinct and in id order, so sorting by Newest is stable.
        bumped = [listing.bumped_at for listing in listings]
        self.assertEqual(bumped, sorted(set(bumped)))


class LogoutTests(APITestCase):
    """Logout blacklists the refresh token even when the access token is dead."""

    def setUp(self):
        from rest_framework_simplejwt.tokens import RefreshToken

        self.user = make_user("leaving")
        self.refresh = RefreshToken.for_user(self.user)
        self.access = self.refresh.access_token

    def logout(self, authorization=None, body=None):
        if authorization:
            self.client.credentials(HTTP_AUTHORIZATION=authorization)
        if body is None:
            body = {"refresh_token": str(self.refresh)}
        return self.client.post("/logout/", body, format="json")

    def assert_refresh_is_dead(self):
        self.client.credentials()
        response = self.client.post(
            "/token/refresh/", {"refresh": str(self.refresh)}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_valid_access_token_blacklists_refresh(self):
        response = self.logout(f"Bearer {self.access}")
        self.assertEqual(response.status_code, status.HTTP_205_RESET_CONTENT)
        self.assert_refresh_is_dead()

    def test_expired_access_token_still_blacklists_refresh(self):
        # The access token lives 30 minutes; a tab left open longer sends a
        # dead one with the logout.
        self.access.set_exp(lifetime=-timedelta(minutes=1))
        response = self.logout(f"Bearer {self.access}")
        self.assertEqual(response.status_code, status.HTTP_205_RESET_CONTENT)
        self.assert_refresh_is_dead()

    def test_garbled_access_token_still_blacklists_refresh(self):
        response = self.logout("Bearer not-a-real-token")
        self.assertEqual(response.status_code, status.HTTP_205_RESET_CONTENT)
        self.assert_refresh_is_dead()

    def test_refresh_token_alone_is_enough(self):
        response = self.logout()
        self.assertEqual(response.status_code, status.HTTP_205_RESET_CONTENT)
        self.assert_refresh_is_dead()

    def test_missing_or_bad_refresh_token_is_a_400(self):
        for body in ({}, {"refresh_token": "garbage"}, {"refresh_token": str(self.access)}):
            with self.subTest(body=body):
                response = self.logout(body=body)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_logging_out_twice_is_a_400(self):
        self.logout()
        response = self.logout()
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class SecretKeySettingsTests(SimpleTestCase):
    """settings.py refuses a missing or placeholder SECRET_KEY outside DEBUG.

    Settings load once per process, so each case starts its own manage.py.
    An empty string counts as set for django-environ, so backend/.env can't
    fill in the real local key behind these.
    """

    def check(self, **env):
        import subprocess
        import sys

        result = subprocess.run(
            [sys.executable, "manage.py", "check"],
            cwd=Path(__file__).resolve().parent.parent,
            env={**os.environ, **env},
            capture_output=True,
            text=True,
            timeout=60,
        )
        return result.returncode, result.stdout + result.stderr

    def test_missing_key_without_debug_refuses_to_start(self):
        code, output = self.check(DEBUG="false", SECRET_KEY="")
        self.assertNotEqual(code, 0)
        self.assertIn("SECRET_KEY is missing or a placeholder", output)

    def test_placeholder_keys_without_debug_refuse_to_start(self):
        for placeholder in ("your secret key", "<generate-a-random-string>"):
            with self.subTest(placeholder=placeholder):
                code, output = self.check(DEBUG="false", SECRET_KEY=placeholder)
                self.assertNotEqual(code, 0)
                self.assertIn("SECRET_KEY is missing or a placeholder", output)

    def test_real_key_without_debug_starts(self):
        code, output = self.check(DEBUG="false", SECRET_KEY="x" * 50)
        self.assertEqual(code, 0, output)

    def test_missing_key_with_debug_uses_a_local_key(self):
        code, output = self.check(DEBUG="true", SECRET_KEY="")
        self.assertEqual(code, 0, output)


class LoginThrottleTests(APITestCase):
    """token/ allows 20 attempts an hour per IP, right or wrong."""

    def setUp(self):
        # Throttle counters live in the cache, which outlasts each test.
        cache.clear()
        self.user = make_user("driver")
        self.user.set_password("right-pass-123")
        self.user.save()

    def login(self, password="wrong", ip="203.0.113.7"):
        # NUM_PROXIES=1, so DRF keys the throttle on X-Forwarded-For, as it
        # does behind Railway's proxy.
        return self.client.post(
            "/token/",
            {"username": "driver", "password": password},
            format="json",
            HTTP_X_FORWARDED_FOR=ip,
        )

    def test_twenty_attempts_then_429_even_with_the_right_password(self):
        for _ in range(19):
            self.assertEqual(self.login().status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.login("right-pass-123").status_code, status.HTTP_200_OK)

        response = self.login("right-pass-123")
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertRegex(
            response.data["detail"],
            r"^Too many login attempts\. Please wait \d+ minutes? and try again\.$",
        )
        self.assertIn("Retry-After", response)

    def test_other_ips_are_not_affected(self):
        for _ in range(20):
            self.login()
        self.assertEqual(
            self.login(ip="203.0.113.7").status_code,
            status.HTTP_429_TOO_MANY_REQUESTS,
        )
        self.assertEqual(
            self.login("right-pass-123", ip="198.51.100.9").status_code,
            status.HTTP_200_OK,
        )

    def test_refresh_and_registration_have_their_own_limits(self):
        for _ in range(20):
            self.login()
        response = self.client.post(
            "/token/refresh/",
            {"refresh": str(RefreshToken.for_user(self.user))},
            format="json",
            HTTP_X_FORWARDED_FOR="203.0.113.7",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)


class HealthCheckTests(TestCase):
    """/health/ is what Railway polls before and after a deploy goes live."""

    def test_ok_with_railways_host_header(self):
        response = self.client.get("/health/", HTTP_HOST="healthcheck.railway.app")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})
        self.assertIn("no-store", response["Cache-Control"])

    def test_unknown_hosts_are_still_refused(self):
        response = self.client.get("/health/", HTTP_HOST="evil.example")
        self.assertEqual(response.status_code, 400)

    def test_a_bad_token_does_not_matter(self):
        response = self.client.get(
            "/health/", HTTP_AUTHORIZATION="Bearer not-a-real-token"
        )
        self.assertEqual(response.status_code, 200)

    def test_database_down_is_a_503_without_details(self):
        with mock.patch(
            "backend_app.views.connection.cursor",
            side_effect=RuntimeError("could not connect to db.internal:5432"),
        ), self.assertLogs("backend_app.views", level="ERROR"):
            response = self.client.get("/health/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "error", "database": "unavailable"})
        self.assertNotIn("db.internal", response.content.decode())

    def test_only_reads(self):
        self.assertEqual(self.client.head("/health/").status_code, 200)
        self.assertEqual(self.client.post("/health/").status_code, 405)
