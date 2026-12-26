"""Verify command serialization using committed rows and separate PostgreSQL sessions."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from queue import Queue
from time import monotonic, sleep
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import connections, transaction
from django.test import TransactionTestCase

from django.apps import apps
from unittest import SkipTest

if not apps.is_installed("cmdop_crm.crm.apps.contacts"):
    raise SkipTest("Native directory requires its registered PostgreSQL profile.")

from cmdop_crm.access.models import Tenant
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.models import Contact, ContactProject, DirectoryCreation

from .test_directory import DirectoryFixture


@dataclass(frozen=True)
class RunningCommand:
    pid: int
    future: object


class DirectoryRaceTests(DirectoryFixture, TransactionTestCase):
    def launch(self, pool, call):
        ready = Queue(maxsize=1)

        def run():
            try:
                with connections["default"].cursor() as cursor:
                    cursor.execute("SET statement_timeout = '15s'")
                    cursor.execute("SET lock_timeout = '12s'")
                    cursor.execute("SELECT pg_backend_pid()")
                    ready.put(cursor.fetchone()[0])
                return call()
            finally:
                connections.close_all()

        future = pool.submit(run)
        return RunningCommand(ready.get(timeout=8), future)

    def wait_until_blocked(self, *commands):
        waiting_for = {worker.pid for worker in commands}
        deadline = monotonic() + 8
        with connections["default"].cursor() as cursor:
            while monotonic() < deadline:
                cursor.execute(
                    "WITH RECURSIVE waits(worker, blocker) AS ("
                    " SELECT pid, unnest(pg_blocking_pids(pid)) FROM unnest(%s::int[]) AS running(pid)"
                    " UNION SELECT worker, unnest(pg_blocking_pids(blocker)) FROM waits"
                    ") SELECT DISTINCT worker FROM waits WHERE blocker = pg_backend_pid()",
                    [list(waiting_for)],
                )
                waiting_for.difference_update(pid for pid, in cursor.fetchall())
                if not waiting_for:
                    return
                for worker in commands:
                    if worker.pid in waiting_for and worker.future.done():
                        self.fail(f"command ended before reaching its lock: {worker.future.exception()!r}")
                sleep(0.02)
        self.fail(f"commands did not wait on the held authority lock: {sorted(waiting_for)}")

    def test_two_committed_callers_recover_one_identity_and_receipt(self):
        key = uuid4()
        with ThreadPoolExecutor(max_workers=2) as pool:
            with transaction.atomic():
                Tenant.objects.select_for_update().get(pk=self.tenant.pk)
                first = self.launch(pool, lambda: self.create(key=key))
                second = self.launch(pool, lambda: self.create(key=key))
                self.wait_until_blocked(first, second)
            self.assertEqual(first.future.result(timeout=15), second.future.result(timeout=15))
        self.assertEqual((Contact.objects.count(), ContactProject.objects.count(),
                          DirectoryCreation.objects.count()), (1, 1, 1))

    def test_directory_grant_withdrawal_wins_against_inflight_create(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                Tenant.objects.select_for_update().get(pk=self.tenant.pk)
                pending = self.launch(pool, self.create)
                self.wait_until_blocked(pending)
                self.grant(self.project, read=False, create=False)
            with self.assertRaises(AccessUnavailable):
                pending.future.result(timeout=15)
        self.assertEqual((Contact.objects.count(), ContactProject.objects.count(),
                          DirectoryCreation.objects.count()), (0, 0, 0))

    def test_account_deactivation_commits_while_replay_waits_on_account_row(self):
        key = uuid4()
        self.create(key=key)
        User = get_user_model()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                User._base_manager.select_for_update().get(pk=self.user.pk)
                pending = self.launch(pool, lambda: self.create(key=key))
                self.wait_until_blocked(pending)
                User._base_manager.filter(pk=self.user.pk).update(is_active=False)
            with self.assertRaises(AccessUnavailable):
                pending.future.result(timeout=15)
        self.assertEqual((Contact.objects.count(), DirectoryCreation.objects.count()), (1, 1))
