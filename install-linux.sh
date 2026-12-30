#!/bin/bash
set -Eeuo pipefail
if [[ "$PWD" != /opt/algo || ! -f /opt/algo/.a57-release || ! -f /opt/algo/phone.py ]]; then
    echo "Use setup.sh inside Termux." >&2
    exit 2
fi
. /etc/os-release
test "$ID" = ubuntu && test "$VERSION_CODENAME" = noble || exit 2
export DEBIAN_FRONTEND=noninteractive PIP_DISABLE_PIP_VERSION_CHECK=1
export TZ=Asia/Kolkata
umask 022
arch=$(dpkg --print-architecture)
echo "Running Ubuntu $VERSION_ID $arch inside Android"
aptcmd(){
    apt-get -o APT::Sandbox::User=root -o Acquire::Retries=3 \
        -o Acquire::Languages=none -o Dpkg::Use-Pty=0 -o Acquire::ForceIPv4=true \
        -o APT::Update::Error-Mode=any -o Dir::Etc::sourcelist=/opt/algo/ports.list \
        -o Dir::Etc::sourceparts=- "$@"
}
cat > /opt/algo/ports.list <<EOF
deb [signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] http://ports.ubuntu.com/ubuntu-ports noble main universe
deb [signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] http://ports.ubuntu.com/ubuntu-ports noble-updates main universe
deb [signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] http://ports.ubuntu.com/ubuntu-ports noble-security main universe
EOF
if ! test -e /usr/sbin/policy-rc.d; then
    printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d
    chmod 755 /usr/sbin/policy-rc.d
fi
py=/opt/venv/bin/python
if test "$1" = remote; then
    test -x "$py" || exit 2
    umask 077
    state=/root/a57-state
    mkdir -p "$state"
    if ! command -v tailscaled >/dev/null; then
        umask 022
        url=https://pkgs.tailscale.com/stable/ubuntu
        curl -fsSL "$url/noble.noarmor.gpg" -o /usr/share/keyrings/tailscale-archive-keyring.gpg
        echo "deb [signed-by=/usr/share/keyrings/tailscale-archive-keyring.gpg] https://pkgs.tailscale.com/stable/ubuntu noble main" >> /opt/algo/ports.list
        aptcmd update
        aptcmd install -y --no-install-recommends tailscale
        umask 077
    fi
    sock="$state/ts.sock"
    ts(){ tailscale --socket="$sock" "$@"; }
    if ts status >/dev/null 2>&1; then echo "Already running."; exit 0; fi
    tailscaled --tun=userspace-networking --state="$state/ts.state" --socket="$sock" > "$state/ts.log" 2>&1 &
    daemon=$!
    trap 'kill "$daemon" 2>/dev/null || true' EXIT
    for i in $(seq 1 30); do
        if test -S "$sock"; then break; fi
        kill -0 "$daemon" || { echo "Tailscale did not start. Use the USB or Wi-Fi instructions."; exit 1; }
        sleep 1
    done
    ts up --accept-dns=false --hostname=a57-home
    echo "Use Serve only on your private network. Keep all sign-in links private."
    ts serve --bg http://127.0.0.1:5050
    ts serve status
    echo "Add /lab to the private HTTPS address. Leave this session open."
    wait "$daemon"
    exit
fi
test "$1" = install || exit 2
aptcmd update
aptcmd install -y --no-install-recommends python3 python3-venv ca-certificates curl libgomp1 tzdata
common=('flask>=3.1,<4' 'python-dotenv>=1,<2' 'pyotp>=2.9,<3' 'requests>=2.32,<3' 'websockets>=13,<17' 'waitress>=3.0.2,<4' 'threadpoolctl>=3.5,<4' 'dhanhq==2.3.0')
case "$arch" in
    arm64)
        python3 -m venv --copies /opt/venv
        "$py" -m pip install --no-cache-dir --only-binary=:all: --timeout 90 \
            'numpy>=1.26.3,<3' 'pandas>=2.2,<4' scikit-learn==1.10.0 "${common[@]}"
        ;;
    armhf)
        echo "32-bit compatibility mode uses the Ubuntu versions of NumPy, pandas and scikit-learn."
        aptcmd install -y --no-install-recommends python3-numpy python3-pandas python3-sklearn \
            python3-scipy python3-cryptography python3-openssl python3-markupsafe python3-charset-normalizer
        python3 -m venv --copies --system-site-packages /opt/venv
        "$py" -m pip install --no-cache-dir --only-binary=:all: --timeout 90 "${common[@]}"
        ;;
    *) exit 2 ;;
esac
umask 077
"$py" -u phone.py test
