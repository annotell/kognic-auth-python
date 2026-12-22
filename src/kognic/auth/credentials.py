from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class ApiCredentials:
    client_id: str
    client_secret: str
    email: str
    user_id: int
    issuer: str
    name: str = "API Credentials"
    created: datetime | None = None
    expires: datetime | None = None
    scopes: list[str] = field(default_factory=list)
