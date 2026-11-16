# Deploy RepoAgent with Docker on AWS (Free Tier friendly)

RepoAgent ships a **web UI** on port **8000** (Chat, Plan, Tasks, HITL tool approvals). On AWS you typically run:

1. **EC2** (t3.micro, free-tier eligible) with Docker
2. **Amazon ECR** to store the image
3. **Redis** sidecar (semantic cache)
4. **`docker compose up`** — browse `http://<EC2-IP>:8000`

Set **`REPO_AGENT_API_KEY`** in `.env` before exposing port 8000 on the internet. Prefer **SSH tunnel** (`ssh -L 8000:localhost:8000 …`) if you skip the API key.

## Prerequisites

- AWS account, AWS CLI configured (`aws configure`)
- Docker on your laptop (to build and push)
- `OPENAI_API_KEY` (OpenAI billing is separate from AWS free tier)

## 1. Build and test locally

```bash
cd capstone_project
cp .env.example .env
# Edit .env: OPENAI_API_KEY=sk-...

mkdir -p workspace
# Optional: clone a repo to analyze into workspace/
# git clone https://github.com/you/your-repo.git workspace/your-repo

docker compose up -d --build
```

Open **http://localhost:8000** — use Chat and Plan tabs. Index runs on startup; hit reindex from a future settings endpoint or restart after large file changes.

To analyze a subfolder, set `WORKSPACE_HOST_PATH` before `compose run`:

```bash
export WORKSPACE_HOST_PATH=/absolute/path/to/your/repo
docker compose run --rm -it repo-agent
```

## 2. Push image to Amazon ECR

Replace `REGION` and `ACCOUNT_ID`.

```bash
REGION=ap-south-1
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
REPO_NAME=repo-agent

aws ecr create-repository --repository-name "$REPO_NAME" --region "$REGION" 2>/dev/null || true

aws ecr get-login-password --region "$REGION" \
  | docker login --username AWS --password-stdin "$ACCOUNT_ID.dkr.ecr.$REGION.amazonaws.com"

docker build -t "$REPO_NAME:latest" .
docker tag "$REPO_NAME:latest" "$ACCOUNT_ID.dkr.ecr.$REGION.amazonaws.com/$REPO_NAME:latest"
docker push "$ACCOUNT_ID.dkr.ecr.$REGION.amazonaws.com/$REPO_NAME:latest"
```

## 3. EC2 instance (free tier)

1. **Launch instance**
   - Ubuntu 24.04 LTS
   - **t3.micro** (or t4g.micro)
   - 20–30 GB gp3 root volume
   - Security group: **SSH (22) from your IP**; **HTTP 8000** only if `REPO_AGENT_API_KEY` is set (or use SSH tunnel instead)
2. **Install Docker** on the instance:

```bash
sudo apt update && sudo apt install -y docker.io docker-compose-v2 git
sudo usermod -aG docker ubuntu
# log out and SSH back in
```

3. **Optional swap** (1 GB RAM is tight for Chroma + LangChain):

```bash
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

4. **Pull your app** (clone capstone or copy only compose + env):

```bash
sudo mkdir -p /opt/repo-agent /opt/workspace
sudo chown ubuntu:ubuntu /opt/repo-agent /opt/workspace
cd /opt/repo-agent
git clone <your-capstone-git-url> capstone_project
cd capstone_project
```

5. **ECR login on EC2** (attach IAM policy `AmazonEC2ContainerRegistryReadOnly` to the instance role, or use access keys temporarily):

```bash
REGION=ap-south-1
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
aws ecr get-login-password --region "$REGION" \
  | docker login --username AWS --password-stdin "$ACCOUNT_ID.dkr.ecr.$REGION.amazonaws.com"
```

6. **Configure environment**:

```bash
cp .env.example .env
nano .env
```

Add:

```env
OPENAI_API_KEY=sk-...
REPO_AGENT_IMAGE=ACCOUNT_ID.dkr.ecr.REGION.amazonaws.com/repo-agent:latest
WORKSPACE_HOST_PATH=/opt/workspace
```

7. **Run Redis + agent**:

```bash
docker compose -f docker-compose.aws.yml up -d
```

Browse `http://<EC2_PUBLIC_IP>:8000` (or tunnel port 8000 over SSH).

## 4. Updating the image

On your laptop after code changes:

```bash
docker build -t repo-agent:latest .
docker tag repo-agent:latest "$ACCOUNT_ID.dkr.ecr.$REGION.amazonaws.com/repo-agent:latest"
docker push "$ACCOUNT_ID.dkr.ecr.$REGION.amazonaws.com/repo-agent:latest"
```

On EC2:

```bash
docker compose -f docker-compose.aws.yml pull repo-agent
```

## 5. Persistence and backups

Agent state lives on the **mounted workspace** volume:

- `.educosys/chromadb/` — vector index
- `.educosys/tasks.db` — plan tasks
- `.educosys/memory/` — chat checkpoints

Back up `/opt/workspace` (EBS snapshot or `tar` to S3).

## 6. Cost and limits

| Item | Notes |
|------|--------|
| EC2 t3.micro | ~750 hrs/month free (12 months for new accounts) |
| ECR | Small storage free tier; old images can incur cents |
| OpenAI | Main ongoing cost |
| 1 GB RAM | May OOM; disable cache in `docker/config.yaml` or add swap |

To disable Redis and save RAM, set in `docker/config.yaml`:

```yaml
semantic_cache:
  enabled: false
```

Then run only the agent container (remove Redis from compose or `docker compose run` without depends_on — you may need a one-off `docker run` using the image).

## 7. IAM role for ECR (recommended)

Create an IAM role for EC2 with `AmazonEC2ContainerRegistryReadOnly`, attach to the instance, and drop long-lived AWS keys from `.env`.

## Troubleshooting

| Issue | Fix |
|-------|-----|
| `cannot connect to Redis` | `docker compose up -d redis`; check `redis://redis:6379` in `docker/config.yaml` |
| `OPENAI_API_KEY` missing | Set in `.env` on host; passed via `compose` `environment` |
| Permission on `/workspace` | `chown -R 1000:1000 /opt/workspace` (container user `agent` uid 1000) |
| MCP / GitHub tools fail | Set `GITHUB_TOKEN` in `.env` if using GitHub MCP |

## Next step (real “production API”)

For a URL + team access, add a FastAPI wrapper, API keys, and run behind nginx on the same EC2 (still free tier) or an ALB. The Docker image here is the runtime for that service.