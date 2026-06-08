# Packaging Subby

Subby ships through three channels. **AUR** and **Flatpak** are the primary,
supported routes; the **AppImage** is experimental.

The reverse-DNS app ID is `io.github.mikkel_mouridsen.Subby`, used by the
desktop entry, icon, and AppStream metadata under [`../data`](../data).

## AUR (Arch Linux) — `aur/`

A clean `any`-arch package that builds the wheel and installs the desktop files.
Core subtitle download works with the listed `depends`; Whisper/sync/7z features
come from `optdepends` (mostly other AUR packages).

Publish:

```bash
git clone ssh://aur@aur.archlinux.org/subby.git aur-subby
cp packaging/aur/PKGBUILD packaging/aur/.SRCINFO aur-subby/
cd aur-subby
makepkg --printsrcinfo > .SRCINFO   # regenerate if you edited PKGBUILD
git commit -am "subby 0.1.0" && git push
```

Bump `pkgver` and update the source `sha256sums` (replace `SKIP`) on each
release.

## Flatpak / Flathub — `flatpak/`

Uses the GNOME runtime (GTK4, libadwaita, PyGObject). The remaining Python deps
must be vendored as wheels for Flathub's offline builder — generate that module
once:

```bash
./packaging/flatpak/gen-deps.sh      # writes flatpak/python3-deps.yaml
git add packaging/flatpak/python3-deps.yaml
```

Build & test locally:

```bash
flatpak install flathub org.gnome.Platform//47 org.gnome.Sdk//47
flatpak-builder --user --install --force-clean build-dir \
  packaging/flatpak/io.github.mikkel_mouridsen.Subby.yaml
flatpak run io.github.mikkel_mouridsen.Subby
```

Submit to Flathub by opening a PR against `flathub/flathub` with the manifest.
Caveat: transcription runs on **CPU** inside the sandbox (CUDA wheels are
excluded).

## AppImage (experimental) — `appimage/`

```bash
./packaging/appimage/build.sh        # output in ../appimage-build/
```

Bundles the host GTK4 stack via `linuxdeploy-plugin-gtk`. Portability across
distros isn't guaranteed; prefer AUR or Flatpak where possible.

## CI

- [`ci.yml`](../.github/workflows/ci.yml) runs the test suite on every push/PR.
- [`release.yml`](../.github/workflows/release.yml) builds the AppImage and
  Flatpak bundle on a `v*` tag and attaches them to a GitHub Release. Both bundle
  builds are `continue-on-error`, so tagging always produces a release.
