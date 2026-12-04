# AWS EC2 deployment and S3 archival

This guide describes a single-EC2 Docker Compose deployment. For production-grade availability, use a managed container platform and managed Redis/PostgreSQL rather than colocating stateful services on one host.

## 1. Prepare AWS resources

1. Create an S3 bucket with Block Public Access enabled and versioning/lifecycle policies appropriate for your retention requirements.
2. Create an EC2 instance with a current Ubuntu LTS or Amazon Linux image. Size it for the expected PR fan-out and LLM concurrency.
3. Attach an instance profile with a policy restricted to the archive bucket and prefix:

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Effect": "Allow",
         "Action": ["s3:PutObject"],
         "Resource": "arn:aws:s3:::YOUR_ARCHIVE_BUCKET/pr-review/*"
       }
     ]
   }
   ```

   The archiver uses EC2 instance-role credentials through boto3's default credential chain. Do not put AWS access keys in `.env`, source code, or user data.
4. Configure the instance security group to permit HTTPS from your ingress/load balancer. Do not expose PostgreSQL (`5432`) or Redis (`6379`) to the internet. Prefer an HTTPS load balancer or reverse proxy for GitHub webhook traffic.

## 2. Install and deploy

Install Docker Engine and the Docker Compose plugin using the official instructions for the instance's operating system. Then:

```bash
git clone <repository-url> /opt/pr-review
cd /opt/pr-review
cp .env.example .env
```

Edit `/opt/pr-review/.env` and set the chat credentials, `GITHUB_WEBHOOK_SECRET`, a strong `POSTGRES_PASSWORD`, and GitHub PAT or App configuration. Set `GITHUB_APP_PRIVATE_KEY` to an absolute path on the EC2 host and store the private key in a root-readable file with restrictive permissions (for example `chmod 600`). The Compose file mounts the configured key into the API and worker containers.

Start and inspect the services:

```bash
docker compose up --build -d
docker compose ps
docker compose logs --tail=100 webhook worker
```

Configure the GitHub webhook URL as `https://<your-domain>/webhook`, select pull request `opened` and `reopened` events, and enter the same secret configured on the host. The API validates the HMAC before queuing jobs. Redis and PostgreSQL are internal Compose services and should remain private.

The included Compose setup stores Redis and PostgreSQL data in Docker volumes on this host. Back up or replace these volumes with managed services before relying on the deployment for high availability.

## 3. Archive logs and artifacts to S3

The project includes [`archive_to_s3.py`](./archive_to_s3.py), a boto3-based uploader. Install its optional dependency on the host:

```bash
cd /opt/pr-review
uv sync --extra aws
```

Collect container logs into a staging directory and place any review artifacts you want retained under that directory. The webhook review path posts results to GitHub and does not currently persist a report file itself; archive only reports that another process has explicitly generated.

```bash
archive_root=/var/lib/pr-review/archive/$(date -u +%Y/%m/%d/%H%M%S)
mkdir -p "$archive_root/logs" "$archive_root/artifacts"
docker compose logs --no-color --since 24h webhook worker > "$archive_root/logs/containers.log"
# Copy explicitly generated reports into "$archive_root/artifacts" if available.

AWS_DEFAULT_REGION=us-east-1 \
S3_ARCHIVE_BUCKET=YOUR_ARCHIVE_BUCKET \
uv run --extra aws python aws/archive_to_s3.py \
  --source-dir "$archive_root" \
  --prefix "pr-review/$(hostname)/$(date -u +%Y/%m/%d)"
```

The uploader preserves directory-relative object paths and requests SSE-S3 encryption. boto3 picks up credentials from the EC2 instance profile. Failed uploads produce a non-zero exit status; review the process logs and retry rather than deleting the staging copy.

Schedule the collection/upload commands with a systemd timer or cron. Keep local staging retention bounded after confirming successful uploads, and configure an S3 lifecycle policy to expire or transition archived objects according to your organization's retention policy. Monitor available disk space because container logs and staged archives consume host storage.
