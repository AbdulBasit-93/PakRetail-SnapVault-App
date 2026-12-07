# SnapVault Media Portal - PakRetail Logistics

High-availability, auto-scaling AWS deployment of a stateless Flask app.
Delivery riders upload parcel receipt photos from their phones; photos are stored in a **private S3 bucket** and shown in a live gallery. Every page shows **which EC2 server answered**, so you can watch the load balancer spread traffic.

> Client brief: see [`docs/client-ticket.md`](docs/client-ticket.md)
>
> **Tech:** Python Flask · Gunicorn · Nginx · Amazon VPC · EC2 · Golden AMI · Application Load Balancer · Auto Scaling · S3 · IAM · Route 53 · CloudWatch

---

## Architecture

![SnapVault AWS Architecture](docs/architecture.png)

| Piece | Why it is there |
|---|---|
| Custom VPC, 2 public subnets in 2 AZs | If one AZ fails, the other keeps serving |
| Private S3 bucket | Images live outside the servers, so servers are **stateless** and can be replaced any time |
| IAM Role (Instance Profile) | The app gets temporary credentials automatically - no access keys anywhere |
| Presigned URLs | Browser can see a private image for 1 hour without making the bucket public |
| Golden AMI + Launch Template | Every new server boots with the app already running |
| ALB + `/health` | Sends traffic only to healthy servers |
| Auto Scaling (target tracking, 50 requests/target/minute) | Adds servers when traffic grows, removes them when it drops |
| Route 53 | Friendly domain name instead of a long ALB DNS name |

---

## Repository layout

```
pakretail-snapvault-app/
├── README.md            # this runbook
├── .gitignore
├── .env.example         # S3_BUCKET_NAME, AWS_REGION, PORT
├── requirements.txt
├── app.py               # Flask app: /  /upload  /health
├── templates/index.html # UI with "Served by Server" badge
├── static/style.css
├── deploy/
│   ├── setup.sh         # idempotent Ubuntu setup (Nginx + Gunicorn + systemd)
│   └── nginx.conf       # port 80 -> 127.0.0.1:5000, 10 MB uploads
└── docs/
    ├── client-ticket.md # freelance client brief
    └── architecture.png # AWS architecture diagram
```

## Run locally (optional)

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # set S3_BUCKET_NAME
aws configure                 # local only; on EC2 the IAM Role is used
python app.py                 # http://localhost:5000
```

---

## Names used in this runbook

| Item | Name |
|---|---|
| Region | `ap-south-1` (Mumbai) |
| VPC | `snapvault-vpc` - `10.0.0.0/16` |
| Subnets | `10.0.0.0/20` (ap-south-1a), `10.0.16.0/20` (ap-south-1b) - both public |
| S3 bucket | `pakretail-snapvault-<yourname>-2026` |
| IAM Role | `SnapVault-EC2-Role` |
| Security groups | `alb-sg`, `web-sg` |
| Key pair | `snapvault-key` |
| AMI | `snapvault-golden-ami-v1` |
| Launch Template | `snapvault-lt` |
| Target Group | `snapvault-tg` |
| Load Balancer | `snapvault-alb` |
| Auto Scaling Group | `snapvault-asg` |
| Domain | `<yourdomain>` (free domain from DigitalPlat FreeDomain) |

---

## Phase 0 - Do this first (DNS takes time)

1. Get a free domain from **DigitalPlat FreeDomain** (e.g. `snapvault-yourname.dpdns.org`).
2. **Route 53 → Hosted zones → Create hosted zone** → Domain name = your domain → **Public** → Create.
3. Copy the 4 **NS** values from the hosted zone.
4. In the DigitalPlat dashboard, open your domain → **Nameservers** → paste the 4 NS values (without the trailing dot) → Save.
5. Check later (PowerShell): `nslookup -type=NS <yourdomain> 8.8.8.8` → should print the 4 `awsdns` servers.

> **No Route 53 on your account?** (Free plan error *"Free Tier accounts are not supported for this service"*) Register the domain with **DigitalPlat DNS** instead and add a **CNAME**: name `app` → value = your ALB DNS name. Open `http://app.<yourdomain>`. For Phase 1, an **A** record → EC2 public IP works the same way.

---

## Phase 1 - S3 + IAM + VPC + single EC2 + Route 53

