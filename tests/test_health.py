from app import create_app


def test_health_endpoint():
    app = create_app("testing")
    client = app.test_client()

    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json["status"] == "ok"
    assert response.json["service"] == "insta-carpet-management-api"
