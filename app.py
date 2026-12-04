"""
SnapVault Media Portal - PakRetail Logistics
--------------------------------------------
A stateless Flask app:
  GET  /        -> gallery of receipts from a PRIVATE S3 bucket (presigned URLs)
                   + the server (hostname / private IP) that served the request
  POST /upload  -> uploads an image to S3 (credentials come from the EC2 IAM Role)
  GET  /health  -> {"status": "healthy", "server": ...} for the ALB health check

Nothing is stored on local disk, so any server behind the load balancer
can answer any request.
"""

import os
import socket
import uuid
import urllib.request
from datetime import datetime, timezone

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, render_template, request, url_for
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.utils import secure_filename

load_dotenv()

# ---------- Settings (from .env or environment) ----------
S3_BUCKET_NAME = os.getenv("S3_BUCKET_NAME", "")
AWS_REGION = os.getenv("AWS_REGION", "ap-south-1")
PORT = int(os.getenv("PORT", "5000"))
S3_PREFIX = "receipts/"
URL_EXPIRY_SECONDS = 3600          # presigned links are valid for 1 hour
MAX_IMAGES_ON_PAGE = 24
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp"}

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024   # 10 MB (matches Nginx)

# boto3 finds credentials by itself: on EC2 it uses the IAM Instance Profile.
# We NEVER put access keys in code.
# Regional endpoint + SigV4 = presigned URLs work right away in any region.
s3 = boto3.client(
    "s3",
    region_name=AWS_REGION,
    endpoint_url=f"https://s3.{AWS_REGION}.amazonaws.com",
    config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
)


# ---------- Which server am I? ----------
def _imds(path: str, token: str) -> str:
    req = urllib.request.Request(
        f"http://169.254.169.254/latest/meta-data/{path}",
        headers={"X-aws-ec2-metadata-token": token},
    )
    with urllib.request.urlopen(req, timeout=1) as resp:
        return resp.read().decode()


def get_server_info() -> dict:
    """Read hostname, private IP, instance ID and AZ from EC2 metadata (IMDSv2).
    Falls back to the local hostname when not running on EC2."""
    info = {
        "hostname": socket.gethostname(),
        "private_ip": "unknown",
        "instance_id": "local",
        "az": "local",
    }
    try:
        token_req = urllib.request.Request(
            "http://169.254.169.254/latest/api/token",
            method="PUT",
            headers={"X-aws-ec2-metadata-token-ttl-seconds": "21600"},
        )
        with urllib.request.urlopen(token_req, timeout=1) as resp:
            token = resp.read().decode()
        info["private_ip"] = _imds("local-ipv4", token)
        info["instance_id"] = _imds("instance-id", token)
        info["az"] = _imds("placement/availability-zone", token)
        # "ip-10-0-17-42.ap-south-1.compute.internal" -> "ip-10-0-17-42"
        info["hostname"] = _imds("local-hostname", token).split(".")[0]
    except Exception:
        try:
            info["private_ip"] = socket.gethostbyname(socket.gethostname())
        except Exception:
            pass
    return info


SERVER = get_server_info()   # read once at start-up, it never changes


# ---------- Helpers ----------
def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def list_receipts() -> list:
    """Newest images first, each with a short-lived presigned URL."""
    resp = s3.list_objects_v2(Bucket=S3_BUCKET_NAME, Prefix=S3_PREFIX)
    objects = [o for o in resp.get("Contents", []) if not o["Key"].endswith("/")]
    objects.sort(key=lambda o: o["LastModified"], reverse=True)

    images = []
    for obj in objects[:MAX_IMAGES_ON_PAGE]:
        url = s3.generate_presigned_url(
            "get_object",
            Params={"Bucket": S3_BUCKET_NAME, "Key": obj["Key"]},
            ExpiresIn=URL_EXPIRY_SECONDS,
        )
        images.append({
            "url": url,
            # key = receipts/<date>-<time>-<8 hex>-<original name> -> show original name
            "name": obj["Key"][len(S3_PREFIX):].split("-", 3)[-1],
            "size_kb": round(obj["Size"] / 1024, 1),
            "uploaded": obj["LastModified"].strftime("%d %b %Y, %H:%M UTC"),
        })
    return images


# ---------- Routes ----------
@app.route("/")
def index():
    images, error = [], None
    if not S3_BUCKET_NAME:
        error = "S3_BUCKET_NAME is not set. Add it to the .env file."
    else:
        try:
            images = list_receipts()
        except (BotoCoreError, ClientError) as exc:
            error = f"Could not read the S3 bucket: {exc}"

    return render_template(
        "index.html",
        images=images,
        server=SERVER,
        bucket=S3_BUCKET_NAME,
        region=AWS_REGION,
        error=error or request.args.get("error"),
        uploaded=request.args.get("uploaded"),
    )


@app.route("/upload", methods=["POST"])
def upload():
    # Messages travel in the URL (not in a server session), so the app stays
    # stateless: the redirect can land on ANY server behind the ALB.
    file = request.files.get("receipt")
    if file is None or file.filename == "":
        return redirect(url_for("index", error="Please choose an image first."))
    if not allowed_file(file.filename):
        return redirect(url_for("index", error="Only PNG, JPG, JPEG, GIF or WEBP images are allowed."))

    safe_name = secure_filename(file.filename) or "receipt.jpg"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    key = f"{S3_PREFIX}{stamp}-{uuid.uuid4().hex[:8]}-{safe_name}"

    try:
        s3.upload_fileobj(
            file,
            S3_BUCKET_NAME,
            key,
            ExtraArgs={
                "ContentType": file.mimetype or "application/octet-stream",
                "Metadata": {"uploaded-by-server": SERVER["private_ip"]},
            },
        )
    except (BotoCoreError, ClientError) as exc:
        return redirect(url_for("index", error=f"Upload failed: {exc}"))

    return redirect(url_for("index", uploaded=safe_name))


@app.route("/health")
def health():
    # Keep this fast and simple: the ALB calls it every few seconds.
    return jsonify(
        status="healthy",
        server=SERVER["hostname"],
        private_ip=SERVER["private_ip"],
        instance_id=SERVER["instance_id"],
        az=SERVER["az"],
    ), 200


@app.errorhandler(RequestEntityTooLarge)
def too_large(_exc):
    return redirect(url_for("index", error="File is too large. Maximum size is 10 MB."))


if __name__ == "__main__":
    # Local testing only. On EC2, Gunicorn runs the app (see deploy/setup.sh).
    app.run(host="0.0.0.0", port=PORT, debug=False)
