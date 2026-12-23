# SCA AI
## Master Product, Architecture and Implementation Plan

**Prepared for:** SCASYS Software Solutions LLC  
**Document status:** Consolidated planning draft - for management and technical review  
**Version:** 1.0  
**Date:** 21 December 2026  
**Planning horizon:** 2027, with architecture designed for later expansion  
**Classification:** Internal planning document

**Revision note:** This is a new revised edition. The earlier master plan remains unchanged. This edition clarifies the existing shared SCASYS development-server arrangement, separates it from the future production-hosting decision, and focuses the open-items section on project-level decisions and implementation readiness.


## Document purpose

This document consolidates the supplied SCA AI planning material into one coherent reference. It is intended to help management understand the product and the decisions required, while giving the technical team a common architecture and implementation direction.

It brings together the product strategy, architecture proposals, ERP-awareness design, agent integration approach, security and data principles, deployment options, AI usage strategy, commercial options, and 2027 roadmap. It is deliberately self-contained: it does not require access to a developer's local folders, private repository paths, or separate planning documents to understand the recommendations.

This is a planning document, not an approved specification or commercial agreement. Recommendations are labelled as recommendations; unresolved matters are listed as decisions to be made. Technology choices, roadmap dates, prices, service levels and customer commitments must not be treated as approved unless management has separately confirmed them.

## Contents

1. Executive summary
2. Product vision, scope and positioning
3. Business agent portfolio
4. User experience and operating model
5. Target platform architecture
6. Central Copilot and request lifecycle
7. Agent architecture and integration standards
8. ERP connectivity and ERP awareness
9. AI model gateway, token efficiency and usage control
10. Data architecture and ownership
11. Security, privacy and governance
12. Hosting and deployment models
13. Subscription, licensing and commercial options
14. Delivery roadmap and release gates
15. Risks, dependencies and success measures
16. Implementation setup and decisions
17. Project reference material considered
18. Glossary


---

# 1. Executive summary

SCA AI is intended to become a unified enterprise AI platform that helps organisations use AI across ERP-driven business operations. Epicor Kinetic is the initial ERP focus. The product should provide one consistent user experience and a governed technical foundation, while allowing specialised business agents to be developed, deployed and maintained independently.

The intended customer experience is a first-party SCA AI web application with a conversational Central Copilot and dedicated workspaces for operational tasks. Microsoft Teams is an optional secondary channel. Users should be able to ask questions, discover available capabilities, start tasks, review exceptions, provide missing information, approve permitted actions and return to a task later without losing its context.

The platform is larger than any one or two agents. Recon AI and AP/Pay AI are useful examples of finance workflows, but the longer-term portfolio can include procurement, supply chain, manufacturing, maintenance and management intelligence. The core platform must therefore be designed around reusable contracts and capabilities rather than the internal implementation of a particular agent.

The recommended architecture has three main levels:

1. **SCA AI Core Platform** - the common web experience, identity, tenant management, agent catalogue, entitlements, Copilot, task and conversation context, AI gateway, ERP integration, audit, notifications, administration and monitoring.
2. **Independent Business Agents** - specialised applications or services that own their domain workflows, validation rules, business state, documents and process-specific logic.
3. **Connected Enterprise Systems** - Epicor Kinetic initially, with the possibility of other ERP adapters in the future.

The platform should not become a collection of dozens of microservices at the beginning. A modular core with clear internal boundaries, combined with independently deployed agents and separately deployable integration components where justified, is a more practical starting point. This reduces operational complexity while preserving future separation points.

ERP awareness should be built in stages. First, maintain a technical catalogue of available ERP interfaces and a separate business catalogue of reviewed and approved capabilities. Next, answer business questions through bounded live queries against the ERP. Only selected events, exceptions and state snapshots should be stored for monitoring and historical analysis. Epicor remains the system of record; SCA AI should not become a duplicate ERP database.

AI usage must be governed from the beginning. Deterministic processing should be used wherever possible, models should be selected according to task complexity, context should be kept small, and every model call should be measured. A provider-neutral AI gateway and a central usage ledger are important both for technical control and for the future commercial model.

Two deployment models should be considered: SCASYS-managed SaaS and customer-hosted deployment. They can share the same product architecture, but differ in data control, networking, secrets, support, updates and AI-provider responsibilities. The timing and scope of customer-hosted support require a management decision.

**Development and production hosting are separate matters.** During development, the project is expected to use the existing shared development server environment provided by SCASYS. This is the development and internal-testing environment; it is not a commitment to run the production platform on the same server. Production hosting will be evaluated separately. A managed cloud environment such as Microsoft Azure, another suitable cloud provider, or a customer-hosted deployment may be considered once production requirements are clear.

The recommended delivery sequence is to establish a secure platform foundation, prove the agent contract with initial agents, introduce controlled live ERP queries, add selective monitoring, and then pass a commercial-readiness gate before expanding the portfolio or promising broad commercial availability. The 2027 roadmap's ambition to deliver 10-12 agents should be treated as a portfolio target to validate, not as a guaranteed delivery commitment before the platform and first agents have been proven.

## Key recommendations at a glance

| Area | Recommended direction | Decision status |
|---|---|---|
| Product | One enterprise AI platform with many independently maintained agents | Core product direction |
| User experience | SCA AI web application first; Teams as an optional secondary channel | Core product direction |
| Architecture | Modular platform core plus independently deployable agents | Recommended; architecture approval required |
| Initial ERP | Epicor Kinetic | Initial focus |
| Future ERP support | Adapter and canonical business-capability approach | Future direction; validate per ERP |
| ERP data | Live access and selective monitoring; no full ERP replication | Recommended |
| AI | Provider-neutral gateway, purpose-based model profiles and usage ledger | Recommended |
| Security | Tenant isolation, server-enforced permissions, least privilege and human approval for sensitive actions | Mandatory design principles |
| Hosting | Existing SCASYS shared servers for development; production hosting selected separately | Development environment identified; production target remains open |
| Commercial model | One SCA AI subscription with selected agents and an included AI allowance as the leading SaaS option to evaluate | Not approved |
| Delivery | Foundation, pilot, ERP intelligence, commercial readiness, then expansion | Recommended sequence |

---

# 2. Product vision, scope and positioning

## 2.1 Product vision

SCA AI should give ERP users a consistent way to interact with business information and workflows through natural language and purpose-built operational workspaces. It should help users understand what is happening in their business, identify exceptions, prepare work, and carry out approved actions under clear controls.

The platform is not intended to replace the ERP. The ERP remains the system of record and retains its business rules, transaction controls and final posting processes unless a future, explicitly approved scope changes that boundary.

## 2.2 Product positioning

A useful product description is:

> **SCA AI is an enterprise AI platform that connects users to specialised business agents and governed ERP capabilities through one secure, conversational workspace.**

Its value comes from combining:

- A single user entry point across business areas.
- Specialised agents that understand particular business processes.
- Live access to authorised ERP information.
- Workflows that request human input or approval when needed.
- Traceable answers that show the source and freshness of relevant ERP information.
- Central controls for security, licensing, AI usage, audit and operations.

## 2.3 Initial scope

The initial product focus is Epicor Kinetic. Early capabilities should prove the platform's ability to serve both document-oriented work and non-document ERP questions.

The first usable increments should establish:

- User authentication and tenant separation.
- Company and site context, with permissions enforced by the backend.
- A responsive SCA AI web application.
- General chat and a Central Copilot.
- An agent catalogue and basic entitlement checks.
- A standard way to register, invoke and monitor agents.
- Task references, task status and workspace navigation.
- AI model access through a controlled gateway or approved metering integration.
- Usage records and audit events.
- Secure ERP connection management and an initial controlled integration path.
- A demonstrable agent workflow and a test agent that validates the platform contract.

## 2.4 Scope to defer until justified