### 1. Private S3 bucket
1. **S3 → Create bucket** → name `pakretail-snapvault-<yourname>-2026`, Region `ap-south-1`.
2. Object Ownership: **ACLs disabled**. **Block all public access: ON** (keep all 4 boxes ticked).
3. Encryption: SSE-S3 (default) → **Create bucket**.

### 2. IAM Role for EC2 (no access keys)
1. **IAM → Policies → Create policy → JSON** and paste (change the bucket name):
```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ListBucket",
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::pakretail-snapvault-yourname-2026"
    },
    {
      "Sid": "ReadWriteReceipts",
      "Effect": "Allow",
      "Action": ["s3:PutObject", "s3:GetObject"],
      "Resource": "arn:aws:s3:::pakretail-snapvault-yourname-2026/receipts/*"
    }
  ]
}
```
   Name it `SnapVault-S3-Access`.
2. **IAM → Roles → Create role** → Trusted entity **AWS service → EC2** → attach `SnapVault-S3-Access` → name `SnapVault-EC2-Role` → Create.

### 3. VPC (2 public subnets in 2 AZs)
1. **VPC → Create VPC → VPC and more**.
2. Name `snapvault`, IPv4 CIDR `10.0.0.0/16`, **AZs: 2**, **Public subnets: 2**, **Private subnets: 0**, **NAT gateways: None**, **VPC endpoints: None** → Create.
3. For **each** public subnet: **Actions → Edit subnet settings → Enable auto-assign public IPv4 address** → Save.
4. Open the **Resource map**: VPC → 2 subnets → 1 route table (`0.0.0.0/0 → igw`) → Internet Gateway.

### 4. Security groups
| SG | Inbound rules |
|---|---|
| `alb-sg` | HTTP 80 from `0.0.0.0/0` |
| `web-sg` | SSH 22 from **My IP**; HTTP 80 from `0.0.0.0/0` (**Phase 1 only** - changed to `alb-sg` in Phase 2) |

### 5. Launch one EC2 and deploy
1. **EC2 → Launch instance**: name `snapvault-web-1`, **Ubuntu Server 24.04 LTS**, `t3.micro`, key pair `snapvault-key`.
2. Network: `snapvault-vpc`, public subnet (ap-south-1a), auto-assign public IP **Enable**, SG `web-sg`.
3. **Advanced details → IAM instance profile → `SnapVault-EC2-Role`** → Launch.
4. SSH in and deploy:
```bash
ssh -i snapvault-key.pem ubuntu@<EC2_PUBLIC_IP>

git clone https://github.com/<your-github>/pakretail-snapvault-app.git
cd pakretail-snapvault-app
sudo S3_BUCKET_NAME=pakretail-snapvault-yourname-2026 AWS_REGION=ap-south-1 bash deploy/setup.sh
```
   Expected last lines:
```
[setup] DONE. App is healthy:
{"az":"ap-south-1a","instance_id":"i-0abc...","private_ip":"10.0.x.x","server":"ip-10-0-x-x...","status":"healthy"}
```
5. Browser: `http://<EC2_PUBLIC_IP>` → upload a photo from your phone → it appears in the gallery.
6. Prove the bucket is private: S3 → open the object → copy **Object URL** → open it → **AccessDenied**.

### 6. Route 53 → single EC2
**Hosted zone → Create record** → Record name: *(blank)* → Type **A** → Value `<EC2_PUBLIC_IP>` → TTL **60** → Create.
Test: `http://<yourdomain>` opens the app.

---

## Phase 2 - Golden AMI + Launch Template + ALB + Auto Scaling

### 7. Golden AMI
**EC2 → select `snapvault-web-1` → Actions → Image and templates → Create image** → name `snapvault-golden-ami-v1` → Create.
Wait for **AMIs → Status: Available** (about 5 minutes - build the ALB meanwhile).

### 8. Target Group
**EC2 → Target groups → Create** → type **Instances** → name `snapvault-tg` → HTTP 80 → VPC `snapvault-vpc`.
Health check: path **`/health`**, Advanced: healthy threshold **2**, unhealthy **3**, timeout **5 s**, interval **10 s**, success code 200.
Do **not** register any targets (the ASG will) → Create.
After creating: **Attributes → Deregistration delay = 30 s** (faster demo).

