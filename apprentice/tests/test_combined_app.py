from fastapi.testclient import TestClient

from edith_x.interfaces.rest.combined import app


def test_combined_mount_and_learning_survive_restart(monkeypatch, tmp_path):
    monkeypatch.setenv("EDITH_ENV", "production")
    monkeypatch.setenv("APPRENTICE_ALLOW_DEMO", "true")
    monkeypatch.setenv("APPRENTICE_API_KEY", "test-operator")
    monkeypatch.setenv("APPRENTICE_STATE_DIR", str(tmp_path))
    headers = {"Authorization": "Bearer test-operator"}

    with TestClient(app) as client:
        assert client.get("/edith/v1/health").status_code == 200
        assert client.get("/apprentice", follow_redirects=False).status_code == 307
        assert client.get("/apprentice/").status_code == 200
        assert client.get("/apprentice/api/state").status_code == 401
        client.headers.update(headers)
        assert client.post("/apprentice/api/reset").status_code == 403
        assert client.post("/apprentice/api/night-cycle", json={"max_cases": 121}).status_code == 422
        assert client.post("/apprentice/api/watch", json={}).status_code == 200
        question = client.post("/apprentice/api/try-hard").json()["question"]
        trained = client.post("/apprentice/api/night-cycle", json={"max_cases": 12})
        assert trained.status_code == 200
        exam = client.post("/apprentice/api/exam/sit").json()["exam_report"]
        assert exam["cases_evaluated"] == 60
        assert "sample_failures" not in exam

    with TestClient(app, headers=headers) as client:
        state = client.get("/apprentice/api/state").json()
        assert state["night"] == trained.json()["state"]["night"]
        assert state["skills_count"] == trained.json()["state"]["skills_count"]
        assert len(state["exam_curve"]) == 1
        assert state["job_map"]
        answer = client.post("/apprentice/api/answer-question", json={
            "question_id": question["question_id"],
            "human_answer": "Freeze open chargebacks in risk_compliance",
        })
        assert answer.status_code == 200
        live = client.post("/apprentice/api/live-case", json={"amount_inr": 8500})
        assert live.json()["decision"]["action"] == "route_finance"
        rewind = client.post("/apprentice/api/rewind", json={
            "original_case": live.json()["case"],
            "fact_overrides": {"is_partner": True},
        })
        assert rewind.json()["after_decision"]["action"] == "partner_fast_track"
