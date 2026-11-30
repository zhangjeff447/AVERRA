"""Refresh the existing Robinhood grant after an authenticated read rejects it."""
import fcntl
import json
import os
import tempfile
import time
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def refresh_rejected(config, server_name, url, rejected_token):
    path = config.with_name(".credentials.json")
    # Lock the refresh across Anchor processes without logging or copying the grant.
    fd = os.open(path.with_name(".anchor-oauth.lock"), os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.stat().st_mode & 0o077:
            raise RuntimeError('robinhood_mcp_credentials_permissions')
        original = path.read_bytes()
        credentials = json.loads(original)
        matches = [record for record in credentials.values()
                   if isinstance(record, dict) and record.get('server_name') == server_name
                   and record.get('server_url') == url]
        if len(matches) != 1:
            raise RuntimeError('robinhood_mcp_oauth_missing_or_ambiguous')
        record, = matches
        token = record.get('access_token')
        expires = record.get('expires_at')
        if (token and token != rejected_token and isinstance(expires, (int, float))
                and expires > (time.time() + 300) * 1000):
            return token
        refresh, client = record.get('refresh_token'), record.get('client_id')
        if not isinstance(refresh, str) or not refresh or not isinstance(client, str) or not client:
            raise RuntimeError('robinhood_mcp_oauth_refresh_unavailable')
        request = Request('https://api.robinhood.com/oauth2/token/',
                          data=urlencode(dict(grant_type='refresh_token', refresh_token=refresh,
                                              client_id=client, resource=url)).encode(),
                          headers={'Content-Type':'application/x-www-form-urlencoded', 'Accept':'application/json'})
        with build_opener(NoRedirect()).open(request, timeout=20) as response:
            result = json.loads(response.read(128_000))
        access = result.get('access_token')
        refresh = result.get('refresh_token', refresh)
        duration = result.get('expires_in')
        if (not isinstance(access, str) or not access or access == rejected_token
                or not isinstance(refresh, str) or not refresh or type(duration) not in (int, float) or not duration > 0):
            raise RuntimeError('robinhood_mcp_oauth_refresh_invalid')
        if path.read_bytes() != original:
            raise RuntimeError('robinhood_mcp_oauth_cache_changed_during_refresh')
        record.update(access_token=access, refresh_token=refresh,
                      expires_at=int((time.time() + duration) * 1000))
        temp_fd, temporary = tempfile.mkstemp(prefix='.credentials-', dir=path.parent)
        try:
            with os.fdopen(temp_fd, 'w', encoding='utf-8') as stream:
                json.dump(credentials, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return access
