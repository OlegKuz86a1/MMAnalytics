#!/bin/bash
# Publish only over the verified legacy demo. Do not overwrite another release.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 077
test "$(id -u)" = 0
site=/etc/nginx/sites-available/macromind-analytics
dir=/etc/nginx/mma-demo
settings="$dir/portal.env"
# Only the administrator can supply the release pins. Never execute the settings file.
[[ -d "$dir" && ! -L "$dir" && $(stat -c %u "$dir") == 0 ]]
(( (8#$(stat -c %a "$dir") & 022) == 0 ))
[[ -f "$settings" && ! -L "$settings" && $(stat -c %u:%a "$settings") == 0:600 ]]
setting(){
 local line
 line=$(grep -E "^$1=" "$settings")
 [[ $line != *$'\n'* && -n ${line#*=} ]] || return 1
 printf '%s' "${line#*=}"
}
test "$(hostname -s)" = "$(setting MMA_EDGE_NAME)"
source=$(setting MMA_PORTAL_SOURCE)
old=$(setting MMA_OLD_SHA)
new=$(setting MMA_NEW_SHA)
domain=$(setting MMA_PORTAL_DOMAIN)
edge=$(setting MMA_EDGE_IP)
app=$(setting MMA_APP_IP)
adjacent=$(setting MMA_ADJACENT_SITES)
[[ $old =~ ^[0-9a-f]{64}$ && $new =~ ^[0-9a-f]{64}$ && $old != "$new" ]]
[[ $source == /* && $domain =~ ^[a-z0-9][a-z0-9.-]+$ ]]
[[ $edge =~ ^[0-9.]+$ && $app =~ ^[0-9.]+$ ]]
[[ $adjacent =~ ^[a-z0-9.,-]+$ ]]
test "$(readlink -f /etc/nginx/sites-enabled/macromind-analytics)" = "$site"
exec 9>/run/lock/mma-demo-domain.lock
flock -n 9
sha(){ test "$(sha256sum "$1" | cut -d' ' -f1)" = "$2"; }
code(){ curl -sS --noproxy '*' --resolve "$1:443:$edge" -m 10 -o /dev/null -w '%{http_code}' "https://$1$2"; }
install_site(){
 install -m 644 -o root -g root "$1" "$site.next"
 mv -fT "$site.next" "$site"
 nginx -t
 systemctl reload nginx
}
restore(){
 sha "$dir/gateway.conf" "$old"
 install_site "$dir/gateway.conf"
 echo "Previous password-protected demo restored."
}
sha "$dir/gateway.conf" "$old"
if [[ ${1:-publish} == restore ]];then
 sha "$site" "$new"
 restore
 exit
fi
sha "$site" "$old"
[[ -f "$source" && ! -L "$source" ]]
install -m 600 -o root -g root "$source" "$dir/portal.conf"
sha "$dir/portal.conf" "$new"
nginx -t
curl --noproxy '*' --resolve "mma-demo-server:15182:$app" --cert "$dir/peer.pem" --key "$dir/peer.key" --cacert "$dir/server.pem" -m 10 -fsS https://mma-demo-server:15182/access/session | grep -Fxq '{"mode":"anonymous"}'
trap restore EXIT
install_site "$dir/portal.conf"
for i in {1..10};do
 if [[ $(code "$domain" /) == 200 ]];then break;fi
 sleep 1
done
curl -fsS --noproxy '*' --resolve "$domain:443:$edge" -m 10 "https://$domain/" | grep -q 'data-portal="1"'
test "$(code "$domain" /api/v1/pitchdeck/projects)" = 401
test "$(code "www.$domain" /)" = 301
if [[ $adjacent != "-" ]]; then
 IFS=, read -ra sites <<<"$adjacent"
 for other in "${sites[@]}"; do test "$(code "$other" /)" = 200; done
fi
trap - EXIT
echo 'MMA portal active'
