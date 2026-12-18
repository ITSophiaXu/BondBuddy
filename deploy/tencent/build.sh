#!/bin/sh
set -eu
# Run from repository root with a fixed commit SHA as BB_IMAGE_TAG.
: "${BB_IMAGE_TAG:?set the exact source commit SHA}"
for target in api worker web; do
  docker build --pull --build-arg "BB_RELEASE_SHA=$BB_IMAGE_TAG" \
    --target "$target" -f deploy/m1/Dockerfile \
    -t "bondbuddy-t2-${target}-base:${BB_IMAGE_TAG}" .
  docker build --build-arg "BASE_IMAGE=bondbuddy-t2-${target}-base:${BB_IMAGE_TAG}" \
    -f "deploy/tencent/Dockerfile.${target}" \
    -t "bondbuddy-t2-${target}:${BB_IMAGE_TAG}" .
done
docker build -f deploy/tencent/Dockerfile.backup \
  -t "bondbuddy-t2-backup:${BB_IMAGE_TAG}" .
