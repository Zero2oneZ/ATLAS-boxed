# LOCKED DOM Toggles

**Purpose:** Define which DOM elements are locked for boolean toggle visibility control.

**Format:** Each line is an element selector with optional metadata.

## Syntax

```
selector|priority:NUMBER|reason:STRING
```

## Examples

```
# Lock main navigation
nav.main|priority:1|reason:Critical navigation controls

# Lock user avatar
.user-avatar|priority:2|reason:Identity indicator

# Lock modal backdrop
.modal-backdrop|priority:1|reason:Overlay control

# Lock form submit button
button[type="submit"].locked|priority:1|reason:Form action control

# Lock all collapsible sections
details[aria-expanded="true"]|priority:3|reason:User-expanded content
```

## Priority Levels

- **1** = Critical (cannot be toggled)
- **2** = Important (requires explicit unlock)
- **3** = Standard (auto-hidden elements)
- **4** = Low (suggested toggles)

## Usage

The toggle system reads this file and:
1. Parses each selector
2. Applies CSS `display: none` to matched elements
3. Shows unlock controls based on priority
4. Updates DOM to reflect locked state
