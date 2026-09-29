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
- Preserve all application wording. Repeated eyebrows and numbered dashboard
  headings remain; their density is a taste concern, not grounds to change copy.

No gradients, animations, textures, framework replacement or decorative novelty
are needed to correct these problems. Tables retain their column alignment and
horizontal scrolling; native controls and Datastar behavior remain intact.
