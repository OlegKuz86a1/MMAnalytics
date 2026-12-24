#!/bin/bash
set -euo pipefail
umask 077
cd "$HOME/apps/mma-portal"
src="$HOME/apps/mma-demo"
if [[ ! -d site/src ]];then
    cp -R "$src/app/src" site/
fi
install -m 600 updated/documents.py site/src/osint_agent/api/documents.py
install -m 600 updated/workflow.py site/src/osint_agent/pitchdeck/workflow.py
install -d -m 700 state/tmp state/spaces link/{body,proxy,fastcgi,scgi,uwsgi}
if [[ ! -e state/accounts.json ]];then
    install -m 600 updated/accounts.json state/accounts.json
fi
for f in edge.pem peer.key peer.pem; do install -m 600 "$src/link/$f" "link/$f";done
python3 site/portal_settings.py
for unit in mma-portal mma-portal-link; do
    install -m 600 "site/$unit.service" "$HOME/.config/systemd/user/$unit.service"
done
systemctl --user daemon-reload
systemctl --user enable --now mma-portal.service mma-portal-link.service
