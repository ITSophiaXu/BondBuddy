#!/bin/sh
set -eu
: "${DATABASE_URL:?DATABASE_URL is required}"
: "${COS_BUCKET:?COS_BUCKET is required}"
: "${COS_REGION:?COS_REGION is required}"
: "${COS_ENDPOINT:?COS_ENDPOINT is required}"
: "${COS_SECRET_ID:?COS_SECRET_ID is required}"
: "${COS_SECRET_KEY:?COS_SECRET_KEY is required}"
export AWS_ACCESS_KEY_ID="$COS_SECRET_ID" AWS_SECRET_ACCESS_KEY="$COS_SECRET_KEY"
export AWS_DEFAULT_REGION="$COS_REGION"
prefix="${BB_DB_BACKUP_PREFIX:-database/daily}"
endpoint="--endpoint-url=$COS_ENDPOINT"
while :; do
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  file="/tmp/bondbuddy-${stamp}.dump"
  pg_dump --format=custom --no-owner --no-acl --file="$file" "$DATABASE_URL"
  aws "$endpoint" s3 cp "$file" "s3://${COS_BUCKET}/${prefix}/${stamp}.dump" --only-show-errors
  rm -f "$file"
  cutoff="$(date -u -d '14 days ago' +%Y-%m-%dT%H:%M:%S)"
  aws "$endpoint" s3api list-objects-v2 --bucket "$COS_BUCKET" --prefix "${prefix}/" \
    --query "Contents[?LastModified<='${cutoff}'].Key" --output text |
  tr '\t' '\n' | while IFS= read -r key; do
    case "$key" in ''|None) continue ;; esac
    aws "$endpoint" s3api delete-object --bucket "$COS_BUCKET" --key "$key" >/dev/null
  done
  sleep 86400
done
