from pathlib import Path
from base64 import b64encode
import json
def src(file): return Path(file).read_text()
files = ['tokens.css','base.css','ui.css','room.css','patents.css']
css = src('stamp.txt')+'\n'.join(src(f) for f in files)
for part in ['cyrillic','latin']:
    face = b64encode(Path(f'assets/manrope-var-{part}.woff2').read_bytes()).decode()
    css=css.replace('@'+part+'@','data:font/woff2;base64,'+face)
js = src('app.js').replace('/*icons*/{}',src('assets/icons.json'))
js=js.replace("/*extra*/","\n".join(src(file) for file in ("views.js","room.js","patents.js","builder.js","reports.js","interactions.js")))
licenses=src('assets/OFL.txt')+'\n'+src('assets/Phosphor.txt')
out=src('shell.html').replace('/*STYLE*/', css).replace('/*APP*/',js).replace('LICENSES',licenses)
Path('dist/index.html').write_text(out)

