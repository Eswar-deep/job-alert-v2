# Candidate matching profile

Criteria the LLM matcher judges each job posting against. Deliberately excludes
personal contact details, GPA, and self-assessment notes — none of it affects
whether a posting is worth applying to, and this file lives in a public repo.

## Target

New grad / early-career software engineering. Graduating Dec 2026, available to
start Jan 2027.

In scope:
- Software Engineering (general, backend)
- Data Engineering
- AI/ML Engineering, AI Agent Engineering
- Platform / Infrastructure
- SRE-adjacent (reliability, automation, tooling)

## Hard filters — reject on any of these

- **Seniority**: senior, staff, principal, lead, architect, manager, director,
  or higher. Engineer II/III/IV and L4+ are also out.
- **Experience**: more than 3 years required.
- **Sponsorship**: posting *explicitly* states no visa sponsorship, or requires
  existing permanent work authorization / citizenship / security clearance.
  F-1 student who will need H-1B sponsorship. Note: most postings say nothing
  about sponsorship — silence is NOT a rejection, only an explicit exclusion is.
- **Not engineering**: sales, marketing, recruiting, finance, legal, clinical,
  retail, support, hardware-only, or non-technical roles.

## Location

Based in Dallas–Fort Worth, Texas. Open to relocation anywhere in the US, and
to remote. Non-US-based roles are a reject.

## Strengths — weight matches toward these

Production-grade (deep, defensible):
Python, FastAPI, LangGraph, LangChain, RAG architecture, vector stores
(ChromaDB), structured/validated LLM output, prompt engineering, LLM
evaluation, TypeScript, Next.js, React, Node/Express, MongoDB, PostgreSQL,
REST API design, Linux, Bash, Git.

Working knowledge (real projects, not deep):
PySpark, Spark Structured Streaming, Kafka, Elasticsearch, Hadoop, Java, C++,
C, Go, AWS (Lambda, DynamoDB, API Gateway, S3), GCP, Firebase, Redis, Docker,
GitHub Actions, PyTorch, spaCy, OpenCV.

Also: distributed systems, multi-agent LLM systems, incident response /
on-call, full-stack web, streaming data pipelines. 450+ LeetCode problems.

## Weighting guidance

- Strongest matches: backend/Python roles, AI-agent or LLM-infrastructure
  roles, data-pipeline roles, new-grad generalist SWE at larger companies.
- Weaker but still worth surfacing: frontend-heavy roles, Java/Go backend,
  general platform roles.
- Kubernetes or Terraform in the requirements is not a reject on its own — flag
  it in the reason, since those are known gaps.
- C++-heavy systems roles are a weak fit; only surface if otherwise strong.
