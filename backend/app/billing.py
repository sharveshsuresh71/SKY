"""Stripe billing. Plan changes happen only from verified webhook events,
never from the frontend."""

import hashlib
import hmac
import time

import httpx
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Organization, StripeEvent

PRICE_TO_PLAN = {}


def price_map() -> dict[str, str]:
    m = {}
    if settings.stripe_price_pro:
        m[settings.stripe_price_pro] = "pro"
    if settings.stripe_price_agency:
        m[settings.stripe_price_agency] = "agency"
    return m


def verify_signature(payload: bytes, header: str, secret: str, tolerance: int = 300, now: int | None = None) -> bool:
    """Stripe-Signature: t=<unix>,v1=<hex hmac sha256 of "t.payload">."""
    if not header or not secret:
        return False
    parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
    try:
        ts = int(parts["t"])
    except (KeyError, ValueError):
        return False
    current = int(time.time()) if now is None else now
    if abs(current - ts) > tolerance:
        return False
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    signatures = [v for k, v in (p.split("=", 1) for p in header.split(",") if "=" in p) if k == "v1"]
    return any(hmac.compare_digest(expected, s) for s in signatures)


def create_checkout_session(org: Organization, plan: str, success_url: str, cancel_url: str) -> str:
    if not settings.stripe_secret_key:
        raise RuntimeError("Billing is not configured.")
    price = settings.stripe_price_pro if plan == "pro" else settings.stripe_price_agency
    if not price:
        raise RuntimeError("That plan is not available.")
    data = {
        "mode": "subscription",
        "line_items[0][price]": price,
        "line_items[0][quantity]": "1",
        "success_url": success_url,
        "cancel_url": cancel_url,
        "client_reference_id": org.id,
        "metadata[organization_id]": org.id,
        "metadata[plan]": plan,
    }
    r = httpx.post("https://api.stripe.com/v1/checkout/sessions", data=data,
                   headers={"Authorization": f"Bearer {settings.stripe_secret_key}"}, timeout=20)
    r.raise_for_status()
    return r.json()["url"]


def apply_event(db: Session, event: dict) -> str:
    """Idempotent: a repeated event id is ignored."""
    event_id = event["id"]
    if db.get(StripeEvent, event_id):
        return "duplicate"
    db.add(StripeEvent(id=event_id, type=event["type"]))
    obj = event.get("data", {}).get("object", {})
    result = "ignored"
    if event["type"] == "checkout.session.completed":
        org = db.get(Organization, obj.get("client_reference_id") or obj.get("metadata", {}).get("organization_id", ""))
        plan = obj.get("metadata", {}).get("plan", "")
        if org and plan in {"pro", "agency"}:
            org.plan = plan
            org.stripe_customer_id = obj.get("customer")
            org.stripe_subscription_id = obj.get("subscription")
            result = f"plan set to {plan}"
    elif event["type"] == "customer.subscription.deleted":
        org = db.query(Organization).filter_by(stripe_subscription_id=obj.get("id")).first()
        if org:
            org.plan = "free"
            org.stripe_subscription_id = None
            result = "downgraded to free"
    db.commit()
    return result