To keep the first release achievable, the following should not be treated as mandatory first-release work unless a confirmed customer need justifies it:

- A public third-party agent marketplace.
- Unrestricted autonomous multi-agent collaboration.
- An MCP-first architecture or exposing every ERP API as a tool.
- A full copy or warehouse of the ERP database.
- A shared vector database or enterprise-wide RAG service without a defined use case.
- Autonomous ERP posting without an explicit control and approval model.
- Support for every ERP product from the first release.
- Separate micro-frontends or a microservice for every platform capability.

## 2.5 Product boundaries

| Area | SCA AI platform responsibility | Agent / ERP responsibility |
|---|---|---|
| Identity and access | Common sign-in, tenant context, roles, permissions and enforcement | Agent validates supplied context for its own operations; ERP enforces its own access controls |
| Agent discovery | Catalogue, capability metadata, entitlement and routing | Agent describes its capabilities and supported workflows |
| Conversation | Chat experience, summaries and task references | Agent retains detailed domain task state |
| Business workflow | Routing, shared task visibility, notifications and approvals framework | Agent owns workflow rules, validation, document handling and process state |
| ERP access | Connection governance, credentials, scope, approved capabilities and audit | Agent supplies business intent and uses approved operations; ERP remains authoritative |
| AI | Provider access, policies, model routing and usage metering | Agent decides where AI adds value within platform policies and reports its usage |
| Audit | Platform-level identity, routing, access and activity audit | Agent records domain-specific validation and workflow events |

---

# 3. Business agent portfolio

SCA AI should support a growing catalogue of specialised agents. The agents below illustrate the intended scope and should be prioritised based on customer value, business demand, integration readiness and delivery capacity.

## 3.1 Illustrative portfolio

| Business area | Example agents | Example capabilities |
|---|---|---|
| Finance | Recon AI, AP/Pay AI, Collect AI, Finance Copilot | Bank reconciliation support, supplier invoice processing, receivables intelligence, financial queries and analysis |
| Procurement | Source AI, Supplier AI, PO AI | RFQ preparation, quotation analysis, supplier intelligence, purchase order monitoring and exception analysis |
| Supply Chain | Stock AI, Demand AI, Replenish AI | Inventory availability, slow-moving stock analysis, demand forecasting and replenishment recommendations |
| Manufacturing | Plan AI, Material AI, Quality AI, Maintenance AI | Production planning, material constraints, quality analysis and maintenance intelligence |
| Management | Insight AI and defined multi-agent workflows | Cross-functional reporting, exception summaries and supported root-cause analysis |

The names are working examples. In particular, the final naming convention for the accounts payable capability should be agreed before product manifests, customer-facing screens and commercial materials are published.

## 3.2 Principles for the agent ecosystem

- Agents are independently maintained business capabilities, not just prompts in the Central Copilot.
- Agents may use different internal technologies where justified, provided they meet the platform integration and security contract.
- An agent owns its business rules, validators, process-specific state, documents and domain audit.
- The platform owns common access, tenant policy, registration, routing, usage governance, notifications and cross-agent task visibility.
- Agents should be deployable and versioned independently where practical.
- The platform should not need to be rewritten when a new agent is added.
- An agent should be published only after its interfaces, permissions, error behaviour, audit and usage reporting have been tested.

## 3.3 Avoiding a platform designed around only two agents

Recon AI and AP/Pay AI are useful finance examples, but the architecture must also support query-focused, analytic, monitoring and operational agents. A procurement status assistant or inventory availability capability, for example, should fit the same platform without needing the document-upload patterns of a finance agent.

The integration contract therefore needs to support multiple capability types, including:

- **Query:** retrieve a bounded answer from approved data sources.
- **Task:** start and manage a multi-step business workflow.
- **Analysis:** analyse a defined set of business information and return evidence-backed findings.
- **Monitor:** evaluate a defined condition over time and publish signals or exceptions.

---

# 4. User experience and operating model

## 4.1 Primary interface

The primary user experience should be the SCA AI web application. It should feel like one product even when users are working with multiple agents. Microsoft Teams is an optional channel for short interactions, notifications and approvals, using the same backend services and business rules as the web application.

The web application should provide a consistent desktop-first experience for business users, with dedicated workspaces for operational tasks.

## 4.2 Recommended application areas

| Area | Purpose |
|---|---|
| Home / Chat | General conversational entry point and recent interactions |
| Agent Catalogue | Discover available agents and see whether the organisation has access |
| Workspaces | Complete structured business workflows using agent-specific interfaces |
| Tasks and Approvals | Cross-agent task status, items awaiting user input and approvals |
| Conversations | Resume previous conversations and follow links to related tasks |
| Notifications | Alerts for completion, exceptions and approval requests |
| ERP Status | View connection health and approved ERP capability status |
| Settings | Personal preferences and notification settings |
| Administration | Manage users, roles, agent access, ERP connections, usage policies and audit visibility |

The exact navigation and visual design should be validated with users. The list is a starting information architecture, not a finished UI specification.

## 4.3 Chat and workspace relationship

Chat is the general entry point, not the only place where work should happen. Simple questions can be answered in chat. Complex tasks should open the relevant agent workspace rather than forcing users to exchange large structured forms through messages.

A typical interaction is:

1. The user asks a question or requests an operation.
2. The Copilot identifies whether it is a general question, a live ERP question or a business workflow.
3. The platform checks access and determines which approved capability can handle the request.
4. The Copilot either answers directly, uses a live query, or starts an agent task.
5. The agent workspace collects structured information and manages the workflow.
6. The user sees progress and can return to the task later.
7. The Copilot presents a concise result and a link to the relevant workspace or ERP record.

## 4.4 Microsoft Teams

Teams should remain a secondary access channel. It is suitable for conversation entry, short prompts, status updates, notifications and approval interactions. Complex grids, document comparison, invoice allocation and detailed operational editing should deep-link to the web workspace.

The Teams integration should not have separate business logic or separate entitlement rules. The same central platform must validate the user, tenant, company/site scope and permissions regardless of channel.

## 4.5 User roles

The initial role model should consider:

- Business user - asks questions, starts tasks, uploads documents and resolves agent prompts.
- Approver - reviews and approves actions within assigned limits.
- Tenant administrator - manages users, roles, agent activation, ERP connections and tenant policies.
- Auditor - reads authorised audit and usage records.
- SCASYS operator - provisions and monitors tenants and services, without routine access to customer business content.
- Agent developer / publisher - registers, tests and releases agents through controlled processes.

Role names and permission granularity remain subject to a role-matrix decision. The important rule is that commercial entitlement, user access and business permission are separate checks.

---

# 5. Target platform architecture

## 5.1 Three-level architecture

![SCA AI overall platform architecture](assets/01-overall-platform.png)

*Figure 1. SCA AI platform, independent business agents and connected enterprise systems.*

### A. SCA AI Core Platform

The platform should provide the common capabilities needed by all agents:

| Platform capability | Responsibility |
|---|---|
| Web application and channel APIs | Provide the main interface and connect secondary channels |
| Identity and tenant management | Resolve the authenticated user, tenant, organisation and permitted ERP context |
| Authorisation | Enforce roles, permissions, company and site scope, and separation of duties |
| Agent registry and catalogue | Store agent metadata, versions, health, capabilities and activation status |
| Subscription and entitlement management | Determine which agents and features the tenant has licensed and activated |
| Central Copilot | Understand requests and route them to general answers, live ERP capabilities or specialist agents |
| Context and conversation management | Store conversation history, compact summaries and references to agent tasks |
| Task orchestration | Track jobs, task status, approvals and cross-agent notifications |
| AI gateway and usage metering | Manage model access and record usage, cost and policy decisions |
| ERP integration framework | Manage connections, approved capabilities, queries and controlled ERP operations |
| Audit and monitoring | Record platform activity and provide operational visibility |
| Administration | Provide tenant and SCASYS operational configuration within defined permissions |

