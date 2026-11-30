"""Short-lived analyst process; receives only its own input and memory path."""
import json,sys,hashlib
from pathlib import Path
from .store import locked

def main():
    role,path=sys.argv[1:];data=json.load(sys.stdin)
    if role=='A':from .agent_a import analyze
    elif role=='B':from .agent_b import analyze
    else:raise ValueError('role_invalid')
    files=[Path(analyze.__code__.co_filename)]
    if role=='B':files.append(Path(__file__).with_name('fundamentals.py'))
    code_hash=hashlib.sha256(b''.join(p.read_bytes() for p in files)).hexdigest()
    inputs=dict(data=data,code_hash=code_hash)
    print(json.dumps(locked(path,data['date'],inputs,lambda:dict(analyze(data),analysis_code_hash=code_hash)),allow_nan=False))
if __name__=='__main__':main()
