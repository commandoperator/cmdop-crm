"""The words and addresses that say nobody waits for an answer."""
from unittest import TestCase

from cmdop_crm.crm.apps.inquiry_contacts.queue import automatic


class AutomaticTests(TestCase):
    def test_no_reply_addresses_and_codes(self):
        for sender in ("no-reply@x.example", "noreply@x.example", "No.Reply@x.example", "do_not_reply@x.example", "noreply+abc@x.example",
                       "notifications@x.example", "alerts@x.example", "newsletter@x.example", "MAILER-DAEMON@x.example"):
            self.assertTrue(automatic(sender, "Hello"), sender)
        for subject in ("8304 is your Northline sign-in code", "Verification code", "Your login code", "Confirmation code: 12345", "Your one-time code"):
            self.assertTrue(automatic("team@x.example", subject), subject)

    def test_people_and_robots_that_pass_on_inquiries_stay(self):
        for sender in ("ann@x.example", "info@x.example", "robot@x.example", "sales@x.example", "marketing@x.example", "news@x.example", "updates@x.example", "promo@x.example", "support@x.example", "newsom@x.example",
                       "alerta.garcia@x.example", "", None):
            self.assertFalse(automatic(sender, "New property inquiry, 3 bedrooms"), sender)
        for subject in ("Question about order 12345, promo code", "error code 5000", "postal code 80331", "Your code: 12345", "Dress code for Friday", "Order 12345 is late", "Review my source code", "", None):
            self.assertFalse(automatic("ann@x.example", subject), subject)