These are logical modules, not necessarily separate deployable services.

### B. Independent business agents

Each agent provides its specialised business behaviour. It may contain its own workflow engine, database, document storage, validation logic, domain-specific AI extraction or reasoning, ERP operation sequence and workspace components. The platform should not require every agent to use the same internal framework.

### C. Connected enterprise systems

Epicor Kinetic is the first ERP. Other ERPs can be supported later through adapters and a shared business-capability vocabulary. A future adapter must account for differences in data models, permissions, APIs and business processes rather than assuming all ERP products behave identically.

## 5.2 Recommended deployment decomposition

**Recommendation:** start with a modular platform core and independently deployed business agents. Extract a platform module into a separate service only when there is a clear reason such as network placement, independent scaling, security isolation, release cadence or customer-hosted packaging.

Good candidates for separate deployment where justified include:

- AI Gateway, particularly if it is shared across tenants or also serves customer-hosted installations.
- ERP Gateway or an Edge Connector, because it may need to run close to the customer ERP network.
- Background workers for monitoring, scheduled jobs and long-running tasks.
- Independent business agents.

Avoid introducing a message broker, vector database, service mesh, micro-frontends or a separate microservice for every module before real workload requirements justify them.

## 5.3 Technology direction

The supplied product and technical materials identify several viable technology options, including React/TypeScript, Python/FastAPI, .NET, SQL Server, PostgreSQL, Microsoft Entra ID and provider-neutral AI APIs. The following is a comparison framework, not a selected technology stack:

| Area | Current candidate | Alternatives / decision still needed |
|---|---|---|
| Web frontend | React and TypeScript with one shared application shell | Next.js or Vite-based SPA; choose based on hosting, routing, authentication and workspace needs |
| Platform backend | Python with FastAPI | .NET / ASP.NET Core remains a viable alternative; compare operational fit, security, team capability and reuse |
| Platform database | SQL Server or PostgreSQL (to be evaluated) | Managed database services such as Azure SQL may be considered if the selected production host supports them; the database choice is independent of the current development server |
| Production hosting | Not selected | Evaluate Microsoft Azure, AWS, Google Cloud or another suitable managed environment, as well as customer-hosted deployment; compare security, availability, residency, cost, operations and support |
| Identity | OpenID Connect, with Microsoft Entra ID as the first candidate | Additional OIDC identity providers may be required for customer-hosted deployments |
| Agent communication | Versioned REST/JSON contract; events for status changes | Add broker infrastructure only when volume and reliability requirements justify it |
| AI providers | Provider-neutral abstraction with approved primary and fallback providers | Actual provider/model set depends on quality, contract, data terms, region, cost and customer policy |

These are not final technology approvals. The platform stack should be selected after a focused architecture decision and a small technical proof of concept. Avoid allowing one agent's existing language or framework to force every platform component into the same stack without evaluation.

---

# 6. Central Copilot and request lifecycle

## 6.1 Role of the Copilot

The Central Copilot is the user's main conversational entry point. It should understand user intent, use platform context, find the relevant authorised capability, coordinate the interaction and explain results. It should not become the owner of specialist business rules or a replacement for deterministic validation.

The Copilot should be able to:

- Answer general SCA AI and supported business questions.
- Identify a possible business task and the agent that supports it.
- Determine whether a live ERP query is appropriate.
- Check whether the tenant has access to the agent.
- Check whether the user can perform the requested operation for the selected company and site.
- Ask for missing information when it cannot be safely inferred.
- Start or resume a task using a durable task reference.
- Present concise results and deep links to workspaces.
- Explain denials, missing configuration and unavailable agents clearly.

The model must never decide whether a user is authorised, whether an agent is licensed, whether an ERP write is allowed or whether an approval has occurred. Those checks must be performed by platform and business services.

## 6.2 Request lifecycle

![Central Copilot request lifecycle](assets/02-copilot-request-flow.png)

*Figure 2. The Copilot request lifecycle, including access checks, routing and approval controls.*

The normal sequence is:

1. Authenticate the user through the selected identity provider.
2. Resolve the user's tenant, role, company and site scope from trusted server-side records.
3. Classify the request and determine the needed business capability.
4. Check subscription entitlement, agent activation, user assignment, operation permission and ERP scope.
5. Load only the minimal context and capability definitions needed for this request.
6. Answer directly, perform a bounded live ERP query or invoke the selected agent.
7. For long-running work, create a task reference and report progress through events or controlled polling.
8. For sensitive actions, show exactly what will happen and obtain an explicit human confirmation.
9. Re-check authorisation and relevant business conditions before execution.
10. Record the request, decision, action, result and AI usage with correlation identifiers.

## 6.3 Context management

Keep different kinds of context separate:

- **Platform context:** authenticated user, tenant, company/site scope, roles, entitlements and policy. Derived from trusted services for each request.
- **Conversation context:** recent messages, a compact rolling summary and conversation metadata.
- **Agent context:** specialised context owned and interpreted by the agent.
- **Task context:** durable job ID, document references, task state and progress.

A model prompt must not become the database for a business workflow. Agent-persisted task state remains authoritative. The platform should store task references and compact summaries, then retrieve the detailed state from the agent or ERP when it is needed.

## 6.4 Multi-agent orchestration

Do not begin with unrestricted agent-to-agent delegation or an autonomous swarm. Introduce multi-agent orchestration only for clearly defined business questions that require multiple domains. Each orchestration should use a bounded, reviewed plan, have explicit data permissions, preserve evidence provenance and report uncertainty.

A future example could be explaining a delayed production order using production status, material availability and purchase order information. The system should distinguish confirmed facts from possible contributors and should not assert a root cause beyond the evidence.

---

# 7. Agent architecture and integration standards

## 7.1 Independent agents with a common contract

Agents may differ internally, but the platform needs a stable integration boundary. A versioned Agent Integration Contract should allow the platform to register, authorise, invoke, monitor and present results from agents without controlling their internal workflows.

The contract should define:

- Agent identity, name, description, version and lifecycle status.
- Supported capability names and types.
- Capability input and output schemas.
- Required tenant entitlements and user permissions.
- Risk level and whether human confirmation is required.
- Supported company/site or ERP connection scopes.
- Authentication and service identity.
- Health and readiness checks.
- Task creation, status, view and permitted action operations.
- Synchronous responses and asynchronous job handling.
- Events for task creation, state changes, completion, failure and attention required.
- Workspace route or deep link.
- Structured error format and correlation identifiers.
- Idempotency and concurrency behaviour.
- Usage events for model calls made by the agent or its extractors.
- Version compatibility and deprecation rules.

The contract should be designed for query, task, analysis and monitoring capabilities, not only document-processing workflows.

## 7.2 Platform and agent ownership

| Concern | Platform | Agent |
|---|---|---|
| Authentication and tenant context | Owns and enforces | Validates signed context for its operations |
| Entitlement and user permission | Owns and enforces | Declares required entitlement and permission |
| Business workflow state | Tracks summary and task reference | Owns authoritative state |
| Domain validation | No | Yes |
| Domain document storage | No, except controlled references/metadata | Yes |
| Agent API version and health | Registers and monitors | Implements and reports |
| AI usage accounting | Central ledger and policy | Emits usage or calls the gateway |
| Platform audit | Owns | Supplies correlated domain events |
| ERP connection secrets | Central governance / vault | Does not store general ERP credentials in agent configuration |

## 7.3 Asynchronous tasks and continuity

Long-running operations should return a durable job or task identifier. The platform should maintain a task projection with its status, title, owning agent, timestamps, attention state and link to the agent workspace. The agent remains the source of truth for detailed task progress and business data.

Users must be able to resume tasks across browser sessions and supported channels. Duplicate requests, repeated button clicks and network retries must not create duplicate ERP transactions. Use idempotency keys, optimistic concurrency and explicit outcome recovery for operations that may have succeeded despite a timeout.

