# CR-23.7 Model-question routing (9 Dec 2026, T1.5a step 7)

* Orchestrator rule: model-content questions (LS-DYNA .k/.key/.dyn/.inc: nodes, elements, parts, materials,
  sections, contacts, include files, keyword references) go to the specialist whose description covers the
  model, with the user's words and the path; never from memory, the file tools or a made-up method.
* PyDyna (T1 part): route pattern MODEL_QUESTION_ROUTE = a model file path + a content word, and none of the
  file-operation words (copy, move, rename, delete, zip, tar, chmod, du, backup ...); description updated (the
  old "does not read the user's model files yet" removed).
* Runtime: `model_note` remembers the last 3 model files named by the user (`ChampionContext.recent_model_files`);
  a later message with a content word and no file gets `[Champion note, not typed by the user: the model file
  named earlier in this conversation is ...]`, used for routing and passed with the task. `user_request` stays the
  user's words only (CR-12).

Tests `tests/test_cr23_7_model_routing.py` (13: 5 model questions routed, 6 unrelated not, follow-up note,
wiring). With the PyDyna model route removed, 6 fail (checked).
