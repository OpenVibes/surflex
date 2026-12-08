#!/usr/bin/env bash
# Makes the Android release key: android/keystore/surflex-release.jks and android/key.properties
# (random password). Neither goes in git: back both up, every update must be signed with this key.
set -euo pipefail
cd "$(dirname "$0")/../android"
if [[ -f key.properties ]]; then echo "android/key.properties already exists; not replacing the key." >&2; exit 1; fi
mkdir -p keystore
pass="$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 28)"
keytool -genkeypair -v -keystore keystore/surflex-release.jks -storetype PKCS12 -alias surflex \
  -keyalg RSA -keysize 4096 -validity 10000 -storepass "$pass" -keypass "$pass" \
  -dname "CN=Surflex, O=OpenVibes" >/dev/null
cat > key.properties <<PROPS
storeFile=keystore/surflex-release.jks
storePassword=$pass
keyAlias=surflex
keyPassword=$pass
PROPS
chmod 600 key.properties keystore/surflex-release.jks
echo "Made android/keystore/surflex-release.jks"
