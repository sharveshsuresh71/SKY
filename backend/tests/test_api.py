import os
import tempfile

os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mktemp(suffix='.db')}"
os.environ["JWT_SECRET"] = "test-secret-with-enough-length-0123456789"

from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402

Base.metadata.create_all(bind=engine)

client = TestClient(app)
PASSWORD = "correct-horse-battery"


def register(email):
    r = client.post("/api/auth/register", json={"email": email, "password": PASSWORD, "name": "T", "organization_name": "Org"})
    assert r.status_code == 201, r.text
    return r.json()


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_register_login_and_me():
    data = register("owner1@example.com")
    r = client.post("/api/auth/login", json={"email": "owner1@example.com", "password": PASSWORD})
    assert r.status_code == 200
    me = client.get("/api/auth/me", headers=auth(r.json()["token"]))
    assert me.status_code == 200
    assert me.json()["organizations"][0]["role"] == "owner"
    bad = client.post("/api/auth/login", json={"email": "owner1@example.com", "password": "wrong-password-x"})
    assert bad.status_code == 401


def test_protected_routes_require_token():
    assert client.get("/api/dashboard", params={"org_id": "x" * 36}).status_code == 401


def test_add_website_rejects_internal_address():
    data = register("owner2@example.com")
    org = data["organization_id"]
    r = client.post("/api/websites", params={"org_id": org}, headers=auth(data["token"]), json={"url": "http://127.0.0.1"})
    assert r.status_code == 422


def test_free_plan_limit_and_org_isolation():
    a = register("tenant-a@example.com")
    b = register("tenant-b@example.com")
    org_a = a["organization_id"]
    r = client.post("/api/websites", params={"org_id": org_a}, headers=auth(a["token"]), json={"url": "https://8.8.8.8"})
    assert r.status_code == 201, r.text
    site_id = r.json()["id"]
    # Free plan: second website is refused.
    r2 = client.post("/api/websites", params={"org_id": org_a}, headers=auth(a["token"]), json={"url": "https://1.1.1.1"})
    assert r2.status_code == 402
    # Another tenant cannot read it.
    peek = client.get(f"/api/websites/{site_id}", headers=auth(b["token"]))
    assert peek.status_code == 404
    listing = client.get("/api/websites", params={"org_id": org_a}, headers=auth(b["token"]))
    assert listing.status_code == 404


def test_viewer_cannot_start_scan():
    from app.auth import create_token, hash_password
    from app.db import SessionLocal
    from app.models import Membership, User

    a = register("owner3@example.com")
    org = a["organization_id"]
    site = client.post("/api/websites", params={"org_id": org}, headers=auth(a["token"]), json={"url": "https://8.8.4.4"}).json()
    db = SessionLocal()
    viewer = User(email="viewer@example.com", name="V", password_hash=hash_password(PASSWORD))
    db.add(viewer)
    db.flush()
    db.add(Membership(organization_id=org, user_id=viewer.id, role="viewer"))
    db.commit()
    viewer_id = viewer.id
    db.close()
    token = create_token(viewer_id)
    r = client.post(f"/api/websites/{site['id']}/scan", headers=auth(token))
    assert r.status_code == 403
