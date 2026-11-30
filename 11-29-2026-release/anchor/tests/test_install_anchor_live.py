import pytest

from install_anchor_live import switch


def test_install_failure_disarms_and_restores_previous_service(tmp_path):
    plist,profiles,marker,paused = (tmp_path/n for n in ('plist','profiles','enabled','paused'))
    plist.write_bytes(b'old job')
    profiles.write_bytes(b'old profile')
    ledger = tmp_path/'journal.sqlite'
    ledger.write_bytes(b'prior state')
    calls = []

    def verify():
        assert marker.read_bytes() == b'arm'
        assert paused.exists()
        assert plist.read_bytes() == b'new job'
        raise ValueError('injected health failure')

    with pytest.raises(ValueError,match='injected health failure'):
        switch(plist=plist,profiles=profiles,marker=marker,paused=paused,
               old_plist=b'old job',old_profiles=b'old profile',new_plist=b'new job',new_profiles=b'new profile',
               activate=b'arm',stop=lambda:calls.append('stop'),start=lambda:calls.append('start'),verify=verify)
    assert calls == ['stop','start','stop','start']
    assert plist.read_bytes()==b'old job' and profiles.read_bytes()==b'old profile'
    assert not marker.exists() and not paused.exists() and ledger.read_bytes()==b'prior state'
