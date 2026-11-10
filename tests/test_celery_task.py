"""Chạy task Celery ở chế độ eager (không cần Redis) với Orthanc giả."""
import pytest

import tasks
from fake_orthanc import FakeOrthanc
from pipeline import config, control
from synth_ct import make_study, to_bytes


def test_celery_task_runs_end_to_end(monkeypatch):
    fake = FakeOrthanc()
    url = fake.start()
    try:
        oid = fake.add_study(make_study(40, 1.5), to_bytes)
        monkeypatch.setattr(config, "ORTHANC_URL", url)
        monkeypatch.setattr(control, "is_enabled", lambda client=None: True)
        tasks.celery_app.conf.update(task_always_eager=True, task_eager_propagates=True,
                                     result_backend="cache+memory://")
        result = tasks.analyze_study.apply(args=[oid]).get()
        assert result["status"] == "COMPLETED" and result["is_dummy"] is True
        assert len(result["findings"]) == 2 and len(fake.uploaded) == 2
    finally:
        fake.stop()
