"""Typed schemas for the decision router and vision grounding."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class RouteDecision(BaseModel):
    """Output of the fast decision router."""

    mode: Literal["chat", "act"] = Field(
        default="act",
        description="chat = answer from knowledge/conversation, nothing on the computer needed. act = needs the computer (apps, files, web, screen, system, memory).",
    )
    domain: Literal["fast_deterministic", "terminal", "browser", "apps_system", "files", "productivity", "gui_navigation", "multi_domain", "chat"] = "multi_domain"
    needs_screen: bool = Field(default=False, description="True when the request refers to what is on the screen right now")
    complexity: Literal["simple", "standard", "complex"] = "standard"
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    reason_he: str = ""
    router_engine: str = ""
    latency_ms: int = 0


class FastAction(BaseModel):
    """A Tier-0 single action recognised without any model call."""

    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    title_he: str
    spoken_he: str = ""


class VisionLocateResult(BaseModel):
    found: bool = False
    element_ref: int | None = Field(default=None, description="Set-of-Mark tag [N] if the target matches one")
    x: int = 0
    y: int = 0
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    reason: str = ""
