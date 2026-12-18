from datetime import date

from taskpad import store


def test_saved_tasks_can_be_loaded_again(tmp_path, monkeypatch):
    monkeypatch.setenv("TASKPAD_FILE", str(tmp_path / "tasks.json"))
    tasks = [store.Task("Send report", date(2026, 12, 20)), store.Task("Rest")]

    store.save(tasks)

    assert store.load() == tasks
