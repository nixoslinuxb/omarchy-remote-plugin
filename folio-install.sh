#!/usr/bin/env bash
# Optional integration: the Folio "Share > Send to Phone" submenu.
#
# Omarchy's file manager is Folio, which loads plugins from
# ~/.local/share/folio/plugins. This installs a plugin that lists the paired
# phones as targets, so choosing a phone is part of sending the file.
set -euo pipefail

here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
target="${XDG_DATA_HOME:-$HOME/.local/share}/folio/plugins/omarchy-remote"

mkdir -p "$target"
install -m 0644 "$here/folio/manifest.json" "$target/manifest.json"
install -m 0755 "$here/folio/phones" "$target/phones"
install -m 0755 "$here/folio/send" "$target/send"
install -m 0755 "$here/folio/open" "$target/open"
if [ -d "$here/folio/i18n" ]; then
    mkdir -p "$target/i18n"
    for catalog in "$here"/folio/i18n/*.json; do
        [ -e "$catalog" ] || continue
        install -m 0644 "$catalog" "$target/i18n/$(basename "$catalog")"
    done
fi

printf 'Installed %s\n' "$target"
printf 'Reload Folio plugins with F5 in Folio, or start Folio again.\n'
