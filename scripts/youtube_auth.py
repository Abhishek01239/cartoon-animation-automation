#!/usr/bin/env python3
"""Generate a YouTube OAuth token JSON for GitHub Secrets.

Run this locally once with a Google Desktop OAuth client secret file. The
output token JSON contains secrets: store it only in GitHub Secrets as
``YOUTUBE_TOKEN_JSON`` and do not commit it.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import parse_qs, urlencode, urlparse

import requests

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
DEFAULT_REDIRECT_URI = "http://localhost:8080/"
DEFAULT_AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"


def _client_parts(data: Mapping[str, Any]) -> Mapping[str, Any]:
    for key in ("installed", "web"):
        nested = data.get(key)
        if isinstance(nested, dict):
            return nested
    return data


def load_client_secret(path: str | None = None, env: Mapping[str, str] | None = None) -> dict[str, str]:
    env = os.environ if env is None else env
    if path:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    elif env.get("YOUTUBE_CLIENT_SECRET_JSON"):
        data = json.loads(str(env["YOUTUBE_CLIENT_SECRET_JSON"]))
    else:
        raise RuntimeError("Provide --client-secret-file or set YOUTUBE_CLIENT_SECRET_JSON")
    client = _client_parts(data)
    client_id = str(client.get("client_id") or "")
    client_secret = str(client.get("client_secret") or "")
    if not client_id or not client_secret:
        raise RuntimeError("Client secret JSON must contain client_id and client_secret")
    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "auth_uri": str(client.get("auth_uri") or DEFAULT_AUTH_URI),
        "token_uri": str(client.get("token_uri") or DEFAULT_TOKEN_URI),
    }


def build_authorization_url(client_id: str, redirect_uri: str = DEFAULT_REDIRECT_URI, auth_uri: str = DEFAULT_AUTH_URI) -> str:
    query = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
        }
    )
    return f"{auth_uri}?{query}"


def extract_code(value: str) -> str:
    value = value.strip()
    if "code=" in value:
        parsed = urlparse(value)
        codes = parse_qs(parsed.query).get("code") or []
        if codes:
            return codes[0]
    return value


def exchange_code(
    client: Mapping[str, str],
    code: str,
    redirect_uri: str = DEFAULT_REDIRECT_URI,
    session: Any | None = None,
) -> dict[str, Any]:
    session = session or requests.Session()
    response = session.post(
        client.get("token_uri") or DEFAULT_TOKEN_URI,
        data={
            "code": extract_code(code),
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
        timeout=30,
    )
    if response.status_code != 200:
        try:
            data = response.json()
            message = str(data.get("error_description") or data.get("error") or "")
        except Exception:
            message = str(getattr(response, "text", "") or "")[:200]
        raise RuntimeError(f"OAuth code exchange failed (HTTP {response.status_code}): {message}")
    data = response.json()
    if not data.get("refresh_token"):
        raise RuntimeError("Google did not return a refresh_token. Remove prior app access and try again so consent is shown.")
    return {
        "token": data.get("access_token"),
        "refresh_token": data["refresh_token"],
        "token_uri": client.get("token_uri") or DEFAULT_TOKEN_URI,
        "client_id": client["client_id"],
        "client_secret": client["client_secret"],
        "scopes": SCOPES,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate YOUTUBE_TOKEN_JSON for cartoon uploads")
    parser.add_argument("--client-secret-file", help="Path to Google OAuth client_secret.json")
    parser.add_argument("--out", default="youtube_token.json")
    parser.add_argument("--redirect-uri", default=DEFAULT_REDIRECT_URI)
    args = parser.parse_args()

    client = load_client_secret(args.client_secret_file)
    print("Open this URL, sign in as the YouTube channel owner, and approve access:")
    print(build_authorization_url(client["client_id"], redirect_uri=args.redirect_uri, auth_uri=client["auth_uri"]))
    code = input("Paste the authorization code or the full redirected URL: ")
    token = exchange_code(client, code, redirect_uri=args.redirect_uri)
    out = Path(args.out)
    out.write_text(json.dumps(token, indent=2), encoding="utf-8")
    print(f"Wrote {out}. Store its contents in the GitHub secret YOUTUBE_TOKEN_JSON; do not commit it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
