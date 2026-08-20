# Stale form state surviving a Datastar DOM patch

**Symptom class:** a form control still shows — or still *submits* — a value the user
already cleared, removed, or saved. Usually reported as a cosmetic complaint ("it still
says the filename"), and usually is not: the stale value is typically still live in the
form and gets re-submitted later.

This is not a Django bug and it is not a caching bug. It is a direct consequence of
Datastar patching the DOM instead of reloading the page.

---

## Start here: the cheapest test that discriminates

Before theorising about form validation, `request.FILES`, browser caching, or the view,
answer this one question:

**Does the symptom survive a hard reload (Cmd-Shift-R)?**

| Result | What it means | Go to |
|---|---|---|
| Symptom **disappears** after reload | Client-side state surviving a patch. The server is fine. | [The morph rule](#the-morph-rule) |
| Symptom **persists** after reload | The server really did save the wrong thing. Not this runbook. | Check the view and model; this doc does not apply |

That single reload separates "the DOM kept something" from "the database has something",
and those two have nothing to do with each other. Almost every wrong turn below comes
from skipping it.

---

## The morph rule

Datastar's morph deliberately **refuses to touch `.value` on `<input type="file">`**.
Every other input type gets its `.value` synced from the incoming HTML; file inputs are
explicitly excluded.

Verify against the pinned bundle rather than trusting this doc (the version is in
`src/templates/base.html`, currently `datastar@1.0.0-RC.8`):

```bash
curl -sL -o /tmp/ds.js "https://cdn.jsdelivr.net/gh/starfederation/datastar@1.0.0-RC.8/bundles/datastar.js"
grep -o '.\{200\}file"?s.getAttribute("value.\{120\}' /tmp/ds.js
```

You are looking for this shape (minified names change between versions, the structure
does not):

```js
r instanceof HTMLInputElement && s instanceof HTMLInputElement && s.type !== "file"
  ? s.getAttribute("value") !== r.getAttribute("value") && (r.value = s.getAttribute("value") ?? "")
  : /* textarea branch */
```

`s.type !== "file"` is the whole story. A file input falls through to a branch that does
not match it, so nothing happens and the browser's live `FileList` is left intact.

This is correct behaviour on Datastar's part — a file input's value cannot be set from
HTML for security reasons, so there is nothing it *could* sync. It just means the
selection is yours to clear.

### Why it is rarely only cosmetic

The stale `File` is still attached to the form. Any *later* submit — including one where
the user only changed an unrelated field — re-sends it. In issue #209 that meant saving
your username silently resurrected a profile picture you had deleted two minutes earlier.

**Always check the second submit.** A bug report will describe the first one.

---

## The fix

Clear the input yourself when its own form's request finishes. Put it on the widget in
`src/core/forms.py`, not in the template, so it travels with the field:

```python
widget=forms.FileInput(
    attrs={
        "accept": "image/png,image/jpeg",
        "class": "file-input file-input-bordered w-full",
        "data-on:datastar-fetch": (
            "evt.detail.type === 'finished' "
            "&& evt.detail.el === el.closest('form') "
            "&& (el.value = '')"
        ),
    }
),
```

### The `evt.detail.el === el.closest('form')` clause is mandatory

Not defensive style — required. Datastar **special-cases** `datastar-fetch` and binds the
listener to `document` regardless of which element carries the attribute:

```bash
grep -o 'name:"on".\{0,700\}' /tmp/ds.js
```

```js
let a = L(t, n, "kebab");
if ((a === j || a === ee) && (s = document)),   // j === "datastar-fetch"
...
return s.addEventListener(a, i, o)
```

So the handler fires for **every Datastar request anywhere on the page**. Without the
scoping clause, a page with more than one form — e.g. the book club config page — will
wipe a file the user has staged in form A whenever form B submits. That reads as
"my upload randomly disappears sometimes" and is far harder to diagnose than the original
bug.

The event is dispatched as `document.dispatchEvent(new CustomEvent(j, {detail: {type, el, argsRaw}}))`,
where `detail.el` is the element that *initiated* the fetch. Since our forms carry
`data-on:submit="@post(...)"` on the `<form>` itself, `detail.el` is the form, hence
`el.closest('form')`.

`detail.type` is one of `started`, `finished`, `error`, `retrying`, `retries-failed`.
Use `finished`; it fires on success. Do not use `started` (the request has not been
processed yet) — clearing there loses the file if the request fails.

---

## Wrong turns, and why they are wrong

These all sound plausible and all cost time.

| Wrong turn | Why it fails |
|---|---|
| **"Reset the form server-side / return a fresh unbound form."** | The server has no say. A file input's value is not settable from HTML at all — the browser ignores any `value` attribute you render. No server response can clear it. |
| **"Add a server-side guard that ignores `profile_picture` when it looks stale."** | The server genuinely cannot distinguish stale-input from a legitimate "I removed my old picture and immediately picked a new one in the same patched session". Any rule that drops the first also drops the second. Rejected for #209 for exactly this reason — see the skipped test in `src/core/tests/test_home_views.py`. |
| **"Copy `.env` in / rebuild the venv"** when tests blow up mid-investigation | Unrelated. See the `uv sync` trap in `CLAUDE.md`. |
| **"It's a browser cache issue."** | The hard-reload test at the top rules this out in ten seconds. Do it first. |
| **Writing a pytest to prove the fix.** | It will pass against the broken code, because the bug does not exist server-side. See the blind spot below. |

---

## ⚠️ Blind spot: this class of bug is invisible to the test suite

**There is no browser-level test coverage in this repo.** Every test is server-side
pytest. A stale-file-input bug lives entirely in the DOM, so:

- A pytest can reproduce the *consequence* (POST with a stale file → picture resurrected).
- No pytest can verify the *fix*, because the fix is a client-side listener that never
  runs under `django.test.Client`.

`src/core/tests/test_home_views.py::test_removed_picture_is_not_resurrected_by_stale_file_input`
is committed but `@pytest.mark.skip`'d for this reason, with the full rationale in the skip
message. **It is deliberately skipped. Do not "fix" it by adding a server-side guard** —
read the skip reason first, and the row about it in the wrong-turns table above.

Practical consequence: **a green suite tells you nothing about this bug.** Verify in a
real browser or not at all.

---

## Audit: where else this can bite

Any Datastar-posted form with a file field. Current inventory:

```bash
grep -n "FileInput" src/core/forms.py
```

All four `FileInput` widgets in the project, audited 2026-08-20:

| Field | Form | Submits via | Status |
|---|---|---|---|
| `club_picture` | `BookClubCreateAdvancedForm` (`forms.py:78`) | normal POST, full reload | **Not affected** — no Datastar submit on `book_club_create.html` |
| `club_picture` | `BookClubPictureForm` (`forms.py:273`) | Datastar `@post` | Fixed (`3fe3b444`) |
| `profile_picture` | `UserProfileForm` (`forms.py:1554`) | Datastar `@post` | Fixed (`3fe3b444`) |
| `screenshot` | `UserFeedbackForm` (`forms.py:1886`) | Datastar `@post` | Fixed — see below |

The feedback form is the instructive one. `feedback_view` (`src/core/views/home.py:588`)
ends with a comment reading *"Return empty form for additional submissions"* and returns
a fresh `UserFeedbackForm()`. That intent is correct and the code delivers it for every
field **except** the screenshot, which keeps the previous file across the patch — so a
second piece of feedback silently re-attaches the first one's screenshot. The comment
describes behaviour the form does not actually have.

Treat a "return a fresh empty form" comment as a red flag wherever a file field is
involved: it signals the author expected the reset to cover everything, and it does not.

**When adding any new file upload**, the question to ask is not "does it save correctly"
but "does the page reload after save?" If it does not, it needs this attribute.

The same reasoning applies to any client-only state a morph will not overwrite —
scroll position, `<details open>`, media playback position, uncommitted contenteditable.
File inputs are just the case with teeth, because they silently re-submit.

---

## Incident log

### 2026-08-20 — issue #209, profile picture resurrected on next save

Reported as cosmetic: after removing a profile picture, the file input still displayed a
filename. Reading the code showed the real defect — the stale `File` remained in the form,
so the *next* save re-uploaded it and undid the removal. Confirmed with a pytest against
the unfixed view (`AssertionError: stale file input silently re-uploaded a removed profile
picture`), then that test was skipped once it became clear the correct fix was client-side
only.

`BookClubPictureForm.club_picture` had the identical defect and was fixed in the same
commit. The `evt.detail.el === el.closest('form')` scoping was added after noticing the
document-level binding would otherwise let the book club config page's other forms clear a
staged file.

Fixed in `3fe3b444`.

### 2026-08-20 — `UserFeedbackForm.screenshot`, found by auditing the class

Not user-reported. Found by grepping every `FileInput` in the project while writing this
runbook, then checking which of their templates carry a Datastar `data-on:submit`. The
feedback modal does, and its view returns a fresh empty form for re-submission, so the
screenshot from one report would ride along with the next one. Fixed with the same widget
attribute before it was ever reported.

Worth repeating because it is the argument for auditing by class: two of the four file
inputs in this project were broken the same way, and only one of them had a bug report.