### 9. Application Load Balancer
**EC2 → Load balancers → Create → Application Load Balancer**
- Name `snapvault-alb`, **Internet-facing**, IPv4
- VPC `snapvault-vpc`, tick **both AZs** with their public subnets
- Security group **`alb-sg`** only (remove default)
- Listener **HTTP : 80 → forward to `snapvault-tg`** → Create.

### 10. Launch Template
**EC2 → Launch templates → Create**
- Name `snapvault-lt`, tick **Auto Scaling guidance**
- AMI: **My AMIs → `snapvault-golden-ami-v1`**, type `t3.micro`, key `snapvault-key`
- Network: **don't include subnet**, SG **`web-sg`**
- **Advanced details → IAM instance profile → `SnapVault-EC2-Role`** → Create.

> **Option B (no Golden AMI):** use plain Ubuntu 24.04 and paste in **User data**:
> ```bash
> #!/bin/bash
> export REPO_URL=https://github.com/<your-github>/pakretail-snapvault-app.git
> export S3_BUCKET_NAME=pakretail-snapvault-yourname-2026 AWS_REGION=ap-south-1
> git clone "$REPO_URL" /tmp/snapvault && bash /tmp/snapvault/deploy/setup.sh
> ```
> Slower boot (~3 min) but always gets the newest code.

### 11. Auto Scaling Group
**EC2 → Auto Scaling groups → Create**
1. Name `snapvault-asg`, template `snapvault-lt` (Latest).
2. VPC `snapvault-vpc`, **both public subnets**.
3. **Attach to an existing load balancer** → `snapvault-tg`. Tick **Turn on Elastic Load Balancing health checks**, grace period **60 s**.
4. Capacity: **Desired 2, Min 2, Max 5** (Free plan accounts: use **Max 3** - the default limit is 8 vCPU = 4 x t3.micro per region).
5. Scaling: **Target tracking** → metric **Application Load Balancer request count per target** → target group `snapvault-tg` → **Target value 50** → Instance warmup **60 s**.
6. Tick **Enable group metrics collection within CloudWatch** → Create.
7. Add tag `Name = snapvault-asg-web`. Wait until **Target group → Targets** shows **2 healthy**.

### 12. Route 53 → ALB
**Hosted zone → select the A record → Edit** → turn **Alias ON** → Route traffic to **Alias to Application and Classic Load Balancer** → Region `ap-south-1` → `snapvault-alb` → Save.
Test: `http://<yourdomain>` → refresh a few times → the **Served by Server** badge changes between 2 private IPs.

### 13. Lock down the servers (after DNS points to the ALB = no downtime)
1. **web-sg → Edit inbound rules** → delete `HTTP 80 from 0.0.0.0/0` → add **HTTP 80, Source = `alb-sg`** → Save.
2. **Terminate `snapvault-web-1`** (not part of the ASG; its AMI is saved).

Now servers accept web traffic **only** from the load balancer.

---

## Phase 3 - Live load test (watch Auto Scaling)

**Target value 50 = 50 requests per server per minute.** It is low on purpose so scaling is easy to see in class.
Scale-out needs **3 minutes above target** + ~1-2 minutes to boot. Scale-in waits **15 minutes** below target.

### Open 4 screens
1. **ASG → Activity** tab (and **Instance management** tab)
2. **Target group → Targets** tab
3. **CloudWatch → Alarms** → `TargetTracking-snapvault-asg-AlarmHigh-...`
4. **Load-generator EC2** (2 SSH windows) - a separate Ubuntu `t3.micro` in a public subnet, SG `loadgen-sg` with SSH 22 from My IP only. Not part of the ASG. (Or use CloudShell if your account has it.)

### Window 1 - watch which server answers
```bash
while true; do curl -s http://<yourdomain>/health | grep -o '"private_ip": *"[^"]*"'; sleep 1; done
```