## 7.4 Agent onboarding and release

![Business agent onboarding lifecycle](assets/03-agent-lifecycle.png)

*Figure: A specialised agent is developed independently, validated against the common integration contract, registered and then invoked through the platform.*


A proposed onboarding process is:

1. Define the business capability, its intended users and measurable outcome.
2. Declare capability schemas, permissions, risks, ERP dependencies and workspace needs.
3. Implement the integration contract and service authentication.
4. Add audit and usage events.
5. Pass contract, permission, tenant-isolation, error-handling and idempotency tests.
6. Test against a controlled ERP environment and representative business data.
7. Complete security, operational and cost review.
8. Publish the approved agent version to the catalogue.
9. Activate it for selected tenants and monitor quality, usage and support issues.

The platform should support more than one compatible agent version during upgrades so agent releases do not always require a simultaneous core-platform release.

---

# 8. ERP connectivity and ERP awareness

## 8.1 Core principle

Epicor Kinetic remains the authoritative source of ERP business data. SCA AI should retrieve live information through approved interfaces and persist only the minimum additional state needed for task continuity, monitoring and audit. It should not attempt to maintain a full duplicate of the ERP database.

## 8.2 Three complementary components

![ERP awareness architecture](assets/04-erp-awareness.png)

*Figure 3. ERP awareness combines technical discovery, approved business capabilities, live queries and selective monitoring.*

### A. Technical API catalogue

Maintain technical knowledge of each connected ERP environment, such as:

- ERP product and version.
- Environment, tenant, company and site identifiers.
- Available REST/OData endpoints, business objects and methods.
- BAQs, parameters and response schemas.
- Functions and custom endpoints.
- Authentication method and access scopes.
- Last discovery/verification time and schema fingerprint.
- Supported API version and environment-specific limitations.

Discovery may be manual at first and progressively automated. Technical discovery must not automatically make an endpoint available to an AI model or business user.

### B. Business capability catalogue

A separate catalogue translates technical endpoints into approved business operations. A capability should define:

- Business name and purpose.
- Input parameters and output fields.
- Company/site scope.
- Required role and permission.
- Read or write classification.
- Business owner and technical owner role.
- Validation rules and expected response freshness.
- ERP version and deployment compatibility.
- Test status and approval status.

A practical lifecycle is: discovered, mapped, tested, approved, deprecated or disabled. Only approved capabilities should be callable by agents or Copilot tools.

### C. Live ERP query layer and selective monitoring

The live query layer executes approved read operations against Epicor. It should handle pagination, request limits, access scope, timeouts, freshness, provenance and performance safeguards. For cross-module questions, use predefined query plans rather than allowing a model to invent arbitrary URLs, SQL or filters.

Selective monitoring should be added only for business questions that cannot be answered appropriately through on-demand live reads. Examples include a purchase order promise-date watch, a material-shortage signal or a defined production exception. Store only the selected identifiers, relevant fields, timestamps and signal history needed for the monitoring purpose.

Event-driven mechanisms may use Epicor BPMs, Functions, scheduled polling or supported callbacks. Their availability and latency must be validated for each target Epicor version and hosting arrangement. Do not promise guaranteed real-time monitoring until the delivery mechanism is proven.

## 8.3 ERP gateway and credentials

A controlled ERP integration gateway is recommended to centralise:

- Connection selection and health checks.
- Secret retrieval from a vault or secure customer-side store.
- Company and site scope enforcement.
- Approved method and capability allowlists.
- Rate limits and concurrency controls.
- Request/response validation and normalised errors.
- Correlation and audit records.

For customer-hosted Epicor reached from a SCASYS SaaS platform, an outbound Edge Connector may be needed to establish a controlled connection without exposing the customer's ERP server to unsolicited inbound access. The connector design, relay technology and support model need validation before commitment.

## 8.4 Read and write operations

Read operations should be the first focus for platform-level ERP awareness. Write operations need stronger controls and must execute through authorised ERP business services. The agent owns the business workflow sequence; the gateway enforces the connection, access scope and technical policy.

For any operation that changes ERP state:

- Persist the user's intent and the task state before the ERP mutation.
- Validate current ERP conditions immediately before execution.
- Require explicit human approval for material or sensitive actions.
- Do not rely on model output as approval.
- Use idempotency and concurrency controls.
- Classify failures as rejected, ambiguous or configuration-related.
- Never blindly retry an ambiguous mutation after a timeout; perform a recovery lookup first.
- Provide an auditable method to resolve an unknown outcome.

For the initial product scope, the recommended business-control boundary is to prepare or stage transactions and leave final financial posting in Epicor unless management explicitly approves a later posting capability and its control framework.

## 8.5 Initial ERP proof-of-concept capabilities

The planning sources identify a practical first set of read-focused scenarios:

1. Retrieve purchase order status and relevant delivery information.
2. Retrieve part or inventory availability.
3. Retrieve a production summary or production-order status.

These capabilities demonstrate different ERP domains without building a large data platform. After the basic query flow works, a bounded query plan can combine production status and material/purchase-order dependencies for a delayed-order explanation.

## 8.6 Future ERP support

The platform should use a business-capability vocabulary that other ERP adapters can implement. However, it should not assume that Epicor, SAP, Dynamics 365, NetSuite or another ERP has identical concepts or transaction semantics. Each adapter must define the supported capability mappings, exceptions and version compatibility.

---

# 9. AI model gateway, token efficiency and usage control

## 9.1 AI gateway purpose

The AI gateway should provide one policy-controlled way to access approved model providers. It should abstract provider-specific APIs and support model selection by task purpose, cost controls, usage recording, error handling and approved fallbacks.

It should not become a generic place to put business validation. Arithmetic, ERP permission checks, financial rules, duplicate detection and transaction safety should remain deterministic wherever possible.

## 9.2 Model routing

Select models by purpose and required quality, rather than sending every task to the most capable model. A small model may handle basic intent classification or simple extraction; more capable models may be used for complex analysis where benchmarks show that the additional cost is justified.

A provider/model profile should specify:

- Approved provider and model identifier.
- Purpose and task type.
- Input/output or reasoning limits where available.
- Region and data-handling policy.
- Structured-output capability.
- Timeout and retry rules.
- Cost configuration and effective date.
- Evaluation dataset and quality result.

Fallback should be restricted to approved providers and should be used only under a defined policy, such as provider unavailability or rate limiting. Avoid dynamic switching to a provider that has not been approved for the tenant's data.

## 9.3 Token and cost optimisation

Cost efficiency must be designed into agent and platform workflows. The following practices should be standard:

1. Use deterministic parsing, lookup and validation before calling an LLM.
2. Call a model only when perception, classification, extraction or reasoning genuinely requires it.
3. Choose the least expensive model that passes the quality requirement for the task.
4. Keep conversation context short and summarised; use durable task references instead of repeating full histories.
5. Load only the tool definitions and capability metadata needed for the current request.
6. Avoid sending complete ERP records, entire API catalogues or unnecessary document pages.
7. Use structured input and constrained output schemas.
8. Keep calculations, reconciliation arithmetic and strict business rules in code.
9. Reuse validated document layouts or extraction results where safe.
10. Use targeted page re-reads and bounded chunks rather than reprocessing whole documents after a small failure.
11. Use provider prompt caching or batch processing where it is appropriate and available.
12. Bound output length, reasoning effort, retries and per-task model calls.
13. Avoid retries that can create duplicate business actions or double-bill an operation.
14. Measure quality and cost on representative business examples before changing models.

## 9.4 Usage ledger

Every model call made by the platform, an agent or an extractor should produce a standard usage record. This is essential because not all AI calls happen in the Central Copilot process.

At minimum, record:

