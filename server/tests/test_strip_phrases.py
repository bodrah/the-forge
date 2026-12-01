"""A plain script (no model) cuts leaked instruction wording out of the scene after the writer is done."""
from __future__ import annotations

import json

from prompt_factory.llm import client

S = client.strip_instruction_phrases


def test_the_named_objects_instruction_is_cut():
    out = S("highly detailed background of a dim bedroom reduced to soft blurred bokeh plus three or four named "
            "objects, painterly brushwork, vivid color")
    assert "named objects" not in out and "plus three" not in out
    assert out == "highly detailed background of a dim bedroom reduced to soft blurred bokeh, painterly brushwork, vivid color"


def test_other_built_in_phrases_are_cut():
    out = S("she smiles, gothgirlface exactly as is, standing in this order near a window with neon light")
    assert "exactly as is" not in out and "in this order" not in out


def test_the_users_own_lines_are_added_and_spacing_and_case_do_not_matter():
    out = S("she waits in the alley, MUST   INCLUDE the rain, under neon light", extra="must include\n# note\n")
    assert "must include" not in out.lower() and "the rain" in out


def test_a_re_line_is_a_pattern_and_a_bad_pattern_is_ignored():
    out = S("she waits in the alley, step 4 of the plan, under neon light", extra="re:step\\s*\\d+ of the plan\nre:([")
    assert "step 4" not in out and "under neon light" in out


def test_never_leaves_an_empty_scene():
    assert S("exactly as is", extra="") == "exactly as is"


def test_it_runs_inside_transmute_before_the_required_tags_are_added(monkeypatch):
    monkeypatch.setattr(client, "ollama_native_chat", lambda *a, **k: json.dumps(
        {"scene": "she waits in a dim bedroom, soft blurred bokeh plus three or four named objects, neon light",
         "pose": "standing", "action": "waiting", "outfit": "coat", "setting": "bedroom", "nsfw_level": "sfw"}))
    monkeypatch.setattr(client, "extract_identity_from_master", lambda **kw: "woman age 25, long black hair")
    monkeypatch.setattr(client, "style_prefix", lambda: "")
    pos = client.evolve_full_prompt_from_master(base_url="http://x", model="m", master_prompt="m", profile="krea2",
                                                required_tags="gothgirlface")["positive"]
    assert "named objects" not in pos and pos.endswith(", gothgirlface")
