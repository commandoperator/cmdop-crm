"""The production effect admission. A pin per role read at start, a record per role read at every effect, one lock."""
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
from uuid import uuid4

from django.test import SimpleTestCase

from cmdop_crm.communications.effect_admission import EffectUnavailable, _read, check_dispatch_lock, open_dispatch_lock
from cmdop_crm.communications.effect_admission_config import effect_admission_from_file


class EffectPins(SimpleTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.folder = self.base / "admission"
        self.folder.mkdir(mode=0o700)
        lock = self.folder / "dispatch.lock"
        os.close(os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        info = os.stat(lock)
        self.pin = dict(schema="crm.mail.effect-pin.v1", role="web", installation=str(uuid4()), generation=str(uuid4()), stage="production",
                        database="crm", database_oid=16384, user="demo_web", host="db", port="5432", recovery_sha256="0" * 63 + "1",
                        owner_uid=os.geteuid(), lock_device=info.st_dev, lock_inode=info.st_ino)

    def target(self, role):
        return dict(NAME="crm", USER=f"demo_{role}", HOST="db", PORT=5432)

    def load(self, role="web", *, raw=None, digest=None, target=None, mode=0o600, **changes):
        path = self.base / f"pin-{uuid4()}"
        text = raw if raw is not None else json.dumps({**self.pin, "role": role, "user": f"demo_{role}", **changes})
        path.write_text(text)
        path.chmod(mode)
        return effect_admission_from_file(path, role=role, sha256=digest or sha256(text.encode()).hexdigest(),
                                          target=target or self.target(role), directory=self.folder)

    def record(self, config, **changes):
        config.record_path.write_text(json.dumps({**config.record(), **changes}))
        config.record_path.chmod(0o600)

    def closed(self, *configs):
        for config in configs:
            with self.assertRaises(EffectUnavailable):
                _read(config)

    def test_no_pin_is_closed_and_starts(self):
        self.assertIsNone(effect_admission_from_file(self.base / "absent", role="web", sha256="", target=self.target("web")))

    def test_a_pin_names_its_own_record_and_the_shared_lock(self):
        web, send = self.load("web"), self.load("send")
        self.assertEqual((web.record_path.name, send.record_path.name), ("web.json", "send.json"))
        for config in (web, send):
            self.record(config)
        for config in (web, send):
            self.assertEqual(_read(config)[0]["user"], config.user)
            with open_dispatch_lock(config) as fd:
                check_dispatch_lock(config, fd)

    def test_a_pin_that_is_not_exactly_right_does_not_start(self):
        good = json.dumps(self.pin)
        cases = {
            "not the file of the plan": dict(digest="a" * 64), "no digest in the plan": dict(digest=" "),
            "not JSON": dict(raw="{"), "a repeated key": dict(raw=good[:-1] + ', "role": "web"}'),
            "one field more": dict(extra=1), "another schema": dict(schema="crm.mail.effect-admission.v2"),
            "the other role's pin": dict(raw=json.dumps({**self.pin, "role": "send", "user": "demo_send"})),
            "the other role's user": dict(user="demo_send"), "another database": dict(database="other"),
            "another process's database user": dict(target=self.target("send")), "readable by others": dict(mode=0o644),
            "no generation": dict(generation="0" * 8 + "-0000-0000-0000-" + "0" * 12), "an unknown stage": dict(stage="live"),
        }
        for name, change in cases.items():
            with self.subTest(name), self.assertRaisesMessage(ValueError, "Invalid effect admission pin."):
                self.load(**change)
        with self.assertRaisesMessage(ValueError, "Unknown effect role."):
            effect_admission_from_file(self.base / "x", role="mail", sha256="", target=self.target("web"))

    def test_both_sides_open_together_or_not_at_all(self):
        web, send = self.load("web"), self.load("send")
        self.closed(web, send)
        self.record(web)
        self.closed(web, send)
        for change in (dict(generation=str(uuid4())), dict(state="held"), dict(installation=str(uuid4())), dict(lock_inode=1), dict(user=web.user)):
            with self.subTest(change):
                self.record(send, **change)
                self.closed(web, send)
        self.record(send)
        _read(web), _read(send)
        self.record(web, state="held")
        self.record(send, state="held")
        self.closed(web, send)
        self.assertEqual(_read(web, allow_held=True)[0]["state"], "held")

    def test_only_three_names_are_records(self):
        with self.assertRaises(EffectUnavailable):
            replace(self.load("web"), record_path=self.folder / "mail.json")
