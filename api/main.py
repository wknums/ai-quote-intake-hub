"""Launch from repository root: python -m uvicorn api.main:app."""

import logging
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException as StarletteHTTPException

from api import services
from api.quotes import create_mock_quote
from api.observability import RequestTelemetry, lifespan
from api.auth import authenticate
from api.config import ConfigurationError, get_settings
from api.validation import (
    MAX_BASE64_SIZE, MAX_FILE_SIZE, MAX_FILES, MAX_SCHEMA_SIZE,
    decode_document, validate_document, validate_schema,
)

logger = logging.getLogger(__name__)


def failure(status: int, message: str, headers=None) -> JSONResponse:
    return JSONResponse(
        status_code=status, content={"success": False, "data": None, "error": message},
        headers=headers,
    )


class RuntimeGuard:
    """Authenticate before parsing document bodies and cap streamed request sizes."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope["method"] == "GET" and scope["path"] in ("/health", "/"):
            await self.app(scope, receive, send)
            return
        try:
            settings = get_settings()
            headers = Headers(scope=scope)
            if len(headers.getlist("authorization")) > 1:
                raise HTTPException(401, "Exactly one bearer token is required")
            await run_in_threadpool(authenticate, headers.get("authorization"), settings)
            multi = scope["path"] in ("/extract", "/process-claim/multi-upload", "/multi-upload")
            limit = (
                MAX_FILES * MAX_FILE_SIZE + 2 * 1024 * 1024
                if multi else MAX_BASE64_SIZE + MAX_SCHEMA_SIZE + 65536
            )
            length = headers.get("content-length")
            if length is not None:
                try:
                    declared = int(length)
                except ValueError as exc:
                    raise HTTPException(400, "Invalid Content-Length") from exc
                if declared < 0:
                    raise HTTPException(400, "Invalid Content-Length")
                if declared > limit:
                    raise HTTPException(413, "Request body exceeds the allowed size")
            received = 0

            async def bounded_receive():
                nonlocal received
                message = await receive()
                if message["type"] == "http.request":
                    received += len(message.get("body", b""))
                    if received > limit:
                        raise HTTPException(413, "Request body exceeds the allowed size")
                return message

            await self.app(scope, bounded_receive, send)
        except ConfigurationError:
            logger.error("Runtime configuration is missing or invalid")
            await failure(503, "Server configuration is incomplete or invalid")(scope, receive, send)
        except HTTPException as exc:
            await failure(exc.status_code, str(exc.detail), exc.headers)(scope, receive, send)


app = FastAPI(
    title="Quote Intake API", version="1.0.0",
    docs_url=None, redoc_url=None, openapi_url=None,
    lifespan=lifespan,
)
app.add_middleware(RuntimeGuard)
app.add_middleware(RequestTelemetry)


@app.exception_handler(StarletteHTTPException)
async def handle_http_error(_request, exc):
    return failure(exc.status_code, str(exc.detail), exc.headers)


@app.exception_handler(RequestValidationError)
async def handle_validation_error(_request, _exc):
    # Pydantic's default error details can echo the entire document/token.
    return failure(422, "Invalid request fields or JSON body")


@app.exception_handler(services.UpstreamError)
async def handle_upstream_error(_request, exc):
    return failure(exc.status_code, str(exc))


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ClassifyRequest(StrictRequest):
    email_text: str = Field(min_length=1, max_length=65536)

    @field_validator("email_text")
    @classmethod
    def require_email_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Email text must not be blank")
        return value


class DocumentRequest(StrictRequest):
    document_base64: str = Field(min_length=1, max_length=MAX_BASE64_SIZE)
    filename: str = Field(default="document.pdf", min_length=1, max_length=255)


class OcrJsonRequest(DocumentRequest):
    target_schema: dict | str = Field(alias="schema")


class ClaimRequest(StrictRequest):
    image_base64: str = Field(min_length=1, max_length=MAX_BASE64_SIZE)
    filename: str = Field(default="claim_image.jpg", min_length=1, max_length=255)


class QuoteItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_number: int | None = Field(default=None, ge=1, le=100000)
    description: str = Field(min_length=1, max_length=500)
    make_model: str | None = Field(default=None, max_length=500)
    year: int | None = Field(default=None, ge=1886, le=2100)
    registration_or_identifier: str | None = Field(default=None, max_length=100)
    vin_or_serial: str | None = Field(default=None, max_length=100)
    sum_insured: Decimal = Field(gt=0, decimal_places=2, le=Decimal("100000000000"))


class QuoteRequest(StrictRequest):
    quote_reference: str = Field(min_length=1, max_length=200)
    insured_name: str = Field(min_length=1, max_length=200)
    requested_inception_date: str | None = None
    currency: str
    items: list[QuoteItem] = Field(min_length=1, max_length=500)

    @field_validator("requested_inception_date")
    @classmethod
    def valid_inception_date(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                date.fromisoformat(value)
            except ValueError as exc:
                raise ValueError("requested_inception_date must use YYYY-MM-DD") from exc
        return value

    @field_validator("currency")
    @classmethod
    def mock_currency(cls, value: str) -> str:
        if value != "ZAR":
            raise ValueError("The mock quote engine currently supports only ZAR")
        return value


def success(result: services.ExtractionResult) -> dict:
    return {
        "success": True, "data": result.data, "error": None,
        "confidence": {"score": result.confidence, "source": "model_self_reported", "calibrated": False},
        "ocr_confidence": result.ocr_confidence,
    }


def tool_response(content: dict, request: Request) -> dict | JSONResponse:
    # Text transport prevents the Entra connector from dropping JSON null fields.
    if request.headers.get("accept", "").lower() == "text/plain":
        return JSONResponse(content=content, media_type="text/plain")
    return content


@app.get("/health")
@app.get("/")
async def health():
    return {"status": "healthy", "service": "Quote Intake API", "version": "1.0.0"}


async def read_document(file: UploadFile) -> tuple[bytes, str]:
    content = await file.read(MAX_FILE_SIZE + 1)
    return validate_document(content, file.filename or "")


async def read_documents(files: list[UploadFile]) -> list[tuple[bytes, str]]:
    if not 1 <= len(files) <= MAX_FILES:
        raise HTTPException(400, "Provide between 1 and 20 documents")
    return [await read_document(file) for file in files]


def claim_schema() -> dict:
    path = Path(__file__).resolve().parents[1] / "schemas" / "claim.schema.json"
    return validate_schema(path.read_bytes())


@app.post("/process-claim/upload")
async def process_claim_upload(file: UploadFile = File(...)):
    document = await read_document(file)
    return success(await services.extract_documents([document], claim_schema()))


@app.post("/base64")
@app.post("/process-claim/base64")
async def process_claim_base64(request: ClaimRequest):
    document = decode_document(request.image_base64, request.filename)
    return success(await services.extract_documents([document], claim_schema()))


@app.post("/multi-upload")
@app.post("/process-claim/multi-upload")
async def process_claim_multi_upload(files: list[UploadFile] = File(...)):
    documents = await read_documents(files)
    return success(await services.extract_documents(documents, claim_schema()))


@app.post("/extract")
async def extract(files: list[UploadFile] = File(...), target_schema: str = Form(..., alias="schema")):
    target = validate_schema(target_schema)
    documents = await read_documents(files)
    return success(await services.extract_documents(documents, target))


async def structured_ocr(document: tuple[bytes, str], target: dict) -> dict:
    # Both adapters use the exact same native processing and final validation.
    content, ext = document
    result = await services.ocr_json(content, ext, target)
    return success(result)


@app.post("/ocr_json")
async def ocr_json(
    file: UploadFile = File(...),
    target_schema: str | None = Form(None, alias="schema"),
    schema_file: UploadFile | None = File(None),
):
    if (target_schema is None) == (schema_file is None):
        raise HTTPException(400, "Provide exactly one schema form field or schema_file")
    raw = await schema_file.read(MAX_SCHEMA_SIZE + 1) if schema_file is not None else target_schema
    assert raw is not None
    target = validate_schema(raw)
    return await structured_ocr(await read_document(file), target)


@app.post("/tools/ocr_json")
async def tool_ocr_json(request: OcrJsonRequest, http_request: Request):
    target = validate_schema(request.target_schema)
    document = decode_document(request.document_base64, request.filename)
    content = await structured_ocr(document, target)
    content["formatted_data"] = json.dumps(content["data"], ensure_ascii=False, indent=2)
    return tool_response(content, http_request)


@app.post("/tools/classify")
async def tool_classify(request: ClassifyRequest, http_request: Request):
    return tool_response(success(await services.classify_email(request.email_text)), http_request)


@app.post("/tools/ocr")
async def tool_ocr(request: DocumentRequest, http_request: Request):
    content, ext = decode_document(request.document_base64, request.filename)
    return tool_response(await services.ocr_text(content, ext), http_request)


@app.post("/tools/quote")
async def tool_quote(request: QuoteRequest, http_request: Request):
    payload = request.model_dump(mode="python")
    payload["items"] = [item.model_dump(mode="python") for item in request.items]
    return tool_response({"success": True, "data": create_mock_quote(payload), "error": None}, http_request)
