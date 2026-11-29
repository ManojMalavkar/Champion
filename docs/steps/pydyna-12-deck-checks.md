# T1.2.5: deck checks in check_pydyna_script

Date: 29 Nov 2026 (overnight, user: build and push each step). Branch `track/pydyna`.

## Why

Linux shell-part runs (28-29 Nov 2026): the Code model wrote an `*ELEMENT_SHELL` with only two
distinct nodes (n1..n4 = 1, 2, 2, 2) and added `*CONTROL_TERMINATION`, `*DATABASE_` keywords and a
deck title that the request never asked for. `check_pydyna_script` checked only the API, so it said ok.

## What

* `champion/specialists/pydyna/deck_check.py` (static, nothing is run):
  * error `degenerate-shell`: a row of `ElementShell(elements=pd.DataFrame({...}))` with literal node
    lists that has fewer than 3 distinct non-zero nodes (n3 = n4 is a triangle and is fine); the message
    names the eid (or row) and the nodes.
  * warning `not-requested`: a `Control...` / `Database...` keyword class (once per class) or
    `deck.title` that the user's request does not name. Named means: the keyword name (`*CONTROL_TERMINATION`
    or `CONTROL_TERMINATION`), the class name, its last word ("termination", "glstat"), the family word
    ("control"; "database" / "output"), "title" for the title, or "skeleton" (the deck_skeleton frame).
    No request (e.g. a test or a direct check): no such warnings.
* `script_check(..., deck_rules=True)` only from `check_pydyna_script` (with `context.user_request`, the
  user's words; CR-16 sends them unchanged); `check_dpf_script` is unchanged. ok, errors and warnings
  are counted again; the note says what the deck checks cover.
* Template `material_section_part`: `deck.title` removed (T1.2.4: Code builds only what was asked);
  sha256 and api_names updated. `deck_skeleton` keeps its title and control/output keywords.

## Tests

`tests/pydyna/test_pydyna_deck_check.py` (16): the Linux element (2 distinct nodes) is an error with eid
and nodes; quads and triangles fine; every bad row; 0 is no node; non-literal nodes not judged;
control/database/title warnings once per class; four ways of naming them; no request; keyword names;
counts and ok; syntax result unchanged; templates clean; script_check with and without deck rules;
the tool itself with two requests. Mutations 12, all caught. Serverless track 831 passed, 5 skipped.

## Not covered

Nodes built in loops or read from files; element ids that point to missing nodes; values (units,
thickness); other keyword families. Linux check pending.
