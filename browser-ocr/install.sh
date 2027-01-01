#!/bin/sh
set -eu
cd "$(dirname "$0")"
target=../static/engines
mkdir -p "$target"
cp node_modules/mupdf/dist/mupdf.js node_modules/mupdf/dist/mupdf-wasm.js node_modules/mupdf/dist/mupdf-wasm.wasm "$target"
cp node_modules/tesseract.js-core/tesseract-core-simd-lstm.js node_modules/tesseract.js-core/tesseract-core-simd-lstm.wasm "$target"
cp node_modules/mupdf/LICENSE "$target/mupdf-license.txt"
cp node_modules/tesseract.js-core/LICENSE "$target/tesseract-license.txt"
if [ -n "${1:-}" ]; then cp "$1" "$target/eng.traineddata"; fi
