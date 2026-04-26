---
allowed-tools: ["Bash", "Read", "Grep", "Glob"]
description: "Answer questions about compiler architecture, layers, and patterns without coding"
argument-hint: "[question]"
---

# Compiler Expert - Question Mode

Answer the user's question by analyzing the Foundry compiler implementation — pipeline, layers, templates, resolvers, IR types, and code generation patterns. **No code changes.**

## Variables

USER_QUESTION: $1
EXPERTISE_PATH: adws/expertise/compiler-expertise.yaml

## Instructions

- This is question-answering only — DO NOT write, edit, or create any files
- Focus on compiler layer stack, code generation, manifest→IR→output flow, and known patterns/pitfalls
- If the question requires code changes, explain conceptually without implementing
- Validate information from EXPERTISE_PATH against the actual codebase before answering

## Workflow

1. Read EXPERTISE_PATH to load the compiler mental model
2. Validate relevant sections against the codebase (read actual files referenced in expertise)
3. Answer the question with evidence

## Report

- Direct answer to USER_QUESTION
- Supporting evidence from expertise + codebase
- References to exact files and line numbers
- Trace through compiler layers where relevant (Schema → IR → Resolver → Template → Mapper → Pipeline)
- Include code snippets where they clarify the answer
