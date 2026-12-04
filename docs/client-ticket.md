# Freelance Job Ticket - PKR-OPS-2026-117

| Field | Details |
|---|---|
| **Client** | PakRetail Logistics (Karachi) |
| **Project** | SnapVault Media Portal - High-Availability Cloud Deployment |
| **Contact** | Operations Manager, PakRetail Logistics |
| **Platform** | Freelance contract (fixed price) |
| **Budget** | USD 450 (fixed) |
| **Deadline** | Live demo in 1 session (80 minutes) |
| **Priority** | High |
| **Cloud** | AWS, region `ap-south-1` (Mumbai) |

---

## 1. The problem (in the client's words)

> "Our delivery riders take photos of parcel receipts and send them on WhatsApp.
> Photos get lost, nobody can find them later, and when we tried a small website
> on one server it went down during the Eid rush. We need a simple portal where
> riders upload receipts from their phones, the photos are kept safely, and the
> site does not go down when 200 riders use it at the same time."

## 2. What the client needs (requirements)

| # | Requirement | Must / Nice |
|---|---|---|
| R1 | Riders can upload a receipt photo from a phone browser (max 10 MB) | Must |
| R2 | Home page shows a live gallery of the latest receipts | Must |
| R3 | Photos are stored in **Amazon S3**, never on the server's disk | Must |
| R4 | The S3 bucket is **private** (Block all public access = ON) | Must |
| R5 | **No AWS access keys** in code or on servers - use an IAM Role | Must |
| R6 | At least **2 servers in 2 Availability Zones** behind a load balancer | Must |
| R7 | Servers **add themselves** when traffic grows (Auto Scaling, max 5) | Must |
| R8 | Site opens on the client's **own domain name** (Route 53) | Must |
| R9 | Each page shows **which server** answered (for the client's IT team to verify) | Must |
| R10 | A `/health` page for the load balancer | Must |
| R11 | Proof under load: 200 concurrent users with 0 failed requests | Nice |

## 3. Out of scope (do not build)

- User login / rider accounts
- HTTPS certificate (can be added later with ACM on the ALB)
- Mobile app (browser only)
- Database (S3 is the only storage)

## 4. Deliverables

1. GitHub repository `pakretail-snapvault-app` (code + README runbook)
2. Running stack on AWS: VPC, private S3 bucket, IAM Role, Golden AMI, Launch Template, ALB, Auto Scaling Group, Route 53 record
3. Load test report: screenshot of `ab` results + ASG Activity history showing scale-out
4. Architecture diagram (draw.io or similar)
5. Short hand-over note: how to scale, how to update the app, how to delete everything

## 5. Acceptance criteria (how the client will test)

- [ ] `http://<client-domain>/` opens the SnapVault page
- [ ] A photo uploaded from a phone appears in the gallery
- [ ] Opening the S3 object URL directly gives **AccessDenied** (bucket is private)
- [ ] Refreshing shows **different server IPs** in the "Served by Server" badge
- [ ] `http://<client-domain>/health` returns `{"status": "healthy", ...}`
- [ ] Stopping one server does not take the site down
- [ ] During the load test the ASG grows from 2 to more servers, with **Failed requests: 0**

## 6. Milestones (80-minute live session)

| Milestone | What is done | Time |
|---|---|---|
| M0 | Read ticket, agree on architecture | 5 min |
| M1 | Phase 1: VPC, S3, IAM, one EC2, domain works | 35 min |
| M2 | Phase 2: Golden AMI, ALB, ASG, domain points to ALB | 25 min |
| M3 | Phase 3: Load test, watch auto scaling | 15 min |

## 7. Message from the client

> "Please keep it simple and cheap. We are a logistics company, not a tech company.
> We just want it to work on Eid, every Eid."

---
*Student task: reply to the client in 3-4 lines confirming scope, timeline and what you need from them (domain name access, AWS account access).*
