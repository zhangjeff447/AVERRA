"""Enforce analyst I/O separation without changing either frozen analyst."""
import json,os,runpy,sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

def install_guard(own):
    own=Path(own).resolve();frozen=(ROOT/'frozen').resolve()
    allowed=[own,frozen,Path(sys.base_prefix).resolve(),Path(sys.prefix).resolve(),Path('/opt/homebrew').resolve(),Path('/System/Library'),Path('/usr/lib'),Path('/dev/null'),Path('/dev/urandom')]
    # Only interpreter libraries may be shared. All workspace/account paths and
    # the peer's memory are inaccessible through Python file APIs.
    def audit(name,args):
        if name.startswith(('socket.','subprocess.','os.system','os.posix_spawn','ctypes.dlopen')):
            raise PermissionError('analyst_network_or_process_denied')
        if name=='open':
            path,mode,flags=args
            if isinstance(path,int):return
            p=Path(path).resolve();writing=isinstance(mode,str) and any(x in mode for x in 'wax+') or isinstance(flags,int) and flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC)
            if writing and not p.is_relative_to(own):raise PermissionError('analyst_write_denied')
            if not any(p==q or p.is_relative_to(q) for q in allowed):raise PermissionError('analyst_read_denied')
        if name=='sqlite3.connect' and args[0]!=':memory:':
            if not Path(args[0]).resolve().is_relative_to(own):raise PermissionError('analyst_database_denied')
        if name in ('os.mkdir','os.remove','os.rmdir','os.rename'):
            paths=args[:2] if name=='os.rename' else args[:1]
            if any(not Path(p).resolve().is_relative_to(own) for p in paths):raise PermissionError('analyst_mutation_denied')
    sys.addaudithook(audit)

if __name__=='__main__':
    role,path=sys.argv[1:]
    Path(path).parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    # Preload the C-backed standard modules before denying dynamic libraries.
    import sqlite3,hashlib,datetime,math,statistics,decimal
    sys.path.insert(0,str(ROOT/'frozen'))
    install_guard(Path(path).parent)
    runpy.run_module('etf.dual.worker',run_name='__main__')
