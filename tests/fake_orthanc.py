"""Orthanc GIẢ chạy trong bộ nhớ, đủ các endpoint mà đường ống dùng. Chỉ để test, không cần Docker."""
import io
import json
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pydicom


class FakeOrthanc:
    def __init__(self):
        self.instances = {}      # sop_uid -> bytes
        self.changes = []        # [{"Seq", "ChangeType", "ID", ...}]
        self.uploaded = []       # sop_uid của các instance được POST /instances
        self.fail_posts = 0      # số lần POST đầu tiên sẽ trả lỗi 503 (để thử cơ chế thử lại)
        self._server = None

    # ---- tiện ích cho test ----
    def add_study(self, datasets, to_bytes):
        study_uid = str(datasets[0].StudyInstanceUID)
        for ds in datasets:
            self.instances[str(ds.SOPInstanceUID)] = to_bytes(ds)
        oid = self.orthanc_id(study_uid)
        self.changes.append({"Seq": len(self.changes) + 1, "ChangeType": "StableStudy",
                             "ID": oid, "ResourceType": "Study"})
        return oid

    @staticmethod
    def orthanc_id(study_uid):
        import hashlib
        h = hashlib.sha1(study_uid.encode()).hexdigest()
        return "-".join(h[i:i + 8] for i in range(0, 40, 8))

    def _study_instances(self, oid):
        out = []
        for raw in self.instances.values():
            ds = pydicom.dcmread(io.BytesIO(raw), stop_before_pixels=True)
            if self.orthanc_id(str(ds.StudyInstanceUID)) == oid:
                out.append(raw)
        return out

    def start(self):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, obj, code=200):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                u = urlparse(self.path)
                q = parse_qs(u.query, keep_blank_values=True)
                if u.path == "/system":
                    return self._json({"Name": "FakeOrthanc"})
                if u.path == "/changes":
                    if "last" in q:
                        last = fake.changes[-1]["Seq"] if fake.changes else 0
                        return self._json({"Changes": [], "Done": True, "Last": last})
                    since = int(q.get("since", ["0"])[0])
                    limit = int(q.get("limit", ["100"])[0])
                    sel = [c for c in fake.changes if c["Seq"] > since][:limit]
                    last = sel[-1]["Seq"] if sel else since
                    done = last >= (fake.changes[-1]["Seq"] if fake.changes else 0)
                    return self._json({"Changes": sel, "Done": done, "Last": last})
                parts = u.path.strip("/").split("/")
                if len(parts) == 1 and parts[0] == "studies":
                    seen = {}
                    for raw in fake.instances.values():
                        ds = pydicom.dcmread(io.BytesIO(raw), stop_before_pixels=True)
                        uid = str(ds.StudyInstanceUID)
                        oid = fake.orthanc_id(uid)
                        if oid not in seen:
                            seen[oid] = {
                                "ID": oid,
                                "MainDicomTags": {"StudyInstanceUID": uid},
                                "PatientMainDicomTags": {"PatientID": str(getattr(ds, "PatientID", ""))},
                            }
                    return self._json(list(seen.values()) if "expand" in q else list(seen.keys()))
                if len(parts) == 2 and parts[0] == "studies":
                    insts = fake._study_instances(parts[1])
                    if not insts:
                        return self._json({}, 404)
                    ds = pydicom.dcmread(io.BytesIO(insts[0]), stop_before_pixels=True)
                    return self._json({"MainDicomTags": {"StudyInstanceUID": str(ds.StudyInstanceUID)}})
                if len(parts) == 3 and parts[0] == "studies" and parts[2] == "archive":
                    buf = io.BytesIO()
                    with zipfile.ZipFile(buf, "w") as z:
                        for i, raw in enumerate(fake._study_instances(parts[1])):
                            z.writestr(f"study/{i:05d}.dcm", raw)
                    body = buf.getvalue()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self._json({}, 404)

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(n)
                if fake.fail_posts > 0:
                    fake.fail_posts -= 1
                    return self._json({"error": "unavailable"}, 503)
                ds = pydicom.dcmread(io.BytesIO(raw), stop_before_pixels=True)
                sop = str(ds.SOPInstanceUID)
                status = "AlreadyStored" if sop in fake.instances else "Success"
                fake.instances[sop] = raw
                fake.uploaded.append(sop)
                return self._json({"ID": sop[-12:], "Status": status})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
