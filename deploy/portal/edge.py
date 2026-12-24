"""Prepare the next gateway file without changing the running site."""
import os
from pathlib import Path
from hashlib import sha256

from portal_settings import private_ip

root = Path.cwd()
app_ip = private_ip("MMA_APP_IP")
old = Path("/etc/nginx/sites-available/macromind-analytics").read_text()
if sha256(old.encode()).hexdigest() != os.environ["MMA_OLD_SHA"]:
    raise ValueError("Unexpected gateway configuration")
start = old.index("    # MMA demonstration only.")
end = old.index("\n}\n", start) + 1
section = old[start:end]
updated = section.replace('    # MMA demonstration only. The gateway authenticates the visitor, then drops any credentials.',
                          '    # MMA portal. Authentication and workspace isolation run on the private app host.')
updated = updated.replace('        auth_basic "MMA demo";\n','')
updated = updated.replace('        auth_basic_user_file /etc/nginx/mma-demo/accounts;\n','')
updated = updated.replace(f'{app_ip}:15180;', f'{app_ip}:15182;')
updated = updated.replace('proxy_set_header Cookie "";', '''proxy_set_header Cookie $mma_portal_cookie;
        proxy_set_header X-MMA-Client $remote_addr;''')
updated = updated.replace('        proxy_hide_header Set-Cookie;\n','')
maps = r'''map $http_cookie $mma_portal_cookie {
    default "";
    "~(?:^|;[ ]*)__Host-mma=(?<mma_session_id>[a-zA-Z0-9_-]{43})(?:;|$)" "__Host-mma=$mma_session_id";
}
'''
if "auth_basic" in updated or f"{app_ip}:15182;" not in updated or "$mma_portal_cookie" not in updated:
    raise ValueError("Gateway template does not match the configured upstream")
(root / "portal.conf").write_text(maps + old[:start] + updated + old[end:])
preview = (root / "preview.conf").read_text()
preview = preview[:preview.index("    # MMA demonstration only.")] + updated + '}\n}\n'
preview = preview.replace('http {','http {\n'+maps).replace('127.0.0.1:18579','127.0.0.1:18581')
preview = preview.replace('/etc/nginx/mma-demo/', str(root)+'/')
(root / "portal-preview.conf").write_text(preview.replace("preview.pid","portal-preview.pid"))
