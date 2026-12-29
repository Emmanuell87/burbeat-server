#!/usr/bin/env bash
# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only
#
# Makes the ffmpeg that goes with the server: only what it asks of it
# (take the audio out of its container, measure its loudness and silence).
# A few MB instead of 185, and LGPL: no GPL part gets in.
#
#   build_ffmpeg.sh <ffmpeg's source folder> <out folder>
#   build_ffmpeg.sh <ffmpeg's source folder> <out folder> <NDK> aarch64|x86_64
#
# The first makes Windows' ffmpeg.exe; the second, Android's (libffmpeg.so:
# a program, under the only kind of name Android installs).
#
# Run in Git Bash, with a mingw-w64 gcc and GNU make in the PATH (MSYS2's
# gcc and the Android NDK's make do). The source: https://ffmpeg.org/releases
set -euo pipefail
source_dir=$(cd "$1" && pwd)
mkdir -p "$2"
out=$(cd "$2" && pwd)

if [ $# -gt 2 ]; then
  tools=$(echo "$3"/toolchains/llvm/prebuilt/*/bin)
  # By name: ffmpeg keeps inside how it was made, with any folder in it.
  export PATH="$(cygpath -u "$tools"):$PATH"
  made=ffmpeg
  # -Wl…: newer phones' memory pages. The optimized parts for x86 need nasm,
  # and only the emulator would use them.
  target=(--target-os=android --arch="$4" --enable-cross-compile
    --cc="clang --target=$4-linux-android24" --ar=llvm-ar
    --nm=llvm-nm --ranlib=llvm-ranlib --strip=llvm-strip
    --host-cc=gcc --enable-pthreads --extra-ldflags=-Wl,-z,max-page-size=16384)
  strip=llvm-strip
  name=libffmpeg.so
else
  made=ffmpeg.exe
  target=(--target-os=mingw32 --arch=x86_64 --cc=gcc --enable-w32threads
    --extra-ldflags=-static)
  strip=strip
  name=ffmpeg.exe
fi
# In a copy, so one can be made after another. (Not beside the source: make
# would get its path as only this shell writes it.)
work=$(mktemp -d)
trap 'rm -rf "${work:?}"' EXIT
cp -r "$source_dir/." "$work"
cd "$work"
# As both this shell and Windows' compilers read it.
export TMPDIR=$(cygpath -m "$work")

list() { local IFS=,; echo "$*"; }
formats=$(list matroska mov ogg mp3 aac flac wav)
written=$(list ogg opus ipod mp4 mov matroska webm mp3 adts flac wav null)
codecs=$(list opus vorbis aac mp3 mp3float flac alac pcm_s16le pcm_s24le pcm_f32le)

./configure "${target[@]}" \
  --disable-everything --disable-autodetect --disable-network --disable-doc \
  --disable-debug --disable-x86asm --disable-avdevice --disable-swscale \
  --disable-ffplay --disable-ffprobe \
  --enable-demuxer="$formats" --enable-muxer="$written" \
  --enable-decoder="$codecs" --enable-encoder=pcm_s16le \
  --enable-parser=opus,vorbis,aac,mpegaudio,flac \
  --enable-bsf=aac_adtstoasc \
  --enable-filter=ebur128,silencedetect,aresample,aformat,anull \
  --enable-protocol=file,pipe
make -j"${JOBS:-8}" "$made"
"$strip" "$made"
cp "$made" "$out/$name"
cp "$source_dir/COPYING.LGPLv2.1" "$out/ffmpeg-LICENSE.txt"
ls -l "$out/$name"
