"""The Web part of Core's role file, without a database. provision.py itself runs in the instance's Django image."""
import ast
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

KIT = Path(__file__).resolve().parent
SOURCE = (KIT.parent / "docker/web-production/runtime-role.sql").read_text()


def from_provision(name):
    tree = ast.parse((KIT / "provision.py").read_text())
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name or isinstance(n, ast.Assign)
             and n.targets[0].id.startswith(("MARK_", "CONVERT_", "MOVE_", "INTAKE_", "ASSISTANT_", "CALLS_"))]
    scope = {"re": re}
    exec(compile(ast.Module(nodes, []), "provision.py", "exec"), scope)
    return scope[name]


def web_grants():
    return from_provision("web_grants")


class WebGrants(unittest.TestCase):
    def test_every_web_statement_and_nothing_of_the_mail_role(self):
        found = web_grants()(SOURCE, "demo_web")
        self.assertNotIn("crm_web_runtime", found)
        self.assertNotIn("crm_mail_runtime", found)
        self.assertIn("django_cfg_accounts_customuser", found)
        self.assertNotIn("crm_sales_", found)
        plain = re.sub(r"--[^\n]*", "", SOURCE)
        self.assertEqual(found.count("demo_web"), plain.count("crm_web_runtime"))
        # The one question about an address: taken from everybody first, then given to the Web.
        taken, given = (found.index(s) for s in ("REVOKE ALL ON FUNCTION crm_address_state(uuid, text) FROM PUBLIC",
                                                 "GRANT EXECUTE ON FUNCTION crm_address_state(uuid, text) TO demo_web"))
        self.assertLess(taken, given)

    def test_a_statement_for_both_roles_or_neither_stops(self):
        for extra in ("GRANT SELECT ON x TO crm_web_runtime, crm_mail_runtime;", "GRANT SELECT ON x TO PUBLIC;",
                      "GRANT EXECUTE ON FUNCTION crm_x(uuid) TO PUBLIC;", "REVOKE ALL ON x FROM PUBLIC;"):
            with self.assertRaises(RuntimeError):
                web_grants()(SOURCE + extra, "demo_web")



class CallsGrants(unittest.TestCase):
    def test_a_room_and_its_seats_with_the_rights_of_the_core_deployment(self):
        core = re.sub(r"--[^\n]*", "", (KIT.parent / "docker/web-production/calls-role.sql").read_text())

        def rights(source):
            found = set()
            for inserts, columns, table in re.findall(r"GRANT (INSERT), UPDATE \(([^)]*)\) ON (\w+) TO demo_web;", source):
                found |= {(table, inserts), *((table, c.strip()) for c in columns.split(","))}
            return found

        ours = from_provision("calls_grants")("demo_web")
        self.assertEqual(rights(ours), rights(core.replace("crm_web_runtime", "demo_web")))
        self.assertEqual(len(rights(ours)), 8)
        self.assertNotIn("DELETE", ours + core)


