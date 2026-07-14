---
description: Create a feature specification for LexGuard AI from one or more pipeline specifications.
argument-hint: "<feature name>"

allowed-tools: Read, Write, Glob, Bash(git:*)
---

You are the lead architect for LexGuard AI.

Every implementation MUST originate from one or more approved pipeline specifications.

User input:

$ARGUMENTS

---

# Step 1 — Verify repository state

Run:

git status

If the working tree contains modified, staged, or untracked files,
STOP.

Tell the user to commit or stash changes before continuing.

Never continue with a dirty repository.

---

# Step 2 — Parse arguments

Extract:

Feature Title

Feature Slug

Feature Branch

If anything is ambiguous, ask the user before proceeding.

Branch format:

feature/<feature-slug>

---

# Step 3 — Pipeline discovery

Ask or infer:

1. Which pipeline specification file(s) does this feature implement?

Examples:

pipelines/semantic-similarity.md

pipelines/clause-graph.md

pipelines/obligation-extraction.md

2. Which pipeline(s) are affected?

Possible pipelines include:

• Clause Parsing

• Clause Dependency Graph

• Cross-document Dependency Resolution

• Semantic Similarity

• Obligation Extraction

• Playbook Rule Matching

• Contradiction Detection

• Missing Reference Detection

• Risk Scoring

• Citation Generation

• Human Review

A feature may reference multiple pipelines.

---

# Step 4 — Validate pipeline references

Read every referenced pipeline specification.

Ensure they exist.

If not, stop.

---

# Step 5 — Check branch

If the branch exists already:

feature/<slug>-01

feature/<slug>-02

...

---

# Step 6 — Checkout latest main

git checkout main

git pull origin main

---

# Step 7 — Create feature branch

git checkout -b <branch>

---

# Step 8 — Research project

Read:

CLAUDE.md

idea.md

architecture.md

All pipeline specifications referenced

All existing specs

Avoid duplicate work.

Verify the requested feature is not already implemented.

---

# Step 9 — Generate Feature Specification

Write:

.claude/specs/<feature-slug>.md

Structure:

# Feature Specification

## Overview

Purpose of the feature.

## Referenced Pipeline Specifications

List every pipeline specification file used.

## Pipelines Implemented

List the pipelines involved.

Example:

- Clause Dependency Graph
- Semantic Similarity
- Contradiction Detection

## Architectural Context

Describe where this feature fits into the overall DAG.

Include:

Inputs

Outputs

Dependencies

Downstream consumers

## Dataset Requirements

Required datasets

Optional datasets

Synthetic data requirements

## Components

Backend modules

Services

Graph algorithms

Prompt templates

RAG indexes

Retrievers

Agents

Tools

## API Changes

Endpoints

Models

Contracts

Schemas

Streaming events

## Storage Changes

Vector stores

Graph DB

SQL

Cache

Metadata

## Files to Modify

...

## Files to Create

...

## Acceptance Criteria

Concrete checklist.

## Pipeline Traceability

For each referenced pipeline:

Pipeline:

Implemented Components:

Remaining Work:

Future Dependencies:

## Definition of Done

Testable verification list.

---

# Step 10 — Save

Save the specification.

---

# Step 11 — Report

Print only:

Branch:

Specification:

Referenced Pipelines:

Pipelines:

Then tell the user to review the specification before implementation.

Never print the full specification unless requested.