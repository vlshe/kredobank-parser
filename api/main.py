"""Serve the Kredobank statement parser over HTTP."""

from http import HTTPStatus
from typing import Annotated

from anyio import CapacityLimiter, to_thread
from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse

from api.kredobank import StatementError, parse_kredobank

MAX_PAYLOAD_BYTES = 10 * 1024 * 1024
MAGIC_BYTES = {"xlsx": b"PK", "pdf": b"%PDF"}

app = FastAPI()
# Do not run PDF parser calls concurrently in one process.
parse_limiter = CapacityLimiter(1)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    """Return the status of the API."""
    return {"status": "ok"}


@app.post("/v1/kredobank/parse")
async def parse(
    request: Request, file_format: Annotated[str, Query(alias="format")] = ""
) -> JSONResponse:
    """Parse a raw PDF or XLSX request body."""
    magic = MAGIC_BYTES.get(file_format)
    if magic is None:
        return JSONResponse(
            {"error": "unsupported_format"}, status_code=HTTPStatus.UNPROCESSABLE_ENTITY
        )

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_PAYLOAD_BYTES:
            return JSONResponse(
                {"error": "payload_too_large"}, status_code=HTTPStatus.REQUEST_ENTITY_TOO_LARGE
            )
        body.extend(chunk)

    if not body.startswith(magic):
        return JSONResponse(
            {"error": "invalid_magic_bytes"}, status_code=HTTPStatus.UNPROCESSABLE_ENTITY
        )

    try:
        result = await to_thread.run_sync(parse_kredobank, body, file_format, limiter=parse_limiter)
    except StatementError as exc:
        error = {"error": exc.code}
        if exc.detail is not None:
            error["detail"] = exc.detail
        return JSONResponse(error, status_code=HTTPStatus.UNPROCESSABLE_ENTITY)

    return JSONResponse(result)
