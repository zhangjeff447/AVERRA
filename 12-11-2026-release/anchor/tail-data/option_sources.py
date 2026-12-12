"""Read-only 15:30 QQQ option evidence, independent of the frozen M1 model."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import hashlib
import json
import re
import stat
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

HOST = "https://webapi.moomoo.com"
BASE = "/api/v1.0/quote/US.QQQ/"
ROUTES = {
    "gamma": BASE + "option-gamma-exposure",
    "volume_distribution": BASE + "option-trade-interest-distribution?data_type=VOLUME",
    "open_interest_distribution": BASE + "option-trade-interest-distribution?data_type=OPEN_INTEREST",
    "option_statistics": BASE + "option-chain-statistic",
    "iv_hv": BASE + "option-underlying-his-volatility?count=60",
    "iv_smile": BASE + "option-iv-smile",
}
TOKEN_ROUTE = "/oauth2/token"
NEWS_ROUTES = {s: f"/api/v1.0/news/by-security?code=US.{s}&page_size=5" for s in ("QQQ", "SMH")}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(route, *, token=None, form=None):
    if (route == TOKEN_ROUTE and form is not None and token is None):
        data = urlencode(form).encode()
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
    elif (route in ROUTES.values() or route in NEWS_ROUTES.values()) and token and form is None:
        data = None
        headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    else:
        raise ValueError("route_not_allowed")
    with build_opener(NoRedirect()).open(Request(HOST + route, data=data, headers=headers), timeout=6) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("option_response_too_large")
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def access_token(grant_path, now, getter=request):
    if grant_path.is_symlink() or stat.S_IMODE(grant_path.stat().st_mode) != 0o600:
        raise ValueError("grant_permissions")
    grant = json.loads(grant_path.read_text())
    if grant.get("scope") != "quote:read":
        raise ValueError("quote_read_required")
    if grant["expires_at"] > now.timestamp() + 60:
        return grant["access_token"]
    result, _ = getter(TOKEN_ROUTE, form=dict(grant_type="refresh_token",
                      refresh_token=grant["refresh_token"], client_id=grant["client_id"]))
    scopes = {scope for scope in result["scope"].split() if not re.fullmatch(r"accid:(?:[0-9]+|\*)", scope)}
    if scopes != {"quote:read"} or result.get("token_type", "").lower() != "bearer" or not result.get("access_token"):
        raise ValueError("quote_refresh_failed")
    return result["access_token"]


def collect_moomoo(path, now, getter=request, clock=None):
    try:
        token = access_token(path, now, getter)
    except HTTPError as exc:
        return dict(status=f"MOOMOO_AUTH_HTTP_{exc.code}")
    except (OSError, ValueError, KeyError, TypeError):
        return dict(status="MOOMOO_AUTH_UNAVAILABLE")

    def get_route(pair):
        name, route = pair
        try:
            response, digest = getter(route, token=token)
            if response.get("ret_code") != 0 or not response.get("data"):
                return name, dict(status="UNAVAILABLE", provider_code=response.get("ret_code"))
            payload = response["data"]
            result = dict(status="OK", sha256=digest, data=payload)
            if name == "option_statistics":
                # The same per-expiry chain statistics provide the raw IV term structure.
                result["term_structure"] = [
                    {k: row[k] for k in ("strike_date", "iv", "expected_move") if k in row}
                    for row in payload.get("items", []) if "strike_date" in row and "iv" in row]
            if clock:
                result["received_at"] = clock().isoformat()
            return name, result
        except HTTPError as exc:
            return name, dict(status=f"HTTP_{exc.code}")
        except (OSError, ValueError, KeyError, TypeError):
            return name, dict(status="UNAVAILABLE")

    with ThreadPoolExecutor(max_workers=3) as pool:
        features = dict(pool.map(get_route, ROUTES.items()))
    return dict(status="OK" if all(v["status"] == "OK" for v in features.values()) else "PARTIAL",
                features=features)
