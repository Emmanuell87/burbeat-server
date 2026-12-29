# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""What this server uses of FastAPI, on Starlette alone.

FastAPI needs pydantic-core, a compiled piece nobody makes for Android. The
server asks little of it: paths, a few checked parameters, a JSON body. This
goes first in the phone's path; the PC goes on with the real one, and
tests/test_phone_lite.py asks both the same things.
"""

from __future__ import annotations

import inspect
import json
from typing import Any, get_type_hints

from pydantic import MISSING, BaseModel, Checked, Invalid, convert
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as _HTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

__all__ = ["APIRouter", "FastAPI", "HTTPException", "Query", "Request", "Response"]


class HTTPException(_HTTPException):
    def __init__(self, status_code: int, detail: Any = None, headers=None) -> None:
        super().__init__(status_code, detail, headers)


def Query(default: Any = MISSING, **limits: Any) -> Any:
    return Checked(default, **limits)


def _endpoint(function, status_code: int):
    hints = get_type_hints(function)
    hints.pop("return", None)
    parameters = [
        (name, hints.get(name, str), p.default)
        for name, p in inspect.signature(function).parameters.items()
    ]
    waits = inspect.iscoroutinefunction(function)

    async def arguments(request: Request) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name, kind, default in parameters:
            if kind is Request:
                out[name] = request
            elif isinstance(kind, type) and issubclass(kind, BaseModel):
                try:
                    body = json.loads(await request.body())
                except ValueError as exc:
                    raise Invalid("body", "not JSON") from exc
                if not isinstance(body, dict):
                    raise Invalid("body", "not an object")
                out[name] = kind(**body)
            else:
                rule = default if isinstance(default, Checked) else Checked(
                    MISSING if default is inspect.Parameter.empty else default
                )
                given = request.path_params.get(name, request.query_params.get(name, MISSING))
                out[name] = rule.check(name, kind, given, text=True)
        return out

    async def endpoint(request: Request) -> Response:
        try:
            asked = await arguments(request)
        except Invalid as exc:
            return JSONResponse({"detail": [exc.as_dict()]}, status_code=422)
        answer = await (
            function(**asked) if waits else run_in_threadpool(function, **asked)
        )
        if isinstance(answer, Response):
            return answer
        return JSONResponse(answer, status_code=status_code)

    return endpoint


class _Routes:
    """The decorators, for an app and for a router."""

    def _add(self, route: Route) -> None:
        raise NotImplementedError

    def api_route(self, path: str, *, methods: list[str], status_code: int = 200):
        def add(function):
            route = Route(path, _endpoint(function, status_code), methods=methods)
            route.methods = set(methods)  # Starlette adds HEAD to every GET
            self._add(route)
            return function

        return add

    def get(self, path: str, **more):
        return self.api_route(path, methods=["GET"], **more)

    def post(self, path: str, **more):
        return self.api_route(path, methods=["POST"], **more)

    def put(self, path: str, **more):
        return self.api_route(path, methods=["PUT"], **more)

    def patch(self, path: str, **more):
        return self.api_route(path, methods=["PATCH"], **more)

    def delete(self, path: str, **more):
        return self.api_route(path, methods=["DELETE"], **more)


class APIRouter(_Routes):
    def __init__(self) -> None:
        self.routes: list[Route] = []

    def _add(self, route: Route) -> None:
        self.routes.append(route)


async def _refused(request: Request, exc: _HTTPException) -> Response:
    return JSONResponse({"detail": exc.detail}, exc.status_code, headers=exc.headers)


class FastAPI(_Routes):
    """The ASGI app. (Starlette's own `routes` and `middleware` stay inside.)"""

    def __init__(self, **_: Any) -> None:
        self._app = Starlette(exception_handlers={_HTTPException: _refused})

    def _add(self, route: Route) -> None:
        self._app.router.routes.append(route)

    def include_router(self, router: APIRouter) -> None:
        self._app.router.routes.extend(router.routes)

    def middleware(self, kind: str):
        assert kind == "http"

        def add(function):
            self._app.add_middleware(BaseHTTPMiddleware, dispatch=function)
            return function

        return add

    async def __call__(self, scope, receive, send) -> None:
        await self._app(scope, receive, send)
