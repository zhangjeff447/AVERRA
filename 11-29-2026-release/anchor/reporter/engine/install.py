"""Development candidate: deployment requires a separately authorized future stage."""
import subprocess
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT/'runtime'),str(ROOT/'frozen')]
from common import verify,read,sha

def install():
    verify();a=read(ROOT/'outputs/phase1-acceptance.json')
    if a.get('status')!='PASS' or not a.get('deploy_allowed') or a.get('release_hash')!=sha(ROOT/'release-manifest.json'):
        raise ValueError('phase1_not_passed_no_deployment')
    raise PermissionError('v321_development_only_deployment_not_authorized')

if __name__=='__main__':install()
