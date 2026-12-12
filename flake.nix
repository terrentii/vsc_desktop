{
  description = "МЫС: окружение разработки";
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  outputs = { nixpkgs, ... }:
    let
      each = f: nixpkgs.lib.genAttrs [ "x86_64-linux" "aarch64-linux" ] (s: f nixpkgs.legacyPackages.${s});
    in {
      devShells = each (pkgs: {
        default = pkgs.mkShell {
          packages = [
            pkgs.postgresql_17
            (pkgs.python313.withPackages (p: with p; [
              fastapi uvicorn websockets sqlalchemy greenlet asyncpg alembic python-multipart
              cryptography pillow pillow-heif werkzeug httpx pytest pytest-asyncio
            ]))
          ];
          LD_LIBRARY_PATH = pkgs.lib.makeLibraryPath [ pkgs.libsodium ];
        };
        desktop = pkgs.mkShell {
          packages = [ pkgs.python313 ];
          LD_LIBRARY_PATH = pkgs.lib.makeLibraryPath (with pkgs; [
            libsodium stdenv.cc.cc.lib zlib portaudio dbus
            gtk3 glib pango cairo gdk-pixbuf atk harfbuzz fontconfig libepoxy libGL libx11 libxkbcommon wayland libsecret # окно Flet
          ]);
        };
      });
    };
}
