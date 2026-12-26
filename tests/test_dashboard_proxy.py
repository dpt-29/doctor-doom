"""Kiểm tra cấu hình và dữ liệu demo, không cần Docker."""
import json
import unittest
from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def source(name):
    return (ROOT / name).read_text(encoding="utf-8")


class Document(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.ids = []
        self.feed(source(path))

    def handle_starttag(self, tag, attrs):
        if "id" in dict(attrs):
            self.ids.append(dict(attrs)["id"])


class DashboardTests(unittest.TestCase):
    def test_dashboard_proxy_preserves_path_and_query(self):
        conf = source("dashboard/nginx.conf")
        self.assertIn("location /api/", conf)
        self.assertIn("http://backend:8000", conf)
        self.assertIn("proxy_pass $backend$request_uri", conf)
        self.assertIn("resolver 127.0.0.11", conf)

    def test_no_cached_config_or_exposed_conf(self):
        conf = source("dashboard/nginx.conf")
        self.assertIn("no-store", conf)
        self.assertIn(r"\.conf$", conf)
        self.assertIn("return 404", conf)

    def test_compose_mounts_nginx_and_shared_data(self):
        compose = source("docker-compose.yml")
        for service in ("dashboard", "ohif"):
            self.assertIn(f"./{service}/nginx.conf:/etc/nginx/conf.d/default.conf:ro", compose)
        self.assertEqual(compose.count("./shared_data:/shared_data"), 2)
        for service in ("backend", "ai_worker"):
            self.assertIn(f"dockerfile: {service}/Dockerfile", compose)
            self.assertIn("COPY lung_storage.py", source(service + "/Dockerfile"))

    def test_mock_studies_allow_review_preview_and_progress(self):
        data = json.loads(source("dashboard/studies.mock.json"))
        completed, processing = data[:2]
        self.assertEqual(len(completed["findings"]), completed["n_findings"])
        self.assertEqual(processing["current_step"], "Đang chạy mô hình")
        self.assertEqual(len(completed["step_seconds"]), 5)
        self.assertEqual(json.loads(source("dashboard/audit.mock.json"))["stats"]["total_events"], 4)

    def test_worklist_controls_have_unique_ids(self):
        ids = Document("dashboard/index.html").ids
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue({"refresh", "pause", "feedback", "status", "search", "ai-toggle",
                         "audit", "performance", "rows"}.issubset(ids))

    def test_actions_use_current_api(self):
        js = source("dashboard/dashboard.js")
        for path in ("/api/system/status", "/api/system/toggle", "/api/tasks/", "/api/audit", "/review", "/analyze"):
            self.assertIn(path, js)
        self.assertNotIn("/api/control", js)
        self.assertNotIn("innerHTML", js)
        self.assertNotIn("localhost:8000", source("dashboard/config.js"))

    def test_viewer_reads_from_same_origin(self):
        conf = source("ohif/nginx.conf")
        self.assertIn("location /dicom-web/", conf)
        self.assertIn("limit_except GET", conf)
        self.assertIn("http://orthanc:8042", conf)
        self.assertIn("wadoRoot: '/dicom-web'", source("ohif/app-config.js"))

    def test_sr_has_navigation_and_is_scoped_to_selected_series(self):
        self.assertTrue({"viewer", "dashboard", "reports"}.issubset(Document("ohif/sr/index.html").ids))
        self.assertIn("chỉ để tham khảo", source("ohif/sr/index.html"))
        self.assertIn("seriesUID", source("ohif/sr/report.js"))
        self.assertNotIn("innerHTML", source("ohif/sr/report.js"))

    def test_iai_override_complies_with_uet_rules(self):
        iai = source("docker-compose.iai.yml")
        for name in ("orthanc", "redis", "gateway", "ai-worker", "backend", "ohif", "dashboard"):
            self.assertIn(f"container_name: k70-2809-{name}", iai)
        self.assertEqual(iai.count('"iai.owner=k70-2809"'), 7)
        self.assertNotIn("0.0.0.0", iai)
        self.assertNotIn("0.0.0.0", source("docker-compose.yml"))
        self.assertIn("proxy_pass http://backend:8000;", source("dashboard/nginx.iai.conf"))


if __name__ == "__main__":
    unittest.main()
