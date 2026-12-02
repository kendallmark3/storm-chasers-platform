#!/usr/bin/env bash
# Builds build/lambda.zip for the python3.12 x86_64 Lambda runtime. No Docker needed:
# pip downloads manylinux wheels for the target platform.
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf build/pkg build/lambda.zip
mkdir -p build/pkg
python3 -m pip install -q --platform manylinux2014_x86_64 --implementation cp --python-version 3.12 \
  --only-binary=:all: --target build/pkg -r requirements.txt
# boto3/botocore ship with the runtime too, but we keep the pinned copy for reproducibility.
find build/pkg -name "__pycache__" -type d -prune -exec rm -rf {} +
find build/pkg -name "tests" -type d -path "*/numpy/*" -prune -exec rm -rf {} +
cp -R app config build/pkg/
(cd build/pkg && zip -qr9 ../lambda.zip . -x "*.pyc")
echo "built build/lambda.zip ($(du -h build/lambda.zip | cut -f1))"
