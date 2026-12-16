"""Pydantic request/response models for the HTTP API."""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel


class MessageItem(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    message: str
    history: Optional[List[MessageItem]] = []
    session_id: Optional[str] = None
    user_id: Optional[str] = None
    tags: Optional[List[str]] = None


class ChatResponse(BaseModel):
    response: str
    role: str = "assistant"
