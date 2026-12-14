#!/usr/bin/env bash
# Builds one libretro core at a pinned commit with its own build: a Makefile, or CMake for ALE
# (docs/cores.md).
#
#   scripts/build-core.sh <name> <repo> <commit> <platform> <out_dir>
#
# <name> is the core's cores.lock name, <platform> the Makefile's: osx, unix or win (run win
# in an MSYS2 MINGW64 shell), or android (aarch64 with the NDK: the Makefile's unix build, see
# docs/cores.md, "Android builds"). The library lands in
# <out_dir>/<name>_libretro.<dylib|so|dll>.
# The source is a shallow clone of exactly <commit> in <out_dir>/src/<name>, made the same way
# everywhere: cores put `git rev-parse --short HEAD` (and FBNeo the commit date) into
# library_version, which cores.lock pins, so the clone and the date must not vary by machine.
set -euo pipefail

if [ $# -ne 5 ]; then
  echo "usage: $0 <name> <repo> <commit> <osx|unix|win|android> <out_dir>" >&2
  exit 2
fi
name=$1 repo=$2 commit=$3 platform=$4 out=$5

case $platform in
  osx) ext=dylib ;;
  unix) ext=so ;;
  win) ext=dll ;;
  android) ext=so ;;
  *) echo "platform must be osx, unix, win or android, not $platform" >&2; exit 2 ;;
esac

# Each core's Makefile directory and file, relative to its checkout; ale builds with CMake.
args=()
case $name in
  ale) dir=build/libretro makefile= ;;
  mednafen_pce_fast) dir=. makefile=Makefile ;;
  fceumm) dir=. makefile=Makefile.libretro ;;
  genesis_plus_gx) dir=. makefile=Makefile.libretro ;;
  fbneo) dir=src/burner/libretro makefile=Makefile ;;
  snes9x) dir=libretro makefile=Makefile ;;
  *) echo "no build recipe for core $name: add one here (docs/cores.md)" >&2; exit 2 ;;
esac

src="$out/src/$name"
rm -rf "$src"
mkdir -p "$src"
git -C "$src" init -q
git -C "$src" fetch -q --depth 1 "$repo" "$commit"
git -C "$src" checkout -q FETCH_HEAD
# A fixed abbreviation, so the short hash in library_version doesn't depend on the clone.
git -C "$src" config core.abbrev 7

if [ "$name" = mednafen_pce_fast ]; then
  # Its Makefile passes the short hash (GIT_VERSION) to C++ only, but library_version is set
  # in libretro.c, so upstream builds report no commit. Pass it to C too, as the C++ flag is
  # written (make puts the variable into a shell command line).
  export CFLAGS="-DGIT_VERSION=\\\"\\ $(git -C "$src" rev-parse --short HEAD)\\\" ${CFLAGS:-}"
  if [ "$platform" = osx ]; then
    # Its bundled zlib 1.2.11 defines fdopen away when TARGET_OS_MAC is defined, which current
    # macOS SDKs do, and then clashes with <stdio.h>. Defining fdopen as itself skips that.
    export CFLAGS="-Dfdopen=fdopen $CFLAGS"
  fi
fi
if [ "$name" = fbneo ]; then
  # FBNeo's Makefile dates the build with GNU `date -d` (missing on macOS) in local time: pass
  # the commit's author date in UTC instead, so every platform reports the same version.
  args+=("GIT_DATE=$(TZ=UTC git -C "$src" log -1 --format=%ad --date=format-local:%y%m%d)")
fi

