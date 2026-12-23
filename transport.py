"""Only connect to the locally selected origin. No redirects or proxy discovery."""

from urllib.parse import urlsplit
from ipaddress import IPv4Address, IPv4Network
import http.client
import json
import ssl


def endpoint(value):
    url = urlsplit(value)
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or url.username is not None
        or url.path not in ("", "/", "/gptalk")
        or url.query
        or url.fragment
        or url.port == 0
        or any(c.isspace() for c in value)
    ):
        raise ValueError("Expected an HTTPS origin or http://LAN-IP[:port]")
    if url.scheme == "http":
        ip = IPv4Address(url.hostname)
        if not any(
            ip in IPv4Network(net)
            for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")
        ):
            raise ValueError(
                "Plain HTTP only supports private IPv4 or loopback addresses"
            )
    return url.scheme + "://" + url.netloc


def post(config, data):
    url = urlsplit(endpoint(config["url"]))
    timeout = 105 if data["op"] in ("wait", "v2_wait") else 30
    if url.scheme == "http":
        if config.get("ca"):
            raise ValueError("HTTP cannot use a CA")
        conn = http.client.HTTPConnection(url.hostname, url.port, timeout=timeout)
    else:
        context = ssl.create_default_context(cafile=config.get("ca"))
        conn = http.client.HTTPSConnection(
            url.hostname, url.port, context=context, timeout=timeout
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