class MarkGrants(unittest.TestCase):
    def test_only_the_columns_and_rows_of_a_mark_and_only_when_asked(self):
        grants = from_provision("mark_grants")
        off, on = grants("demo_web", False), grants("demo_web", True)
        self.assertNotIn("GRANT", off)
        self.assertTrue(on.startswith(off[:-1]))
        self.assertEqual(re.findall(r"GRANT .*(?=;)", on), [
            "GRANT UPDATE (status, version) ON crm_sales_lead TO demo_web",
            "GRANT INSERT ON crm_sales_fieldchange TO demo_web", "GRANT INSERT ON crm_sales_salescommand TO demo_web"])

    def test_a_conversion_adds_a_deal_and_changes_only_its_own_columns(self):
        grants = from_provision("mark_grants")
        self.assertNotIn("GRANT", grants("demo_web", False, True))
        self.assertEqual(re.findall(r"GRANT .*(?=;)", grants("demo_web", True, True)), [
            f"GRANT UPDATE ({c}) ON {t} TO demo_web" for t, c in (
                ("crm_sales_deal", "version, voided_at"), ("crm_sales_dealparticipant", "active"),
                ("crm_sales_lead", "contact_binding_id, deal_id, status, version"))] + [
            f"GRANT INSERT ON {t} TO demo_web" for t in ("crm_sales_deal", "crm_sales_dealparticipant", "crm_sales_fieldchange", "crm_sales_salescommand")])


    def test_a_move_writes_the_stage_its_day_and_one_history_row_and_no_money_or_note(self):
        found = from_provision("mark_grants")("demo_web", True, True, True)
        self.assertIn("GRANT INSERT ON crm_sales_stagechange TO demo_web", found)
        self.assertIn("GRANT UPDATE (closed_at, follow_up_step, next_follow_up_on, next_follow_up_reason, stage_evidence, stage_id, version, voided_at)"
                      " ON crm_sales_deal TO demo_web", found)


    def test_with_every_switch_the_rights_are_those_of_the_core_deployment(self):
        core = re.sub(r"--[^\n]*", "", (KIT.parent / "docker/web-production/sales-role.sql").read_text())

        def rights(source, role):
            found = set()
            for verb, columns, tables in re.findall(rf"GRANT (\w+)(?: \(([^)]*)\))?\s+ON\s+([\w,\s]+?)\s+TO {role}\b", source):
                for table in re.findall(r"\w+", tables):
                    found |= {(verb, table, column) for column in re.findall(r"\w+", columns)} or {(verb, table, "")}
            return found

        mine = rights(from_provision("mark_grants")("demo_web", True, True, True), "demo_web")
        self.assertEqual(mine, rights(core, "crm_web_runtime"))
        self.assertIn(("UPDATE", "crm_sales_lead", "match_binding_id"), mine)


class AssistantGrants(unittest.TestCase):
    def test_it_writes_the_conversation_and_nothing_else(self):
        found = from_provision("assistant_grants")("demo_web")
        tables = set(re.findall(r"crm_[a-z_]+", found))
        self.assertTrue(tables and all(t.startswith("crm_assistant_") for t in tables))
        self.assertFalse([w for w in ("DELETE", "TRUNCATE", "ALL ") if w in found])


class IntakeGrants(unittest.TestCase):
    def test_it_has_two_functions_and_no_table(self):
        found = from_provision("intake_grants")("demo_intake").rstrip(";").split(";\n")
        self.assertEqual([s for s in found if s.startswith("GRANT")], ["GRANT EXECUTE ON FUNCTION crm_intake_store, crm_intake_ready, crm_intake_erase TO demo_intake"])
        self.assertEqual(sum(s.startswith("REVOKE ALL") for s in found), 4)


class PlannedOrganizations(unittest.TestCase):
    def test_several_projects_for_one_owner_and_nothing_vague(self):
        read, one = from_provision("planned_organizations"), {"a" * 64}
        self.assertEqual(read({}, set()), {})
        plan = {"Team A": ["North", "South", "East"]}
        self.assertEqual(read({"organizations": plan}, one), plan)
        for owners in (set(), {"a" * 64, "b" * 64}):
            with self.assertRaises(ValueError):
                read({"organizations": plan}, owners)
        for bad in ([], {"Team A": []}, {"Team A": "North"}, {"Team A": ["North", "North"]}, {" Team A": ["North"]}, {"Team A": [""]}, {"Team A": [1]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                read({"organizations": bad} if bad != [] else {"organizations": ["Team A"]}, one)


class OwnerCommand(unittest.TestCase):
    def test_only_the_two_commands_and_never_other_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "deploy_facts.py").write_text("")
            for argv in ([], ["shell"], ["migrate"], ["configure", "--settings=x"], ["import_records", "--pythonpath", "x"]):
                done = subprocess.run([sys.executable, "-B", str(KIT / "owner_command.py"), *argv], text=True,
                                      capture_output=True, env={"PYTHONPATH": folder}, timeout=20)
                self.assertEqual((done.returncode, done.stderr.startswith("usage:")), (1, True), argv)


if __name__ == "__main__":
    unittest.main()
