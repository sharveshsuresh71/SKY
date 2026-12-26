from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.auth import create_token, get_current_user, hash_password, verify_password
from app.db import get_db
from app.models import AuditLog, Membership, Organization, User
from app.ratelimit import client_key, limit
from app.schemas import AuthOut, LoginIn, RegisterIn, UserOut

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", response_model=AuthOut, status_code=201)
def register(body: RegisterIn, request: Request, db: Session = Depends(get_db)):
    limit(client_key(request, "register"), max_hits=5, window_seconds=3600)
    email = body.email.lower()
    if db.query(User).filter_by(email=email).first():
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists.")
    user = User(email=email, name=body.name.strip(), password_hash=hash_password(body.password))
    org = Organization(name=body.organization_name.strip() or "My workspace", plan="free")
    db.add_all([user, org])
    db.flush()
    db.add(Membership(organization_id=org.id, user_id=user.id, role="owner"))
    db.add(AuditLog(organization_id=org.id, user_id=user.id, action="user.registered", target=user.id))
    db.commit()
    return AuthOut(token=create_token(user.id), user=UserOut(id=user.id, email=user.email, name=user.name), organization_id=org.id)


@router.post("/login", response_model=AuthOut)
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    limit(client_key(request, "login"), max_hits=10, window_seconds=900)
    user = db.query(User).filter_by(email=body.email.lower()).first()
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Email or password is incorrect.")
    membership = db.query(Membership).filter_by(user_id=user.id).order_by(Membership.id).first()
    org_id = membership.organization_id if membership else ""
    return AuthOut(token=create_token(user.id), user=UserOut(id=user.id, email=user.email, name=user.name), organization_id=org_id)


@router.get("/me")
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = (
        db.query(Membership, Organization)
        .join(Organization, Organization.id == Membership.organization_id)
        .filter(Membership.user_id == user.id)
        .all()
    )
    return {
        "user": UserOut(id=user.id, email=user.email, name=user.name),
        "organizations": [{"id": o.id, "name": o.name, "plan": o.plan, "role": m.role} for m, o in rows],
    }