- Tenant and organisation.
- User where relevant.
- Agent and task/job reference.
- Conversation/correlation reference where relevant.
- Provider and model.
- Purpose and calling component.
- Input, output, cached and reasoning tokens where exposed.
- Image/page or other modality usage where applicable.
- Retry count and result status.
- Provider cost or the usage required to calculate it.
- Effective price-book version.

The gateway should be the default route for model calls. Where an existing or specialised agent temporarily uses its own provider client, it must report usage through a standard interface and be subject to reconciliation. This is a transitional control, not a reason to permit unmetered usage.

## 9.5 Budget enforcement

For commercial use, implement tenant-level budgets and controlled reservation/settlement around model calls. Provide configurable alerts, usage visibility and hard caps by default. Any overage or auto top-up behaviour must be an explicit customer choice under agreed terms.

Track usage by tenant, agent, user, task, model, provider and purpose. The customer-facing dashboard should explain remaining allowance in business-friendly terms; raw provider tokens should be available in advanced usage reporting where useful, but should not be the only customer-facing measure.

## 9.6 AI data governance

Only providers, models and service tiers approved for the relevant customer data should be enabled. Review model provider terms for training use, retention, processing region, subprocessors and incident handling. Keep API keys server-side and store them in an appropriate secrets manager. Never expose provider keys to browsers, Teams clients, logs or model prompts.

The available API pricing guide is a dated research snapshot, not a permanent source of truth. Recheck official provider pricing, model names, rate limits, region availability and data terms before cost estimates or contracts are finalised.

---

# 10. Data architecture and ownership

## 10.1 Data ownership principle

Use one clear source of truth for each kind of information:

| Data | System of record / owner |
|---|---|
| ERP transactions, suppliers, parts, purchase orders and production records | Epicor Kinetic (or the connected ERP) |
| Tenant, user-role mapping, agent catalogue, entitlements and platform configuration | SCA AI Core Platform |
| Conversation messages and compact summaries | SCA AI Core Platform, subject to retention policy |
| Detailed agent task state, validation results and business documents | The owning agent |
| Platform audit and AI usage records | SCA AI Core Platform |
| Agent-specific workflow audit | The owning agent, accessible through controlled integration |
| Selective monitoring observations and signals | SCA AI monitoring capability or the owning monitor, as defined by the implementation |

## 10.2 Data the platform should store

The platform will need to persist tenant and user metadata, role assignments, agent registrations, entitlements, ERP connection metadata, conversations, summaries, task references, notifications, platform audit events, model configurations and usage records.

It may store selected monitoring observations and minimal projections required for cross-agent task views. These projections should be purpose-limited, tenant-scoped and retained only as long as needed.

## 10.3 Data the platform should not duplicate

The platform should not create a second operational copy of Epicor transactions or copy complete agent document repositories into the central platform merely to make chat work. It should use references, hashes and compact summaries. When details are required, retrieve them from the agent or ERP through a permission-checked operation.

## 10.4 Conversation and task retention

Retention periods must be defined separately for conversations, task metadata, original business documents, audit events, usage/billing records and monitoring signals. They must account for applicable legal, security, product, customer and contractual requirements. Users and administrators should have appropriate export and deletion controls, subject to legal and contractual retention requirements.

## 10.5 Database approach

A relational database is suitable for core platform records such as tenants, roles, entitlements, conversations, task references, audit metadata and usage ledgers. SQL Server and PostgreSQL are both viable candidates. Managed services such as Azure SQL may be considered if Microsoft Azure is selected for a production deployment, but neither the cloud provider nor the database engine has been selected. The final choice should consider development compatibility, production hosting options, customer-hosted packaging, licensing, backup/restore, isolation controls, operational familiarity and cost.

Agent data stores should remain under agent ownership unless there is a clear, approved reason to centralise a particular shared dataset. Avoid using one database schema as a shortcut for sharing internal agent data.

---

# 11. Security, privacy and governance

Security must be an architectural foundation. The platform will process business data and may support workflows with financial or operational impact. A login screen alone is not an adequate security model.

## 11.1 Identity and authorisation

- Use a standards-based identity flow such as OpenID Connect; Microsoft Entra ID is the initial candidate.
- Bind every request to a tenant from trusted authentication and server-side mapping, never from model output or an arbitrary client-supplied tenant identifier.
- Separate organisation entitlement, user access and operation permission.
- Enforce role and permission checks on every API and agent invocation.
- Apply company and site scope to every ERP query and business operation.
- Use least-privilege service identities and short-lived service/context tokens.
- Use separation of duties for sensitive approvals where required.

## 11.2 Tenant isolation

For SaaS, enforce tenant separation in every relevant layer:

- Platform database queries and database permissions.
- Agent data stores and document storage.
- Secret naming and vault access.
- Cache keys and background jobs.
- Search or vector indexes if introduced later.
- Audit, usage and reporting.
- AI context and provider configuration.

Automated cross-tenant tests should be a release gate, not a one-time manual check. Dedicated database or environment options can be evaluated for customers with stronger isolation requirements.

## 11.3 ERP credentials and access

ERP credentials should be stored in a vault or appropriately protected customer-hosted secret store. They must not be placed in chat, source control, plain configuration files, browser code or logs. Use dedicated integration accounts and only the required Epicor methods/access scopes. The ERP gateway should check method allowlists and company/site scope.

## 11.4 AI-specific security

Threats include prompt injection in user messages, uploaded documents or ERP free-text fields; misuse of tools; untrusted agent or model outputs; data leakage to an unapproved provider; and excessive permissions granted to an agent.

Controls should include:

- Treat documents and ERP text as untrusted data, not instructions.
- Use fixed extraction schemas and do not expose tools during document-perception calls unless specifically justified.
- Filter tools and capabilities by tenant and user permission before they are made available to a model.
- Validate model outputs against strict schemas and deterministic business rules.
- Treat agent responses as untrusted input at the platform boundary.
- Require human confirmation for sensitive or irreversible actions.
- Sanitize rendered content and avoid unsafe HTML execution.
- Apply limits to file size, file type, page count, processing time and model context.
- Use a security test corpus for prompt-injection and tool-misuse cases.

## 11.5 Human approval and audit

The model may propose an action and explain its impact. It must not approve or execute a sensitive action by itself. Approval should come from an authenticated user gesture and be tied to the exact action, task version, user, tenant and scope. The server must re-check permissions and business state immediately before execution.

Audit records should capture the identity, context, capability, decision, approval, action, ERP reference, result and correlation ID. Avoid storing full prompts, documents or ERP records in ordinary logs by default. Diagnostic capture, if ever enabled, should be tenant-approved, access-restricted, time-limited and redacted.

## 11.6 Privacy, retention and compliance

Before launch, identify the jurisdictions, contractual obligations, data categories and customer-specific residency requirements that apply. Select provider terms that address training, retention, region and subprocessors. Define incident handling, customer notification, data export, deletion and backup retention.

Security architecture supports compliance efforts; it does not automatically establish compliance with a particular regulation or certification. Any compliance claim must be supported by a separate assessment and evidence.

---

# 12. Development, production hosting and deployment models

The development environment and the eventual production environment serve different purposes and must not be treated as the same infrastructure decision. The product architecture should remain portable enough to move from the current development environment into a separately selected production environment.

## 12.1 Development environment

SCA AI development is expected to use the existing **shared development server environment provided by SCASYS**. This is the environment already available to the company for software development and internal testing. It provides a practical starting point for building and validating the SCA AI platform without making a premature production-hosting commitment.

The development environment should be used for activities such as: 

- Building and running the SCA AI web application and core platform services.
- Integrating and testing independently maintained agents.
- Connecting to designated Epicor development or test environments.
- Testing authentication, agent routing, ERP queries, AI model calls, audit and usage metering.
- Performing functional and integration testing before a release is promoted.

Development and test data, credentials, AI provider keys and ERP access must be isolated from production data and credentials. Access to the shared server should follow the company's existing development-server controls. The actual capacity, operating system, database availability, backup arrangements and deployment permissions should be confirmed as part of the project setup.

