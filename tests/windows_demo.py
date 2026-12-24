"""Demo Windows cục bộ. Orthanc/DICOMweb + Nginx thật, hàng đợi trong bộ nhớ."""
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from contextlib import ExitStack
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ".e2e-deps"
WORK = TOOLS / "demo"
PACS = "http://127.0.0.1:18042"
DASHBOARD = "http://127.0.0.1:3000"
NGINX = TOOLS / "nginx-1.30.9"
STOP = WORK / "stop"
AUTH = ("demo", "demo")


def configure():
    # Cùng hai cấu hình proxy như Compose, chỉ thay cổng, DNS và thư mục tĩnh.
    def server(service, port, folder):
        source = (ROOT / service / "nginx.conf").read_text(encoding="utf-8")
        return (source.replace("listen 80;", f"listen 127.0.0.1:{port};")
                .replace("/usr/share/nginx/html", f'"{folder.as_posix()}"')
                .replace("http://backend:8000", "http://127.0.0.1:18000")
                .replace("http://orthanc:8042", PACS))

    dist = TOOLS / "ohif"
    shutil.copyfile(ROOT / "ohif/app-config.js", dist / "app-config.js")
    shutil.copytree(ROOT / "ohif/sr", dist / "sr", dirs_exist_ok=True)
    conf = [
        "master_process off;", "daemon off;", "events {}", "http {",
        f'include "{(NGINX / "conf/mime.types").as_posix()}";',
        server("dashboard", 3000, ROOT / "dashboard"), server("ohif", 3001, dist), "}",
    ]
    (WORK / "nginx.conf").write_text("\n".join(conf), encoding="utf-8")
    orthanc = {
        "StorageDirectory": str(WORK / "pacs"), "IndexDirectory": str(WORK / "pacs"),
        "DicomServerEnabled": False, "HttpPort": 18042, "RemoteAccessAllowed": False,
        "AuthenticationEnabled": True, "RegisteredUsers": dict([AUTH]), "StableAge": 2,
        "Plugins": [str(TOOLS / "OrthancDicomWeb.dll")],
        "DicomWeb": {"Enable": True, "Root": "/dicom-web/"},
    }
    (WORK / "orthanc.json").write_text(json.dumps(orthanc), encoding="utf-8")


def wait_ready(url, auth=None):
    for _ in range(100):
        try:
            with requests.get(url, auth=auth, timeout=2) as response:
                if response.ok:
                    return
        except requests.RequestException:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"Không kết nối được {url}. Xem log tại {WORK}")


def run():
    for port in (3000, 3001, 18000, 18042):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
    WORK.mkdir(exist_ok=True)
    STOP.unlink(missing_ok=True)
    configure()
    sys.path[:0] = [str(ROOT / p) for p in (".", "ai_worker", "backend", "gateway", "tests")]
    os.environ.update(SHARED_DIR=str(WORK / "shared"), ORTHANC_URL=PACS, REDIS_URL="memory://",
                      ORTHANC_USER=AUTH[0], ORTHANC_PASSWORD=AUTH[1], LUNGASSIST_DEMO="1",
                      OHIF_PUBLIC_URL="http://localhost:3001")
    import fakeredis
    import uvicorn
    from celery.contrib.testing.worker import start_worker
    import gateway
    import main as backend
    import tasks
    from pipeline import control
    from seed_synthetic import seed_all

    with ExitStack() as stack:
        def launch(cmd, cwd, name):
            log = stack.enter_context((WORK / name).open("w"))
            proc = stack.enter_context(subprocess.Popen(cmd, cwd=cwd, stdout=log, stderr=log,
                                                       creationflags=subprocess.CREATE_NO_WINDOW))
            stack.callback(proc.terminate)
            return proc

        orthanc = launch([TOOLS / "Orthanc.exe", WORK / "orthanc.json"], WORK, "orthanc.log")
        nginx = launch([NGINX / "nginx.exe", "-p", NGINX.as_posix() + "/", "-c",
                        (WORK / "nginx.conf").as_posix()], NGINX, "nginx.log")
        wait_ready(PACS + "/system", AUTH)
        redis = fakeredis.FakeStrictRedis(decode_responses=True)
        backend._redis_client = redis
        original_enabled = control.is_enabled
        control.is_enabled = lambda: original_enabled(redis)
        app = tasks.celery_app
        app.conf.update(broker_url="memory://", result_backend="cache+memory://")
        backend.celery_client = app
        session = stack.enter_context(requests.Session())
        session.auth = AUTH
        seq = int(session.get(PACS + "/changes?last", timeout=10).json()["Last"])
        stack.enter_context(start_worker(app, perform_ping_check=False, pool="solo",
                                         concurrency=1, shutdown_timeout=90))
        server = uvicorn.Server(uvicorn.Config(backend.app, host="127.0.0.1", port=18000, log_level="warning"))
        api = threading.Thread(target=server.run, daemon=True)
        api.start()
        stack.callback(setattr, server, "should_exit", True)
        wait_ready(DASHBOARD + "/api/health")
        existing = requests.get(DASHBOARD + "/api/studies", timeout=10).json()["studies"]
        for study in existing:
            redis.set("lungassist:seen:" + study["study_uid"], "1")
        if not existing:
            threading.Thread(target=seed_all, kwargs={"orthanc_url": PACS, "backend_url": DASHBOARD},
                             daemon=True).start()
        print("LungAssist http://localhost:3000/ | OHIF http://localhost:3001/ | Ctrl+C để dừng", flush=True)
        while not STOP.exists() and api.is_alive() and orthanc.poll() is None and nginx.poll() is None:
            seq, _ = gateway.poll_once(redis, app, session, seq)
            time.sleep(0.5)


if __name__ == "__main__":
    try:
        if "--stop" in sys.argv:
            if WORK.exists():
                STOP.touch()
        else:
            run()
    except KeyboardInterrupt:
        pass
