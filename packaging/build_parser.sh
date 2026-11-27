#!/usr/bin/env bash
# build_parser.sh - publish the CrossPatchParser (.NET 8, CUE4Parse).
#
# Usage:
#   packaging/build_parser.sh [self-contained|framework] [rid] [outdir]
# Examples:
#   packaging/build_parser.sh self-contained linux-x64
#   packaging/build_parser.sh framework
#
# Default output: tools/CrossPatchParser/bin/Release/net8.0/publish (not in Git).
# Windows (win-x64) is NOT built or tested by this project; see docs/BUILD.md.
# Needs the .NET 8 SDK (user-local install via dotnet-install.sh is fine).

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

MODE=${1:-self-contained}
RID=${2:-linux-x64}
CONFIG=Release
PROJECT="tools/CrossPatchParser/CrossPatchParser.csproj"
OUTDIR=${3:-"tools/CrossPatchParser/bin/Release/net8.0/publish"}

export DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1
[ -x "$HOME/.dotnet/dotnet" ] && PATH="$HOME/.dotnet:$PATH"

echo "Build mode: $MODE"
echo "RID: $RID"

if ! command -v dotnet >/dev/null 2>&1; then
  echo "dotnet not found in PATH. Install the .NET 8 SDK (e.g. dotnet-install.sh --channel 8.0) to build." >&2
  exit 1
fi

# Remove stale files from earlier builds so only current output is published.
rm -rf "$OUTDIR"

case "$MODE" in
  self-contained)
    echo "Publishing self-contained single-file executable for $RID"
    dotnet publish "$PROJECT" -c "$CONFIG" -f net8.0 -r "$RID" --self-contained true \
      -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true \
      -p:DebugType=None -p:DebugSymbols=false -p:SatelliteResourceLanguages=en \
      -o "$OUTDIR"
    ;;
  framework)
    echo "Publishing framework-dependent build (DLL)."
    dotnet publish "$PROJECT" -c "$CONFIG" -f net8.0 -o "$OUTDIR"
    ;;
  *)
    echo "Unknown mode: $MODE" >&2
    echo "Usage: $0 [self-contained|framework] [rid] [outdir]" >&2
    exit 2
    ;;
esac
echo "Published to $OUTDIR"