**Important:** The fact that SCA AI is developed on the existing shared SCASYS servers does not mean the production platform will run on those same servers. The shared development environment is not being designated as the production environment.

## 12.2 Production hosting options

The production hosting target has **not been selected**. It should be evaluated separately once the expected customer count, workload, data residency, availability, security, integration topology, support model and operating cost are better understood.

Potential options include:

| Option | Description | Main considerations |
|---|---|---|
| **SCASYS-managed cloud hosting** | SCASYS operates the production platform in a managed cloud environment. Microsoft Azure, AWS, Google Cloud or another suitable provider could be evaluated. | Tenant isolation, region availability, managed databases, secrets, network connectivity, monitoring, backup, scalability and operating cost. |
| **Dedicated or isolated cloud environment** | A customer or group of customers receives a separate production environment within a managed cloud provider. | Stronger isolation and configuration flexibility, balanced against additional infrastructure and operational cost. |
| **Customer-hosted deployment** | SCA AI runs within a customer's supported infrastructure or cloud account. | Customer control of infrastructure and data, with additional installation, upgrade, compatibility, monitoring and support responsibilities. |

Microsoft Azure and services such as Azure SQL are examples that may be assessed as part of the production-hosting evaluation. They are not selected technologies or approved hosting decisions. The same evaluation should consider equivalent services from other providers.

## 12.3 Customer-hosted deployment

In customer-hosted deployments, SCA AI runs inside the customer's supported environment. The customer has more direct control over infrastructure, data, network and backups, while SCASYS must provide tested installation, upgrade, licensing and support procedures.

Options to evaluate include:

- Windows Server installation package or customer-managed containers.
- Customer identity provider.
- Customer-controlled database, storage and secret management.
- Customer-owned AI provider account or cloud endpoint.
- Optional SCASYS-managed AI gateway, where data egress and contractual terms are accepted.
- Local or hybrid model inference for customers with specific residency or connectivity requirements.

Customer-hosted is not automatically simpler or cheaper. It adds packaging, version compatibility, support, environment validation and update responsibilities. A minimum host security baseline must be documented before it is offered as a supported production option.

![Development and production environment separation](assets/05-environment-separation.png)

*Figure: The existing shared SCASYS development servers are used for development and internal testing. Production is a separately selected hosting target.*

## 12.4 Environment promotion and separation

The recommended delivery path is:

1. **Development:** use the existing shared SCASYS development server environment.
2. **Validation / staging:** use a separately controlled environment, to be confirmed or provisioned, for release candidate testing and production-like configuration checks.
3. **Production:** deploy to the hosting model selected for the release or customer. Production is provisioned and secured separately from the shared development server.

Configuration, secrets, databases, ERP credentials and AI provider keys must be environment-specific. Production customer data must not be copied into development unless an approved, controlled and appropriately sanitised process exists. Releases should be promoted through a controlled deployment process rather than manually copied from the development server.

## 12.5 One product, deployment-specific configuration

The goal should be a common product architecture with deployment profiles, not unrelated product forks. Some components may be packaged differently because of network and operational boundaries, but identity, agent contracts, workflows, security requirements and business behaviour should remain consistent.

## 12.6 Production hosting decision timing

The exact production hosting provider, database service, region and deployment topology should be selected after the platform's minimum requirements and the first pilot's operational needs are clear. The project may begin development on the existing shared SCASYS servers while keeping production hosting open. If a customer-hosted deployment is required for an early customer, that requirement should be evaluated as a separate deployment profile with its own security and support criteria.

---

# 13. Subscription, licensing and commercial options

This section is an options analysis. It does not set prices, margins, legal terms or approved package contents.

## 13.1 Commercial principles

- Sell SCA AI as one coherent product rather than requiring ordinary SaaS customers to purchase a separate unrelated AI product.
- Allow organisations to activate the agents relevant to their business.
- Separate tenant entitlement from individual user assignment and business permissions.
- Meter AI cost internally, even when customer pricing is presented as an allowance or credit balance.
- Avoid unlimited AI usage without fair-use or cost controls.
- Support both SaaS and customer-hosted deployment models.
- Set allowance sizes and package prices only after pilot usage is measured.

## 13.2 Leading SaaS option to evaluate

The strongest initial option in the supplied commercial strategy is:

**One SCA AI subscription that includes the platform, selected agent modules and an agreed pooled AI allowance for the tenant.**

The customer sees one subscription relationship and a clear allowance meter. Additional consumption may be handled through administrator-approved top-ups or controlled overage with a customer-defined cap. Agent modules can be packaged individually or in bundles. The exact structure is a management decision.

## 13.3 Alternative SaaS mechanisms

| Option | Benefits | Risks / considerations |
|---|---|---|
| Included pooled AI allowance | Simple customer experience; shared across users and agents | Allowance size must be based on measured usage |
| Top-up packs | Customer control; prepaid usage | Payment and approval flow required |
| Controlled overage | Work can continue within a defined cap | Requires accurate metering and credit controls |
| Usage tiers | Familiar packaging and growth path | Tier limits must reflect actual workloads |
| Prepaid credit wallet | Clear balance and spend control | Expiry, refunds, accounting and tax treatment need review |
| Enterprise committed capacity | Forecastable for larger customers | Requires reliable usage history and contract design |
| Provider pass-through | Reduces SCASYS exposure to variable inference cost | Less predictable customer experience and more complex billing |
| Fixed-price unlimited usage | Simple to explain | Exposes SCASYS to unbounded cost and misuse; not recommended without strict fair-use controls |

## 13.4 Customer-hosted commercial options

| Option | Customer experience | Main consideration |
|---|---|---|
| Bring Your Own Key (BYOK) / customer cloud account | Customer pays its AI provider directly | Clear cost boundary, but customer manages provider agreement and key |
| SCASYS-managed gateway | One managed service relationship | Customer data is sent to SCASYS-managed provider infrastructure; terms and consent must be explicit |
| Local inference | Model runs in customer-controlled infrastructure | Hardware, operational effort and model quality become customer considerations |
| Hybrid | Local models for suitable tasks and approved cloud models for harder tasks | More flexible but requires policy, routing and monitoring |

## 13.5 Licensing dimensions

The platform should be capable of supporting:

- Platform subscription.
- Tenant/organisation entitlement.
- Agent modules and optional features.
- User assignments or seat limits if selected commercially.
- Company/site scope limits if relevant.
- Trial and evaluation access.
- AI allowance and usage budget.
- Enterprise-specific terms.

The technical model should distinguish four checks: the tenant has licensed the platform/agent; the agent is activated; the user has been assigned access; and the user has permission to perform the requested capability.

## 13.6 AI cost calculation

Internal cost should include more than a simple input-token calculation. It may include input and output tokens, reasoning tokens, cached input, images and pages, audio/video, tools, hosted processing and retries. Cost-per-task reporting should incorporate successful completion and human correction effort where possible.

The provider price book must be versioned and dated. Official model identifiers, price units, regions, billing tiers, rate limits and data terms must be checked before commercial commitments. The supplied API guide is useful research but is not a current contractual quote.

## 13.7 Commercial decisions still open

Management and Finance must decide the SaaS packaging, allowance unit, included usage level, top-up and overage policy, treatment of unused allowance, currency and tax handling, customer-hosted licence model, BYOK/managed gateway defaults and billing-system integration. No fixed customer price should be published until these are supported by usage data and approved commercial terms.

---

# 14. Delivery roadmap and release gates

## 14.1 Recommended dependency-based sequence

The technical planning material refines the quarterly strategy into a sequence that puts security, agent contracts and usage visibility before general commercial release.

![Recommended SCA AI delivery sequence](assets/06-roadmap.png)

*Figure 5. Dependency-based implementation sequence. The customer-hosted track may move earlier if confirmed customer needs require it.*

