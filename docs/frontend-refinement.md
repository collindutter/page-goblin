# Visual refinement

## Research

[NN/g's evaluation of AI prototyping tools](https://www.nngroup.com/articles/ai-prototyping/)
found weak grouping, inconsistent margins, competing emphasis and poor contrast,
even when the broad layout matched a detailed prompt. It also found interchangeable
visual styles and familiar patterns applied to the wrong task. These are findings
from that evaluation, not proof that every AI-generated interface has those faults.

[NN/g's form-spacing guidance](https://www.nngroup.com/articles/form-design-white-space/)
recommends labels above controls, closer to their control than to the next field,
and larger gaps between related field groups.

[Anthropic's application-development harness](https://www.anthropic.com/engineering/harness-design-long-running-apps)
uses a separate evaluator with browser screenshots to challenge the generator's
judgment. Its preference for originality is an aesthetic criterion, not a
usability requirement.

## Application

- Keep Fraunces, DM Sans, paper/ink and the book-club structure. A serif, warm
  palette or asymmetric hero is not inherently better than a neutral sans-serif UI.
- Use 32px between sections, 12–16px within groups and 6–8px between labels,
  controls and help. Remove utility overrides that defeat component spacing.
- Keep field labels in normal flow so wrapping cannot overlap controls. Align
  labels and help with the control edge; give help less emphasis than labels.
- Use one page-header rule, not nested rules. Keep section actions with their
  heading and let them wrap rather than squeeze the title.
- Align member status badges with names, navigation labels with one another,
  and related summary panels with a shared inset.
- Leave member and ranking lists unboxed. Keep cards for clubs and self-contained
  book/poll content. Containers should express grouping, not decorate every row.
- Restore pre-PR application wording from `4cf2ea7`. Remove invented slogans,
  decorative eyebrows and numbered headings, retaining functional accessibility names.

## Task layouts

- Landing keeps the original logo, wordmark, description and account actions
  without mock-book art or added marketing sections. Application titles use 30–40px. Body and
  editable controls use 16px. Native selects have an explicit 44px height because
  WebKit does not consistently honor their minimum height.
- Existing clubs, current books and outstanding counts precede join/create.
  Empty accounts put those onboarding actions first. Queries are unchanged.
- The club home uses a compact current-book card with visible rating/progress
  controls. Book details sit beside ratings on wide screens. Forms stay bounded.
  Administrative section headings use DM Sans rather than competing with book titles.
- Phone club navigation uses a compact row; account navigation uses paired rows. Native radios, links, selected
  state and history bindings remain; no replacement tab framework.
- Personal ratings stack labeled Book/Rating/Date/Club cells on phones, retaining
  table roles and header associations. Availability retains its two-dimensional
  grid, with theme-aware cells and a bounded scroll region for both sticky axes.
  [WCAG reflow guidance](https://www.w3.org/WAI/WCAG22/Understanding/reflow.html)
  distinguishes two-dimensional data from ordinary reading content.
- Availability supports native keyboard activation through the existing save
  endpoint. Focus remains visible after patches. Existing labels name finalization
  controls, search, dialogs and dismiss buttons.
- Wrapped member actions stay right-aligned so their menus remain in the viewport.
  Phone join-code menus open toward the available space.

## Review and limits

Independent source and rendered reviews covered desktop, tablet and phone, both
themes, admin/member, empty/long content and open menus. They caught menu clipping
and empty-account ordering that passing overflow checks missed. Mutation review
also exposed missing ratings visual-order and account-pairing assertions.

Draft acceptance remains limited:
- An uninterrupted WebKit create/back/invalid/valid deletion flow can stall on its
  final POST. Fresh-context deletion passes; that does not establish flow safety.
- Settings saves persist but their success announcement can be absent.
  [WCAG status-message guidance](https://www.w3.org/WAI/WCAG22/Understanding/status-messages.html)
  requires programmatic identification of qualifying status messages, not merely
  a changed field value.
- Club radio arrows use explicit keyboard handling in both engines. Tab/history
  and skip-link checks cover the Club Cycle navigation. The introduction of the
  deletion and announcement issues above is unproven.
- Native OS popups, assistive technology, upload/clear recovery and touch bulk
  availability are not exhaustively validated.

A scratch diagnostic loaded settings before sandbox isolation, wrote the ignored
worktree database and sent four generated-demo telemetry events. Main's database
was unchanged. The diagnostic was stopped and excluded from evidence; subsequent
checks used the original isolated harness with telemetry explicitly disabled.
Never access Django settings before the sandbox establishes its environment.
