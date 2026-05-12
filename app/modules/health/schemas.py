from pydantic import BaseModel


class ServiceStatus(BaseModel):
    postgres: str
    qdrant: str


class HealthResponse(BaseModel):
    status: str
    services: ServiceStatus
