from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class LoginRequest(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=1024)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    display_name: str
    is_admin: bool


class LoginResponse(BaseModel):
    token: str
    expires_at: datetime
    user: UserOut


class ResourceStatus(BaseModel):
    samples: int
    window_start: datetime | None
    cpu_p95: float | None
    mem_p95: float | None
    mem_avg: float | None
    enough_data: bool
    at_risk: bool


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    disclaimer: str
    database: bool
    redis: bool
    worker_last_heartbeat: datetime | None
    worker_alive: bool