### Window 2 - generate load with ApacheBench
```bash
sudo apt update && sudo apt install -y apache2-utils   # Ubuntu load generator
# CloudShell (Amazon Linux): sudo dnf install -y httpd-tools
ulimit -n 10000                                         # avoids 'Too many open files' at 200 users

# Round 1 - 50 concurrent users for 3 minutes
ab -k -c 50  -t 180 -n 10000000 http://<yourdomain>/

# Round 2 - 100 concurrent users for 3 minutes
ab -k -c 100 -t 180 -n 10000000 http://<yourdomain>/

# Round 3 - 200 concurrent users for 4 minutes
ab -k -c 200 -t 240 -n 10000000 http://<yourdomain>/
```
`-c` = users at the same time, `-t` = seconds to run, `-n` = max requests (set high so `-t` decides), `-k` = keep-alive. Keep the trailing `/`.

Read in the result: **Requests per second**, **Failed requests: 0**, **Non-2xx responses** (should not appear), and the latency percentiles.

### What students should see
| Time | What happens |
|---|---|
| 0-3 min | Alarm goes **In alarm**; requests per target far above 50 |
| 3-5 min | ASG Activity: *Launching a new EC2 instance*; desired capacity rises |
| 5-7 min | New targets **initial → healthy**; tab 1 starts showing new IPs |
| Round 2-3 | ASG reaches **5** servers; `ab` still shows **Failed requests: 0** |
| +15 min after load stops | Low alarm fires, ASG scales back to 2 |

### Optional live dashboard tool: `oha`
`oha` shows a live, colourful graph of requests per second in the terminal:
```bash
curl -sL https://github.com/hatoo/oha/releases/latest/download/oha-linux-amd64 -o oha && chmod +x oha
./oha -z 3m -c 100 http://<yourdomain>/
```

---

## Troubleshooting

| Problem | Fix |
|---|---|
| Page says *Could not read the S3 bucket: AccessDenied* | IAM Role not attached (EC2 → Actions → Security → Modify IAM role) or wrong bucket name in the policy |
| Images broken, URL shows `SignatureDoesNotMatch` | `AWS_REGION` in `.env` must match the bucket's region |
| `502 Bad Gateway` | Gunicorn is down: `sudo systemctl status snapvault`, `sudo journalctl -u snapvault -n 50` |
| `413 Request Entity Too Large` | File over 10 MB |
| Targets **unhealthy** | `web-sg` must allow HTTP 80 from `alb-sg`; check `curl localhost/health` on the server |
| Domain does not open | NS not delegated yet: `dig +short NS <yourdomain>`; or record not an Alias to the ALB |
| ASG does not scale | Wait 3+ minutes; metric must be ALB request count per target on `snapvault-tg` |
| `VpcLimitExceeded` | Max 5 VPCs per region - delete old lab VPCs (keep the default VPC) |
| ASG: *more vCPU capacity than your current vCPU limit of 8* | 8 vCPU = 4 x t3.micro per region. Delete old ASGs/servers, set **Max 3**, or request a quota increase (Service Quotas → EC2 → Running On-Demand Standard instances) |
| Subnet AZ *invalid* | AZs must belong to your region (e.g. `ap-south-1a`, `ap-south-1b`) |
| Targets go unhealthy under 200 users | t3.micro is saturated - use `-c 100` or set Max to 6 |

Useful server commands:
```bash
sudo systemctl status snapvault nginx
sudo journalctl -u snapvault -f
curl -s localhost/health
cat /opt/snapvault/.env
```

## Update the app later
Change code → push to GitHub → on one server `cd ~/pakretail-snapvault-app && git pull && sudo bash deploy/setup.sh` → create `snapvault-golden-ami-v2` → new Launch Template version → **ASG → Instance refresh**.

## Clean up (avoid charges)
1. Delete **Auto Scaling group** (terminates its servers)
2. Delete **Load balancer**, then **Target group**
3. Delete **Launch template**; **Deregister AMI** and delete its **snapshot**
4. **Empty** then delete the **S3 bucket**
5. Delete **Route 53 records** (A record) and the **hosted zone** ($0.50/month)
6. Delete the **VPC** (removes subnets, route table, IGW, security groups)
7. Delete IAM role `SnapVault-EC2-Role`, policy `SnapVault-S3-Access`, key pair `snapvault-key`

## Security notes
- No access keys in code, `.env`, AMI or GitHub. `.env` and `*.pem` are in `.gitignore`.
- Bucket stays private; images are shared only through 1-hour presigned URLs.
- IAM policy allows only this bucket and only the `receipts/` folder.
- Servers accept HTTP only from the ALB security group.
