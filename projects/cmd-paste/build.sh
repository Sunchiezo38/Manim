#!/usr/bin/env bash
# Build using Clang + LLD on Linux. No Windows SDK, network, AHK or .NET required.
set -euo pipefail
cd "$(dirname "$0")"
CC="${CC:-clang}"
LINK="${LINK:-lld-link}"
OBJDUMP="${OBJDUMP:-llvm-objdump}"
for arch in x64 x86; do
  mkdir -p "build/$arch"
  for dll in kernel32 user32 gdi32; do
    "$LINK" /lib /def:"$dll.def" /machine:"$arch" /out:"build/$arch/$dll.lib"
  done
  if [ "$arch" = x64 ]; then
    target=x86_64-pc-windows-msvc
    output=../CMD-Paste-x64.exe
  else
    target=i686-pc-windows-msvc
    output=../CMD-Paste.exe
  fi
  "$CC" --target="$target" -std=c11 -Oz -Wall -Wextra -Werror \
    -ffreestanding -fno-builtin -fno-stack-protector \
    -c cmd-paste.c -o "build/$arch/cmd-paste.obj"
  extras=()
  if [ "$arch" = x86 ]; then
    "$OBJDUMP" -t "build/$arch/cmd-paste.obj" | python3 -c '
import re, sys
names = sorted(set(re.findall(r"(__imp__\w+@\d+)", sys.stdin.read())))
for name in names:
    print("/alternatename:" + name + "=" + name.split("@")[0])
' > "build/$arch/aliases.rsp"
    extras=("@build/$arch/aliases.rsp" /safeseh)
  else
    extras=(/highentropyva)
  fi
  "$LINK" /nodefaultlib /machine:"$arch" /subsystem:windows,6.0 /entry:entry \
    /dynamicbase /nxcompat /opt:ref /opt:icf /release \
    /manifest:embed /manifestinput:app.manifest /out:"$output" \
    "build/$arch/cmd-paste.obj" "build/$arch/kernel32.lib" \
    "build/$arch/user32.lib" "build/$arch/gdi32.lib" "${extras[@]}"
done