if [ "$platform" = android ]; then
  # aarch64-linux-android with the NDK's clang (.github/actions/android-ndk pins the NDK and
  # the API level), through each core's desktop Makefile as platform=unix, so the build has
  # the desktop builds' defines and optimization flags rather than those of upstream's
  # jni/Android.mk routes (docs/cores.md, "Android builds").
  : "${ANDROID_NDK_HOME:?set ANDROID_NDK_HOME to the NDK (.github/actions/android-ndk)}"
  : "${ANDROID_API_LEVEL:?set ANDROID_API_LEVEL, the minimum API (.github/actions/android-ndk)}"
  : "${LIBRARY_VERSION:?set LIBRARY_VERSION to the library_version cores.lock pins}"
  ndk_bin="$ANDROID_NDK_HOME/toolchains/llvm/prebuilt/$(uname -s | tr '[:upper:]' '[:lower:]')-x86_64/bin"
  # Apple's arm64 ABI makes plain char signed, AAPCS64 (Android) unsigned: the pinned macOS
  # builds are the reference, so match them.
  export CFLAGS="${CFLAGS:-} -fsigned-char" CXXFLAGS="${CXXFLAGS:-} -fsigned-char"
  # Bionic has no libpthread or librt (libc holds them), but the Makefiles link them for
  # unix (FBNeo -lpthread, PCE Fast -lrt): empty archives satisfy the flags. libc++ is linked
  # statically, so the library needs no libc++_shared.so beside it.
  # Absolute, since make runs in the core's directory.
  stubs="$(cd "$out" && pwd)/android-stubs"
  mkdir -p "$stubs"
  printf '!<arch>\n' >"$stubs/libpthread.a"
  printf '!<arch>\n' >"$stubs/librt.a"
  export LDFLAGS="-L$stubs -static-libstdc++ ${LDFLAGS:-}"
  # Later command-line assignments win in make, so these override platform="$platform".
  args+=(platform=unix
         "CC=$ndk_bin/aarch64-linux-android$ANDROID_API_LEVEL-clang"
         "CXX=$ndk_bin/aarch64-linux-android$ANDROID_API_LEVEL-clang++"
         "AR=$ndk_bin/llvm-ar")
  case $name in
    # Their Makefiles turn on HAVE_CDROM (physical CD drives through Linux ioctls) when the
    # build machine's `uname -s` is Linux: pin the osx build's value.
    mednafen_pce_fast|genesis_plus_gx) args+=(HAVE_CDROM=0) ;;
  esac
fi

if [ "$platform" = osx ]; then
  # The oldest macOS the build runs on, which otherwise is the build machine's SDK (Makefiles
  # that pass -mmacosx-version-min themselves keep theirs). 11.0 is the first arm64 macOS.
  export MACOSX_DEPLOYMENT_TARGET=11.0
fi

if [ "$platform" = win ]; then
  # Link MinGW's runtime into the DLL: the Makefiles pass -static-libgcc -static-libstdc++,
  # but a static libstdc++ (posix thread model) still imports libwinpthread-1.dll (FBNeo
  # does). -static links every library it can statically; Windows' own stay imports. The
  # Makefiles append to LDFLAGS, so the environment's value comes first.
  export LDFLAGS="-static ${LDFLAGS:-}"
fi

jobs=$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 2)
if [ "$name" = ale ]; then
  # The fork's libretro core (libretro/README.md there): ALE's C++ library without its Python
  # bindings, linked into the core. ALE's CMakeLists.txt uses vcpkg when VCPKG_ROOT or
  # VCPKG_INSTALLATION_ROOT is set (as on CI runners) for zlib, which is static on Linux and
  # macOS but a DLL in vcpkg's x64-windows triplet. On Windows, hide vcpkg and link MSYS2's
  # static zlib, so the DLL needs no zlib1.dll.
  cmake_args=(-DCMAKE_BUILD_TYPE=Release -DBUILD_PYTHON_LIB=OFF -DBUILD_CPP_LIB=ON
              -DBUILD_LIBRETRO_CORE=ON)
  cmake_env=()
  if [ "$platform" = win ]; then
    cmake_args+=(-G "MSYS Makefiles" -DZLIB_USE_STATIC_LIBS=ON)
    cmake_env=(env -u VCPKG_ROOT -u VCPKG_INSTALLATION_ROOT)
  fi
  if [ "$platform" = android ]; then
    # The NDK's toolchain file, libc++ linked statically, and the sysroot's zlib (libz.so, a
    # system library on Android) rather than vcpkg's. The toolchain file ignores CFLAGS and
    # CXXFLAGS in the environment, so pass them (-fsigned-char, above) as CMake's own.
    cmake_args+=(-DCMAKE_TOOLCHAIN_FILE="$ANDROID_NDK_HOME/build/cmake/android.toolchain.cmake"
                 -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM="android-$ANDROID_API_LEVEL"
                 -DANDROID_STL=c++_static -DCMAKE_EXPORT_COMPILE_COMMANDS=ON
                 -DCMAKE_C_FLAGS="$CFLAGS" -DCMAKE_CXX_FLAGS="$CXXFLAGS")
    cmake_env=(env -u VCPKG_ROOT -u VCPKG_INSTALLATION_ROOT)
  fi
  ${cmake_env[@]+"${cmake_env[@]}"} cmake -S "$src" -B "$src/build" "${cmake_args[@]}"
  if [ "$platform" = android ]; then
    # How the emulator compiles, for the log (docs/cores.md, "Android builds"): the toolchain
    # file's flags aren't in CMakeCache.txt. It must have -fsigned-char.
    command=$(grep -m1 '"command": .*/src/ale/emucore/' "$src/build/compile_commands.json") || {
      echo "no src/ale/emucore entry in $src/build/compile_commands.json" >&2
      exit 1
    }
    echo "$command"
    if ! grep -q -- ' -fsigned-char ' <<<"$command"; then
      echo "ALE's emulator compiles without -fsigned-char" >&2
      exit 1
    fi
  fi
  cmake --build "$src/build" --target ale_libretro -j"$jobs"
