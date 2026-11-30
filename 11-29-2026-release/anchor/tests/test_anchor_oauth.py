from io import BytesIO
import json
import time
from urllib.error import HTTPError

import pytest

import anchor_oauth
from anchor_broker import AnchorReadTransport


class Rejected:
    def list_tools(self):
        raise HTTPError('https://example.invalid', 401, 'Unauthorized', {}, None)

    def call_tool(self, name, params):
        return self.list_tools()


class Working:
    def list_tools(self):
        return [{'name': 'get_accounts'}]

    def call_tool(self, name, params):
        return name


def test_rejected_discovery_refreshes_then_reads_on_new_transport():
    refreshes = []

    def recover():
        refreshes.append('refresh')
        return Working()

    transport = AnchorReadTransport(Rejected(), recover)
    assert transport.list_tools() == [{'name': 'get_accounts'}]
    assert transport.call_tool('get_accounts', {}) == 'get_accounts'
    with pytest.raises(PermissionError):
        transport.call_tool('review_equity_order', {})
    assert refreshes == ['refresh']


def test_second_401_latches_recovery_failure():
    refreshes = []

    def recover():
        refreshes.append('refresh')
        return Rejected()

    transport = AnchorReadTransport(Rejected(), recover)
    with pytest.raises(RuntimeError, match='authorization_recovery_failed:401'):
        transport.call_tool('get_accounts', {})
    with pytest.raises(RuntimeError, match='authorization_unavailable'):
        transport.list_tools()
    assert refreshes == ['refresh']


def test_future_cached_expiry_does_not_prevent_refresh_and_rotated_grant_is_saved(tmp_path, monkeypatch):
    config = tmp_path/'config.toml'
    path = tmp_path/'.credentials.json'
    url = 'https://example.invalid/mcp'
    grant = dict(server_name='robinhood', server_url=url, access_token='expired-early',
                 refresh_token='original-refresh', client_id='fixture', expires_at=(time.time()+3600)*1000)
    path.write_text(json.dumps({'grant':grant, 'other':{'ignored':True}}))
    path.chmod(0o600)
    sent = []

    class Endpoint:
        def open(self, request, timeout):
            sent.append(request.data)
            return BytesIO(b'{"access_token":"renewed","refresh_token":"rotated","expires_in":3600}')

    monkeypatch.setattr(anchor_oauth, 'build_opener', lambda *_: Endpoint())
    for _ in range(2):
        assert anchor_oauth.refresh_rejected(config, 'robinhood', url, 'expired-early') == 'renewed'
    assert len(sent) == 1 and b'grant_type=refresh_token' in sent[0]
    saved = json.loads(path.read_text())
    assert saved['other'] == {'ignored':True}
    assert saved['grant']['refresh_token'] == 'rotated'
    assert path.stat().st_mode & 0o077 == 0
