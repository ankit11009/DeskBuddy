# M6 frontend review

The review covered the workspace in local Chromium and checked the corresponding API contracts. The browser used synthetic accounts, a local PostgreSQL and pgvector database, deterministic models, and a mocked Google transport. The product API, authentication, persistence, and document worker ran locally. Browser traffic to Google's OAuth page was intercepted by the test.

## Findings and fixes

| Priority | Finding | Fix |
| --- | --- | --- |
| P1 | If another tab replaced the refresh cookie before the account-change notification arrived, a retry could use a token for a different user. An open protected request could also outlive the old session. | Serialize shared-cookie writes in browsers with Web Locks. Compare the refreshed token subject with the current client session before retrying, reset the cache and drafts on a mismatch, and abort network work from the old session. FastAPI still verifies identity and permissions. |
| P1 | A dropped approval stream refreshed the list while leaving the open review card on its old decision and version. | Reload the persisted decision and execution after stream failure. Keep review controls gated when the saved state still needs confirmation. Preserve the execution uncertainty warning and the read-only receipt lookup. Display actionable language for provider errors. |
| P2 | Changing a Knowledge Base filter unmounted its upload form and discarded the selected file. A slow search could also abort an upload in progress. | Mount the uploader independently of the list. Use the returned size limit when available and handle server validation in all cases. |
| P2 | A failed ready-document request interrupted the whole AI Workspace, including General chat. | Fetch eligible documents only in Knowledge or Agent mode. Give the picker its own loading, failure, and retry states. Flag a previously selected document if it becomes unavailable. |
| P2 | Successful chat runs refetched the latest history page, which could reset previously loaded messages. History completion could also race with a conversation change. | Abort the old history read at selection time. Retain earlier messages when reconciling history and use a validated completion event for the successful transcript. Read authoritative history after interruptions and approval changes. |
| P2 | An interrupted submission could offer a retry for an Agent or Google action, and retry could target an older draft than the composer displayed. | Limit the retry affordance to the matching read-only message and mode. Keep recovery and external execution state tied to saved records. |
| P2 | On mobile, the approval prompt referred to a contextual panel that could be closed. Short viewports also put part of the composer below the page. | Add an explicit approval action and mount the mobile context on demand. Remove the chat minimum height, provide safe-area padding, and enlarge the mobile header controls. |
| P3 | The overview did not update processing totals automatically while the worker was active. The overview duplicated the desktop conversation button, and mobile chat repeated the workspace label. | Poll the real overview aggregate while processing work remains visible. Remove the redundant desktop overview action and use the conversation title in the chat header. |
| P3 | SSE accepted similarly named media types and decoding could replace malformed UTF-8 with replacement characters. Every delta could schedule its own render. | Verify the exact event-stream media type, reject invalid UTF-8, and buffer provisional updates to an animation frame. |

The upload and General chat failures were reproduced on the original application in Chromium. The expanded suite also exercises an actual account change across two tabs, a late history response, a browser-side dropped approval stream, and a short mobile viewport. The approval transport test cuts the response after the local backend accepted it so the review card must find the saved outcome.

## Design and accessibility

The review retained the Geist typography and light and dark surface palettes. Desktop inspection focused on hierarchy, spacing, count sources, aligned action groups, and readable approval payloads. Mobile inspection checked overflow, conversation and approval drawers, tap target sizing, keyboard dismissal, visible focus, and access to the composer at short heights. Loading and failure states are isolated from unrelated controls. The dashboard links and counts use real owned API results, and success feedback follows the relevant response or a verified saved state.

## Remaining limits

The local browser work used Chromium viewport emulation. Physical touch devices, Safari, Firefox, and assistive-technology audits remain unverified. Browsers without Web Locks still use single-flight refresh within each tab. Cross-tab notifications depend on BroadcastChannel. The account-subject guard checks identity when a tab refreshes its token. The production timings and bundle estimates are local measurements. Live Groq, Google OAuth, and Google execution were outside this review.

## Verification

| Check | Result |
| --- | --- |
| Backend regression tests | 156 passed on isolated PostgreSQL 16 with pgvector. |
| Backend lint and types | Ruff and mypy passed. |
| Frontend unit tests | 10 passed, including account-change and SSE regressions. |
| ESLint | Passed. |
| TypeScript | Passed. |
| Next.js production build | Passed with webpack on Next.js 16.5.1. |
| Playwright against the production build | 8 passed in 37.0 seconds. All workspace routes fit 390, 768, 1024, and 1440 px. The suite also checked the composer in a 390 × 440 viewport. |

The production HTML references an estimated 255.0 KiB of gzip-compressed JavaScript for Overview and 305.0 KiB for AI Workspace. These are increases of 0.8 KiB and 1.6 KiB from the M6 baseline, measured by compressing each unique script referenced by each page. Deferred code highlighting remains 46.2 KiB. General chat no longer requests the ready-document list or re-reads history after a validated successful stream. These estimates exclude styles, fonts, and prefetch.

## Browser screenshots

These screenshots were refreshed for the DeskBuddy rename using the same synthetic workflows.

| View | Screenshot |
| --- | --- |
| Desktop Overview, 1440 px | [Dashboard with API-backed counts](screenshots/m6-review/overview.png) |
| Desktop AI Workspace, 1440 px | [Chat and document citations](screenshots/m6-review/chat.png) |
| Desktop Knowledge Base, 1440 px | [Real local ingestion result](screenshots/m6-review/knowledge.png) |
| Desktop Approvals, 1440 px | [Saved decision and uncertain execution after a dropped stream](screenshots/m6-review/approvals-uncertain.png) |
| Mobile AI Workspace, 390 px | [Conversation and composer](screenshots/m6-review/mobile-chat.png) |
| Mobile Approvals, 390 px | [Approval details and receipt lookup](screenshots/m6-review/mobile-approvals.png) |
