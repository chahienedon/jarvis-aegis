# Claude for Work — Comprehensive Research (July 2026)

## Table of Contents
1. [Claude Cowork — The Agentic Knowledge Work Agent](#1-claude-cowork)
2. [Team Collaboration Features](#2-team-collaboration)
3. [Shared Workspaces & Projects](#3-shared-workspaces--projects)
4. [Knowledge Base / Document Upload](#4-knowledge-base--document-upload)
5. [Integration Capabilities](#5-integration-capabilities)
6. [Agent Features](#6-agent-features)
7. [Custom Instructions / System Prompts](#7-custom-instructions--system-prompts)
8. [Usage Analytics & Admin Controls](#8-usage-analytics--admin-controls)
9. [Security & Compliance](#9-security--compliance)
10. [Claude Code Team Features](#10-claude-code-team-features)
11. [Claude Tag — AI Teammate in Slack](#11-claude-tag)
12. [Pricing Tiers](#12-pricing-tiers)
13. [Unique Differentiating Features](#13-unique-differentiating-features)

---

## 1. Claude Cowork — The Agentic Knowledge Work Agent

**What it is:** Claude Cowork is Anthropic's agentic knowledge-work mode — a third tab alongside Chat and Code (Chat · Code · Cowork). It lets you delegate real work to Claude, which plans, executes multi-step tasks, and delivers finished deliverables (Excel spreadsheets, PowerPoint decks, formatted documents) rather than just conversational answers.

**Launched:** January 12, 2026 as research preview for Max subscribers on macOS. Generally available April 9, 2026.

**How it works:**
- You describe a **goal**, not how to achieve it
- Claude proposes a **plan**, you approve it
- Claude executes step-by-step, opening files, running tools, making decisions
- Shows its work in real-time: files opened, tools used, choices made
- Returns **finished deliverables** — not chat text you copy-paste

**Key differences from Chat:**
| Feature | Chat | Cowork |
|---|---|---|
| File access | Cannot access files directly | Reads, edits, creates files in folders you specify |
| Execution | Responds to messages | Plans + executes end-to-end |
| Output | Conversational text | Finished documents, spreadsheets, decks |
| Parallelism | Sequential | Splits big projects into chunks via subagents |
| Background | N/A | Runs unattended, continues when laptop closes |

**Platforms:**
- **Desktop** (full experience): Local files, browser control, MCP plugins
- **Web** (beta, rolling out): Runs on Anthropic's servers
- **Mobile** (beta): Monitor, steer, approve from phone; Claude runs in cloud

**Permission modes (3 levels):**
| Mode | Behavior | Best for |
|---|---|---|
| **Manual** | Asks before every action/write/delete | Sensitive folders, first sessions |
| **Auto** | Auto-approves reads, safety-reviews writes | Default for most tasks |
| **Skip** | Auto-approves everything, stops only for deletion | Validated, repetitive work |

**Scheduled tasks:**
- Type `/schedule` to set recurring tasks (e.g., "every Monday at 8am")
- Runs remotely with no device needed
- Examples: Monday client prep, weekly numbers pull, daily inbox triage

**Models available in Cowork:**
- **Claude Sonnet 5** (default): Everyday tasks, quick passes
- **Claude Opus**: Deep work with clear shape
- **Claude Fable 5**: Most complex/ambiguous projects; longer-running, multi-step, judgment-heavy work

---

## 2. Team Collaboration Features

### Claude Tag (@Claude in Slack)
**Launched:** June 23, 2026 (beta for Team and Enterprise)

Claude Tag makes Claude a persistent AI teammate in Slack:
- **Multiplayer**: One Claude per channel interacts with everyone; anyone can pick up where another left off
- **Persistent memory**: Builds context about the channel's work over time; no re-briefing needed
- **Ambient mode**: Proactively surfaces relevant info, follows up on stalled threads (opt-in)
- **Async execution**: Set a task, Claude works autonomously over hours/days
- **Organizational identity**: Works under admin-configured credentials, not individual permissions
- **Replaces** the old Claude in Slack app (retires August 3, 2026)

**Admin setup:**
1. Pair with Slack workspace
2. Connect tools (Jira, GitHub, databases via service accounts)
3. Set org-level and channel-level spend limits
4. Test in private channel

**Memory scoping:** Separate Claude identities per channel — sales channel can't access engineering data. Admins can view/edit/delete what Claude remembers.

**Audit trail:** Every action logged, attributed to who requested it. Commits/PRs show Claude as author with link back to Slack thread.

**Launch credits:** $25,000 for Enterprise, $2,500 for Team organizations.

### Claude Code Agent Teams
**Status:** Experimental (enabled via `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1`)

Multi-agent collaboration within Claude Code:
- **Team lead**: Main session coordinates work, assigns tasks
- **Teammates**: Separate Claude Code instances, each with own context window
- **Shared task list**: Work queue with states (pending/in-progress/completed) and dependencies
- **Mailbox**: Direct messaging between agents
- **Display modes**: Split panes (tmux/iTerm2) or in-process

Best for: Research & review, new modules, debugging with competing hypotheses, cross-layer coordination. 3-5 teammates recommended.

---

## 3. Shared Workspaces & Projects

### Claude Projects (Chat-based)
**Persistent workspaces** with their own knowledge bases and instruction sets:

**Core components:**
1. **Project Instructions**: System-level prompts shaping Claude's behavior across all conversations
2. **Project Knowledge**: Uploaded documents/files permanently available in every conversation
3. **Conversation history**: Grouped by project, searchable

**Collaboration features (Team/Enterprise):**
- **Permission levels**: Can view (read-only + chat) vs Can edit (modify instructions/knowledge)
- **Sharing options**: Individual, bulk (email lists), org-wide
- **Shared with me tab**: Dedicated section for projects shared by others
- **Email notifications**: Alert when someone shares a project
- **Group sharing** (Enterprise beta): Share with a group; access follows group membership
- Individual chats remain **private by default** even within shared projects

**RAG (Retrieval Augmented Generation):**
- Automatically activates when project knowledge approaches context limits
- Expands capacity by **10x** while maintaining quality
- Claude searches and retrieves only relevant information

**Supported files:** PDF, DOCX, CSV, TXT, HTML, ODT, RTF, EPUB, JSON, XLSX (30MB per file)

### Claude Projects (Cowork-based)
Separate from chat-based Projects:
- Hold local folders, instructions, scheduled tasks
- Stored separately with different capabilities
- Desktop-only for local folder-linked projects

---

## 4. Knowledge Base / Document Upload

### Project Knowledge Base
- Upload documents, text files, code snippets to a project
- Claude references them automatically in every conversation
- **RAG mode**: Up to 10x context expansion
- Supports multimodal PDFs (text + visual elements, <100 pages)

### Enterprise Search
- Dedicated search project for unified knowledge access
- Automatic provisioning for all org members
- Searches across **Slack, Microsoft 365, and custom connectors**
- Pre-configured with optimized search instructions

### Memory System
- Claude has built-in memory (~30 short notes cap)
- **Project-scoped memory**: Separate memory summary per project
- **Chat history memory**: Paid plans carry context between project chats
- **Cowork memory**: Project-specific context for task execution

---

## 5. Integration Capabilities

### Native Connectors (8 first-party)

| Connector | Capabilities |
|---|---|
| **Google Workspace** | Gmail, Calendar, Drive, Sheets — draft replies, summarize threads, generate reports |
| **Microsoft 365** | Same as Google on Microsoft stack |
| **Slack** | Read channels, post messages, internal notifications |
| **HubSpot** | Read contacts, deals, activity — lead triage, pipeline health |
| **QuickBooks** | Read transactions, invoices, P&L — cash-flow snapshots |
| **PayPal** | Read payments, payouts — reconciliation |
| **Canva** | Read brand kit, generate designs |
| **DocuSign** | Read envelopes, send for signature |

### Additional Connectors (announced Feb 2026)
Apollo, Clay, Outreach, Similarweb, MSCI, LegalZoom, FactSet, WordPress, Harvey

### MCP (Model Context Protocol) Servers
- Any tool with an API can be connected via MCP
- Admins create private plugin marketplaces
- Plugins bundle skills + connectors + sub-agents
- Can use Chrome for browser automation (clicking, typing, navigating, forms)
- Plugins are portable file systems owned by the org — work across Cowork and Claude Agent SDK

### Office Integrations
- **Claude in Excel**: Add-in for spreadsheet tasks
- **Claude in PowerPoint**: Add-in for presentations
- **Cross-app orchestration**: Claude passes context between Excel and PowerPoint end-to-end

### Platform Availability
- Claude available through **AWS Marketplace, Google Cloud Vertex AI, Microsoft Azure Foundry**
- Claude for **Microsoft 365** integration available on paid plans

---

## 6. Agent Features

### Computer Use
- Browser automation: clicking, typing, navigating, form filling
- In **research preview** (desktop only)
- Claude prefers connectors first, falls back to browser when no direct integration
- Takes over screen only when necessary

### Tool Use (MCP)
- Full MCP support across all surfaces
- Local plugin MCP servers (desktop)
- Remote MCP servers (cloud sessions)
- Agent Identity: Claude acts under its own credentials in your systems
- Admins configure access once; team members just type @Claude

### Claude Code
- Terminal-based coding agent for developers
- Web, desktop, and terminal access
- **Subagents**: Spawn helper agents for research/verification
- **Agent Teams**: Multi-agent collaboration (experimental)
- **Artifacts**: Live, interactive HTML pages (dashboards, apps) shareable with team

### Claude Managed Agents
- Composable APIs for building/deploying cloud-hosted AI agents at scale
- Early adopters: Notion, Rakuten, Asana, Sentry
- Launched April 2026

### Cowork Subagents
- Big projects split into parallel chunks
- Each chunk gets its own subagent (separate Claude instance)
- Runs simultaneously, reports back to main agent

---

## 7. Custom Instructions / System Prompts

### Project Instructions
- Persistent instructions applied to every conversation in a Project
- Define Claude's role, tone, format, rules
- Team members don't need to re-explain context
- Admins can set organization-wide instructions (Enterprise)

### Organization Instructions (Enterprise)
- Set org-wide instructions in Organization settings
- Apply to all members across all contexts

### Cowork Skills
- Reusable, structured prompts treated as callable commands
- Ship pre-built: `/business-pulse`, `/cs-draft`, `/lead-triage`
- Custom skills can be authored
- Skills teach Claude repeatable procedures (how to build reports, format decks, run analyses)

### Profile Settings
- Global preferences: tone, format (applied across all chats)
- Project instructions layer on top of profile settings

---

## 8. Usage Analytics & Admin Controls

### Team Plan
- Central billing and administration
- Self-serve seat management
- Spend controls at org and individual user levels
- Usage analytics dashboard
- Standard and Premium seat types (mix and match)

### Enterprise Plan
- **Usage Analytics**: Track team activity, feature adoption, spend
- **Analytics API**: Programmatic access to aggregated engagement/adoption metrics
- **Compliance API**: Export usage data, chat histories, file content with filtering
- **OpenTelemetry (OTEL)**: Stream Cowork activity to your SIEM
- **Audit logs**: Who used Claude, when, from where
- **Spend limits**: Org-level and per-user caps

### Admin Controls
- Toggle Cowork on/off org-wide
- Control remote vs local sessions
- Set network-access policy for remote sessions
- Require fresh approval for permission-gated tool calls
- Require trusted-device enrollment
- Manage feature access by team/department
- Tool permissions by department
- Plugin marketplace administration
- Per-user provisioning and auto-install
- Organization branding/customization

### MDM Keys (Managed Devices)
- `isLocalDevMcpEnabled`: Disable local MCP servers
- `isDesktopExtensionEnabled`: Block desktop extension servers

---

## 9. Security & Compliance

### Data Protection
- **No training on your content by default** (all paid plans)
- **SOC 2, ISO 27001, GDPR, CCPA** compliant
- All data encrypted in transit and at rest
- Custom data retention controls (Enterprise)

### Cowork Security Architecture

**Remote sessions:**
- Agent loop + code execution run in isolated, temporary sandbox on Anthropic's infrastructure
- Each session gets its own sandbox (created/destroyed per session)
- Sandboxes don't share state across organizations
- Separate from Anthropic's corporate, research, and training environments
- Network access follows existing egress policy (no network = default for Enterprise)

**Local sessions:**
- Agent loop runs natively on device
- Code execution in isolated **Linux VM** (Apple Virtualization.framework on macOS, Hyper-V on Windows)
- VM enforces network egress filtering, syscall restrictions, per-session isolation
- Application-layer permission system for connected-folder rules

**File access:**
- Claude can ONLY access folders you explicitly connect
- Scoped, opt-in permissions
- Local file access through Desktop app over Anthropic-brokered connection
- Each tool call checked against member's permissions

**Deletion protection:** Permanent deletes always require explicit approval

### Enterprise Security Features
- **SSO/SAML**: Single sign-on with domain capture
- **SCIM**: Automated provisioning/deprovisioning
- **RBAC**: Role-based access control
- **HIPAA-ready**: BAA available for healthcare workloads
- **Customer-managed encryption keys**: Your key, your control
- **US-only inference**: Keep inference within the United States
- **IP allowlisting**
- **Network-level access control**
- **Trusted device enrollment** for remote sessions

### Claude Tag Security
- Separate Claude identities per channel (sales ≠ engineering)
- Credentials per channel, not per user
- Admin-configured tool access
- Token spend limits (org + channel level)
- Full audit trail of all actions
- Memory scoped to channels; admins can review/delete

### Compliance Note
- Cowork activity **NOT yet** captured in audit logs or Compliance API (Enterprise)
- EDR tools cannot observe Cowork VM sessions (by design)
- Web/mobile sessions run entirely on Anthropic's servers (outside your endpoints)

---

## 10. Claude Code Team Features

### Agent Teams (Experimental)
- Lead + teammates architecture
- Shared task list with dependencies
- Inter-agent messaging
- Split-pane display (tmux/iTerm2)
- Each teammate = full independent Claude Code session
- No nested teams; no cross-session teams

### Claude Code Artifacts (Team/Enterprise)
- Live, interactive HTML pages from Claude Code sessions
- Real-time updates as code changes
- Version history with rollback
- **Private by default** — only org members can view shared links
- Collaborative editing support
- Org admin controls over sharing

### Subagents
- Lightweight parallel workers within a single session
- Report results back to main agent
- Lower token cost than agent teams
- Best for focused tasks where only the result matters

---

## 11. Claude Tag — AI Teammate in Slack

**Released:** June 23, 2026 (beta)
**Replaces:** Claude in Slack (retires August 3, 2026)

### Core Properties
1. **Multiplayer**: One Claude per channel, visible to everyone
2. **Persistent memory**: Learns channel context over time
3. **Initiative**: Ambient mode proactively surfaces info
4. **Async execution**: Works autonomously over hours/days
5. **Organizational identity**: Own credentials, admin-scoped

### Three Interaction Surfaces
1. **Channel tagging**: @Claude in any channel
2. **Direct messages**: Private conversation with @Claude
3. **AI assistant panel**: Click Claude icon in Slack header

### Setup (Admin only — Primary Owner or Owner)
1. Pair with Slack workspace
2. Connect tools (Jira, GitHub, etc.)
3. Set spend limits (org + channel)
4. Test in private channel

### Permissions Model
- **Organization-wide**: Credentials/repos everywhere
- **Workspace-wide**: Inherited from org
- **Channel-level**: Extra credentials on top of workspace
- Separate identities: Sales Claude ≠ Engineering Claude

### Billing
- Channel work: Billed to organization
- Direct messages: Billed to individual's Claude account
- Consumption-based (usage, not headcount)

### Migration
- 30-day opt-in window
- Introductory launch credits provided
- Auto-migration after deadline (without custom config)

### Roadmap
- Expanding to **Microsoft Teams**
- Expanding to email and other platforms

---

## 12. Pricing Tiers

### Individual Plans
| Plan | Price | Cowork | Claude Code |
|---|---|---|---|
| Free | $0 | ❌ | ❌ |
| Pro | $20/mo ($200/yr) | ✅ | ✅ |
| Max 5x | $100/mo | ✅ (5x usage) | ✅ |
| Max 20x | $200/mo | ✅ (20x usage) | ✅ |

### Team Plan
| Seat Type | Monthly | Annual |
|---|---|---|
| Standard | $25/seat/mo | $20/seat/mo |
| Premium | $125/seat/mo | $100/seat/mo |

- Minimum 5 seats, max 150 seats
- Standard: 1.25x Pro usage
- Premium: 6.25x Pro usage (5x Standard)
- Includes: Cowork, Claude Code, connectors, Live Artifacts, enterprise search, org-wide skills
- Usage credits available to extend past limits

### Enterprise Plan
| Feature | Self-Serve | Sales-Assisted |
|---|---|---|
| Seat price | $20/seat/mo | Custom |
| Usage | At API rates | At API rates |
| Minimum seats | 20 | 50 |
| Payment | Credit card, ACH (USD) | Invoice, multi-currency |
| HIPAA | ✅ | ✅ |

**Includes all Team features plus:**
- SSO/SAML + domain capture
- SCIM provisioning
- Audit logs + Compliance API
- Custom data retention
- Customer-managed encryption keys
- US-only inference
- IP allowlisting
- RBAC
- Analytics API
- OpenTelemetry
- Dedicated support
- No plan-level usage limits (billed at API rates)

### API Pricing (reference)
| Model | Input | Output |
|---|---|---|
| Claude Sonnet 5 (through Aug 31) | $2/MTok | $10/MTok |
| Claude Sonnet 5 (after Sep 1) | $3/MTok | $15/MTok |
| Claude Haiku 4.5 | $1/MTok | $5/MTok |

---

## 13. Unique Differentiating Features

### 1. Cowork as "AI Coworker" (not chatbot)
Unlike ChatGPT or Gemini's chat-first approach, Cowork is built for **delegated execution** — hand it a goal, it runs end-to-end. The shift from "ask AI" to "give AI work" is Anthropic's core thesis.

### 2. Claude Tag — Persistent Teammate
Not a chatbot you query, but an **always-on team member** with persistent memory, organizational identity, initiative (ambient mode), and async execution. 65% of Anthropic's own product team code is written by their internal Claude Tag.

### 3. Plugin Marketplace
Admins create private plugin marketplaces. Plugins bundle skills + connectors + sub-agents. Portable file systems that work across Cowork and Claude Agent SDK. Domain-specific templates (HR, Design, Engineering, Finance, Legal, IB, PE, Wealth Management).

### 4. Fable 5 in Cowork
Long-running, complex, asynchronous work. Plans before execution, self-checks against goals. Effort setting tunes planning depth. Particularly effective for multi-step workflows that span hours or days.

### 5. Cross-App Orchestration
Claude passes context between Excel and PowerPoint end-to-end. Run analysis in Excel, turn it into a presentation in PowerPoint — one task, no manual handoff.

### 6. Skills System
Reusable, structured prompts that encode how your team actually works. Claude picks the right skills at the right moment. Save procedures as skills for repeatable workflows.

### 7. Multi-Model Cowork
Same Cowork interface, different models for different complexity levels:
- Sonnet 5: Quick everyday tasks
- Opus: Deep focused work
- Fable 5: Complex ambiguous work requiring judgment

### 8. Desktop + Web + Mobile Continuity
Start a task at your desk, monitor on your phone, Claude runs in the cloud. Close your laptop, it keeps going. Redirect mid-meeting from your phone.

### 9. Enterprise-Grade Sandbox Architecture
Remote sessions: isolated temporary sandboxes on Anthropic infrastructure. Local sessions: Linux VMs with hypervisor isolation. Both enforce network egress filtering and per-session isolation.

### 10. OpenTelemetry Native
Cowork activity streams directly to your SIEM via OpenTelemetry — not a proprietary dashboard, but your existing security infrastructure.

### 11. Claude Code Artifacts
Live, interactive HTML dashboards from terminal sessions. Real-time updates, version history, org-scoped sharing. Bridges deep engineering work with non-technical stakeholders.

### 12. Ramp AI Index Lead
As of May 2026, Anthropic pulled ahead of OpenAI in business adoption for the first time — 34.4% vs 32.3% of firms paying for Anthropic services. Claude Code was the primary driver; Cowork targets the much larger knowledge-worker market.

---

## Sources

- claude.com/product/cowork
- claude.com/blog/cowork-web-mobile (Jul 7, 2026)
- claude.com/blog/working-with-claude-fable-5-in-claude-cowork (Jul 16, 2026)
- claude.com/blog/cowork-plugins-across-enterprise (Feb 24, 2026)
- claude.com/blog/the-claude-cowork-product-guide (Jun 5, 2026)
- claude.com/pricing
- claude.com/solutions/enterprise
- support.claude.com — Cowork architecture, Enterprise plan, Team plan, Projects, Claude Tag
- anthropic.com/news/introducing-claude-tag (Jun 23, 2026)
- claude.com/product/tag
- code.claude.com/docs/en/agent-teams
- venturebeat.com — Cowork mobile launch, Claude Tag coverage
- techcrunch.com — Claude Tag coverage
- theverge.com — Cowork enterprise updates
- axios.com — Cowork launch coverage
- pickurai.ai — Claude Cowork features deep-dive
- nesyona.com — Team vs Enterprise pricing comparison
- usingclaude.com — Plans comparison, Projects guide
