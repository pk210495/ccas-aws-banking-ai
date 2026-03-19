#!/bin/bash
# ─────────────────────────────────────────────────────────────────────────────
# CCAS-AWS Banking AI — Lambda Packaging Script
# Packages and uploads all Lambda function ZIPs to S3
# Usage: ./scripts/package-lambdas.sh [ARTIFACTS_BUCKET] [REGION]
# ─────────────────────────────────────────────────────────────────────────────

set -euo pipefail

ARTIFACTS_BUCKET="${1:-ccas-banking-artifacts}"
REGION="${2:-us-east-1}"
BUILD_DIR="$(pwd)/.build"

mkdir -p "$BUILD_DIR"

echo "Packaging Lambda functions..."
echo "Artifacts bucket: $ARTIFACTS_BUCKET"
echo "Build dir: $BUILD_DIR"

# ─── Helper: Package Lambda ───────────────────────────────────────────────────
package_lambda() {
  local name="$1"
  local source_dir="$2"
  local zip_name="$3"
  local tmp_dir="$BUILD_DIR/$name"

  echo ""
  echo "  Packaging: $name → $zip_name"

  rm -rf "$tmp_dir"
  mkdir -p "$tmp_dir"

  # Copy source files
  cp -r "$source_dir/"* "$tmp_dir/"

  # Install dependencies if requirements.txt exists
  if [ -f "$source_dir/requirements.txt" ]; then
    pip install \
      --target "$tmp_dir" \
      --requirement "$source_dir/requirements.txt" \
      --quiet
  fi

  # Create ZIP
  local zip_path="$BUILD_DIR/$zip_name"
  rm -f "$zip_path"
  cd "$tmp_dir"
  zip -r "$zip_path" . -x "*.pyc" -x "__pycache__/*" -x "*.dist-info/*" -x "*.egg-info/*" > /dev/null
  cd - > /dev/null

  # Upload to S3
  aws s3 cp "$zip_path" "s3://$ARTIFACTS_BUCKET/lambda/$zip_name" \
    --region "$REGION"

  echo "  ✓ Uploaded: s3://$ARTIFACTS_BUCKET/lambda/$zip_name"
  ls -lh "$zip_path" | awk '{print "  Size:", $5}'
}

# ─── Package Each Lambda ──────────────────────────────────────────────────────

package_lambda \
  "action-groups" \
  "src/lambda/action-groups" \
  "action-groups.zip"

package_lambda \
  "chat-websocket" \
  "src/lambda/chat-websocket" \
  "chat-websocket.zip"

package_lambda \
  "nova-sonic-handler" \
  "src/lambda/nova-sonic-handler" \
  "nova-sonic-handler.zip"

package_lambda \
  "connect-integration" \
  "src/lambda/connect-integration" \
  "connect-integration.zip"

echo ""
echo "✓ All Lambda packages uploaded to s3://$ARTIFACTS_BUCKET/lambda/"

# Cleanup
rm -rf "$BUILD_DIR"
echo "✓ Build directory cleaned"