### Phase 0 - Mobilisation and decisions

**Objective:** remove foundational uncertainty before implementation begins.

Activities:
- Confirm initial customer problem, product scope and first agent priorities.
- Decide the first customer and ERP environment assumptions.
- Confirm whether the first 2027 deployment is a pilot or general availability.
- Choose a preferred technology baseline or approve a short proof of concept.
- Confirm initial identity, hosting, database and AI-provider assumptions.
- Draft and review the agent integration contract.
- Define the first security and data-handling baseline.
- Establish development, test and integration environments.

**Exit conditions:** blocking decisions are recorded; access to a reference Epicor environment is available; the initial architecture and agent contract are reviewed; the security and test approach is agreed.

### Phase 1 - Platform foundation

**Objective:** demonstrate a secure core platform with a web application, identity, tenant context, Copilot, agent catalogue, a test agent, basic entitlements, audit and AI usage tracking.

Indicative capabilities:
- Sign-in and tenant resolution.
- Role and company/site context.
- Web shell with conversational interface.
- Agent registry and capability metadata.
- Basic tenant entitlement and permission enforcement.
- Conversation summaries and task references.
- AI gateway/provider abstraction and usage ledger.
- Audit events and basic administration.
- ERP connection registration and secure secret storage.
- Test agent implementing the integration contract.

**Exit conditions:** cross-tenant isolation tests pass; non-entitled capabilities cannot be invoked; model calls produce usage records; sensitive test actions require human confirmation; audit records can be verified; ERP credentials cannot be retrieved through user-facing APIs.

### Phase 2 - First agent pilot

**Objective:** connect the first specialist agents and deliver a usable end-to-end workflow through SCA AI.

Indicative capabilities:
- Agent workspace navigation and structured views.
- Cross-agent task list and approval inbox.
- Notifications and task status updates.
- Controlled ERP integration path.
- Agent contract conformance tests.
- Teams as an optional channel for selected interactions.
- Operational monitoring, recovery processes and support runbooks.

A production pilot may be appropriate at this stage, but it must be explicitly limited by pilot terms, customer scope, supported workflows and operating controls. It should not be described as general availability before the commercial-readiness gate.

**Exit conditions:** the selected workflows complete against a reference Epicor environment; security and permission checks work; uncertain ERP outcomes can be handled safely; usage is attributed to tenant, agent and task; pilot support and recovery arrangements are established.

### Phase 3a - Live ERP intelligence

**Objective:** enable bounded live ERP questions through approved business capabilities.

Initial proof-of-concept examples:
- Purchase order status.
- Part/inventory availability.
- Production status or summary.

**Exit conditions:** capabilities are tested and approved for the reference ERP version; results include source and freshness information; company/site scope is enforced; query limits and failure states are tested.

### Phase 3b - Query plans and selective monitoring

**Objective:** answer bounded cross-module questions and prove the monitoring model.

Potential work:
- A reviewed query plan for a production delay/material dependency question.
- One business monitor, such as a purchase order promise-date watch or shortage alert.
- A read-only agent that uses live ERP capabilities and demonstrates that the platform is not designed only for finance document workflows.

**Exit conditions:** query plans have bounded steps and evidence; monitors store only approved observations; duplicate signals are controlled; the read-only agent passes the same integration contract.

### Phase 4 - Commercial and enterprise readiness

**Objective:** make the SaaS product ready for wider paid multi-tenant use.

Indicative capabilities:
- Subscription lifecycle and entitlement administration.
- Usage budgets, reservations, thresholds, top-ups/overage controls where selected.
- Reconciliation of internal usage ledger with provider usage data.
- Customer usage dashboards and export.
- Data export and deletion procedures.
- Security testing and external penetration test.
- Isolation test suite as a release gate.
- Backup, recovery, operations, support and incident runbooks.
- Service-level objectives and customer communications.
- Commercial terms and billing integration.

**Commercial release gate:** security findings of critical severity are resolved; tenant-isolation tests pass; usage metering is reconciled; configured spending controls work; retention/deletion is verified; support ownership and service levels are defined; the initial agent workflows have acceptable quality and operational stability.

### Phase 5A - Portfolio expansion

Add agents in prioritised waves based on customer value and platform readiness. Introduce defined multi-agent workflows, additional ERP capability packs and more monitors. Consider an external developer programme or MCP interface only after internal contracts, permissions, approval and audit controls are mature.

### Phase 5B - Customer-hosted scale

Build repeatable installers or container deployment profiles, configuration and licensing tools, secure secret management, offline or customer-controlled update options, support procedures and an agreed host baseline. This work may be pulled forward if first customers require customer-hosted deployment.

## 14.2 Alignment with the 2027 roadmap

The roadmap presentations propose:

| Period | Strategic emphasis in the supplied roadmap |
|---|---|
| Q1 2027 | Product foundation, security, Epicor connector, Central Copilot, identity and audit; initial finance agent productisation and pilot |
| Q2 2027 | Procurement and supply chain capabilities, Procqur/Kinetic P2P integration, purchase order monitoring and inventory use cases |
| Q3 2027 | Manufacturing intelligence including material, planning, quality and demand use cases |
| Q4 2027 | Executive insight, multi-agent orchestration, SaaS scale, customer-hosted work and security/performance release activities |

This is an aspirational planning sequence. The more detailed technical plan introduces explicit dependencies and release gates. In particular, a Q1 deployment should be treated as a controlled pilot unless all commercial, security and operational requirements for general availability are met. The target of 10-12 agents by December 2027 should be treated as a planning ambition to prioritise, not a guarantee that every agent will be production-ready by that date.

## 14.3 Release gates that apply throughout

- **Agent publication:** integration contract, permission checks, usage events, audit, security and operational tests pass.
- **Pilot entry:** customer scope, ERP environment, support process and pilot terms are agreed.
- **Commercial release:** isolation, security, cost controls, provider reconciliation, retention, support and service levels are verified.
- **New model release:** representative quality and cost tests pass before rollout.
- **New ERP capability:** technical mapping, permissions, version compatibility and business owner approval are complete.
- **Customer-hosted availability:** installer, host baseline, upgrades, secrets, backups and support model are tested.

---

# 15. Risks, dependencies and success measures

## 15.1 Principal risks

| Risk | Why it matters | Recommended response |
|---|---|---|
| Product scope becomes too broad | A large agent portfolio can delay the shared platform and reduce quality | Prove the platform with a small set of diverse use cases before expanding |
| Roadmap over-commitment | 10-12 agents and a commercial release may exceed available time and validated integration capacity | Use measurable stage gates and prioritise based on customer evidence |
| Unclear tenant model | Weak tenant isolation creates material business and security risk | Design and test tenant isolation before shared SaaS pilots |
| Inconsistent agent integration | Every new agent could require custom platform logic | Establish and test one versioned integration contract |
| ERP version and environment differences | APIs, access scopes, deployment options and performance differ across customers | Maintain supported-version policy and capability tests per environment |
| Uncontrolled ERP queries | Excessive calls can affect customer operations and create poor responses | Use approved capabilities, query limits, pagination and monitoring |
| Unsafe ERP writes | Duplicate or uncertain transactions can have financial or operational impact | Use human approval, idempotency, live revalidation and recovery lookups |
| Unbounded AI cost | High-volume documents or expensive model use can erode margins | Meter all calls, route by purpose, control retries and apply budgets |
| Provider changes or outage | Model performance, prices and availability can change | Use a provider abstraction, versioned price book and tested fallback profiles |
| Customer-hosted complexity | Customer environments vary and increase support effort | Define a supported baseline and automate installation and updates |
| Unclear commercial terms | Allowances, overage, licensing and customer-hosted billing need finance/legal input | Keep commercial options open until usage data and approvals exist |
| Unverified data/compliance requirements | Customer contracts and jurisdictions may impose additional controls | Complete data mapping, privacy review and provider due diligence before launch |

