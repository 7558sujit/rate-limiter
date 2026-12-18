from typing import Literal

from pydantic import BaseModel, Field, model_validator


class RuleIn(BaseModel):
    tier: str = Field(min_length=1, max_length=50)
    route: str = Field(max_length=200, pattern=r"^(\*|/.*)$")
    algorithm: Literal["sliding_window", "token_bucket"] = "sliding_window"
    limit: int = Field(gt=0, le=100_000)
    window_seconds: int = Field(gt=0, le=86_400)
    burst: int = Field(default=0, ge=0, le=100_000)

    @model_validator(mode="after")
    def check_burst(self):
        if self.burst and self.algorithm != "token_bucket":
            raise ValueError("burst is only supported by token_bucket")
        if self.route != "*":
            self.route = "/" + self.route.strip("/")
        return self


class ClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    tier: str = Field(min_length=1, max_length=50)


class CheckIn(BaseModel):
    route: str = Field(pattern=r"^/", max_length=200)
