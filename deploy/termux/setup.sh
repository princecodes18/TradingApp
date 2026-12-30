#!/data/data/com.termux/files/usr/bin/bash
set -Eeuo pipefail
umask 077
fail(){ echo "STOP: $*" >&2; exit 1; }
stage="checking the phone"
trap 'echo "Setup stopped while $stage (line $LINENO). Keep the error above. Nothing needs to be flashed." >&2' ERR
test -n "$PREFIX" && test -x "$PREFIX/bin/apt-get" || fail "Run this in Termux on the OPPO."
src=$(cd "$(dirname "$0")" && pwd)
base="$HOME/.a57algo"
root="$base/ubuntu"
echo "Phone: $(getprop ro.product.model) / Android $(getprop ro.build.version.release)"
abi=$(getprop ro.product.cpu.abi)
arch=$(dpkg --print-architecture)
echo "Android ABI $abi / kernel $(uname -m) / Termux $arch"
case "$arch" in
 aarch64|arm64)
   cpu=arm64
   digest=a91d5a93010193712d346d761372b7c9db6dfcf093893161c64ca107f05914f2 ;;
 arm|armhf)
   cpu=armhf
   digest=4fcee4d278f1c5232e085a021a85e4c6cef3853557a88d98ff380b5e5d5841bb
   echo "32-bit mode. Using Ubuntu's scientific packages. ML features may differ." ;;
 *) fail "Unsupported Termux type $arch. This setup is for an ARM phone." ;;
esac
test -f "$src/a57" && test -f "$src/app.tar.gz" || fail "Copy the whole A57App folder, including a57 and app.tar.gz."
bash -n "$src/a57" || fail "Damaged startup helper. Copy the folder again."
if test ! -e "$base/installed"; then
    free=$(df -Pk "$HOME" | tail -n 1 | tr -s ' ' | cut -d' ' -f4 || true)
    if [[ "$free" =~ ^[0-9]+$ ]] && (( free < 4194304 )); then
        fail "Free at least 4 GiB in internal storage, then retry."
    fi
fi
stage="checking Termux packages"
missing=()
for p in proot tar gzip curl sha256sum; do
    if ! test -x "$PREFIX/bin/$p"; then
        if test "$p" = sha256sum; then missing+=(coreutils); else missing+=("$p"); fi
    fi
done
if (( $# > 0 )) && test "$1" = check; then
    echo "Missing Termux commands: ${missing[*]}"
    exit 0
fi
if (( ${#missing[@]} )); then
    echo "Checking the signed legacy Termux repository."
    apt-get -o Acquire::Retries=2 update
    apt-get install -y "${missing[@]}"
fi
mkdir -p "$base/shm"
stage="checking the app archive"
cp "$src/app.tar.gz" "$base/release.tar.gz"
echo "EXPECTED_APP_DIGEST  $base/release.tar.gz" | sha256sum -c - || fail "App checksum mismatch. Copy the entire folder again."
unset LD_PRELOAD
export PROOT_NO_SECCOMP=1
links=()
if proot --help 2>&1 | grep 'link2symlink' >/dev/null; then links+=(--link2symlink); fi
if test ! -f "$base/root-ready"; then
    stage="downloading Ubuntu Base"
    image="ubuntu-base-24.04.5-base-$cpu.tar.gz"
    if test -f "$src/$image"; then
        cp "$src/$image" "$base/$image"
    elif ! echo "$digest  $base/$image" | sha256sum -c - >/dev/null 2>&1; then
        curl -fL --retry 2 "https://cdimage.ubuntu.com/ubuntu-base/releases/24.04/release/$image" -o "$base/$image"
    fi
    echo "$digest  $base/$image" | sha256sum -c - || fail "Ubuntu did not verify. Stop and check the download."
    stage="unpacking Ubuntu in private storage"
    staging=$(mktemp -d "$base/unpack.XXXXXX")
    proot "${links[@]}" -0 "$PREFIX/bin/tar" --no-same-owner --exclude='./dev/*' --exclude='dev/*' -xzf "$base/$image" -C "$staging"
    test -x "$staging/usr/bin/env" || fail "Ubuntu extraction incomplete."
    if test -L "$staging/etc/resolv.conf"; then unlink "$staging/etc/resolv.conf"; fi
    touch "$staging/etc/resolv.conf"
    mkdir -p "$staging/opt" "$staging/tmp" "$staging/dev/shm" "$staging/proc" "$staging/sys"
    if test -e "$root"; then fail "Unexpected previous install in $root. Keep it and ask for help."; fi
    mv "$staging" "$root"
    echo "$cpu" > "$base/root-ready"
fi
test "$(cat "$base/root-ready")" = "$cpu" || fail "Installed CPU type differs."
stage="preparing the app"
if test -f "$HOME/a57" && ! grep -q 'A57-ALGO-HELPER' "$HOME/a57"; then fail "~/a57 already exists. Keep it and ask for help."; fi
if test -f "$root/opt/algo/.a57-release"; then
    if ! grep -qx 'EXPECTED_APP_DIGEST' "$root/opt/algo/.a57-release"; then
        fail "An older release exists. Your data was left intact. Do not uninstall Termux."
    fi
else
    appdir=$(mktemp -d "$root/opt/release.XXXXXX")
    tar --no-same-owner -xzf "$base/release.tar.gz" -C "$appdir"
    test ! -e "$root/opt/algo" || fail "Unexpected app folder. Preserving it."
    echo 'EXPECTED_APP_DIGEST' > "$appdir/.a57-release"
    mv "$appdir" "$root/opt/algo"
fi
bash -n "$root/opt/algo/install-linux.sh" || fail "Linux installer was damaged."
cp "$src/a57" "$HOME/a57"
chmod 700 "$HOME/a57"
if test -f "$src/laptop.pub"; then
    if test -f "$base/laptop.pub" && test "$(cat "$src/laptop.pub")" != "$(cat "$base/laptop.pub")"; then
        fail "A different laptop key is already paired. Keeping the original pairing."
    fi
    test "$(wc -l < "$src/laptop.pub")" -eq 1 && grep -Eq '^ssh-ed25519 [A-Za-z0-9+/=]+( [^[:cntrl:]]*)?$' "$src/laptop.pub" || fail "Unexpected pairing file."
    cp "$src/laptop.pub" "$base/laptop.pub"
    chmod 600 "$base/laptop.pub"
fi
stage="starting Ubuntu and installing the Python libraries"
bash "$HOME/a57" install
touch "$base/installed"
echo
echo "A57 READY. Now type:  bash ~/a57 password"
echo "Keep that password private. Then type:  bash ~/a57 start"
