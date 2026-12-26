# Copyright (c) 2026 CHWMQ
# GitHub: https://github.com/chwmq
# Website: https://chwmq.github.io

from __future__ import annotations

from typing import Any


class ServiceError(Exception):
    def __init__(
        self,
        code: str,
        title: str,
        message: str,
        hint: str = "",
        http_status: int = 400,
        retryable: bool = False,
        meta: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.title = title
        self.message = message
        self.hint = hint
        self.http_status = http_status
        self.retryable = retryable
        self.meta = meta or {}

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "code": self.code,
            "title": self.title,
            "message": self.message,
            "hint": self.hint,
            "retryable": self.retryable,
        }
        if self.meta:
            data["meta"] = self.meta
        return data