## 15.2 Dependencies

The main dependencies include:

- A selected pilot customer and agreement on pilot terms.
- Access to one or more reference Epicor Kinetic environments.
- Confirmation of Epicor versions, cloud/on-premises topology, company/site structure and supported authentication methods.
- Customer or SCASYS approval to deploy required BAQs, Functions, BPMs or other integration artefacts.
- An approved identity provider and tenant onboarding process.
- AI provider contracts and data-handling approval.
- Security and privacy review.
- Customer IT network and Teams consent where applicable.
- Finance/legal decisions on subscriptions, AI usage and billing.
- Operational ownership for hosting, incidents, backup and support.

## 15.3 Success measures

The programme should measure product value and platform quality, not only the number of agents delivered.

| Area | Example measure |
|---|---|
| User value | Time saved per supported task; task completion rate; user adoption and satisfaction |
| Agent quality | Extraction/analysis accuracy; validation error rate; human correction rate; exception recovery success |
| ERP safety | Duplicate/ambiguous transaction rate; permission-denial correctness; audit completeness |
| Platform quality | Availability, latency, error rate, job recovery and cross-tenant isolation test results |
| AI economics | Cost per successful task; AI-free completion rate; model calls per task; retry and failure cost |
| Agent ecosystem | Time to onboard a new agent; conformance pass rate; platform code changes required per new agent |
| ERP intelligence | Query freshness, source provenance, ERP response time and successful capability coverage |
| Commercial readiness | Usage-to-provider cost reconciliation; budget enforcement; support workload; customer retention and expansion |

Any numeric service-level or performance target must be agreed, tested and recorded before being promised to customers. The technical requirements document includes preliminary targets such as chat response, live-query latency, availability and recovery objectives; these should be treated as validation candidates rather than contractual commitments at this stage.

---

# 16. Implementation setup and decisions

This section records the practical setup assumptions and the decisions that remain open for the project.

## 16.1 Confirmed development arrangement

The project is expected to use SCASYS's existing shared development server environment for development and internal testing. This is the starting environment for engineering work. It must remain separate from any future production environment, and it does not determine which hosting provider or database service will be used in production.

## 16.2 Decisions to settle during implementation planning

| Topic | What remains to be decided | Why it matters |
|---|---|---|
| Initial release scope | Which core platform capabilities and agents are included in the first release | Controls the delivery scope and acceptance criteria |
| Application technology | Final backend, frontend and application framework choices | Affects maintainability, integration and deployment |
| Platform database | SQL Server, PostgreSQL or an appropriate managed database service | Affects data design, isolation, backup and hosting |
| Production hosting | Managed cloud, dedicated cloud environment or customer-hosted deployment | Determines infrastructure, operating model, security and cost |
| Cloud provider and region | Whether Microsoft Azure, AWS, Google Cloud or another provider is suitable, and which region is appropriate | Affects data residency, network design, service availability and price |
| Identity and access | Identity provider, role model, company/site scope and separation of duties | Required for secure user and ERP access |
| Epicor compatibility | Supported Kinetic versions, hosting types, authentication methods and available service surfaces | Determines the ERP integration and testing approach |
| ERP operations | Which approved read and write capabilities are exposed initially | Controls business risk and ERP load |
| AI providers and models | Approved providers, models, regions and data-handling terms | Required before customer or business data is sent for AI processing |
| Data governance | Retention, deletion, audit, export and diagnostic policies | Required for privacy, support and operational governance |
| Customer-hosted support | Whether and when customer-hosted deployment is required | Changes packaging, upgrades and support responsibilities |
| Commercial model | Platform subscription, agent packaging, AI allowance, top-up and overage policy | Needed before general commercial release |
| Operations | Monitoring, backups, recovery, incident handling and service levels | Required for production readiness |

## 16.3 Implementation readiness checklist

Before the first controlled pilot, the project should complete the following work:

- Confirm the initial use cases, target users and first-release scope.
- Confirm access, capacity and deployment permissions for the existing shared SCASYS development servers.
- Separate development configuration, databases, secrets and test credentials from production.
- Establish a controlled build, test and release process.
- Confirm the Epicor Kinetic version and access available in the selected development or pilot environment.
- Implement and test identity, tenant context and backend permission enforcement.
- Validate the agent integration contract with at least one agent workflow.
- Validate ERP reads and any required writes through approved business services.
- Test human approval, audit, task recovery and idempotency for sensitive operations.
- Measure AI usage and cost during representative tasks before defining customer allowances.
- Define the production hosting requirements and compare possible hosting options before selecting the target environment.
- Confirm monitoring, backup, recovery, support and incident procedures before wider production use.

## 16.4 Release principle

A controlled pilot should prove the complete path across identity, permissions, Copilot routing, agent execution, ERP access, human approval where required, audit and AI usage measurement. General commercial availability should follow only after the required security, operational, reliability and commercial controls have been tested.

---

# 17. Project reference material considered

This plan consolidates the original SCA AI product and technical reference materials supplied for the project, including:

- **SCA AI Detailed Reference** - product vision, user experience, agent ecosystem, platform concepts and technical direction.
- **SCA AI Product Strategy and 2027 Roadmap - Development Review** - product objectives and proposed delivery direction.
- **SCA AI Product Strategy and 2027 Roadmap - Team Review** - roadmap context and product capability areas.
- **SCA AI ERP State Awareness Architecture Addendum** - ERP capability catalogue, live query and selective monitoring approach.
- **SCA AI Subscription, Commercial and AI Usage Strategy** - subscription options, AI allowance concepts and usage governance.
- **AI API Keys Guide** - token concepts, provider pricing research, API key security and usage controls.
- **Recon and AP Assistant technical context** - examples of specialist agent workflows, validation, extraction, ERP integration and token-efficiency patterns.

Provider prices and model availability in the AI API guide are dated research. They must be rechecked against official provider information before being used in customer pricing, contracts or financial forecasts.

The material above informs the proposed architecture, but it does not mean every technology option, roadmap target or commercial model has been approved. The project must validate assumptions through implementation and controlled testing.

---

# 18. Glossary

| Term | Meaning |
|---|---|
| Agent | An independently maintained business application or service that provides a specialised capability |
| Agent catalogue | The list of agents available to a tenant, including description, version, capabilities and access status |
| Agent Integration Contract | The standard interface through which the platform registers, authorises, invokes and monitors agents |
| AI Gateway | The common service that applies policy to model-provider access and records AI usage |
| AI allowance | The agreed quantity or value of AI usage included in a customer subscription or credit balance |
| BAQ | Business Activity Query in Epicor Kinetic |
| Business capability | A reviewed and approved ERP operation expressed in business terms, with defined inputs, outputs and permissions |
| Central Copilot | The conversational entry point that understands user intent and routes to approved capabilities |
| Context | The trusted user, tenant, conversation, agent and task information needed for a request |
| Edge Connector | A controlled customer-side component that can connect a customer-hosted ERP to the SCASYS SaaS platform |
| Entitlement | The organisation's licensed right to use a platform feature or agent |
| ERP Gateway | The controlled integration path that applies credential, permission, scope, allowlist, rate and audit rules to ERP access |
| ERP awareness | The ability to discover approved ERP capabilities, retrieve live information and monitor selected operational signals |
| MCP | Model Context Protocol, an optional interoperability interface for exposing approved capabilities to compatible AI clients |
| Multi-tenancy | Serving multiple customer organisations from a shared platform while enforcing strict isolation between them |
| OIDC | OpenID Connect, an authentication layer commonly used with OAuth 2.0 |
| RAG | Retrieval-Augmented Generation, a pattern for providing relevant external information to a model at request time |
| Tenant | A customer organisation and its isolated SCA AI configuration and data boundary |
| Usage ledger | The append-only record of AI consumption and related cost attribution |

