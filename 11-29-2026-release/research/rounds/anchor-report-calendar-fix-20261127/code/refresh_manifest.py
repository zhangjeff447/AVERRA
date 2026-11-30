from pathlib import Path
import hashlib,json
C=Path(__file__).resolve().parent/'candidate'
for manifest,root in (('engine/release-manifest.json',C/'engine'),('package-manifest.json',C)):
 p=C/manifest;m=json.loads(p.read_text())
 for n in m['files']:m['files'][n]=hashlib.sha256((root/n).read_bytes()).hexdigest()
 p.write_text(json.dumps(m,indent=2)+'\n')
