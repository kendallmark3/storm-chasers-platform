import json

from app.gateway import handler
from app.storage import ArtifactStore


def ev(method, resource, body=None, eid=None):
    return {"httpMethod": method, "resource": resource, "body": json.dumps(body) if body is not None else None,
            "pathParameters": {"execution_id": eid} if eid else None,
            "requestContext": {"requestId": "req-1", "identity": {
                "userArn": "arn:aws:iam::111122223333:user/mark", "sourceIp": "1.2.3.4", "apiKeyId": "k1"}}}


def call(settings, event, invoked=None):
    store = ArtifactStore(None, settings.local_runs_dir)
    invoked = invoked if invoked is not None else []
    r = handler(event, settings=settings, store=store, invoke=invoked.append)
    return r["statusCode"], json.loads(r["body"]), store


def test_health(settings):
    code, body, _ = call(settings, ev("GET", "/health"))
    assert code == 200 and body["status"] == "ok"


def test_submit_queues_and_hands_off(settings):
    invoked = []
    code, body, store = call(settings, ev("POST", "/assessments", {"repo_url": "https://github.com/kendallmark3/mapstory"}),
                             invoked)
    assert code == 202 and body["status"] == "QUEUED"
    payload = invoked[0]
    assert payload["execution_id"] == body["execution_id"]
    assert payload["caller"]["principal"].endswith(":user/mark")
    st = json.loads(store.get(body["execution_id"], "status.json"))
    assert st["status"] == "QUEUED" and st["request_id"] == "req-1"
    code, body2, _ = call(settings, ev("GET", "/assessments/{execution_id}", eid=body["execution_id"]))
    assert code == 200 and body2["status"] == "QUEUED"


def test_submit_rejects_bad_input(settings):
    assert call(settings, ev("POST", "/assessments", {"repo_url": "https://evil.com/x/y"}))[0] == 400
    assert call(settings, ev("POST", "/assessments", {"nope": 1}))[0] == 400
    bad = ev("POST", "/assessments"); bad["body"] = "{not json"
    assert call(settings, bad)[0] == 400
    assert call(settings, ev("POST", "/assessments", {"repo_url": "https://github.com/a/b", "model": "gpt-9"}))[0] == 403


def test_owner_allowlist(settings):
    settings.allowed_owners = ["kendallmark3"]
    assert call(settings, ev("POST", "/assessments", {"repo_url": "https://github.com/other/repo"}))[0] == 403
    assert call(settings, ev("POST", "/assessments", {"repo_url": "https://github.com/KendallMark3/mapstory"}))[0] == 202


def test_status_validates_id(settings):
    assert call(settings, ev("GET", "/assessments/{execution_id}", eid="../../etc"))[0] == 400
    assert call(settings, ev("GET", "/assessments/{execution_id}", eid="20260101T000000Z-deadbeef"))[0] == 404
    assert call(settings, ev("DELETE", "/assessments"))[0] == 404
