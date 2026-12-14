"""Password-protected comparison of the owner's trusted PDFs."""
import base64
import binascii
from hmac import compare_digest
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from flask import Blueprint, Response, jsonify, request, send_from_directory

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "private_web"
MAX_FILE_BYTES = 1_310_720
MAX_REQUEST_BYTES = 3_600_000
private = Blueprint("private_pdf_compare", __name__, url_prefix="/private")


class InvalidRequest(ValueError):
    pass


def review(reason, status=200):
    return jsonify(status="review_needed", reason=reason, changes=[]), status


@private.before_request
def authorized():
    secret = os.environ.get("PDF_GATE_ACCESS_TOKEN", "")
    if len(secret) < 32 or not secret.isascii():
        return review("Private PDF comparison is disabled.", 503)
    auth = request.authorization
    if (auth is None or auth.type != "basic" or auth.username != "pdfgate"
            or not compare_digest((auth.password or "").encode(), secret.encode())):
        return Response("Private PDF Table Gate", status=401,
                        headers={"WWW-Authenticate": 'Basic realm="Private PDF Table Gate", charset="UTF-8"'})


@private.after_request
def private_cache(response):
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@private.get("/")
def index():
    return send_from_directory(ASSETS, "index.html")


@private.get("/app.js")
def script():
    return send_from_directory(ASSETS, "app.js", mimetype="text/javascript")


@private.get("/style.css")
def style():
    return send_from_directory(ASSETS, "style.css")


def selection(value, *, optional=False):
    if optional and value is None:
        return None
    if type(value) is not int or not 1 <= value <= 500:
        raise InvalidRequest("Page and table numbers must be whole numbers from 1 to 500.")
    return value


def decode_side(side):
    if not isinstance(side, dict) or set(side) != {"pdf", "page", "table"}:
        raise InvalidRequest("Choose a PDF and a page for each version.")
    encoded = side["pdf"]
    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_FILE_BYTES + 2) // 3):
        raise InvalidRequest("Each PDF must be at most 1.25 MiB.")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise InvalidRequest("Could not read the uploaded file.") from None
    if len(raw) > MAX_FILE_BYTES:
        raise InvalidRequest("Each PDF must be at most 1.25 MiB.")
    if not raw.startswith(b"%PDF-"):
        raise InvalidRequest("Choose a valid PDF for both versions.")
    return raw, selection(side["page"]), selection(side["table"], optional=True)


@private.post("/compare")
def compare_uploads():
    # A remote origin cannot set this header without CORS permission; none is granted.
    if request.headers.get("X-PDFGate-Request") != "compare-v1":
        return review("Open the private dashboard and submit the form there.", 403)
    if not request.is_json or request.content_length is None:
        return review("Expected a bounded JSON request.", 415)
    if request.content_length > MAX_REQUEST_BYTES:
        return review("The comparison exceeds the request size limit.", 413)
    try:
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or set(body) != {"before", "after"}:
            raise InvalidRequest("Choose a PDF for both versions.")
        before, after = decode_side(body["before"]), decode_side(body["after"])
    except (InvalidRequest, RecursionError) as exc:
        reason = str(exc) if isinstance(exc, InvalidRequest) else "The request is not valid."
        return review(reason, 400)
    with TemporaryDirectory(prefix="pdf-gate-private-") as folder:
        path = Path(folder)
        (path / "before.pdf").write_bytes(before[0])
        (path / "after.pdf").write_bytes(after[0])
        command = [sys.executable, str(ROOT / "private_worker.py"), str(path),
                   str(before[1]), str(before[2] or 0), str(after[1]), str(after[2] or 0)]
        # Do not pass the access token or unrelated deployment variables to the parser.
        # The worker still shares the hosting environment; this is not a sandbox.
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TMPDIR", "PYTHONPATH", "LD_LIBRARY_PATH")
               if k in os.environ}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        try:
            output = subprocess.run(command, env=env, cwd=ROOT, capture_output=True,
                                    timeout=12, check=False)
            if output.returncode or len(output.stdout) > 2_000_000:
                return review("Extraction exceeded its limits or the PDF could not be read.")
            result = json.loads(output.stdout)
        except subprocess.TimeoutExpired:
            return review("Extraction timed out. Try a simpler PDF page.")
        except (OSError, ValueError):
            return review("The comparison could not be completed.")
    return jsonify(result)
