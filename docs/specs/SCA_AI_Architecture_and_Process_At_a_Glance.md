# SCA AI - Architecture and Process at a Glance

**A visual guide to the Master Product, Architecture and Implementation Plan**  
**Prepared for:** SCASYS Software Solutions LLC  
**Version:** 1.0  |  **Date:** 21 December 2026  
**Status:** Planning overview - proposed direction, not an approved final specification

---

## 1. SCA AI in one view

SCA AI is a unified enterprise AI platform. Users interact through one SCA AI web application and a central Copilot. The platform connects them to specialised business agents and approved ERP capabilities. Epicor Kinetic is the initial ERP focus; the design can support other ERPs through additional adapters.

![Overall SCA AI platform architecture](assets/01-overall-platform.png)

**The three main layers**

| Layer | Role |
|---|---|
| **SCA AI Core Platform** | User access, tenant context, Copilot, agent catalogue, workflow/task routing, AI gateway, ERP integration, audit, metering and administration. |
| **Independent business agents** | Specialised business workflows such as reconciliation, invoice processing, procurement, supply chain and manufacturing. Each agent owns its own business logic and workflow state. |
| **Connected enterprise systems** | Epicor Kinetic initially. The ERP remains the system of record for ERP transactions and business data. |

Recon and AP are examples of agents in the broader portfolio. They are not the definition or limit of SCA AI.

---

## 2. What happens when a user makes a request?

The Copilot does not immediately send every request to an AI model or ERP API. It first establishes who the user is, what the user is allowed to do, and which capability is appropriate.

![Copilot request flow](assets/02-copilot-request-flow.png)

**The important controls:**

- Access checks are performed by backend services, not decided by an AI model.
- The Copilot routes a request to an approved live ERP query or a suitable agent.
- Specialist business rules and validation remain inside the relevant agent or ERP service.
- Results include useful context such as source, company/site and data freshness.
- Task references, audit events and AI usage are recorded for continuity and accountability.

---

## 3. How specialised agents fit into the platform

Agents should be independently developed and maintained. The platform needs a consistent way to discover and invoke them, but it should not force every agent to use the same internal technology or business workflow.

![Agent lifecycle](assets/03-agent-lifecycle.png)

A new agent declares its identity, version, capabilities and access requirements. It is validated against a shared integration contract, registered in the platform, and made available to organisations that are entitled to use it. The platform routes requests; the agent owns its detailed business process and state.

---

## 4. How SCA AI becomes aware of ERP information

Epicor remains the authoritative source. SCA AI should not copy the entire ERP database. It should know which approved interfaces are available, retrieve current information when needed, and store only selected monitoring observations where a business use case requires them.

![ERP awareness architecture](assets/04-erp-awareness.png)

| Capability | Purpose |
|---|---|
| **Technical API catalogue** | Records the interfaces and methods available in a connected ERP environment. |
| **Business capability catalogue** | Records which business operations have been reviewed and approved for use. |
| **Live ERP query layer** | Retrieves current information through bounded, approved requests. |
| **Selective monitoring** | Tracks chosen exceptions or events where on-demand queries alone are insufficient. |

This staged approach avoids uncontrolled ERP calls and unnecessary data replication.

---

## 5. Development environment versus production environment

This distinction is important for the project.

**Development:** The project is expected to use the existing shared development server environment provided by SCASYS. This is for building, integrating and internally testing SCA AI.

**Production:** The production environment has not been selected. It must be planned separately and must not be assumed to use the same shared development server.

![Development and production separation](assets/05-environment-separation.png)

Potential production options include:

- SCASYS-managed cloud hosting, with Microsoft Azure, AWS, Google Cloud or another provider evaluated against requirements.
- A dedicated or isolated cloud environment.
- Customer-hosted deployment where a customer requirement justifies it.

Azure and Azure SQL are examples of technologies that may be evaluated, not selections already made. The final hosting and database decisions should consider security, data residency, availability, scalability, integration, support and cost.

Development, staging and production must use separate configuration, credentials, databases and access controls. A production deployment should be promoted through a controlled release process.

---

## 6. How delivery should progress

The project should establish the platform foundation first, prove the agent integration model, and then expand the ERP intelligence and agent portfolio based on validated requirements.

![Delivery roadmap](assets/06-roadmap.png)

| Phase | Main outcome |
|---|---|
| **0. Setup and scope** | Use the existing shared development environment, confirm the initial release scope and prepare the first test integrations. |
| **1. Platform foundation** | Identity, tenant context, Copilot, agent registry, basic workflows, AI gateway, audit and usage measurement. |
| **2. First agent pilot** | Demonstrate an end-to-end workflow through the common platform and agent contract. |
| **3. ERP intelligence** | Add approved live ERP queries and, where justified, selective monitoring. |
| **4. Production readiness** | Validate tenant isolation, security, reliability, support, backups, usage controls and commercial operation. |
| **5. Expansion** | Add more agents, ERP adapters and hosting options based on business demand. |

---

## 7. Key architecture principles

1. **One platform, many agents.** The platform provides shared services; specialised agents own their domain workflows.
2. **ERP remains the system of record.** Use approved live queries and avoid a duplicate ERP database.
3. **Security is enforced outside the model.** Tenant, user, company and site permissions are checked by backend services.
4. **Deterministic logic first.** Use AI where it adds value, not for calculations, permissions or authoritative validation.
5. **Measure AI usage.** Track model usage and cost by tenant, agent, task and purpose.
6. **Keep hosting flexible.** The shared SCASYS server is the development environment; production hosting is a separate decision.
7. **Prove before expanding.** Validate one complete platform-and-agent flow before broadening the portfolio.

---

## 8. What remains open

The following choices remain open and should be resolved as part of the project's normal planning and technical validation:

- Initial release scope and order of agent onboarding.
- Final backend, frontend and database technologies.
- Production hosting provider, region and deployment topology.
- Supported Epicor Kinetic versions and integration methods.
- Approved AI model providers and data-handling rules.
- Tenant isolation, identity and role/permission model.
- Production monitoring, backup, recovery and support arrangements.
- Subscription packaging and included AI usage allowance.

**This overview is a companion to the full revised master plan.** It is designed to explain the architecture and delivery flow at a glance; detailed specifications, trade-offs, security controls and implementation guidance remain in the full document.
