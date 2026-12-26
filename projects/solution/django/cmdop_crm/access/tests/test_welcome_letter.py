"""The first letter tells how the sign-in works and greets nobody by a generated name."""
from types import SimpleNamespace
from unittest import skipUnless

from django.apps import apps
from django.template.loader import render_to_string
from django.test import SimpleTestCase


@skipUnless(apps.is_installed("cmdop_crm.access"), "the letter belongs to the access app")
class WelcomeLetterTests(SimpleTestCase):
    def test_both_parts_name_the_app_the_backup_codes_and_the_address(self):
        for name, greeting in (("", "Hello,"), ("Avery & Co", "Hello Avery")):
            user = SimpleNamespace(email="avery@example.invalid", username="purringd98", get_full_name=lambda name=name: name)
            facts = {"site_name": "Example CRM", "user": user, "button_url": "https://crm.example.com"}
            for part in ("txt", "html"):
                with self.subTest(name=name, part=part):
                    letter = render_to_string(f"emails/welcome.{part}", facts)
                    for words in (greeting, "authenticator app", "backup codes", "https://crm.example.com", "Example CRM"):
                        self.assertIn(words, letter)
                    self.assertNotIn("purringd98", letter)
