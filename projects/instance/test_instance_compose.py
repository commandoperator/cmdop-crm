"""Exercise init and the instance Makefile through Compose config. Never start a service."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

CORE = Path(__file__).resolve().parents[2]
IMAGES = {f"CRM_{role}_IMAGE": "sha256:" + str(i) * 64
          for i, role in enumerate(("PG", "CACHE", "DJANGO", "WEB"), 1)}


class PrivatePlan(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name)
        self.env = dict({k: os.environ[k] for k in ("HOME", "PATH")}, **IMAGES, CRM_SECRET_ROOT=str(self.base / "no-secret-files"),
                        CRM_SMTP_HOST="smtp.example.invalid", CRM_EMAIL_FROM="sender@example.invalid",
                        CRM_WEB_OPERATOR_PORT="29579", COMPOSE_PROJECT_NAME="other",
                        COMPOSE_FILE="/missing/not-this.yaml", INSTANCE_DB="other",
                        INSTANCE_ORIGIN="https://other.invalid")

    def instance(self, name):
        root = self.base / name
        root.mkdir()
        (root / "core").symlink_to(CORE, target_is_directory=True)
        subprocess.run(["python3", "-I", "-B", "core/projects/instance/crm_core.py", "init", "--name", name,
                        "--package", name + "_crm", "--scope", "@sample", "--label", "crm_sample"],
                       check=True, cwd=root, capture_output=True)
        (root / ".env").write_text("CRM_SMTP_PORT=1234\nCOMPOSE_PROJECT_NAME=other\n")
        return root

    def render(self, root, *, refusal=None, target="crm-core-compose", **env):
        result = subprocess.run(["make", "-s", target], cwd=root, env={**self.env, **env},
                                capture_output=True, text=True)
        if refusal:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(refusal, result.stderr)
            self.assertEqual(result.stdout, "")
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_isolated_private_stacks(self):
        resources = set()
        for name, net, port in (("sales_team", "sales-team", "29579"), ("north_", "crm--north--site", "29580")):
            root = self.instance(name)
            plan = self.render(root, CRM_WEB_OPERATOR_PORT=port)
            project = "crm-instance-" + net
            self.assertEqual(plan["name"], project)
            services = plan["services"]
            self.assertEqual(set(services), {"web", "django", "cache", "postgres"})
            web, django = services["web"], services["django"]
            for service, role in (("web", "WEB"), ("django", "DJANGO"), ("cache", "CACHE"), ("postgres", "PG")):
                config = services[service]
                self.assertEqual(config["image"], IMAGES[f"CRM_{role}_IMAGE"])
                self.assertEqual(config["pull_policy"], "never")
                self.assertGreater(int(config["mem_limit"]), 0)
                self.assertEqual(config["logging"]["options"]["max-size"], "10m")
                self.assertEqual(config["labels"], {"traefik.enable": "false"})
                self.assertNotIn("network_mode", config)
                self.assertNotIn("build", config)
                if service != "web":
                    self.assertNotIn("ports", config)
                if service in ("postgres", "cache"):
                    self.assertEqual(set(config["networks"]), {"backend"})
                    self.assertNotIn("secrets", config)
                else:
                    self.assertTrue(config["read_only"])
                    self.assertEqual(config["cap_drop"], ["ALL"])
                    self.assertNotIn("volumes", config)
                if service != "web":
                    self.assertEqual(config["networks"]["backend"]["aliases"], [net + "-crm-" + service])
            self.assertEqual(set(web["networks"]), {"backend", "preview"})
            self.assertEqual(set(django["networks"]), {"backend", "egress"})
            self.assertTrue(plan["networks"]["backend"]["internal"])
            self.assertEqual(set(plan["volumes"]), {"pgdata"})
            self.assertEqual(services["postgres"]["volumes"][0]["source"], "pgdata")
            self.assertFalse(any(config.get("external") for config in plan["networks"].values()))
            self.assertEqual(set(plan["networks"]), {"backend", "egress", "preview"})
            listener, = web["ports"]
            self.assertEqual((listener["host_ip"], listener["published"], listener["target"]), ("127.0.0.1", port, 29561))
            self.assertEqual(web["environment"]["CRM_WEB_PROFILE"], name.replace("_", "-"))
            self.assertEqual(web["environment"]["CRM_WEB_PUBLIC_ORIGIN"], f"https://crm.{net}.invalid")
            self.assertEqual(django["environment"]["DJANGO_SETTINGS_MODULE"], "settings_web")
            self.assertEqual(django["environment"]["CRM_SMTP_PORT"], "465")
            self.assertEqual(services["postgres"]["environment"]["POSTGRES_DB"], name + "_crm_production")
            self.assertEqual(plan["volumes"]["pgdata"], {"name": project + "-pgdata-v1", "external": True})
            self.assertEqual([s["source"] for s in web["secrets"]], ["visitor_secret"])
            keys = {"db_password", "django_secret",
                    "smtp_username", "smtp_password"}
            self.assertEqual({s["source"] for s in django["secrets"]}, keys)
            self.assertEqual(set(plan["secrets"]), keys | {"visitor_secret"})
            for key, spec in plan["secrets"].items():
                self.assertEqual(Path(spec["file"]).resolve(), (self.base / "no-secret-files" / project / key).resolve())
            owned = {plan["volumes"]["pgdata"]["name"], *(v["name"] for v in plan["networks"].values()),
                     *(v["file"] for v in plan["secrets"].values())}
            self.assertFalse(resources & owned)
            resources.update(owned)

    def test_refuses_missing_or_mutable_inputs(self):
        root = self.instance("demo")
        for key, value in (("CRM_WEB_IMAGE", "app:latest"), ("CRM_PG_IMAGE", ""), ("CRM_SECRET_ROOT", "../other"),
                           ("CRM_WEB_OPERATOR_PORT", "0.0.0.0:443"), ("CRM_SMTP_PORT", "65536")):
            with self.subTest(key=key):
                self.render(root, refusal=key, **{key: value})

    def test_sales_and_tenant_reach_web_only_together(self):
        root = self.instance("demo")
        tenant = "11111111-1111-4111-8111-111111111111"
        path = root / "crm-instance.json"
        data = json.loads(path.read_text())
        for sales, marks, given, host in ((False, False, tenant, ""), (True, True, "", ""), (True, False, tenant, "enabled"),
                                          (True, True, tenant, "enabled")):
            path.write_text(json.dumps({**data, "deploy": {**data["deploy"], "sales": sales, "lead_marks": marks}}))
            env = self.render(root, CRM_WEB_TENANT_ID=given)["services"]["web"]["environment"]
            self.assertEqual((env["CRM_WEB_SALES_HOST"], env["CRM_WEB_TENANT_ID"]), (host, given))
            self.assertEqual(env["CRM_WEB_LEAD_MARKS"], host if marks else "")
        self.render(root, refusal="CRM_WEB_TENANT_ID", CRM_WEB_TENANT_ID="Not-a-tenant")
        # Several organizations in one instance need no pin: each page finds its own by the opened project.
        for names, host in ((["Team A"], ""), (["Team A", "Team B"], "enabled")):
            path.write_text(json.dumps({**data, "deploy": {**data["deploy"], "sales": True}, "organizations": {n: [n] for n in names}}))
            env = self.render(root, CRM_WEB_TENANT_ID="")["services"]["web"]["environment"]
            self.assertEqual((env["CRM_WEB_SALES_HOST"], env["CRM_WEB_TENANT_ID"]), (host, ""))
        path.write_text(json.dumps({**data, "organizations": ["Team A"]}))
        self.render(root, refusal="organizations")

    def test_provision_plan_adds_one_step_and_two_secrets(self):
        root = self.instance("demo")
        owner = "a" * 64
        private = self.render(root)
        plan = self.render(root, target="crm-core-provision-plan", CRM_WORKSPACE_OWNER_SHA256=owner)
        self.assertEqual(set(plan["services"]) - set(private["services"]), {"provision"})
        self.assertEqual(set(plan["secrets"]) - set(private["secrets"]), {"bootstrap_password", "owner_password"})
        step = plan["services"]["provision"]
        self.assertEqual(set(step["networks"]), {"backend"})
        self.assertTrue(int(step["mem_limit"]) and step["logging"]["options"])
        self.assertTrue(step["read_only"])
        self.assertNotIn("ports", step)
        self.assertEqual(step["environment"]["CRM_WORKSPACE_OWNER_SHA256"], owner)
        self.assertTrue(all(v["read_only"] and Path(v["source"]).is_file() for v in step["volumes"]))
        readers = {name: {x["source"] for x in service.get("secrets", [])} for name, service in plan["services"].items()}
        self.assertEqual({n for n, keys in readers.items() if "owner_password" in keys}, {"provision"})
        self.assertEqual({n for n, keys in readers.items() if "bootstrap_password" in keys}, {"provision", "postgres"})
        self.render(root, target="crm-core-provision-plan", refusal="CRM_WORKSPACE_OWNER_SHA256", CRM_WORKSPACE_OWNER_SHA256="someone@example.invalid")

    def test_the_assistant_is_walled_off_and_only_where_the_instance_turns_it_on(self):
        root = self.instance("demo")
        image = {"CRM_ASSISTANT_IMAGE": "sha256:" + "5" * 64, "CRM_ASSISTANT_MODELS": "claude-sonnet-5-6", "CRM_ASSISTANT_NETWORK": "demo-assistant-out"}
        self.assertNotIn("assistant", json.dumps(self.render(root, **image)))
        path = root / "crm-instance.json"
        data = json.loads(path.read_text())
        path.write_text(json.dumps({**data, "deploy": {**data["deploy"], "sales": True, "assistant": True}}))
        self.render(root, refusal="CRM_ASSISTANT_IMAGE")
        self.render(root, refusal="CRM_ASSISTANT_IMAGE", CRM_ASSISTANT_IMAGE="assistant:latest")
        self.render(root, refusal="CRM_ASSISTANT_MODELS", **image | {"CRM_ASSISTANT_MODELS": "any"})
        self.render(root, refusal="CRM_ASSISTANT_NETWORK", **image | {"CRM_ASSISTANT_NETWORK": ""})
        plan = self.render(root, **image)
        services = plan["services"]
        nets = {name: set(service["networks"]) for name, service in services.items()}
        self.assertEqual(nets["assistant-worker"], {"assistant-run"})
        self.assertEqual({n for n, found in nets.items() if "assistant-run" in found}, {"assistant-worker", "assistant-gate"})
        self.assertEqual({n for n, found in nets.items() if "assistant-crm" in found}, {"django", "assistant-gate"})
        self.assertNotIn("backend", nets["assistant-gate"])
        self.assertEqual({n for n, found in nets.items() if "assistant-out" in found}, {"assistant-gate"})
        outside = plan["networks"]["assistant-out"]
        self.assertEqual((outside["name"], outside["external"]), ("demo-assistant-out", True))
        self.assertTrue(plan["networks"]["assistant-run"]["internal"] and plan["networks"]["assistant-crm"]["internal"])
        keys = {name: {s["source"] for s in service.get("secrets", [])} for name, service in services.items()}
        self.assertEqual((keys["assistant-worker"], keys["assistant-gate"]), ({"assistant_worker_key"}, {"assistant_provider_key"}))
        self.assertEqual({n for n, found in keys.items() if "assistant_provider_key" in found}, {"assistant-gate"})
        for name in ("assistant-worker", "assistant-gate"):
            part = services[name]
            self.assertTrue(part["read_only"] and part["cap_drop"] == ["ALL"] and int(part["mem_limit"]) and part["pids_limit"])
            self.assertFalse({"ports", "volumes", "network_mode", "privileged"} & set(part))
        self.assertEqual(services["web"]["environment"]["CRM_WEB_ASSISTANT"], "enabled")
        step = self.render(root, target="crm-core-provision-plan", **image)["services"]["provision"]
        self.assertIn("assistant_worker_key", {s["source"] for s in step["secrets"]})
        self.assertEqual(set(step["networks"]), {"backend"})

    def test_the_lead_intake_is_one_private_process_only_where_the_instance_names_its_role(self):
        root = self.instance("demo")
        run = dict(CRM_INTAKE_NETWORK="demo-lead-bridge", CRM_WEB_TENANT_ID="11111111-1111-4111-8111-111111111111",
                   CRM_INTAKE_PROJECT_ID="22222222-2222-4222-8222-222222222222")
        self.render(root, refusal="intake_db_user", **run)
        path = root / "crm-instance.json"
        data = json.loads(path.read_text())
        path.write_text(json.dumps({**data, "deploy": {**data["deploy"], "sales": True, "intake_db_user": "demo_crm_intake"}}))
        self.render(root, refusal="CRM_INTAKE_PROJECT_ID", **run | {"CRM_INTAKE_PROJECT_ID": ""})
        off = {k: run[k] for k in ("CRM_WEB_TENANT_ID",)}
        private, plan = self.render(root, **off), self.render(root, **run)
        self.assertEqual(set(plan["services"]) - set(private["services"]), {"intake"})
        for role, service in private["services"].items():
            self.assertEqual(plan["services"][role], service)
        intake = plan["services"]["intake"]
        self.assertEqual((set(intake["networks"]), intake["read_only"], "ports" in intake), ({"backend", "lead-bridge"}, True, False))
        self.assertEqual({x["source"] for x in intake["secrets"]}, {"intake_db_password", "lead_intake_keys"})
        self.assertTrue(plan["networks"]["lead-bridge"]["external"])
        self.assertTrue(int(intake["mem_limit"]) and int(intake["pids_limit"]) and intake["logging"]["options"])
        provision = self.render(root, target="crm-core-provision-plan", **off)
        readers = {n for n, s in provision["services"].items() if "intake_db_password" in {x["source"] for x in s.get("secrets", [])}}
        self.assertEqual(readers, {"provision"})

    def test_invited_people_and_owners_reach_django_as_hashes(self):
        root = self.instance("demo")
        one, two = "a" * 64, "b" * 64
        django = self.render(root, CRM_INVITED_SHA256=two, CRM_WORKSPACE_OWNER_SHA256=one)["services"]["django"]
        self.assertEqual(django["environment"]["CRM_INVITED_SHA256"], f"{one},{two}")
        self.assertEqual(self.render(root)["services"]["django"]["environment"]["CRM_INVITED_SHA256"], "")
        self.render(root, refusal="CRM_INVITED_SHA256", CRM_INVITED_SHA256="someone@example.invalid")

    def test_public_plan_serves_one_host_without_search_or_ports(self):
        root = self.instance("demo")
        run = dict(target="crm-core-public-plan", CRM_EDGE_NETWORK="edge-net")
        self.render(root, refusal="public name", **run)
        path = root / "crm-instance.json"
        data = json.loads(path.read_text())
        text = json.dumps(data).replace("crm.demo.invalid", "crm.demo-example.com")
        path.write_text(text)
        profile = root / "frontend/packages/deployment-profiles/src/index.ts"
        profile.write_text(profile.read_text().replace("crm.demo.invalid", "crm.demo-example.com"))
        self.render(root, refusal="CRM_EDGE_NETWORK", target="crm-core-public-plan", CRM_EDGE_NETWORK="")
        private, plan = self.render(root), self.render(root, **run)
        self.assertEqual(set(plan["services"]), set(private["services"]))
        web = plan["services"]["web"]
        self.assertFalse([s for s in plan["services"].values() if s.get("ports")])
        self.assertEqual(set(web["networks"]), {"backend", "edge"})
        self.assertEqual((plan["networks"]["edge"]["name"], plan["networks"]["edge"]["external"]), ("edge-net", True))
        labels, name = web["labels"], plan["name"]
        self.assertEqual(labels["traefik.enable"], "true")
        self.assertEqual(labels[f"traefik.http.routers.{name}.rule"], "Host(`crm.demo-example.com`) && PathPrefix(`/`)")
        self.assertEqual(labels[f"traefik.http.routers.{name}.middlewares"], f"{name}-noindex")
        self.assertEqual(labels[f"traefik.http.middlewares.{name}-noindex.headers.customresponseheaders.X-Robots-Tag"],
                         "noindex, nofollow")
        for role, service in plan["services"].items():
            if role != "web":
                self.assertEqual(service, private["services"][role])

    def test_refuses_crossed_settings(self):
        root = self.instance("demo")
        path = root / "crm-instance.json"
        data = json.loads(path.read_text())
        original = data["deploy"]
        for changes, refusal in (({"host": "other.invalid"}, "matching instance"),
                                 ({"redis_url": "redis://demo-crm-postgres:6379/0"}, "distinct"),
                                 ({"redis_url": "redis://remote.invalid:6379/0"}, "private Redis"),
                                 ({"db_users": {**original["db_users"], "web": "demo_crm_bootstrap"}}, "bootstrap")):
            path.write_text(json.dumps({**data, "deploy": {**original, **changes}}))
            self.render(root, refusal=refusal)


if __name__ == "__main__":
    unittest.main()
