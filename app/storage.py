"""Artifact storage: S3 when ARTIFACT_BUCKET is set, else a local runs/ directory."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

CONTENT_TYPES = {".md": "text/markdown; charset=utf-8", ".json": "application/json"}


class ArtifactStore:
    def __init__(self, bucket: Optional[str], local_dir: Path, region: str = "us-east-1", s3_client=None):
        self.bucket = bucket
        self.local_dir = Path(local_dir)
        self._s3 = s3_client
        self.region = region

    @property
    def s3(self):
        if self._s3 is None:
            import boto3
            self._s3 = boto3.client("s3", region_name=self.region)
        return self._s3

    def location(self, execution_id: str) -> str:
        return f"s3://{self.bucket}/executions/{execution_id}/" if self.bucket else str(self.local_dir / execution_id)

    def put(self, execution_id: str, name: str, body: str) -> None:
        if self.bucket:
            ext = Path(name).suffix
            self.s3.put_object(Bucket=self.bucket, Key=f"executions/{execution_id}/{name}", Body=body.encode(),
                               ContentType=CONTENT_TYPES.get(ext, "text/plain"), ServerSideEncryption="AES256")
        else:
            d = self.local_dir / execution_id
            d.mkdir(parents=True, exist_ok=True)
            (d / name).write_text(body, encoding="utf-8")

    def get(self, execution_id: str, name: str) -> Optional[str]:
        if self.bucket:
            try:
                return self.s3.get_object(Bucket=self.bucket, Key=f"executions/{execution_id}/{name}")["Body"].read().decode()
            except self.s3.exceptions.NoSuchKey:
                return None
        p = self.local_dir / execution_id / name
        return p.read_text(encoding="utf-8") if p.exists() else None

    def put_status(self, eid: str, **fields) -> None:
        current = json.loads(self.get(eid, "status.json") or "{}")
        current.update(fields)
        self.put(eid, "status.json", json.dumps(current, indent=2, default=str))
