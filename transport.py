"""Only connect to the locally selected HTTPS origin. No redirects or proxy discovery."""

from urllib.parse import urlsplit
import http.client
import json
import ssl


def endpoint(value):
    url = urlsplit(value)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.path not in ("", "/")
        or url.query
        or url.fragment
        or url.port == 0
        or any(c.isspace() for c in value)
    ):
        raise ValueError("Expected https://host[:port]")
    return "https://" + url.netloc


def post(config, data):
    url = urlsplit(endpoint(config["url"]))
    context = ssl.create_default_context(cafile=config.get("ca"))
    conn = http.client.HTTPSConnection(
        url.hostname,
        url.port,
        context=context,
        timeout=105 if data["op"] == "wait" else 30,
    )
    try:
        conn.request(
            "POST",
            "/gptalk",
            json.dumps(data).encode(),
            {"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        if resp.status != 200:
            raise OSError("Unexpected HTTP response")
        result = json.loads(resp.read(15 * 1024 * 1024))
        if not isinstance(result, dict):
            raise ValueError("Invalid server response")
        return result
    except http.client.HTTPException as exc:
        raise OSError("Connection failed") from exc
    finally:
        conn.close()
