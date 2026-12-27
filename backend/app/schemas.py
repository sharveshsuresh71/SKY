from datetime import datetime

from pydantic import BaseModel, EmailStr, Field


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    name: str = Field(default="", max_length=120)
    organization_name: str = Field(default="My workspace", min_length=1, max_length=120)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)


class UserOut(BaseModel):
    id: str
    email: str
    name: str


class AuthOut(BaseModel):
    token: str
    user: UserOut
    organization_id: str


class WebsiteIn(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    name: str = Field(default="", max_length=120)


class WebsiteOut(BaseModel):
    id: str
    url: str
    host: str
    name: str
    status: str
    created_at: datetime
    latest_score: float | None = None
    latest_scan_status: str | None = None
    latest_scan_at: datetime | None = None
    open_issues: int = 0
    pages_crawled: int = 0
    links_checked: int = 0
    broken_links: int = 0
    health_status: str = "not_scanned"