else
  make -C "$src/$dir" -f "$makefile" -j"$jobs" platform="$platform" ${args[@]+"${args[@]}"}
fi
lib="$out/${name}_libretro.$ext"
cp "$src/$dir/${name}_libretro.$ext" "$lib"

if [ "$platform" = win ]; then
  # The DLL must load on a Windows machine without MinGW: it may import Windows system DLLs
  # only, not MinGW's runtime (libgcc_s_seh-1, libstdc++-6, libwinpthread-1), which a load
  # finds on PATH on a CI runner or in an MSYS2 shell but not elsewhere.
  system='^(kernel32|user32|gdi32|advapi32|shell32|shlwapi|ole32|oleaut32|comdlg32|comctl32|'
  system+='winmm|ws2_32|wsock32|iphlpapi|bcrypt|crypt32|secur32|version|imm32|setupapi|'
  system+='cfgmgr32|ntdll|msvcrt|ucrtbase|opengl32|dsound|dinput8|xinput1_[34]|'
  system+='xinput9_1_0|api-ms-win-[a-z0-9-]+)\.dll$'
  imports=$(objdump -p "$lib" | sed -n 's/^[[:space:]]*DLL Name: //p' | tr -d '\r')
  foreign=$(grep -viE "$system" <<<"$imports" || true)
  if [ -n "$foreign" ]; then
    echo "$lib imports DLLs that aren't part of Windows:" $foreign >&2
    echo "link them statically, or add a Windows system DLL to the list here" >&2
    exit 1
  fi
fi
if [ "$platform" = android ]; then
  # The library must load from an app on any Android since the API level: it may need only
  # bionic's and the NDK's system libraries. And it must report the lock's library_version;
  # no x86 runner can load an aarch64 Android library to ask it (`gth cores check` can't),
  # so look for the string in the file.
  readelf="$ndk_bin/llvm-readelf"
  machine=$("$readelf" -h "$lib" | sed -n 's/^ *Machine: *//p')
  if [ "$machine" != AArch64 ]; then
    echo "$lib is for '$machine', not AArch64" >&2
    exit 1
  fi
  needed=$("$readelf" -d "$lib" | sed -n 's/.*(NEEDED).*\[\(.*\)\]/\1/p')
  needed_list=$(paste -sd ' ' - <<<"$needed")
  if ! grep -qx libc.so <<<"$needed"; then
    echo "$lib doesn't link libc.so (NEEDED: $needed_list): is llvm-readelf's output parsed?" >&2
    exit 1
  fi
  foreign=$(grep -vxE 'lib(c|m|dl|log|z)\.so' <<<"$needed" || true)
  if [ -n "$foreign" ]; then
    echo "$lib needs libraries that aren't Android system libraries: $(paste -sd ' ' - <<<"$foreign")" >&2
    echo "link them statically, or add a system library to the list here" >&2
    exit 1
  fi
  case $name in
    # FBNeo formats its version at run time from its build number, then GIT_DATE and the
    # commit (`v1.0.0.03 261128 GIT59f8620`): only the last two are strings in the file.
    fbneo) read -ra parts <<<"${LIBRARY_VERSION#* }" ;;
    *) parts=("$LIBRARY_VERSION") ;;
  esac
  for part in "${parts[@]}"; do
    if ! grep -qaF -- "$part" "$lib"; then
      echo "$lib doesn't contain '$part' from library_version '$LIBRARY_VERSION'" >&2
      exit 1
    fi
  done
  echo "$lib: aarch64, needs $needed_list, has library_version '$LIBRARY_VERSION'"
fi
echo "$lib"
